from __future__ import annotations

from hmac import compare_digest

from .base import InboundMessage


class RuntimeChannel:
    name: str

    def __init__(self, runtime) -> None:
        self.runtime = runtime

    async def receive(self, message: InboundMessage) -> dict:
        return await self.runtime.chat(self.name, message)

    def events(self, after: int = 0, limit: int = 100) -> list[dict]:
        return self.runtime.journal.events(after, limit)


class WebChatChannel(RuntimeChannel):
    name = "web"


class CLIChannel(RuntimeChannel):
    name = "cli"


class WebhookChannel(RuntimeChannel):
    name = "webhook"

    def __init__(self, runtime, token: str | None) -> None:
        super().__init__(runtime)
        self._token = token

    @property
    def enabled(self) -> bool:
        return bool(self._token)

    def authenticated(self, authorization: str = "") -> bool:
        scheme, _, value = authorization.partition(" ")
        return (
            self.enabled and scheme.lower() == "bearer"
            and compare_digest(value.encode(), self._token.encode())
        )

    def events(self, after: int = 0, limit: int = 100) -> list[dict]:
        return self.runtime.journal.events(after, limit, kinds=("reminder", "webhook.reply"))


class WeixinChannelAdapter(RuntimeChannel):
    """Bridge the existing WeChat transport into the shared local runtime."""

    name = "wechat"

    async def receive(self, message: InboundMessage) -> dict:
        result = await self.runtime.chat(self.name, message)
        return result
