import argparse
import csv
import json
import os
import signal
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

from ..core.config import Config
from ..memory.migration import bind_legacy_user, migrate_legacy


def _read_pid(path: Path) -> int:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except Exception:
        return 0


def _pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        process_query_limited_information = 0x1000
        still_active = 259
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))) and exit_code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _write_pid(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = _read_pid(path)
    if existing and existing != os.getpid() and _pid_is_running(existing):
        raise RuntimeError(f"G4W is already running (pid={existing})")
    path.write_text(f"{os.getpid()}\n", encoding="utf-8")


def _remove_own_pid(path: Path) -> None:
    if _read_pid(path) == os.getpid():
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def _format_search_time(value) -> str:
    if value is None or value == "":
        return "时间未知"
    try:
        if isinstance(value, (int, float)):
            parsed = datetime.fromtimestamp(value, timezone.utc).astimezone()
        else:
            text = str(value).strip()
            shanghai_suffix = " Asia/Shanghai"
            is_shanghai_time = text.endswith(shanghai_suffix)
            if is_shanghai_time:
                text = text[:-len(shanghai_suffix)].strip()
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if parsed.tzinfo is not None and not is_shanghai_time:
                parsed = parsed.astimezone()
        return parsed.strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, TypeError, ValueError):
        return str(value)


def _format_search_sender(role, sender) -> str:
    label = "客户" if role == "customer" else "客服"
    identity = str(sender or "").strip()
    return f"{label}（{identity}）" if identity else label


def stop_service(config: Config) -> dict:
    pid = _read_pid(config.pid_file)
    if not pid:
        return {"ok": True, "stopped": False, "message": "G4W is not running"}
    if not _pid_is_running(pid):
        config.pid_file.unlink(missing_ok=True)
        return {"ok": True, "stopped": False, "pid": pid, "message": "Removed stale PID file"}
    config.stop_marker_file.write_text(json.dumps({"pid": pid, "requestedAt": __import__("time").time()}), encoding="utf-8")
    if os.name == "nt":
        result = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "taskkill failed").strip())
    else:
        os.kill(pid, signal.SIGTERM)
    config.pid_file.unlink(missing_ok=True)
    return {"ok": True, "stopped": True, "pid": pid}


def main():
    parser = argparse.ArgumentParser(
        prog="python -m G4W",
        description=(
            "运行 G4W 微信智能助手和管理命令。使用 web 启动本地控制台后，"
            "可在「咨询收件箱」置顶会话、筛选未读并手动标记已读或未读。"
        ),
        epilog=(
            "优惠券活动在本地控制台创建和管理：先运行 `python -m G4W web`，\n"
            "再打开 http://127.0.0.1:8765。用户通过公众号发送活动关键词领取，\n"
            "店员可在控制台打开核销页扫描券码。\n"
            "搜索历史会话：`python -m G4W search --keyword 订单 --contact wxid --start-time 2026-12-01 --end-time 2026-12-16`。\n"
            "统计会话每日活动：`python -m G4W activity --conversation conv-id --start-date 2026-12-01 --end-date 2026-12-16`。\n"
            "将活动统计导出为 CSV：`python -m G4W activity --conversation conv-id --start-date 2026-12-01 --end-date 2026-12-16 --export-csv 活动统计.csv`。\n"
            "导出会话记录：`python -m G4W export --conversation conv-id --start 2026-12-01 --end 2026-12-16 --output 会话记录.md`。\n"
            "导出会话消息为 JSONL：`python -m G4W export --conversation conv-id --start 2026-12-01 --end 2026-12-16 --output 会话记录.jsonl --format jsonl`。\n"
            "也可省略 --keyword，仅按 --conversation、--sender 或时间范围筛选。\n"
            "将结果导出为 Markdown：`python -m G4W search --keyword 订单 --export 搜索结果.md`。\n"
            "将结果导出为 JSON：`python -m G4W search --keyword 订单 --export 搜索结果.json --export-format json`。\n"
            "导出格式默认为 Markdown；没有匹配结果时不会创建文件。时间支持 YYYY-MM-DD 或 ISO 日期时间；\n"
            "可用 --context-window 设置命中消息前后的上下文条数。\n"
            "会话置顶与未读：运行 `python -m G4W web --host 127.0.0.1 --port 8765`，\n"
            "打开控制台的「咨询收件箱」，使用会话卡片上的「置顶／取消置顶」和\n"
            "「标记未读／标记已读」操作；置顶和未读状态刷新后仍会保留，列表顶部显示未读数量。\n"
            "收藏服务消息：`python -m G4W bookmark --conversation 会话ID --message-index 0 --note 备注`；\n"
            "使用 `python -m G4W bookmarks --conversation 会话ID --sender 客服甲 --start-time 2026-12-01 --end-time 2026-12-16` 筛选收藏，\n"
            "使用 `python -m G4W bookmark-note --bookmark-id 收藏ID --note 新备注` 修改备注，\n"
            "使用 `python -m G4W unbookmark --bookmark-id 收藏ID` 取消收藏。\n"
            "设置或修改会话个人备注：`python -m G4W conversation-note --conversation 会话ID --note '联系人背景或项目名称'`；\n"
            "查看备注时省略 --note，删除使用 `python -m G4W delete-conversation-note --conversation 会话ID`，\n"
            "按备注内容查找会话：`python -m G4W search-conversation-notes --keyword 项目名称`。\n"
            "优惠券详情见 docs/coupon-redemption.md。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False,
    )
    parser.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    parser.add_argument(
        "command",
        choices=(
            "start", "stop", "monitor", "login", "accounts", "doctor", "prepare", "key",
            "init-env", "sync-runtime-paths", "migrate", "bind-legacy", "export-public-sops",
            "web", "cli", "search", "activity", "daily-digest", "export", "conversation-export",
            "export-conversation", "bookmark", "bookmarks", "bookmark-note", "unbookmark",
            "conversation-note", "delete-conversation-note", "search-conversation-notes",
        ),
        nargs="?",
        default="start",
        help=(
            "要运行的命令；search 搜索会话消息，search-conversation-notes 按备注查找会话，"
            "bookmark 管理消息收藏（默认为 start）"
        ),
    )
    parser.add_argument("--keyword", "--query", dest="keyword", default="", help="会话搜索关键词（可省略，按其他条件筛选）")
    parser.add_argument("--contact", default="", help="仅搜索指定联系人微信标识或姓名")
    parser.add_argument("--conversation", default="", help="会话标识；搜索命令中可筛选指定会话")
    parser.add_argument("--start-time", "--start", dest="start_time", default=None, help="消息起始时间，支持 YYYY-MM-DD 或 ISO 日期时间")
    parser.add_argument("--end-time", "--end", dest="end_time", default=None, help="消息结束时间，支持 YYYY-MM-DD 或 ISO 日期时间")
    parser.add_argument("--context-window", type=int, default=5, help="命中消息前后各展示的上下文消息条数（默认 5，最多 100）")
    parser.add_argument("--limit", type=int, default=100, help="最多显示的匹配消息或收藏数（默认 100）")
    parser.add_argument("--export", metavar="PATH", default="", help="将搜索结果导出到本地文件")
    parser.add_argument("--output", metavar="PATH", default="", help="将导出内容保存到本地文件")
    parser.add_argument("--date", dest="digest_date", default=None, help="每日摘要日期，格式为 YYYY-MM-DD")
    parser.add_argument("--start-date", default=None, help="活动统计起始日期，格式为 YYYY-MM-DD")
    parser.add_argument("--end-date", default=None, help="活动统计结束日期，格式为 YYYY-MM-DD")
    parser.add_argument("--export-csv", metavar="PATH", default="", help="将会话活动统计导出为 CSV")
    parser.add_argument(
        "--export-format",
        "--format",
        dest="export_format",
        choices=("markdown", "json", "jsonl"),
        default="markdown",
        help="导出格式：markdown、json 或 jsonl（默认 markdown；会话导出支持 markdown 或 jsonl）",
    )
    parser.add_argument("--source", default="", help="迁移或导入时使用的来源目录")
    parser.add_argument("--target", default="", help="导出时使用的目标目录")
    parser.add_argument("--sender", default="", help="仅搜索指定发送者；bind-legacy 中表示当前微信用户标识")
    parser.add_argument("--message-index", type=int, default=None, help="收藏消息在会话中的序号，从 0 开始")
    parser.add_argument("--bookmark-id", default="", help="收藏标识，用于修改备注或取消收藏")
    parser.add_argument(
        "--note", default=None,
        help="收藏备注；conversation-note 中提供以新增或修改会话个人备注，省略则查看",
    )
    parser.add_argument("--tag", action="append", default=[], help="收藏标签，可重复提供")
    parser.add_argument("--legacy-sender", default="", help="旧数据中的微信用户标识")
    parser.add_argument("--host", default="localhost", help="控制台监听地址（默认 localhost）")
    parser.add_argument("--port", type=int, default=8765, help="控制台监听端口（默认 8765）")
    parser.add_argument("--use-model", action="store_true", help="为本地通道启用已配置的主控模型")
    args = parser.parse_args()
    if args.command == "web":
        import uvicorn

        from ..web.app import create_app

        if args.host not in {"localhost", "127.0.0.1", "::1"} and not os.getenv("G4W_WEB_TOKEN"):
            parser.error("监听非本机地址前，请先设置 G4W_WEB_TOKEN")
        uvicorn.run(create_app(use_model=args.use_model), host=args.host, port=args.port)
        return
    if args.command == "cli":
        import asyncio

        from ..channels.cli import run_cli

        asyncio.run(run_cli(Config.load(), use_model=args.use_model))
        return
    if args.command in ("prepare", "key", "init-env", "sync-runtime-paths"):
        from .initializer import interactive_env, interactive_ga_key, prepare_portable, safe_json, sync_runtime_paths
        if args.command == "prepare":
            result = prepare_portable()
        elif args.command == "key":
            result = interactive_ga_key()
        elif args.command == "init-env":
            result = interactive_env()
        else:
            result = sync_runtime_paths()
        print(safe_json(result))
        if not result.get("ok", False):
            raise SystemExit(1)
        return
    if args.command == "export-public-sops":
        if not args.target:
            parser.error("export-public-sops requires --target")
        from ..memory.sop_catalog import SopCatalog

        package = Path(__file__).resolve().parents[1]
        result = SopCatalog(package / "memory" / "sop").export_public(Path(args.target))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    config = Config.load()
    if args.command in ("conversation-note", "delete-conversation-note", "search-conversation-notes"):
        from generic_wechat_agent.conversation_notes import ConversationNoteStore

        notes = ConversationNoteStore(config.state_dir)
        if args.command == "search-conversation-notes":
            if not args.keyword.strip():
                parser.error("search-conversation-notes 命令需要提供 --keyword。")
            if not 1 <= args.limit <= 200:
                parser.error("--limit 必须在 1 到 200 之间")
            try:
                results = notes.search(args.keyword)[:args.limit]
            except ValueError as error:
                parser.error(str(error))
            if not results:
                print("没有找到匹配的会话备注。")
                return
            for position, result in enumerate(results, start=1):
                print(f"[{position}] 会话 {result['conversation_id']}")
                print(f"  备注：{result['note']}")
            return

        if not args.conversation:
            parser.error(f"{args.command} 命令需要提供 --conversation。")
        try:
            from generic_wechat_agent.service_inbox import ServiceInboxStore

            if ServiceInboxStore(config.state_dir).get_conversation(args.conversation) is None:
                parser.error(f"未找到咨询会话：{args.conversation}")
            if args.command == "delete-conversation-note":
                result = notes.delete(args.conversation)
                print(f"已删除会话 {result['conversation_id']} 的个人备注。")
            elif args.note is not None:
                result = notes.set(args.conversation, args.note)
                print(f"会话 {result['conversation_id']} 的个人备注已保存：\n{result['note']}")
            else:
                result = notes.get(args.conversation)
                print(f"会话 {result['conversation_id']} 的个人备注：\n{result['note']}")
        except (KeyError, ValueError) as error:
            parser.error(str(error))
        return

    if args.command == "daily-digest":
        if not args.digest_date:
            parser.error("daily-digest 命令需要提供 --date。")
        try:
            digest_date = date.fromisoformat(args.digest_date)
        except ValueError:
            parser.error("--date 必须使用 YYYY-MM-DD 格式。")
        if digest_date.isoformat() != args.digest_date:
            parser.error("--date 必须使用 YYYY-MM-DD 格式。")

        from generic_wechat_agent.conversation_daily_digest import (
            generate_daily_digest,
            render_daily_digest_markdown,
        )
        from generic_wechat_agent.service_inbox import ServiceInboxStore

        try:
            digest = generate_daily_digest(
                ServiceInboxStore(config.state_dir).list_all_conversations(),
                args.digest_date,
            )
        except ValueError as error:
            parser.error(str(error))
        if digest.get("total_messages", 0) == 0 and not args.output:
            print(f"{args.digest_date} 没有会话消息。")
            return

        markdown = render_daily_digest_markdown(digest)
        if args.output:
            try:
                Path(args.output).write_text(markdown, encoding="utf-8")
            except OSError as error:
                parser.error(f"无法写入每日摘要文件：{error}")
            print(f"每日摘要已导出到：{args.output}")
        else:
            print(markdown)
        return

    if args.command in ("bookmark", "bookmarks", "bookmark-note", "unbookmark"):
        from generic_wechat_agent.message_bookmarks import BookmarkStore

        bookmarks = BookmarkStore(config.state_dir)
        if args.command == "bookmark":
            if not args.conversation:
                parser.error("bookmark 命令需要提供 --conversation。")
            if args.message_index is None:
                parser.error("bookmark 命令需要提供 --message-index。")
            try:
                result = bookmarks.create(
                    args.conversation,
                    args.message_index,
                    args.tag,
                    note=args.note or "",
                )
            except (KeyError, ValueError) as error:
                parser.error(str(error))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return

        if args.command == "bookmarks":
            if not 1 <= args.limit <= 200:
                parser.error("--limit 必须在 1 到 200 之间")
            if not 0 <= args.context_window <= 100:
                parser.error("--context-window 必须在 0 到 100 之间")
            try:
                results = bookmarks.list(
                    tags=args.tag,
                    conversation_id=args.conversation or None,
                    sender=args.sender or None,
                    start_time=args.start_time,
                    end_time=args.end_time,
                )
            except ValueError as error:
                parser.error(str(error))
            results = results[:args.limit]
            if not results:
                print("没有找到匹配收藏。请检查会话、发送者和时间范围。")
                return
            for position, bookmark in enumerate(results, start=1):
                sender_role = "客户" if bookmark.get("role") == "customer" else "客服"
                print(
                    f"[{position}] 会话 {bookmark.get('conversation_id', '')} · "
                    f"消息第 {int(bookmark.get('message_index', 0)) + 1} 条 · "
                    f"{sender_role}（{bookmark.get('sender') or '未知发送者'}） · "
                    f"{bookmark.get('message_created_at') or '时间未知'}"
                )
                print(f"  收藏ID：{bookmark['id']}")
                print(f"  内容：{bookmark.get('text') or '（无消息内容）'}")
                print(f"  备注：{bookmark.get('note') or '（无）'}")
                try:
                    context = bookmarks.context(bookmark["id"], window=args.context_window)
                except KeyError:
                    print("  上下文不可用。")
                    continue
                except ValueError as error:
                    parser.error(str(error))
                for message in context.get("messages", []):
                    label = "收藏消息" if message.get("is_source") else f"第 {int(message.get('index', 0)) + 1} 条"
                    role = "客户" if message.get("role") == "customer" else "客服"
                    identity = f"（{message['sender']}）" if message.get("sender") else ""
                    print(
                        f"  {label} · {role}{identity} · "
                        f"{message.get('created_at') or '时间未知'}："
                        f"{message.get('text') or '（无消息内容）'}"
                    )
            return

        if not args.bookmark_id:
            parser.error(f"{args.command} 命令需要提供 --bookmark-id。")
        try:
            if args.command == "bookmark-note":
                if args.note is None:
                    parser.error("bookmark-note 命令需要提供 --note。")
                result = bookmarks.update(args.bookmark_id, note=args.note)
                print(f"收藏备注已更新：{result.get('id', args.bookmark_id)}")
            else:
                result = bookmarks.delete(args.bookmark_id)
                print(f"已取消收藏：{result.get('id', args.bookmark_id)}")
        except (KeyError, ValueError) as error:
            parser.error(str(error))
        return

    if args.command in ("export", "conversation-export", "export-conversation"):
        if not args.conversation or not args.conversation.strip():
            parser.error("会话导出命令需要提供 --conversation。")
        output = (args.output or args.export or "").strip()
        if not output:
            parser.error("会话导出命令需要提供 --output（或 --export）。")

        from generic_wechat_agent.service_inbox import ServiceInboxStore

        conversation_id = args.conversation.strip()
        start_time = args.start_time if args.start_time is not None else args.start_date
        end_time = args.end_time if args.end_time is not None else args.end_date
        inbox = ServiceInboxStore(config.state_dir)
        try:
            if args.export_format == "jsonl":
                content = inbox.export_jsonl(conversation_id, start_time, end_time)
            else:
                content = inbox.export_markdown(conversation_id, start_time, end_time)
        except KeyError as error:
            detail = error.args[0] if error.args else str(error)
            parser.error(str(detail))
        except ValueError as error:
            parser.error(str(error))

        if args.export_format == "jsonl" and not content:
            print("所选会话在指定日期范围内没有消息，未创建导出文件。")
            return

        try:
            Path(output).write_text(content, encoding="utf-8")
        except OSError as error:
            parser.error(f"无法写入导出文件：{error}")
        print(f"会话记录已导出到：{output}")
        return

    if args.command == "search":
        if args.export_format == "jsonl":
            parser.error("search 命令的 --format 仅支持 markdown 或 json。")
        if not 1 <= args.limit <= 200:
            parser.error("--limit 必须在 1 到 200 之间")
        if not 0 <= args.context_window <= 100:
            parser.error("--context-window 必须在 0 到 100 之间")

        from generic_wechat_agent.conversation_search import search_messages
        from generic_wechat_agent.service_inbox import ServiceInboxStore

        try:
            results = search_messages(
                ServiceInboxStore(config.state_dir).list_all_conversations(),
                args.keyword,
                args.limit,
                contact=args.contact or None,
                conversation=args.conversation or None,
                sender=args.sender or None,
                start_time=args.start_time,
                end_time=args.end_time,
                context_window=args.context_window,
            )
        except ValueError as error:
            parser.error(str(error))
        if not results:
            print("没有找到匹配消息。请检查关键词、会话、发送者和时间范围；也可省略关键词，仅按筛选条件搜索。")
            return
        if args.export:
            from generic_wechat_agent.conversation_search.export import serialize_search_results

            Path(args.export).write_text(
                serialize_search_results(results, args.export_format),
                encoding="utf-8",
            )
            print(f"搜索结果已导出到：{args.export}")
        for position, result in enumerate(results, start=1):
            location = f"会话 {result.get('conversation_id', '')} · 消息第 {int(result.get('message_index', 0)) + 1} 条"
            contact = result.get("follower_id") or args.contact or "未知联系人"
            sender = _format_search_sender(result.get("role"), result.get("sender"))
            created_at = _format_search_time(result.get("created_at"))
            print(f"[{position}] {location} · 联系人 {contact}")
            print(f"  发送人：{sender} · 时间：{created_at}")
            for context_message in result.get("before", []):
                context_identity = context_message.get("operator") if context_message.get("role") != "customer" else contact
                context_sender = _format_search_sender(context_message.get("role"), context_identity)
                print(
                    f"  前文第 {int(context_message.get('message_index', 0)) + 1} 条 · {context_sender} · "
                    f"{_format_search_time(context_message.get('created_at'))}：{context_message.get('text') or '（无消息内容）'}"
                )
            print(f"  命中摘要：{result.get('snippet') or result.get('text') or '（无消息内容）'}")
            print(f"  消息内容：{result.get('text') or '（无消息内容）'}")
            for context_message in result.get("after", []):
                context_identity = context_message.get("operator") if context_message.get("role") != "customer" else contact
                context_sender = _format_search_sender(context_message.get("role"), context_identity)
                print(
                    f"  后文第 {int(context_message.get('message_index', 0)) + 1} 条 · {context_sender} · "
                    f"{_format_search_time(context_message.get('created_at'))}：{context_message.get('text') or '（无消息内容）'}"
                )
        return
    if args.command == "activity":
        if not args.conversation:
            parser.error("activity 命令需要提供 --conversation。")
        if not args.start_date or not args.end_date:
            parser.error("activity 命令需要同时提供 --start-date 和 --end-date。")

        from generic_wechat_agent.conversation_activity import summarize_conversation_activity
        from generic_wechat_agent.service_inbox import ServiceInboxStore

        conversation_id = args.conversation.strip()
        if not conversation_id:
            parser.error("会话 ID 不能为空。")
        inbox = ServiceInboxStore(config.state_dir)
        if inbox.get_conversation(conversation_id) is None:
            parser.error(f"未找到会话：{conversation_id}")

        try:
            summary = summarize_conversation_activity(
                inbox.list_all_conversations(),
                conversation_id,
                args.start_date,
                args.end_date,
            )
        except ValueError as error:
            parser.error(str(error))

        if args.export_csv:
            with Path(args.export_csv).open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["日期", "消息数", "发送者", "发送者消息数", "提示"])
                for day in summary["days"]:
                    senders = day["senders"]
                    hint = "所选日期范围内没有消息。" if summary["total_messages"] == 0 else ""
                    if senders:
                        for sender, sender_count in senders.items():
                            writer.writerow([
                                day["date"], day["message_count"], sender, sender_count, hint,
                            ])
                    else:
                        writer.writerow([day["date"], day["message_count"], "", 0, hint])
            print(f"活动统计 CSV 已导出到：{args.export_csv}")

        print(
            f"会话 {summary['conversation_id']} 在 {summary['start_date']} 至 "
            f"{summary['end_date']} 共 {summary['total_messages']} 条消息。"
        )
        if summary["total_messages"] == 0:
            print("所选会话和日期范围内没有消息。")
        for day in summary["days"]:
            line = f"{day['date']}：共 {day['message_count']} 条消息"
            sender_counts = day["senders"]
            if sender_counts:
                distribution = "，".join(
                    f"{sender} {count} 条" for sender, count in sender_counts.items()
                )
                line += f"，{distribution}"
            print(line)
        return
    if args.command == "stop":
        print(json.dumps(stop_service(config), ensure_ascii=False, indent=2))
        return
    if args.command == "monitor":
        from .monitor import ModelLogMonitor
        raise SystemExit(ModelLogMonitor(config.state_dir, config.pid_file).run())
    if args.command == "migrate":
        if not args.source:
            parser.error("migrate requires --source")
        print(json.dumps(migrate_legacy(Path(args.source), config.state_dir), ensure_ascii=False, indent=2))
        return
    if args.command == "bind-legacy":
        if not args.sender or not args.legacy_sender:
            parser.error("bind-legacy requires --sender and --legacy-sender")
        print(json.dumps(bind_legacy_user(config.state_dir, args.sender, args.legacy_sender), ensure_ascii=False, indent=2))
        return
    from ..core.service import G4WService

    service = G4WService(config)
    if args.command == "login":
        print(json.dumps(service.login(), ensure_ascii=False, indent=2))
    elif args.command == "accounts":
        accounts = service.channel.accounts.read().get("accounts", {})
        print(json.dumps({"accounts": [{key: value.get(key) for key in ("accountId", "baseUrl", "userId", "savedAt")} for value in accounts.values()]}, ensure_ascii=False, indent=2))
    elif args.command == "doctor":
        print(json.dumps(service.doctor(), ensure_ascii=False, indent=2))
    else:
        config.stop_marker_file.unlink(missing_ok=True)
        _write_pid(config.pid_file)
        try:
            service.run()
        finally:
            _remove_own_pid(config.pid_file)
