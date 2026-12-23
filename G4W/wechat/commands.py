import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from G4W.knowledge.commands import handle_kb_command
from generic_wechat_agent.conversation_search import search_messages
from G4W.wechat.chat_digest import create_chat_digest
from G4W.wechat.group_digest import create_group_digest
from G4W.wechat.group_search import create_group_search


SHANGHAI = timezone(timedelta(hours=8), name="Asia/Shanghai")


@dataclass(frozen=True)
class SessionMarkdownExport:
    content: str


COMMAND_GROUPS = [
    ("📁", "工作区与线程", [
        ("📍", "/bind", "绑定当前聊天到工作区目录"),
        ("📊", "/status", "查看当前工作区、线程、模型和上下文状态"),
        ("🆕", "/new", "切换到新的线程草稿"),
        ("🔄", "/reread", "让当前线程重新读取最新指令"),
        ("🔀", "/switch <threadId>", "切换到指定线程"),
        ("⏹️", "/stop", "停止当前线程里的运行任务"),
        ("⏰", "/checkin <min>-<max>", "设置主动 check-in 间隔，单位分钟"),
        ("📣", "/turn status, /turn on, /turn off", "查看、开启或关闭中间 turn 回复显示"),
        ("🧾", "/input status, /input on, /input off", "查看、开启或关闭完整模型输入快照"),
        ("🧩", "/chunk <number>", "调整微信短回复合并的最小字符数"),
    ]),
    ("👤", "个人配置", [
        ("🎭", "/角色 [描述] | /角色 set <描述> | /角色 重置或reset", "查看、设置或重置当前私聊或群聊的自定义对话角色"),
        ("👤", "/name <userName>", "设置或查看用户名字"),
        ("🎭", "/identity <identity>", "设置或查看用户身份/日常称呼"),
        ("👤", "/gender <female|male|neutral>", "设置或查看用户性别"),
        ("👤", "/botname <botName>", "设置或查看机器人名字"),
    ]),
    ("👥", "群聊配置", [
        ("🔔", "/群唤醒 status|mention|reply|keyword <词1,词2>|always|off", "查看或设置当前群的唤醒方式（请由群管理员使用）"),
        ("🗳️", "/投票 <问题> <选项一>｜<选项二> | /投票 <编号> [选项]", "创建群投票、投票或查看结果"),
        ("📝", "/群摘要 YYYY-MM-DD [YYYY-MM-DD] [负责人 自己|ID:<成员标识>|姓名:<姓名>] [回查 <编号> | 导出日历]", "查看群摘要、筛选待办、按编号回查来源，或显式导出本地 .ics 日历"),
        ("🔎", "/群搜 <关键词> YYYY-MM-DD [YYYY-MM-DD]", "搜索当前群指定日期范围内已记录的消息"),
    ]),
    ("⚡️", "能力", [
        ("🌐", "/翻译 [目标语言]", "当前仅支持引用一条文字消息后发送 /翻译（默认中文），或 /翻译 <目标语言> 指定目标语言；旧格式 /翻译 <目标语言> [原文] 已停用"),
        ("📝", "/对话整理 [最近N条 | YYYY-MM-DD [YYYY-MM-DD]]", "整理当前对话的摘要、待办与关键结论（默认最近50条）"),
        ("📤", "/导出会话 [最近N条]", "将当前会话最近消息导出为 Markdown（默认最近50条）"),
        ("🔎", "/查找 <关键词>", "查找当前会话中用户发送的消息"),
        ("🧩", "/上下文 <编号>", "展开当前会话查找结果的前后消息"),
        ("🤖", "/model", "查看当前模型"),
        ("🤖", "/model <id>", "切换到指定模型"),
        ("❓", "/help", "显示当前微信可用指令"),
        ("🧹", "重置上下文（或 /重置上下文）", "重置当前会话的模型上下文，不删除聊天记录或长期记忆"),
        ("🗜️", "/l4compress", "手动触发 L4 长程记忆深压"),
        ("📚", "/kb list|remove 编号|rebuild", "管理独立知识库文档"),
        ("🧲", "/vector status|on|off|meta|rebuild", "向量外挂总闸；meta 指纹；rebuild 后台从 L4 重建索引"),
    ]),
]


def parse_command(text: str):
    normalized = str(text or "").strip()
    if normalized == "重置上下文":
        return "重置上下文", ""
    if not normalized.startswith("/"):
        return None
    head, _, tail = normalized[1:].partition(" ")
    return head.strip().lower(), tail.strip()


def help_text() -> str:
    lines = ["💡 可用指令："]
    for group_emoji, group_name, commands in COMMAND_GROUPS:
        lines.extend(["", f"{group_emoji} 【{group_name}】"])
        lines.extend(f"  {emoji} {command} - {summary}" for emoji, command, summary in commands)
    lines.extend([
        "", "📅 群待办日历示例：",
        "  /群摘要 2026-12-18 负责人 姓名:合成负责人甲 导出日历",
        "  沿用当前群、日期和负责人筛选，仅导出期限明确的待办；不猜测日期，也不会自动转发。",
        "  不加「导出日历」仍按原方式生成摘要；日历导出与「回查」不能同时使用。",
    ])
    return "\n".join(lines)


_GROUP_POLL_USAGE = (
    "用法：/投票 <问题> <选项一>｜<选项二> 创建投票；"
    "/投票 <编号> <选项编号或选项内容> 投票（纯数字按选项编号）；/投票 <编号> 查看结果。"
)


def _execute_group_poll(service, binding: dict, arguments: str) -> str:
    account_id = str(binding.get("accountId") or "").strip()
    group_id = str(binding.get("groupId") or "").strip()
    sender_id = str(binding.get("senderId") or "").strip()
    if not account_id or not group_id:
        return "⚠️ 此命令仅群聊可用；当前消息未携带群 ID。"

    poll_store = getattr(service, "group_polls", None)
    if poll_store is None:
        return "⚠️ 群投票功能暂不可用。"

    separator = re.search(r"[｜|]", arguments)
    if separator:
        left = arguments[:separator.start()].rsplit(maxsplit=1)
        if len(left) != 2:
            return _GROUP_POLL_USAGE
        question, first_option = left
        options = [first_option, *re.split(r"[｜|]", arguments[separator.end():])]
        try:
            poll = poll_store.create(account_id, group_id, sender_id, question, options)
        except ValueError as error:
            return f"⚠️ {error}"
        option_lines = "\n".join(
            f"{index}. {option}" for index, option in enumerate(poll["options"], start=1)
        )
        return (
            f"✅ 已创建群投票 #{poll['id']}：{poll['question']}\n{option_lines}\n"
            f"投票：/投票 {poll['id']} <选项编号或选项内容>（纯数字按选项编号）\n"
            f"查看结果：/投票 {poll['id']}"
        )

    parts = arguments.split(maxsplit=1)
    if not parts or not parts[0].isdecimal():
        return _GROUP_POLL_USAGE
    poll_id = int(parts[0])
    poll = poll_store.get(account_id, group_id, poll_id)
    if poll is None:
        return f"⚠️ 当前群找不到投票 #{poll_id}。"
    if len(parts) == 1:
        return _format_group_poll_results(poll_store.results(account_id, group_id, poll_id))

    status, _ = poll_store.cast_vote(account_id, group_id, poll_id, sender_id, parts[1])
    if status == "duplicate":
        return "⚠️ 你已投过此投票；每位成员每项投票只能投一票。"
    if status == "invalid_option":
        option_lines = "\n".join(
            f"{index}. {option}" for index, option in enumerate(poll["options"], start=1)
        )
        return f"⚠️ 选项无效，请重新选择：\n{option_lines}"
    if status != "voted":
        return f"⚠️ 当前群找不到投票 #{poll_id}。"
    return f"✅ 已记录你的投票。查看结果请发送 /投票 {poll_id}。"


def _format_group_poll_results(poll: dict | None) -> str:
    if poll is None:
        return "⚠️ 当前群找不到该投票。"
    tally = poll.get("tally") or []
    lines = [f"📊 投票 #{poll['id']}：{poll['question']}"]
    lines.extend(f"{index}. {item['option']} — {item['count']} 票" for index, item in enumerate(tally, start=1))
    lines.append(f"参与人数：{poll.get('participant_count', 0)}。")
    return "\n".join(lines)


def _format_conversation_search_results(keyword: str, sender_name: str, results: list[dict]) -> str:
    safe_keyword = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", keyword).strip()
    scope_note = "仅检索机器人已接收并仍保留的当前会话用户消息，不包含未留存或其他会话内容。"
    if not results:
        return f"当前会话没有找到包含关键词「{safe_keyword}」的用户消息。\n{scope_note}"

    displayed_results = results[:10]
    lines = [
        "🔎 当前会话查找结果（按时间倒序）：",
        scope_note,
        "发送 /上下文 <编号> 可展开命中消息的前后文。",
    ]
    for position, result in enumerate(displayed_results, start=1):
        created_at = str(result.get("created_at") or "")
        try:
            timestamp = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                timestamp = timestamp.replace(tzinfo=SHANGHAI)
            created_at = timestamp.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
        snippet = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", str(result.get("snippet") or "")).strip()
        if len(snippet) > 140:
            snippet = snippet[:139].rstrip() + "…"
        lines.append(f"[{position}] [{created_at}] {sender_name}：{snippet}")
    if len(results) > len(displayed_results):
        lines.append("仅显示最新 10 条，更多匹配消息已省略。")
    else:
        lines.insert(1, f"匹配消息：{len(displayed_results)} 条")
    return "\n".join(lines)


_CONVERSATION_CONTEXT_WINDOW = 2
_CONVERSATION_CONTEXT_NOTE = (
    "仅展示当前会话已留存、且机器人已接收的消息；不包含其他账号、发送者、群聊或未留存的微信历史。"
)
_CONVERSATION_HISTORY_UNAVAILABLE = (
    "⚠️ 当前会话历史记录暂不可用，无法查找或展开上下文。仅能检索机器人已接收并仍保留的当前会话消息，"
    "不会读取其他会话或补取微信历史。"
)
_SESSION_EXPORT_USAGE = "用法：/导出会话 [最近N条]（N 为 1～200，默认 50）"
_SESSION_EXPORT_RECENT_ARGUMENT = re.compile(r"(?:([0-9]{1,3})|最近\s*([0-9]{1,3})\s*条)\Z")


def _session_export_timestamp(value: object) -> datetime | None:
    if isinstance(value, datetime):
        timestamp = value
    elif isinstance(value, str) and value.strip():
        try:
            timestamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        timestamp = timestamp.replace(tzinfo=SHANGHAI)
    return timestamp.astimezone(SHANGHAI)


def _render_session_markdown(messages: list[tuple[datetime, str, str]]) -> str:
    lines = ["# 当前会话记录", ""]
    for timestamp, sender, text in messages:
        lines.extend([f"## {timestamp:%Y-%m-%d %H:%M:%S} · {sender}", "", text, ""])
    return "\n".join(lines).rstrip() + "\n"


def _format_conversation_context(
    result_number: int,
    history: list[dict],
    message_index: int,
    sender_name: str,
) -> str:
    start = max(0, message_index - _CONVERSATION_CONTEXT_WINDOW)
    end = min(len(history), message_index + _CONVERSATION_CONTEXT_WINDOW + 1)
    lines = [
        f"🧩 当前会话查找结果 [{result_number}] 的上下文（前后各 {_CONVERSATION_CONTEXT_WINDOW} 条）：",
        _CONVERSATION_CONTEXT_NOTE,
    ]
    before_count = message_index - start
    after_count = end - message_index - 1
    if before_count < _CONVERSATION_CONTEXT_WINDOW:
        lines.append(f"记录边缘：前文不足 {_CONVERSATION_CONTEXT_WINDOW} 条（仅有 {before_count} 条）。")
    if after_count < _CONVERSATION_CONTEXT_WINDOW:
        lines.append(f"记录边缘：后文不足 {_CONVERSATION_CONTEXT_WINDOW} 条（仅有 {after_count} 条）。")
    for index in range(start, end):
        message = history[index]
        role = str(message.get("role") or "").casefold()
        if index < message_index:
            label = "前文"
        elif index > message_index:
            label = "后文"
        else:
            label = "命中"
        sender = sender_name if role == "user" else "助手"
        timestamp = str(message.get("timestamp") or "")
        try:
            parsed_timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            if parsed_timestamp.tzinfo is None or parsed_timestamp.utcoffset() is None:
                parsed_timestamp = parsed_timestamp.replace(tzinfo=SHANGHAI)
            timestamp = parsed_timestamp.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
        text = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", str(message.get("text") or "")).strip()
        lines.append(f"[{label}] [{timestamp}] {sender}：{text}")
    return "\n".join(lines)


def _conversation_history_fingerprint(history: list[dict]) -> str | None:
    if not isinstance(history, list) or any(not isinstance(message, dict) for message in history):
        return None
    relevant_messages = [
        [
            str(message.get("role") or ""),
            str(message.get("text") or ""),
            str(message.get("timestamp") or ""),
        ]
        for message in history
    ]
    serialized = json.dumps(relevant_messages, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


_VECTOR_BAT_HINT = (
    "尚未安装向量外挂。请在 G4W 产品根目录运行 "
    "`5_embedding_for_G4W.bat`，"
    "安装完成后再执行 /vector on。"
)


def _import_vector_config_api():
    """Import frozen TASK-A public API. Raises ImportError/AttributeError if A not ready."""
    import importlib
    import sys

    name = "G4W.memory.vector.vector_config"
    mod = sys.modules.get(name)
    if mod is None:
        mod = importlib.import_module(name)
    for attr in ("load_config", "vector_enabled", "set_vector_enabled"):
        if not hasattr(mod, attr):
            raise AttributeError(f"vector_config missing {attr}")
    return mod


def _import_stop_tei():
    """Prefer embed_lifecycle.stop_embed; then tei/vector_config stop_tei; else no-op."""
    import importlib
    import sys

    for name, attr in (
        ("G4W.memory.vector.embed_lifecycle", "stop_embed"),
        ("G4W.memory.vector.tei_lifecycle", "stop_tei"),
        ("G4W.memory.vector.tei_lifecycle", "stop_embed"),
        ("G4W.memory.vector.vector_config", "stop_tei"),
    ):
        try:
            mod = sys.modules.get(name)
            if mod is None:
                mod = importlib.import_module(name)
            stop = getattr(mod, attr, None)
            if callable(stop):
                return stop
        except Exception:
            continue
    return lambda: {
        "ok": True,
        "stopped": False,
        "reason": "stop_embed placeholder (lifecycle not merged)",
    }


def format_vector_status(cfg: dict, effective_enabled: bool) -> str:
    """Human-readable /vector status from config dict + effective gate + index meta."""
    import os as _os

    path = cfg.get("path") or cfg.get("config_path") or ""
    if not path:
        try:
            vc = _import_vector_config_api()
            path = str(vc.config_path())
        except Exception:
            path = "(unknown)"
    env_raw = str(_os.environ.get("G4W_VECTOR_ADDON", "") or "").strip()
    env_kill = env_raw.lower() in ("0", "false", "off", "no", "disable", "disabled")
    gate_note = "installed 且 enabled"
    if env_kill:
        gate_note = f"env G4W_VECTOR_ADDON={env_raw or '0'} 强制关（覆盖 json）"
    health = cfg.get("embed_health")
    if health is None:
        health = cfg.get("tei_health")
    lines = [
        "🧲 向量外挂状态",
        f"有效总闸：{'开' if effective_enabled else '关'}（{gate_note}）",
        f"enabled：{bool(cfg.get('enabled'))}",
        f"installed：{bool(cfg.get('installed'))}",
        f"backend：{cfg.get('backend') or 'st'}",
        f"model：{cfg.get('model') or '-'}",
        f"dim：{cfg.get('dim') if cfg.get('dim') is not None else '-'}",
        f"base_url：{cfg.get('base_url') or '-'}",
        f"port：{cfg.get('port') if cfg.get('port') is not None else '-'}",
        f"pid：{cfg.get('pid') if cfg.get('pid') is not None else '-'}",
        f"embed_health：{health if health is not None else '-'}",
        f"tei_health：{cfg.get('tei_health') if cfg.get('tei_health') is not None else '-'}（compat）",
        f"config path：{path}",
        f"updated_at：{cfg.get('updated_at') or '-'}",
    ]
    if env_kill:
        lines.append(
            f"环境覆盖：G4W_VECTOR_ADDON={env_raw or '0'} → 有效总闸强制关"
            "（即使 json 中 installed∧enabled=true）"
        )
    if not cfg.get("installed"):
        lines.append(f"提示：{_VECTOR_BAT_HINT}")
        # The minimal GA environment intentionally keeps numpy and the vector
        # index stack out of the main venv.  With no installed addon there can
        # be no usable index metadata, so importing the heavy metadata/rebuild
        # modules only produces a misleading "No module named numpy" warning.
        lines.append("index meta：skipped（向量外挂尚未安装）")
        return "\n".join(lines)
    # TASK-F: index fingerprint / mismatch / rebuild hint
    try:
        from G4W.memory.vector import index_meta as _im

        lines.append("—— 索引指纹 ——")
        lines.extend(_im.meta_status_lines())
        hint = _im.format_mismatch_hint()
        if hint:
            lines.append(hint)
    except Exception as meta_err:
        lines.append(f"index meta：unavailable ({type(meta_err).__name__}: {meta_err})")
    try:
        from G4W.memory.vector import index_rebuild as _ir

        st = _ir.rebuild_state()
        if st.get("status") and st.get("status") != "idle":
            lines.append(f"rebuild_job：{st.get('status')} error={st.get('error') or '-'}")
    except Exception:
        pass
    return "\n".join(lines)


def handle_vector_command(args: str) -> str:
    """
    /vector status|on|off|meta|rebuild — hot switch + TASK-F index meta/rebuild.
    Depends on TASK-A API (vector_config); stop_tei from C or placeholder.
    """
    raw = (args or "").strip()
    parts = raw.split(None, 1)
    mode = (parts[0].lower() if parts else "status") or "status"
    rest = parts[1].strip() if len(parts) > 1 else ""

    if mode not in ("status", "on", "off", "meta", "rebuild"):
        return (
            "用法：/vector status | /vector on | /vector off | /vector meta | /vector rebuild"
        )

    # TASK-F: meta / rebuild do not require full vector_config for read paths,
    # but status/on/off still do.
    if mode == "meta":
        try:
            from G4W.memory.vector import index_meta as _im
            from G4W.memory.vector import index_rebuild as _ir

            lines = ["📇 向量索引 meta"]
            lines.extend(_im.meta_status_lines())
            hint = _im.format_mismatch_hint()
            if hint:
                lines.append(hint)
            lines.append("")
            lines.append(_ir.format_rebuild_status())
            return "\n".join(lines)
        except Exception as error:
            return f"⚠️ 读取索引 meta 失败：{type(error).__name__}: {error}"

    if mode == "rebuild":
        # Optional: /vector rebuild dry → dry_run report only (sync, no switch)
        try:
            from G4W.memory.vector import index_rebuild as _ir

            sub = rest.lower()
            if sub in ("dry", "dry_run", "--dry"):
                summary = _ir.build_index_from_l4(dry_run=True, switch_live=False)
                return (
                    "✅ dry_run 重建预览（未写 live）\n"
                    + "\n".join(f"{k}：{v}" for k, v in summary.items())
                )
            if sub in ("status", "st"):
                return _ir.format_rebuild_status()
            accepted = _ir.start_rebuild_async()
            body = _ir.format_rebuild_status()
            if accepted.get("accepted"):
                return f"✅ 已接受后台重建任务（源=L4 official，保留 tier_records）。\n\n{body}"
            return f"⚠️ 未能启动重建：{accepted}\n\n{body}"
        except Exception as error:
            return f"⚠️ 索引重建失败：{type(error).__name__}: {error}"

    try:
        vc = _import_vector_config_api()
        load_config = vc.load_config
        set_vector_enabled = vc.set_vector_enabled
        vector_enabled = vc.vector_enabled
    except Exception as error:
        return f"⚠️ 总闸未就绪：向量配置模块不可用（{type(error).__name__}: {error}）"

    if mode == "status":
        try:
            cfg = dict(load_config() or {})
            effective = bool(vector_enabled())
            return format_vector_status(cfg, effective)
        except Exception as error:
            return f"⚠️ 读取向量配置失败：{type(error).__name__}: {error}"

    if mode == "on":
        try:
            cfg = dict(set_vector_enabled(True) or {})
            # set may return full config; reload for consistency if needed
            if "enabled" not in cfg and "installed" not in cfg:
                cfg = dict(load_config() or {})
            installed = bool(cfg.get("installed"))
            effective = bool(vector_enabled())
            body = format_vector_status(cfg, effective)
            if not installed:
                return f"✅ 已写入 enabled=true，但外挂未安装，有效总闸仍为关。\n{_VECTOR_BAT_HINT}\n\n{body}"
            return f"✅ 向量外挂已开启（不在此命令内拉起 embed 服务；由 worker/保活按需启动）。\n\n{body}"
        except Exception as error:
            return f"⚠️ 开启向量外挂失败：{type(error).__name__}: {error}"

    # mode == "off"
    try:
        cfg = dict(set_vector_enabled(False) or {})
        if "enabled" not in cfg and "installed" not in cfg:
            cfg = dict(load_config() or {})
        stop_info = None
        try:
            stop_tei = _import_stop_tei()
            stop_info = stop_tei()
        except Exception as stop_err:
            stop_info = {"ok": False, "error": f"{type(stop_err).__name__}: {stop_err}"}
        effective = bool(vector_enabled())
        body = format_vector_status(cfg, effective)
        stop_line = f"embed stop：{stop_info}" if stop_info is not None else "embed stop：skipped"
        return f"✅ 向量外挂已关闭。\n{stop_line}\n\n{body}"
    except Exception as error:
        return f"⚠️ 关闭向量外挂失败：{type(error).__name__}: {error}"



class CommandRouter:
    def __init__(self, service):
        self.service = service
        self._conversation_search_results = {}

    def execute(self, binding: dict, text: str) -> str | SessionMarkdownExport:
        parsed = parse_command(text)
        if not parsed:
            return ""
        name, args = parsed
        if name == "导出会话":
            if not args:
                count = 50
            else:
                match = _SESSION_EXPORT_RECENT_ARGUMENT.fullmatch(args)
                if not match:
                    return _SESSION_EXPORT_USAGE
                count = int(match.group(1) or match.group(2))
                if not 1 <= count <= 200:
                    return _SESSION_EXPORT_USAGE

            account_id = str(binding.get("accountId") or "").strip()
            sender_id = str(binding.get("senderId") or "").strip()
            group_id = str(binding.get("groupId") or "").strip()
            if not account_id or not sender_id:
                return "无法确定当前会话，请从微信会话重新发送 /导出会话。"
            try:
                history = self.service.conversations.chat_digest_messages(account_id, sender_id, group_id)
            except Exception:
                return "⚠️ 当前会话历史记录暂不可用，无法导出。"

            messages = []
            for message in history:
                if not isinstance(message, dict):
                    continue
                role = str(message.get("role") or "").casefold()
                text_value = message.get("text")
                timestamp = _session_export_timestamp(message.get("timestamp"))
                if role not in ("user", "assistant") or not isinstance(text_value, str) or timestamp is None:
                    continue
                messages.append((timestamp, "用户" if role == "user" else "助手", text_value))
            messages.sort(key=lambda item: item[0])
            messages = messages[-count:]
            if not messages:
                return "当前会话没有可导出的已记录消息，未生成文件。"

            return SessionMarkdownExport(_render_session_markdown(messages))
        if name == "对话整理":
            account_id = str(binding.get("accountId") or "").strip()
            sender_id = str(binding.get("senderId") or "").strip()
            group_id = str(binding.get("groupId") or "").strip()
            if not account_id or not sender_id:
                return "无法确定当前对话，请从微信会话重新发送 /对话整理。"
            try:
                messages = self.service.conversations.chat_digest_messages(account_id, sender_id, group_id)
                return create_chat_digest(messages, args)
            except ValueError as error:
                return f"无法整理当前对话：{error}"
        if name == "查找":
            if not args:
                return "用法：/查找 <关键词>"
            account_id = str(binding.get("accountId") or "").strip()
            sender_id = str(binding.get("senderId") or "").strip()
            group_id = str(binding.get("groupId") or "").strip()
            if not account_id or not sender_id:
                return "无法确定当前对话，请从微信会话重新发送 /查找 <关键词>。"
            search_scope = (account_id, sender_id, group_id)
            self._conversation_search_results[search_scope] = {}
            conversations = getattr(self.service, "conversations", None)
            read_history = getattr(conversations, "chat_digest_messages", None)
            if not callable(read_history):
                return _CONVERSATION_HISTORY_UNAVAILABLE
            try:
                history = read_history(account_id, sender_id, group_id)
            except Exception:
                return _CONVERSATION_HISTORY_UNAVAILABLE
            history_fingerprint = _conversation_history_fingerprint(history)
            if history_fingerprint is None:
                return _CONVERSATION_HISTORY_UNAVAILABLE
            messages = [
                {
                    "role": (
                        "customer"
                        if str(message.get("role") or "").casefold() == "user"
                        else "operator"
                    ),
                    "text": message.get("text") or "",
                    "created_at": message.get("timestamp") or "",
                }
                for message in history
            ]
            results = search_messages(
                [{"id": "current-session", "follower_id": "用户", "messages": messages}],
                args,
                limit=max(11, len(history)),
                context_window=0,
            )
            results = [result for result in results if result.get("role") == "customer"]
            self._conversation_search_results[search_scope] = {
                "fingerprint": history_fingerprint,
                "results": {
                    position: {
                        "message_index": result.get("message_index"),
                        "role": result.get("role"),
                        "text": result.get("text") or "",
                        "created_at": str(result.get("created_at") or ""),
                    }
                    for position, result in enumerate(results[:10], start=1)
                },
            }
            profile_reader = getattr(getattr(self.service, "controller", None), "identity_profile", None)
            profile = profile_reader(sender_id) if callable(profile_reader) else {}
            sender_name = str(profile.get("userName") or "你") if isinstance(profile, dict) else "你"
            return _format_conversation_search_results(args, sender_name, results)
        if name == "上下文":
            parts = args.split()
            if len(parts) != 1 or not parts[0].isdecimal() or int(parts[0]) <= 0:
                return "用法：/上下文 <编号>"
            result_number = int(parts[0])
            account_id = str(binding.get("accountId") or "").strip()
            sender_id = str(binding.get("senderId") or "").strip()
            group_id = str(binding.get("groupId") or "").strip()
            if not account_id or not sender_id:
                return "无法确定当前对话，请从微信会话重新发送 /上下文 <编号>。"
            search_scope = (account_id, sender_id, group_id)
            search_state = self._conversation_search_results.get(search_scope)
            if search_state is None:
                return "当前会话没有最近查找结果，请先发送 /查找 <关键词>。"
            search_results = search_state.get("results") or {}
            if not search_results:
                return "最近一次查找没有匹配结果，请先发送 /查找 <关键词>。"
            saved_result = search_results.get(result_number)
            if saved_result is None:
                return "编号无效或已失效，请重新发送 /查找 <关键词>。"
            conversations = getattr(self.service, "conversations", None)
            read_history = getattr(conversations, "chat_digest_messages", None)
            if not callable(read_history):
                return _CONVERSATION_HISTORY_UNAVAILABLE
            try:
                history = read_history(account_id, sender_id, group_id)
            except Exception:
                return _CONVERSATION_HISTORY_UNAVAILABLE
            current_fingerprint = _conversation_history_fingerprint(history)
            if current_fingerprint is None:
                return _CONVERSATION_HISTORY_UNAVAILABLE
            if current_fingerprint != search_state.get("fingerprint"):
                return "会话消息已有变化，编号已失效，请重新发送 /查找 <关键词>。"
            message_index = saved_result.get("message_index")
            if (
                isinstance(message_index, bool)
                or not isinstance(message_index, int)
                or message_index < 0
                or message_index >= len(history)
                or not isinstance(history[message_index], dict)
            ):
                return "编号已失效，请重新发送 /查找 <关键词>。"
            message = history[message_index]
            if (
                str(message.get("role") or "").casefold() != "user"
                or str(message.get("text") or "") != str(saved_result.get("text") or "")
                or str(message.get("timestamp") or "") != str(saved_result.get("created_at") or "")
            ):
                return "编号已失效，请重新发送 /查找 <关键词>。"
            profile_reader = getattr(getattr(self.service, "controller", None), "identity_profile", None)
            profile = profile_reader(sender_id) if callable(profile_reader) else {}
            sender_name = str(profile.get("userName") or "你") if isinstance(profile, dict) else "你"
            return _format_conversation_context(result_number, history, message_index, sender_name)
        if name == "角色":
            account_id = str(binding.get("accountId") or "").strip()
            sender_id = str(binding.get("senderId") or "").strip()
            group_id = str(binding.get("groupId") or "").strip()
            if not account_id or (not group_id and not sender_id):
                return "无法确定当前会话，请从微信会话重新发送 /角色。"

            action, _, description = args.partition(" ")
            if action.casefold() in ("reset", "重置"):
                if description.strip():
                    return "用法：/角色 查看当前设置，/角色 <描述> 或 /角色 set <描述> 设置角色，/角色 重置 或 /角色 reset 清除角色。"
                self.service.chat_personas.reset(account_id, sender_id, group_id=group_id)
                return "✅ 已清除当前会话的自定义角色。"
            if action.casefold() == "set":
                description = description.strip()
                if not description:
                    return "用法：/角色 <描述> 或 /角色 set <描述> 设置角色，/角色 重置 或 /角色 reset 清除角色。"
            else:
                description = args.strip()

            if not description:
                current = self.service.chat_personas.get(account_id, sender_id, group_id=group_id)
                return (
                    f"🎭 当前会话角色：\n{current}"
                    if current
                    else "当前会话未设置自定义角色。"
                )
            try:
                self.service.chat_personas.set(
                    account_id,
                    sender_id,
                    description,
                    group_id=group_id,
                )
            except ValueError as error:
                return f"⚠️ {error}"
            return f"✅ 已设置当前会话的角色描述：\n{description}"
        sender_id = binding["senderId"]
        binding_key = self.service.conversations.binding_key(binding["accountId"], sender_id)
        if name == "help":
            return help_text()
        if name == "重置上下文":
            if args:
                return "用法：重置上下文（或 /重置上下文）"
            self.service.conversations.reset_context(sender_id)
            return "✅ 已重置当前微信会话的模型上下文；聊天记录和长期记忆未删除。"
        if name == "群唤醒":
            group_id = str(binding.get("groupId") or "").strip()
            if not group_id:
                return "⚠️ 此命令仅群聊可用；当前消息未携带群 ID。"

            parts = args.split(maxsplit=1)
            action = parts[0].casefold() if parts else "status"
            value = parts[1] if len(parts) > 1 else ""
            settings = self.service.group_triggers.get(group_id)
            admin_notice = "\n⚠️ 当前协议未提供管理员身份校验，请仅由群管理员执行此命令。"

            if action == "status":
                if value:
                    return "用法：/群唤醒 status | mention | reply | keyword <词1,词2> | always | off"
            elif action == "mention" and not value:
                settings = self.service.group_triggers.update(
                    group_id, {"enabled": True, "trigger_mode": "mention"}
                )
            elif action == "reply" and not value:
                settings = self.service.group_triggers.update(
                    group_id, {"enabled": True, "trigger_mode": "reply"}
                )
            elif action == "always" and not value:
                settings = self.service.group_triggers.update(
                    group_id, {"enabled": True, "trigger_mode": "always"}
                )
            elif action == "off" and not value:
                settings = self.service.group_triggers.update(
                    group_id, {"enabled": True, "trigger_mode": "disabled"}
                )
            elif action == "keyword" and value:
                wake_words = [word.strip() for word in re.split(r"[,，]", value) if word.strip()]
                if not wake_words:
                    return "用法：/群唤醒 keyword <词1,词2>；请至少提供一个关键词。"
                settings = self.service.group_triggers.update(
                    group_id,
                    {"enabled": True, "trigger_mode": "keyword", "wake_words": wake_words},
                )
            else:
                return "用法：/群唤醒 status | mention | reply | keyword <词1,词2> | always | off"

            mode = settings.get("trigger_mode", "mention")
            if not settings.get("enabled", True) or mode == "disabled":
                description = "关闭（群内普通消息不会唤醒）"
            elif mode == "always":
                description = "始终响应群内消息"
            elif mode == "keyword":
                words = "、".join(settings.get("wake_words", [])) or "（未设置）"
                description = f"关键词：{words}"
            elif mode == "reply":
                description = "回复带引用消息时响应"
            else:
                alias = str(settings.get("bot_alias") or "").strip()
                description = "提及机器人时响应" + (f"，或匹配别名「{alias}」" if alias else "")
            return f"✅ 当前群唤醒方式：{description}{admin_notice}"
        if name == "群摘要":
            account_id = str(binding.get("accountId") or "").strip()
            group_id = str(binding.get("groupId") or "").strip()
            if not account_id or not group_id:
                return "⚠️ 此命令仅群聊可用；当前消息未携带群 ID。"
            messages = self.service.group_messages.list_for_group(account_id, group_id)
            sender_id = str(binding.get("senderId") or "").strip()
            member_names = {}
            profiles = getattr(getattr(self.service, "controller", None), "profiles", None)
            if profiles is not None:
                member_ids = {sender_id}
                member_ids.update(
                    str(message.get("senderId") or "").strip()
                    for message in messages
                    if message.get("accountId") == account_id and message.get("groupId") == group_id
                )
                stored_profiles = profiles.read().get("senders", {})
                for member_id in member_ids:
                    profile = stored_profiles.get(member_id, {})
                    if not member_id or not isinstance(profile, dict):
                        continue
                    configured_name = profile.get("userName")
                    if isinstance(configured_name, str) and configured_name.strip():
                        member_names[member_id] = configured_name.strip()
            try:
                return create_group_digest(
                    messages, account_id, group_id, args, self.service.config.state_dir,
                    timezone_name=getattr(self.service.config, "group_digest_timezone", ""),
                    sender_id=sender_id, member_names=member_names,
                )
            except ValueError as error:
                return str(error)
        if name == "群搜":
            account_id = str(binding.get("accountId") or "").strip()
            group_id = str(binding.get("groupId") or "").strip()
            if not account_id or not group_id:
                return "⚠️ 此命令仅群聊可用；当前消息未携带群 ID。"
            messages = self.service.group_messages.list_for_group(account_id, group_id)
            try:
                return create_group_search(messages, account_id, group_id, args)
            except ValueError as error:
                return str(error)
        if name == "投票":
            return _execute_group_poll(self.service, binding, args)
        if name == "翻译":
            target_language = args.strip() or "中文"
            quote = binding.get("quotedMessage")
            if not isinstance(quote, dict):
                return "请先引用一条文字消息，再发送 /翻译（默认中文），或发送 /翻译 <目标语言> 指定目标语言。"
            source_text = quote.get("text")
            if not isinstance(source_text, str) or not source_text.strip():
                if quote.get("contentType") == "non_text":
                    return "当前引用消息不是文字消息，请引用一条文字消息后发送 /翻译（默认中文），或 /翻译 <目标语言>。"
                return "当前引用消息没有可读取的文字正文，请引用一条文字消息后发送 /翻译（默认中文），或 /翻译 <目标语言>。"
            return self.service.controller.translate_text(
                sender_id,
                target_language,
                source_text,
                binding=binding,
            )
        if name == "switch":
            return "Conductor版每个微信用户固定使用唯一主会话，不再切换到其他用户会话。"
        if name == "turn":
            mode = args.lower() or "status"
            if mode == "status":
                return self.service.turn_progress.status_text(binding_key)
            if mode in ("on", "off"):
                self.service.turn_progress.set(binding_key, mode == "on")
                return self.service.turn_progress.status_text(binding_key)
            return "用法：/turn status | /turn on | /turn off"
        if name == "input":
            mode = args.lower() or "status"
            if mode == "status":
                return self.service.input_capture.status_text(binding_key)
            if mode in ("on", "off"):
                self.service.input_capture.set(binding_key, mode == "on")
                return self.service.input_capture.status_text(binding_key)
            return "用法：/input status | /input on | /input off"
        if name == "bind":
            if not args:
                current = self.service.conversations.get_binding(binding_key) or {}
                return f"当前工作目录：{current.get('workspaceRoot') or self.service.config.workspace_root}"
            path = Path(args).expanduser().resolve()
            if not path.is_dir():
                return f"⚠️ 目录不存在：{path}"
            self.service.conversations.update_binding(binding_key, workspaceRoot=str(path))
            self.service.controller.reset_session(sender_id, archive_history=False)
            return f"📁 已绑定工作目录：{path}"
        if name == "status":
            workers = self.service.workers.list_for(binding_key)
            running = sum(item.get("status") == "running" for item in workers)
            schedules = self.service.schedules.list_for(binding_key)
            reminder_count = sum(item.get("status") == "scheduled" and item.get("kind") == "reminder" for item in schedules)
            xiaoyi_jobs = self.service.xiaoyi.list_for(binding_key)
            current_binding = self.service.conversations.get_binding(binding_key) or {}
            supervision = self.service.supervision.status(sender_id)
            cache = self.service.cache_metrics.status(sender_id)
            outbox_health = self.service.outbox_health()
            checkin = self.service.checkins.status(binding_key)
            next_checkin_at = float(checkin.get("nextAt", 0) or 0)
            next_checkin_text = (
                datetime.fromtimestamp(next_checkin_at, SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")
                if checkin.get("enabled") and next_checkin_at > 0 else "未安排"
            )
            history_path = self.service.config.conversations_dir / re.sub(r"[^a-zA-Z0-9._-]+", "_", sender_id) / "conductor" / "history" / "current.json"
            try:
                history_raw = history_path.read_text(encoding="utf-8")
                history_messages = len(json.loads(history_raw))
                history_chars = len(history_raw)
            except Exception:
                history_messages = history_chars = 0
            try:
                attachment_pending = sum(item.get("status") == "pending" for item in self.service.channel.attachment_retries.read().get("jobs", []))
            except Exception:
                attachment_pending = 0
            return "\n".join([
                "📊 G4W 状态",
                f"账号：{binding.get('accountId', '')}",
                f"工作目录：{current_binding.get('workspaceRoot') or self.service.config.workspace_root}",
                f"总管模型：{current_binding.get('conductorModel') or self.service.config.conductor_model}",
                f"Worker：{len(workers)}（运行中 {running}）",
                f"定时提醒：{reminder_count}",
                f"小艺任务：{len(xiaoyi_jobs)}（待完成 {sum(item.get('status') not in ('completed', 'failed', 'cancelled') for item in xiaoyi_jobs)}）",
                f"监督状态：{(supervision.get('session') or {}).get('state', '未开启')}",
                f"随机check-in：{'已开启' if checkin.get('enabled') else '未开启'}",
                f"下次随机check-in：{next_checkin_text}",
                f"微信发送线程：{'正常' if outbox_health.get('alive') else '已停止'}"
                + (f"（最近错误：{outbox_health.get('lastError')}）" if outbox_health.get('lastError') else ""),
                f"等待下次context_token补发：{self.service.deferred.count(sender_id)}",
                f"中间turn回复：{'开启' if self.service.turn_progress.get(binding_key) else '关闭'}",
                f"完整Input快照：{'开启' if self.service.input_capture.get(binding_key) else '关闭'}",
                f"Conductor history：{history_messages} messages / {history_chars} chars",
                f"附件下载重试：{attachment_pending}",
                f"最近上下文：{self.service.config.recent_pairs} 轮",
                f"缓存命中：最近 {cache.get('lastRatio', 0):.1%} / 近{cache.get('rollingSamples', 0)}次LLM调用 {cache.get('rollingRatio', 0):.1%}",
                f"缓存拆分：首Turn {cache.get('firstTurn', {}).get('ratio', 0):.1%}（{cache.get('firstTurn', {}).get('samples', 0)}次） / 工具Turn {cache.get('toolTurn', {}).get('ratio', 0):.1%}（{cache.get('toolTurn', {}).get('samples', 0)}次）",
                f"Clean history：{cache.get('cleanHistoryUserRounds', 0)}个用户轮 / {cache.get('cleanHistoryMessageCount', 0)}条可见消息 / {cache.get('cleanHistoryMode') or '尚无样本'}",
                f"System指纹：{cache.get('systemFingerprint') or '(尚无样本)'}",
            ])
        if name == "workers":
            workers = self.service.workers.list_for(binding_key)
            if not workers:
                return "当前没有Worker。"
            return "\n".join(
                f"- {item['id']} | {item.get('capabilityId')} | {item.get('status')} | run {item.get('runIndex')} | {item.get('progress') or item.get('summary') or ''}"
                for item in workers
            )
        if name == "worker":
            if not args:
                return "用法：/worker <id>"
            try:
                detail = self.service.controller.get_worker(sender_id, args)
            except Exception as error:
                return f"⚠️ {error}"
            return json.dumps(detail, ensure_ascii=False, indent=2)
        if name == "stop":
            return self.service.controller.cancel_active(sender_id)["message"]
        if name == "chunk":
            if not args:
                return f"当前微信短分片合并阈值：{self.service.channel.get_min_chunk_chars()} 字。用法：/chunk <1-3800>"
            try:
                value = int(args)
            except ValueError:
                return "用法：/chunk <1-3800>"
            if not 1 <= value <= 3800:
                return "⚠️ 分片阈值必须在 1-3800 之间。"
            updated = self.service.channel.set_min_chunk_chars(value)
            return f"✅ 微信短分片合并阈值已设为 {updated} 字。"
        if name == "checkin":
            if not args:
                return json.dumps(self.service.checkins.status(binding_key), ensure_ascii=False, indent=2)
            if args.lower() in ("off", "0", "disable"):
                self.service.controller.update_checkin_config(sender_id, enabled=False)
                return "⏰ 已关闭随机主动check-in。"
            match = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", args)
            if not match:
                return "用法：/checkin <最小分钟>-<最大分钟>，或 /checkin off"
            configured = self.service.controller.update_checkin_config(sender_id, int(match.group(1)), int(match.group(2)), True)
            return f"⏰ 随机check-in已设为 {configured['minimumMinutes']}-{configured['maximumMinutes']} 分钟。"
        if name == "reminders":
            jobs = self.service.schedules.list_for(binding_key)
            active = [job for job in jobs if job.get("status") == "scheduled"]
            if not active:
                return "当前没有待触发提醒或check-in。"
            return "\n".join(f"- {job['id']} | {job['kind']} | {job['content']} | due={job['dueAt']}" for job in active)
        if name == "xiaoyi":
            if args:
                try:
                    return json.dumps(self.service.xiaoyi.get(binding_key, args), ensure_ascii=False, indent=2)
                except Exception as error:
                    return f"⚠️ {error}"
            jobs = self.service.xiaoyi.list_for(binding_key)
            if not jobs:
                return "当前没有小艺任务。"
            return "\n".join(f"- {item['jobId']} | {item.get('status')} | {item.get('prompt', '')[:80]}" for item in jobs[:20])
        if name == "location":
            latest = self.service.locations.latest()
            if not latest:
                return "当前没有位置记录。"
            movements = self.service.locations.movements(3)
            lines = ["📍 最近位置", json.dumps(latest, ensure_ascii=False, indent=2)]
            if movements:
                lines.extend(["", "最近重大移动：", json.dumps(movements, ensure_ascii=False, indent=2)])
            return "\n".join(lines)
        if name == "l4":
            return json.dumps(self.service.l4.status(sender_id), ensure_ascii=False, indent=2)
        if name == "supervise":
            return json.dumps(self.service.supervision.status(sender_id), ensure_ascii=False, indent=2)
        if name == "reread":
            return self.service.controller.reread(sender_id)
        if name in ("new", "compact"):
            self.service.controller.reset_session(sender_id, archive_history=True, clean_start=(name == "new"))
            if name == "new":
                return "🆕 已开启干净的总管模型会话；可见 transcript 和长期记忆仍保留。"
            return "🗜️ 已归档旧模型history；下次消息会从长期记忆和最近20轮可见聊天重建上下文。"
        if name == "model":
            if args:
                try:
                    updated = self.service.controller.set_model(sender_id, args)
                    return f"🤖 已切换总管模型：{updated['model']}（索引 {updated['modelNo']}）。"
                except Exception as error:
                    return f"⚠️ 模型切换失败：{error}"
            try:
                # 与 /model <编号> 共用同一真实 Conductor session；不存在时自动创建。
                agent = self.service.controller.session(sender_id).agent
                all_llms = list(agent.list_llms())
                current_no = agent.llm_no
                current_name = next(
                    (model_name for i, model_name, is_current in all_llms if is_current),
                    agent.get_llm_name(),
                )
                parts = [f"🟢 当前模型:\n  [{current_no}] {current_name}"]
                others = [(i, model_name) for i, model_name, is_current in all_llms if not is_current]
                if others:
                    parts.append(
                        f"📋 其他可用模型 ({len(others)}):\n"
                        + "\n".join(f"  [{i}] {model_name}" for i, model_name in others)
                    )
                return (
                    "🤖 模型列表\n━━━━━━━━━━━━━━━━━\n"
                    + "\n\n".join(parts)
                    + "\n━━━━━━━━━━━━━━━━━\n💡 /model <编号> 切换模型"
                )
            except Exception as error:
                return f"⚠️ 模型列表加载失败：{error}"
        if name in ("name", "identity", "gender", "botname"):
            field = {"name": "userName", "identity": "userIdentity", "gender": "userGender", "botname": "botName"}[name]
            if not args:
                profile = self.service.controller.identity_profile(sender_id)
                return f"{field}：{profile.get(field) or '未单独设置'}"
            if name == "gender" and args not in ("female", "male", "neutral"):
                return "用法：/gender <female|male|neutral>"
            updated = self.service.controller.update_identity(sender_id, field, args)
            return f"✅ 已更新 {field}：{updated.get(field)}"
        if name == "l4compress":
            result = self.service.l4.command(binding_key, sender_id, args)
            if result.get("status") == "usage":
                return result["message"]
            if result.get("l4Started"):
                return f"🗜️ L4 {result.get('automatic') and 'auto' or '增量深压'} 已触发，正在通过GA Worker进行语义记忆维护。\n完成后会再汇报结果。"
            return json.dumps(result, ensure_ascii=False, indent=2)
        if name == "kb":
            return handle_kb_command(args)
        if name == "vector":
            return handle_vector_command(args)
        return "未知指令。\n\n" + help_text()
