from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def test_console_exposes_operator_scoped_conversation_drafts(tmp_path):
    state_dir = tmp_path / "state"
    config = Config(state_dir=state_dir)
    app = create_app(config=config, runtime=PersonalRuntime(state_dir), access_token="")

    with TestClient(app) as client:
        page = client.get("/")
        script = client.get("/assets/console.js")

    assert page.status_code == script.status_code == 200
    assets = page.text + script.text
    for control_id in (
        "service-inbox-operator",
        "service-inbox-has-draft-filter",
        "service-inbox-draft-list",
        "service-inbox-draft-status",
        "service-inbox-draft-clear",
        "service-inbox-reply-input",
    ):
        assert control_id in assets
    assert "有草稿" in assets
    assert "清除草稿" in assets
    assert "selectionStart" in script.text
    assert "selectionEnd" in script.text

    def assert_operator_near_request(marker):
        position = script.text.find(marker)
        assert position >= 0
        request_context = script.text[max(0, position - 200):position + 900]
        assert "operator" in request_context

    assert_operator_near_request("/api/conversation-drafts")
    assert_operator_near_request("/draft")
    assert_operator_near_request("/reply")
