#!/usr/bin/env python3
"""通过正式微信群消息入口及本机 iLink 回放验证待办日历导出。"""

from __future__ import annotations

import argparse
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile

from icalendar import Calendar

import demo_wechat_actions as demo


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples/group_todo_demo/messages.json"
EXTRA_FIXTURE = ROOT / "examples/todo_calendar/extra_messages.json"
REPORT_DATE = "2026-12-18"
OWNER_SELECTOR = "姓名:合成负责人甲"
UNDATED_TASK = "确认演示交接说明"
OTHER_GROUP_TASK = "核对另群独立检查项"
OUTSIDE_DATE_TASK = "整理日期范围外的演示备注"
EXPECTED_DATES = {
    "整理支付迁移检查表": date(2026, 12, 19),
    "复核数据回滚步骤": date(2026, 12, 20),
    "提交灰度验收记录": date(2026, 12, 21),
}
FILTERED_TITLES = {"整理支付迁移检查表", "提交灰度验收记录"}


class ChineseHelpFormatter(argparse.HelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        super().add_usage(usage, actions, groups, prefix=prefix or "用法：")


def inspect_calendar(payload: bytes, expected_titles: set[str]) -> list[dict]:
    calendar = Calendar.from_ical(payload)
    assert str(calendar.get("VERSION")) == "2.0", "日历缺少 VERSION:2.0"
    assert not calendar.errors, f"日历解析错误：{calendar.errors}"
    events = calendar.walk("VEVENT")
    assert len(events) == len(expected_titles), f"事件数量不符：{len(events)}"
    assert {str(event.get("SUMMARY")) for event in events} == expected_titles, "中文待办标题不符"
    evidence = []
    for event in events:
        assert not event.errors, f"事件解析错误：{event.errors}"
        title = str(event["SUMMARY"])
        start = event.decoded("DTSTART")
        end = event.decoded("DTEND")
        assert type(start) is date and type(end) is date, f"待办不是全天事件：{title}"
        assert start == EXPECTED_DATES[title], f"相对期限换算错误：{title} / {start}"
        assert end == start + timedelta(days=1), f"全天结束日期不是次日：{title}"
        assert event["DTSTART"].params.get("VALUE") == "DATE", title
        assert event["DTEND"].params.get("VALUE") == "DATE", title
        assert event.get("UID"), f"事件缺少 UID：{title}"
        evidence.append({"title": title, "start": start.isoformat(), "end": end.isoformat()})
    assert len({str(event["UID"]) for event in events}) == len(events), "事件 UID 重复"
    calendar_text = payload.decode("utf-8")
    for excluded in (UNDATED_TASK, OTHER_GROUP_TASK, OUTSIDE_DATE_TASK, "calendar-other-synthetic-group"):
        assert excluded not in calendar_text, f"日历混入不匹配事项：{excluded}"
    assert "http://" not in calendar_text and "https://" not in calendar_text, "日历意外包含公开下载链接"
    return evidence


def replay(root: Path) -> tuple[dict, dict[str, bytes]]:
    root.mkdir(parents=True, exist_ok=True)
    source_bytes = {path: path.read_bytes() for path in (FIXTURE, EXTRA_FIXTURE)}
    inputs = demo.load_messages(FIXTURE) + json.loads(source_bytes[EXTRA_FIXTURE])
    support = demo.replay_support
    fixture = support.ILinkFixture(root)
    base_url = fixture.start()
    log_path = root / "service.log"
    process = None
    commands = []
    calendars = {}
    try:
        with log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                [
                    sys.executable, "-B", "-u", str(Path(support.__file__).resolve()),
                    "--work-dir", str(root), "--service", base_url,
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                env={
                    "HOME": str(root),
                    "PATH": os.defpath,
                    "PYTHONIOENCODING": "utf-8",
                    "TMPDIR": str(root),
                    "G4W_GROUP_DIGEST_TIMEZONE": "Asia/Shanghai",
                },
            )
            support.wait_for(lambda: (root / "ready").exists(), process, "本地 G4WService 启动")
            for item in inputs:
                support.send_and_wait(
                    fixture, process, root,
                    support.raw_message(
                        item["message_id"], item["group_id"], item["text"], item["date"],
                        hour=item["hour"], sender_id=item["sender_id"],
                    ),
                )

            store_path = root / "state/group-messages.json"
            stored_bytes = store_path.read_bytes()
            stored = json.loads(stored_bytes)["messages"]
            assert len(stored) == len(inputs), "正式入口未完整保存原群消息"
            assert {item["accountId"] for item in stored} == {support.ACCOUNT_ID}, "另群未使用同一账户"
            assert len({item["groupId"] for item in stored}) == 2, "隔离场景缺少另群消息"
            assert not list(root.rglob("*.ics")), "普通入群消息意外生成日历"

            cases = [
                ("default", f"/群摘要 {REPORT_DATE}", None),
                ("all", f"/群摘要 {REPORT_DATE} 导出日历", set(EXPECTED_DATES)),
                ("filtered", f"/群摘要 {REPORT_DATE} 负责人 {OWNER_SELECTOR} 导出日历", FILTERED_TITLES),
            ]
            for name, text, expected_titles in cases:
                previous = set(root.rglob("*.ics"))
                message_id = f"calendar-smoke-{name}"
                event, delivery, reply, calls = support.send_and_wait(
                    fixture, process, root,
                    support.raw_message(
                        message_id, inputs[0]["group_id"], text, REPORT_DATE,
                        hour=23, sender_id=inputs[0]["sender_id"],
                    ),
                    include_calls=True,
                )
                assert event.get("status") == "done" and delivery.get("status") == "sent", text
                assert calls and all(call["httpStatus"] == 200 for call in calls), text
                created = set(root.rglob("*.ics")) - previous
                evidence = {
                    "case": name,
                    "command": text,
                    "reply": reply.replace(str(root), "<本机私有目录>"),
                }
                if expected_titles is None:
                    assert not created, "未请求导出日历时意外创建 ICS"
                    assert all(title in reply for title in EXPECTED_DATES), "普通摘要行为改变"
                    evidence["calendarCount"] = 0
                else:
                    assert len(created) == 1, f"正式导出未生成唯一 ICS：{reply}"
                    calendar_path = created.pop()
                    assert str(calendar_path) in reply, "正式回复缺少本地日历路径"
                    payload = calendar_path.read_bytes()
                    calendars[name] = payload
                    evidence["events"] = inspect_calendar(payload, expected_titles)
                    counts = re.search(r"已导出[：:]\s*(\d+)\s*条[；;]\s*跳过[：:]\s*(\d+)\s*条", reply)
                    assert counts, f"正式回复缺少导出及跳过计数：{reply}"
                    evidence["eventCount"] = int(counts[1])
                    evidence["skippedUndatedCount"] = int(counts[2])
                    assert evidence["eventCount"] == len(evidence["events"]), "回复导出计数与真实事件数不符"
                    assert evidence["skippedUndatedCount"] == 1, "无日期事项跳过计数不符"
                    assert "日期" in reply or "期限" in reply, "未说明跳过无日期事项的原因"
                    if name == "filtered":
                        assert "复核数据回滚步骤" not in payload.decode("utf-8"), "负责人筛选泄漏其它负责人"
                assert "http://" not in reply and "https://" not in reply, "回复意外提供公开下载链接"
                commands.append(evidence)
                assert store_path.read_bytes() == stored_bytes, "摘要或导出修改了原群消息数据"

            assert not fixture.errors, f"本地 iLink 协议错误：{fixture.errors}"
            assert all(fixture.consumed_count(item["message_id"]) == 1 for item in inputs), "消息被重复消费"
            protocol_calls = fixture.send_call_records()
            assert all(call["httpStatus"] == 200 and call["response"]["ret"] == 0 for call in protocol_calls)
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0 and (root / "stopped").exists(), "G4WService 未正常退出"

        assert all(path.read_bytes() == content for path, content in source_bytes.items()), "脱敏输入样例被修改"
        return {
            "smoke": "wechat_todo_calendar",
            "boundary": "仅本机 iLink 回放；普通回复复用演示后端，待办及日历由正式 G4WService 入口处理；未连接真实微信，也不代表平台接受投递或用户可见。",
            "sourceFixture": str(FIXTURE.relative_to(ROOT)),
            "receivedMessageCount": len(inputs),
            "commands": commands,
            "sourceMessagesUnchanged": True,
            "sendmessageCallCount": len(protocol_calls),
            "checks": [
                "普通入群消息及普通摘要不生成日历",
                "真实 icalendar 解析中文标题与全天起止日期",
                "全量三条、负责人筛选两条，无日期一条明确提示未导出",
                "同一账户另群、其它负责人及日期范围外待办未混入",
                "原群消息存储与脱敏输入文件逐字节保持不变",
                "正式回复仅返回本地路径，不提供公开下载链接",
            ],
        }, calendars
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"本地待办日历冒烟失败：{error}\n服务日志：\n{detail}") from error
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
        add_help=False, description=__doc__, formatter_class=ChineseHelpFormatter,
    )
    options = parser.add_argument_group("可选参数")
    options.add_argument("-h", "--help", action="help", help="显示本帮助并退出")
    options.add_argument(
        "--output-dir", type=Path, metavar="目录",
        help="显式保存本次正式导出的 sample.ics、unfiltered.ics 及 result.json；省略时仅在临时目录校验",
    )
    arguments = parser.parse_args()
    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    temporary_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="g4w-todo-calendar-smoke-", dir=temporary_root) as directory:
        result, calendars = replay(Path(directory))
    if arguments.output_dir is not None:
        output_dir = arguments.output_dir.resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "sample.ics").write_bytes(calendars["filtered"])
        (output_dir / "unfiltered.ics").write_bytes(calendars["all"])
        result["artifacts"] = {
            "filteredCalendar": "sample.ics",
            "unfilteredCalendar": "unfiltered.ics",
            "result": "result.json",
        }
        (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
