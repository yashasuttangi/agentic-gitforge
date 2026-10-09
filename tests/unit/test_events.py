from gitforge.events.bus import EventBus, EventCollector
from gitforge.events.models import AgentExited, EngineError, Event


def test_subscribe_filters_by_type() -> None:
    bus = EventBus()
    exits: list[AgentExited] = []
    bus.subscribe(AgentExited, exits.append)
    bus.publish(AgentExited(agent_id="a", returncode=0))
    bus.publish(EngineError(source="x", message="boom"))
    assert [e.agent_id for e in exits] == ["a"]


def test_failing_handler_does_not_break_others() -> None:
    bus = EventBus()
    seen: list[Event] = []

    def broken(_: Event) -> None:
        raise RuntimeError("handler bug")

    bus.subscribe_all(broken)
    bus.subscribe_all(seen.append)
    bus.publish(AgentExited(agent_id="a", returncode=1))
    assert len(seen) == 1


def test_collector() -> None:
    bus = EventBus()
    collector = EventCollector(bus)
    bus.publish(AgentExited(agent_id="a", returncode=0))
    bus.publish(EngineError(source="x", message="y"))
    assert len(collector.events) == 2
    assert collector.of(EngineError)[0].source == "x"
