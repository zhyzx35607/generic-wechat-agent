from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def test_console_exposes_todo_extraction_and_source_context_actions(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))

    with TestClient(app) as client:
        page = client.get("/")
        script = client.get("/assets/console.js")
        styles = client.get("/assets/console.css")

    assert page.status_code == script.status_code == styles.status_code == 200
    assert 'todos.className = "service-inbox-todos"' in script.text
    assert 'extractTodos.textContent = "提取待办"' in script.text

    extraction_start = script.text.index('extractTodos.addEventListener("click"')
    extraction_end = script.text.index("todos.append(todosHeading", extraction_start)
    extraction_action = script.text[extraction_start:extraction_end]
    assert '"/api/service-inbox/" + encodeURIComponent(conversationId) + "/todos"' in extraction_action
    assert "{method: \"POST\"}" in extraction_action
    assert 'Array.isArray(result?.items)' in extraction_action
    assert "renderServiceInboxTodoResults(currentTodos.querySelector(" in extraction_action

    results_start = script.text.index("const renderServiceInboxTodoResults =")
    results_end = script.text.index("const serviceInboxDraftUrl =", results_start)
    results = script.text[results_start:results_end]
    assert 'item?.source_text' in results
    assert 'contextToggle.textContent = "查看来源上下文"' in results
    assert '"/messages/" + encodeURIComponent(sourceMessageId) + "/context?" + query' in results
    assert "{method: \"GET\"}" in results
    assert 'contextToggle.addEventListener("click"' in results

    assert 'selectText.textContent = "加入跟进草稿"' in results
    assert 'followupDraftTextarea.setAttribute("aria-label", "跟进草稿，可编辑")' in results
    assert '"/todos/followup-draft"' in results
    assert 'body: JSON.stringify({source_message_ids: sourceMessageIds})' in results
    assert 'followupDraftState.draft = String(response?.draft || "")' in results
    assert 'navigator.clipboard.writeText(followupDraftTextarea.value)' in results
    assert ".service-inbox-todo-followup-draft" in styles.text
    assert ".service-inbox-todo-followup-text" in styles.text
