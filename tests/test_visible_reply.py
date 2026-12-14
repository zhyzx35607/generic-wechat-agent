import pytest

from G4W.agents.visible_reply import clean_visible_reply


@pytest.mark.parametrize(("text", "expected"), [
    ("<thinking>内部推理</thinking><summary>内部摘要</summary>回复\n🛠️ Tool: private", "回复"),
    ("LLM Running (Turn 1) ...\n[G4W] 内部日志\n回复\n[ROUND END]", "回复"),
    ("<silent/>null", ""),
    ("长回复已归档：/missing/assistant-replies/reply.md\n摘要：合成预览", "合成预览"),
])
def test_visible_reply_sanitizes_without_model_dependencies(text, expected):
    assert clean_visible_reply(text) == expected


def test_visible_reply_restores_archived_body(tmp_path):
    archive = tmp_path / "assistant-replies" / "reply.md"
    archive.parent.mkdir()
    archive.write_text("# 合成归档\n## Reply\n实际回复正文\n", encoding="utf-8")
    assert clean_visible_reply(f"长回复已归档：{archive}\n摘要：合成预览") == "实际回复正文"
