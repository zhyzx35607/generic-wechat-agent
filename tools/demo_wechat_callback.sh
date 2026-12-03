#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
demo_dir="$(mktemp -d "$repo_root/.wechat-callback-demo.XXXXXX")"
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
state_dir="$demo_dir/state"
mkdir -p "$state_dir"
export G4W_STATE_DIR="$state_dir"
export G4W_WECHAT_CALLBACK_TOKEN=""
export G4W_WEB_TOKEN=""

python3 - "$state_dir/keyword-faq.json" <<'PY'
import json
import sys

with open(sys.argv[1], "w", encoding="utf-8") as faq_file:
    json.dump({"groups": [{"name": "营业时间", "keywords": ["营业时间", "几点开门"], "answer": "初始时间：9:00-17:00"}]}, faq_file, ensure_ascii=False)
PY

cd "$repo_root"
python3 -m G4W web --host 127.0.0.1 --port "$port" >"$demo_dir/server.log" 2>&1 &
server_pid=$!

for _ in $(seq 1 60); do
  if curl --silent --fail "http://127.0.0.1:$port/health" >/dev/null; then
    break
  fi
  if ! kill -0 "$server_pid" 2>/dev/null; then
    cat "$demo_dir/server.log" >&2
    exit 1
  fi
  sleep 0.25
done

request_file="$repo_root/docs/examples/wechat-text-message.xml"
response_file="$demo_dir/response.xml"
curl --silent --show-error --fail \
  -H 'Content-Type: text/xml; charset=utf-8' \
  --data-binary "@$request_file" \
  "http://127.0.0.1:$port/wechat/callback" > "$response_file"
python3 - "$response_file" "初始时间：9:00-17:00" <<'PY'
import sys
import xml.etree.ElementTree as ET

answer = ET.parse(sys.argv[1]).findtext("Content")
assert answer == sys.argv[2], answer
print(f"Initial callback reply: {answer}")
PY

python3 - "$state_dir/keyword-faq.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as faq_file:
    faq = json.load(faq_file)
faq["groups"][0]["answer"] = "更新后时间：10:00-18:00"
with open(sys.argv[1], "w", encoding="utf-8") as faq_file:
    json.dump(faq, faq_file, ensure_ascii=False)
PY

curl --silent --show-error --fail \
  -H 'Content-Type: text/xml; charset=utf-8' \
  --data-binary "@$request_file" \
  "http://127.0.0.1:$port/wechat/callback" > "$response_file"
python3 - "$response_file" "更新后时间：10:00-18:00" <<'PY'
import sys
import xml.etree.ElementTree as ET

answer = ET.parse(sys.argv[1]).findtext("Content")
assert answer == sys.argv[2], answer
print(f"Reloaded callback reply: {answer}")
PY

python3 - "$port" <<'PY'
import csv
import io
import json
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

base_url = f"http://127.0.0.1:{sys.argv[1]}"


def api(method, path, payload=None):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        base_url + path, data=body, method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return response.read()


api("PUT", "/api/lead-capture/forms", {
    "forms": [{
        "id": "appointment", "name": "预约咨询",
        "consent_text": "我同意为处理本次预约收集并使用这些信息。",
        "fields": [
            {"key": "name", "label": "怎么称呼您", "required": True},
            {"key": "phone", "label": "联系电话", "required": True},
            {"key": "request_type", "label": "需求类型", "required": True},
            {"key": "preferred_time", "label": "方便联系时间", "required": True},
            {"key": "requirements", "label": "其他要求", "required": True},
        ],
    }],
    "keyword_triggers": [],
})
api("PUT", "/api/keyword-faq", {
    "groups": [{
        "name": "预约咨询", "keywords": ["预约咨询"], "answer": "",
        "lead_form_id": "appointment",
    }],
})


def post_callback(text, index):
    message = ET.Element("xml")
    values = {
        "ToUserName": "gh_demo_account",
        "FromUserName": "openid_demo_user",
        "CreateTime": str(1700000010 + index),
        "MsgType": "text",
        "Content": text,
        "MsgId": f"demo-lead-{index}",
    }
    for name, value in values.items():
        ET.SubElement(message, name).text = value
    request = urllib.request.Request(
        base_url + "/wechat/callback", data=ET.tostring(message, encoding="utf-8"),
        headers={"Content-Type": "text/xml; charset=utf-8"}, method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        reply = ET.fromstring(response.read()).findtext("Content", default="")
    print(f"Lead callback reply: {reply}")
    return reply


messages = [
    "我要预约咨询", "同意", "王女士", "13800138000", "到店咨询", "周五下午", "需要无障碍停车位",
]
replies = [post_callback(text, index) for index, text in enumerate(messages, start=1)]
assert "我同意为处理本次预约" in replies[0]
assert "已收到您的需求" in replies[-1]

leads = json.loads(api("GET", "/api/leads?status=new"))["leads"]
assert len(leads) == 1, leads
lead = leads[0]
assert lead["data"]["phone"] == "13800138000"
assert lead["data"]["requirements"] == "需要无障碍停车位"
assert lead["consent_text"] == "我同意为处理本次预约收集并使用这些信息。"

api("PATCH", f"/api/leads/{lead['id']}", {
    "status": "completed", "assigned_to": "客服甲", "tag": "预约",
})
query = urllib.parse.urlencode({"status": "completed", "tag": "预约", "assignee": "客服甲"})
filtered = json.loads(api("GET", f"/api/leads?{query}"))["leads"]
assert len(filtered) == 1 and filtered[0]["id"] == lead["id"]
export = api("GET", "/api/leads/export.csv?" + query).decode("utf-8-sig")
rows = list(csv.DictReader(io.StringIO(export)))
assert rows[0]["status"] == "completed"
assert rows[0]["联系电话 (phone)"] == "13800138000"
assert rows[0]["其他要求 (requirements)"] == "需要无障碍停车位"
print("Owner inbox confirmed one completed request. CSV export contains all collected fields.")
PY
