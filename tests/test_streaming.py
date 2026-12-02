import asyncio

import pytest

from G4W.agent_runtime.streaming import Backpressure, StreamEventType, StreamLimits, StreamRelay
from G4W.agent_runtime.streaming.relay import simulated_tool


@pytest.mark.asyncio
async def test_bounded_slow_consumer_and_completion():
    relay = StreamRelay(simulated_tool(30, 0), StreamLimits(queue_size=2))
    events = relay.events()
    first = await anext(events)
    await asyncio.sleep(0.02)
    assert first.type is StreamEventType.CHUNK
    assert relay.buffered_events <= 2
    remaining = [event async for event in events]
    assert remaining[-1].type is StreamEventType.COMPLETED
    assert sum(event.type in (StreamEventType.COMPLETED, StreamEventType.ERROR, StreamEventType.CANCELLED) for event in [first, *remaining]) == 1


@pytest.mark.asyncio
async def test_client_cancellation_reaches_producer():
    stopped = asyncio.Event()

    async def producer():
        try:
            while True:
                yield b"x"
                await asyncio.sleep(0.01)
        finally:
            stopped.set()

    relay = StreamRelay(producer())
    stream = relay.events()
    await anext(stream)
    await stream.aclose()
    assert stopped.is_set()

    stopped.clear()
    relay = StreamRelay(producer())
    stream = relay.events()
    await anext(stream)
    await relay.cancel()
    terminal = await anext(stream)
    assert terminal.type is StreamEventType.CANCELLED
    assert stopped.is_set()


@pytest.mark.asyncio
async def test_failure_and_byte_limit_have_one_terminal_event():
    async def broken():
        yield b"ok"
        raise RuntimeError("tool failed")

    for producer, limit, expected in (
        (broken(), 10, StreamEventType.ERROR),
        (simulated_tool(2, 0), 4, StreamEventType.ERROR),
    ):
        events = [event async for event in StreamRelay(producer, StreamLimits(max_bytes=limit)).events()]
        assert events[-1].type is expected
        assert sum(event.type in (StreamEventType.COMPLETED, StreamEventType.ERROR, StreamEventType.CANCELLED) for event in events) == 1


@pytest.mark.asyncio
async def test_drop_oldest_backpressure_keeps_queue_bounded():
    relay = StreamRelay(simulated_tool(20, 0), StreamLimits(queue_size=1, backpressure=Backpressure.DROP_OLDEST))
    stream = relay.events()
    await asyncio.sleep(0.02)
    assert relay.buffered_events <= 1
    assert (await anext(stream)).type is StreamEventType.CHUNK
    await stream.aclose()
