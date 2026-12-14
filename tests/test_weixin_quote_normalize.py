from G4W.core.config import Config
from G4W.wechat.weixin import WeixinChannel


def make_channel(tmp_path):
    return WeixinChannel(Config(state_dir=tmp_path / "state"))


def test_normalize_extracts_readable_quote_separately_from_authored_text(tmp_path):
    channel = make_channel(tmp_path)

    normalized = channel.normalize(
        {
            "from_user_id": "reply-sender",
            "message_id": "readable-quote",
            "item_list": [
                {
                    "type": 1,
                    "text_item": {"text": "My reply"},
                    "ref_msg": {
                        "message_item": {
                            "type": 1,
                            "text_item": {"text": "Quoted words"},
                        }
                    },
                }
            ],
        },
        "account-1",
    )

    assert normalized["text"] == "My reply"
    assert normalized["quotedMessage"] == {"text": "Quoted words", "senderId": ""}


def test_normalize_finds_quote_after_authored_text_in_another_item(tmp_path):
    channel = make_channel(tmp_path)

    normalized = channel.normalize(
        {
            "from_user_id": "reply-sender",
            "message_id": "later-quote",
            "item_list": [
                {"type": 1, "text_item": {"text": "My reply"}},
                {
                    "type": 1,
                    "ref_msg": {
                        "message_item": {
                            "type": 1,
                            "text_item": {"text": "Quoted later"},
                        }
                    },
                },
            ],
        },
        "account-1",
    )

    assert normalized["text"] == "My reply"
    assert normalized["quotedMessage"] == {"text": "Quoted later", "senderId": ""}


def test_normalize_keeps_unavailable_quote_empty_without_inventing_content(tmp_path):
    channel = make_channel(tmp_path)

    normalized = channel.normalize(
        {
            "from_user_id": "reply-sender",
            "message_id": "unavailable-quote",
            "item_list": [
                {
                    "type": 1,
                    "text_item": {"text": "My reply"},
                    "ref_msg": {"svr_id": "quoted-server-id"},
                }
            ],
        },
        "account-1",
    )

    assert normalized["text"] == "My reply"
    assert normalized["quotedMessage"] == {"text": "", "senderId": ""}


def test_normalize_marks_missing_quote_as_none(tmp_path):
    channel = make_channel(tmp_path)

    normalized = channel.normalize(
        {
            "from_user_id": "sender",
            "message_id": "no-quote",
            "item_list": [{"type": 1, "text_item": {"text": "Hello"}}],
        },
        "account-1",
    )

    assert normalized["text"] == "Hello"
    assert normalized["quotedMessage"] is None


def test_normalize_retains_quote_only_event(tmp_path):
    channel = make_channel(tmp_path)

    normalized = channel.normalize(
        {
            "from_user_id": "reply-sender",
            "message_id": "quote-only",
            "context_token": "quote-context",
            "item_list": [
                {
                    "type": 1,
                    "ref_msg": {
                        "message_item": {
                            "type": 1,
                            "text_item": {"text": "Quoted words"},
                        }
                    },
                }
            ],
        },
        "account-1",
    )

    assert normalized is not None
    assert normalized["text"] == ""
    assert normalized["quotedMessage"] == {"text": "Quoted words", "senderId": ""}
    assert channel.runtime.read()["contextTokens"]["reply-sender"] == "quote-context"
    assert channel.normalize(
        {
            "from_user_id": "reply-sender",
            "message_id": "quote-only",
            "item_list": [
                {
                    "type": 1,
                    "ref_msg": {
                        "message_item": {
                            "type": 1,
                            "text_item": {"text": "Quoted words"},
                        }
                    },
                }
            ],
        },
        "account-1",
    ) is None
