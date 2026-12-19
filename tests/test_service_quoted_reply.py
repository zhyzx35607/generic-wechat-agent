import threading
import sys
from types import ModuleType
from pathlib import Path

import pytest

from G4W.core.config import Config
from G4W.core.service import G4WService, QUOTE_UNAVAILABLE_REPLY, group_trigger_allows
from G4W.wechat.weixin import WeixinChannel


class RecordingChannel:
    def __init__(self):
        self.sent = []

    def send_text(self, sender_id, text, context_token, **kwargs):
        self.sent.append({
            "senderId": sender_id,
            "text": text,
            "contextToken": context_token,
            **kwargs,
        })
        return {"deliveredText": text}

    def send_file(self, sender_id, file_path, context_token, **kwargs):
        self.sent.append({
            "senderId": sender_id,
            "filePath": str(file_path),
            "contextToken": context_token,
            "kind": "file",
            **kwargs,
        })
        return {"filePath": str(file_path)}


class RecordingSession:
    def __init__(self, _controller, _sender_id):
        self.active_round_id = ""
        self.state_lock = threading.RLock()
        self.invocations = []
        self.interventions = []
        self.last_turn = 1
        self.last_delivery_kind = "plain_reply"
        self.last_user_intervened = False

    def run(self, prompt, **kwargs):
        self.invocations.append({"prompt": prompt, **kwargs})
        return "模型答复"

    def try_intervene(self, event, binding=None):
        self.interventions.append((event, binding))
        return {"accepted": False}


def make_service(tmp_path):
    channel = RecordingChannel()
    sessions = []

    def session_factory(controller, sender_id):
        session = RecordingSession(controller, sender_id)
        sessions.append(session)
        return session

    service = G4WService(
        Config(
            state_dir=tmp_path / "state",
            shared_memory_root=tmp_path / "sop",
            workspace_root=tmp_path,
            checkin_enabled=False,
        ),
        channel=channel,
        session_factory=session_factory,
    )
    return service, channel, sessions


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
    try:
        yield make_service(tmp_path)
    finally:
        if "G4W.agents.handlers" not in previously_loaded:
            sys.modules.pop("G4W.agents.handlers", None)


def inbound(message_id, text, quoted_message, context_token=None):
    return {
        "accountId": "account-1",
        "senderId": "sender-1",
        "contextToken": context_token or f"token-{message_id}",
        "messageId": message_id,
        "text": text,
        "quotedMessage": quoted_message,
        "receivedAt": "2026-12-14T01:00:00+00:00",
    }


@pytest.mark.parametrize("authored_text", ["My reply", ""], ids=["with-body", "quote-only"])
def test_unreadable_quote_is_sent_without_running_a_session(service_runtime, authored_text):
    service, channel, sessions = service_runtime
    service._enqueue_inbound(inbound("unreadable", authored_text, {"text": "", "senderId": ""}))

    service.process_events()
    service.deliver_outbox()

    assert sessions == []
    assert [message["text"] for message in channel.sent] == [QUOTE_UNAVAILABLE_REPLY]
    event = service.events.find_by_dedupe_key("wechat.user_message:account-1:unreadable")
    assert event["status"] == "done"
    outgoing = service.outbox.store.read()["messages"]
    assert len(outgoing) == 1
    assert outgoing[0]["status"] == "sent"
    assert outgoing[0]["source"] == "quote_unavailable"


def test_readable_quote_context_stays_with_its_message(service_runtime):
    service, channel, sessions = service_runtime
    service._enqueue_inbound(inbound(
        "quoted",
        "My reply",
        {"text": "Quoted words", "senderId": "quoted-sender", "messageId": "quoted-id"},
    ))
    service.process_events()
    service.deliver_outbox()
    service._enqueue_inbound(inbound("ordinary", "Ordinary message", None))
    service.process_events()
    service.deliver_outbox()

    assert len(sessions) == 1
    assert [call["prompt"] for call in sessions[0].invocations] == ["My reply", "Ordinary message"]
    quoted_context, ordinary_context = [call["event_context"] for call in sessions[0].invocations]
    assert "Quoted words" in quoted_context
    assert '"authoredText": "My reply"' in quoted_context
    assert "Quoted words" not in ordinary_context
    assert "quoted-id" not in ordinary_context
    assert [message["text"] for message in channel.sent] == ["模型答复", "模型答复"]


def test_command_binding_forwards_quoted_message(service_runtime):
    service, _, _ = service_runtime
    captured = {}

    def capture_command(binding, text):
        captured["binding"] = binding
        captured["text"] = text
        return "翻译已处理"

    service.commands.execute = capture_command
    quote = {"text": "Quoted words", "title": "Quote summary", "messageId": "quoted-id"}
    service._enqueue_inbound(
        inbound("quoted-command", "/翻译 中文", quote) | {"groupId": "group-1"}
    )

    service.process_events()

    assert captured["text"] == "/翻译 中文"
    assert captured["binding"]["groupId"] == "group-1"
    assert captured["binding"]["quotedMessage"] == quote


def test_session_markdown_export_is_persisted_and_sent_to_current_group(service_runtime):
    service, channel, _ = service_runtime
    service.conversations.append(
        "sender-1", "User", "当前群聊记录。", "2026-12-14T09:00:00+08:00",
        account_id="account-1", group_id="group-1",
    )
    service.conversations.append(
        "sender-1", "User", "其他群聊记录。", "2026-12-14T09:01:00+08:00",
        account_id="account-1", group_id="group-2",
    )
    service.conversations.append(
        "sender-1", "User", "私聊记录。", "2026-12-14T09:02:00+08:00",
        account_id="account-1",
    )
    binding_key = service.conversations.binding_key("account-1", "sender-1")
    service.deferred.add(binding_key, "sender-1", "此前暂存的回复")
    service._enqueue_inbound(
        inbound("session-export", "/导出会话 最近10条", None) | {"groupId": "group-1"}
    )

    service.process_events()

    queued = service.outbox.store.read()["messages"]
    assert [item["kind"] for item in queued] == ["text", "file"]
    assert queued[0]["deferredPrefix"]
    assert queued[1]["groupId"] == "group-1"
    export_path = Path(queued[1]["filePath"])
    assert export_path.is_relative_to(service.config.state_dir.resolve())
    exported = export_path.read_text(encoding="utf-8")
    assert "当前群聊记录" in exported
    assert "其他群聊记录" not in exported
    assert "私聊记录" not in exported

    service.deliver_outbox()

    assert len(channel.sent) == 2
    assert channel.sent[0]["text"]
    assert channel.sent[1]["kind"] == "file"
    assert channel.sent[1]["senderId"] == "sender-1"
    assert channel.sent[1]["contextToken"] == "token-session-export"
    assert channel.sent[1]["filePath"] == str(export_path)
    assert export_path.exists()


def test_unreadable_quote_does_not_defer_a_busy_round_reply(service_runtime):
    service, channel, sessions = service_runtime
    session = service.controller.session("sender-1")
    with session.state_lock:
        session.active_round_id = "round-active"
    service.conversations.bind("account-1", "sender-1", "token-active")
    service.outbox.prepare(
        service.conversations.binding_key("account-1", "sender-1"),
        "sender-1",
        "token-active",
        "活动轮次的回复",
        dedupe_key="active-round-reply",
        round_id="round-active",
        turn=1,
        round_final=False,
    )
    service.outbox.prepare(
        service.conversations.binding_key("account-1", "sender-1"),
        "sender-1",
        "token-old",
        "更早一轮未送达的回复",
        dedupe_key="older-round-reply",
        round_id="round-older",
        turn=1,
    )

    service._enqueue_inbound(inbound("busy-unreadable", "My reply", {"text": "", "senderId": ""}))

    messages = service.outbox.store.read()["messages"]
    active_reply, older_reply = messages
    assert active_reply["status"] == "pending"
    assert active_reply["roundId"] == "round-active"
    assert older_reply["status"] == "deferred"
    assert older_reply["roundId"] == "round-older"
    assert session.active_round_id == "round-active"
    assert session.interventions == []
    assert session.invocations == []

    service.process_events()
    service.deliver_outbox()

    assert channel.sent[0]["text"] == "活动轮次的回复"
    assert len(channel.sent) == 2
    assert QUOTE_UNAVAILABLE_REPLY in channel.sent[1]["text"]
    assert "更早一轮未送达的回复" in channel.sent[1]["text"]
    assert "活动轮次的回复" not in channel.sent[1]["text"]
    assert channel.sent[0]["round_id"] == "round-active"
    assert channel.sent[1]["source"] == "quote_unavailable"
    assert sessions == [session]


@pytest.mark.parametrize(
    ("message", "entry", "allowed"),
    [
        ({"text": "普通消息"}, {"trigger_mode": "always"}, True),
        ({"text": "please HELP"}, {"trigger_mode": "keyword", "wake_words": ["help"]}, True),
        ({"text": "普通消息"}, {"trigger_mode": "keyword", "wake_words": ["help"]}, False),
        ({"text": "普通消息", "quotedMessage": {"text": "引用内容"}}, {"trigger_mode": "reply"}, True),
        ({"text": "普通消息", "quotedMessage": None}, {"trigger_mode": "reply"}, False),
        ({"text": "普通消息", "quotedMessage": {"text": "引用内容"}}, {"trigger_mode": "mention"}, False),
        ({"text": "普通消息", "quotedMessage": {"text": "help"}}, {"trigger_mode": "keyword", "wake_words": ["help"]}, False),
        ({"text": "小助手你好"}, {"trigger_mode": "mention", "bot_alias": "小助手"}, True),
        ({"text": "普通消息", "botMentioned": True}, {"trigger_mode": "mention"}, True),
        ({"text": "普通消息"}, {"trigger_mode": "mention"}, False),
        ({"text": "小助手你好"}, {"trigger_mode": "disabled", "bot_alias": "小助手"}, False),
        ({"text": "HELP"}, {"enabled": False, "trigger_mode": "always"}, False),
    ],
)
def test_group_trigger_modes(message, entry, allowed):
    assert group_trigger_allows(message, entry) is allowed


def test_group_trigger_only_filters_configured_groups_and_keeps_bookkeeping(service_runtime):
    service, _, _ = service_runtime
    service.group_triggers.upsert(
        "configured-room",
        {"trigger_mode": "keyword", "wake_words": ["help"]},
    )

    ignored = inbound("ignored-group-message", "今天工作代码调试", None) | {
        "groupId": "configured-room",
    }
    service._enqueue_inbound(ignored)

    binding_key = service.conversations.binding_key("account-1", "sender-1")
    assert service.conversations.get_binding(binding_key) is not None
    assert service.wechat_maintenance.store.read()["senders"]["sender-1"]["lastUserText"] == "今天工作代码调试"
    assert service.events.find_by_dedupe_key(
        "wechat.user_message:account-1:ignored-group-message"
    ) is None
    assert [item["text"] for item in service.group_messages.list_for_group("account-1", "configured-room")] == [
        "今天工作代码调试",
    ]

    matching = inbound("matching-group-message", "I need HELP", None) | {
        "groupId": "configured-room",
    }
    service._enqueue_inbound(matching)
    assert service.events.find_by_dedupe_key(
        "wechat.user_message:account-1:matching-group-message"
    ) is not None

    unconfigured = inbound("unconfigured-group-message", "ordinary text", None) | {
        "groupId": "other-room",
    }
    service._enqueue_inbound(unconfigured)
    private = inbound("private-message", "ordinary text", None)
    service._enqueue_inbound(private)
    assert service.events.find_by_dedupe_key(
        "wechat.user_message:account-1:unconfigured-group-message"
    ) is not None
    assert service.events.find_by_dedupe_key(
        "wechat.user_message:account-1:private-message"
    ) is not None


def test_group_trigger_commands_use_event_group_without_persisting_it(service_runtime):
    service, _, _ = service_runtime
    service._enqueue_inbound(inbound("group-a-command", "/群唤醒 keyword 猫", None) | {
        "groupId": "room-a",
    })
    service._enqueue_inbound(inbound("group-b-command", "/群唤醒 always", None) | {
        "groupId": "room-b",
    })

    binding_key = service.conversations.binding_key("account-1", "sender-1")
    binding = service.conversations.get_binding(binding_key)
    assert "groupId" not in binding
    assert [event["payload"]["groupId"] for event in service.events.pending()] == ["room-a", "room-b"]

    service.process_events(limit=2)

    assert service.group_triggers.get("room-a")["trigger_mode"] == "keyword"
    assert service.group_triggers.get("room-a")["wake_words"] == ["猫"]
    assert service.group_triggers.get("room-b")["trigger_mode"] == "always"
    assert "groupId" not in service.conversations.get_binding(binding_key)
    assert service.group_messages.list_for_group("account-1", "room-a") == []
    assert service.group_messages.list_for_group("account-1", "room-b") == []


def test_commands_attachments_and_resource_pickup_bypass_group_trigger_gate(service_runtime):
    service, _, _ = service_runtime
    service.group_triggers.upsert("quiet-room", {"trigger_mode": "disabled"})

    service.resource_pickup.create_link("入门手册", "", "manual-key", "https://example.com/manual")
    service._enqueue_inbound(inbound("resource-pickup", "manual-key", None) | {
        "groupId": "quiet-room",
    })
    assert service.events.find_by_dedupe_key("wechat.user_message:account-1:resource-pickup") is None
    assert any(item["source"] == "resource_pickup" for item in service.outbox.store.read()["messages"])

    service._enqueue_inbound(inbound("stop-command", "/stop", None) | {
        "groupId": "quiet-room",
    })
    assert any(item["source"] == "command" for item in service.outbox.store.read()["messages"])

    service._enqueue_inbound(inbound("help-command", "/help", None) | {
        "groupId": "quiet-room",
    })
    assert service.events.find_by_dedupe_key(
        "wechat.user_message:account-1:help-command"
    ) is not None

    service._enqueue_inbound(inbound("attachment-message", "see attached", None) | {
        "groupId": "quiet-room",
        "savedAttachments": [{"kind": "image", "fileName": "image.png"}],
    })
    assert service.events.find_by_dedupe_key(
        "wechat.user_message:account-1:attachment-message"
    ) is not None


def test_poll_retries_message_when_event_dispatch_fails(service_runtime, monkeypatch):
    service, _, _ = service_runtime
    channel = WeixinChannel(service.config)
    channel.accounts.write({"accounts": {"account-1": {
        "accountId": "account-1",
        "token": "offline-token",
        "baseUrl": "http://ilink.invalid",
    }}})
    service.channel = channel
    raw = {
        "from_user_id": "sender-1",
        "message_id": "retry-after-dispatch-failure",
        "message_type": 1,
        "context_token": "context-retry",
        "item_list": [{"type": 1, "text_item": {"text": "请介绍一下你的功能"}}],
    }
    poll_count = 0

    class StopPolling(BaseException):
        pass

    def post(_base_url, endpoint, _token, payload, _timeout, **_kwargs):
        nonlocal poll_count
        assert endpoint == "ilink/bot/getupdates"
        poll_count += 1
        if poll_count == 3:
            raise StopPolling
        if payload["get_updates_buf"]:
            return {"ret": 0, "msgs": [], "get_updates_buf": "cursor-1"}
        return {"ret": 0, "msgs": [raw], "get_updates_buf": "cursor-1"}

    dispatch_attempts = []
    original_enqueue = service._enqueue_inbound

    def enqueue_once_fails(message):
        dispatch_attempts.append(message["messageId"])
        if len(dispatch_attempts) == 1:
            raise RuntimeError("temporary event-store failure")
        return original_enqueue(message)

    monkeypatch.setattr("G4W.wechat.weixin._post", post)
    monkeypatch.setattr("G4W.core.service.time.sleep", lambda _seconds: None)
    monkeypatch.setattr(service, "_enqueue_inbound", enqueue_once_fails)

    with pytest.raises(StopPolling):
        service._poll_updates_loop()

    event = service.events.find_by_dedupe_key(
        "wechat.user_message:account-1:retry-after-dispatch-failure"
    )
    assert dispatch_attempts == ["retry-after-dispatch-failure"] * 2
    assert event is not None
    assert event["payload"]["text"] == "请介绍一下你的功能"
    assert channel.runtime.read()["sync"]["account-1"] == "cursor-1"
