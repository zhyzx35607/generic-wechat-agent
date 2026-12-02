"""Bounded, cancellable relay for incremental tool output."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum
from typing import AsyncIterable, AsyncIterator, Any


class StreamEventType(str, Enum):
    CHUNK = "chunk"
    PROGRESS = "progress"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    ERROR = "error"


@dataclass(frozen=True)
class StreamEvent:
    type: StreamEventType
    data: bytes | dict[str, Any] | None = None
    error: dict[str, str] | None = None


class Backpressure(str, Enum):
    BLOCK = "block"
    DROP_OLDEST = "drop_oldest"


@dataclass(frozen=True)
class StreamLimits:
    max_bytes: int = 10 * 1024 * 1024
    idle_timeout: float = 60.0
    queue_size: int = 8
    backpressure: Backpressure = Backpressure.BLOCK

    def __post_init__(self) -> None:
        if self.max_bytes <= 0 or self.idle_timeout <= 0 or self.queue_size <= 0:
            raise ValueError("stream limits must be positive")


class _Terminal(Exception):
    def __init__(self, event: StreamEvent):
        self.event = event


class StreamRelay:
    """Single-consumer relay; the queue never exceeds ``queue_size``."""

    def __init__(self, producer: AsyncIterable[bytes | StreamEvent], limits: StreamLimits | None = None):
        self.producer = producer
        self.limits = limits or StreamLimits()
        self._queue: asyncio.Queue[StreamEvent] = asyncio.Queue(self.limits.queue_size)
        self._task: asyncio.Task[None] | None = None
        self._terminal = False
        self._bytes = 0

    @property
    def buffered_events(self) -> int:
        return self._queue.qsize()

    async def _publish(self, event: StreamEvent) -> None:
        if self._terminal:
            return
        if self.limits.backpressure is Backpressure.DROP_OLDEST and self._queue.full():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        await self._queue.put(event)

    async def _run(self) -> None:
        try:
            iterator = self.producer.__aiter__()
            while True:
                try:
                    item = await asyncio.wait_for(iterator.__anext__(), self.limits.idle_timeout)
                except StopAsyncIteration:
                    await self._publish(StreamEvent(StreamEventType.COMPLETED))
                    return
                if isinstance(item, StreamEvent):
                    if item.type in (StreamEventType.CHUNK, StreamEventType.PROGRESS):
                        if item.type is StreamEventType.CHUNK:
                            self._bytes += len(item.data if isinstance(item.data, bytes) else b"")
                            if self._bytes > self.limits.max_bytes:
                                raise _Terminal(StreamEvent(StreamEventType.ERROR, error={"code": "byte_limit", "message": "stream byte limit exceeded"}))
                        await self._publish(item)
                    else:
                        raise ValueError("producers may emit only chunk and progress events")
                else:
                    self._bytes += len(item)
                    if self._bytes > self.limits.max_bytes:
                        raise _Terminal(StreamEvent(StreamEventType.ERROR, error={"code": "byte_limit", "message": "stream byte limit exceeded"}))
                    await self._publish(StreamEvent(StreamEventType.CHUNK, item))
        except asyncio.CancelledError:
            raise
        except _Terminal as terminal:
            await self._publish(terminal.event)
        except asyncio.TimeoutError:
            await self._publish(StreamEvent(StreamEventType.ERROR, error={"code": "idle_timeout", "message": "stream idle timeout exceeded"}))
        except Exception as exc:
            await self._publish(StreamEvent(StreamEventType.ERROR, error={"code": "producer_error", "message": str(exc)}))

    async def events(self) -> AsyncIterator[StreamEvent]:
        if self._task is not None:
            raise RuntimeError("stream has a single consumer")
        self._task = asyncio.create_task(self._run())
        try:
            while True:
                event = await self._queue.get()
                if event.type in (StreamEventType.CANCELLED, StreamEventType.COMPLETED, StreamEventType.ERROR):
                    self._terminal = True
                    yield event
                    return
                yield event
        finally:
            if not self._task.done() and not self._terminal:
                self._task.cancel()
            if self._task.done() or not self._terminal:
                await asyncio.gather(self._task, return_exceptions=True)

    async def cancel(self) -> None:
        if self._task is None or self._terminal:
            return
        self._terminal = True
        task = self._task
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if self._queue.full():
            self._queue.get_nowait()
        self._queue.put_nowait(StreamEvent(StreamEventType.CANCELLED))


async def simulated_tool(count: int = 5, delay: float = 0.05) -> AsyncIterator[bytes]:
    for index in range(count):
        await asyncio.sleep(delay)
        yield f"tool output {index + 1}\n".encode()
