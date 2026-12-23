from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from G4W.core.config import Config  # noqa: E402
from G4W.core.service import G4WService  # noqa: E402
from G4W.wechat.weixin import WeixinChannel  # noqa: E402


ACCOUNT_ID = "smoke-chat-personas-account"
SENDER_ID = "smoke-chat-personas-sender"
GROUP_A = "smoke-chat-personas-group-a"
GROUP_B = "smoke-chat-personas-group-b"

PERSONAL_MARKER = "persona-smoke: personal voice"
GROUP_A_MARKER = "persona-smoke: group alpha voice"
GROUP_B_MARKER = "persona-smoke: group beta voice"


class IlinkFixtureHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/ilink/bot/sendmessage":
            self.send_error(404)
            return
        size = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(size).decode("utf-8"))
        self.server.messages.append(payload)
        response = json.dumps({"ret": 0}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, _format, *_args) -> None:
        return


def _raw_message(message_id: str, group_id: str, text: str) -> dict:
    return {
        "from_user_id": SENDER_ID,
        "message_id": message_id,
        "message_type": 1,
        "context_token": f"context-{message_id}",
        "create_time_ms": int(time.time() * 1000),
        "group_id": group_id,
        "item_list": [{"type": 1, "text_item": {"text": text}}],
    }


def _replay(
    service: G4WService,
    channel: WeixinChannel,
    server: ThreadingHTTPServer,
    message_id: str,
    group_id: str,
    text: str,
) -> str:
    previous_count = len(server.messages)
    normalized = channel.normalize(
        _raw_message(message_id, group_id, text), ACCOUNT_ID, persist=False,
    )
    if normalized is None:
        raise AssertionError(f"iLink fixture did not normalize: {message_id}")
    service._enqueue_inbound(normalized)
    service.process_events()
    service.deliver_outbox()

    sent = server.messages[previous_count:]
    if not sent:
        raise AssertionError(f"expected a command reply for {message_id}")
    reply_parts = []
    for payload in sent:
        outgoing = payload.get("msg") or {}
        if outgoing.get("to_user_id") != SENDER_ID:
            raise AssertionError(f"reply for {message_id} went to {outgoing.get('to_user_id')!r}")
        if outgoing.get("context_token") != f"context-{message_id}":
            raise AssertionError(f"reply for {message_id} lost its context token")
        for item in outgoing.get("item_list") or []:
            text_item = item.get("text_item") or {}
            if text_item.get("text"):
                reply_parts.append(text_item["text"])
    return "\n".join(reply_parts)


def _persona_text(value) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _binding(service: G4WService, group_id: str) -> dict:
    binding_key = service.conversations.binding_key(ACCOUNT_ID, SENDER_ID)
    stored = service.conversations.get_binding(binding_key)
    if not stored:
        raise AssertionError("the inbound fixture did not create a conversation binding")
    return {"bindingKey": binding_key, **stored, "groupId": group_id}


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="g4w-wechat-chat-personas-smoke-") as temporary_directory:
        root = Path(temporary_directory)
        with ThreadingHTTPServer(("127.0.0.1", 0), IlinkFixtureHandler) as server:
            server.messages = []
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            try:
                base_url = f"http://127.0.0.1:{server.server_port}"
                config = Config(
                    state_dir=root / "state",
                    env_path=root / "empty.env",
                    shared_memory_root=root / "sop",
                    workspace_root=root / "workspace",
                    account_id=ACCOUNT_ID,
                    weixin_base_url=base_url,
                    weixin_cdn_base_url=base_url,
                    xiaoyi_bridge_url="http://127.0.0.1:1",
                    checkin_enabled=False,
                    location_enabled=False,
                    l4_sample_rate=0,
                )
                channel = WeixinChannel(config)
                channel.accounts.write({"accounts": {ACCOUNT_ID: {
                    "accountId": ACCOUNT_ID,
                    "token": f"fixture-token-{ACCOUNT_ID}",
                    "baseUrl": base_url,
                }}})
                service = G4WService(config, channel=channel)

                personal_set = _replay(
                    service, channel, server, "persona-personal-set", "",
                    f"/角色 set {PERSONAL_MARKER}",
                )
                group_a_set = _replay(
                    service, channel, server, "persona-group-a-set", GROUP_A,
                    f"/角色 set {GROUP_A_MARKER}",
                )
                group_b_set = _replay(
                    service, channel, server, "persona-group-b-set", GROUP_B,
                    f"/角色 set {GROUP_B_MARKER}",
                )
                for response, marker in (
                    (personal_set, PERSONAL_MARKER),
                    (group_a_set, GROUP_A_MARKER),
                    (group_b_set, GROUP_B_MARKER),
                ):
                    if marker not in response:
                        raise AssertionError(f"/角色 set did not confirm {marker!r}: {response!r}")

                personal = service.chat_personas.get(ACCOUNT_ID, SENDER_ID, group_id="")
                group_a = service.chat_personas.get(ACCOUNT_ID, SENDER_ID, group_id=GROUP_A)
                group_b = service.chat_personas.get(ACCOUNT_ID, SENDER_ID, group_id=GROUP_B)
                scoped_values = {
                    "personal": _persona_text(personal),
                    "group-a": _persona_text(group_a),
                    "group-b": _persona_text(group_b),
                }
                for scope, own_marker, other_markers in (
                    ("personal", PERSONAL_MARKER, (GROUP_A_MARKER, GROUP_B_MARKER)),
                    ("group-a", GROUP_A_MARKER, (PERSONAL_MARKER, GROUP_B_MARKER)),
                    ("group-b", GROUP_B_MARKER, (PERSONAL_MARKER, GROUP_A_MARKER)),
                ):
                    value = scoped_values[scope]
                    if own_marker not in value or any(marker in value for marker in other_markers):
                        raise AssertionError(f"persona scope {scope!r} is not isolated: {value!r}")

                for message_id, group_id, marker in (
                    ("persona-personal-view", "", PERSONAL_MARKER),
                    ("persona-group-a-view", GROUP_A, GROUP_A_MARKER),
                    ("persona-group-b-view", GROUP_B, GROUP_B_MARKER),
                ):
                    viewed = _replay(service, channel, server, message_id, group_id, "/角色")
                    if marker not in viewed:
                        raise AssertionError(f"/角色 view returned the wrong scope for {group_id!r}: {viewed!r}")

                prompts = {
                    "personal": service.controller.build_system_prompt(
                        SENDER_ID, binding=_binding(service, ""),
                    ),
                    "group-a": service.controller.build_system_prompt(
                        SENDER_ID, binding=_binding(service, GROUP_A),
                    ),
                    "group-b": service.controller.build_system_prompt(
                        SENDER_ID, binding=_binding(service, GROUP_B),
                    ),
                }
                for scope, own_marker, other_markers in (
                    ("personal", PERSONAL_MARKER, (GROUP_A_MARKER, GROUP_B_MARKER)),
                    ("group-a", GROUP_A_MARKER, (PERSONAL_MARKER, GROUP_B_MARKER)),
                    ("group-b", GROUP_B_MARKER, (PERSONAL_MARKER, GROUP_A_MARKER)),
                ):
                    prompt = prompts[scope]
                    if own_marker not in prompt or any(marker in prompt for marker in other_markers):
                        raise AssertionError(f"system prompt did not use {scope!r} binding: {prompt!r}")

                reset = _replay(
                    service, channel, server, "persona-group-a-reset", GROUP_A, "/角色 reset",
                )
                if GROUP_A_MARKER in reset:
                    raise AssertionError(f"/角色 reset left the previous persona in its reply: {reset!r}")
                group_a_after_reset = _persona_text(
                    service.chat_personas.get(ACCOUNT_ID, SENDER_ID, group_id=GROUP_A)
                )
                if GROUP_A_MARKER in group_a_after_reset:
                    raise AssertionError("/角色 reset did not clear the group-A persona")
                if PERSONAL_MARKER not in _persona_text(
                    service.chat_personas.get(ACCOUNT_ID, SENDER_ID, group_id="")
                ) or GROUP_B_MARKER not in _persona_text(
                    service.chat_personas.get(ACCOUNT_ID, SENDER_ID, group_id=GROUP_B)
                ):
                    raise AssertionError("resetting group A changed another persona scope")
            finally:
                server.shutdown()
                server_thread.join()

    print(
        "PASS: /角色 view/set/reset dispatched through G4WService; personal and group scopes "
        "stay isolated; controller prompts use each binding (no model call)"
    )


if __name__ == "__main__":
    main()
