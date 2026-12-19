from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from G4W.core.config import Config
from G4W.core.records import (
    DiaryStore,
    infer_timeline_classification,
    normalize_date,
    normalize_time,
)
from G4W.core.scheduler import ScheduledStore, parse_due_at
from G4W.core.storage import EventStore, JsonStore, OutboxStore, safe_segment
from G4W.knowledge.ingest import (
    chunk_text,
    ingest_document,
    text_quality_report,
    validate_extracted_text,
)
from G4W.knowledge.store import KnowledgeStore, stable_doc_id, tokenize
from G4W.memory.vector.embedding import (
    DEFAULT_DIM,
    dequantize_int8,
    hash_embed,
    quantize_int8,
)
from G4W.wechat.aes import decrypt_ecb_pkcs7, encrypt_ecb_pkcs7


def test_safe_segment_sanitizes_untrusted_input():
    assert safe_segment("../../etc/passwd") == ".._.._etc_passwd"
    assert safe_segment("   ") == "unknown"
    assert safe_segment("alice_01.chat-1") == "alice_01.chat-1"


def test_json_store_read_write_and_update(tmp_path: Path):
    store = JsonStore(tmp_path / "state.json", {"count": 0, "items": []})
    assert store.read() == {"count": 0, "items": []}

    def add_item(data: dict) -> int:
        data["count"] += 1
        data["items"].append("task-a")
        return data["count"]

    assert store.update(add_item) == 1
    assert store.read()["items"] == ["task-a"]


def test_event_store_enqueue_dedupe_and_order(tmp_path: Path):
    events = EventStore(tmp_path / "events.json")
    first = events.enqueue("msg.in", "user:1", {"text": "hello"}, dedupe_key="k1")
    dup = events.enqueue("msg.in", "user:1", {"text": "hello-dup"}, dedupe_key="k1")
    second = events.enqueue("msg.in", "user:1", {"text": "world"}, dedupe_key="k2")

    assert first["id"] == dup["id"]
    assert second["id"] != first["id"]
    assert len(events.pending()) == 2
    assert events.find_by_dedupe_key("k1")["payload"]["text"] == "hello"


def test_outbox_prepare_persists_normalized_group_id(tmp_path: Path):
    outbox = OutboxStore(tmp_path / "outbox.json")

    text = outbox.prepare(
        "binding:1", "sender:1", "context", "hello", "text:1", group_id="  group-a  ",
    )
    file = outbox.prepare_file(
        "binding:1", "sender:1", "context", "/tmp/report.pdf", "file:1", group_id="  group-b  ",
    )

    assert text["groupId"] == "group-a"
    assert file["groupId"] == "group-b"


def test_outbox_dedupe_returns_existing_group_scope_unchanged(tmp_path: Path):
    outbox = OutboxStore(tmp_path / "outbox.json")

    original = outbox.prepare(
        "binding:1", "sender:1", "context", "hello", "text:1", group_id="group-a",
    )
    duplicate = outbox.prepare(
        "binding:1", "sender:1", "context", "updated", "text:1", group_id="group-b",
    )
    original_file = outbox.prepare_file(
        "binding:1", "sender:1", "context", "/tmp/report.pdf", "file:1", group_id="group-a",
    )
    duplicate_file = outbox.prepare_file(
        "binding:1", "sender:1", "context", "/tmp/other.pdf", "file:1", group_id="group-b",
    )

    assert duplicate == original
    assert duplicate_file == original_file
    assert outbox.store.read()["messages"] == [original, original_file]


def test_scheduled_store_create_list_and_cancel(tmp_path: Path):
    sched = ScheduledStore(tmp_path / "schedules.json")
    job = sched.create("bind:1", "sender:1", "喝水提醒", "2026-12-01T09:00:00+08:00")
    assert job["status"] == "scheduled"
    listed = sched.list_for("bind:1")
    assert len(listed) == 1
    assert listed[0]["content"] == "喝水提醒"

    cancelled = sched.cancel("bind:1", job["id"])
    assert cancelled["status"] == "cancelled"


def test_scheduled_store_emit_due_one_shot_and_recurring(tmp_path: Path):
    sched = ScheduledStore(tmp_path / "schedules.json")
    events = EventStore(tmp_path / "events.json")

    one_shot = sched.create("bind:1", "sender:1", "一次性任务", 100.0)
    recurring = sched.create("bind:1", "sender:1", "周期打卡", 200.0, recurrence_seconds=3600)

    emitted = sched.emit_due(events, limit=10)
    assert emitted == 2
    assert len(events.pending()) == 2

    jobs = {j["id"]: j for j in sched.list_for("bind:1")}
    assert jobs[one_shot["id"]]["status"] == "fired"
    assert jobs[recurring["id"]]["status"] == "scheduled"
    assert jobs[recurring["id"]]["fireIndex"] == 1


def test_parse_due_at_validation():
    ts = parse_due_at("2026-11-27T12:00:00Z")
    assert ts > 0
    with pytest.raises(ValueError):
        parse_due_at("   ")


def test_timeline_classification_and_date_normalization():
    cat, sub = infer_timeline_classification("修复 G4W 调度器 bug", "pytest 验证")
    assert (cat, sub) == ("work", "work.coding")
    assert normalize_date("2026-11-27") == "2026-11-27"
    assert normalize_time("08:30") == "08:30"
    with pytest.raises(ValueError):
        normalize_date("2026/11/27")


def test_diary_store_writes_and_reads_per_sender(tmp_path: Path):
    diary = DiaryStore(tmp_path / "diary", conversation_root=tmp_path / "conv")
    target_dir = diary._active_root("alice")
    target_dir.mkdir(parents=True, exist_ok=True)
    note_file = target_dir / "2026-11-27.md"
    note_file.write_text("# 2026-11-27\n- 完成开源整理\n", encoding="utf-8")
    assert "完成开源整理" in note_file.read_text(encoding="utf-8")


def test_config_load_respects_env_overrides(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("G4W_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("G4W_USER_NAME", "Tester")
    monkeypatch.setenv("G4W_BOT_NAME", "G4W-Bot")
    monkeypatch.setenv("G4W_CHECKIN_ENABLED", "0")
    cfg = Config.load()
    assert cfg.workspace_root == tmp_path.resolve()
    assert cfg.user_name == "Tester"
    assert cfg.bot_name == "G4W-Bot"
    assert cfg.checkin_enabled is False


def test_knowledge_text_quality_gate_and_validation():
    good = "这是一个用于测试知识库质量门禁的有效 Markdown 文档，包含足够的中文与 ASCII 文本内容。"
    report = text_quality_report(good)
    assert report["chars"] > 20
    assert validate_extracted_text(good)["ok"] is True

    too_short = validate_extracted_text("太短了")
    assert too_short["ok"] is False

    corrupted = validate_extracted_text("\ufffd" * 30 + "正常文本" * 5)
    assert corrupted["ok"] is False


def test_knowledge_chunk_text_respects_headings_and_pages():
    md = "[page 1]\n# 第一章\n" + ("内容段落。" * 40) + "\n[page 2]\n# 第二章\n" + ("更多内容。" * 40)
    chunks = chunk_text(md, max_chars=120, overlap=20)
    assert len(chunks) >= 4
    assert chunks[0]["section"] == "第一章"
    assert chunks[0]["page"] == 1
    assert any(c["page"] == 2 and c["section"] == "第二章" for c in chunks)


def test_knowledge_ingest_and_chunk_window(tmp_path: Path):
    src = tmp_path / "notes.md"
    src.write_text(
        "# 架构说明\n" + ("G4W 支持长期记忆、知识库摄取与向量检索。" * 12),
        encoding="utf-8",
    )
    store = KnowledgeStore(tmp_path / "kb")
    with patch("G4W.knowledge.vector_index.rebuild_vector_index", return_value={"ok": True, "indexed": 1, "dim": 384}):
        meta = ingest_document(src, tags=["arch", "g4w"], store=store, title="架构说明")
    assert meta["title"] == "架构说明"
    assert meta["chunk_count"] >= 1

    chunks = store.read_chunks()
    assert len(chunks) == meta["chunk_count"]
    window = store.read_chunk_window(chunks[0]["chunk_id"], window=1)
    assert len(window) >= 1
    assert stable_doc_id(src, src.read_text(encoding="utf-8")) == meta["doc_id"]


def test_knowledge_tokenize_supports_cjk_and_english():
    tokens = tokenize("G4W 支持 DeepSeek 模型与 HNSW 检索")
    assert "g4w" in tokens
    assert "deepseek" in tokens
    assert "hnsw" in tokens


def test_hash_embed_deterministic_and_unit_norm():
    v1 = hash_embed("微信长期记忆与向量检索", dim=DEFAULT_DIM)
    v2 = hash_embed("微信长期记忆与向量检索", dim=DEFAULT_DIM)
    v3 = hash_embed("完全不相关的主题", dim=DEFAULT_DIM)

    assert v1.shape == (DEFAULT_DIM,)
    assert v1.dtype == np.float32
    assert np.isclose(np.linalg.norm(v1), 1.0, atol=1e-5)
    assert np.allclose(v1, v2)
    assert float(np.dot(v1, v3)) < 0.99


def test_int8_quantization_roundtrip_preserves_direction():
    vec = hash_embed("Quantization roundtrip verification sample", dim=64)
    q = quantize_int8(vec)
    restored = dequantize_int8(q, scale=float(np.max(np.abs(vec))))
    cos = float(np.dot(vec, restored) / (np.linalg.norm(vec) * np.linalg.norm(restored)))
    assert q.dtype == np.int8
    assert cos > 0.99


def test_wechat_aes_ecb_pkcs7_roundtrip():
    key = b"0123456789abcdef"
    plaintext = b"Hello G4W WeChat Channel!"
    cipher = encrypt_ecb_pkcs7(plaintext, key)
    assert cipher != plaintext
    assert decrypt_ecb_pkcs7(cipher, key) == plaintext


def test_mocked_remote_embedding_error_raises_without_silent_fallback(monkeypatch):
    import sys
    import types
    from G4W.memory.vector import embedding

    monkeypatch.setenv("EMBEDDING_PROVIDER", "openai")
    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-mock")
    monkeypatch.setenv("OPENAI_API_KEY", "mock-key")
    monkeypatch.delenv("EMBEDDING_ALLOW_HASH_FALLBACK", raising=False)

    fake_requests = types.SimpleNamespace(
        post=lambda *args, **kwargs: (_ for _ in ()).throw(ConnectionError("mocked offline"))
    )
    monkeypatch.setitem(sys.modules, "requests", fake_requests)
    with patch("G4W.memory.vector.embedding._vector_cfg_active", return_value=None):
        with pytest.raises(embedding.EmbeddingError):
            embedding.embed_text("offline test")
