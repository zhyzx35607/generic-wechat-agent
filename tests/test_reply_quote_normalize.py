import pytest

from G4W.core.config import Config
from G4W.core.service import group_trigger_allows
from G4W.wechat.weixin import WeixinChannel


@pytest.fixture
def channel(tmp_path):
    return WeixinChannel(Config(state_dir=tmp_path / "state"))


def message(**fields):
    return {
        "from_user_id": "reply-sender",
        "message_id": "reply-message",
        "item_list": [{"type": 1, "text_item": {"text": "My reply"}}],
        **fields,
    }


def test_normalize_collects_only_explicit_current_message_mentions(channel):
    normalized = channel.normalize(
        message(
            mentioned_user_ids=[" user-a ", "user-b", "user-a"],
            mentionedUserIds=["user-c"],
            item_list=[
                {
                    "type": 1,
                    "mentioned_user_ids": ["user-b", "user-d"],
                    "text_item": {
                        "text": "@display-name My reply",
                        "mentionedUserIds": ["user-e", " user-c "],
                    },
                    "ref_msg": {
                        "mentioned_user_ids": ["quoted-user"],
                        "message_item": {
                            "mentionedUserIds": ["quoted-user"],
                            "text_item": {
                                "text": "@quoted-user Quoted words",
                                "mentioned_user_ids": ["quoted-user"],
                            },
                        },
                    },
                },
                {
                    "type": 3,
                    "mentionedUserIds": ["user-f"],
                    "voice_item": {"text": "Voice text", "mentioned_user_ids": ["user-g"]},
                },
            ],
        ),
        "account-1",
    )

    assert normalized["text"] == "@display-name My reply"
    assert normalized["mentionedUserIds"] == [
        "user-a", "user-b", "user-c", "user-d", "user-e", "user-f", "user-g",
    ]
    assert "botMentioned" not in normalized


@pytest.mark.parametrize("values", [None, True, False, 12, "user-a,user-b", {"user-a": True}])
def test_normalize_ignores_malformed_mention_containers(channel, values):
    normalized = channel.normalize(message(mentioned_user_ids=values), "account-1")

    assert normalized["mentionedUserIds"] == []
    assert "botMentioned" not in normalized


def test_normalize_discards_malformed_mention_entries(channel):
    normalized = channel.normalize(
        message(
            mentioned_user_ids=[None, True, False, 12, {}, [], "", " \t ", " user-a ", "user-a"],
            mentionedUserIds=["user-b"],
        ),
        "account-1",
    )

    assert normalized["mentionedUserIds"] == ["user-a", "user-b"]


@pytest.mark.parametrize("field", ["mentioned_user_ids", "mentionedUserIds"])
def test_empty_structured_mentions_do_not_infer_bot_mention_from_text(channel, field):
    normalized = channel.normalize(
        message(
            **{field: []},
            item_list=[{"type": 1, "text_item": {"text": "@account-1 My reply"}}],
        ),
        "account-1",
    )

    assert normalized["mentionedUserIds"] == []
    assert "botMentioned" not in normalized
    assert not group_trigger_allows(normalized, {"trigger_mode": "mention"})


def test_quote_only_mentions_do_not_mark_the_reply_as_mentioned(channel):
    normalized = channel.normalize(
        message(
            item_list=[{
                "type": 1,
                "ref_msg": {
                    "title": "@account-1",
                    "bot_mentioned": True,
                    "mentioned_user_ids": ["account-1"],
                    "message_item": {
                        "mentionedUserIds": ["account-1"],
                        "text_item": {
                            "text": "@account-1 quoted text",
                            "mentioned_user_ids": ["account-1"],
                        },
                    },
                },
            }],
        ),
        "account-1",
    )

    assert normalized["text"] == ""
    assert normalized["quotedMessage"]["text"] == "@account-1 quoted text"
    assert normalized["mentionedUserIds"] == []
    assert "botMentioned" not in normalized
    assert not group_trigger_allows(normalized, {"trigger_mode": "mention"})
    assert group_trigger_allows(normalized, {"trigger_mode": "reply"})


@pytest.mark.parametrize("field", ["bot_mentioned", "botMentioned"])
@pytest.mark.parametrize("value", [True, False])
def test_normalize_preserves_only_explicit_boolean_bot_mentions(channel, field, value):
    normalized = channel.normalize(message(**{field: value}), "account-1")

    assert normalized["mentionedUserIds"] == []
    assert normalized["botMentioned"] is value
    assert group_trigger_allows(normalized, {"trigger_mode": "mention"}) is value


@pytest.mark.parametrize("value", ["true", "false", "account-1", 1, 0, [], {}, None])
def test_normalize_does_not_coerce_bot_mention_flags(channel, value):
    normalized = channel.normalize(message(bot_mentioned=value), "account-1")

    assert "botMentioned" not in normalized


def test_other_user_mentions_do_not_trigger_the_bot(channel):
    normalized = channel.normalize(
        message(group_id=" room-1 ", mentioned_user_ids=["other-user"]), "account-1",
    )

    assert normalized["groupId"] == "room-1"
    assert normalized["mentionedUserIds"] == ["other-user"]
    assert not group_trigger_allows(normalized, {"trigger_mode": "mention"})


@pytest.mark.parametrize("field", ["from_user_id", "sender_id", "senderId", "fromUserId"])
@pytest.mark.parametrize("source", ["reference", "item"])
def test_normalize_preserves_explicit_quote_author(channel, field, source):
    referenced_item = {"text_item": {"text": "Quoted body"}}
    reference = {"title": "Misleading display name", "message_item": referenced_item}
    identity_source = reference if source == "reference" else referenced_item
    identity_source[field] = " quoted-author "

    normalized = channel.normalize(
        message(item_list=[{"type": 1, "text_item": {"text": "My reply"}, "ref_msg": reference}]),
        "account-1",
    )

    assert normalized["senderId"] == "reply-sender"
    assert normalized["quotedMessage"] == {
        "text": "Quoted body",
        "senderId": "quoted-author",
        "messageId": "",
        "title": "Misleading display name",
    }


def test_normalize_prefers_quoted_item_author_and_server_id(channel):
    normalized = channel.normalize(
        message(item_list=[{
            "type": 1,
            "ref_msg": {
                "svr_id": " server-id ",
                "from_user_id": "reference-author",
                "message_item": {
                    "from_user_id": "item-author",
                    "sender_id": "other-item-author",
                    "msg_id": "item-id",
                    "message_id": "alternate-item-id",
                    "voice_item": {"text": "Quoted speech"},
                },
            },
        }]),
        "account-1",
    )

    assert normalized["quotedMessage"] == {
        "text": "Quoted speech",
        "senderId": "item-author",
        "messageId": "server-id",
        "title": "",
    }


def test_normalize_supports_quoted_item_message_id_fallback(channel):
    normalized = channel.normalize(
        message(item_list=[{
            "type": 1,
            "ref_msg": {
                "svr_id": " ",
                "message_item": {"msg_id": " ", "message_id": " alternate-item-id "},
            },
        }]),
        "account-1",
    )

    assert normalized["quotedMessage"]["messageId"] == "alternate-item-id"


def test_normalize_never_invents_a_quote_author_from_names_or_current_sender(channel):
    normalized = channel.normalize(
        message(item_list=[{
            "type": 1,
            "ref_msg": {
                "from_user_id": True,
                "sender_id": ["not-an-author"],
                "title": "Alice (reply-sender): @account-1",
                "display_name": "Alice",
                "message_item": {
                    "from_user_id": {},
                    "senderId": " ",
                    "text_item": {"text": "Alice: Quoted body"},
                },
            },
        }]),
        "account-1",
    )

    assert normalized["quotedMessage"]["senderId"] == ""
    assert normalized["mentionedUserIds"] == []
    assert "botMentioned" not in normalized


def test_normalize_does_not_borrow_author_or_mentions_from_later_reference(channel):
    normalized = channel.normalize(
        message(item_list=[
            {"type": 1, "ref_msg": {"svr_id": "first-id", "title": "First title"}},
            {
                "type": 1,
                "ref_msg": {
                    "from_user_id": "later-author",
                    "mentioned_user_ids": ["account-1"],
                    "message_item": {"text_item": {"text": "Later quote"}},
                },
            },
        ]),
        "account-1",
    )

    assert normalized["quotedMessage"] == {
        "text": "", "senderId": "", "messageId": "first-id", "title": "First title",
        "contentType": "unavailable",
    }
    assert normalized["mentionedUserIds"] == []
    assert "botMentioned" not in normalized


def test_normalize_is_not_affected_by_cached_or_untrusted_bot_identity(channel, monkeypatch):
    channel.account = {"accountId": "different-account", "userId": "login-user"}

    def unexpected_resolve():
        pytest.fail("normalize should not require account resolution")

    monkeypatch.setattr(channel, "resolve_account", unexpected_resolve)
    normalized = channel.normalize(
        message(
            bot_user_id="spoofed-bot",
            to_user_id="account-1",
            mentioned_user_ids=["different-account", "login-user", "spoofed-bot", "account-1"],
        ),
        "account-1",
    )

    assert normalized["accountId"] == "account-1"
    assert normalized["mentionedUserIds"] == [
        "different-account", "login-user", "spoofed-bot", "account-1",
    ]
    assert "botMentioned" not in normalized


def test_quote_only_message_keeps_context_and_deduplicates_without_persisting(channel):
    raw = message(
        context_token=" reply-context ",
        groupId=" room-1 ",
        botMentioned=True,
        item_list=[{
            "type": 1,
            "ref_msg": {"message_item": {"from_user_id": "quoted-author", "msg_id": "quoted-id"}},
        }],
    )
    seen_ids = set()

    normalized = channel.normalize(raw, "account-1", persist=False, seen_ids=seen_ids)

    assert normalized["text"] == ""
    assert normalized["contextToken"] == "reply-context"
    assert normalized["groupId"] == "room-1"
    assert normalized["botMentioned"] is True
    assert normalized["quotedMessage"]["senderId"] == "quoted-author"
    assert normalized["quotedMessage"]["messageId"] == "quoted-id"
    assert seen_ids == {"reply-message"}
    assert channel.runtime.read()["contextTokens"] == {}
    assert channel.normalize(raw, "account-1", persist=False, seen_ids=seen_ids) is None


@pytest.mark.parametrize("persist", [True, False])
def test_current_message_id_deduplicates_even_when_quote_and_mentions_change(channel, persist):
    seen_ids = None if persist else set()
    raw = message(
        mentioned_user_ids=["first-user"],
        item_list=[{
            "type": 1,
            "ref_msg": {"svr_id": "first-quote", "from_user_id": "first-author"},
        }],
    )
    changed = message(
        mentioned_user_ids=["second-user"],
        bot_mentioned=True,
        item_list=[{
            "type": 1,
            "ref_msg": {"svr_id": "second-quote", "from_user_id": "second-author"},
        }],
    )

    normalized = channel.normalize(raw, "account-1", persist=persist, seen_ids=seen_ids)

    assert normalized["messageId"] == "reply-message"
    assert channel.normalize(changed, "account-1", persist=persist, seen_ids=seen_ids) is None
    assert channel.runtime.read()["seen"] == (["reply-message"] if persist else [])


def test_attachment_retry_recovers_reply_context(monkeypatch, channel):
    attachment = {"kind": "image", "fileName": "reply.png", "mediaRef": {"fileKey": "file-key"}}
    message = {
        "accountId": "account-1",
        "senderId": "reply-sender",
        "contextToken": "reply-context",
        "messageId": "reply-with-attachment",
        "text": "Reply text",
        "receivedAt": "2026-12-14T00:00:00+00:00",
        "groupId": "group-1",
        "quotedMessage": {
            "text": "Quoted text",
            "senderId": "quoted-sender",
            "messageId": "quoted-message",
            "title": "Quoted title",
        },
        "mentionedUserIds": ["mentioned-user"],
        "botMentioned": True,
        "botUserId": "bot-user",
        "attachments": [attachment],
        "attachmentFailures": [{"kind": "image", "sourceFileName": "reply.png", "reason": "temporary"}],
    }

    channel._queue_attachment_retry(message)

    def make_due(state):
        state["jobs"][0]["nextAttemptAt"] = 0

    channel.attachment_retries.update(make_due)
    monkeypatch.setattr(
        channel.attachments,
        "persist_all",
        lambda pending, message_id, received_at: {
            "saved": [{"kind": "image", "fileName": "reply.png", "messageId": message_id}],
            "failed": [],
        },
    )

    recovered = channel.process_attachment_retries(limit=1)

    assert recovered == [{
        "accountId": "account-1",
        "senderId": "reply-sender",
        "contextToken": "reply-context",
        "messageId": "reply-with-attachment",
        "text": "Reply text",
        "receivedAt": "2026-12-14T00:00:00+00:00",
        "groupId": "group-1",
        "quotedMessage": message["quotedMessage"],
        "mentionedUserIds": ["mentioned-user"],
        "botMentioned": True,
        "botUserId": "bot-user",
        "savedAttachments": [{"kind": "image", "fileName": "reply.png", "messageId": "reply-with-attachment"}],
        "attachmentFailures": [],
    }]

    stored_message = channel.attachment_retries.read()["jobs"][0]["message"]
    assert stored_message["quotedMessage"] == message["quotedMessage"]
    assert "attachments" not in stored_message

    omitted_message = dict(message)
    omitted_message["messageId"] = "reply-without-optional-context"
    for key in ("groupId", "quotedMessage", "mentionedUserIds", "botMentioned", "botUserId"):
        omitted_message.pop(key)
    channel._queue_attachment_retry(omitted_message)
    omitted_stored_message = next(
        job["message"]
        for job in channel.attachment_retries.read()["jobs"]
        if job["id"] == "attachment:account-1:reply-without-optional-context"
    )
    assert all(
        key not in omitted_stored_message
        for key in ("groupId", "quotedMessage", "mentionedUserIds", "botMentioned", "botUserId")
    )
