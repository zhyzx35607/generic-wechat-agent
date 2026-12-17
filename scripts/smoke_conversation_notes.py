#!/usr/bin/env python3
"""通过真实 CLI 验证会话个人备注的新增、修改、查找和删除。"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from generic_wechat_agent.service_inbox import ServiceInboxStore  # noqa: E402


CONTACT = "wx-smoke-conversation-notes"
PLATFORM = "gh-smoke-conversation-notes"
INITIAL_NOTE = "SMOKE-NOTE-INITIAL-ORDER-7F3A"
UPDATED_NOTE = "SMOKE-NOTE-UPDATED-LOYAL-CUSTOMER-9B2C"
INITIAL_KEYWORD = "INITIAL-ORDER-7F3A"
UPDATED_KEYWORD = "UPDATED-LOYAL-CUSTOMER-9B2C"


def run_cli(state_dir: Path, *arguments: str) -> str:
    environment = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL", "PYTHONPATH")
        if key in os.environ
    }
    environment.update({"G4W_STATE_DIR": str(state_dir), "TZ": "UTC"})
    result = subprocess.run(
        [sys.executable, "-m", "G4W", *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    output = f"{result.stdout}{result.stderr}"
    assert result.returncode == 0, (
        f"会话备注 CLI 命令失败（exit={result.returncode}）："
        f"python -m G4W {' '.join(arguments)}\n{output}"
    )
    return output


def main() -> int:
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    with tempfile.TemporaryDirectory(
        prefix="g4w-conversation-notes-smoke-",
        dir=temp_root,
    ) as temp_dir:
        state_dir = Path(temp_dir) / "state"
        state_dir.mkdir()
        conversation = ServiceInboxStore(state_dir).request_handoff(
            CONTACT,
            "合成会话：客户咨询订单后续。",
            "conversation-notes-smoke-message",
            "2026-12-10T09:30:00+00:00",
            PLATFORM,
        )
        conversation_id = conversation["id"]
        inbox_path = state_dir / "service-inbox.json"
        inbox_before = inbox_path.read_bytes()

        created = run_cli(
            state_dir,
            "conversation-note",
            "--conversation",
            conversation_id,
            "--note",
            INITIAL_NOTE,
        )
        assert "个人备注已保存" in created and INITIAL_NOTE in created, created

        updated = run_cli(
            state_dir,
            "conversation-note",
            "--conversation",
            conversation_id,
            "--note",
            UPDATED_NOTE,
        )
        assert "个人备注已保存" in updated and UPDATED_NOTE in updated, updated

        viewed = run_cli(
            state_dir,
            "conversation-note",
            "--conversation",
            conversation_id,
        )
        assert conversation_id in viewed and UPDATED_NOTE in viewed, viewed
        assert INITIAL_NOTE not in viewed, f"查看结果仍包含旧备注：{viewed}"

        old_search = run_cli(
            state_dir,
            "search-conversation-notes",
            "--keyword",
            INITIAL_KEYWORD,
        )
        assert old_search.strip() == "没有找到匹配的会话备注。", old_search

        found = run_cli(
            state_dir,
            "search-conversation-notes",
            "--keyword",
            UPDATED_KEYWORD,
        )
        assert conversation_id in found and UPDATED_NOTE in found, found

        deleted = run_cli(
            state_dir,
            "delete-conversation-note",
            "--conversation",
            conversation_id,
        )
        assert f"已删除会话 {conversation_id} 的个人备注" in deleted, deleted

        after_delete = run_cli(
            state_dir,
            "search-conversation-notes",
            "--keyword",
            UPDATED_KEYWORD,
        )
        assert after_delete.strip() == "没有找到匹配的会话备注。", after_delete

        inbox_after = inbox_path.read_bytes()
        assert inbox_after == inbox_before, (
            "会话备注 CLI 修改了 service-inbox.json："
            f"初始 {len(inbox_before)} 字节，结束 {len(inbox_after)} 字节。"
        )

    print(
        "会话个人备注冒烟验证通过：新增、修改、查看、按备注查找、删除后无搜索结果，"
        "且 service-inbox.json 字节保持不变。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
