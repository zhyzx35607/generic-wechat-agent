"""Persistent authorization for named tools; task payloads never grant authority."""

from __future__ import annotations

import hashlib
import math
import secrets
import sqlite3
import threading
import time
from enum import StrEnum
from pathlib import Path


class ToolLevel(StrEnum):
    READ_ONLY = "read_only"
    LOCAL_WRITE = "local_write"
    EXTERNAL_NOTIFY = "external_notify"
    DESTRUCTIVE = "destructive"


HIGH_RISK = frozenset({ToolLevel.EXTERNAL_NOTIFY, ToolLevel.DESTRUCTIVE})
DEFAULT_QUOTAS = {ToolLevel.EXTERNAL_NOTIFY: 10, ToolLevel.DESTRUCTIVE: 3}
_ANY_LEVEL = object()


class PolicyDenied(PermissionError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class ToolPolicy:
    def __init__(self, path, *, clock=time.time):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self.clock = clock
        with self._db:
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS tool_rules (
                    tool TEXT PRIMARY KEY, level TEXT NOT NULL, daily_quota INTEGER
                );
                CREATE TABLE IF NOT EXISTS tool_approvals (
                    digest TEXT PRIMARY KEY, tool TEXT NOT NULL, run_id TEXT NOT NULL,
                    step_id TEXT NOT NULL, expires REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tool_audit (
                    id INTEGER PRIMARY KEY, at REAL NOT NULL, day INTEGER NOT NULL,
                    tool TEXT NOT NULL, run_id TEXT NOT NULL, step_id TEXT NOT NULL,
                    level TEXT, decision TEXT NOT NULL, reason TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS tool_audit_quota ON tool_audit (tool, day, decision);
            """)

    def close(self):
        with self._lock:
            self._db.close()

    @staticmethod
    def _identifiers(*values):
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError("Tool, run and step identifiers must be nonempty strings")

    def register(self, tool, level, daily_quota=None):
        self._identifiers(tool)
        level = ToolLevel(level)
        if daily_quota is None:
            daily_quota = DEFAULT_QUOTAS.get(level)
        if daily_quota is not None and (type(daily_quota) is not int or daily_quota < 0):
            raise ValueError("Daily quota must be a nonnegative integer")
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            prior = self._db.execute("SELECT level FROM tool_rules WHERE tool = ?", (tool,)).fetchone()
            if prior is not None and prior["level"] != level:
                self._db.execute("DELETE FROM tool_approvals WHERE tool = ?", (tool,))
            self._db.execute(
                """INSERT INTO tool_rules VALUES (?, ?, ?)
                   ON CONFLICT(tool) DO UPDATE SET level = excluded.level, daily_quota = excluded.daily_quota""",
                (tool, level, daily_quota),
            )

    def level(self, tool):
        with self._lock:
            row = self._db.execute("SELECT level FROM tool_rules WHERE tool = ?", (tool,)).fetchone()
        return ToolLevel(row["level"]) if row else None

    @staticmethod
    def _digest(token):
        # Ignore malformed tokens instead of permitting untrusted values to break authorization.
        if not isinstance(token, str) or len(token) != 43 or not token.isascii():
            return None
        return hashlib.sha256(token.encode("ascii")).hexdigest()

    def issue_approval(self, tool, run_id, step_id, *, ttl=300):
        """Call from a trusted control plane, after reviewing immutable step arguments."""
        self._identifiers(tool, run_id, step_id)
        if isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or not math.isfinite(ttl) or ttl <= 0:
            raise ValueError("Approval TTL must be positive and finite")
        token = secrets.token_urlsafe(32)
        now = self.clock()
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            if self.level(tool) not in HIGH_RISK:
                raise ValueError("Only registered high-risk tools accept approvals")
            self._db.execute("DELETE FROM tool_approvals WHERE expires <= ?", (now,))
            self._db.execute(
                "INSERT INTO tool_approvals VALUES (?, ?, ?, ?, ?)",
                (self._digest(token), tool, run_id, step_id, now + ttl),
            )
        return token

    def authorize(self, tool, run_id, step_id, *, approval=None, expected_level=_ANY_LEVEL):
        """Consume an approval and a daily quota slot atomically on success."""
        self._identifiers(tool, run_id, step_id)
        now = self.clock()
        day = math.floor(now / 86400)
        digest = self._digest(approval)
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            rule = self._db.execute("SELECT * FROM tool_rules WHERE tool = ?", (tool,)).fetchone()
            reason = "allowed"
            if rule is None:
                reason = "unregistered_tool"
            elif expected_level is not _ANY_LEVEL and rule["level"] != expected_level:
                reason = "policy_changed"
            elif rule["level"] in HIGH_RISK and not self._db.execute(
                """SELECT 1 FROM tool_approvals WHERE digest = ? AND tool = ? AND run_id = ?
                   AND step_id = ? AND expires > ?""", (digest, tool, run_id, step_id, now),
            ).fetchone():
                reason = "approval_required"
            elif rule["daily_quota"] is not None:
                used = self._db.execute(
                    "SELECT count(*) FROM tool_audit WHERE tool = ? AND day = ? AND decision = 'allowed'",
                    (tool, day),
                ).fetchone()[0]
                if used >= rule["daily_quota"]:
                    reason = "quota_exhausted"

            if reason == "allowed" and rule["level"] in HIGH_RISK:
                self._db.execute("DELETE FROM tool_approvals WHERE digest = ?", (digest,))
            self._db.execute(
                """INSERT INTO tool_audit (at, day, tool, run_id, step_id, level, decision, reason)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (now, day, tool, run_id, step_id, rule["level"] if rule else None,
                 "allowed" if reason == "allowed" else "denied", reason),
            )
        if reason != "allowed":
            raise PolicyDenied(reason)
        return ToolLevel(rule["level"])

    def audit(self):
        with self._lock:
            return [dict(row) for row in self._db.execute("SELECT * FROM tool_audit ORDER BY id")]
