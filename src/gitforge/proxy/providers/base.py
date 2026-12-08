"""Provider adapter protocol: everything the proxy needs to know about one API format."""

from dataclasses import dataclass
from typing import Any, Protocol

JSON = dict[str, Any]


@dataclass
class Usage:
    """Token usage of one call. ``input_tokens`` is only the uncached part of the prompt;
    the prompt also includes the cache writes and reads (see :attr:`prompt_tokens`)."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0  # cache writes, both TTLs
    cache_read_input_tokens: int = 0
    cache_write_1h_tokens: int = 0  # the part of the cache writes with the 1-hour TTL
    speed: str = ""  # "fast" for fast mode

    @property
    def prompt_tokens(self) -> int:
        return self.input_tokens + self.cache_creation_input_tokens + self.cache_read_input_tokens


class StreamAccumulator(Protocol):
    """Consumes a streamed response chunk by chunk and rebuilds the final response."""

    def feed(self, chunk: bytes) -> None: ...

    def result(self) -> tuple[JSON | None, Usage]:
        """The reconstructed response body (if any) and its token usage."""
        ...


class ProviderAdapter(Protocol):
    name: str

    def is_model_call(self, method: str, path: str) -> bool:
        """True if this request is a model call that should be logged and analyzed."""
        ...

    def prompt_text(self, request: JSON) -> str:
        """All text the model sees in ``request`` (system, messages, tool I/O), newline-joined."""
        ...

    def usage_from_response(self, response: JSON) -> Usage:
        """Token usage of a non-streamed response body."""
        ...

    def inject_text(self, request: JSON, text: str) -> JSON:
        """A copy of ``request`` with ``text`` added where the model reads it next.

        Must leave earlier content untouched so prompt caching keeps working
        (docs/decisions/0005-notice-injection.md).
        """
        ...

    def stream_accumulator(self) -> StreamAccumulator: ...
