from __future__ import annotations

import re

from .store import EventSignupStore


_CANCEL_CODE = re.compile(r"^取消报名\s+([a-z0-9]{6,16})$", re.IGNORECASE)


class EventSignupConversation:
    """将活动报名、状态查询和取消接入文本消息回调。"""

    def __init__(self, store: EventSignupStore) -> None:
        self.store = store

    def respond(self, follower_id: str, text: str) -> str | None:
        follower = str(follower_id or "").strip()
        message = re.sub(r"\s+", " ", str(text or "").strip())
        if not follower or not message:
            return None

        match = _CANCEL_CODE.fullmatch(message)
        if match:
            return self._cancel(follower, match.group(1))
        if message.casefold() == "取消报名" or message.casefold() == "取消活动报名":
            return self._cancel_customer(follower)
        if message.casefold().startswith("取消报名 "):
            return self._cancel_customer(follower, event_name=message[len("取消报名 "):].strip())
        if message.casefold() in {"我的报名", "我的活动"}:
            return self._my_registrations(follower)

        event = self.store.find_by_keyword(message, include_inactive=True)
        if event is None:
            return None
        if event.get("status") != "published":
            return f"「{event['name']}」已停止报名。"
        try:
            registration = self.store.register(event["id"], follower)
        except ValueError as error:
            return str(error)
        return (
            f"报名成功：{registration['event_name']}\n"
            f"时间：{event['event_time']}\n地点：{event['location']}\n"
            f"签到码：{registration['code']}\n"
            "请到场时向工作人员出示此签到码。发送「我的报名」查看状态，"
            f"发送「取消报名 {registration['code']}」取消。"
        )

    def _my_registrations(self, follower_id: str) -> str:
        rows = self.store.customer_registrations(follower_id)
        if not rows:
            return "您目前没有活动报名记录。发送活动关键词即可报名。"
        events = {event["id"]: event for event in self.store.list_events()}
        labels = {"registered": "已报名", "cancelled": "已取消", "attended": "已签到"}
        lines = ["您的活动报名："]
        for row in reversed(rows[-10:]):
            event = events.get(row["event_id"], {})
            lines.append(
                f"{row['event_name']} · {event.get('event_time', '')} · "
                f"{labels.get(row['status'], row['status'])} · 签到码 {row['code']}"
            )
        lines.append("只有一项有效报名时，发送「取消报名」即可取消；多项时发送「取消报名 活动名称」。")
        return "\n".join(lines)

    def _cancel(self, follower_id: str, code: str) -> str:
        try:
            registration = self.store.cancel_registration(code, follower_id=follower_id)
        except KeyError:
            return "没有找到该签到码对应的报名记录。"
        except ValueError as error:
            return str(error)
        return f"已取消「{registration['event_name']}」报名，名额已释放。"

    def _cancel_customer(self, follower_id: str, event_name: str = "") -> str:
        active = [row for row in self.store.customer_registrations(follower_id) if row.get("status") == "registered"]
        if not active:
            return "目前没有可取消的活动报名。发送「我的报名」查看记录。"
        if not event_name and len(active) > 1:
            choices = "、".join(dict.fromkeys(row["event_name"] for row in active))
            return f"您有多项有效报名，请发送「取消报名 活动名称」指定取消：{choices}。"
        try:
            registration = self.store.cancel_customer_registration(
                follower_id,
                event_name=event_name or None,
            )
        except KeyError:
            if event_name:
                return f"您没有「{event_name}」的有效报名。发送「我的报名」查看记录。"
            return "目前没有可取消的活动报名。发送「我的报名」查看记录。"
        except ValueError as error:
            return str(error)
        return f"已取消「{registration['event_name']}」报名，名额已释放。"
