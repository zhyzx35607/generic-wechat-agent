from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from G4W.channels.adapters import CLIChannel, WebChatChannel, WebhookChannel, WeixinChannelAdapter
from G4W.channels.base import BaseChannel, ChannelRegistry, InboundMessage
from G4W.channels.journal import ChannelJournal
from G4W.channels.runtime import PersonalRuntime, due_at, fields
from G4W.core.config import Config
from G4W.web.app import create_app


def make_runtime(tmp_path, **kwargs):
    return PersonalRuntime(tmp_path / "state", **kwargs)


@pytest.mark.parametrize("bad", ["", "  ", "x" * 16001, None])
def test_inbound_message_rejects_invalid_text(bad):
    with pytest.raises((ValueError, TypeError)):
        InboundMessage(bad)


@pytest.mark.parametrize("bad_id", ["", " " * 2, "x" * 129])
def test_inbound_message_rejects_bad_ids(bad_id):
    with pytest.raises(ValueError):
        InboundMessage("hello", bad_id)


def test_inbound_is_immutable():
    message = InboundMessage("hello")
    with pytest.raises(AttributeError):
        message.text = "changed"


def test_protocol_detects_channel_adapter(tmp_path):
    runtime = make_runtime(tmp_path)
    channel = WebChatChannel(runtime)
    assert isinstance(channel, BaseChannel)


def test_registry_prevents_replacement(tmp_path):
    registry = ChannelRegistry()
    runtime = make_runtime(tmp_path)
    registry.register(WebChatChannel(runtime))
    with pytest.raises(ValueError):
        registry.register(WebChatChannel(runtime))


def test_registry_lookup_and_unknown(tmp_path):
    registry = ChannelRegistry()
    runtime = make_runtime(tmp_path)
    web = WebChatChannel(runtime)
    registry.register(web)
    assert registry.get("web") is web
    with pytest.raises(KeyError):
        registry.get("missing")


@pytest.mark.parametrize("value,count", [("a|b", 3), ("a|b|c|d", 3), (" |b|c", 3), ("a|" + "x"*1001 + "|c", 3)])
def test_form_fields_validate_count_and_content(value, count):
    with pytest.raises(ValueError):
        fields(value, count)


@pytest.mark.parametrize("value", ["", "bad", "2026-01-01T00:00", "nan", float("nan"), True])
def test_due_time_rejects_ambiguous_or_invalid(value):
    with pytest.raises(ValueError):
        due_at(value)


def test_due_time_accepts_explicit_timezone():
    expected = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
    assert due_at("2026-01-01T00:00:00Z") == expected


def test_channel_journal_cursor_and_idempotency(tmp_path):
    journal = ChannelJournal(tmp_path / "journal.sqlite", clock=lambda: 123.0)
    a = journal.append("chat", {"text": "hello"}, "receipt-1")
    b = journal.append("chat", {"text": "again"}, "receipt-1")
    assert a == b
    assert b["data"]["text"] == "hello"
    assert journal.events(after=a["id"]) == []


def test_journal_kind_filter_and_bounds(tmp_path):
    journal = ChannelJournal(tmp_path / "journal.sqlite")
    for i in range(5):
        journal.append("chat" if i % 2 else "reminder", {"n": i})
    assert len(journal.events(limit=2)) == 2
    assert len(journal.events(kinds=("reminder",))) == 3


def test_journal_forget_keeps_receipt_but_scrubs_content(tmp_path):
    journal = ChannelJournal(tmp_path / "journal.sqlite")
    row = journal.append("chat", {"text": "Remember Atlantis"}, "receipt")
    assert journal.forget("atlantis") == 1
    assert journal.receipt("receipt")["kind"] == "erased"
    assert journal.receipt("receipt")["data"] == {}
    assert journal.events(after=0) == [{"id": row["id"], "kind": "erased", "created_at": row["created_at"], "data": {}}]


def test_cross_channel_state_and_receipts(tmp_path):
    async def run():
        runtime = make_runtime(tmp_path)
        web, cli, hook = WebChatChannel(runtime), CLIChannel(runtime), WebhookChannel(runtime, "secret")
        await web.receive(InboundMessage("/remember me | city | Oslo", "web-1"))
        assert "Oslo" in (await cli.receive(InboundMessage("/recall me", "cli-1")))["reply"]
        assert hook.authenticated("Bearer secret")
        assert not hook.authenticated("Bearer wrong")
        assert hook.events() == []
        assert isinstance(WeixinChannelAdapter(runtime), BaseChannel)
        await runtime.stop()
    asyncio.run(run())


def test_chat_idempotency_returns_same_reply(tmp_path):
    async def run():
        runtime = make_runtime(tmp_path)
        first = await runtime.chat("web", InboundMessage("/remember me | city | Kyoto", "same"))
        second = await runtime.chat("web", InboundMessage("replayed different content", "same"))
        assert first["reply"] == second["reply"]
        assert second["duplicate"]
        assert len(runtime.graph.current()) == 1
        await runtime.stop()
    asyncio.run(run())


def test_chat_refuses_invalid_command_without_crashing(tmp_path):
    async def run():
        runtime = make_runtime(tmp_path)
        result = await runtime.chat("web", InboundMessage("/remember invalid", "bad"))
        assert "Could not complete" in result["reply"]
        await runtime.stop()
    asyncio.run(run())


def test_web_api_pages_security_headers_and_no_external_runtime(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    with TestClient(app) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert "WebChat" in response.text
        assert "content-security-policy" in response.headers
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/api/info").json()["mode"] == "offline"


def test_web_api_rejects_cross_origin(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    with TestClient(app) as client:
        assert client.get("/api/state", headers={"Origin": "https://other.example"}).status_code == 403


def test_browser_api_shared_memory_chat_and_recall(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    with TestClient(app) as client:
        saved = client.post("/api/memory", json={"subject": "owner", "predicate": "city", "object": "Lisbon"})
        assert saved.status_code == 201
        result = client.post("/api/chat", json={"text": "What city?", "message_id": "one"})
        assert "Lisbon" in result.json()["reply"]
        assert client.get("/api/state").json()["current"][0]["object"] == "Lisbon"


def test_web_api_deduplicates_message_ids(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    with TestClient(app) as client:
        a = client.post("/api/chat", json={"text": "/remember me | city | Rome", "message_id": "same"}).json()
        b = client.post("/api/chat", json={"text": "/forget me", "message_id": "same"}).json()
        assert a["reply"] == b["reply"]
        assert b["duplicate"]


@pytest.mark.parametrize("payload", [{}, {"text": ""}, {"text": "x"*16001}, {"text": "hi", "message_id": "x"*129}])
def test_web_api_validates_chat_payload(tmp_path, payload):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    with TestClient(app) as client:
        assert client.post("/api/chat", json=payload).status_code == 422


def test_access_token_protects_private_api(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"), access_token="local-secret")
    with TestClient(app) as client:
        assert client.get("/api/state").status_code == 401
        assert client.get("/api/state", headers={"Authorization": "Bearer local-secret"}).status_code == 200
        assert client.post("/api/memory", headers={"Authorization": "Bearer wrong"}, json={
            "subject": "owner", "predicate": "city", "object": "Rome",
        }).status_code == 401


def test_webhook_disabled_by_default(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"), webhook_token="")
    with TestClient(app) as client:
        assert client.post("/webhook/messages", json={"message_id": "m", "text": "hi"}).status_code == 404


def test_webhook_requires_valid_token_and_idempotency(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"), webhook_token="hook-key")
    headers = {"Authorization": "Bearer hook-key"}
    with TestClient(app) as client:
        body = {"message_id": "external-1", "text": "/remember me | city | Quito"}
        assert client.post("/webhook/messages", json=body).status_code == 401
        first = client.post("/webhook/messages", json=body, headers=headers).json()
        second = client.post("/webhook/messages", json={**body, "text": "different"}, headers=headers).json()
        assert first["reply"] == second["reply"]
        assert second["duplicate"]
        assert all(item["kind"] != "chat" for item in client.get("/webhook/events", headers=headers).json()["events"])


def test_events_route_cursor_and_sse_once(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    with TestClient(app) as client:
        client.post("/api/chat", json={"text": "hello", "message_id": "hello"})
        response = client.get("/api/stream?after=0&once=true")
        assert response.status_code == 200
        assert "data:" in response.text
        event = client.get("/api/events?after=1").json()["events"]
        assert event == []


def test_sse_endpoint_sets_event_stream(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    with TestClient(app) as client:
        response = client.get("/api/stream?once=true")
        assert response.headers["content-type"].startswith("text/event-stream")


def test_asset_routes_allow_only_known_assets(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    with TestClient(app) as client:
        assert client.get("/assets/console.js").status_code == 200
        assert client.get("/assets/console.css").status_code == 200
        assert client.get("/assets/../web/app.py").status_code in (404, 405)


def test_reminder_and_due_delivery_are_observable(tmp_path):
    runtime = make_runtime(tmp_path)
    job = runtime.schedule("drink water", runtime.clock() + 1000)
    assert job["status"] == "scheduled"
    assert runtime.tick() == 0
    runtime.schedules.cancel("local:owner", job["id"])
    assert runtime.tick() == 0


def test_reminder_api_rejects_missing_timezone_and_accepts_explicit(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    with TestClient(app) as client:
        payload = {"content": "check", "due_at": "2026-01-01T12:00"}
        assert client.post("/api/reminders", json=payload).status_code == 400
        payload["due_at"] = "2026-01-01T12:00:00Z"
        assert client.post("/api/reminders", json=payload).status_code == 201


def test_document_upload_search_and_workflow(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    with TestClient(app) as client:
        uploaded = client.post("/api/documents", json={"name": "notes.txt", "text": "Orchid grows in bright indirect sunlight."})
        assert uploaded.status_code == 201
        hits = client.get("/api/search?q=Orchid").json()["hits"]
        assert hits and "Orchid" in hits[0]["text"]
        run_id = client.post("/api/workflows", json={"query": "Orchid"}).json()["run_id"]
        assert client.get("/api/workflows/" + run_id).status_code == 200


def test_erasure_is_approval_gated_and_permanent(tmp_path):
    async def run():
        runtime = make_runtime(tmp_path)
        runtime.remember("me", "city", "Paris")
        await runtime.chat("web", InboundMessage("Paris", "erased-chat"))
        run_id = runtime.request_erasure("Paris")
        deadline = asyncio.get_running_loop().time() + 2
        while runtime.dag.snapshot(run_id)["status"] != "awaiting_approval":
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.01)
        assert runtime.dag.snapshot(run_id)["status"] == "awaiting_approval"
        assert runtime.graph.current()
        runtime.approve_erasure(run_id)
        while runtime.dag.snapshot(run_id)["status"] not in {"succeeded", "failed"}:
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.01)
        assert runtime.dag.snapshot(run_id)["status"] == "succeeded"
        assert runtime.graph.current() == []
        assert runtime.journal.receipt("chat:web:erased-chat")["kind"] == "erased"
        await runtime.stop()
    asyncio.run(run())


def test_erasure_approval_cannot_target_other_workflow(tmp_path):
    async def run():
        runtime = make_runtime(tmp_path)
        run_id = runtime.research("some topic")
        with pytest.raises(ValueError):
            runtime.approve_erasure(run_id)
        await runtime.stop()
    asyncio.run(run())


def test_topic_erasure_scrubs_memory_documents_timeline_reminders_and_journal(tmp_path):
    async def run():
        runtime = make_runtime(tmp_path, clock=lambda: 1764547200.0)
        runtime.remember("owner", "city", "Kowloon", source="turn-kowloon")
        runtime.knowledge.upsert("travel-plan", "The Kowloon museum is a local travel destination. Review the opening schedule and visit the exhibits.")
        runtime.timeline.write("2025-12-01", [{
            "id": "trip", "title": "Kowloon museum", "note": "Meet at Kowloon",
            "startAt": "2025-12-01T09:00:00+08:00", "endAt": "2025-12-01T10:00:00+08:00",
        }])
        runtime.schedule("Kowloon visit", 1764548200)
        await runtime.chat("web", InboundMessage("Kowloon", "trip-message"))
        run_id = runtime.request_erasure("Kowloon")
        deadline = asyncio.get_running_loop().time() + 2
        while runtime.dag.snapshot(run_id)["status"] != "awaiting_approval":
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.01)
        runtime.approve_erasure(run_id)
        while runtime.dag.snapshot(run_id)["status"] not in {"succeeded", "failed"}:
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.01)
        assert runtime.dag.snapshot(run_id)["status"] == "succeeded"
        assert runtime.graph.current() == []
        assert runtime.knowledge.search("Kowloon") == []
        assert runtime.timeline.read("2025-12-01")["events"] == []
        assert runtime.schedules.list_for("local:owner")[0]["status"] == "erased"
        assert runtime.journal.receipt("chat:web:trip-message")["data"] == {}
        await runtime.stop()
    asyncio.run(run())


def test_model_mode_requires_explicit_configuration(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    assert app.state.runtime.responder is None


def test_snapshot_has_all_console_observation_surfaces(tmp_path):
    runtime = make_runtime(tmp_path)
    state = runtime.snapshot()
    assert {"timeline", "current", "history", "workflows", "audit", "reminders"} <= state.keys()


def test_search_query_is_encoded_by_console_script():
    script = (Path(__file__).parents[1] / "G4W/assets/console/console.js").read_text()
    assert 'encodeURIComponent(form.get("query"))' in script
    assert 'textContent = text' in script


def test_console_contains_keyboard_shortcut_and_accessible_controls():
    html = (Path(__file__).parents[1] / "G4W/assets/console/index.html").read_text()
    assert "Shift + Enter" in html
    assert 'aria-label="Message"' in html or 'for="chat-input"' in html
    assert 'id="approval"' in html


def test_cli_channel_uses_durable_shared_journal(tmp_path):
    async def run():
        runtime = make_runtime(tmp_path)
        result = await CLIChannel(runtime).receive(InboundMessage("/remember me | city | Tallinn"))
        assert "Tallinn" in result["reply"]
        assert runtime.journal.events()[0]["data"]["channel"] == "cli"
        await runtime.stop()
    asyncio.run(run())


def test_recent_event_page_is_chronological_and_cursor_stable(tmp_path):
    from G4W.channels.journal import ChannelJournal

    journal = ChannelJournal(tmp_path / "recent.sqlite")
    for index in range(6):
        journal.append("chat", {"text": str(index)})
    assert [event["id"] for event in journal.events(recent=True, limit=3)] == [4, 5, 6]
    assert [event["id"] for event in journal.events(after=3, limit=3)] == [4, 5, 6]


def test_sse_honors_last_event_id_and_caps_cursor(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    with TestClient(app) as client:
        for index in range(2):
            client.post("/api/chat", json={"text": f"hello {index}", "message_id": str(index)})
        response = client.get("/api/stream?once=true", headers={"Last-Event-ID": "1"})
        assert "id: 2" in response.text
        assert "hello 0" not in response.text
        assert client.get("/api/events?after=999999999999999999999").status_code == 422


@pytest.mark.parametrize("value", ["2026-01-01", "2026-01-01T00:00"])
def test_reminder_api_rejects_timezone_less_iso_variants(tmp_path, value):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    with TestClient(app) as client:
        response = client.post("/api/reminders", json={"content": "check", "due_at": value})
        assert response.status_code == 400
        assert "timezone" in response.json()["detail"]


def test_memory_form_forgets_erase_activity_in_browser_journal(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"))
    runtime = app.state.runtime
    runtime.journal.append("reminder", {"text": "Book for Atlantis", "job_id": "x"}, "reminder:x")
    assert runtime.journal.forget("Atlantis") == 1
    event = runtime.journal.receipt("reminder:x")
    assert event["kind"] == "erased"
    assert event["data"] == {}


def test_webhook_events_bound_to_recent_webhook_activity(tmp_path):
    app = create_app(config=Config(state_dir=tmp_path / "state"), webhook_token="token")
    headers = {"Authorization": "Bearer token"}
    with TestClient(app) as client:
        client.post("/api/chat", json={"text": "private web", "message_id": "web-1"})
        client.post("/webhook/messages", headers=headers, json={"text": "hook", "message_id": "hook-1"})
        events = client.get("/webhook/events", headers=headers).json()["events"]
        assert events
        assert all(event["kind"] in {"reminder", "webhook.reply"} for event in events)
        assert all(event["data"].get("channel") != "web" for event in events)
