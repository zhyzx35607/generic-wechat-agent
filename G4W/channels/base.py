"""Shared channel contract and a registry for optional adapters."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable
from uuid import uuid4


@dataclass(frozen=True, slots=True)
class InboundMessage:
    text: str
    message_id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        if not isinstance(self.text, str) or not self.text.strip() or len(self.text) > 16_000:
            raise ValueError("Message must contain 1 to 16000 characters.")
        if not isinstance(self.message_id, str) or not self.message_id.strip() or len(self.message_id) > 128:
            raise ValueError("Message ID must contain 1 to 128 characters.")


@runtime_checkable
class BaseChannel(Protocol):
    name: str

    async def receive(self, message: InboundMessage) -> dict: ...

    def events(self, after: int = 0, limit: int = 100) -> list[dict]: ...


class ChannelRegistry:
    def __init__(self) -> None:
        self._channels: dict[str, BaseChannel] = {}

    def register(self, channel: BaseChannel) -> None:
        if channel.name in self._channels:
            raise ValueError(f"Channel already registered: {channel.name}")
        self._channels[channel.name] = channel

    def get(self, name: str) -> BaseChannel:
        return self._channels[name]
