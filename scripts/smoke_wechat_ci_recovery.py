#!/usr/bin/env python3
"""Exercise the documented local WeChat todo demo against its checked-in data."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples" / "action_source_context" / "messages.json"
OWNER = "姓名:合成负责人甲"
START_DATE = "2026-12-19"
END_DATE = "2026-12-20"


def main() -> int:
    source_messages = json.loads(INPUT.read_text(encoding="utf-8"))
    assert any(item["message_id"] == "synthetic-action-source-002" for item in source_messages)
    assert any(item["message_id"] == "synthetic-action-source-008" for item in source_messages)

    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "demo_wechat_actions.py"),
            "--input",
            str(INPUT),
            "--owner",
            OWNER,
            "--start-date",
            START_DATE,
            "--end-date",
            END_DATE,
            "--lookup-number",
            "1",
            "--json",
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    result = json.loads(completed.stdout)
    messages = result["messages"]
    source_count = len(source_messages)
    summary, lookup = messages[source_count:]

    assert all(item["eventType"] == "wechat.user_message" for item in messages[:source_count])
    assert all(item["deliveryStatus"] == "sent" for item in messages)
    assert summary["text"] == f"/群摘要 {START_DATE} {END_DATE} 负责人 {OWNER}"
    assert lookup["text"] == f"/群摘要 {START_DATE} {END_DATE} 负责人 {OWNER} 回查 1"

    summary_reply = summary["reply"]
    assert f"{START_DATE} 至 {END_DATE}" in summary_reply
    assert "匹配待办：1 条" in summary_reply
    assert "负责人：合成负责人甲" in summary_reply
    assert "synthetic-action-source-008" in summary_reply
    assert "synthetic-action-source-002" not in summary_reply
    assert "synthetic-action-source-005" not in summary_reply
    assert "负责人：合成负责人乙" not in summary_reply

    lookup_reply = result["lookupReply"]
    assert "待办编号：1" in lookup_reply
    assert "synthetic-action-source-008" in lookup_reply
    assert "行动项：核对发布清单。负责人：合成负责人甲。期限：后天。" in lookup_reply
    assert "synthetic-action-context-007" in lookup_reply
    assert "昨天的检查结果已单独记录" in lookup_reply
    assert "synthetic-action-context-009" in lookup_reply
    assert "本条核对结果只关联今天的来源消息" in lookup_reply
    assert "synthetic-action-source-002" not in lookup_reply
    assert "synthetic-action-context-006" not in lookup_reply

    print("PASS: real local G4W demo replayed the checked-in group events.")
    print(f"PASS: owner {OWNER} and dates {START_DATE}..{END_DATE} select only source-008.")
    print("PASS: todo lookup exposes its source text and in-range neighboring context.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
