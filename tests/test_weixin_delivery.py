import re

from G4W.wechat.weixin_delivery import (
    MAX_WEIXIN_CHUNK,
    pack_final_burst,
    prepare_reply_chunks,
)


def _strip_segment_header(chunk: str) -> str:
    return re.sub(r"^（第 \d+/\d+ 段）\n", "", chunk, count=1)


def test_prepare_reply_chunks_keeps_short_structured_markdown_unchanged():
    markdown = "# 摘要\n\n## 待办事项\n\n- 整理清单\n  原文证据：\n  > 请整理清单。\n"

    chunks, preserve_markdown = prepare_reply_chunks(markdown)

    assert preserve_markdown is True
    assert chunks == [markdown.rstrip()]


def test_prepare_reply_chunks_keeps_todo_evidence_together_in_ordered_segments():
    actions = [
        (f"待办任务 {index}：复核客户迁移检查表。", f"原文证据标识 ACTION-{index}。" + "背景说明。" * 140)
        for index in range(1, 7)
    ]
    markdown = "# 群聊摘要\n\n## 待办事项\n\n" + "\n".join(
        f"- {action}\n  原文证据：\n  > {evidence}"
        for action, evidence in actions
    )

    chunks, preserve_markdown = prepare_reply_chunks(markdown)

    assert preserve_markdown is True
    assert len(chunks) >= 2
    assert all(len(chunk) <= MAX_WEIXIN_CHUNK for chunk in chunks)
    payloads = []
    for index, chunk in enumerate(chunks, start=1):
        match = re.match(r"^（第 (\d+)/(\d+) 段）\n", chunk)
        assert match is not None
        assert (int(match.group(1)), int(match.group(2))) == (index, len(chunks))
        payloads.append(_strip_segment_header(chunk))
    assert "".join(payloads) == markdown

    for action, evidence in actions:
        matching_segments = [
            payload for payload in payloads if action in payload and evidence in payload
        ]
        assert len(matching_segments) == 1

    sent, deferred = pack_final_burst(chunks, preserve_markdown=True)
    assert deferred == ""
    sent_payloads = [_strip_segment_header(chunk) for chunk in sent]
    assert "".join(sent_payloads) == markdown


def test_pack_final_burst_defers_entire_unpacked_span_after_ninth_message():
    chunks = ["A" * 1000, "B" * 1000, "C" * 2000, "D" * 1000]

    sent, deferred = pack_final_burst(chunks, sent_count=9)

    assert sent == ["A" * 1000 + "\n" + "B" * 1000]
    assert deferred == "C" * 2000 + "\n" + "D" * 1000
