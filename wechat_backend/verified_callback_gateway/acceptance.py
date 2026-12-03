"""Local-only end-to-end acceptance checks for the ASGI gateway."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
from pathlib import Path
import secrets
import socket
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import uvicorn

from .application import GatewayConfig, create_app, encrypted_reply
from .crypto import WeChatCrypto
from .inbox import AuthenticatedEventInbox
from .protocol import parse_xml


def run(transport: str = "loopback", concurrent_retries: int = 32, restart_inbox: bool = True) -> None:
    if transport != "loopback":
        raise ValueError("only the local loopback transport is supported")
    if concurrent_retries < 2 or concurrent_retries > 256:
        raise ValueError("concurrent_retries must be between 2 and 256")

    # Runtime-only synthetic credentials: no platform credential or external
    # service is read or contacted by this acceptance harness.
    token = "synthetic-" + secrets.token_hex(20)
    recipient = "gh_synthetic_" + secrets.token_hex(8)
    aes_key = base64.b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
    with tempfile.TemporaryDirectory(
        prefix=".acceptance-", dir=Path(__file__).resolve().parent
    ) as work_dir:
        plaintext_db = Path(work_dir) / "plaintext.sqlite3"
        encrypted_db = Path(work_dir) / "encrypted.sqlite3"
        exposed: list[str] = []
        plaintext_inbox = AuthenticatedEventInbox(plaintext_db)
        plaintext_app = create_app(
            GatewayConfig(
                token=token,
                database_path=str(plaintext_db),
                mode="plaintext",
                recipient_id=recipient,
                max_age_seconds=300,
            ),
            inbox=plaintext_inbox,
            on_reserved=lambda event, _reservation: exposed.append(event.get("MsgId", "")),
        )
        plaintext_crypto = WeChatCrypto(aes_key, recipient)

        with _LoopbackServer(plaintext_app) as server:
            now = int(time.time())
            plain_echo = "synthetic-plaintext-verified"
            status, body = _request(
                server.base_url + "/wechat?" + urlencode(
                    {
                        "signature": _signature((token, str(now), "plain-nonce")),
                        "timestamp": str(now),
                        "nonce": "plain-nonce",
                        "echostr": plain_echo,
                    }
                )
            )
            _expect(status == 200 and body == plain_echo.encode(), "plaintext GET verification")

            event_xml = _message_xml(recipient, "plain-retry-1", "text", "hello")
            plain_timestamp = str(int(time.time()))
            plain_nonce = "same-retry-nonce"
            plain_url = _callback_url(
                server.base_url, token, plain_timestamp, plain_nonce, encrypted=False
            )
            requests = [
                asyncio.to_thread(_request, plain_url, event_xml)
                for _ in range(concurrent_retries)
            ]
            responses = _run_gather(requests)
            _expect(
                all(status_code == 200 and response == b"success" for status_code, response in responses),
                "concurrent authenticated retries were not acknowledged",
            )
            pending_plain = plaintext_inbox.pending_events()
            _expect(len(pending_plain) == 1, "retries created more than one durable identity")
            _expect(len(exposed) == 1, "retry exposed a duplicate event to the handler")
            _expect(pending_plain[0]["identity"] == "msgid:plain-retry-1", "platform MsgId identity")

            stale_timestamp = str(int(time.time()) - 3600)
            stale_xml = _message_xml(recipient, "stale-1", "text", "stale")
            stale_url = _callback_url(
                server.base_url, token, stale_timestamp, "stale-nonce", encrypted=False
            )
            status, _ = _request(stale_url, stale_xml)
            _expect(status == 403, "stale plaintext signature was accepted")
            _expect(len(exposed) == 1, "stale callback reached a handler")

            dtd_url = _callback_url(
                server.base_url, token, str(int(time.time())), "dtd-nonce", encrypted=False
            )
            status, _ = _request(
                dtd_url,
                b"<!DOCTYPE xml [<!ENTITY x SYSTEM 'file:///etc/passwd'>]>"
                b"<xml><ToUserName>" + recipient.encode() + b"</ToUserName></xml>",
            )
            _expect(status == 400, "DTD-bearing XML was accepted")
            _expect(len(exposed) == 1, "unsafe XML reached a handler")

        # The durable pending read survives a full inbox close/reopen cycle.
        plaintext_inbox.close()
        if restart_inbox:
            recovered = AuthenticatedEventInbox(plaintext_db)
            _expect(len(recovered.pending_events()) == 1, "plaintext inbox did not recover after restart")
            recovered.close()

        fallback_inbox = AuthenticatedEventInbox(Path(work_dir) / "fallback.sqlite3")
        idless_event = {"ToUserName": recipient, "MsgType": "event", "Event": "subscribe"}
        first_fallback = fallback_inbox.reserve(idless_event)
        retry_fallback = fallback_inbox.reserve(idless_event)
        _expect(
            first_fallback.identity.startswith("fallback:sha256:")
            and retry_fallback.identity == first_fallback.identity
            and not retry_fallback.inserted,
            "ID-less event fallback identity did not deduplicate retries",
        )
        _expect(fallback_inbox.mark_processed(first_fallback.event_id), "pending event could not be marked processed")
        _expect(not fallback_inbox.pending_events(), "processed event remained pending")
        fallback_inbox.close()

        encrypted_inbox = AuthenticatedEventInbox(encrypted_db)
        encrypted_app = create_app(
            GatewayConfig(
                token=token,
                database_path=str(encrypted_db),
                mode="encrypted",
                encoding_aes_key=aes_key,
                recipient_id=recipient,
                max_age_seconds=300,
            ),
            inbox=encrypted_inbox,
            on_reserved=lambda event, _reservation: exposed.append(event.get("MsgId", "")),
        )
        with _LoopbackServer(encrypted_app) as server:
            now = str(int(time.time()))
            nonce = "encrypted-get-nonce"
            encrypted_echo = plaintext_crypto.encrypt("synthetic-encrypted-verified")
            status, body = _request(
                server.base_url + "/wechat?" + urlencode(
                    {
                        "msg_signature": _signature((token, now, nonce, encrypted_echo)),
                        "timestamp": now,
                        "nonce": nonce,
                        "echostr": encrypted_echo,
                    }
                )
            )
            _expect(
                status == 200 and body == b"synthetic-encrypted-verified",
                "encrypted GET verification/decryption",
            )

            reply_xml = _message_xml(recipient, "reply-1", "text", "reply body")
            reply_timestamp = str(int(time.time()))
            reply_envelope = encrypted_reply(
                reply_xml,
                crypto=plaintext_crypto,
                token=token,
                timestamp=reply_timestamp,
                nonce="reply-nonce",
            )
            reply_fields = parse_xml(reply_envelope)
            _expect(
                _signature((token, reply_timestamp, "reply-nonce", reply_fields["Encrypt"]))
                == reply_fields["MsgSignature"],
                "encrypted reply signature",
            )
            _expect(
                plaintext_crypto.decrypt(reply_fields["Encrypt"]) == reply_xml,
                "encrypted reply round-trip",
            )

            event_xml = _message_xml(recipient, "encrypted-valid-1", "image", "opaque")
            encrypted_body = _encrypted_envelope(plaintext_crypto.encrypt(event_xml))
            timestamp = str(int(time.time()))
            nonce = "encrypted-post-nonce"
            url = _callback_url(
                server.base_url,
                token,
                timestamp,
                nonce,
                encrypted=True,
                ciphertext=parse_xml(encrypted_body)["Encrypt"],
            )
            status, response = _request(url, encrypted_body)
            _expect(status == 200 and response == b"success", "valid encrypted POST was not acknowledged")
            _expect(
                [row["identity"] for row in encrypted_inbox.pending_events()]
                == ["msgid:encrypted-valid-1"],
                "valid encrypted event was not durably reserved",
            )
            _expect(exposed[-1] == "encrypted-valid-1", "encrypted event was exposed before reserve or lost")

            # A valid ciphertext signature does not make malformed framing safe.
            malformed = _encrypted_envelope("%%%not-base64%%")
            malformed_cipher = parse_xml(malformed)["Encrypt"]
            malformed_url = _callback_url(
                server.base_url,
                token,
                str(int(time.time())),
                "malformed-nonce",
                encrypted=True,
                ciphertext=malformed_cipher,
            )
            status, _ = _request(malformed_url, malformed)
            _expect(status == 400, "malformed ciphertext was accepted")
            _expect(len(exposed) == 2, "malformed ciphertext reached a bot handler")

            # Correctly signed AES frames addressed to a different account must
            # fail before durable reservation or handler exposure.
            wrong_crypto = WeChatCrypto(aes_key, "gh_wrong_synthetic_recipient")
            wrong_cipher = wrong_crypto.encrypt(
                _message_xml("gh_wrong_synthetic_recipient", "wrong-recipient-1", "text", "no")
            )
            wrong_body = _encrypted_envelope(wrong_cipher)
            wrong_url = _callback_url(
                server.base_url,
                token,
                str(int(time.time())),
                "wrong-recipient-nonce",
                encrypted=True,
                ciphertext=wrong_cipher,
            )
            status, _ = _request(wrong_url, wrong_body)
            _expect(status == 400, "incorrect encrypted recipient was accepted")
            _expect(
                len(encrypted_inbox.pending_events()) == 1,
                "invalid encrypted callback reached the durable inbox",
            )
            _expect(len(exposed) == 2, "wrong-recipient callback reached a bot handler")

            stale_timestamp = str(int(time.time()) - 3600)
            stale_cipher = plaintext_crypto.encrypt(
                _message_xml(recipient, "encrypted-stale-1", "text", "stale")
            )
            stale_body = _encrypted_envelope(stale_cipher)
            stale_url = _callback_url(
                server.base_url,
                token,
                stale_timestamp,
                "encrypted-stale-nonce",
                encrypted=True,
                ciphertext=stale_cipher,
            )
            status, _ = _request(stale_url, stale_body)
            _expect(status == 403, "stale encrypted signature was accepted")
            _expect(len(encrypted_inbox.pending_events()) == 1, "stale event was durably reserved")
            _expect(len(exposed) == 2, "stale encrypted callback reached a bot handler")

        encrypted_inbox.close()
        print(
            "acceptance passed: plaintext/encrypted verification, reply framing, "
            f"{concurrent_retries} concurrent retries, invalid callback rejection, and "
            f"{'restart recovery' if restart_inbox else 'durable reservation'}; loopback only"
        )


def _run_gather(awaitables):
    async def gather_all():
        return await asyncio.gather(*awaitables)

    return asyncio.run(gather_all())


def _signature(fields: tuple[str, ...]) -> str:
    return hashlib.sha1("".join(sorted(fields)).encode("utf-8")).hexdigest()


def _message_xml(recipient: str, msg_id: str, msg_type: str, content: str) -> bytes:
    return (
        "<xml><ToUserName><![CDATA["
        + recipient
        + "]]></ToUserName><FromUserName><![CDATA[synthetic-user]]></FromUserName>"
        + "<CreateTime>1900000000</CreateTime><MsgType>"
        + msg_type
        + "</MsgType><Content><![CDATA["
        + content
        + "]]></Content><MsgId>"
        + msg_id
        + "</MsgId></xml>"
    ).encode("utf-8")


def _encrypted_envelope(ciphertext: str) -> bytes:
    return ("<xml><Encrypt><![CDATA[" + ciphertext + "]]></Encrypt></xml>").encode("ascii")


def _callback_url(
    base_url: str,
    token: str,
    timestamp: str,
    nonce: str,
    *,
    encrypted: bool,
    ciphertext: str = "",
) -> str:
    fields = (token, timestamp, nonce, ciphertext) if encrypted else (token, timestamp, nonce)
    return base_url + "/wechat?" + urlencode(
        {
            "msg_signature" if encrypted else "signature": _signature(fields),
            "timestamp": timestamp,
            "nonce": nonce,
        }
    )


def _request(url: str, body: bytes | None = None) -> tuple[int, bytes]:
    request = Request(
        url,
        data=body,
        method="POST" if body is not None else "GET",
        headers={"Content-Type": "application/xml"} if body is not None else {},
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def _expect(condition: bool, detail: str) -> None:
    if not condition:
        raise AssertionError(detail)


class _LoopbackServer:
    def __init__(self, app):
        self.app = app
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind(("127.0.0.1", 0))
        self.socket.listen(128)
        self.port = int(self.socket.getsockname()[1])
        self.server = uvicorn.Server(
            uvicorn.Config(
                app,
                log_level="critical",
                access_log=False,
                lifespan="off",
                timeout_keep_alive=1,
            )
        )
        self.thread = threading.Thread(
            target=self.server.run,
            kwargs={"sockets": [self.socket]},
            name="wechat-gateway-acceptance",
            daemon=True,
        )

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 5
        while not self.server.started and time.monotonic() < deadline:
            if not self.thread.is_alive():
                raise RuntimeError("loopback ASGI server stopped during startup")
            time.sleep(0.01)
        if not self.server.started:
            raise TimeoutError("loopback ASGI server did not start")
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.server.should_exit = True
        self.thread.join(timeout=5)
        self.socket.close()
        if self.thread.is_alive():
            raise TimeoutError("loopback ASGI server did not stop")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport", choices=("loopback",), default="loopback")
    parser.add_argument("--concurrent-retries", type=int, default=32)
    parser.add_argument("--restart-inbox", action="store_true")
    args = parser.parse_args()
    run(args.transport, args.concurrent_retries, args.restart_inbox)


if __name__ == "__main__":
    main()
