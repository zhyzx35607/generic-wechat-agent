"""离线展示现有群聊待办查询路径。"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sysconfig
import tempfile

from .group_digest import GroupMessageStore, create_group_digest


FIXTURE_RELATIVE_PATH = Path("examples/first_run/group_messages.json")


def _fixture_path() -> Path:
    source_fixture = Path(__file__).resolve().parents[2] / FIXTURE_RELATIVE_PATH
    installed_fixture = (
        Path(sysconfig.get_path("data"))
        / "share"
        / "generic-wechat-agent"
        / FIXTURE_RELATIVE_PATH
    )
    for candidate in (source_fixture, installed_fixture):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("找不到预置样例 examples/first_run/group_messages.json。")


def _date_range(messages: list[dict]) -> str:
    message_dates = sorted(
        datetime.fromisoformat(message["receivedAt"].replace("Z", "+00:00")).date()
        for message in messages
    )
    if message_dates[0] == message_dates[-1]:
        return message_dates[0].isoformat()
    return f"{message_dates[0].isoformat()} {message_dates[-1].isoformat()}"


def _owner_selector(assignee: str | None) -> str | None:
    if not assignee:
        return None
    if assignee.startswith(("姓名:", "ID:")):
        return assignee
    return f"姓名:{assignee}"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="使用预置合成群聊消息，离线体验现有群待办查询、筛选和原消息定位。",
        epilog=(
            "样例为预置合成数据，不验证微信接入或模型提取。真实部署请阅读 README.md 中的"
            "「安装与快速启动」说明；本入口不会连接微信或发送消息。"
        ),
    )
    parser.add_argument(
        "--offline", action="store_true", required=True,
        help="只在本机使用预置合成数据，不连接微信、模型或其他外部服务",
    )
    parser.add_argument("--group", help="只查询指定群，例如：示例项目群")
    parser.add_argument("--assignee", help="只查询指定负责人姓名，例如：小林；也可传 姓名:姓名 或 ID:成员标识")
    args = parser.parse_args()

    try:
        fixture_path = _fixture_path()
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        parser.error(f"无法读取预置合成样例：{error}")

    messages = fixture["messages"]
    if not messages:
        parser.error("预置合成样例中没有消息。")
    groups = list(dict.fromkeys(message["groupId"] for message in messages))
    if args.group and args.group not in groups:
        parser.error(f"样例中没有群「{args.group}」；可选群：{'、'.join(groups)}")

    selected_groups = [args.group] if args.group else groups
    date_range = _date_range(messages)
    owner = _owner_selector(args.assignee)
    query_arguments = f"{date_range} 负责人 {owner}" if owner else date_range

    print("群聊待办首次体验｜本地演示模式（离线）")
    print("样例说明：以下是仓库预置的合成消息，不是真实微信聊天，也不是模型提取结果。")
    print("安全边界：不读取真实聊天、不登录或连接微信、不调用模型、不发送消息。")
    print(f"样例文件：{FIXTURE_RELATIVE_PATH.as_posix()}")
    print(f"本次筛选：群={args.group or '全部样例群'}；负责人={args.assignee or '全部负责人'}")

    temporary_root = os.environ.get("TMPDIR") or None
    with tempfile.TemporaryDirectory(prefix="g4w-first-run-", dir=temporary_root) as temp_dir:
        store = GroupMessageStore(Path(temp_dir) / "synthetic-group-messages.json")
        for message in messages:
            store.record(
                account_id=message["accountId"],
                group_id=message["groupId"],
                message_id=message["messageId"],
                sender_id=message["senderId"],
                received_at=message["receivedAt"],
                text=message["text"],
            )

        for group in selected_groups:
            records = store.list_for_group(messages[0]["accountId"], group)
            print(f"\n### 群：{group}")
            print(f"查询参数：/群摘要 {query_arguments}")
            print(
                create_group_digest(
                    records,
                    messages[0]["accountId"],
                    group,
                    query_arguments,
                    Path(temp_dir),
                ),
                end="",
            )

    print("\n下一步：真实部署请查看 README.md「安装与快速启动」，按说明配置微信连接后再启动服务。")
    print("本地演示已结束；未建立任何外部连接，也未修改默认业务数据库。")
    return 0
