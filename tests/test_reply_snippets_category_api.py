from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def test_reply_snippets_api_filters_by_category_and_searches_category_name(tmp_path):
    state_dir = tmp_path / "state"
    app = create_app(
        config=Config(state_dir=state_dir),
        runtime=PersonalRuntime(state_dir),
        access_token="",
    )

    with TestClient(app) as client:
        category = client.post(
            "/api/reply-snippets/categories", json={"name": "预约服务"},
        ).json()["category"]
        first = client.post("/api/reply-snippets", json={
            "title": "预约确认",
            "category_id": category["id"],
            "content": "您好，{{称呼}}，预约成功。",
        }).json()["snippet"]
        client.post("/api/reply-snippets", json={
            "title": "退货说明",
            "category_id": None,
            "content": "请寄回商品。",
        })

        assert [row["id"] for row in client.get(
            "/api/reply-snippets", params={"category_id": category["id"]},
        ).json()["snippets"]] == [first["id"]]
        assert [row["id"] for row in client.get(
            "/api/reply-snippets", params={"q": "预约服务"},
        ).json()["snippets"]] == [first["id"]]
