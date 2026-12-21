from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

from icalendar import Calendar


ROOT = Path(__file__).resolve().parents[1]


def test_todo_calendar_smoke_replays_formal_entry_and_saves_real_files(tmp_path):
    completed = subprocess.run(
        [
            sys.executable, "-B", str(ROOT / "scripts/smoke_wechat_todo_calendar.py"),
            "--output-dir", str(tmp_path),
        ],
        cwd=ROOT,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, f"真实入口冒烟失败：{completed.stderr}\n{completed.stdout}"
    result = json.loads(completed.stdout)
    assert result["sourceMessagesUnchanged"] is True
    assert result["receivedMessageCount"] == 9
    assert [item.get("eventCount", 0) for item in result["commands"]] == [0, 3, 2]
    assert len(Calendar.from_ical((tmp_path / "sample.ics").read_bytes()).walk("VEVENT")) == 2
    assert len(Calendar.from_ical((tmp_path / "unfiltered.ics").read_bytes()).walk("VEVENT")) == 3
    assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8")) == result
