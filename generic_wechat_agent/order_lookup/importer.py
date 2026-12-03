from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any

from G4W.core.storage import JsonStore


MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_ORDERS = 20_000
FIELDS = {
    "order_number": {"label": "Order number", "required": True},
    "phone_suffix": {"label": "Phone suffix", "required": True},
    "status": {"label": "Status", "required": True},
    "tracking_info": {"label": "Tracking information", "required": False},
    "carrier": {"label": "Carrier", "required": False},
    "tracking_number": {"label": "Tracking number", "required": False},
    "tracking_url": {"label": "Tracking URL", "required": False},
    "next_step": {"label": "Next step", "required": False},
    "support_instructions": {"label": "Support instructions", "required": False},
}

_ALIASES = {
    "order_number": ("order number", "order id", "order no", "订单号", "订单编号", "订单号码"),
    "phone_suffix": ("phone suffix", "mobile suffix", "phone last 4", "手机号后四位", "手机尾号", "电话后四位"),
    "status": ("status", "order status", "订单状态", "状态"),
    "tracking_info": ("tracking info", "shipment info", "物流信息", "物流详情", "配送信息"),
    "carrier": ("carrier", "courier", "物流公司", "快递公司", "承运商"),
    "tracking_number": ("tracking number", "tracking no", "waybill number", "运单号", "快递单号"),
    "tracking_url": ("tracking url", "tracking link", "物流链接", "查询链接"),
    "next_step": ("next step", "what to do next", "下一步", "处理建议", "后续操作"),
    "support_instructions": ("support instructions", "support", "客服指引", "售后指引", "联系客服"),
}


def _normalized_header(value: str) -> str:
    return re.sub(r"[\s_\-./:：()（）]+", "", str(value or "").lstrip("\ufeff").casefold())


def auto_mapping(headers: list[str]) -> dict[str, str]:
    """Match common English and Chinese CSV headings to lookup fields."""
    available = {_normalized_header(header): header for header in headers}
    mapping = {}
    for field, aliases in _ALIASES.items():
        for alias in aliases:
            match = available.get(_normalized_header(alias))
            if match is not None:
                mapping[field] = match
                break
    return mapping


def _csv_text(source: str | bytes | Path) -> str:
    if isinstance(source, bytes):
        raw = source
    elif isinstance(source, Path):
        with source.open("rb") as csv_file:
            raw = csv_file.read(MAX_CSV_BYTES + 1)
    elif isinstance(source, str) and "\n" not in source and "\r" not in source:
        candidate = Path(source)
        if candidate.is_file():
            with candidate.open("rb") as csv_file:
                raw = csv_file.read(MAX_CSV_BYTES + 1)
        else:
            raw = source.encode("utf-8")
    elif isinstance(source, str):
        raw = source.encode("utf-8")
    else:
        raise ValueError("CSV source must be a path, text, or bytes.")
    if len(raw) > MAX_CSV_BYTES:
        raise ValueError("CSV must be 2 MiB or smaller.")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("CSV must use UTF-8 encoding.") from error


def _read_csv(source: str | bytes | Path) -> tuple[list[str], list[dict[str, str]]]:
    text = _csv_text(source)
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""))
        headers = [str(header or "").strip() for header in (reader.fieldnames or [])]
        if not headers or any(not header for header in headers) or len(set(headers)) != len(headers):
            raise ValueError("CSV needs a header row with unique, non-empty column names.")
        rows = []
        for row in reader:
            if len(rows) >= MAX_ORDERS:
                raise ValueError(f"CSV can contain at most {MAX_ORDERS} orders.")
            rows.append({str(key or "").strip(): str(value or "").strip() for key, value in row.items() if key is not None})
        return headers, rows
    except csv.Error as error:
        raise ValueError(f"Could not read CSV: {error}") from error


def _normalize_mapping(
    headers: list[str], mapping: dict[str, str] | None, *, allow_incomplete: bool = False,
) -> dict[str, str]:
    selected = auto_mapping(headers) if mapping is None or not mapping else dict(mapping)
    unknown_fields = set(selected) - set(FIELDS)
    if unknown_fields:
        raise ValueError(f"Unknown lookup field: {sorted(unknown_fields)[0]}.")
    for field, header in selected.items():
        if not isinstance(header, str) or header not in headers:
            raise ValueError(f"Choose a CSV column for {FIELDS[field]['label']}.")
    missing = [field for field, metadata in FIELDS.items() if metadata["required"] and not selected.get(field)]
    if missing and not allow_incomplete:
        labels = ", ".join(FIELDS[field]["label"] for field in missing)
        raise ValueError(f"Map the required columns: {labels}.")
    return selected


def _mapped_orders(raw_rows: list[dict[str, str]], mapping: dict[str, str]) -> tuple[list[dict[str, str]], list[str]]:
    orders: list[dict[str, str]] = []
    errors: list[str] = []
    seen: set[tuple[str, str]] = set()
    limits = {
        "order_number": 100,
        "phone_suffix": 8,
        "status": 160,
        "tracking_info": 500,
        "carrier": 100,
        "tracking_number": 160,
        "tracking_url": 500,
        "next_step": 500,
        "support_instructions": 500,
    }
    for index, raw in enumerate(raw_rows, start=2):
        order = {field: str(raw.get(header, "") or "").strip() for field, header in mapping.items()}
        if not any(order.values()):
            continue
        invalid = []
        for field, metadata in FIELDS.items():
            value = order.get(field, "")
            if metadata["required"] and not value:
                invalid.append(f"missing {metadata['label'].lower()}")
            if len(value) > limits[field] or any(ord(char) < 32 and char not in "\t" for char in value):
                invalid.append(f"invalid {metadata['label'].lower()}")
        suffix = order.get("phone_suffix", "")
        if suffix and not re.fullmatch(r"\d{2,8}", suffix):
            invalid.append("phone suffix must contain 2 to 8 digits only")
        pair = (order.get("order_number", ""), suffix)
        if all(pair) and pair in seen:
            invalid.append("duplicate order number and phone suffix")
        if invalid:
            errors.append(f"Row {index}: " + "; ".join(dict.fromkeys(invalid)) + ".")
            continue
        seen.add(pair)
        orders.append(order)
    if not orders and not errors:
        errors.append("CSV contains no orders.")
    return orders, errors


def preview_csv(source: str | bytes | Path, mapping: dict[str, str] | None = None) -> dict[str, Any]:
    """Parse and validate a CSV without changing the currently published dataset."""
    headers, raw_rows = _read_csv(source)
    selected = _normalize_mapping(headers, mapping, allow_incomplete=True)
    missing = [field for field, metadata in FIELDS.items() if metadata["required"] and not selected.get(field)]
    if missing:
        labels = ", ".join(FIELDS[field]["label"] for field in missing)
        return {
            "headers": headers,
            "mapping": selected,
            "count": 0,
            "preview": [],
            "errors": [f"Map the required columns: {labels}."],
        }
    orders, errors = _mapped_orders(raw_rows, selected)
    return {
        "headers": headers,
        "mapping": selected,
        "count": len(orders),
        "preview": orders[:5],
        "errors": errors[:20],
    }


def publish_csv(
    source: str | bytes | Path,
    mapping: dict[str, str] | None = None,
    state_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Validate a full CSV, then atomically replace the active merchant dataset."""
    preview = preview_csv(source, mapping)
    if preview["errors"]:
        raise ValueError("; ".join(preview["errors"]))
    if state_dir is None:
        from G4W.core.config import Config

        state_dir = Config.load().state_dir
    store = JsonStore(Path(state_dir) / "order-lookup.json", {"orders": []})
    # Preview only exposes five rows; parse again after validation for the complete replacement.
    headers, raw_rows = _read_csv(source)
    orders, errors = _mapped_orders(raw_rows, _normalize_mapping(headers, preview["mapping"]))
    if errors:
        raise ValueError("; ".join(errors))
    store.write({"orders": orders})
    return {"count": len(orders), "path": str(store.path)}


def mapping_json(mapping: dict[str, str]) -> str:
    """Small helper for the CLI's readable mapping output."""
    return json.dumps(mapping, ensure_ascii=False, sort_keys=True)
