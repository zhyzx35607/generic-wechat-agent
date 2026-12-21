#!/usr/bin/env python3
"""用合成群聊首次体验本地群待办摘要、筛选和来源回查。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "scripts" / "demo_wechat_actions.py"
FIXTURE = ROOT / "examples" / "group_todo_demo" / "messages.json"
DEFAULT_OWNER = "姓名:合成负责人甲"
DEFAULT_START_DATE = "2026-12-18"
DEFAULT_END_DATE = "2026-12-18"
DEFAULT_LOOKUP_NUMBER = 2


def main() -> int:
    parser = argparse.ArgumentParser(
        add_help=False,
        description="使用合成群聊，在隔离工作区试用现有群摘要、负责人筛选和来源回查链路。",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        epilog=(
            "本演示只回放仓库内合成消息到本机 iLink/G4WService fixture；不会读取真实聊天、"
            "登录微信或向真实群聊发消息。示例：python scripts/demo_group_todos.py --workspace ./本地待办演示；"
            "日历示例：python scripts/demo_group_todos.py --workspace ./本地待办演示 "
            "--export-calendar ./群聊待办.ics（沿用日期和负责人筛选；省略该参数不导出日历）"
        ),
    )
    parser.add_argument("-h", "--help", action="help", help="显示本帮助并退出")
    parser.add_argument(
        "--workspace", required=True, type=Path, metavar="PATH",
        help="本地隔离工作区（服务状态与默认 Markdown 导出均写入此目录）",
    )
    parser.add_argument(
        "--owner", default=DEFAULT_OWNER, metavar="负责人",
        help="待办负责人筛选；使用 --all-owners 关闭筛选",
    )
    parser.add_argument(
        "--all-owners", action="store_true",
        help="显示所有负责人的待办，而不是默认只看合成负责人甲",
    )
    parser.add_argument(
        "--start-date", default=DEFAULT_START_DATE, metavar="YYYY-MM-DD",
        help="摘要日期范围起点",
    )
    parser.add_argument(
        "--end-date", default=DEFAULT_END_DATE, metavar="YYYY-MM-DD",
        help="摘要日期范围终点",
    )
    parser.add_argument(
        "--lookup-number", type=int, default=DEFAULT_LOOKUP_NUMBER, metavar="编号",
        help="回查清单中的待办编号；使用 --no-lookup 关闭回查",
    )
    parser.add_argument("--no-lookup", action="store_true", help="不回查待办来源")
    parser.add_argument(
        "--export-markdown", type=Path, metavar="PATH",
        help="Markdown 清单导出位置（默认写入工作区/runs/demo-outputs/群聊待办清单.md）",
    )
    parser.add_argument(
        "--export-calendar", type=Path, metavar="文件路径",
        help="调用正式群摘要日历命令，将同一筛选条件下实际生成的 .ics 文件保存到本地；不自动导入或转发",
    )
    parser.add_argument("--no-export", action="store_true", help="不导出 Markdown 清单")
    args = parser.parse_args()

    if args.all_owners and args.owner != DEFAULT_OWNER:
        parser.error("--all-owners 不能与自定义 --owner 同时使用")
    if args.lookup_number < 1:
        parser.error("--lookup-number 必须是大于零的整数")
    if args.no_lookup and args.lookup_number != DEFAULT_LOOKUP_NUMBER:
        parser.error("--no-lookup 不能与自定义 --lookup-number 同时使用")
    if args.no_export and args.export_markdown is not None:
        parser.error("--no-export 不能与 --export-markdown 同时使用")

    workspace_argument = args.workspace.expanduser()
    if workspace_argument.is_symlink():
        parser.error("--workspace 不能是符号链接")
    workspace = workspace_argument.resolve()
    try:
        workspace.mkdir(parents=True, exist_ok=True)
        messages = json.loads(FIXTURE.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        parser.error(f"无法准备本地演示工作区或合成群聊输入：{error}")
    if not isinstance(messages, list) or not messages:
        parser.error(f"合成群聊输入必须是非空消息数组：{FIXTURE}")

    owner = None if args.all_owners else args.owner
    lookup_number = None if args.no_lookup else args.lookup_number
    export_path = None
    if not args.no_export:
        export_path = (
            args.export_markdown
            or (workspace / "runs" / "demo-outputs" / "群聊待办清单.md")
        ).expanduser().resolve()

    command = [
        sys.executable,
        str(DEMO),
        "--workspace",
        str(workspace),
        "--input",
        str(FIXTURE),
        "--start-date",
        args.start_date,
        "--end-date",
        args.end_date,
    ]
    if owner is not None:
        command.extend(["--owner", owner])
    if lookup_number is not None:
        command.extend(["--lookup-number", str(lookup_number)])
    if export_path is not None:
        command.extend(["--export-markdown", str(export_path)])
    calendar_path = None
    if args.export_calendar is not None:
        calendar_path = args.export_calendar.expanduser().resolve()
        command.extend(["--export-calendar", str(calendar_path)])

    print("群聊待办首次体验｜合成数据，仅本机回放", flush=True)
    print("安全边界：不读取真实聊天、不登录微信、不向真实群聊发消息。", flush=True)
    print(f"隔离工作区：{workspace}", flush=True)
    print("\n合成群聊输入：", flush=True)
    for message in messages:
        print(
            f"[{message.get('date')} {message.get('hour'):02}:00] "
            f"{message.get('sender_id')}：{message.get('text')}",
            flush=True,
        )

    print("\n本次实际筛选与输出参数：", flush=True)
    print(f"- 日期范围：{args.start_date} 至 {args.end_date}", flush=True)
    print(f"- 负责人筛选：{owner if owner is not None else '全部负责人（已关闭筛选）'}", flush=True)
    print(f"- 来源回查：{lookup_number if lookup_number is not None else '关闭'}", flush=True)
    print(f"- Markdown 导出：{export_path if export_path is not None else '关闭'}", flush=True)
    if calendar_path is not None:
        print(f"- 日历导出：{calendar_path}（由同一正式群摘要链路生成）", flush=True)
    print("\n接下来调用现有 demo_wechat_actions.py，由正式群摘要链路处理并输出待办、来源和回查：", flush=True)
    print(f"$ {shlex.join(command)}\n", flush=True)

    completed = subprocess.run(command, cwd=ROOT, check=False)
    if completed.returncode:
        print(f"\n本地演示失败，底层命令退出码：{completed.returncode}", file=sys.stderr)
    else:
        print("\n回放完成：群聊待办摘要、筛选与已启用的回查和导出均已在本机执行。", flush=True)
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
