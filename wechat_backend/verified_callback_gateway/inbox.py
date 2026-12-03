"""Durable, idempotent reservation of authenticated WeChat callback events.

The callback endpoint calls :meth:`AuthenticatedEventInbox.reserve` only after
signature verification and, for encrypted callbacks, decryption and recipient
verification have succeeded.  A successful return means the reservation has
committed to SQLite and it is safe to send the platform acknowledgement.

Events without a platform ``MsgId`` use a stable digest of their canonical JSON
representation as an explicit fallback identity.  This makes retries of the
same ID-less event idempotent, while acknowledging the platform's lack of a
distinct delivery identifier for those message types.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any


_MSG_ID_KEYS = ("MsgId", "msgid", "msg_id", "message_id")
_MSG_TYPE_KEYS = ("MsgType", "msgtype", "msg_type", "message_type")


@dataclass(frozen=True, slots=True)
class Reservation:
    """The durable inbox row created or found for an authenticated event."""

    event_id: int
    identity: str
    inserted: bool


class InboxError(RuntimeError):
    """Raised when an event cannot be safely serialized or persisted."""


class AuthenticatedEventInbox:
    """A small SQLite inbox with atomic, cross-thread/process deduplication.

    Each operation opens its own connection.  SQLite's ``BEGIN IMMEDIATE``
    transaction and unique indexes serialize concurrent retries even when
    several app instances point at the same database file.
    """

    def __init__(self, database_path: str | os.PathLike[str], *, busy_timeout: float = 10.0):
        self.path = os.fspath(database_path)
        if not self.path:
            raise ValueError("database_path must not be empty")
        self.busy_timeout = max(0.1, float(busy_timeout))
        self._closed = False
        self._state_lock = threading.RLock()
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        with self._state_lock:
            if self._closed:
                raise InboxError("inbox is closed")
        connection = sqlite3.connect(
            self.path,
            timeout=self.busy_timeout,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout * 1000)}")
        connection.execute("PRAGMA synchronous = FULL")
        return connection

    def _initialize(self) -> None:
        # `:memory:` databases are connection-local, so fail rather than claim
        # restart-safe durability for an inbox that would vanish after each call.
        if self.path == ":memory:":
            raise ValueError("use a file-backed SQLite database for restart-safe inbox storage")
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS authenticated_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    identity TEXT NOT NULL UNIQUE,
                    identity_kind TEXT NOT NULL CHECK (identity_kind IN ('msgid', 'fallback')),
                    platform_msg_id TEXT,
                    msg_type TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    received_at REAL NOT NULL,
                    reserved_at REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'processed')),
                    processed_at REAL
                )
                """
            )
            columns = {
                str(row["name"])
                for row in db.execute("PRAGMA table_info(authenticated_events)")
            }
            if "status" not in columns:
                db.execute(
                    """ALTER TABLE authenticated_events
                       ADD COLUMN status TEXT NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'processed'))"""
                )
            if "processed_at" not in columns:
                db.execute(
                    "ALTER TABLE authenticated_events ADD COLUMN processed_at REAL"
                )
            db.execute(
                """CREATE UNIQUE INDEX IF NOT EXISTS authenticated_events_msgid
                   ON authenticated_events(platform_msg_id)
                   WHERE platform_msg_id IS NOT NULL"""
            )
            db.execute("DROP INDEX IF EXISTS authenticated_events_pending")
            db.execute(
                """CREATE INDEX authenticated_events_pending
                   ON authenticated_events(status, event_id)"""
            )

    @staticmethod
    def identity_for(event: Mapping[str, Any]) -> tuple[str, str, str | None]:
        """Return (identity, identity_kind, platform_msg_id) for an event."""
        if not isinstance(event, Mapping):
            raise TypeError("event must be a mapping")
        platform_msg_id: str | None = None
        for key in _MSG_ID_KEYS:
            value = event.get(key)
            if value is not None and str(value).strip():
                platform_msg_id = str(value).strip()
                break
        if platform_msg_id is not None:
            return f"msgid:{platform_msg_id}", "msgid", platform_msg_id

        canonical = _canonical_json(event)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return f"fallback:sha256:{digest}", "fallback", None

    def reserve(
        self,
        event: Mapping[str, Any],
        *,
        received_at: float | None = None,
    ) -> Reservation:
        """Atomically reserve an authenticated event, returning its identity.

        The first delivery's payload is retained. A duplicate returns the same
        row with ``inserted=False``; callers can acknowledge either result only
        after this method returns successfully.
        """
        identity, identity_kind, platform_msg_id = self.identity_for(event)
        payload_json = _canonical_json(event)
        msg_type = ""
        for key in _MSG_TYPE_KEYS:
            value = event.get(key)
            if value is not None:
                msg_type = str(value)
                break
        timestamp = time.time() if received_at is None else float(received_at)
        reserved_at = time.time()

        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """INSERT OR IGNORE INTO authenticated_events
                   (identity, identity_kind, platform_msg_id, msg_type,
                    payload_json, received_at, reserved_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (identity, identity_kind, platform_msg_id, msg_type, payload_json, timestamp, reserved_at),
            )
            inserted = db.execute("SELECT changes()").fetchone()[0] == 1
            row = db.execute(
                "SELECT event_id, identity FROM authenticated_events WHERE identity = ?",
                (identity,),
            ).fetchone()
            if row is None:
                # A conflicting platform ID under an alternate identity should
                # be impossible through this implementation, but fail closed
                # if an existing database was modified or has legacy rows.
                row = db.execute(
                    "SELECT event_id, identity FROM authenticated_events WHERE platform_msg_id = ?",
                    (platform_msg_id,),
                ).fetchone()
            if row is None:
                raise InboxError("reservation failed without a matching durable row")
            db.execute("COMMIT")
            return Reservation(int(row["event_id"]), str(row["identity"]), inserted)
        except Exception as exc:
            try:
                db.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            if isinstance(exc, (InboxError, TypeError, ValueError)):
                raise
            raise InboxError("failed to durably reserve authenticated event") from exc
        finally:
            db.close()

    def pending_events(self, *, limit: int = 100) -> list[dict[str, Any]]:
        """Return durable events awaiting handler consumption, in arrival order.

        This read is intentionally separate from callback acknowledgement: the
        HTTP callback can acknowledge immediately after reservation, while bot
        handlers independently poll this durable inbox.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 10000:
            raise ValueError("limit must be an integer from 1 to 10000")
        with closing(self._connect()) as db:
            rows = db.execute(
                """SELECT event_id, identity, identity_kind, platform_msg_id,
                          msg_type, payload_json, received_at, reserved_at
                   FROM authenticated_events WHERE status = 'pending'
                   ORDER BY event_id LIMIT ?""",
                (limit,),
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            result.append(
                {
                    "event_id": int(row["event_id"]),
                    "id": int(row["event_id"]),
                    "identity": str(row["identity"]),
                    "identity_kind": str(row["identity_kind"]),
                    "platform_msg_id": row["platform_msg_id"],
                    "msg_type": str(row["msg_type"]),
                    "payload": json.loads(row["payload_json"]),
                    "received_at": float(row["received_at"]),
                    "reserved_at": float(row["reserved_at"]),
                }
            )
        return result

    # Concise alias for consumers which treat the inbox as a queue-like read.
    pending = pending_events

    def mark_processed(self, event_id: int, *, processed_at: float | None = None) -> bool:
        """Mark one durably reserved event consumed by its bot handler.

        Returns ``True`` only when this call changed a pending row. Consumers
        should call it after their handler has completed successfully.
        """
        if isinstance(event_id, bool) or not isinstance(event_id, int) or event_id < 1:
            raise ValueError("event_id must be a positive integer")
        completed = time.time() if processed_at is None else float(processed_at)
        if not math.isfinite(completed):
            raise ValueError("processed_at must be finite")
        with closing(self._connect()) as db:
            cursor = db.execute(
                """UPDATE authenticated_events SET status = 'processed', processed_at = ?
                   WHERE event_id = ? AND status = 'pending'""",
                (completed, event_id),
            )
            return cursor.rowcount == 1

    def close(self) -> None:
        """Prevent future operations; SQLite connections are operation-scoped."""
        with self._state_lock:
            self._closed = True

    def __enter__(self) -> "AuthenticatedEventInbox":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise InboxError("event must contain only finite JSON-compatible values") from exc


__all__ = ["AuthenticatedEventInbox", "InboxError", "Reservation"]
