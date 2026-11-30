from dataclasses import asdict

import pytest

from G4W.memory.temporal_graph import DAY, TemporalGraph


class Clock:
    now = DAY

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def graph(clock, tmp_path):
    graph = TemporalGraph(tmp_path / "facts.db", clock=clock)
    yield graph
    graph.close()


@pytest.mark.parametrize("predicate", [
    "city", "current_city", "residence", "sleep_time", "wake_time", "schedule",
    "target_project", "current_project", "timezone", "preferred_language",
    "居住城市", "当前居住城市", "作息时间", "目标项目",
])
def test_default_exclusive_predicates(graph, clock, predicate):
    graph.add_fact("self", predicate, "old", source_turn_id="turn-a")
    clock.now += DAY
    graph.add_fact("self", predicate, "new", source_turn_id="turn-b")
    assert [f.object for f in graph.current("self", predicate)] == ["new"]
    old, new = graph.history("self", predicate)
    assert old.valid_until == new.valid_from == clock.now
    assert old.status == "superseded"
    assert old.source_turn_id == "turn-a"
    assert [f.object for f in graph.current("self", predicate, at=clock.now - 1)] == ["old"]


@pytest.mark.parametrize(("start", "end", "at", "found"), [
    (10, 20, 9, False), (10, 20, 10, True), (10, 20, 19, True),
    (10, 20, 20, False), (10, None, 30, True), (10, None, 9, False),
])
def test_validity_boundary(graph, start, end, at, found):
    graph.add_fact("self", "city", "studio", valid_from=start, valid_until=end)
    assert bool(graph.current(at=at)) is found


@pytest.mark.parametrize(("sequence", "as_of", "expected"), [
    ((30, 20, 10), 9, []), ((30, 20, 10), 10, ["10"]),
    ((30, 20, 10), 20, ["20"]), ((30, 20, 10), 30, ["30"]),
    ((10, 30, 20), 12, ["10"]), ((10, 30, 20), 22, ["20"]),
    ((20, 10, 30), 32, ["30"]), ((30, 10, 20), 32, ["30"]),
])
def test_out_of_order_inserts_never_overlap(graph, sequence, as_of, expected):
    for start in sequence:
        graph.add_fact("self", "city", str(start), valid_from=start)
    assert [f.object for f in graph.current(at=as_of)] == expected
    assert [(f.valid_from, f.valid_until) for f in graph.history()] == [(10, 20), (20, 30), (30, None)]


@pytest.mark.parametrize(("field", "value"), [
    ("subject", ""), ("subject", None), ("predicate", " "), ("object", ""),
    ("object", 9), ("confidence", -0.1), ("confidence", 1.1),
    ("confidence", float("nan")), ("confidence", True), ("valid_from", float("inf")),
    ("valid_until", float("-inf")), ("valid_until", DAY), ("source_turn_id", ""),
])
def test_validation_is_atomic(graph, field, value):
    args = {"subject": "self", "predicate": "city", "object": "studio"}
    with pytest.raises(ValueError):
        graph.add_fact(**(args | {field: value}))
    assert graph.history() == []


@pytest.mark.parametrize(("field", "value", "topic"), [
    ("subject", "Studio Café", "café"), ("object", "Mountain Café", "CAFÉ"),
    ("predicate", "StRaße", "STRASSE"), ("source_turn_id", "turn:Private", "private"),
    ("object", "一号测试主题", "测试"), ("object", "A 100% Value", "100%"),
])
def test_forget_unicode_and_literals(graph, field, value, topic):
    args = {"subject": "self", "predicate": "tag", "object": "sample", "source_turn_id": "reference"}
    graph.add_fact(**(args | {field: value}))
    kept = graph.add_fact("unrelated", "color", "cyan")
    assert graph.forget(topic) == 1
    assert graph.history() == [kept]
    assert graph.forget(topic) == 0


def test_full_evolution_erased_from_sqlite(tmp_path, clock):
    path = tmp_path / "facts.db"
    graph = TemporalGraph(path, clock=clock)
    graph.add_fact("self", "city", "SyntheticCairn", source_turn_id="erase-topic", valid_from=1)
    graph.add_fact("self", "city", "SyntheticField", source_turn_id="erase-topic", valid_from=2)
    assert graph.forget("erase-topic") == 2
    graph.close()
    with path.open("rb") as stream:
        data = stream.read()
    assert not any(text in data for text in (b"SyntheticCairn", b"SyntheticField", b"erase-topic"))
    reopened = TemporalGraph(path, clock=clock)
    assert reopened.history() == []
    reopened.close()


def test_repeated_same_value_updates_metadata(graph, clock):
    first = graph.add_fact("self", "interest", "music", confidence=0.2)
    clock.now += 60
    updated = graph.add_fact("self", "INTEREST", "music", confidence=0.8, source_turn_id="turn-new")
    multi = graph.add_fact("self", "interest", "sports")
    assert {f.id for f in graph.current()} == {updated.id, multi.id}
    assert graph.history()[0].id == first.id
    assert graph.history()[0].status == "superseded"


def test_same_timestamp_replaces_without_overlap(graph):
    first = graph.add_fact("self", "city", "old")
    second = graph.add_fact("self", "city", "new")
    assert graph.current() == [second]
    assert graph.history()[0].valid_until == first.valid_from


@pytest.mark.parametrize("newest_first", [True, False])
def test_fact_is_superseded_when_its_end_matches_transition(graph, newest_first):
    if newest_first:
        graph.add_fact("self", "city", "new", valid_from=20)
    old = graph.add_fact("self", "city", "old", valid_from=10, valid_until=20)
    if not newest_first:
        graph.add_fact("self", "city", "new", valid_from=20)
    historical = graph.current("self", "city", at=19)
    assert [(fact.id, fact.status) for fact in historical] == [(old.id, "superseded")]
    assert graph.current("self", "city", at=20)[0].object == "new"


def test_decay_and_reinforcement(graph, clock):
    early = graph.add_fact("self", "interest", "music", confidence=0.9)
    late = graph.add_fact("self", "interest", "sports", confidence=0.4)
    clock.now += DAY
    assert [f.id for f in graph.current()] == [early.id, late.id]
    assert graph.current()[0].importance == pytest.approx(0.9 / 2.718281828)
    assert graph.reinforce(late.id)
    assert graph.current()[0].importance == pytest.approx(0.4)
    clock.now += DAY
    assert graph.current()[0].hits == 1
    assert graph.current()[0].importance > graph.current()[1].importance
    assert not graph.reinforce(99999)


def test_custom_exclusivity_and_reopen(tmp_path, clock):
    path = tmp_path / "facts.db"
    graph = TemporalGraph(path, clock=clock, exclusive_predicates=["Custom"])
    graph.add_fact("self", "CUSTOM", "old", valid_from=1)
    graph.add_fact("self", "custom", "new", valid_from=2)
    graph.add_fact("self", "city", "first")
    graph.add_fact("neighbor", "city", "second")
    graph.add_fact("self", "city", "third")
    expected = [asdict(fact) for fact in graph.history()]
    graph.close()
    graph = TemporalGraph(path, clock=clock, exclusive_predicates=["Custom"])
    assert [asdict(fact) for fact in graph.history()] == expected
    assert graph.current("self", "custom")[0].object == "new"
    assert {f.object for f in graph.current("self", "city")} == {"first", "third"}
    graph.close()


def test_superseded_fact_cannot_be_reinforced(graph, clock):
    first = graph.add_fact("self", "city", "old")
    clock.now += DAY
    graph.add_fact("self", "city", "new", valid_until=clock.now + 1)
    assert not graph.reinforce(first.id)
    clock.now += 1
    assert not graph.current()
