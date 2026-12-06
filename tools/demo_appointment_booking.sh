#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
demo_dir="$(mktemp -d "$repo_root/.appointment-demo.XXXXXX")"
server_pid=""

cleanup() {
  if [[ -n "$server_pid" ]]; then
    kill "$server_pid" 2>/dev/null || true
    wait "$server_pid" 2>/dev/null || true
  fi
  rm -rf "$demo_dir"
}
trap cleanup EXIT

port="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')"
export G4W_STATE_DIR="$demo_dir/state"
export G4W_WECHAT_CALLBACK_TOKEN="local-appointment-demo-token"
export G4W_WEB_TOKEN=""
export DEMO_BASE_URL="http://127.0.0.1:$port"
mkdir -p "$G4W_STATE_DIR"

cd "$repo_root"
python3 -m G4W web --host 127.0.0.1 --port "$port" >"$demo_dir/server.log" 2>&1 &
server_pid=$!

for _ in $(seq 1 80); do
  if curl --silent --fail "$DEMO_BASE_URL/health" >/dev/null; then
    break
  fi
  if ! kill -0 "$server_pid" 2>/dev/null; then
    cat "$demo_dir/server.log" >&2
    exit 1
  fi
  sleep 0.25
done

python3 - <<'PY'
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

base_url = os.environ["DEMO_BASE_URL"]
token = os.environ["G4W_WECHAT_CALLBACK_TOKEN"]


def request(path, *, method="GET", payload=None, body=None, headers=None):
    data = body
    request_headers = headers or {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request_headers = {**request_headers, "Content-Type": "application/json"}
    outgoing = urllib.request.Request(base_url + path, data=data, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(outgoing, timeout=10) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"{path} returned HTTP {error.code}: {error.read().decode(errors='replace')}") from error


def signed_callback(content, message_id, follower="follower-demo"):
    timestamp = str(int(time.time()))
    nonce = f"appointment-demo-{message_id}"
    signature = hashlib.sha1("".join(sorted((token, timestamp, nonce))).encode()).hexdigest()
    query = urllib.parse.urlencode({"signature": signature, "timestamp": timestamp, "nonce": nonce})
    root = ET.Element("xml")
    fields = (
        ("ToUserName", "gh_demo_account"),
        ("FromUserName", follower),
        ("CreateTime", timestamp),
        ("MsgType", "text"),
        ("Content", content),
        ("MsgId", str(message_id)),
    )
    for name, value in fields:
        ET.SubElement(root, name).text = value
    request_xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    response_xml = request(
        "/wechat/callback?" + query,
        method="POST",
        body=request_xml,
        headers={"Content-Type": "application/xml; charset=utf-8"},
    )
    reply = ET.fromstring(response_xml).findtext("Content") or ""
    print(f"\nWeChat message: {content}\nRequest XML: {request_xml.decode('utf-8')}\nReply XML: {response_xml.decode('utf-8')}")
    return reply


weekdays = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
settings = {
    "services": [{
        "id": "demo-consultation",
        "name": "示例咨询",
        "description": "30 分钟预约演示",
        "duration_minutes": 30,
        "active": True,
    }],
    "weekly_availability": {day: [{"start": "09:00", "end": "12:00"}] for day in weekdays},
    "blackout_dates": [],
    "slot_capacity": 1,
    "confirmation_template": "预约申请已提交：{service}，{date} {time}。联系人 {name}，电话 {phone}。",
}
request("/api/appointments/settings", method="PUT", payload=settings, headers={"Accept": "application/json"})
print("Published demo service and synthetic weekday slots through the owner console API.")

first_reply = signed_callback("预约", 1)
assert "示例咨询" in first_reply, first_reply
slots_reply = signed_callback("1", 2)
assert "示例咨询" in slots_reply, slots_reply
contact_reply = signed_callback("1", 3)
assert "姓名" in contact_reply and "电话" in contact_reply, contact_reply
confirmation = signed_callback("张三 13800000000", 4)
assert "等待商家确认" in confirmation, confirmation
assert "我的预约" in confirmation and "取消 " in confirmation, confirmation

owner_view = json.loads(request("/api/appointments").decode("utf-8"))
appointments = owner_view.get("appointments", [])
assert len(appointments) == 1, owner_view
appointment = appointments[0]
assert appointment["status"] == "pending", appointment
assert appointment["service_name"] == "示例咨询", appointment
assert appointment["name"] == "张三" and appointment["phone"] == "13800000000", appointment
booking_code = appointment["code"]
assert booking_code in confirmation, confirmation
booked_time = appointment["start"].replace("T", " ")
assert booked_time in confirmation, confirmation
print("\nOwner console appointment list:")
print(json.dumps(appointment, ensure_ascii=False, indent=2))

lookup = signed_callback("我的预约", 5)
assert booking_code in lookup and "待商家确认" in lookup, lookup

observer = "follower-appointment-smoke"
assert "示例咨询" in signed_callback("预约", 6, observer)
available_while_pending = signed_callback("1", 7, observer)
assert booked_time not in available_while_pending, available_while_pending

confirmed = json.loads(request(
    f"/api/appointments/{appointment['id']}/confirm", method="POST",
).decode("utf-8"))
assert confirmed["id"] == appointment["id"] and confirmed["status"] == "confirmed", confirmed
lookup = signed_callback("我的预约", 8)
assert booking_code in lookup and "已确认" in lookup, lookup

cancellation = signed_callback(f"取消 {booking_code}", 9)
assert "已取消预约" in cancellation, cancellation
owner_view = json.loads(request("/api/appointments").decode("utf-8"))
cancelled = next(item for item in owner_view["appointments"] if item["id"] == appointment["id"])
assert cancelled["status"] == "cancelled", cancelled

assert "示例咨询" in signed_callback("预约", 10, observer)
available_after_cancellation = signed_callback("1", 11, observer)
assert booked_time in available_after_cancellation, available_after_cancellation
print("\nCallback and owner-console smoke passed: appointment booked, viewed, cancelled, and returned to availability.")
PY
