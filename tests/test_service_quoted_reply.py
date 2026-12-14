import threading
import sys
from types import ModuleType

import pytest

from G4W.core.config import Config
from G4W.core.service import G4WService, QUOTE_UNAVAILABLE_REPLY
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
