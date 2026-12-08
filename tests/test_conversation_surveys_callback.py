from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def _wechat_xml(text: str, sender: str, message_id: str) -> bytes:
    root = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_demo_account"),
        ("FromUserName", sender),
        ("CreateTime", str(int(time.time()))),
        ("MsgType", "text"),
        ("Content", text),
        ("MsgId", message_id),
    ):
        ET.SubElement(root, name).text = value
    return ET.tostring(root, encoding="utf-8")


def _send(client: TestClient, sender: str, text: str, message_id: str) -> str:
    response = client.post(
        "/wechat/callback",
        content=_wechat_xml(text, sender, message_id),
        headers={"Content-Type": "text/xml; charset=utf-8"},
    )
    assert response.status_code == 200
    if response.text == "success":
        return response.text
    return ET.fromstring(response.content).findtext("Content", default="")


def test_published_survey_runs_through_wechat_and_yields_results_without_stealing_handoff(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
    question_data = {
        "title": "服务满意度",
        "keyword": "服务满意度",
        "questions": [
            {"type": "choice", "prompt": "整体体验如何？", "options": ["满意", "一般", "不满意"]},
            {"type": "text", "prompt": "请简单说说原因。"},
            {"type": "choice", "prompt": "您愿意推荐给朋友吗？", "options": ["愿意", "不确定", "不愿意"]},
        ],
    }

    with TestClient(app) as client:
        now = datetime.now(timezone.utc)
        resource = client.post("/api/resources", json={
            "name": "问卷答题资料",
            "description": "",
            "keyword": "资料问卷答案",
            "download_url": "https://example.com/guide.pdf",
        })
        assert resource.status_code == 201
        coupon = client.post("/api/coupons", json={
            "name": "问卷答题优惠券",
            "keyword": "优惠券问卷答案",
            "valid_from": (now - timedelta(minutes=1)).isoformat(),
            "valid_until": (now + timedelta(hours=1)).isoformat(),
            "instructions": "",
        })
        assert coupon.status_code == 201
        created = client.post("/api/conversation-surveys", json=question_data)
        assert created.status_code == 201
        survey_id = created.json()["id"]
        assert client.post(f"/api/conversation-surveys/{survey_id}/publish").status_code == 200
        unchanged = client.put(f"/api/conversation-surveys/{survey_id}", json=question_data).json()
        assert unchanged["has_unpublished_changes"] is False
        assert unchanged["version_count"] == 1

        assert "整体体验如何？" in _send(client, "openid-one", "服务满意度", "one-start")
        first_answer_reply = _send(client, "openid-one", "1", "one-answer-1")
        assert "请简单说说原因。" in first_answer_reply
        assert _send(client, "openid-one", "1", "one-answer-1") == first_answer_reply
        in_progress = client.get(f"/api/conversation-surveys/{survey_id}/results").json()
        first_response = in_progress["responses"][0]
        assert first_response["answers"][0]["answer"] == "满意"
        assert first_response["answers"][1]["answer"] == ""
        assert "目前没有预约记录" in _send(client, "openid-one", "我的预约", "one-booking-command")
        assert "暂停答题" in _send(client, "openid-one", "退出", "one-exit")
        assert "请简单说说原因。" in _send(client, "openid-one", "继续", "one-resume")
        assert "愿意推荐给朋友吗？" in _send(client, "openid-one", "资料问卷答案", "one-answer-2")
        final_answer_reply = _send(client, "openid-one", "1", "one-answer-3")
        assert "完成" in final_answer_reply
        assert _send(client, "openid-one", "1", "one-answer-3") == final_answer_reply

        assert "整体体验如何？" in _send(client, "openid-two", "服务满意度", "two-start")
        assert "请简单说说原因。" in _send(client, "openid-two", "3", "two-answer-1")
        assert "愿意推荐给朋友吗？" in _send(client, "openid-two", "优惠券问卷答案", "two-answer-2")
        assert "完成" in _send(client, "openid-two", "3", "two-answer-3")

        updated = {
            **question_data,
            "questions": [
                {"type": "choice", "prompt": "本次服务解决了您的问题吗？", "options": ["已解决", "部分解决", "未解决"]},
                {"type": "text", "prompt": "还有什么需要改进？"},
                {"type": "choice", "prompt": "是否会再次选择我们？", "options": ["会", "不确定", "不会"]},
            ],
        }
        assert client.put(f"/api/conversation-surveys/{survey_id}", json=updated).status_code == 200
        assert client.post(f"/api/conversation-surveys/{survey_id}/publish").status_code == 200

        assert "本次服务解决了您的问题吗？" in _send(client, "openid-three", "服务满意度", "three-start")
        assert "已为您转交人工客服" in _send(client, "openid-three", "人工客服", "three-handoff")
        assert "已收到您的补充消息" in _send(client, "openid-three", "1", "three-follow-up")
        inbox = client.get("/api/service-inbox?status=pending").json()["conversations"]
        handoff = next(row for row in inbox if row["follower_id"] == "openid-three")
        assert any(message["text"] == "1" for message in handoff["messages"])
        claimed = client.post(
            f"/api/service-inbox/{handoff['id']}/claim", json={"operator": "值班客服"},
        )
        assert claimed.json()["conversation"]["status"] == "active"
        assert _send(client, "openid-three", "2", "three-active-follow-up") == "success"
        active = client.get(f"/api/service-inbox/{handoff['id']}").json()["conversation"]
        assert any(message["text"] == "2" for message in active["messages"])

        result = client.get(f"/api/conversation-surveys/{survey_id}/results").json()
        assert result["participants"] == 3
        assert result["completed"] == 2
        assert {response["version"] for response in result["responses"]} == {1, 2}
        completed = [response for response in result["responses"] if response["status"] == "completed"]
        assert len(completed) == 2
        active_response = next(response for response in result["responses"] if response["status"] == "active")
        assert all(not answer["answer"] for answer in active_response["answers"])
        assert all(answer["prompt"] in {"整体体验如何？", "请简单说说原因。", "您愿意推荐给朋友吗？"}
                   for response in completed if response["version"] == 1 for answer in response["answers"])
        version_one_questions = [question for question in result["questions"] if question["version"] == 1]
        assert version_one_questions[0]["options"][0]["count"] == 1
        assert version_one_questions[0]["options"][2]["count"] == 1
        assert {
            answer["answer"]
            for question in version_one_questions
            for answer in question["text_answers"]
        } == {"资料问卷答案", "优惠券问卷答案"}
        csv_response = client.get(f"/api/conversation-surveys/{survey_id}/export.csv")
        assert csv_response.status_code == 200
        assert "资料问卷答案" in csv_response.text and "优惠券问卷答案" in csv_response.text
        assert "openid-one" not in csv_response.text and "openid-two" not in csv_response.text
        assert client.get("/api/resources").json()["resources"][0]["claim_count"] == 0
        assert client.get("/api/coupons").json()["claimed_count"] == 0
        assert result["questions"][0]["options"][0]["count"] == 1
        assert all(
            any(answer["answer"] in {"资料问卷答案", "优惠券问卷答案"} for answer in response["answers"])
            for response in completed
        )
def test_in_progress_response_keeps_the_version_that_was_opened(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
    first_version = {
        "title": "门店体验",
        "keyword": "门店体验",
        "questions": [
            {"type": "choice", "prompt": "服务如何？", "options": ["很好", "一般"]},
            {"type": "text", "prompt": "请补充意见。"},
        ],
    }

    with TestClient(app) as client:
        survey_id = client.post("/api/conversation-surveys", json=first_version).json()["id"]
        assert client.post(f"/api/conversation-surveys/{survey_id}/publish").status_code == 200
        assert "服务如何？" in _send(client, "openid-versioned", "门店体验", "start-v1")

        second_version = {
            **first_version,
            "questions": [
                {"type": "choice", "prompt": "新版服务如何？", "options": ["满意", "不满意"]},
                {"type": "text", "prompt": "新版改进意见。"},
            ],
        }
        assert client.put(f"/api/conversation-surveys/{survey_id}", json=second_version).status_code == 200
        assert client.post(f"/api/conversation-surveys/{survey_id}/publish").status_code == 200

        assert "请补充意见。" in _send(client, "openid-versioned", "1", "answer-v1-1")
        assert "感谢完成问卷" in _send(client, "openid-versioned", "环境很整洁", "answer-v1-2")
        results = client.get(f"/api/conversation-surveys/{survey_id}/results").json()
        response = results["responses"][0]
        assert response["version"] == 1
        assert [answer["prompt"] for answer in response["answers"]] == ["服务如何？", "请补充意见。"]
        assert response["answers"][1]["answer"] == "环境很整洁"


def test_paused_answer_resumes_after_app_restart(tmp_path):
    state_dir = tmp_path / "state"
    config = Config(state_dir=state_dir)
    first_app = create_app(config=config, runtime=PersonalRuntime(state_dir))
    definition = {
        "title": "体验回访问卷",
        "keyword": "继续答题测试",
        "questions": [
            {"type": "choice", "prompt": "体验如何？", "options": ["好", "一般"]},
            {"type": "text", "prompt": "还有什么建议？"},
        ],
    }

    with TestClient(first_app) as client:
        survey_id = client.post("/api/conversation-surveys", json=definition).json()["id"]
        assert client.post(f"/api/conversation-surveys/{survey_id}/publish").status_code == 200
        assert "体验如何？" in _send(client, "openid-resume", "体验回访问卷", "resume-start")
        assert "还有什么建议？" in _send(client, "openid-resume", "1", "resume-choice")
        assert "暂停答题" in _send(client, "openid-resume", "退出", "resume-exit")

    restarted = create_app(config=config, runtime=PersonalRuntime(state_dir))
    with TestClient(restarted) as client:
        assert "目前没有预约记录" in _send(client, "openid-resume", "我的预约", "resume-booking-command")
        assert "还有什么建议？" in _send(client, "openid-resume", "继续", "resume-continue")
        assert "感谢完成问卷" in _send(client, "openid-resume", "=2+2", "resume-text")
        results = client.get(f"/api/conversation-surveys/{survey_id}/results").json()
        assert (results["participants"], results["completed"]) == (1, 1)
        assert results["responses"][0]["answers"][1]["answer"] == "=2+2"
        exported = client.get(f"/api/conversation-surveys/{survey_id}/export.csv")
        assert exported.status_code == 200
        assert "'=2+2" in exported.text


def test_appointment_entry_keeps_priority_during_active_survey(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
    definition = {
        "title": "服务体验优先测试",
        "keyword": "服务体验优先测试",
        "questions": [{"type": "choice", "prompt": "体验如何？", "options": ["好", "一般"]}],
    }

    with TestClient(app) as client:
        survey_id = client.post("/api/conversation-surveys", json=definition).json()["id"]
        assert client.post(f"/api/conversation-surveys/{survey_id}/publish").status_code == 200
        assert "体验如何？" in _send(client, "openid-appointment-priority", "服务体验优先测试", "priority-start")

        assert _send(client, "openid-appointment-priority", "预约", "priority-appointment") == (
            "目前还没有可预约的服务，请稍后再试。"
        )
        result = client.get(f"/api/conversation-surveys/{survey_id}/results").json()
        assert (result["participants"], result["completed"]) == (1, 0)
        assert result["responses"][0]["answers"][0]["answer"] == ""


def test_service_menu_navigation_has_priority_and_survey_start_clears_old_menu_state(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
    definition = {
        "title": "服务体验问卷",
        "keyword": "服务体验问卷测试",
        "questions": [
            {"type": "choice", "prompt": "整体体验如何？", "options": ["满意", "一般"]},
            {"type": "text", "prompt": "还有什么建议？"},
        ],
    }
    menu = {
        "title": "访客帮助",
        "entry_keywords": ["访客帮助"],
        "welcome": "请选择帮助项目。",
        "nodes": [{"number": "1", "label": "查看规则", "answer": "服务菜单规则说明。"}],
    }

    with TestClient(app) as client:
        survey_id = client.post("/api/conversation-surveys", json=definition).json()["id"]
        assert client.post(f"/api/conversation-surveys/{survey_id}/publish").status_code == 200
        assert client.put("/api/service-menu", json=menu).status_code == 200

        assert "整体体验如何？" in _send(client, "openid-menu-priority", "服务体验问卷测试", "menu-survey-start")
        assert "请选择帮助项目" in _send(client, "openid-menu-priority", "访客帮助", "menu-open-during-survey")
        assert "服务菜单规则说明" in _send(client, "openid-menu-priority", "1", "menu-choice-during-survey")
        assert "已退出帮助菜单" in _send(client, "openid-menu-priority", "0", "menu-exit-during-survey")
        assert "还有什么建议？" in _send(client, "openid-menu-priority", "2", "survey-choice-after-menu")

        assert "请选择帮助项目" in _send(client, "openid-stale-menu", "访客帮助", "stale-menu-open")
        assert "整体体验如何？" in _send(client, "openid-stale-menu", "服务体验问卷测试", "stale-survey-start")
        assert "还有什么建议？" in _send(client, "openid-stale-menu", "1", "stale-survey-answer")
