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


def test_translation_command_is_group_only():
    router, controller = make_router()

    reply = router.execute(
        {"accountId": "account-a", "senderId": "sender-a", "groupId": ""},
        "/翻译 英文 hello",
    )

    assert "仅群聊可用" in reply
    assert controller.calls == []


def test_explicit_translation_source_takes_precedence_over_quote():
    router, controller = make_router()
    binding = {
        "accountId": "account-a",
        "senderId": "sender-a",
        "groupId": "group-a",
        "quotedMessage": {"text": "引用原文"},
    }

    assert router.execute(binding, "/翻译 英文 明确提供的原文") == "译文"
    assert controller.calls == [
        ("sender-a", "英文", "明确提供的原文", binding),
    ]


def test_translation_command_uses_only_readable_quote_text():
    router, controller = make_router()
    binding = {
        "accountId": "account-a",
        "senderId": "sender-a",
        "groupId": "group-a",
        "quotedMessage": {"text": "  引用正文  ", "title": "不能作为原文的摘要"},
    }

    assert router.execute(binding, "/翻译 中文") == "译文"
    assert controller.calls[0][1:3] == ("中文", "引用正文")


def test_translation_without_explicit_or_readable_quote_asks_for_source():
    router, controller = make_router()
    binding = {
        "accountId": "account-a",
        "senderId": "sender-a",
        "groupId": "group-a",
        "quotedMessage": {"text": "", "title": "不可读取的摘要"},
    }

    reply = router.execute(binding, "/翻译 中文")

    assert "复制粘贴原文" in reply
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
    assert controller.calls == []


def test_translation_command_is_listed_in_help():
    assert "/翻译 <目标语言> [原文]" in help_text()
