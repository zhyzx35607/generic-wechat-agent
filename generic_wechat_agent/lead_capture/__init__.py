"""Persistent lead forms and guided WeChat field collection."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from G4W.core.storage import JsonStore


DEFAULT_CONSENT = "我同意为处理本次咨询而提供并使用以上联系信息。"
DEFAULT_FORM = {
    "id": "default",
    "name": "服务需求",
    "consent_text": DEFAULT_CONSENT,
    "fields": [
        {"key": "name", "label": "怎么称呼您", "required": True},
        {"key": "phone", "label": "联系电话", "required": True},
        {"key": "request_type", "label": "您需要什么服务", "required": True},
        {"key": "preferred_time", "label": "方便联系的时间", "required": True},
        {"key": "requirements", "label": "还有哪些具体要求", "required": True},
    ],
}
_FIELD_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$", re.ASCII)
_ACCEPT = {"同意", "我同意", "接受", "确认", "yes", "y"}
_DECLINE = {"不同意", "拒绝", "不接受", "no", "n"}
_SKIP = {"跳过", "skip"}


def _now(value: str | float | int | None = None) -> str:
    if isinstance(value, (float, int)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromtimestamp(float(value), timezone.utc).isoformat()
        except ValueError:
            try:
                return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).isoformat()
            except ValueError:
                pass
    return datetime.now(timezone.utc).isoformat()


def normalize_config(value: dict | None) -> dict:
    if value is not None and not isinstance(value, dict):
        raise ValueError("Lead form configuration must be an object.")
    raw = value or {}
    raw_forms = raw.get("forms")
    if raw_forms is None:
        raw_forms = [DEFAULT_FORM]
    if not isinstance(raw_forms, list) or not 1 <= len(raw_forms) <= 50:
        raise ValueError("Forms must contain between 1 and 50 forms.")

    forms = []
    ids = set()
    for raw_form in raw_forms:
        if not isinstance(raw_form, dict):
            raise ValueError("Each lead form must be an object.")
        form_id = str(raw_form.get("id") or "").strip()
        name = str(raw_form.get("name") or "").strip()
        consent = str(raw_form.get("consent_text") or DEFAULT_CONSENT).strip()
        fields = raw_form.get("fields")
        if not form_id or len(form_id) > 80 or form_id in ids:
            raise ValueError("Lead form IDs must be unique and contain 1 to 80 characters.")
        if not name or len(name) > 100:
            raise ValueError("Lead form names must contain 1 to 100 characters.")
        if not consent or len(consent) > 2000:
            raise ValueError("Consent text must contain between 1 and 2000 characters.")
        if not isinstance(fields, list) or not 1 <= len(fields) <= 20:
            raise ValueError("Each lead form must contain between 1 and 20 fields.")
        normalized_fields = []
        keys = set()
        for field in fields:
            if not isinstance(field, dict):
                raise ValueError("Each lead field must be an object.")
            key = str(field.get("key") or "").strip()
            label = str(field.get("label") or "").strip()
            required = field.get("required", True)
            if not _FIELD_KEY.fullmatch(key) or key in keys:
                raise ValueError("Lead field keys must be unique lowercase identifiers.")
            if not label or len(label) > 80 or not isinstance(required, bool):
                raise ValueError("Lead field labels must contain 1 to 80 characters and required must be boolean.")
            normalized_fields.append({"key": key, "label": label, "required": required})
            keys.add(key)
        forms.append({"id": form_id, "name": name, "consent_text": consent, "fields": normalized_fields})
        ids.add(form_id)
    raw_triggers = raw.get("keyword_triggers", [])
    if not isinstance(raw_triggers, list) or len(raw_triggers) > 200:
        raise ValueError("Keyword triggers must be a list containing at most 200 entries.")
    form_ids = {form["id"] for form in forms}
    triggers = []
    keywords = set()
    for trigger in raw_triggers:
        if not isinstance(trigger, dict):
            raise ValueError("Each keyword trigger must be an object.")
        keyword = str(trigger.get("keyword") or "").strip()
        target = str(trigger.get("form_id") or "").strip()
        normalized_keyword = re.sub(r"\s+", "", keyword).casefold()
        if not keyword or len(keyword) > 100 or target not in form_ids or normalized_keyword in keywords:
            raise ValueError("Each keyword trigger needs a unique keyword and an existing form ID.")
        triggers.append({"keyword": keyword, "form_id": target})
        keywords.add(normalized_keyword)
    return {"forms": forms, "keyword_triggers": triggers}


class LeadCaptureStore:
    """File-backed configuration, conversations, and owner-managed requests."""

    def __init__(self, state_dir: Path):
        self.store = JsonStore(Path(state_dir) / "lead-capture.json", {
            **normalize_config(None), "leads": [], "sessions": {}, "messages": {},
        })

    def get_config(self) -> dict:
        state = self.store.read()
        return normalize_config({"forms": state.get("forms"), "keyword_triggers": state.get("keyword_triggers")})

    def save_config(self, value: dict) -> dict:
        if not isinstance(value, dict):
            raise ValueError("Lead form configuration must be an object.")
        config = normalize_config(value)

        def save(state):
            state.update(config)
        self.store.update(save)
        return config

    def find_trigger(self, text: str) -> tuple[str | None, str | None]:
        normalized = re.sub(r"\s+", "", str(text or "")).casefold()
        config = self.get_config()
        for trigger in config["keyword_triggers"]:
            keyword = re.sub(r"\s+", "", trigger["keyword"]).casefold()
            if keyword and keyword in normalized:
                return trigger["form_id"], trigger["keyword"]
        return None, None

    def start(
        self, follower_id: str, form_id: str = "default", *, source_menu: str = "",
        source_keyword: str = "", occurred_at: str | float | int | None = None,
        message_id: str = "",
    ) -> dict:
        follower = str(follower_id or "").strip()
        if not follower:
            raise ValueError("A follower ID is required to start a lead request.")
        timestamp = _now(occurred_at)

        def begin(state):
            if message_id and message_id in state.setdefault("messages", {}):
                return dict(state["messages"][message_id])
            config = normalize_config({"forms": state.get("forms"), "keyword_triggers": state.get("keyword_triggers")})
            form = next((item for item in config["forms"] if item["id"] == form_id), None)
            if form is None:
                raise KeyError(f"Unknown lead form: {form_id}")
            lead = {
                "id": uuid.uuid4().hex,
                "follower_id": follower,
                "form_id": form["id"],
                "form_name": form["name"],
                "source_menu": str(source_menu or ""),
                "source_keyword": str(source_keyword or ""),
                "consent_text": form["consent_text"],
                "consent_given": False,
                "data": {},
                "status": "in_progress",
                "assigned_to": "",
                "tag": "",
                "started_at": timestamp,
                "conversation_timestamps": [timestamp],
                "last_message_at": timestamp,
                "created_at": timestamp,
                "updated_at": timestamp,
                "submitted_at": None,
                "completed_at": None,
            }
            state.setdefault("leads", []).append(lead)
            state.setdefault("sessions", {})[follower] = {
                "lead_id": lead["id"], "form": form, "awaiting_consent": True, "field_index": 0,
            }
            result = {"reply": f"{form['name']}需要先征得您的同意。{form['consent_text']} 回复“同意”继续，回复“不同意”停止。", "lead": dict(lead)}
            self._remember_message(state, message_id, result)
            return result

        return self.store.update(begin)

    def respond(
        self, follower_id: str, text: str, *, occurred_at: str | float | int | None = None,
        message_id: str = "",
    ) -> dict | None:
        follower = str(follower_id or "").strip()
        answer = str(text or "").strip()
        if not follower or not answer:
            return None
        timestamp = _now(occurred_at)

        def advance(state):
            if message_id and message_id in state.setdefault("messages", {}):
                return dict(state["messages"][message_id])
            session = state.setdefault("sessions", {}).get(follower)
            if not session:
                return None

            def finish(result):
                self._remember_message(state, message_id, result)
                return result

            lead = next((item for item in state.setdefault("leads", []) if item.get("id") == session["lead_id"]), None)
            if lead is None:
                state["sessions"].pop(follower, None)
                return None
            lead["last_message_at"] = timestamp
            lead["updated_at"] = timestamp
            lead.setdefault("conversation_timestamps", []).append(timestamp)
            if session["awaiting_consent"]:
                normalized = answer.casefold()
                if normalized in _DECLINE:
                    lead.update({"status": "declined", "declined_at": timestamp})
                    state["sessions"].pop(follower, None)
                    return finish({"reply": "已停止收集本次需求，您可以随时重新发起咨询。", "lead": dict(lead), "completed": False})
                if normalized not in _ACCEPT:
                    return finish({"reply": "请回复“同意”开始填写，或回复“不同意”停止。", "lead": dict(lead), "completed": False})
                lead.update({"consent_given": True, "consent_at": timestamp})
                session["awaiting_consent"] = False
                field = session["form"]["fields"][0]
                return finish({"reply": f"{field['label']}？", "lead": dict(lead), "completed": False})

            fields = session["form"]["fields"]
            index = int(session.get("field_index", 0))
            field = fields[index]
            if answer.casefold() in _SKIP and not field["required"]:
                value = ""
            elif answer.casefold() in _SKIP:
                return finish({"reply": f"{field['label']}是必填项，请填写后继续。", "lead": dict(lead), "completed": False})
            else:
                if len(answer) > 4000:
                    return finish({"reply": "内容请控制在4000字以内，请重新填写。", "lead": dict(lead), "completed": False})
                value = answer
            lead.setdefault("data", {})[field["key"]] = value
            index += 1
            session["field_index"] = index
            if index < len(fields):
                return finish({"reply": f"{fields[index]['label']}？", "lead": dict(lead), "completed": False})

            lead.update({"status": "new", "submitted_at": timestamp})
            state["sessions"].pop(follower, None)
            summary = "；".join(f"{item['label']}：{lead['data'].get(item['key']) or '未填写'}" for item in fields)
            return finish({
                "reply": f"已收到您的需求，信息摘要如下：{summary}。我们会尽快与您联系。",
                "lead": dict(lead), "completed": True,
            })

        return self.store.update(advance)

    @staticmethod
    def _remember_message(state: dict, message_id: str, result: dict) -> None:
        if not message_id:
            return
        messages = state.setdefault("messages", {})
        messages[message_id] = result
        if len(messages) > 1000:
            for oldest in list(messages)[:len(messages) - 1000]:
                del messages[oldest]

    def list_leads(
        self, *, status: str | None = None, assigned_to: str | None = None,
        tag: str | None = None, query: str | None = None,
    ) -> list[dict]:
        leads = self.store.read().get("leads", [])
        term = str(query or "").strip().casefold()
        return [
            dict(lead) for lead in reversed(leads)
            if (not status or lead.get("status") == status)
            and (assigned_to is None or lead.get("assigned_to", "") == assigned_to)
            and (not tag or tag == lead.get("tag", ""))
            and (not term or term in str(lead).casefold())
        ]

    def get_lead(self, lead_id: str) -> dict | None:
        return next((dict(lead) for lead in self.store.read().get("leads", []) if lead.get("id") == lead_id), None)

    def update_lead(self, lead_id: str, values: dict) -> dict:
        allowed = {"status", "assigned_to", "tag"}
        if not isinstance(values, dict) or values.keys() - allowed:
            raise ValueError("Only status, assigned_to, and tag can be changed.")
        if "status" in values and values["status"] not in {"in_progress", "new", "qualified", "completed", "declined"}:
            raise ValueError("Unsupported lead status.")
        if "assigned_to" in values and (not isinstance(values["assigned_to"], str) or len(values["assigned_to"]) > 120):
            raise ValueError("Assignment must be text up to 120 characters.")
        if "tag" in values and (not isinstance(values["tag"], str) or len(values["tag"]) > 60):
            raise ValueError("Tag must be text up to 60 characters.")
        timestamp = _now()

        def patch(state):
            for lead in state.setdefault("leads", []):
                if lead.get("id") != lead_id:
                    continue
                lead.update(values)
                lead["updated_at"] = timestamp
                if values.get("status") == "completed":
                    lead["completed_at"] = timestamp
                elif "status" in values:
                    lead["completed_at"] = None
                return dict(lead)
            return None

        result = self.store.update(patch)
        if result is None:
            raise KeyError(f"Unknown lead request: {lead_id}")
        return result


__all__ = ["DEFAULT_CONSENT", "DEFAULT_FORM", "LeadCaptureStore", "normalize_config"]
