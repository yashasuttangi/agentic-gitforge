"""Local model proxy.

Agents point their API base URL at the proxy. Every request is forwarded upstream
unchanged (streaming responses are passed through chunk by chunk), and model calls are
logged to JSONL with token usage.

Agent identity comes from an optional URL prefix (docs/decisions/0002-agent-identity-via-url.md):

    http://127.0.0.1:8787/agents/<agent_id>   -> calls logged under <agent_id>
    http://127.0.0.1:8787                     -> calls logged under "default"
"""

import json
import logging
import re
import time
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager

import anyio
import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from gitforge.config import ProxySettings
from gitforge.proxy.calllog import CallLogWriter, CallRecord
from gitforge.proxy.providers import get_adapter
from gitforge.proxy.providers.base import JSON, ProviderAdapter, Usage

log = logging.getLogger(__name__)

DEFAULT_AGENT_ID = "default"
_AGENT_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# Builds the log record for the current request once the response outcome is known.
RecordFactory = Callable[[int, bool, Usage, JSON | None, str | None], CallRecord]

_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]

# Hop-by-hop and encoding headers are managed per connection, never forwarded.
_DROP_REQUEST_HEADERS = frozenset(
    {"host", "content-length", "connection", "keep-alive", "transfer-encoding", "te",
     "trailer", "upgrade", "proxy-authorization", "proxy-connection", "accept-encoding"}
)  # fmt: skip
_DROP_RESPONSE_HEADERS = frozenset(
    {"content-length", "content-encoding", "transfer-encoding", "connection", "keep-alive"}
)


def create_app(
    settings: ProxySettings,
    transport: httpx.AsyncBaseTransport | None = None,
    writer: CallLogWriter | None = None,
) -> FastAPI:
    """Build the proxy app. ``transport`` lets tests replace the real upstream."""
    adapter = get_adapter(settings.provider)
    writer = writer or CallLogWriter(settings.log_dir)
    client = httpx.AsyncClient(transport=transport, timeout=settings.upstream_timeout_s)
    upstream = settings.upstream_url.rstrip("/")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await client.aclose()

    app = FastAPI(title="GitForge model proxy", lifespan=lifespan)
    app.state.writer = writer

    async def forward(request: Request, agent_id: str, path: str) -> Response:
        if not _AGENT_ID.match(agent_id):
            raise HTTPException(status_code=400, detail=f"invalid agent id: {agent_id!r}")
        path = "/" + path.lstrip("/")
        body = await request.body()
        is_model_call = adapter.is_model_call(request.method, path)
        started = time.monotonic()

        def record(
            status: int, stream: bool, usage: Usage, response: JSON | None, error: str | None
        ) -> CallRecord:
            return CallRecord(
                agent_id=agent_id,
                provider=adapter.name,
                method=request.method,
                path=path,
                status_code=status,
                stream=stream,
                duration_ms=int((time.monotonic() - started) * 1000),
                usage=usage,
                request=_parse_json(body),
                response=response,
                error=error,
            )

        upstream_request = client.build_request(
            request.method,
            upstream + path,
            params=request.query_params,
            headers=_filter_headers(request.headers.items(), _DROP_REQUEST_HEADERS),
            content=body,
        )
        try:
            upstream_response = await client.send(upstream_request, stream=True)
        except httpx.HTTPError as exc:
            log.warning("upstream request failed: %s", exc)
            if is_model_call:
                await _write(writer, record(502, False, Usage(), None, repr(exc)))
            return JSONResponse(
                status_code=502,
                content={"type": "error", "error": {"type": "proxy_error", "message": str(exc)}},
            )

        headers = _filter_headers(upstream_response.headers.items(), _DROP_RESPONSE_HEADERS)
        status = upstream_response.status_code

        if not upstream_response.headers.get("content-type", "").startswith("text/event-stream"):
            content = await upstream_response.aread()
            await upstream_response.aclose()
            if is_model_call:
                response_json = _parse_json(content)
                usage = adapter.usage_from_response(response_json) if response_json else Usage()
                await _write(writer, record(status, False, usage, response_json, None))
            return Response(content=content, status_code=status, headers=headers)

        return StreamingResponse(
            _relay_stream(upstream_response, adapter, is_model_call, writer, record),
            status_code=status,
            headers=headers,
        )

    @app.api_route("/agents/{agent_id}/{path:path}", methods=_METHODS)
    async def agent_route(request: Request, agent_id: str, path: str) -> Response:
        return await forward(request, agent_id, path)

    @app.api_route("/{path:path}", methods=_METHODS)
    async def default_route(request: Request, path: str) -> Response:
        return await forward(request, DEFAULT_AGENT_ID, path)

    return app


async def _relay_stream(
    upstream_response: httpx.Response,
    adapter: ProviderAdapter,
    is_model_call: bool,
    writer: CallLogWriter,
    record: RecordFactory,
) -> AsyncIterator[bytes]:
    """Yield upstream chunks to the agent unchanged while accumulating them for the log."""
    accumulator = adapter.stream_accumulator()
    error: str | None = None
    try:
        async for chunk in upstream_response.aiter_bytes():
            if is_model_call:
                accumulator.feed(chunk)
            yield chunk
    except Exception as exc:
        error = repr(exc)
        raise
    finally:
        await upstream_response.aclose()
        if is_model_call:
            response, usage = accumulator.result()
            status = upstream_response.status_code
            await _write(writer, record(status, True, usage, response, error))


async def _write(writer: CallLogWriter, record: CallRecord) -> None:
    """Write a record without blocking the event loop. Never fails the agent's request."""
    try:
        await anyio.to_thread.run_sync(writer.write, record)
    except Exception:
        log.exception("failed to write call log for agent %s", record.agent_id)


def _parse_json(content: bytes) -> JSON | None:
    try:
        value = json.loads(content)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _filter_headers(items: Iterable[tuple[str, str]], drop: frozenset[str]) -> dict[str, str]:
    return {k: v for k, v in items if k.lower() not in drop}
