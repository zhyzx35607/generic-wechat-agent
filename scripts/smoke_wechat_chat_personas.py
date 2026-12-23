from __future__ import annotations

import json
import queue
import sys
import tempfile
import threading
import time
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from G4W.core.config import Config  # noqa: E402
from G4W.core.service import G4WService  # noqa: E402
from G4W.wechat.weixin import WeixinChannel  # noqa: E402


ACCOUNT_ID = "smoke-chat-personas-account"
SENDER_ID = "smoke-chat-personas-sender"
SECOND_SENDER_ID = "smoke-chat-personas-second-sender"
GROUP_A = "smoke-chat-personas-group-a"
GROUP_B = "smoke-chat-personas-group-b"
GROUP_DEFAULT = "smoke-chat-personas-group-default"

PERSONAL_MARKER = "persona-smoke: personal voice"
SECOND_PERSONAL_MARKER = "persona-smoke: second personal voice"
GROUP_A_MARKER = "persona-smoke: group alpha voice"
GROUP_B_MARKER = "persona-smoke: group beta voice"
BOUNDARY_REPLY = "persona-smoke: offline fixed reply"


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


def _raw_message(
    message_id: str,
    group_id: str,
    text: str,
    sender_id: str = SENDER_ID,
) -> dict:
    return {
        "from_user_id": sender_id,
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
    sender_id: str = SENDER_ID,
) -> str:
    previous_count = len(server.messages)
    normalized = channel.normalize(
        _raw_message(message_id, group_id, text, sender_id=sender_id), ACCOUNT_ID, persist=False,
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
        if outgoing.get("to_user_id") != sender_id:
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
                config.operations_file.parent.mkdir(parents=True, exist_ok=True)
                config.operations_file.write_text(
                    "Temporary smoke-test operations SOP.\n", encoding="utf-8",
                )
                channel = WeixinChannel(config)
                channel.accounts.write({"accounts": {ACCOUNT_ID: {
                    "accountId": ACCOUNT_ID,
                    "token": f"fixture-token-{ACCOUNT_ID}",
                    "baseUrl": base_url,
                }}})

                from G4W.agents.controller import ConductorSession, sender_id_safe

                class BoundaryAgent:
                    def __init__(self, controller, sender_id):
                        self.llmclient = SimpleNamespace(backend=SimpleNamespace(history=[]))
                        self.llmclients = []
                        self.is_running = False
                        self.G4W_active_binding = {}
                        self.G4W_input_context = {}
                        self.G4W_system_prompt_provider = lambda agent: controller.build_system_prompt(
                            sender_id, agent=agent,
                        )
                        self.prompt_calls = []

                    def put_task(self, prompt, source):
                        system_prompt = self.G4W_system_prompt_provider(self)
                        self.prompt_calls.append({
                            "systemPrompt": system_prompt,
                            "turnPrompt": str(prompt),
                            "source": source,
                            "activeBinding": deepcopy(self.G4W_active_binding),
                        })
                        result = queue.Queue()
                        result.put({"turn": 1, "done": BOUNDARY_REPLY})
                        return result

                class BoundarySession(ConductorSession):
                    def __init__(self, controller, sender_id):
                        self.controller = controller
                        self.sender_id = sender_id
                        self.lock = threading.RLock()
                        self.state_lock = threading.RLock()
                        self.runtime_dir = (
                            controller.config.conversations_dir / sender_id_safe(sender_id) / "runtime"
                        )
                        self.history_file = controller.conversations.clean_history_path(sender_id)
                        self.agent = BoundaryAgent(controller, sender_id)
                        self.last_turn = 1
                        self.active_round_id = ""
                        self.active_delivery_kind = "plain_reply"
                        self.active_binding = {}
                        self.round_user_intervened = False
                        self.last_delivery_kind = "plain_reply"
                        self.last_user_intervened = False
                        self.cancelled_rounds = set()
                        self._ensure_intervention_state()

                service = G4WService(config, channel=channel, session_factory=BoundarySession)

                default_view = _replay(
                    service, channel, server, "persona-default-view", GROUP_DEFAULT, "/角色",
                )
                if "当前会话未设置自定义角色" not in default_view:
                    raise AssertionError(f"unconfigured session did not use default behavior: {default_view!r}")

                second_default_view = _replay(
                    service,
                    channel,
                    server,
                    "persona-second-default-view",
                    "",
                    "/角色",
                    sender_id=SECOND_SENDER_ID,
                )
                if "当前会话未设置自定义角色" not in second_default_view:
                    raise AssertionError(
                        "the second unconfigured session did not use default behavior: "
                        f"{second_default_view!r}"
                    )

                personal_set = _replay(
                    service, channel, server, "persona-personal-set", "",
                    f"/角色 set {PERSONAL_MARKER}",
                )
                second_personal_set = _replay(
                    service,
                    channel,
                    server,
                    "persona-second-personal-set",
                    "",
                    f"/角色 set {SECOND_PERSONAL_MARKER}",
                    sender_id=SECOND_SENDER_ID,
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
                    (second_personal_set, SECOND_PERSONAL_MARKER),
                    (group_a_set, GROUP_A_MARKER),
                    (group_b_set, GROUP_B_MARKER),
                ):
                    if marker not in response:
                        raise AssertionError(f"/角色 set did not confirm {marker!r}: {response!r}")

                personal = service.chat_personas.get(ACCOUNT_ID, SENDER_ID, group_id="")
                second_personal = service.chat_personas.get(
                    ACCOUNT_ID, SECOND_SENDER_ID, group_id="",
                )
                group_a = service.chat_personas.get(ACCOUNT_ID, SENDER_ID, group_id=GROUP_A)
                group_b = service.chat_personas.get(ACCOUNT_ID, SENDER_ID, group_id=GROUP_B)
                scoped_values = {
                    "personal": _persona_text(personal),
                    "second-personal": _persona_text(second_personal),
                    "group-a": _persona_text(group_a),
                    "group-b": _persona_text(group_b),
                }
                for scope, own_marker, other_markers in (
                    ("personal", PERSONAL_MARKER,
                     (SECOND_PERSONAL_MARKER, GROUP_A_MARKER, GROUP_B_MARKER)),
                    ("second-personal", SECOND_PERSONAL_MARKER,
                     (PERSONAL_MARKER, GROUP_A_MARKER, GROUP_B_MARKER)),
                    ("group-a", GROUP_A_MARKER,
                     (PERSONAL_MARKER, SECOND_PERSONAL_MARKER, GROUP_B_MARKER)),
                    ("group-b", GROUP_B_MARKER,
                     (PERSONAL_MARKER, SECOND_PERSONAL_MARKER, GROUP_A_MARKER)),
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
                second_personal_view = _replay(
                    service,
                    channel,
                    server,
                    "persona-second-personal-view",
                    "",
                    "/角色",
                    sender_id=SECOND_SENDER_ID,
                )
                if SECOND_PERSONAL_MARKER not in second_personal_view:
                    raise AssertionError(
                        "the second sender's /角色 view returned the wrong scope: "
                        f"{second_personal_view!r}"
                    )

                prompt_cases = (
                    ("personal", "persona-production-personal", SENDER_ID, "", PERSONAL_MARKER,
                     (SECOND_PERSONAL_MARKER, GROUP_A_MARKER, GROUP_B_MARKER)),
                    ("second-personal", "persona-production-second-personal", SECOND_SENDER_ID, "",
                     SECOND_PERSONAL_MARKER, (PERSONAL_MARKER, GROUP_A_MARKER, GROUP_B_MARKER)),
                    ("group-a", "persona-production-group-a", SENDER_ID, GROUP_A, GROUP_A_MARKER,
                     (PERSONAL_MARKER, SECOND_PERSONAL_MARKER, GROUP_B_MARKER)),
                    ("group-b", "persona-production-group-b", SENDER_ID, GROUP_B, GROUP_B_MARKER,
                     (PERSONAL_MARKER, SECOND_PERSONAL_MARKER, GROUP_A_MARKER)),
                    ("default", "persona-production-default", SENDER_ID, GROUP_DEFAULT, "",
                     (PERSONAL_MARKER, SECOND_PERSONAL_MARKER, GROUP_A_MARKER, GROUP_B_MARKER)),
                )
                for scope, message_id, sender_id, group_id, own_marker, other_markers in prompt_cases:
                    message_text = f"ordinary message for {scope} prompt capture"
                    response = _replay(
                        service,
                        channel,
                        server,
                        message_id,
                        group_id,
                        message_text,
                        sender_id=sender_id,
                    )
                    if response != BOUNDARY_REPLY:
                        raise AssertionError(
                            f"ordinary message for {scope!r} did not receive the fixed reply: {response!r}"
                        )
                    session = service.controller.sessions.get(sender_id)
                    calls = getattr(getattr(session, "agent", None), "prompt_calls", [])
                    if not calls:
                        raise AssertionError(f"ordinary message for {scope!r} did not reach put_task")
                    captured = calls[-1]
                    prompt = captured["systemPrompt"]
                    if captured["activeBinding"].get("groupId") != group_id:
                        raise AssertionError(
                            f"ordinary message for {scope!r} used the wrong event binding: "
                            f"{captured['activeBinding']!r}"
                        )
                    if message_text not in captured["turnPrompt"]:
                        raise AssertionError(f"ordinary message for {scope!r} was lost before put_task")
                    if own_marker and own_marker not in prompt:
                        raise AssertionError(f"system prompt did not use {scope!r} role: {prompt!r}")
                    if any(marker in prompt for marker in other_markers):
                        raise AssertionError(f"system prompt leaked another role into {scope!r}: {prompt!r}")
                    if not own_marker and "# 当前会话专属角色" in prompt:
                        raise AssertionError("an unconfigured session received a custom-role prompt")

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
                ) or SECOND_PERSONAL_MARKER not in _persona_text(
                    service.chat_personas.get(ACCOUNT_ID, SECOND_SENDER_ID, group_id="")
                ) or GROUP_B_MARKER not in _persona_text(
                    service.chat_personas.get(ACCOUNT_ID, SENDER_ID, group_id=GROUP_B)
                ):
                    raise AssertionError("resetting group A changed another persona scope")
            finally:
                server.shutdown()
                server_thread.join()

    print(
        "PASS: /角色 view/set/reset dispatched through G4WService for two senders; personal "
        "and group scopes stay isolated; unconfigured sessions use the default prompt; "
        "controller prompts use the active binding (no model call)"
    )


if __name__ == "__main__":
    main()
