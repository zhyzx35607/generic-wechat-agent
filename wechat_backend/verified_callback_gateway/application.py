"""ASGI adapter for the authenticated WeChat callback boundary."""

from __future__ import annotations

import hashlib
import hmac
import inspect
import math
import os
import re
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, Response

from .crypto import WeChatCrypto, WeChatCryptoError
from .inbox import AuthenticatedEventInbox, Reservation
from .protocol import ProtocolError, parse_xml, verify_signature


ReservedHandler = Callable[[Mapping[str, str], Reservation], object | Awaitable[object]]


@dataclass(frozen=True, slots=True)
class GatewayConfig:
    """Required platform settings and explicit resource bounds."""

    token: str
    database_path: str = "wechat-callback-inbox.sqlite3"
    mode: str = "plaintext"
    encoding_aes_key: str | None = None
    recipient_id: str | None = None
    max_age_seconds: float | None = 300
    max_body_bytes: int = 1_048_576
    max_echo_bytes: int = 1_048_576
    inbox_busy_timeout: float = 10.0

    def __post_init__(self) -> None:
        if not isinstance(self.token, str) or not self.token or len(self.token) > 1024:
            raise ValueError("token must be a non-empty string of at most 1024 characters")
        if self.mode not in {"plaintext", "encrypted"}:
            raise ValueError("mode must be 'plaintext' or 'encrypted'")
        if self.mode == "encrypted":
            if not self.encoding_aes_key:
                raise ValueError("encrypted mode requires encoding_aes_key")
            if not self.recipient_id:
                raise ValueError("encrypted mode requires recipient_id")
            # Validate key and recipient configuration at factory time.
            WeChatCrypto(self.encoding_aes_key, self.recipient_id)
        elif self.encoding_aes_key is not None and not self.recipient_id:
            raise ValueError("recipient_id is required when encoding_aes_key is configured")
        if self.recipient_id is not None and (
            not isinstance(self.recipient_id, str) or not self.recipient_id
        ):
            raise ValueError("recipient_id must be a non-empty string")
        for field_name in ("max_body_bytes", "max_echo_bytes"):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{field_name} must be a positive integer")
        if self.max_age_seconds is not None and (
            isinstance(self.max_age_seconds, bool)
            or not isinstance(self.max_age_seconds, (int, float))
            or not math.isfinite(self.max_age_seconds)
            or self.max_age_seconds < 0
        ):
            raise ValueError("max_age_seconds must be finite and non-negative or None")
        if (
            isinstance(self.inbox_busy_timeout, bool)
            or not isinstance(self.inbox_busy_timeout, (int, float))
            or not math.isfinite(self.inbox_busy_timeout)
            or self.inbox_busy_timeout <= 0
        ):
            raise ValueError("inbox_busy_timeout must be finite and positive")
        if not self.database_path:
            raise ValueError("database_path must be set to a durable SQLite path")

    @classmethod
    def from_env(cls) -> "GatewayConfig":
        """Load deployment settings without shipping platform credentials."""
        age_setting = os.environ.get("WECHAT_MAX_AGE_SECONDS", "300").strip()
        return cls(
            token=os.environ.get("WECHAT_TOKEN", ""),
            mode=os.environ.get("WECHAT_MODE", "plaintext").strip().lower(),
            encoding_aes_key=os.environ.get("WECHAT_ENCODING_AES_KEY") or None,
            recipient_id=os.environ.get("WECHAT_RECIPIENT_ID") or None,
            database_path=os.environ.get(
                "WECHAT_INBOX_PATH", "wechat-callback-inbox.sqlite3"
            ),
            max_age_seconds=None if age_setting.lower() == "none" else float(age_setting),
        )


def create_app(
    config: GatewayConfig,
    *,
    inbox: AuthenticatedEventInbox | None = None,
    on_reserved: ReservedHandler | None = None,
) -> FastAPI:
    """Build a standalone ASGI app whose callback ACK follows SQLite commit.

    Bot code can consume ``app.state.inbox.pending_events()`` independently
    from the HTTP acknowledgement path.  An optional in-process handler is
    called only for a newly inserted event, after its SQLite transaction has
    committed; retries of that event do not expose it a second time.
    """
    if not isinstance(config, GatewayConfig):
        raise TypeError("config must be a GatewayConfig")
    durable_inbox = inbox or AuthenticatedEventInbox(
        config.database_path, busy_timeout=config.inbox_busy_timeout
    )
    crypto = (
        WeChatCrypto(config.encoding_aes_key, config.recipient_id, max_message_bytes=config.max_body_bytes)
        if config.mode == "encrypted"
        else None
    )
    app = FastAPI(title="Verified WeChat Callback Gateway", docs_url=None, redoc_url=None)
    app.state.config = config
    app.state.inbox = durable_inbox
    app.state.pending_events = durable_inbox.pending_events

    @app.get("/wechat")
    async def verify_endpoint(request: Request) -> Response:
        if len(request.scope.get("query_string", b"")) > 8192:
            return _failure(400)
        query = request.query_params
        signature_name = "msg_signature" if config.mode == "encrypted" else "signature"
        timestamp = _single_query(query, "timestamp")
        nonce = _single_query(query, "nonce")
        echo = _single_query(query, "echostr")
        signature = _single_query(query, signature_name)
        if None in (timestamp, nonce, echo, signature):
            return _failure(400)
        assert timestamp is not None and nonce is not None
        assert echo is not None and signature is not None
        if not echo or len(echo.encode("utf-8", errors="ignore")) > config.max_echo_bytes:
            return _failure(400)
        if crypto is not None:
            if not _verify_encrypted_signature(
                config.token,
                timestamp,
                nonce,
                signature,
                echo,
                max_age_seconds=config.max_age_seconds,
            ):
                return _failure(403)
            try:
                echo_bytes = crypto.decrypt(echo)
                echo = echo_bytes.decode("utf-8", errors="strict")
            except (WeChatCryptoError, UnicodeError):
                return _failure(400)
        elif not verify_signature(
            config.token,
            timestamp,
            nonce,
            signature,
            max_age_seconds=config.max_age_seconds,
        ):
            return _failure(403)
        return PlainTextResponse(echo, status_code=200)

    @app.post("/wechat")
    async def callback_endpoint(request: Request) -> Response:
        if len(request.scope.get("query_string", b"")) > 8192:
            return _failure(400)
        content_length = request.headers.get("content-length")
        if content_length is not None:
            if not content_length.isdecimal():
                return _failure(400)
            if int(content_length) > config.max_body_bytes:
                return _failure(413)
        raw_body = bytearray()
        try:
            async for chunk in request.stream():
                raw_body.extend(chunk)
                if len(raw_body) > config.max_body_bytes:
                    return _failure(413)
        except Exception:
            return _failure(400)
        if not raw_body:
            return _failure(400)

        query = request.query_params
        signature_name = "msg_signature" if config.mode == "encrypted" else "signature"
        timestamp = _single_query(query, "timestamp")
        nonce = _single_query(query, "nonce")
        signature = _single_query(query, signature_name)
        if timestamp is None or nonce is None or signature is None:
            return _failure(403)

        if config.mode == "plaintext":
            # Verify before parsing any untrusted XML into application fields.
            if not verify_signature(
                config.token,
                timestamp,
                nonce,
                signature,
                max_age_seconds=config.max_age_seconds,
            ):
                return _failure(403)
            try:
                event = parse_xml(
                    raw_body,
                    max_bytes=config.max_body_bytes,
                )
            except ProtocolError:
                return _failure(400)
        else:
            # The outer XML is parsed only to locate Encrypt; no event data is
            # exposed until its ciphertext signature and embedded recipient
            # have both been verified.
            try:
                envelope = parse_xml(
                    raw_body,
                    max_bytes=config.max_body_bytes,
                )
            except ProtocolError:
                return _failure(400)
            ciphertext = envelope.get("Encrypt", "")
            # The encrypted signature includes ciphertext as a fourth sorted
            # field, unlike plaintext callback signatures.
            if not ciphertext or not _verify_encrypted_signature(
                config.token,
                timestamp,
                nonce,
                signature,
                ciphertext,
                max_age_seconds=config.max_age_seconds,
            ):
                return _failure(403)
            assert crypto is not None
            try:
                plaintext = crypto.decrypt(ciphertext)
                event = parse_xml(plaintext, max_bytes=config.max_body_bytes)
            except (WeChatCryptoError, ProtocolError):
                return _failure(400)

        if config.recipient_id is not None:
            received_to = event.get("ToUserName")
            if received_to is None or not hmac.compare_digest(
                received_to.encode("utf-8"), config.recipient_id.encode("utf-8")
            ):
                return _failure(403)

        try:
            reservation = durable_inbox.reserve(event)
        except Exception:
            # ACK is withheld unless SQLite has durably committed the event.
            return _failure(503)
        if reservation.inserted and on_reserved is not None:
            try:
                result = on_reserved(event, reservation)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                # The event remains durable and can be recovered via pending_events.
                return _failure(503)
        return PlainTextResponse("success", status_code=200)

    return app


def encrypted_reply(
    message_xml: bytes | str,
    *,
    crypto: WeChatCrypto,
    token: str,
    timestamp: str | int | None = None,
    nonce: str | None = None,
) -> bytes:
    """Wrap bot reply XML in the platform's encrypted response envelope."""
    if not isinstance(token, str) or not token:
        raise ValueError("token must be non-empty")
    timestamp_text = str(int(time.time()) if timestamp is None else timestamp)
    nonce_text = secrets.token_hex(8) if nonce is None else nonce
    if not timestamp_text.isdecimal() or not nonce_text or any(
        char in nonce_text for char in "<&>\r\n"
    ):
        raise ValueError("timestamp and nonce must be safe XML text values")
    ciphertext = crypto.encrypt(message_xml)
    signature = hashlib.sha1(
        "".join(sorted((token, timestamp_text, nonce_text, ciphertext))).encode("utf-8")
    ).hexdigest()
    return (
        "<xml><Encrypt><![CDATA["
        + ciphertext
        + "]]></Encrypt><MsgSignature>"
        + signature
        + "</MsgSignature><TimeStamp>"
        + timestamp_text
        + "</TimeStamp><Nonce>"
        + nonce_text
        + "</Nonce></xml>"
    ).encode("utf-8")


def _verify_encrypted_signature(
    token: str,
    timestamp: str,
    nonce: str,
    signature: str,
    ciphertext: str,
    *,
    max_age_seconds: float | None,
) -> bool:
    # Share strict field/freshness validation with plaintext signature checks,
    # then canonicalize the encrypted four-field WeChat signature exactly.
    if not verify_signature(
        token,
        timestamp,
        nonce,
        hashlib.sha1("".join(sorted((token, timestamp, nonce))).encode("utf-8")).hexdigest(),
        max_age_seconds=max_age_seconds,
    ):
        return False
    if not re.fullmatch(r"[0-9a-f]{40}", signature):
        return False
    expected = hashlib.sha1(
        "".join(sorted((token, timestamp, nonce, ciphertext))).encode("utf-8")
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


def _failure(status_code: int) -> PlainTextResponse:
    return PlainTextResponse("failed", status_code=status_code)


def _single_query(query, name: str) -> str | None:
    values = query.getlist(name)
    return values[0] if len(values) == 1 else None


__all__ = ["GatewayConfig", "create_app", "encrypted_reply"]
