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
    assert normalized["quotedMessage"] == {"text": "Quoted words", "senderId": "", "messageId": "", "title": ""}


def test_normalize_preserves_explicit_group_and_mention_metadata(tmp_path):
    channel = make_channel(tmp_path)

    normalized = channel.normalize(
        {
            "from_user_id": "reply-sender",
            "message_id": "group-trigger-metadata",
            "group_id": " room-1 ",
            "bot_mentioned": True,
            "item_list": [{"type": 1, "text_item": {"text": "Hello"}}],
        },
        "account-1",
    )

    assert normalized["groupId"] == "room-1"
    assert normalized["botMentioned"] is True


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
    assert normalized["quotedMessage"] == {"text": "Quoted later", "senderId": "", "messageId": "", "title": ""}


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
    assert normalized["quotedMessage"] == {
        "text": "", "senderId": "", "messageId": "quoted-server-id", "title": "", "contentType": "unavailable",
    }


def test_normalize_does_not_mix_multiple_reference_candidates(tmp_path):
    channel = make_channel(tmp_path)

    normalized = channel.normalize(
        {
            "from_user_id": "reply-sender",
            "message_id": "multiple-quotes",
            "item_list": [
                {
                    "type": 1,
                    "text_item": {"text": "My reply"},
                    "ref_msg": {"svr_id": "first-id", "title": "First title"},
                },
                {
                    "type": 1,
                    "ref_msg": {
                        "svr_id": "second-id",
                        "title": "Second title",
                        "message_item": {"text_item": {"text": "Second quoted body"}},
                    },
                },
            ],
        },
        "account-1",
    )

    assert normalized["text"] == "My reply"
    assert normalized["quotedMessage"] == {
        "text": "",
        "senderId": "",
        "messageId": "first-id",
        "title": "First title",
        "contentType": "unavailable",
    }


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
    assert normalized["quotedMessage"] == {"text": "Quoted words", "senderId": "", "messageId": "", "title": ""}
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


def test_normalize_preserves_quote_metadata_without_guessing_sender_or_text(tmp_path):
    channel = make_channel(tmp_path)

    normalized = channel.normalize(
        {
            "from_user_id": "reply-sender",
            "message_id": "quote-metadata",
            "item_list": [
                {
                    "type": 1,
                    "text_item": {"text": "My reply"},
                    "ref_msg": {
                        "svr_id": "server-message-id",
                        "title": "Alice: an excerpt, not the quoted body",
                        "message_item": {
                            "msg_id": "item-message-id",
                            "type": 1,
                            "text_item": {"text": "Quoted body"},
                        },
                    },
                }
            ],
        },
        "account-1",
    )

    assert normalized["text"] == "My reply"
    assert normalized["quotedMessage"] == {
        "text": "Quoted body",
        "senderId": "",
        "messageId": "server-message-id",
        "title": "Alice: an excerpt, not the quoted body",
    }


def test_normalize_falls_back_to_quoted_item_message_id(tmp_path):
    channel = make_channel(tmp_path)

    normalized = channel.normalize(
        {
            "from_user_id": "reply-sender",
            "message_id": "quote-item-id",
            "item_list": [
                {
                    "type": 1,
                    "ref_msg": {
                        "message_item": {
                            "msg_id": "item-message-id",
                            "type": 1,
                            "voice_item": {"text": "Quoted spoken words"},
                        }
                    },
                }
            ],
        },
        "account-1",
    )

    assert normalized["quotedMessage"] == {
        "text": "Quoted spoken words",
        "senderId": "",
        "messageId": "item-message-id",
        "title": "",
    }
