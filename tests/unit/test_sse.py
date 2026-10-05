import itertools

from hypothesis import given
from hypothesis import strategies as st

from gitforge.proxy.providers.sse import SSEEvent, SSEParser

STREAM = (
    b'event: message_start\ndata: {"a": 1}\n\n'
    b": keep-alive comment\n\n"
    b"event: ping\ndata: {}\n\n"
    b"data: line one\ndata: line two\n\n"
)
EXPECTED = [
    SSEEvent("message_start", '{"a": 1}'),
    SSEEvent("ping", "{}"),
    SSEEvent("message", "line one\nline two"),
]


def test_parses_complete_stream() -> None:
    assert SSEParser().feed(STREAM) == EXPECTED


def test_incomplete_event_waits_for_boundary() -> None:
    parser = SSEParser()
    assert parser.feed(b"event: x\ndata: 1\n") == []
    assert parser.feed(b"\n") == [SSEEvent("x", "1")]


def test_crlf_line_endings() -> None:
    assert SSEParser().feed(b"event: x\r\ndata: 1\r\n\r\n") == [SSEEvent("x", "1")]


@given(st.lists(st.integers(min_value=1, max_value=len(STREAM) - 1), unique=True))
def test_chunking_does_not_change_events(cuts: list[int]) -> None:
    parser = SSEParser()
    events: list[SSEEvent] = []
    bounds = [0, *sorted(cuts), len(STREAM)]
    for start, end in itertools.pairwise(bounds):
        events += parser.feed(STREAM[start:end])
    assert events == EXPECTED
