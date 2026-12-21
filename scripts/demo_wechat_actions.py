"""本地演示微信群消息经真实 G4WService/iLink 协议链路处理与回复。"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import smoke_wechat_digest as replay_support  # noqa: E402
from G4W.wechat.group_digest import parse_digest_arguments  # noqa: E402


GROUP_ID = "demo-wechat-actions-synthetic-group"
SENDER_ID = "demo-wechat-actions-synthetic-user"
SUMMARY_MESSAGE_ID = "demo-wechat-actions-summary-command"
DEFAULT_ACTIONS = (
    ("demo-wechat-actions-1", "demo-wechat-actions-owner-1", "整理支付迁移检查表", "合成负责人甲", "明天"),
    ("demo-wechat-actions-2", "demo-wechat-actions-owner-2", "复核数据回滚步骤", "合成负责人乙", "后天"),
    ("demo-wechat-actions-3", "demo-wechat-actions-owner-3", "提交灰度验收记录", "合成负责人丙", "大后天"),
)
DEFAULT_CONTEXT = "合成背景：请核对检查范围、版本编号、交接状态与风险记录，并逐项保留处理结果供其他成员复核。"
WORKSPACE_MARKER = ".g4w-demo-wechat-actions.json"
WORKSPACE_RUNS_DIR = "runs"
WORKSPACE_FORMAT = "g4w-demo-wechat-actions-workspace"


def default_messages() -> list[dict]:
    today = datetime.now(replay_support.SHANGHAI).date()
    return [
        {
            "message_id": message_id,
            "group_id": GROUP_ID,
            "sender_id": sender_id,
            "text": (
                f"行动项：{task}。负责人：{owner}。期限：{deadline}。"
                f"{DEFAULT_CONTEXT * 28}"
            ),
            "date": today.isoformat(),
            "hour": 9 + index,
        }
        for index, (message_id, sender_id, task, owner, deadline) in enumerate(DEFAULT_ACTIONS, start=1)
    ]


def load_messages(input_path: Path | None) -> list[dict]:
    date_default = datetime.now(replay_support.SHANGHAI).date().isoformat()
    if input_path is None:
        return default_messages()

    try:
        value = json.loads(input_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"无法读取 --input JSON 文件 {input_path}: {error}") from error

    if isinstance(value, dict):
        values = [value]
    elif isinstance(value, list):
        values = value
    else:
        raise ValueError("--input 顶层必须是单条消息对象或消息对象数组")
    if not values:
        raise ValueError("--input 消息数组不能为空")

    messages = []
    for index, item in enumerate(values, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"--input 第 {index} 条消息必须是 JSON 对象")
        unexpected = set(item) - {"text", "group_id", "sender_id", "message_id", "date", "hour"}
        if unexpected:
            names = ", ".join(sorted(unexpected))
            raise ValueError(f"--input 第 {index} 条消息包含不支持的字段: {names}")

        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"--input 第 {index} 条消息的 text 必须是非空字符串")
        message_id = item.get("message_id", f"demo-wechat-actions-{index}")
        group_id = item.get("group_id", GROUP_ID)
        sender_id = item.get("sender_id", SENDER_ID)
        date = item.get("date", date_default)
        hour = item.get("hour", 10)
        for field_name, field_value in (
            ("message_id", message_id),
            ("group_id", group_id),
            ("sender_id", sender_id),
            ("date", date),
        ):
            if not isinstance(field_value, str) or not field_value.strip():
                raise ValueError(f"--input 第 {index} 条消息的 {field_name} 必须是非空字符串")
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError as error:
            raise ValueError(f"--input 第 {index} 条消息的 date 必须采用 YYYY-MM-DD 格式") from error
        if isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour <= 23:
            raise ValueError(f"--input 第 {index} 条消息的 hour 必须是 0 到 23 的整数")
        messages.append({
            "message_id": message_id,
            "group_id": group_id,
            "sender_id": sender_id,
            "text": text,
            "date": date,
            "hour": hour,
        })

    ids = [message["message_id"] for message in messages]
    if len(set(ids)) != len(ids):
        raise ValueError("--input 中的 message_id 必须唯一")
    groups = {message["group_id"] for message in messages}
    if len(groups) != 1:
        raise ValueError("--input 中的消息必须属于同一个群")
    return messages


def digest_arguments(
    inputs: list[dict], *, owner: str | None = None,
    start_date: str | None = None, end_date: str | None = None,
) -> str:
    report_start = start_date if start_date is not None else min(item["date"] for item in inputs)
    report_end = end_date if end_date is not None else max(item["date"] for item in inputs)
    arguments = f"{report_start} {report_end}"
    if owner is not None:
        arguments += f" 负责人 {owner}"
    parse_digest_arguments(arguments)
    return arguments


def create_workspace_run(workspace: Path) -> Path:
    if workspace.is_symlink():
        raise ValueError(f"--workspace 不能是符号链接: {workspace}")
    if workspace.exists() and not workspace.is_dir():
        raise ValueError(f"--workspace 必须是目录: {workspace}")

    workspace.mkdir(parents=True, exist_ok=True)
    workspace = workspace.resolve()
    marker = workspace / WORKSPACE_MARKER
    runs_dir = workspace / WORKSPACE_RUNS_DIR
    entries = {item.name for item in workspace.iterdir()}

    if not entries:
        with marker.open("x", encoding="utf-8") as stream:
            json.dump({"format": WORKSPACE_FORMAT, "version": 1}, stream)
            stream.write("\n")
    else:
        if marker.name not in entries or entries - {marker.name, WORKSPACE_RUNS_DIR}:
            raise ValueError(
                f"--workspace 只能指向空目录或本演示创建的工作区；拒绝触碰现有内容: {workspace}"
            )
        if marker.is_symlink() or not marker.is_file():
            raise ValueError(f"--workspace 演示标记必须是普通文件: {marker}")
        try:
            marker_value = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise ValueError(f"--workspace 演示标记无效: {marker}: {error}") from error
        if marker_value != {"format": WORKSPACE_FORMAT, "version": 1}:
            raise ValueError(f"--workspace 不是可安全复用的本地演示目录: {workspace}")

    if runs_dir.is_symlink():
        raise ValueError(f"--workspace 的 runs 目录不能是符号链接: {runs_dir}")
    runs_dir.mkdir(exist_ok=True)
    if not runs_dir.is_dir():
        raise ValueError(f"--workspace 的 runs 路径必须是目录: {runs_dir}")
    return Path(tempfile.mkdtemp(prefix="run-", dir=runs_dir))


def replay(
    root: Path, inputs: list[dict], *, owner: str | None = None,
    start_date: str | None = None, end_date: str | None = None,
    lookup_number: int | None = None,
    export_markdown: Path | None = None,
    export_calendar: Path | None = None,
) -> dict:
    arguments = digest_arguments(inputs, owner=owner, start_date=start_date, end_date=end_date)
    report_start, report_end, selector = parse_digest_arguments(arguments)
    root.mkdir(parents=True, exist_ok=True)
    fixture = replay_support.ILinkFixture(root)
    base_url = fixture.start()
    log_path = root / "service.log"
    process = None
    results = []
    calls = []
    try:
        with log_path.open("w", encoding="utf-8") as log:
            environment = {
                "HOME": str(root),
                "PATH": os.defpath,
                "PYTHONIOENCODING": "utf-8",
                "TMPDIR": str(root),
                "G4W_GROUP_DIGEST_TIMEZONE": "Asia/Shanghai",
            }
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    str(Path(replay_support.__file__).resolve()),
                    "--work-dir",
                    str(root),
                    "--service",
                    base_url,
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                env=environment,
            )
            replay_support.wait_for(lambda: (root / "ready").exists(), process, "本地 G4WService 启动")

            for item in inputs:
                message = replay_support.raw_message(
                    item["message_id"],
                    item["group_id"],
                    item["text"],
                    item["date"],
                    hour=item["hour"],
                    sender_id=item["sender_id"],
                )
                event, delivery, reply, message_calls = replay_support.send_and_wait(
                    fixture, process, root, message, include_calls=True,
                )
                calls.extend(message_calls)
                results.append({
                    "messageId": item["message_id"],
                    "groupId": item["group_id"],
                    "senderId": item["sender_id"],
                    "text": item["text"],
                    "eventType": event.get("type"),
                    "deliveryStatus": delivery.get("status"),
                    "reply": reply,
                })

            group_id = inputs[0]["group_id"]
            digest_dir = root / "state" / "group-digests"
            previous_exports = set(digest_dir.glob("*.md")) if export_markdown is not None else set()
            command_text = f"/群摘要 {arguments}"
            command_id = SUMMARY_MESSAGE_ID
            while command_id in {item["message_id"] for item in inputs}:
                command_id = f"{command_id}-next"
            command_input = {
                "message_id": command_id,
                "group_id": group_id,
                "sender_id": inputs[0]["sender_id"],
                "text": command_text,
                "date": report_end.isoformat(),
                "hour": 23,
            }
            command = replay_support.raw_message(
                command_input["message_id"],
                command_input["group_id"],
                command_input["text"],
                command_input["date"],
                hour=command_input["hour"],
                sender_id=command_input["sender_id"],
            )
            event, delivery, reply, command_calls = replay_support.send_and_wait(
                fixture, process, root, command, include_calls=True,
            )
            calls.extend(command_calls)
            results.append({
                "messageId": command_input["message_id"],
                "groupId": command_input["group_id"],
                "senderId": command_input["sender_id"],
                "text": command_input["text"],
                "eventType": event.get("type"),
                "deliveryStatus": delivery.get("status"),
                "reply": reply,
            })
            summary_exports = set(digest_dir.glob("*.md")) - previous_exports

            lookup_reply = None
            if lookup_number is not None:
                lookup_id = f"{command_id}-lookup"
                lookup_input = {
                    "message_id": lookup_id,
                    "group_id": group_id,
                    "sender_id": inputs[0]["sender_id"],
                    "text": f"/群摘要 {arguments} 回查 {lookup_number}",
                    "date": report_end.isoformat(),
                    "hour": 23,
                }
                lookup_command = replay_support.raw_message(
                    lookup_input["message_id"],
                    lookup_input["group_id"],
                    lookup_input["text"],
                    lookup_input["date"],
                    hour=lookup_input["hour"],
                    sender_id=lookup_input["sender_id"],
                )
                event, delivery, lookup_reply, lookup_calls = replay_support.send_and_wait(
                    fixture, process, root, lookup_command, include_calls=True,
                )
                calls.extend(lookup_calls)
                results.append({
                    "messageId": lookup_input["message_id"],
                    "groupId": lookup_input["group_id"],
                    "senderId": lookup_input["sender_id"],
                    "text": lookup_input["text"],
                    "eventType": event.get("type"),
                    "deliveryStatus": delivery.get("status"),
                    "reply": lookup_reply,
                })

            calendar_reply = None
            calendar_command_text = None
            if export_calendar is not None:
                previous_calendar_exports = set((root / "state").rglob("*.ics"))
                calendar_command_text = f"/群摘要 {arguments} 导出日历"
                calendar_id = f"{command_id}-calendar"
                while calendar_id in {item["messageId"] for item in results}:
                    calendar_id = f"{calendar_id}-next"
                calendar_input = {
                    "message_id": calendar_id,
                    "group_id": group_id,
                    "sender_id": inputs[0]["sender_id"],
                    "text": calendar_command_text,
                    "date": report_end.isoformat(),
                    "hour": 23,
                }
                calendar_command = replay_support.raw_message(
                    calendar_input["message_id"],
                    calendar_input["group_id"],
                    calendar_input["text"],
                    calendar_input["date"],
                    hour=calendar_input["hour"],
                    sender_id=calendar_input["sender_id"],
                )
                event, delivery, calendar_reply, calendar_calls = replay_support.send_and_wait(
                    fixture, process, root, calendar_command, include_calls=True,
                )
                calls.extend(calendar_calls)
                results.append({
                    "messageId": calendar_input["message_id"],
                    "groupId": calendar_input["group_id"],
                    "senderId": calendar_input["sender_id"],
                    "text": calendar_input["text"],
                    "eventType": event.get("type"),
                    "deliveryStatus": delivery.get("status"),
                    "reply": calendar_reply,
                })

            if not calls:
                raise AssertionError("本地协议端没有捕获到 sendmessage 请求")
            if fixture.errors:
                raise AssertionError(f"本地 iLink fixture 报错: {fixture.errors}")
            process.send_signal(signal.SIGINT)
            if process.wait(timeout=10) != 0 or not (root / "stopped").exists():
                raise AssertionError("G4WService 未正常停止")
        result = {
            "boundary": "所有消息均在本机回放；待办摘要由正式 /群摘要 命令及现有待办处理链路生成。普通消息离线应答使用演示后端。不会连接真实微信、调用外部模型或读取生产凭据；本地接收成功不代表微信平台投递成功。",
            "messages": results,
            "sentTexts": [
                call["request"]["item_list"][0]["text_item"]["text"]
                for call in calls
            ],
            "sendmessageCalls": calls,
        }
        if lookup_reply is not None:
            result["lookupReply"] = lookup_reply
        if export_markdown is not None:
            from G4W.wechat.group_digest import render_action_checklist

            exports = summary_exports
            if len(exports) == 1:
                with next(iter(exports)).open(encoding="utf-8", newline="") as stream:
                    markdown = stream.read()
            elif not exports:
                date_label = report_start.isoformat() if report_start == report_end else f"{report_start} 至 {report_end}"
                empty_reply = f"所选日期（{date_label}）没有本群已记录的消息，未生成摘要文件"
                if reply != empty_reply:
                    raise ValueError(f"未找到本次正式摘要的 Markdown 文件，且正式摘要未确认无结果：{reply!r}")
                safe_group_id = " ".join(group_id.split()).replace("`", "")
                markdown = "\n".join([
                    f"# 群聊待办：{date_label}", "",
                    f"- 群 ID：`{safe_group_id}`",
                    f"- 负责人筛选：{selector or '全部（未筛选）'}",
                    "", "## 待办事项", "", empty_reply, "",
                ])
            else:
                raise ValueError("本次正式摘要生成了多个 Markdown 文件，无法确定待办清单来源。")
            checklist = render_action_checklist(markdown)
            destination = export_markdown.resolve()
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(checklist, encoding="utf-8")
            result["markdownExport"] = {
                "path": str(destination),
                "itemCount": sum(line.startswith("- [ ] ") for line in checklist.split("\n")),
            }
        if export_calendar is not None:
            calendar_exports = set((root / "state").rglob("*.ics")) - previous_calendar_exports
            if not calendar_exports and (
                "已导出：0 条；" in calendar_reply and "未生成日历文件" in calendar_reply
            ):
                result["calendarCommand"] = calendar_command_text
                result["calendarReply"] = calendar_reply
                result["calendarExport"] = {"path": None, "eventCount": 0}
            elif len(calendar_exports) != 1:
                raise ValueError(
                    f"本次正式日历命令应生成一个 .ics 文件，实际找到 {len(calendar_exports)} 个；"
                    f"正式回复：{calendar_reply}"
                )
            else:
                calendar_content = next(iter(calendar_exports)).read_bytes()
                destination = export_calendar.expanduser().resolve()
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(calendar_content)
                result["calendarCommand"] = calendar_command_text
                result["calendarReply"] = calendar_reply
                result["calendarExport"] = {
                    "path": str(destination),
                    "eventCount": sum(line == b"BEGIN:VEVENT" for line in calendar_content.splitlines()),
                }
        return result
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"本地微信动作演示失败: {error}\nService log:\n{detail}") from error
    finally:
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        fixture.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        add_help=False,
        description=__doc__,
        epilog=(
            "--input JSON 格式：单个对象或对象数组。每个对象必须有非空 text；可选字段为 "
            "group_id、sender_id、message_id、date（YYYY-MM-DD）和 hour（0–23）。\n"
            '消息示例：{"text":"行动项：补齐回归测试。负责人：合成负责人甲。期限：明天。"}。\n'
            "日历示例：python scripts/demo_wechat_actions.py --input examples/group_todo_demo/messages.json "
            "--start-date 2026-12-18 --end-date 2026-12-18 --owner 姓名:合成负责人甲 "
            "--export-calendar 群聊待办.ics\n"
            "日历由正式「/群摘要 … 导出日历」命令生成，仅保存到本地；不猜测期限，不接入真实微信。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-h", "--help", action="help", help="显示本帮助并退出")
    parser.add_argument(
        "--input",
        type=Path,
        metavar="JSON_FILE",
        help="读取本地 UTF-8 JSON 聊天文件；省略时演示默认合成群聊待办",
    )
    parser.add_argument(
        "--workspace", type=Path, metavar="PATH",
        help="在持久本地工作区中回放；仅接受空目录或本演示工作区，每次运行隔离存储",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出，供自动化检查使用")
    parser.add_argument(
        "--owner", metavar="负责人",
        help="按负责人筛选：自己、ID:<成员标识> 或 姓名:<姓名>；省略时不筛选负责人",
    )
    parser.add_argument(
        "--start-date", metavar="日期",
        help="摘要起始日期，格式为 YYYY-MM-DD；省略时使用输入消息的最早日期",
    )
    parser.add_argument(
        "--end-date", metavar="日期",
        help="摘要结束日期，格式为 YYYY-MM-DD；省略时使用输入消息的最晚日期",
    )
    parser.add_argument(
        "--lookup-number", type=int, metavar="编号",
        help="在正式待办清单回复后，按同一筛选条件回查待办编号及相邻原消息",
    )
    parser.add_argument(
        "--export-markdown", type=Path, metavar="文件路径",
        help="将正式摘要中已筛选的待办导出为本地 Markdown 清单；不会自动转发到微信",
    )
    parser.add_argument(
        "--export-calendar", type=Path, metavar="文件路径",
        help="显式调用同一筛选条件的正式群摘要日历命令，将实际生成的 .ics 文件保存到本地；省略时不导出日历",
    )
    args = parser.parse_args()
    try:
        inputs = load_messages(args.input)
        digest_arguments(inputs, owner=args.owner, start_date=args.start_date, end_date=args.end_date)
        if args.lookup_number is not None and args.lookup_number < 1:
            raise ValueError("--lookup-number 必须是大于零的整数。")
        for option, destination in (
            ("--export-markdown", args.export_markdown),
            ("--export-calendar", args.export_calendar),
        ):
            if destination is not None and args.input is not None:
                if destination.expanduser().resolve() == args.input.resolve() or (
                    destination.expanduser().exists() and destination.expanduser().samefile(args.input)
                ):
                    raise ValueError(f"{option} 不能覆盖 --input 输入文件，包括指向它的链接。")
        if args.export_markdown is not None and args.export_calendar is not None:
            if args.export_markdown.expanduser().resolve() == args.export_calendar.expanduser().resolve() or (
                args.export_markdown.expanduser().exists()
                and args.export_calendar.expanduser().exists()
                and args.export_markdown.expanduser().samefile(args.export_calendar.expanduser())
            ):
                raise ValueError("--export-calendar 与 --export-markdown 不能使用同一个输出文件，包括指向它的链接。")
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))

    replay_options = {
        "owner": args.owner,
        "start_date": args.start_date,
        "end_date": args.end_date,
        "lookup_number": args.lookup_number,
        "export_markdown": args.export_markdown,
        "export_calendar": args.export_calendar,
    }
    if args.workspace is not None:
        try:
            work_dir = create_workspace_run(args.workspace)
            result = replay(work_dir, inputs, **replay_options)
        except (OSError, RuntimeError, ValueError, AssertionError) as error:
            parser.error(str(error))
    else:
        temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
        with tempfile.TemporaryDirectory(prefix="g4w-demo-wechat-actions-", dir=temp_root) as work_dir:
            result = replay(Path(work_dir), inputs, **replay_options)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    print("本地微信待办试用（仅连接本机接收端；未登录或发送到真实微信）")
    print(f"说明：{result['boundary']}")
    print("\n原始消息：")
    for message in result["messages"][:len(inputs)]:
        print(f"\n[{message['date'] if 'date' in message else message['messageId']}] {message['senderId']}")
        print(message["text"])
    command_messages = result["messages"][len(inputs):]
    print(f"\n正式摘要命令：{command_messages[0]['text']}")
    if "lookupReply" in result:
        print(f"正式来源回查命令：{command_messages[1]['text']}")
    if "calendarCommand" in result:
        print(f"正式日历导出命令：{result['calendarCommand']}")
    print("\n实际发送内容（按本机 /sendmessage 捕获顺序）：")
    for index, text in enumerate(result["sentTexts"], start=1):
        print(f"\n--- 发送 {index} ---")
        print(text)
    if "lookupReply" in result:
        print("\n待办来源回查结果：")
        print(result["lookupReply"])
    if "markdownExport" in result:
        exported = result["markdownExport"]
        print(f"\nMarkdown 待办清单已导出到：{exported['path']}（{exported['itemCount']} 条）")
        print("仅保存到本地，未自动转发；本地回放与导出成功不代表微信平台接受投递或用户端可见。")
    if "calendarExport" in result:
        exported = result["calendarExport"]
        summary_line = next(
            (line for line in result["calendarReply"].splitlines() if line.startswith("已导出：")),
            None,
        )
        if summary_line is None:
            raise ValueError("正式日历回复缺少导出与跳过计数。")
        if exported["path"] is None:
            print(f"\n{summary_line}")
            print("\n本次没有明确可用的待办期限，未生成或覆盖任何日历输出文件。")
        else:
            print(f"\n📅 日历导出路径：{exported['path']}")
            print(summary_line)
            print("文件直接来自正式日历命令；仅保存到本地，未自动导入日历或转发到微信。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
