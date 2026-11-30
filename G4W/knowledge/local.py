"""SQLite-backed offline document index for local interactive channels."""

from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from unicodedata import normalize

from .ingest import chunk_text, validate_extracted_text
from .store import stable_doc_id


class LocalKnowledge:
    def __init__(self, root: str | Path):
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "knowledge.sqlite3"
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS documents (
                    name TEXT PRIMARY KEY, doc_id TEXT NOT NULL, title TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL, position INTEGER NOT NULL,
                    section TEXT NOT NULL, page INTEGER, text TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS chunk_search USING fts5(
                    text, tokenize='trigram'
                );
            """)

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            yield db

    def upsert(self, name: str, text: str, *, title: str | None = None) -> dict:
        name = normalize("NFC", name.strip())
        if not name or len(name) > 240:
            raise ValueError("document name must contain 1 to 240 characters")
        if len(text) > 1_000_000:
            raise ValueError("document is too large")
        quality = validate_extracted_text(text)
        if not quality["ok"]:
            raise ValueError(quality["reason"])
        chunks = chunk_text(text)
        doc_id = stable_doc_id(name, text)
        title = title or name
        with self._connect() as db:
            db.execute(
                "INSERT INTO documents VALUES (?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET doc_id=excluded.doc_id, title=excluded.title",
                (name, doc_id, title),
            )
            db.execute("DELETE FROM chunks WHERE name=?", (name,))
            db.execute("DELETE FROM chunk_search")
            db.executemany(
                "INSERT INTO chunks(name,position,section,page,text) VALUES (?,?,?,?,?)",
                ((name, index, chunk["section"], chunk["page"], chunk["text"])
                 for index, chunk in enumerate(chunks)),
            )
            db.executemany(
                "INSERT INTO chunk_search(rowid,text) VALUES (?,?)",
                ((row_id, value) for row_id, value in db.execute("SELECT id,text FROM chunks")),
            )
        return {"doc_id": doc_id, "title": title, "chunk_count": len(chunks)}

    def search(self, query: str, k: int = 5) -> list[dict]:
        query = query.strip()
        if not query or len(query) > 512:
            raise ValueError("query must contain 1 to 512 characters")
        terms = ['"' + term.replace('"', '""') + '"' for term in query.split() if len(term) >= 3]
        where = "c.id IN (SELECT rowid FROM chunk_search WHERE text MATCH ?)" if terms else "instr(lower(c.text), lower(?)) > 0"
        score = "0"
        with self._connect() as db:
            rows = db.execute(
                f"""SELECT d.doc_id, d.title, c.position, c.section, c.page, c.text, {score} AS rank
                FROM chunks c JOIN documents d ON c.name=d.name WHERE {where}
                ORDER BY rank, d.name, c.position LIMIT ?""",
                (" OR ".join(terms) if terms else query, max(0, min(50, int(k)))),
            ).fetchall()
        return [
            {"doc_id": doc_id, "chunk_id": f"{doc_id}:{position:04d}", "title": title,
             "section": section, "page": page, "text": text, "score": -rank}
            for doc_id, title, position, section, page, text, rank in rows
        ]

    def forget(self, topic: str) -> int:
        topic = topic.strip().casefold()
        if not topic:
            raise ValueError("topic is required")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            names = {
                name for name, title, text in db.execute(
                    "SELECT d.name, d.title, c.text FROM documents d JOIN chunks c USING(name)"
                )
                if any(topic in value.casefold() for value in (name, title, text))
            }
            if names:
                db.executemany("DELETE FROM chunks WHERE name=?", [(name,) for name in names])
                db.execute("DELETE FROM chunk_search")
                db.executemany(
                    "INSERT INTO chunk_search(rowid,text) VALUES (?,?)",
                    ((row_id, value) for row_id, value in db.execute("SELECT id,text FROM chunks")),
                )
                db.executemany("DELETE FROM documents WHERE name=?", [(name,) for name in names])
        return len(names)
