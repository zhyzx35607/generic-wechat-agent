from __future__ import annotations

import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from G4W.core.storage import JsonStore


FOLLOW_UP_STATUSES = ("待跟进", "跟进中", "已完成")
DEFAULT_INVITATION = "欢迎评价本次体验。"


def _timestamp(value: str | float | int | None = None) -> str:
    if isinstance(value, (float, int)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromtimestamp(float(value), timezone.utc).isoformat(timespec="seconds")
        except ValueError:
            try:
                parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            except ValueError as error:
                raise ValueError("occurred_at must be an ISO timestamp or Unix time.") from error
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.isoformat(timespec="seconds")
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _text(value, label: str, limit: int, *, optional: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    result = value.strip()
    if not result and optional:
        return ""
    if not result or len(result) > limit or any(ord(char) < 32 and char not in "\n\t" for char in result):
        raise ValueError(f"{label} must contain between 1 and {limit} characters.")
    return result


class CustomerFeedbackStore:
    """Persist customer ratings and owner follow-up in the application state directory."""

    def __init__(self, state_dir: str | Path) -> None:
        root = Path(state_dir)
        self._feedback = JsonStore(root / "customer-feedback.json", {"feedback": []})
        self._settings = JsonStore(root / "customer-feedback-settings.json", {
            "invitation_text": DEFAULT_INVITATION,
        })
        self._lock = threading.RLock()

    def get_settings(self) -> dict:
        settings = self._settings.read()
        invitation = settings.get("invitation_text", DEFAULT_INVITATION) if isinstance(settings, dict) else DEFAULT_INVITATION
        return {"invitation_text": invitation if isinstance(invitation, str) else DEFAULT_INVITATION}

    def update_settings(self, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("Feedback settings must be a JSON object.")
        invitation = _text(data.get("invitation_text"), "Invitation text", 500)
        settings = {"invitation_text": invitation}
        with self._lock:
            self._settings.write(settings)
        return settings

    def create_feedback(
        self,
        follower_id: str,
        score: int,
        comment: str = "",
        *,
        occurred_at: str | float | int | None = None,
        message_id: str = "",
    ) -> dict:
        follower = _text(str(follower_id or "").strip(), "WeChat follower ID", 200)
        if isinstance(score, bool) or not isinstance(score, int) or score not in range(1, 6):
            raise ValueError("Score must be an integer from 1 to 5.")
        note = _text(comment, "Comment", 500, optional=True)
        message_key = str(message_id or "").strip()[:128]
        item = {
            "id": uuid.uuid4().hex,
            "follower_id": follower,
            "score": score,
            "comment": note,
            "created_at": _timestamp(occurred_at),
            "follow_up_status": FOLLOW_UP_STATUSES[0],
            "status": FOLLOW_UP_STATUSES[0],
            "internal_note": "",
        }
        with self._lock:
            feedback = self._read_feedback()
            if message_key:
                existing = next((row for row in feedback if row.get("source_message_id") == message_key), None)
                if existing:
                    return self._present(existing)
                item["source_message_id"] = message_key
            feedback.append(item)
            self._feedback.write({"feedback": feedback})
        return self._present(item)

    def list_feedback(
        self,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        score: int | None = None,
        status: str | None = None,
    ) -> list[dict]:
        start = _filter_date(start_date, "start_date")
        end = _filter_date(end_date, "end_date")
        if start and end and start > end:
            raise ValueError("start_date must not be after end_date.")
        if score is not None and (isinstance(score, bool) or score not in range(1, 6)):
            raise ValueError("Score must be from 1 to 5.")
        if status and status not in FOLLOW_UP_STATUSES:
            raise ValueError("Unknown feedback follow-up status.")
        with self._lock:
            items = self._read_feedback()
        selected = []
        for item in items:
            day = str(item.get("created_at", ""))[:10]
            if start and day < start or end and day > end:
                continue
            if score is not None and item.get("score") != score:
                continue
            if status and item.get("follow_up_status", item.get("status")) != status:
                continue
            selected.append(self._present(item))
        return sorted(selected, key=lambda item: item.get("created_at", ""), reverse=True)

    def distribution(self, *, start_date: str | None = None, end_date: str | None = None) -> dict[str, int]:
        counts = {str(score): 0 for score in range(1, 6)}
        for item in self.list_feedback(start_date=start_date, end_date=end_date):
            score = item.get("score")
            if score in range(1, 6):
                counts[str(score)] += 1
        return counts

    def update_follow_up(self, feedback_id: str, status: str, internal_note: str = "") -> dict:
        if status not in FOLLOW_UP_STATUSES:
            raise ValueError("Follow-up status must be 待跟进、跟进中, or 已完成.")
        note = _text(internal_note, "Internal note", 2000, optional=True)
        with self._lock:
            feedback = self._read_feedback()
            item = next((row for row in feedback if row.get("id") == feedback_id), None)
            if item is None:
                raise KeyError(feedback_id)
            item["follow_up_status"] = status
            item["status"] = status
            item["internal_note"] = note
            item["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self._feedback.write({"feedback": feedback})
            return self._present(item)

    def _read_feedback(self) -> list[dict]:
        data = self._feedback.read()
        entries = data.get("feedback", []) if isinstance(data, dict) else []
        return entries if isinstance(entries, list) else []

    @staticmethod
    def _present(item: dict) -> dict:
        result = dict(item)
        result["follow_up_status"] = result.get("follow_up_status", result.get("status", FOLLOW_UP_STATUSES[0]))
        result["status"] = result["follow_up_status"]
        return result


def _filter_date(value: str | None, name: str) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} must use YYYY-MM-DD format.")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise ValueError(f"{name} must use YYYY-MM-DD format.") from error
