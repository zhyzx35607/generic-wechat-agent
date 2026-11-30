from datetime import time, timezone

import pytest

from G4W.core.scheduler import QuietHours, ScheduledStore, parse_due_at
from G4W.core.storage import EventStore
from G4W.knowledge.local import LocalKnowledge


class Clock:
    now = 100_000.0

    def __call__(self):
        return self.now


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan"), True])
def test_due_timestamp_requires_finite_numeric_non_bool(value):
    with pytest.raises(ValueError):
        parse_due_at(value)


@pytest.mark.parametrize(("start", "end", "hour", "expected"), [
    (22, 7, 23, True), (22, 7, 6, True), (22, 7, 7, False),
    (22, 7, 21, False), (9, 17, 12, True), (9, 17, 17, False),
])
def test_quiet_hours_interval_and_boundaries(start, end, hour, expected):
    from datetime import datetime
    quiet = QuietHours(time(start), time(end), timezone.utc)
    timestamp = datetime(2026, 1, 2, hour, tzinfo=timezone.utc).timestamp()
    assert quiet.contains(timestamp) is expected


def test_scheduler_quiet_window_retains_due_and_delivers_once(tmp_path):
    clock = Clock()
    store = ScheduledStore(tmp_path / "schedule.json", clock=clock)
    events = EventStore(tmp_path / "events.json")
    store.create("binding", "sender", "follow up", clock.now - 1)
    quiet = QuietHours(time(0), time(12), timezone.utc)
    assert store.emit_due(events, quiet_hours=quiet) == 0
    assert not events.pending()
    clock.now = 100_000.0 + 12 * 3600
    assert store.emit_due(events, quiet_hours=quiet) == 1
    assert store.emit_due(events, quiet_hours=quiet) == 0
    assert len(events.pending()) == 1


def test_recurring_schedule_skips_missed_periods_without_duplicate_burst(tmp_path):
    clock = Clock()
    store = ScheduledStore(tmp_path / "schedule.json", clock=clock)
    events = EventStore(tmp_path / "events.json")
    job = store.create("binding", "sender", "weekly", clock.now - 1, recurrence_seconds=100)
    assert store.emit_due(events) == 1
    clock.now += 10_000
    assert store.emit_due(events) == 1
    assert store.list_for("binding")[0]["id"] == job["id"]
    assert len(events.pending()) == 2
    assert store.list_for("binding")[0]["dueAt"] > clock.now


def test_local_knowledge_replaces_update_and_erases_all_matching_documents(tmp_path):
    index = LocalKnowledge(tmp_path)
    index.upsert("manual", "Old secret procedure with enough searchable characters.")
    index.upsert("manual", "New public procedure with enough searchable characters.")
    index.upsert("extra", "New public procedure copied into a second note.")
    assert index.search("Old secret") == []
    index.upsert("manual", "New public procedure with enough searchable characters.")
    assert not index.search("Old secret")
    assert len(index.search("public procedure")) == 2
    assert index.forget("public") == 2
    assert not index.search("public")


def test_local_knowledge_rejects_fts_operator_injection(tmp_path):
    index = LocalKnowledge(tmp_path)
    index.upsert("guide", "Useful safe text that is long enough for ingestion.")
    assert index.search('" OR *') == []


def test_local_knowledge_validation_rejects_bad_documents(tmp_path):
    index = LocalKnowledge(tmp_path)
    with pytest.raises(ValueError):
        index.upsert("../", "short")
    with pytest.raises(ValueError):
        index.upsert("x" * 241, "valid but excessively named document " * 2)
