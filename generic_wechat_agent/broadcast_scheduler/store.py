from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from math import isfinite
from pathlib import Path
from typing import Callable

from G4W.core.storage import JsonStore


SHANGHAI = timezone(timedelta(hours=8))


def _text(value, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是文本。")
    result = value.strip()
    if not result or len(result) > limit or any(ord(char) < 32 and char not in "\n\t" for char in result):
        raise ValueError(f"{label}长度必须为 1 到 {limit} 个字符。")
    return result


def _timestamp(value) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        result = float(value)
        if isfinite(result):
            return result
        raise ValueError("发送时间无效。")
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("请选择发送时间。")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("发送时间须使用 ISO 日期时间格式。") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    return parsed.timestamp()


class BroadcastScheduler:
    """持久化预约通知，并通过注入的微信发送函数投递到期任务。"""

    def __init__(
        self,
        state_dir: str | Path,
        sender: Callable[[str, str], object],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._store = JsonStore(Path(state_dir) / "broadcast-scheduler.json", {"jobs": []})
        self._sender = sender
        self._clock = clock
        self._dispatch_lock = threading.Lock()

    def create(self, payload: dict) -> dict:
        job = self._normalize(payload)
        now = self._clock()
        job.update({
            "id": f"broadcast-{uuid.uuid4().hex[:12]}",
            "status": "scheduled",
            "created_at": now,
            "updated_at": now,
            "results": [],
        })

        def add(state: dict) -> dict:
            state.setdefault("jobs", []).append(job)
            return self._public(job)

        return self._store.update(add)

    def update(self, job_id: str, payload: dict) -> dict:
        def apply(state: dict) -> dict:
            job = self._find(state, job_id)
            if job.get("status") != "scheduled":
                raise ValueError("只有待发送的预约通知可以编辑。")
            fields = self._normalize({**job, **payload})
            job.update(fields)
            job["updated_at"] = self._clock()
            return self._public(job)

        return self._store.update(apply)

    def cancel(self, job_id: str) -> dict:
        def apply(state: dict) -> dict:
            job = self._find(state, job_id)
            if job.get("status") != "scheduled":
                raise ValueError("只有待发送的预约通知可以取消。")
            job.update({"status": "cancelled", "updated_at": self._clock()})
            return self._public(job)

        return self._store.update(apply)

    def get(self, job_id: str) -> dict:
        state = self._store.read()
        return self._public(self._find(state, job_id))

    def list_jobs(self) -> list[dict]:
        jobs = self._store.read().get("jobs", [])
        return [self._public(job) for job in sorted(jobs, key=lambda item: item.get("send_at", 0))]

    def preview(self, payload: dict) -> dict:
        job = self._normalize(payload, require_send_at=False)
        return {
            "title": job["title"],
            "content": job["content"],
            "send_at": job.get("send_at"),
            "recipient_count": len(job["recipients"]),
            "recipients": job["recipients"],
        }

    def dispatch_due(self, now: float | None = None, limit: int = 20) -> int:
        """发送到期通知并返回已处理的任务数；单任务结果按接收者分别保存。"""
        if not self._dispatch_lock.acquire(blocking=False):
            return 0
        try:
            current_time = self._clock() if now is None else float(now)
            due_jobs = [
                job for job in self._store.read().get("jobs", [])
                if job.get("status") == "scheduled" and float(job.get("send_at", 0)) <= current_time
            ]
            due_jobs.sort(key=lambda item: item.get("send_at", 0))
            processed = 0
            for candidate in due_jobs[:max(0, int(limit))]:
                job = self._store.update(
                    lambda state, item=candidate: self._claim(state, item["id"], current_time)
                )
                if job is None:
                    continue
                for recipient in job["recipients"]:
                    result = {
                        "user_id": recipient["id"],
                        "name": recipient["name"],
                        "sent_at": self._clock(),
                    }
                    try:
                        response = self._sender(recipient["id"], job["content"])
                        result["status"] = "sent"
                        if isinstance(response, dict) and "errcode" in response:
                            result["errcode"] = response.get("errcode")
                    except Exception as exc:
                        result["status"] = "failed"
                        result["error"] = str(exc).strip()[:500] or "发送失败。"
                    self._store.update(
                        lambda state, item_id=job["id"], delivery=result: self._record_result(state, item_id, delivery)
                    )
                self._store.update(lambda state, item_id=job["id"]: self._finish(state, item_id))
                processed += 1
            return processed
        finally:
            self._dispatch_lock.release()

    def _normalize(self, payload: dict, *, require_send_at: bool = True) -> dict:
        if not isinstance(payload, dict):
            raise ValueError("预约通知必须是 JSON 对象。")
        title = _text(payload.get("title", "预约通知"), "通知标题", 120)
        content = _text(payload.get("content"), "通知内容", 4000)
        raw_recipients = payload.get("recipients", [])
        if not isinstance(raw_recipients, list) or not raw_recipients or len(raw_recipients) > 1000:
            raise ValueError("请至少选择一位目标用户，最多支持 1000 位。")
        recipients = []
        seen = set()
        for item in raw_recipients:
            if isinstance(item, str):
                raw_id, raw_name = item, ""
            elif isinstance(item, dict):
                raw_id, raw_name = item.get("id", item.get("user_id", "")), item.get("name", "")
            else:
                raise ValueError("目标用户格式无效。")
            user_id = _text(raw_id, "用户标识", 160)
            name = str(raw_name or "").strip()[:120]
            if user_id not in seen:
                recipients.append({"id": user_id, "name": name})
                seen.add(user_id)
        if not recipients:
            raise ValueError("请至少选择一位目标用户。")
        result = {"title": title, "content": content, "recipients": recipients}
        if require_send_at or payload.get("send_at") not in (None, ""):
            send_at = _timestamp(payload.get("send_at"))
            if send_at <= self._clock():
                raise ValueError("发送时间必须晚于当前时间。")
            result["send_at"] = send_at
        return result

    @staticmethod
    def _find(state: dict, job_id: str) -> dict:
        job = next((item for item in state.get("jobs", []) if item.get("id") == job_id), None)
        if job is None:
            raise KeyError(job_id)
        return job

    def _claim(self, state: dict, job_id: str, now: float) -> dict | None:
        job = BroadcastScheduler._find(state, job_id)
        if job.get("status") != "scheduled" or float(job.get("send_at", 0)) > now:
            return None
        job.update({"status": "sending", "updated_at": self._clock()})
        return dict(job)

    @staticmethod
    def _record_result(state: dict, job_id: str, result: dict) -> None:
        job = BroadcastScheduler._find(state, job_id)
        job.setdefault("results", []).append(result)
        job["updated_at"] = result["sent_at"]

    def _finish(self, state: dict, job_id: str) -> None:
        job = BroadcastScheduler._find(state, job_id)
        results = job.get("results", [])
        sent = sum(item.get("status") == "sent" for item in results)
        failed = sum(item.get("status") == "failed" for item in results)
        status = "sent" if sent and not failed else "failed" if failed and not sent else "partial"
        job.update({"status": status, "updated_at": self._clock(), "sent_count": sent, "failed_count": failed})

    @staticmethod
    def _public(job: dict) -> dict:
        return {key: value for key, value in job.items()}
