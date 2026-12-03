from __future__ import annotations

import re
from pathlib import Path

from G4W.core.config import Config
from G4W.core.storage import JsonStore


_REQUEST = re.compile(r"^\s*[:：]?\s*(\S+)(?:[\s,，/]+)(\d{2,8})\s*$")
_PROMPT = "请输入：查单 订单号 手机尾号（例如：查单 A1001 1234）。"


def parse_request(text: str) -> tuple[str, str] | None:
    """Return two identifiers for a complete 查单 request, else None."""
    message = str(text or "").strip()
    if not message.startswith("查单"):
        return None
    match = _REQUEST.fullmatch(message[len("查单"):])
    if not match:
        raise ValueError(_PROMPT)
    order_number, suffix = match.groups()
    if len(order_number) > 100:
        raise ValueError(_PROMPT)
    return order_number, suffix


def _orders(state_dir: str | Path | None) -> list[dict]:
    root = Path(state_dir) if state_dir is not None else Config.load().state_dir
    return JsonStore(root / "order-lookup.json", {"orders": []}).read().get("orders", [])


def lookup_order(order_number: str, phone_suffix: str, state_dir: str | Path | None = None) -> dict | None:
    """Match both supplied identifiers exactly; never look up by order number alone."""
    for order in _orders(state_dir):
        if order.get("order_number") == order_number and order.get("phone_suffix") == phone_suffix:
            return dict(order)
    return None


def format_reply(order: dict) -> str:
    lines = [f"订单状态：{order.get('status', '')}"]
    shipment = []
    if order.get("carrier"):
        shipment.append(str(order["carrier"]))
    if order.get("tracking_number"):
        shipment.append(f"运单号 {order['tracking_number']}")
    if order.get("tracking_info"):
        shipment.append(str(order["tracking_info"]))
    if shipment:
        lines.append("物流：" + "，".join(shipment))
    if order.get("tracking_url"):
        lines.append(f"物流查询：{order['tracking_url']}")
    if order.get("next_step"):
        lines.append(f"下一步：{order['next_step']}")
    if order.get("support_instructions"):
        lines.append(f"需要帮助：{order['support_instructions']}")
    return "\n".join(lines)


def reply_for(text: str, state_dir: str | Path | None = None) -> str | None:
    """Handle 查单 messages; return None for unrelated messages."""
    try:
        request = parse_request(text)
    except ValueError:
        return _PROMPT
    if request is None:
        return None
    order_number, phone_suffix = request
    order = lookup_order(order_number, phone_suffix, state_dir)
    if order is None:
        if not _orders(state_dir):
            return "订单查询暂不可用，请联系商家客服。"
        return "未找到匹配订单。请核对订单号和手机尾号，或联系商家客服。"
    return format_reply(order)


def reply_for_request(text: str, state_dir: str | Path | None = None) -> str | None:
    """Explicitly named alias for integrations that route customer requests."""
    return reply_for(text, state_dir)
