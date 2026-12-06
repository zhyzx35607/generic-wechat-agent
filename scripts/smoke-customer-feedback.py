#!/usr/bin/env python3
"""Exercise customer ratings through the live console API and signed callback."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import date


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
    parser = argparse.ArgumentParser(
        description="Exercise customer feedback through the live owner console API and signed WeChat callback."
    )
    parser.add_argument("--base-url", required=True, help="Base URL of the running G4W app")
    args = parser.parse_args()
    callback_token = os.environ.get("G4W_WECHAT_CALLBACK_TOKEN", "")
    if not callback_token:
        parser.error("set G4W_WECHAT_CALLBACK_TOKEN to the token used by the running app")

    owner_token = os.environ.get("G4W_WEB_TOKEN", "")
    owner_headers = {"Authorization": f"Bearer {owner_token}"} if owner_token else {}
    run_id = uuid.uuid4().hex[:10]
    customer = f"smoke-feedback-{run_id}"
    skipped_customer = f"smoke-feedback-skip-{run_id}"
    exit_customer = f"smoke-feedback-exit-{run_id}"
    message_number = 0

    def owner_request(path: str, *, method: str = "GET", payload=None) -> dict:
        raw = request(args.base_url, path, method=method, payload=payload, headers=owner_headers)
        return json.loads(raw.decode("utf-8"))

    def callback(text: str, follower: str) -> str:
        nonlocal message_number
        message_number += 1
        timestamp = str(int(time.time()))
        nonce = f"customer-feedback-{run_id}-{message_number}"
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
        reply = ET.fromstring(response).findtext("Content") or ""
        print(f"\n{follower} ← {text}\n{reply}")
        return reply

    def start_and_choose(follower: str, score: int) -> str:
        entry = callback("评价", follower)
        if not any(marker in entry for marker in ("1", "一", "评分", "打分")):
            raise RuntimeError(f"Rating entry did not present a score selection: {entry!r}")
        next_step = callback(str(score), follower)
        if not any(marker in next_step for marker in ("留言", "评论", "补充", "跳过", "意见")):
            raise RuntimeError(f"Score selection did not advance to the optional comment step: {next_step!r}")
        return next_step

    def feedback_items(data: dict) -> list[dict]:
        items = data.get("feedback", [])
        if not isinstance(items, list):
            raise RuntimeError(f"Owner console returned an invalid feedback list: {data!r}")
        return items

    request(args.base_url, "/health")
    console_html = request(args.base_url, "/").decode("utf-8")
    if 'id="customer-feedback-panel"' not in console_html:
        raise RuntimeError("The owner console did not serve the customer-feedback panel.")
    current_settings = owner_request("/api/customer-feedback/settings").get("settings", {})
    invitation = f"Smoke invitation {run_id}"
    owner_request("/api/customer-feedback/settings", method="PUT", payload={"invitation_text": invitation})
    try:
        invitation_reply = callback("评价", exit_customer)
        if invitation not in invitation_reply:
            raise RuntimeError(f"Saved invitation text was not used by the callback: {invitation_reply!r}")
        exit_reply = callback("0", exit_customer)
        if not any(word in exit_reply for word in ("退出", "取消", "结束")):
            raise RuntimeError(f"Exit command did not close the rating conversation: {exit_reply!r}")
    finally:
        owner_request("/api/customer-feedback/settings", method="PUT", payload={
            "invitation_text": current_settings.get("invitation_text", "欢迎评价本次体验。"),
        })

    start_and_choose(customer, 5)
    acknowledgement = callback("演示体验很好，服务及时。", customer)
    if not any(word in acknowledgement for word in ("谢谢", "感谢", "收到", "已记录", "评价")):
        raise RuntimeError(f"Customer did not receive a clear rating acknowledgement: {acknowledgement!r}")

    start_and_choose(skipped_customer, 4)
    skipped_acknowledgement = callback("跳过", skipped_customer)
    if not any(word in skipped_acknowledgement for word in ("谢谢", "感谢", "收到", "已记录", "评价")):
        raise RuntimeError(f"Skipping the optional comment did not complete the rating: {skipped_acknowledgement!r}")

    query = urllib.parse.urlencode({"from": date.today().isoformat(), "score": 5})
    owner_view = owner_request(f"/api/customer-feedback?{query}")
    saved = next(
        (
            item for item in feedback_items(owner_view)
            if customer in {
                str(item.get("customer_id", "")),
                str(item.get("follower_id", "")),
                str(item.get("openid", "")),
            }
        ),
        None,
    )
    if not saved or saved.get("score") != 5 or "服务及时" not in str(saved.get("comment", "")):
        raise RuntimeError(f"Completed rating was not persisted in the owner console: {saved!r}")
    customer_url = str(saved.get("customer_url", ""))
    if "#lead-capture-panel" not in customer_url or customer not in urllib.parse.unquote(customer_url):
        raise RuntimeError(f"Feedback did not link to the matching customer record: {customer_url!r}")
    distribution = owner_view.get("distribution", {})
    score_fives = distribution.get("5", distribution.get(5)) if isinstance(distribution, dict) else None
    if score_fives is None or int(score_fives) < 1:
        raise RuntimeError(f"Owner console did not report the rating distribution: {distribution!r}")

    feedback_id = saved.get("id")
    if not feedback_id:
        raise RuntimeError(f"Saved feedback did not include an ID: {saved!r}")
    updated = owner_request(
        f"/api/customer-feedback/{urllib.parse.quote(str(feedback_id), safe='')}",
        method="PATCH",
        payload={"status": "跟进中", "internal_note": f"Smoke follow-up {run_id}"},
    )
    updated_item = updated.get("feedback", updated)
    if (
        updated_item.get("follow_up_status", updated_item.get("status")) != "跟进中"
        or updated_item.get("internal_note") != f"Smoke follow-up {run_id}"
    ):
        raise RuntimeError(f"Follow-up status or internal note was not saved: {updated!r}")

    csv_query = urllib.parse.urlencode({"from": date.today().isoformat(), "score": 5})
    csv_content = request(args.base_url, f"/api/customer-feedback.csv?{csv_query}", headers=owner_headers)
    rows = list(csv.DictReader(io.StringIO(csv_content.decode("utf-8-sig"))))
    exported = next(
        (
            row for row in rows
            if customer in {row.get("customer_id", ""), row.get("follower_id", ""), row.get("openid", "")}
        ),
        None,
    )
    if (
        not exported or exported.get("score") != "5"
        or exported.get("follow_up_status") != "跟进中"
        or exported.get("internal_note") != f"Smoke follow-up {run_id}"
        or "服务及时" not in " ".join(exported.values())
    ):
        raise RuntimeError(f"Feedback CSV did not include the submitted rating and comment: {rows!r}")

    print("\nCustomer-feedback smoke passed: live callback transitions, persistence, optional comment, exit, owner follow-up, distribution, and CSV export.")
    print("This verifies the application callback handler and console API; it does not verify WeChat platform delivery.")


if __name__ == "__main__":
    main()
