export TMPDIR="${TMPDIR:-/tmp}"
mkdir -p "$TMPDIR"
export G4W_GROUP_DIGEST_TIMEZONE=Asia/Shanghai
G4W_ACTION_DEMO="$(mktemp -d "$TMPDIR/g4w-action-markdown-XXXXXX")"
cat > "$G4W_ACTION_DEMO/聊天样例.json" <<'JSON'
[
  {
    "group_id": "demo-project",
    "sender_id": "member-a",
    "message_id": "m-001",
    "date": "2026-12-18",
    "hour": 9,
    "text": "待办：完成支付接口联调；负责人：合成负责人甲；期限：后天"
  },
  {
    "group_id": "demo-project",
    "sender_id": "member-a",
    "message_id": "m-002",
    "date": "2026-12-19",
    "hour": 10,
    "text": "待办：核对验收清单；负责人：合成负责人甲"
  },
  {
    "group_id": "demo-project",
    "sender_id": "member-b",
    "message_id": "m-003",
    "date": "2026-12-19",
    "hour": 14,
    "text": "待办：补齐回归测试；负责人：合成负责人乙；期限：明天"
  },
  {
    "group_id": "demo-project",
    "sender_id": "member-a",
    "message_id": "m-004",
    "date": "2026-12-20",
    "hour": 11,
    "text": "待办：更新上线说明；负责人：合成负责人甲；期限：昨天"
  },
  {
    "group_id": "demo-project",
    "sender_id": "member-b",
    "message_id": "m-005",
    "date": "2026-12-18",
    "hour": 16,
    "text": "待办：整理监控告警；期限：后天"
  }
]
JSON
python scripts/demo_wechat_actions.py \
  --input "$G4W_ACTION_DEMO/聊天样例.json" \
  --owner '姓名:合成负责人甲' \
  --start-date 2026-12-18 --end-date 2026-12-19 \
  --export-markdown "$G4W_ACTION_DEMO/群聊待办.md"
cat "$G4W_ACTION_DEMO/群聊待办.md"
