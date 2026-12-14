import threading
import sys
from types import ModuleType

import pytest

from G4W.core.config import Config
from G4W.core.service import G4WService
from G4W.wechat.commands import parse_command
from G4W.wechat.weixin import WeixinChannel


class RecordingChannel:
    def __init__(self):
        self.sent = []

    def send_text(self, sender_id, text, context_token, **kwargs):
        self.sent.append({"senderId": sender_id, "text": text, "contextToken": context_token, **kwargs})
        return {"deliveredText": text}


class RecordingSession:
    def __init__(self, _controller, _sender_id):
        self.active_round_id = ""
        self.state_lock = threading.RLock()


@pytest.fixture
def service_runtime(tmp_path, monkeypatch):
    previously_loaded = set(sys.modules)
    for module_name, symbol_name in (("agent_loop", "StepOutcome"), ("ga", "GenericAgentHandler")):
        module = ModuleType(module_name)
        setattr(module, symbol_name, type(symbol_name, (), {}))
        monkeypatch.setitem(sys.modules, module_name, module)
    monkeypatch.setattr(
        "G4W.agents.workers.WorkerManager._migrate_flat_worker_runs",
        lambda _manager: None,
    )
    service = G4WService(
        Config(
            state_dir=tmp_path / "state",
            shared_memory_root=tmp_path / "sop",
            workspace_root=tmp_path,
            checkin_enabled=False,
        ),
        channel=RecordingChannel(),
        session_factory=RecordingSession,
    )
    try:
        yield service
    finally:
        if "G4W.agents.handlers" not in previously_loaded:
            sys.modules.pop("G4W.agents.handlers", None)


def test_exact_chinese_reset_command_is_parsed_but_embedded_text_is_not():
    assert parse_command("重置上下文") == ("重置上下文", "")
    assert parse_command(" /重置上下文 ") == ("重置上下文", "")
    assert parse_command("请告诉我重置上下文是什么意思") is None


def test_incoming_wechat_reset_command_only_resets_that_sender(service_runtime):
    service = service_runtime
    service.conversations.append("sender-a", "User", "old question", "2026-12-01T09:00:00+08:00")
    service.conversations.append("sender-a", "Assistant", "old answer", "2026-12-01T09:00:01+08:00")
    service.conversations.append("sender-b", "User", "other sender question", "2026-12-01T09:01:00+08:00")
    service.conversations.append("sender-b", "Assistant", "other sender answer", "2026-12-01T09:01:01+08:00")
    channel = WeixinChannel(service.config)
    message = channel.normalize(
        {
            "from_user_id": "sender-a",
            "message_id": "reset-context",
            "context_token": "context-a",
            "item_list": [{"type": 1, "text_item": {"text": "重置上下文"}}],
        },
        "account-a",
    )

    service._enqueue_inbound(message)
    event = service.events.find_by_dedupe_key("wechat.user_message:account-a:reset-context")
    assert event["type"] == "wechat.command"

    service.process_events()

    assert service.conversations.recent("sender-a") == ""
    assert "old question" not in service.conversations.recent("sender-a")
    assert "other sender question" in service.conversations.recent("sender-b")
    assert "old question" in service.conversations.read_transcript("sender-a")
    command_reply = next(
        item for item in service.outbox.store.read()["messages"]
        if item.get("dedupeKey", "").startswith("command-reply:")
    )
    assert command_reply["messageSubtype"] == "context-reset-confirmation"
    service.conversations.append(
        "sender-a",
        "Assistant",
        command_reply["text"],
        "2026-12-01T09:00:02+08:00",
        subtype=command_reply["messageSubtype"],
        message_id=command_reply["id"],
    )
    assert service.conversations.sync_clean_history("sender-a")["messageCount"] == 0
    assert command_reply["text"] in service.conversations.read_transcript("sender-a")
