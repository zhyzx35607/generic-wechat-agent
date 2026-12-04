from __future__ import annotations

import csv
import io
import json
import re
import threading
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from G4W.core.storage import JsonStore


_FAQ_FIELDS = {"category", "question", "keywords", "answer", "source_url", "effective_date"}
_IMPORT_LIMIT = 5000


class FAQCatalog:
    """A small persisted FAQ list with draft, published, and archived entries."""

    def __init__(self, state_dir: str | Path) -> None:
        self._store = JsonStore(Path(state_dir) / "faq-handoff.json", {"entries": []})
        self._lock = threading.RLock()

    def list_entries(self, status: str | None = None) -> list[dict[str, Any]]:
        if status is not None and status not in {"draft", "published", "archived"}:
            raise ValueError("status must be draft, published, or archived")
        with self._lock:
            entries = self._store.read().get("entries", [])
            return [dict(entry) for entry in entries if status is None or entry.get("status") == status]

    def create_entry(self, values: dict[str, Any]) -> dict[str, Any]:
        entry = self._validated_fields(values)
        now = datetime.now().isoformat(timespec="seconds")
        entry.update({"id": uuid.uuid4().hex, "status": "draft", "created_at": now, "updated_at": now})
        with self._lock:
            state = self._store.read()
            state.setdefault("entries", []).append(entry)
            self._store.write(state)
        return dict(entry)

    def edit_entry(self, entry_id: str, values: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(values, dict) or not values or set(values) - _FAQ_FIELDS:
            raise ValueError("provide one or more editable FAQ fields")
        with self._lock:
            state = self._store.read()
            entry = self._find_entry(state, entry_id)
            updated = self._validated_fields({**entry, **values})
            entry.update(updated)
            if entry.get("status") == "archived":
                entry["status"] = "draft"
            entry["updated_at"] = datetime.now().isoformat(timespec="seconds")
            self._store.write(state)
            return dict(entry)

    def publish_entry(self, entry_id: str) -> dict[str, Any]:
        with self._lock:
            state = self._store.read()
            entry = self._find_entry(state, entry_id)
            self._validated_fields(entry)
            if entry.get("status") == "archived":
                raise ValueError("archived FAQs must be edited before they can be published")
            entry["status"] = "published"
            entry["updated_at"] = datetime.now().isoformat(timespec="seconds")
            self._store.write(state)
            return dict(entry)

    def archive_entry(self, entry_id: str) -> dict[str, Any]:
        with self._lock:
            state = self._store.read()
            entry = self._find_entry(state, entry_id)
            entry["status"] = "archived"
            entry["updated_at"] = datetime.now().isoformat(timespec="seconds")
            self._store.write(state)
            return dict(entry)

    def import_entries(self, source: str | bytes | Path | list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Import FAQ rows from CSV or JSON as drafts, validating the batch first."""
        rows = self._import_rows(source)
        if not rows or len(rows) > _IMPORT_LIMIT:
            raise ValueError(f"import must contain between 1 and {_IMPORT_LIMIT} FAQs")
        entries = [self._new_draft(row) for row in rows]
        with self._lock:
            state = self._store.read()
            state.setdefault("entries", []).extend(entries)
            self._store.write(state)
        return [dict(entry) for entry in entries]

    def match(self, text: str) -> dict[str, Any]:
        """Return the best currently published FAQ and its confidence label."""
        query = _normalize(text)
        if not query:
            return {"faq": None, "score": 0.0, "confidence": "none"}
        today = date.today().isoformat()
        candidates = [
            entry for entry in self.list_entries("published")
            if str(entry.get("effective_date", "")) <= today
        ]
        if not candidates:
            return {"faq": None, "score": 0.0, "confidence": "none"}

        scored = [(self._score(query, entry), entry) for entry in candidates]
        score, faq = max(scored, key=lambda item: item[0])
        confidence = "high" if score >= 0.72 else "low"
        return {"faq": dict(faq), "score": round(score, 3), "confidence": confidence}

    @staticmethod
    def _score(query: str, entry: dict[str, Any]) -> float:
        question = _normalize(entry.get("question", ""))
        if query == question:
            return 1.0
        if min(len(query), len(question)) >= 3 and (query in question or question in query):
            return 0.92

        keywords = [_normalize(value) for value in entry.get("keywords", [])]
        keyword_hits = [value for value in keywords if len(value) >= 2 and value in query]
        if keyword_hits:
            coverage = min(1.0, len(keyword_hits) / max(1, len(keywords)))
            return 0.78 + coverage * 0.18

        query_terms = _terms(query)
        entry_terms = _terms(" ".join([question, *keywords]))
        if not query_terms or not entry_terms:
            return 0.0
        overlap = len(query_terms & entry_terms)
        return overlap / len(query_terms | entry_terms)

    @staticmethod
    def _find_entry(state: dict[str, Any], entry_id: str) -> dict[str, Any]:
        for entry in state.get("entries", []):
            if entry.get("id") == entry_id:
                return entry
        raise KeyError(f"FAQ entry not found: {entry_id}")

    @staticmethod
    def _validated_fields(values: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(values, dict):
            raise ValueError("FAQ fields must be an object")
        fields = {name: values.get(name) for name in _FAQ_FIELDS}
        text_limits = {"category": 100, "question": 500, "answer": 4000, "source_url": 1000}
        for name, limit in text_limits.items():
            value = str(fields.get(name) or "").strip()
            if not value or len(value) > limit or any(
                ord(char) < 32 and char not in "\n\t" for char in value
            ):
                raise ValueError(f"{name} must contain 1 to {limit} printable characters")
            fields[name] = value
        parsed = urlparse(fields["source_url"])
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("source_url must be an absolute HTTP or HTTPS URL")
        date_value = str(fields.get("effective_date") or "")
        try:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_value) is None:
                raise ValueError
            effective_date = date.fromisoformat(date_value)
        except ValueError as error:
            raise ValueError("effective_date must use YYYY-MM-DD format") from error
        fields["effective_date"] = effective_date.isoformat()
        keywords = fields.get("keywords") or []
        if isinstance(keywords, str):
            keywords = _split_keywords(keywords)
        if not isinstance(keywords, list):
            raise ValueError("keywords must be a list of phrases")
        normalized_keywords = []
        for keyword in keywords:
            value = str(keyword or "").strip()
            if value and value not in normalized_keywords:
                if len(value) > 100:
                    raise ValueError("each keyword must be at most 100 characters")
                normalized_keywords.append(value)
        fields["keywords"] = normalized_keywords
        return fields

    @classmethod
    def _new_draft(cls, values: dict[str, Any]) -> dict[str, Any]:
        entry = cls._validated_fields(values)
        now = datetime.now().isoformat(timespec="seconds")
        entry.update({"id": uuid.uuid4().hex, "status": "draft", "created_at": now, "updated_at": now})
        return entry

    @staticmethod
    def _import_rows(source: str | bytes | Path | list[dict[str, Any]]) -> list[dict[str, Any]]:
        if isinstance(source, list):
            rows = source
        else:
            if isinstance(source, Path):
                text = source.read_text(encoding="utf-8-sig")
            elif isinstance(source, bytes):
                text = source.decode("utf-8-sig")
            elif isinstance(source, str):
                is_json = source.lstrip().startswith(("[", "{"))
                candidate = Path(source) if "\n" not in source and not is_json else None
                text = candidate.read_text(encoding="utf-8-sig") if candidate and candidate.is_file() else source
            else:
                raise ValueError("import source must be CSV/JSON text, a path, or a list of FAQ objects")
            stripped = text.lstrip()
            if stripped.startswith("[") or stripped.startswith("{"):
                payload = json.loads(text)
                rows = payload.get("entries", []) if isinstance(payload, dict) else payload
            else:
                reader = csv.DictReader(io.StringIO(text, newline=""))
                if not reader.fieldnames or any(not str(name or "").strip() for name in reader.fieldnames):
                    raise ValueError("CSV needs a header row")
                rows = []
                for raw in reader:
                    row = {str(key).strip(): str(value or "").strip() for key, value in raw.items() if key}
                    if "keywords" in row:
                        row["keywords"] = _split_keywords(row["keywords"])
                    rows.append(row)
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError("JSON import must be an array of FAQ objects or an object with an entries array")
        return rows


def _normalize(value: Any) -> str:
    return re.sub(r"[\W_]+", "", str(value or "").casefold(), flags=re.UNICODE)


def _terms(value: str) -> set[str]:
    terms = set(re.findall(r"[a-z0-9]+", value))
    chinese = re.findall(r"[\u3400-\u9fff]+", value)
    for phrase in chinese:
        terms.update(phrase[index:index + 2] for index in range(max(1, len(phrase) - 1)))
        if len(phrase) == 1:
            terms.add(phrase)
    return terms


def _split_keywords(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,，;；|]", value) if part.strip()]
