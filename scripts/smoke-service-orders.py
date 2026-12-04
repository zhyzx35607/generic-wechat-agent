#!/usr/bin/env python3
"""Exercise service-order management and privacy through the live app."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET


def request(base_url: str, path: str, *, method: str = "GET", payload=None, body=None, headers=None) -> bytes:
    data = body
    request_headers = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    outgoing = urllib.request.Request(
        base_url.rstrip("/") + path, data=data, headers=request_headers, method=method,
    )
    try:
        with urllib.request.urlopen(outgoing, timeout=15) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{path} returned HTTP {error.code}: {detail}") from error


def main() -> None:
    parser = argparse.ArgumentParser(description="Exercise service orders through the live console API and signed WeChat callback.")
    parser.add_argument("--base-url", required=True, help="Base URL of the running G4W app")
    args = parser.parse_args()
    callback_token = os.environ.get("G4W_WECHAT_CALLBACK_TOKEN", "")
    if not callback_token:
        parser.error("set G4W_WECHAT_CALLBACK_TOKEN to the token used by the running app")

    owner_token = os.environ.get("G4W_WEB_TOKEN", "")
    owner_headers = {"Authorization": f"Bearer {owner_token}"} if owner_token else {}
    run_id = uuid.uuid4().hex[:10].upper()
    customer_a = f"smoke-customer-a-{run_id}"
    customer_b = f"smoke-customer-b-{run_id}"
    order_a = f"SVC-A-{run_id}"
    order_b = f"SVC-B-{run_id}"

    def owner_request(path: str, *, method: str = "GET", payload=None) -> dict:
        raw = request(args.base_url, path, method=method, payload=payload, headers=owner_headers)
        return json.loads(raw.decode("utf-8"))

    def callback(text: str, follower: str, message_number: int) -> str:
        timestamp = str(int(time.time()))
        nonce = f"service-orders-{run_id}-{message_number}"
        signature = hashlib.sha1("".join(sorted((callback_token, timestamp, nonce))).encode()).hexdigest()
        query = urllib.parse.urlencode({"signature": signature, "timestamp": timestamp, "nonce": nonce})
        message = ET.Element("xml")
        for name, value in (
            ("ToUserName", "gh_demo_account"),
            ("FromUserName", follower),
            ("CreateTime", timestamp),
            ("MsgType", "text"),
            ("Content", text),
            ("MsgId", str(message_number)),
        ):
            ET.SubElement(message, name).text = value
        response = request(
            args.base_url,
            "/wechat/callback?" + query,
            method="POST",
            body=ET.tostring(message, encoding="utf-8", xml_declaration=True),
            headers={"Content-Type": "application/xml; charset=utf-8"},
        )
        xml = ET.fromstring(response)
        reply = xml.findtext("Content") or ""
        print(f"\n{follower} ← {text}\n{reply}")
        return reply

    request(args.base_url, "/health")
    first = owner_request("/api/service-orders", method="POST", payload={
        "customer_id": customer_a,
        "order_number": order_a,
        "title": "演示维修服务",
        "expected_completion": "2026-12-18",
        "milestones": [{"title": "已受理", "status": "进行中"}],
    })
    second = owner_request("/api/service-orders", method="POST", payload={
        "customer_id": customer_b,
        "order_number": order_b,
        "title": "演示安装服务",
        "expected_completion": "2026-12-20",
        "milestones": [{"title": "已受理", "status": "进行中"}],
    })
    order_a_id = first.get("id") or first.get("order", {}).get("id")
    order_b_id = second.get("id") or second.get("order", {}).get("id")
    if not order_a_id or not order_b_id:
        raise RuntimeError(f"Console did not return service-order IDs: {first!r}, {second!r}")

    owner_request(f"/api/service-orders/{order_a_id}/milestones", method="POST", payload={
        "title": "配件已到，安排上门",
        "status": "进行中",
    })
    owner_request(f"/api/service-orders/{order_a_id}/milestones", method="POST", payload={
        "title": "维修完成",
        "status": "已完成",
    })

    owner_view = owner_request("/api/service-orders")
    saved_orders = owner_view.get("orders", [])
    saved_a = next((item for item in saved_orders if item.get("id") == order_a_id), None)
    if not saved_a or saved_a.get("status") != "已完成":
        raise RuntimeError(f"Completed progress was not saved in the owner console: {saved_a!r}")
    if not saved_a.get("milestones") or saved_a["milestones"][-1].get("title") != "维修完成":
        raise RuntimeError(f"Latest milestone was not saved: {saved_a!r}")

    listed_a = callback("订单进度", customer_a, 1)
    if order_a not in listed_a or "维修完成" not in listed_a or order_b in listed_a:
        raise RuntimeError(f"Customer A received an incorrect order list: {listed_a!r}")
    queried_a = callback(f"订单进度 {order_a}", customer_a, 2)
    if order_a not in queried_a or "维修完成" not in queried_a:
        raise RuntimeError(f"Customer A could not read their latest progress: {queried_a!r}")
    listed_b = callback("订单进度", customer_b, 3)
    if order_b not in listed_b or order_a in listed_b:
        raise RuntimeError(f"Customer B received an incorrect order list: {listed_b!r}")
    private_query = callback(f"订单进度 {order_a}", customer_b, 4)
    if order_a in private_query or "演示维修服务" in private_query:
        raise RuntimeError(f"Customer B received Customer A's order: {private_query!r}")

    print("\nService-order smoke passed: console creation, manual milestone updates, completion, customer progress queries, and customer isolation.")


if __name__ == "__main__":
    main()
