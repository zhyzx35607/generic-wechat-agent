from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def test_keyword_reply_console_serves_rule_editor_and_preview_assets(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))

    with TestClient(app) as client:
        page = client.get("/keyword-replies")
        script = client.get("/assets/keyword-replies.js")
        stylesheet = client.get("/assets/keyword-replies.css")

        assert page.status_code == script.status_code == stylesheet.status_code == 200
        assert 'lang="zh-CN"' in page.text
        assert 'id="rule-form"' in page.text
        assert 'id="match-mode"' in page.text
        assert 'id="preview-form"' in page.text
        assert 'id="delete-rule"' in page.text
        assert '"/api/keyword-replies/preview"' in script.text
        assert 'method: selectedId ? "PATCH" : "POST"' in script.text
