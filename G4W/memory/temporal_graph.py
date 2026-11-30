"""Local, time-aware facts. Intervals are UTC epoch seconds, start inclusive."""

from __future__ import annotations

import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

DAY = 86400
DEFAULT_EXCLUSIVE = frozenset({
    "city", "current_city", "residence", "sleep_time", "wake_time",
    "schedule", "target_project", "current_project", "timezone", "preferred_language",
    "居住城市", "当前居住城市", "作息时间", "目标项目",
})


@dataclass(frozen=True)
class Fact:
    id: int
    subject: str
    predicate: str
    object: str
    confidence: float
    valid_from: float
    valid_until: float | None
    source_turn_id: str | None
    status: str
    importance: float
    hits: int


class TemporalGraph:
    """Run range lookups independently of the vector index and diary."""

    def __init__(self, path, *, clock=time.time, exclusive_predicates=None):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.create_function("casefold", 1, lambda value: (value or "").casefold())
        self._lock = threading.RLock()
        self.clock = clock
        self.exclusive = frozenset(
            item.strip().casefold() for item in (
                DEFAULT_EXCLUSIVE if exclusive_predicates is None else exclusive_predicates
            )
        )
        with self._db:
            self._db.executescript("""
                PRAGMA secure_delete = ON;
                CREATE TABLE IF NOT EXISTS temporal_facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    subject TEXT NOT NULL, predicate TEXT NOT NULL, object TEXT NOT NULL,
                    confidence REAL NOT NULL, valid_from REAL NOT NULL, valid_until REAL,
                    source_turn_id TEXT, status TEXT NOT NULL DEFAULT 'active',
                    strength REAL NOT NULL DEFAULT 1, last_hit REAL NOT NULL,
                    hits INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS facts_subject_predicate_time
                    ON temporal_facts(subject, predicate, valid_from, valid_until);
                CREATE INDEX IF NOT EXISTS facts_validity ON temporal_facts(valid_from, valid_until);
            """)

    def close(self):
        with self._lock:
            self._db.close()

    @staticmethod
    def _timestamp(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("Expected a finite UTC epoch timestamp")
        return float(value)

    @staticmethod
    def _text(value, field):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be nonempty text")
        return value.strip()

    @staticmethod
    def _importance(row, at):
        age = max(0, at - row["last_hit"])
        return row["confidence"] * math.exp(-age / (DAY * row["strength"]))

    def _fact(self, row, at):
        values = dict(row)
        values.pop("strength")
        values.pop("last_hit")
        values["importance"] = self._importance(row, at)
        return Fact(**values)

    def add_fact(
        self, subject, predicate, object, *, confidence=1.0,
        valid_from=None, valid_until=None, source_turn_id=None,
    ):
        subject = self._text(subject, "subject")
        predicate = self._text(predicate, "predicate").casefold()
        object = self._text(object, "object")
        if source_turn_id is not None:
            source_turn_id = self._text(source_turn_id, "source_turn_id")
        confidence = self._timestamp(confidence)
        if not 0 <= confidence <= 1:
            raise ValueError("Confidence must be between 0 and 1")
        now = self._timestamp(self.clock())
        start = now if valid_from is None else self._timestamp(valid_from)
        end = None if valid_until is None else self._timestamp(valid_until)
        if end is not None and end <= start:
            raise ValueError("valid_until must be later than valid_from")

        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            # Equal values also update rather than creating duplicate current facts.
            lane = "subject = ? AND predicate = ?"
            key = (subject, predicate)
            if predicate not in self.exclusive:
                lane += " AND object = ?"
                key += (object,)
            next_fact = self._db.execute(
                f"""SELECT min(valid_from) FROM temporal_facts
                    WHERE {lane} AND valid_from > ?""", (*key, start),
            ).fetchone()[0]
            status = "active"
            if next_fact is not None and (end is None or next_fact <= end):
                end, status = next_fact, "superseded"
            self._db.execute(
                f"""UPDATE temporal_facts SET valid_until = ?, status = 'superseded'
                    WHERE {lane} AND valid_from <= ?
                    AND (valid_until IS NULL OR valid_until >= ?)""", (start, *key, start, start),
            )
            cursor = self._db.execute(
                """INSERT INTO temporal_facts
                    (subject, predicate, object, confidence, valid_from, valid_until,
                     source_turn_id, status, last_hit)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (subject, predicate, object, confidence, start, end, source_turn_id, status, start),
            )
            row = self._db.execute("SELECT * FROM temporal_facts WHERE id = ?", (cursor.lastrowid,)).fetchone()
            return self._fact(row, now)

    def _select(self, subject, predicate, *, at, current):
        clauses, params = [], []
        if subject is not None:
            clauses.append("subject = ?")
            params.append(self._text(subject, "subject"))
        if predicate is not None:
            clauses.append("predicate = ?")
            params.append(self._text(predicate, "predicate").casefold())
        if current:
            clauses.append("valid_from <= ? AND (valid_until IS NULL OR valid_until > ?)")
            params.extend((at, at))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM temporal_facts" + where + " ORDER BY valid_from, id", params,
            ).fetchall()
        facts = [self._fact(row, at) for row in rows]
        if current:
            facts.sort(key=lambda fact: (-fact.importance, -fact.valid_from, -fact.id))
        return facts

    def current(self, subject=None, predicate=None, *, at=None):
        """Only facts whose validity interval contains at, ranked by importance."""
        return self._select(subject, predicate, at=self._timestamp(self.clock() if at is None else at), current=True)

    def history(self, subject=None, predicate=None):
        return self._select(subject, predicate, at=self._timestamp(self.clock()), current=False)

    def reinforce(self, fact_id):
        now = self._timestamp(self.clock())
        with self._lock, self._db:
            result = self._db.execute(
                """UPDATE temporal_facts SET strength = min(strength + 1, 90),
                   last_hit = ?, hits = hits + 1 WHERE id = ? AND valid_from <= ?
                   AND (valid_until IS NULL OR valid_until > ?)""", (now, fact_id, now, now),
            )
            return result.rowcount == 1

    def forget(self, topic):
        """Hard-delete every version mentioning topic, including source turn IDs."""
        topic = self._text(topic, "topic").casefold()
        with self._lock, self._db:
            result = self._db.execute(
                """DELETE FROM temporal_facts WHERE instr(casefold(subject), ?) OR
                   instr(casefold(predicate), ?) OR instr(casefold(object), ?) OR
                   instr(casefold(source_turn_id), ?)""", (topic,) * 4,
            )
            return result.rowcount
