"""Small file-backed store for unresolved customer conversations."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from G4W.core.storage import JsonStore


_STATUSES = {"open", "assigned", "resolved", "closed"}
_ACTIVE_STATUSES = {"open", "assigned"}


def _timestamp(value: str | float | int | None = None) -> str:
    if isinstance(value, (float, int)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromtimestamp(float(value), timezone.utc).isoformat()
        except ValueError:
            try:
                parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            except ValueError as error:
                raise ValueError("occurred_at must be an ISO timestamp or Unix time.") from error
            return parsed.isoformat()
    return datetime.now(timezone.utc).isoformat()


def _required_text(value: str, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    normalized = value.strip()
    if not normalized or len(normalized) > limit or any(ord(char) < 32 and char not in "\n\t" for char in normalized):
        raise ValueError(f"{label} must contain between 1 and {limit} characters.")
    return normalized


class HandoffStore:
    """Persist handoff tickets, operator activity, and copyable responses."""

    def __init__(self, state_dir: str | Path) -> None:
        self.store = JsonStore(Path(state_dir) / "faq-handoff-tickets.json", {
            "tickets": [],
            "messages": {},
        })
        self._lock = threading.RLock()

    def create_ticket(
        self,
        follower_id: str,
        question: str,
        reason: str,
        *,
        message_id: str = "",
        conversation_id: str = "",
        confidence: str = "",
        occurred_at: str | float | int | None = None,
    ) -> dict:
        """Create a ticket or append the event to its existing conversation ticket.

        A repeated message_id returns the ticket without appending another message.
        While a conversation ticket is open, later customer messages join it.
        """
        follower = _required_text(str(follower_id or "").strip(), "follower_id", 160)
        message = _required_text(question, "question", 4000)
        ticket_reason = _required_text(reason, "reason", 80)
        message_key = str(message_id or "").strip()
        conversation = str(conversation_id or follower).strip() or follower
        confidence_label = str(confidence or "").strip()[:40]
        timestamp = _timestamp(occurred_at)

        def create_or_append(state: dict) -> dict:
            tickets = state.setdefault("tickets", [])
            seen_messages = state.setdefault("messages", {})
            if message_key:
                existing_ticket_id = seen_messages.get(message_key)
                existing = next((item for item in tickets if item.get("id") == existing_ticket_id), None)
                if existing is not None:
                    return dict(existing)

            ticket = next((
                item for item in reversed(tickets)
                if item.get("conversation_id") == conversation
                and item.get("status") in _ACTIVE_STATUSES
            ), None)
            if ticket is None:
                ticket = {
                    "id": uuid.uuid4().hex,
                    "conversation_id": conversation,
                    "follower_id": follower,
                    "original_question": message,
                    "reason": ticket_reason,
                    "confidence": confidence_label,
                    "status": "open",
                    "assigned_to": "",
                    "messages": [],
                    "internal_notes": [],
                    "response_text": "",
                    "created_at": timestamp,
                    "updated_at": timestamp,
                    "last_message_at": timestamp,
                }
                tickets.append(ticket)
            elif ticket.get("reason") != "human_requested" and ticket_reason == "human_requested":
                ticket["reason"] = ticket_reason

            ticket.setdefault("messages", []).append({
                "message_id": message_key,
                "role": "customer",
                "text": message,
                "created_at": timestamp,
            })
            ticket["last_message_at"] = timestamp
            ticket["updated_at"] = timestamp
            if message_key:
                seen_messages[message_key] = ticket["id"]
            return dict(ticket)

        with self._lock:
            return self.store.update(create_or_append)

    def get_ticket(self, ticket_id: str) -> dict | None:
        target = str(ticket_id or "").strip()
        ticket = next((item for item in self.store.read().get("tickets", []) if item.get("id") == target), None)
        return dict(ticket) if ticket is not None else None

    def list_tickets(
        self,
        *,
        status: str | None = None,
        assigned_to: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        if status is not None and status not in _STATUSES:
            raise ValueError("status must be open, assigned, resolved, or closed.")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("limit must be an integer between 1 and 1000.")
        assignee = str(assigned_to or "").strip()
        tickets = self.store.read().get("tickets", [])
        selected = [
            dict(ticket) for ticket in tickets
            if (status is None or ticket.get("status") == status)
            and (assigned_to is None or ticket.get("assigned_to", "") == assignee)
        ]
        selected.sort(key=lambda item: (item.get("updated_at", ""), item.get("created_at", "")), reverse=True)
        return selected[:limit]

    def assign(self, ticket_id: str, operator: str) -> dict:
        assignee = str(operator or "").strip()
        if len(assignee) > 120 or any(ord(char) < 32 for char in assignee):
            raise ValueError("operator must be at most 120 characters of text.")
        return self._update_ticket(ticket_id, lambda ticket: self._assign(ticket, assignee))

    @staticmethod
    def _assign(ticket: dict, assignee: str) -> None:
        if ticket.get("status") in {"resolved", "closed"}:
            raise ValueError("Reopen the ticket before changing its assignment.")
        ticket["assigned_to"] = assignee
        ticket["status"] = "assigned" if assignee else "open"

    def set_status(self, ticket_id: str, status: str) -> dict:
        if status not in _STATUSES:
            raise ValueError("status must be open, assigned, resolved, or closed.")

        def change(ticket: dict) -> None:
            if status == "assigned" and not ticket.get("assigned_to"):
                raise ValueError("Assign the ticket before setting its status to assigned.")
            ticket["status"] = status
            if status == "open":
                ticket["assigned_to"] = ""

        return self._update_ticket(ticket_id, change)

    def add_internal_note(self, ticket_id: str, note: str, author: str = "") -> dict:
        text = _required_text(note, "note", 4000)
        operator = str(author or "").strip()[:120]
        timestamp = _timestamp()

        def add(ticket: dict) -> None:
            ticket.setdefault("internal_notes", []).append({
                "author": operator,
                "text": text,
                "created_at": timestamp,
            })

        return self._update_ticket(ticket_id, add)

    def generate_response(self, ticket_id: str, response: str | None = None) -> dict:
        """Save a customer-ready reply and return its text for an operator copy action."""
        ticket = self.get_ticket(ticket_id)
        if ticket is None:
            raise KeyError(f"Unknown handoff ticket: {ticket_id}")
        reply = _required_text(response, "response", 4000) if response is not None else (
            "您好，已收到您的问题并转交客服人员跟进，我们会尽快回复您。"
        )

        def save(ticket_record: dict) -> None:
            ticket_record["response_text"] = reply
            ticket_record["response_generated_at"] = _timestamp()

        updated = self._update_ticket(ticket_id, save)
        return {"ticket": updated, "copy_text": reply}

    def _update_ticket(self, ticket_id: str, update) -> dict:
        target = str(ticket_id or "").strip()
        if not target:
            raise KeyError("Unknown handoff ticket: ")
        timestamp = _timestamp()

        def apply(state: dict) -> dict:
            ticket = next((item for item in state.get("tickets", []) if item.get("id") == target), None)
            if ticket is None:
                raise KeyError(f"Unknown handoff ticket: {target}")
            update(ticket)
            ticket["updated_at"] = timestamp
            return dict(ticket)

        with self._lock:
            return self.store.update(apply)
