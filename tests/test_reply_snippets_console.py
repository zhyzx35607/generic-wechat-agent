from __future__ import annotations

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def test_reply_snippets_manage_insert_edit_send_and_refresh(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    config = Config(
        state_dir=state_dir,
        wechat_app_id="test-app-id",
        wechat_app_secret="test-app-secret",
    )
    app = create_app(config=config, runtime=PersonalRuntime(state_dir), access_token="")

    class FakeResponse:
        status_code = 200

        def __init__(self, result):
            self.result = result

        def json(self):
            return self.result

    sent_payloads = []
    monkeypatch.setattr(
        "G4W.wechat.official_account.requests.get",
        lambda *args, **kwargs: FakeResponse({"access_token": "test-token", "expires_in": 7200}),
    )
    monkeypatch.setattr(
        "G4W.wechat.official_account.requests.post",
        lambda *args, **kwargs: (
            sent_payloads.append(kwargs["json"])
            or FakeResponse({"errcode": 0, "errmsg": "ok", "msgid": "wx-snippet-reply"})
        ),
    )

    with TestClient(app) as client:
        page = client.get("/reply-snippets")
        management_script = client.get("/assets/reply-snippets.js")
        conversation_page = client.get("/")
        conversation_script = client.get("/assets/console.js")
        assert page.status_code == management_script.status_code == 200
        assert conversation_page.status_code == conversation_script.status_code == 200
        assert 'id="snippet-form"' in page.text
        assert 'id="category-name" maxlength="40"' in page.text
        assert 'href="/reply-snippets"' in conversation_page.text
        assert 'id="service-inbox-panel"' in conversation_page.text
        assert 'id = "service-inbox-reply-search"' in conversation_script.text
        assert 'input.setRangeText(content, start, end, "end")' in conversation_script.text
        assert "getSnippetPlaceholders" in conversation_script.text
        assert "fillSnippetTemplate(snippet.content, values)" in conversation_script.text
        assert "fill.disabled = missing.length > 0" in conversation_script.text
        assert "if (missing.length) return" in conversation_script.text
        assert "填入草稿" in conversation_script.text
        assert 'id="placeholder-preview"' in page.text
        assert "{{称呼}}" in page.text
        assert "/api/reply-snippets/preview" in management_script.text
        assert "2048 个 UTF-8 字节" in management_script.text
        assert "2048 个 UTF-8 字节" in conversation_script.text

        template = "您好，{{称呼}}，预约日期 {{日期}}。"
        partial_preview = client.post("/api/reply-snippets/preview", json={
            "content": template,
            "values": {"称呼": "林女士"},
        })
        assert partial_preview.status_code == 200
        assert partial_preview.json() == {
            "content": "您好，林女士，预约日期 {{日期}}。",
            "placeholders": ["称呼", "日期"],
            "missing": ["日期"],
            "ready": False,
        }
        complete_preview = client.post("/api/reply-snippets/preview", json={
            "content": template,
            "values": {"称呼": "林女士", "日期": "周五"},
        })
        assert complete_preview.status_code == 200
        assert complete_preview.json()["content"] == "您好，林女士，预约日期 周五。"
        assert complete_preview.json()["ready"] is True

        category_response = client.post(
            "/api/reply-snippets/categories", json={"name": "售前咨询"},
        )
        assert category_response.status_code == 201
        category_id = category_response.json()["category"]["id"]
        renamed_category = client.put(
            f"/api/reply-snippets/categories/{category_id}", json={"name": "售前服务"},
        )
        assert renamed_category.status_code == 200
        assert renamed_category.json()["category"]["name"] == "售前服务"

        created = client.post("/api/reply-snippets", json={
            "title": "节假日安排",
            "category_id": category_id,
            "content": "您好，{{称呼}}，我会在 {{日期}} 前告知您节假日安排。",
        })
        assert created.status_code == 201
        snippet_id = created.json()["snippet"]["id"]
        exact_limit = client.post("/api/reply-snippets", json={
            "title": "长度上限",
            "category_id": category_id,
            "content": "中" * 682 + "ab",
        })
        assert exact_limit.status_code == 201
        exact_limit_id = exact_limit.json()["snippet"]["id"]
        too_long = client.post("/api/reply-snippets", json={
            "title": "超出长度",
            "category_id": category_id,
            "content": "中" * 683,
        })
        assert too_long.status_code == 400
        updated = client.put(f"/api/reply-snippets/{snippet_id}", json={
            "title": "节假日安排说明",
            "category_id": category_id,
            "content": "您好，{{称呼}}，我会在 {{日期}} 前告知您节假日安排。",
        })
        assert updated.status_code == 200
        snippet_content = updated.json()["snippet"]["content"]
        assert [item["id"] for item in client.get(
            "/api/reply-snippets", params={"q": "售前服务"},
        ).json()["snippets"]] == [snippet_id, exact_limit_id]
        assert [item["id"] for item in client.get(
            "/api/reply-snippets", params={"q": "节假日"},
        ).json()["snippets"]] == [snippet_id]
        reordered = client.post("/api/reply-snippets/order", json={
            "snippet_ids": [exact_limit_id, snippet_id],
        })
        assert reordered.status_code == 200
        assert [item["id"] for item in reordered.json()["snippets"]] == [exact_limit_id, snippet_id]
        assert client.post("/api/reply-snippets/order", json={
            "snippet_ids": [snippet_id],
        }).status_code == 400

        # A refreshed app reads the saved library from the same configured state directory.
        app = create_app(config=config, runtime=PersonalRuntime(state_dir), access_token="")
        first_conversation = app.state.service_inbox.request_handoff(
            "openid-snippet-customer", "请问节假日安排？", "snippet-customer-message",
            platform="gh-demo-account",
        )
        second_conversation = app.state.service_inbox.request_handoff(
            "openid-second-snippet-customer", "也请告知我节假日安排。", "second-snippet-customer-message",
            platform="gh-demo-account",
        )
        with TestClient(app) as refreshed_client:
            library = refreshed_client.get("/api/reply-snippets").json()
            assert library["categories"][0]["name"] == "售前服务"
            assert [item["id"] for item in library["snippets"]] == [exact_limit_id, snippet_id]
            assert next(item for item in library["snippets"] if item["id"] == snippet_id)["content"] == snippet_content
            assert refreshed_client.get("/reply-snippets").status_code == 200
            for conversation in (first_conversation, second_conversation):
                claimed = refreshed_client.post(
                    f"/api/service-inbox/{conversation['id']}/claim", json={},
                )
                assert claimed.status_code == 200

            first_fill = refreshed_client.post("/api/reply-snippets/preview", json={
                "content": snippet_content,
                "values": {"称呼": "林女士", "日期": "周五"},
            }).json()
            second_fill = refreshed_client.post("/api/reply-snippets/preview", json={
                "content": snippet_content,
                "values": {"称呼": "陈先生", "日期": "下周一"},
            }).json()
            assert first_fill["ready"] and second_fill["ready"]
            first_draft = first_fill["content"] + " 我已为您备注。"
            second_draft = second_fill["content"] + " 我会单独跟进。"

            # Filling and editing saves separate unsent drafts; neither action sends a message.
            assert refreshed_client.put(
                f"/api/service-inbox/{first_conversation['id']}/draft",
                json={"text": first_draft},
            ).json()["draft"]["text"] == first_draft
            assert refreshed_client.put(
                f"/api/service-inbox/{second_conversation['id']}/draft",
                json={"text": second_draft},
            ).json()["draft"]["text"] == second_draft
            assert sent_payloads == []
            assert refreshed_client.get(
                f"/api/service-inbox/{first_conversation['id']}/draft",
            ).json()["draft"]["text"] == first_draft
            assert refreshed_client.get(
                f"/api/service-inbox/{second_conversation['id']}/draft",
            ).json()["draft"]["text"] == second_draft

            for conversation, draft in (
                (first_conversation, first_draft),
                (second_conversation, second_draft),
            ):
                sent = refreshed_client.post(
                    f"/api/service-inbox/{conversation['id']}/reply", json={"text": draft},
                )
                assert sent.status_code == 200
                assert sent.json()["sent"] is True
                history = refreshed_client.get(f"/api/service-inbox/{conversation['id']}")
                messages = history.json()["conversation"]["messages"]
                assert messages[-1]["text"] == draft
                assert messages[-1]["delivery_status"] == "sent"
            assert [payload["touser"] for payload in sent_payloads] == [
                "openid-snippet-customer", "openid-second-snippet-customer",
            ]
            assert [payload["text"]["content"] for payload in sent_payloads] == [
                first_draft, second_draft,
            ]

            assert refreshed_client.delete(f"/api/reply-snippets/{snippet_id}").status_code == 204
            assert refreshed_client.delete(f"/api/reply-snippets/{exact_limit_id}").status_code == 204
            assert refreshed_client.delete(
                f"/api/reply-snippets/categories/{category_id}",
            ).status_code == 204
            assert refreshed_client.get("/api/reply-snippets").json() == {
                "categories": [], "snippets": [],
            }
