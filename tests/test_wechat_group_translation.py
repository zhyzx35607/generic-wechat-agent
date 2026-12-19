import json
from pathlib import Path
from types import SimpleNamespace

from G4W.agents.controller import G4WController
from G4W.wechat.commands import CommandRouter, help_text


class CapturingController:
    def __init__(self):
        self.calls = []

    def translate_text(self, sender_id, target_language, source_text, binding=None):
        self.calls.append((sender_id, target_language, source_text, binding))
        return "译文"


def make_router():
    controller = CapturingController()
    service = SimpleNamespace(
        controller=controller,
        conversations=SimpleNamespace(binding_key=lambda *_args: "binding-a"),
    )
    return CommandRouter(service), controller


def test_translation_command_defaults_to_chinese_for_private_and_group_messages():
    quote_text = "quoted text"
    for group_id in ("", "group-a"):
        router, controller = make_router()
        binding = {
            "accountId": "account-a",
            "senderId": "sender-a",
            "groupId": group_id,
            "quotedMessage": {"text": quote_text},
        }

        assert router.execute(binding, "/翻译") == "译文"
        assert controller.calls == [
            ("sender-a", "中文", quote_text, binding),
        ]


def test_translation_command_uses_explicit_language_and_preserves_quote_text():
    router, controller = make_router()
    quote_text = "  Please translate this.\nhttps://example.com/path?q=hello\n\nKeep this line.  "
    binding = {
        "accountId": "account-a",
        "senderId": "sender-a",
        "groupId": "group-a",
        "quotedMessage": {
            "text": quote_text,
            "title": "不能作为原文的摘要",
            "summary": "也不能使用此摘要",
        },
    }

    assert router.execute(binding, "/翻译 法语") == "译文"
    assert controller.calls == [("sender-a", "法语", quote_text, binding)]


def test_translation_without_quote_gives_actionable_instructions():
    router, controller = make_router()
    binding = {"accountId": "account-a", "senderId": "sender-a", "groupId": "group-a"}

    reply = router.execute(binding, "/翻译 英文")

    assert "引用一条文字消息" in reply
    assert "/翻译（默认中文）" in reply
    assert "/翻译 <目标语言>" in reply
    assert controller.calls == []


def test_translation_without_readable_quote_does_not_use_summary():
    router, controller = make_router()
    binding = {
        "accountId": "account-a",
        "senderId": "sender-a",
        "groupId": "group-a",
        "quotedMessage": {"text": "", "title": "不可读取的摘要"},
    }

    reply = router.execute(binding, "/翻译 中文")

    assert "引用一条文字消息" in reply
    assert controller.calls == []


def test_translation_helper_uses_selected_model_without_conductor_session(monkeypatch):
    controller = object.__new__(G4WController)
    controller.config = SimpleNamespace(conductor_model="configured-model", model_no=2)
    controller._binding_for_sender = lambda sender_id: {"conductorModel": "sender-model"}
    controller.session = lambda sender_id: (_ for _ in ()).throw(AssertionError("must not load a session"))
    binding = {"senderId": "sender-a", "groupId": "group-a", "conductorModel": "incoming-model"}

    def run(command, **kwargs):
        request_index = command.index("--request") + 1
        result_index = command.index("--result") + 1
        request = json.loads(Path(command[request_index]).read_text(encoding="utf-8"))
        assert request == {
            "modelName": "sender-model",
            "modelNo": 2,
            "targetLanguage": "中文",
            "sourceText": "待翻译文本",
        }
        assert kwargs["cwd"] == str(Path(command[request_index]).parent)
        Path(command[result_index]).write_text(json.dumps({"text": "译文"}), encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("G4W.agents.controller.subprocess.run", run)

    assert controller.translate_text("sender-a", "中文", "待翻译文本", binding=binding) == "🌐 中文译文：\n译文"


def test_translation_command_explains_non_text_quote():
    router, controller = make_router()
    binding = {
        "accountId": "account-a",
        "senderId": "sender-a",
        "groupId": "group-a",
        "quotedMessage": {"text": "", "contentType": "non_text"},
    }

    reply = router.execute(binding, "/翻译 中文")

    assert "不是文字消息" in reply
    assert "/翻译 <目标语言>" in reply
    assert controller.calls == []


def test_translation_command_is_listed_in_help():
    message = help_text()

    assert "/翻译 [目标语言]" in message
    assert "/翻译（默认中文）" in message
    assert "/翻译 <目标语言>" in message
    assert "当前仅支持引用一条文字消息" in message
    assert "/翻译 <目标语言> [原文] 已停用" in message
