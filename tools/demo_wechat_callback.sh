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
