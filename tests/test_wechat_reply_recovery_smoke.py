from types import SimpleNamespace

import pytest

from scripts import smoke_wechat_reply_recovery as smoke
from scripts.smoke_wechat_reply_recovery import isolated_environment, prepare_output


def test_replay_refuses_repository_output_and_real_configuration(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    with pytest.raises(ValueError, match="仓库外"):
        prepare_output(repo, repo / "artifacts")
    (repo / ".env").write_text("G4W_ACCOUNT_ID=must-not-load", encoding="utf-8")
    with pytest.raises(ValueError, match=".env"):
        prepare_output(repo, tmp_path / "outside")
    assert not (tmp_path / "outside").exists()


def test_replay_preserves_existing_evidence(tmp_path):
    with pytest.raises(FileExistsError):
        prepare_output(tmp_path / "repo", tmp_path)


def test_replay_does_not_inherit_credentials_or_service_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-inherit")
    monkeypatch.setenv("G4W_WEB_TOKEN", "must-not-inherit")
    monkeypatch.setenv("G4W_STATE_DIR", "must-not-use")
    environment = isolated_environment(tmp_path / "repo", tmp_path, "http://127.0.0.1:12345")
    assert "OPENAI_API_KEY" not in environment
    assert "G4W_WEB_TOKEN" not in environment
    assert environment["G4W_STATE_DIR"] == str(tmp_path / "state")
    assert environment["G4W_WEIXIN_BASE_URL"] == "http://127.0.0.1:12345"


@pytest.mark.parametrize("damage", [None, "text", "to_user_id", "context_token", "order", "content_loss"])
def test_replay_matches_every_bubble_to_actual_http_send(tmp_path, monkeypatch, damage):
    incoming = smoke.incoming_message("synthetic-message", "/help")
    chunks = [{"clientId": f"bubble-{index}", "text": text} for index, text in enumerate(["第一段", "第二段"])]
    outgoing = [{"client_id": chunk["clientId"], "to_user_id": incoming["from_user_id"],
                 "context_token": incoming["context_token"], "item_list": [{"text_item": {"text": chunk["text"]}}]}
                for chunk in chunks]
    state = {
        "events": [{"id": "event", "status": "done", "type": "wechat.command",
                    "bindingKey": f"{smoke.ACCOUNT_ID}:{incoming['from_user_id']}",
                    "payload": {"messageId": incoming["message_id"], "groupId": ""}}],
        "outbox": [{"id": "delivery", "roundId": "event", "status": "sent", "source": "command"}],
        "audit": [{"deliveryId": "delivery", "roundId": "event", "source": "command", "deliveredCount": 2,
                   "originalText": "第一段\n\n第二段。", "deliveredText": "第一段\n第二段", "deliveredChunks": chunks}],
    }
    monkeypatch.setattr(smoke, "state_snapshot", lambda _root: state)
    fixture = SimpleNamespace(snapshot=lambda: {"outgoing": outgoing})
    if damage:
        if damage == "text":
            outgoing[-1]["item_list"][0]["text_item"]["text"] = "错误正文"
        elif damage == "order":
            outgoing.reverse()
        elif damage == "content_loss":
            state["audit"][0]["originalText"] += "遗漏正文"
        else:
            outgoing[-1][damage] = "wrong-context-or-recipient"
        with pytest.raises(AssertionError):
            smoke.successful_delivery(tmp_path, fixture, incoming)
    else:
        delivery = smoke.successful_delivery(tmp_path, fixture, incoming)
        assert delivery["client_ids"] == ["bubble-0", "bubble-1"]
        assert delivery["delivered_text"] == "第一段\n第二段"
