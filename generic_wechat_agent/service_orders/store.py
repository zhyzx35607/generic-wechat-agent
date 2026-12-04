from __future__ import annotations

import re
import threading
import uuid
from datetime import date, datetime
from pathlib import Path

from G4W.core.storage import JsonStore


_MILESTONE_STATUSES = {"待处理", "进行中", "已完成"}


def _text(value, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    result = value.strip()
    if not result or len(result) > limit or any(ord(char) < 32 for char in result):
        raise ValueError(f"{label} must contain between 1 and {limit} characters.")
    return result


def _expected_completion(value) -> str:
    result = _text(value, "Expected completion date", 10)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", result):
        raise ValueError("Expected completion date must use YYYY-MM-DD format.")
    try:
        return date.fromisoformat(result).isoformat()
    except ValueError as exc:
        raise ValueError("Expected completion date must use YYYY-MM-DD format.") from exc


def _milestones(value) -> list[dict]:
    if not isinstance(value, list) or len(value) > 100:
        raise ValueError("Milestones must be a list with at most 100 entries.")
    now = datetime.now().isoformat(timespec="minutes")
    result = []
    for milestone in value:
        if not isinstance(milestone, dict):
            raise ValueError("Each milestone must be a JSON object.")
        title = _text(milestone.get("title"), "Milestone title", 120)
        status = _text(milestone.get("status"), "Milestone status", 20)
        if status not in _MILESTONE_STATUSES:
            raise ValueError("Milestone status must be 待处理、进行中, or 已完成.")
        updated_at = milestone.get("updated_at") or now
        if not isinstance(updated_at, str) or len(updated_at) > 40:
            raise ValueError("Milestone update time must be text.")
        result.append({"title": title, "status": status, "updated_at": updated_at})
    return result


class ServiceOrderStore:
    """Owner-managed service orders with exact WeChat follower binding."""

    def __init__(self, state_dir: Path) -> None:
        root = Path(state_dir)
        self._orders = JsonStore(root / "service-orders.json", {"orders": []})
        self._lock = threading.RLock()

    def list_orders(self) -> list[dict]:
        with self._lock:
            return [self._present(order) for order in self._read_orders()]

    def customer_orders(self, customer_id: str) -> list[dict]:
        customer = str(customer_id or "").strip()
        if not customer:
            return []
        with self._lock:
            orders = [order for order in self._read_orders() if order.get("customer_id") == customer]
            return [self._present(order) for order in orders]

    def customer_order(self, customer_id: str, order_number: str) -> dict | None:
        customer = str(customer_id or "").strip()
        number = str(order_number or "").strip()
        with self._lock:
            for order in self._read_orders():
                if order.get("customer_id") == customer and order.get("order_number", "").casefold() == number.casefold():
                    return self._present(order)
        return None

    def create_order(self, data: dict) -> dict:
        order = self._normalize(data)
        order["id"] = uuid.uuid4().hex
        order["created_at"] = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            orders = self._read_orders()
            self._ensure_unique_number(order["order_number"], orders)
            orders.append(order)
            self._orders.write({"orders": orders})
        return self._present(order)

    def update_order(self, order_id: str, data: dict) -> dict:
        normalized = self._normalize(data)
        with self._lock:
            orders = self._read_orders()
            order = next((item for item in orders if item.get("id") == order_id), None)
            if order is None:
                raise KeyError(order_id)
            self._ensure_unique_number(normalized["order_number"], orders, ignore_id=order_id)
            order.update(normalized)
            order["updated_at"] = datetime.now().isoformat(timespec="seconds")
            self._orders.write({"orders": orders})
            return self._present(order)

    def add_milestone(self, order_id: str, data: dict) -> dict:
        milestone = _milestones([data])[0]
        with self._lock:
            orders = self._read_orders()
            order = next((item for item in orders if item.get("id") == order_id), None)
            if order is None:
                raise KeyError(order_id)
            order.setdefault("milestones", []).append(milestone)
            order["status"] = milestone["status"]
            order["updated_at"] = datetime.now().isoformat(timespec="seconds")
            self._orders.write({"orders": orders})
            return self._present(order)

    @staticmethod
    def _normalize(data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("Service order must be a JSON object.")
        customer_id = _text(data.get("customer_id"), "Customer WeChat ID", 200)
        order_number = _text(data.get("order_number"), "Order number", 100)
        if any(char.isspace() for char in order_number):
            raise ValueError("Order number must not contain whitespace.")
        title = _text(data.get("title"), "Order title", 200)
        expected = _expected_completion(data.get("expected_completion"))
        milestones = _milestones(data.get("milestones", []))
        return {
            "customer_id": customer_id,
            "order_number": order_number,
            "title": title,
            "expected_completion": expected,
            "milestones": milestones,
            "status": milestones[-1]["status"] if milestones else "待处理",
        }

    @staticmethod
    def _present(order: dict) -> dict:
        result = dict(order)
        result["milestones"] = [dict(item) for item in order.get("milestones", [])]
        latest = result["milestones"][-1] if result["milestones"] else None
        result["latest_update"] = (
            f"{latest['updated_at']} · {latest['title']}（{latest['status']}）" if latest else "暂无进度更新"
        )
        return result

    @staticmethod
    def _ensure_unique_number(order_number: str, orders: list[dict], ignore_id: str | None = None) -> None:
        if any(
            item.get("id") != ignore_id
            and item.get("order_number", "").casefold() == order_number.casefold()
            for item in orders
        ):
            raise ValueError("Order number already exists.")

    def _read_orders(self) -> list[dict]:
        orders = self._orders.read().get("orders", [])
        if not isinstance(orders, list):
            return []
        return orders


def parse_request(text: str) -> str | None:
    """Return a requested order number, an empty listing command, or None."""
    message = str(text or "").strip()
    if message == "订单进度":
        return ""
    match = re.fullmatch(r"订单进度\s+([^\s]+)", message)
    if match:
        number = match.group(1)
        if len(number) <= 100:
            return number
    if message.startswith("订单进度"):
        raise ValueError("Please enter 订单进度 or 订单进度 followed by an order number.")
    return None


def format_order(order: dict) -> str:
    lines = [f"订单进度：{order['order_number']}", f"服务内容：{order['title']}"]
    lines.append(f"当前状态：{order.get('status', '待处理')}")
    lines.append(f"预计完成：{order['expected_completion']}")
    milestones = order.get("milestones", [])
    if milestones:
        lines.append("进度时间线：")
        lines.extend(f"• {item['title']}：{item['status']}" for item in milestones)
    else:
        lines.extend(("进度时间线：", "• 暂无更新"))
    lines.append(f"最新更新：{order.get('latest_update', '暂无进度更新')}")
    return "\n".join(lines)


def reply_for(text: str, customer_id: str, store: ServiceOrderStore) -> str | None:
    try:
        request = parse_request(text)
    except ValueError:
        return "请发送「订单进度」查看您的服务订单，或发送「订单进度 订单号」查询指定订单。"
    if request is None:
        return None
    if request:
        order = store.customer_order(customer_id, request)
        return format_order(order) if order else "未找到与此微信账号关联的该订单。"
    orders = store.customer_orders(customer_id)
    if not orders:
        return "目前没有与此微信账号关联的服务订单。"
    if len(orders) == 1:
        return format_order(orders[0])
    summaries = []
    for order in orders:
        summaries.append("\n".join((
            f"订单号：{order['order_number']}",
            f"服务内容：{order['title']}",
            f"当前状态：{order.get('status', '待处理')}",
            f"预计完成：{order['expected_completion']}",
            f"最新更新：{order.get('latest_update', '暂无进度更新')}",
        )))
    return "您的服务订单（发送「订单进度 订单号」查看时间线）：\n\n" + "\n\n".join(summaries)
