from G4W.agents.controller import ConductorSession, G4WController


class CapturingSession:
    def __init__(self):
        self.args = None
        self.kwargs = None

    def run(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        return "ok"


class CapturingConversations:
    def __init__(self):
        self.appended = []

    def append(self, *args, **kwargs):
        self.appended.append((args, kwargs))


def make_controller():
    controller = object.__new__(G4WController)
    controller.conversations = CapturingConversations()
    session = CapturingSession()
    controller.session = lambda sender_id: session
    return controller, session


def test_readable_quote_is_event_context_not_authored_text():
    controller, session = make_controller()

    controller.handle_events(
        {"bindingKey": "binding-1", "senderId": "sender-1"},
        [{
            "type": "wechat.user_message",
            "payload": {
                "messageId": "message-1",
                "text": "My reply",
                "quotedMessage": {"text": "Original words", "senderId": "quoted-sender"},
            },
        }],
    )

    assert session.args[0] == "My reply"
    assert session.kwargs["user_message"] is True
    assert "Original words" not in session.args[0]
    assert '"text": "Original words"' in session.kwargs["event_context"]
    assert '"senderId": "quoted-sender"' in session.kwargs["event_context"]
    assert controller.conversations.appended[0][0][2] == "My reply"


def test_quote_only_message_starts_user_turn_without_transcribing_quote():
    controller, session = make_controller()

    controller.handle_events(
        {"bindingKey": "binding-1", "senderId": "sender-1"},
        [{
            "type": "wechat.user_message",
            "payload": {
                "messageId": "message-1",
                "text": "",
                "quotedMessage": {"text": "Original words", "senderId": "quoted-sender"},
            },
        }],
    )

    assert session.kwargs["user_message"] is True
    assert session.args[0] == "用户发送了一条仅包含引用内容的微信消息。"
    assert "Original words" in session.kwargs["event_context"]
    assert controller.conversations.appended == []


def test_multiple_quotes_remain_separate_from_the_ordered_message_batch():
    controller, session = make_controller()

    controller.handle_events(
        {"bindingKey": "binding-1", "senderId": "sender-1"},
        [
            {
                "type": "wechat.user_message",
                "payload": {
                    "text": "First reply",
                    "quotedMessage": {"text": "First quote", "senderId": "first-sender"},
                },
            },
            {
                "type": "wechat.user_message",
                "payload": {
                    "text": "Second reply",
                    "quotedMessage": {"text": "Second quote", "senderId": "second-sender"},
                },
            },
        ],
    )

    assert "First reply" in session.args[0]
    assert "Second reply" in session.args[0]
    assert "First quote" not in session.args[0]
    assert "Second quote" not in session.args[0]
    event_context = session.kwargs["event_context"]
    assert event_context.index("First quote") < event_context.index("Second quote")


def test_busy_intervention_prompt_labels_quote_separately():
    prompt = ConductorSession._intervention_prompt({
        "payload": {
            "text": "Reply body",
            "quotedMessage": {"text": "Original quote", "senderId": "quoted-sender"},
        },
    })

    assert prompt.index("Reply body") < prompt.index("当前消息引用的内容")
    assert prompt.index("当前消息引用的内容") < prompt.index("Original quote")
    assert "引用消息发送者：quoted-sender" in prompt

