import sys
import threading
from types import ModuleType

import pytest

from G4W.core.config import Config
from G4W.core.service import G4WService, group_trigger_allows


class _RecordingSession:
    def __init__(self, _controller, _sender_id):
        self.active_round_id = ""
        self.state_lock = threading.RLock()
        self.interventions = []

    def try_intervene(self, event, binding=None):
        self.interventions.append((event, binding))
        return {"accepted": False}


def _make_service(tmp_path):
    sessions = []

    def session_factory(controller, sender_id):
        session = _RecordingSession(controller, sender_id)
        sessions.append(session)
        return session

    service = G4WService(
        Config(
            state_dir=tmp_path / "state",
            shared_memory_root=tmp_path / "sop",
            workspace_root=tmp_path,
            checkin_enabled=False,
        ),
        session_factory=session_factory,
    )
    return service, sessions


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
        yield _make_service(tmp_path)
    finally:
        if "G4W.agents.handlers" not in previously_loaded:
            sys.modules.pop("G4W.agents.handlers", None)


def _inbound(message_id, text, quoted_message=None, context_token=None):
    return {
        "accountId": "account-1",
        "senderId": "sender-1",
        "contextToken": context_token or f"token-{message_id}",
        "messageId": message_id,
        "text": text,
        "quotedMessage": quoted_message,
        "receivedAt": "2026-12-14T01:00:00+00:00",
    }


@pytest.mark.parametrize(
    ("message", "entry", "allowed"),
    [
        (
            {"text": "普通消息", "mentionedUserIds": ["bot-id"], "botUserId": "bot-id"},
            {"trigger_mode": "mention"},
            True,
        ),
        (
            {
                "text": "普通消息",
                "mentionedUserIds": ["other-id", "bot-id"],
                "botUserId": "bot-id",
            },
            {"trigger_mode": "mention"},
            True,
        ),
        (
            {
                "text": "普通消息",
                "mentionedUserIds": ["bot-id", "other-id"],
                "botUserId": "bot-id",
            },
            {"trigger_mode": "mention"},
            True,
        ),
        (
            {
                "text": "小助手你好",
                "mentionedUserIds": ["other-id"],
                "botUserId": "bot-id",
                "botMentioned": True,
            },
            {"trigger_mode": "mention", "bot_alias": "小助手"},
            False,
        ),
        (
            {
                "text": "普通消息",
                "mentionedUserIds": ["other-id"],
                "botUserId": "bot-id",
                "quotedMessage": {"senderId": "bot-id", "text": "引用"},
            },
            {"trigger_mode": "mention"},
            False,
        ),
        (
            {
                "text": "普通消息",
                "mentionedUserIds": [],
                "botUserId": "bot-id",
                "quotedMessage": {"senderId": "bot-id", "text": "引用"},
            },
            {"trigger_mode": "mention"},
            True,
        ),
        (
            {
                "text": "普通消息",
                "botUserId": "bot-id",
                "quotedMessage": {"senderId": "other-id", "text": "@小助手"},
            },
            {"trigger_mode": "mention", "bot_alias": "小助手"},
            False,
        ),
        (
            {
                "text": "普通消息",
                "botUserId": "bot-id",
                "quotedMessage": {"senderId": "bot-id", "text": "引用"},
            },
            {"trigger_mode": "reply"},
            True,
        ),
        (
            {
                "text": "普通消息",
                "botUserId": "bot-id",
                "quotedMessage": {"senderId": "other-id", "text": "引用"},
            },
            {"trigger_mode": "reply"},
            False,
        ),
        (
            {
                "text": "普通消息",
                "mentionedUserIds": ["other-id"],
                "botUserId": "bot-id",
                "quotedMessage": {"senderId": "bot-id", "text": "引用"},
            },
            {"trigger_mode": "reply"},
            False,
        ),
    ],
)
def test_group_trigger_uses_structured_mentions_and_quote_author(message, entry, allowed):
    assert group_trigger_allows(message, entry) is allowed


@pytest.mark.parametrize(
    ("trigger_config", "message_text", "message_context"),
    [
        (
            {"trigger_mode": "keyword", "wake_words": ["help"]},
            "今天工作代码调试",
            {},
        ),
        (
            {"trigger_mode": "mention"},
            "今天工作代码调试",
            {
                "mentionedUserIds": ["other-id"],
                "botUserId": "bot-id",
                "botMentioned": True,
                "quotedMessage": {"senderId": "bot-id", "text": "@小助手"},
            },
        ),
    ],
)
def test_filtered_group_keeps_bookkeeping_without_touching_delivery(
    service_runtime, monkeypatch, trigger_config, message_text, message_context
):
    service, sessions = service_runtime
    service.group_triggers.upsert("quiet-room", trigger_config)
    service.conversations.bind("account-1", "sender-1", "token-live")
    binding_key = service.conversations.binding_key("account-1", "sender-1")
    session = service.controller.session("sender-1")
    with session.state_lock:
        session.active_round_id = "round-live"
    service.outbox.prepare(
        binding_key,
        "sender-1",
        "token-live",
        "活动回复",
        dedupe_key="active-reply",
        round_id="round-live",
        round_final=False,
    )
    service.outbox.prepare(
        binding_key,
        "sender-1",
        "token-live",
        "主动提醒",
        dedupe_key="proactive-reply",
        round_id="proactive-round",
        cancel_on_user_activity=True,
        source="checkin",
    )
    service.deferred.add(binding_key, "sender-1", "已有延迟回复")
    cancel_calls = []
    monkeypatch.setattr(
        service.controller,
        "cancel_active",
        lambda sender_id: cancel_calls.append(sender_id),
    )

    service._enqueue_inbound(
        _inbound("quiet-message", message_text, context_token="token-ignored")
        | {"groupId": "quiet-room"}
        | message_context
    )

    messages = service.outbox.store.read()["messages"]
    assert [item["status"] for item in messages] == ["pending", "pending"]
    assert [item["contextToken"] for item in messages] == ["token-live", "token-live"]
    assert cancel_calls == []
    assert session.active_round_id == "round-live"
    assert session.interventions == []
    assert sessions == [session]
    assert service.deferred.count("sender-1") == 1
    assert service.events.find_by_dedupe_key(
        "wechat.user_message:account-1:quiet-message"
    ) is None
    assert service.wechat_maintenance.store.read()["senders"]["sender-1"]["lastUserText"] == message_text


def test_event_payload_preserves_quote_metadata_and_empty_user_text(service_runtime):
    service, _ = service_runtime
    message = _inbound(
        "quote-metadata",
        "",
        {"text": "被引用的内容", "senderId": "quoted-user", "messageId": "quoted-id"},
    ) | {
        "groupId": "room-1",
        "mentionedUserIds": ["other-user", "other-user"],
        "botMentioned": False,
        "botUserId": "bot-id",
        "messageScenario": "reply",
    }

    service._enqueue_inbound(message)
    event = service.events.find_by_dedupe_key(
        "wechat.user_message:account-1:quote-metadata"
    )
    payload = event["payload"]
    assert payload["senderId"] == "sender-1"
    assert payload["groupId"] == "room-1"
    assert payload["userText"] == ""
    assert payload["quotedMessage"] == message["quotedMessage"]
    assert payload["mentionedUserIds"] == ["other-user"]
    assert payload["botMentioned"] is False
    assert payload["botUserId"] == "bot-id"
    assert payload["messageScenario"] == "reply"

    service._enqueue_inbound(_inbound("without-scenario", "ordinary text"))
    ordinary = service.events.find_by_dedupe_key(
        "wechat.user_message:account-1:without-scenario"
    )
    assert "messageScenario" not in ordinary["payload"]


@pytest.mark.parametrize(
    "quoted_message",
    [None, {"messageId": "quoted-1", "senderId": "quoted-user", "text": "引用内容"}],
)
def test_duplicate_message_does_not_repeat_side_effects(service_runtime, monkeypatch, quoted_message):
    service, _ = service_runtime
    binding_key = service.conversations.binding_key("account-1", "sender-1")
    service.conversations.bind("account-1", "sender-1", "token-before")
    service.outbox.prepare(
        binding_key,
        "sender-1",
        "token-before",
        "主动回复",
        dedupe_key="proactive-reply",
        cancel_on_user_activity=True,
        source="checkin",
    )
    cancellation_calls = []
    original_cancel = service.outbox.cancel_superseded_for_sender

    def cancel_once(sender_id):
        cancellation_calls.append(sender_id)
        return original_cancel(sender_id)

    monkeypatch.setattr(service.outbox, "cancel_superseded_for_sender", cancel_once)
    message = _inbound(
        "duplicate-message", "普通消息", quoted_message, context_token="token-after"
    )

    service._enqueue_inbound(message)
    service._enqueue_inbound(message | {"contextToken": "token-retry"})

    events = [
        event
        for event in service.events.store.read()["events"]
        if event.get("dedupeKey") == "wechat.user_message:account-1:duplicate-message"
    ]
    assert len(events) == 1
    assert cancellation_calls == ["sender-1"]
    assert service.outbox.store.read()["messages"][0]["status"] == "cancelled"


def test_duplicate_resource_pickup_claims_and_queues_once(service_runtime):
    service, _ = service_runtime
    service.resource_pickup.create_link("入门手册", "", "manual-key", "https://example.com/manual")
    message = _inbound("duplicate-resource", "manual-key")

    service._enqueue_inbound(message)
    service._enqueue_inbound(message)

    resource = service.resource_pickup.list_resources()[0]
    assert resource["claim_count"] == 1
    replies = [
        item
        for item in service.outbox.store.read()["messages"]
        if item.get("source") == "resource_pickup" and item.get("kind") == "text"
    ]
    assert len(replies) == 1
