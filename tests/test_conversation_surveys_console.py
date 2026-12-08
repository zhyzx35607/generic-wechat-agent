from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def test_survey_console_route_loads_its_editor_results_and_export_assets(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir), access_token="")

    with TestClient(app) as client:
        page = client.get("/surveys")
        assert page.status_code == 200
        assert 'lang="zh-CN"' in page.text
        assert 'id="survey-form"' in page.text
        assert 'id="publish-survey"' in page.text
        assert 'id="question-results"' in page.text
        assert 'id="answer-list"' in page.text
        assert 'id="export-csv"' in page.text

        stylesheet = client.get("/assets/surveys.css")
        script = client.get("/assets/surveys.js")
        assert stylesheet.status_code == script.status_code == 200
        assert "编辑与发布" in page.text
        assert "/api/conversation-surveys" in script.text
        assert 'method: id ? "PUT" : "POST"' in script.text
        assert '"/publish"' in script.text
        assert '"/results"' in script.text
        assert '"/export.csv"' in script.text
