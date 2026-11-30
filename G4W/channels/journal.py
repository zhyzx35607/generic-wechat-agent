from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing


class ChannelJournal:
    """Durable event cursor and retry receipts shared by channel adapters."""

    def __init__(self, path, *, clock=time.time) -> None:
        self.path = path
        self.clock = clock
        with closing(self.connect()) as db, db:
            db.execute("PRAGMA secure_delete = ON")
            db.execute("""CREATE TABLE IF NOT EXISTS journal (
                id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
                created REAL NOT NULL, data TEXT NOT NULL, receipt TEXT UNIQUE
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS journal_kind ON journal(kind, id)")

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete = ON")
        return db

    def append(self, kind: str, data: dict, receipt: str | None = None) -> dict:
        with closing(self.connect()) as db, db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO journal(kind,created,data,receipt) VALUES (?,?,?,?)",
                (kind, self.clock(), json.dumps(data, ensure_ascii=False), receipt),
            )
            query, value = (
                ("SELECT * FROM journal WHERE id=?", cursor.lastrowid)
                if cursor.rowcount else ("SELECT * FROM journal WHERE receipt=?", receipt)
            )
            return self.public(db.execute(query, (value,)).fetchone())

    def receipt(self, key: str) -> dict | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM journal WHERE receipt=?", (key,)).fetchone()
            return self.public(row) if row else None

    def events(self, after=0, limit=100, *, kinds=(), recent=False) -> list[dict]:
        sql = "SELECT * FROM journal WHERE id>?"
        args = [after]
        if kinds:
            sql += " AND kind IN (" + ",".join("?" for _ in kinds) + ")"
            args.extend(kinds)
        with closing(self.connect()) as db:
            order = "DESC" if recent else "ASC"
            rows = db.execute(sql + f" ORDER BY id {order} LIMIT ?", [*args, min(100, max(1, limit))]).fetchall()
            return [self.public(row) for row in (reversed(rows) if recent else rows)]

    def forget(self, topic: str) -> int:
        # Remove chat excerpts containing the erased topic. Keep retry IDs so a
        # redelivered external message cannot silently recreate a deleted fact.
        folded = topic.strip().casefold()
        if not folded:
            raise ValueError("A topic is required.")
        count = 0
        with closing(self.connect()) as db, db:
            for row in db.execute("SELECT id,data,receipt FROM journal WHERE kind IN ('chat','webhook.reply','reminder')"):
                data = json.loads(row["data"])
                if not any(folded in str(data.get(key, "")).casefold() for key in ("text", "reply")):
                    continue
                count += 1
                if row["receipt"]:
                    db.execute(
                        "UPDATE journal SET kind='erased',data='{}' WHERE id=?", (row["id"],),
                    )
                else:
                    db.execute("DELETE FROM journal WHERE id=?", (row["id"],))
        return count

    @staticmethod
    def public(row) -> dict:
        return {"id": row["id"], "kind": row["kind"], "created_at": row["created"], "data": json.loads(row["data"])}
