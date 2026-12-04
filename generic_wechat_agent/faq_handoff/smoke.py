from __future__ import annotations

import argparse
import json
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


_WORKSPACE = Path(__file__).resolve().parents[2]
_DEFAULT_FIXTURE = _WORKSPACE / "examples" / "faq_handoff" / "webhook_fixture.json"


def _xml_message(sender: str, message_id: str, text: str) -> bytes:
    root = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_demo_account"),
        ("FromUserName", sender),
        ("CreateTime", "1700000000"),
        ("MsgType", "text"),
        ("Content", text),
        ("MsgId", message_id),
    ):
        ET.SubElement(root, name).text = value
    return ET.tostring(root, encoding="utf-8")


def run(fixture_path: Path = _DEFAULT_FIXTURE) -> None:
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    temporary_root = _WORKSPACE / ".tmp"
    temporary_root.mkdir(exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="faq-handoff-smoke-", dir=temporary_root) as directory:
            state_dir = Path(directory) / "state"
            config = Config(state_dir=state_dir)
            generated_questions = []

            def responder(text, _facts):
                generated_questions.append(text)
                return "Speculative answer"

            app = create_app(config=config, runtime=PersonalRuntime(state_dir, responder=responder))
            with TestClient(app) as client:
                for faq in fixture["faqs"]:
                    entry = client.post("/api/faq-handoff/faqs", json=faq)
                    assert entry.status_code == 201, entry.text
                    published = client.post(
                        f"/api/faq-handoff/faqs/{entry.json()['id']}/publish", json={},
                    )
                    assert published.json()["status"] == "published"

                headers = {"Content-Type": "text/xml; charset=utf-8"}
                replies = {}
                for message in fixture["messages"]:
                    response = client.post(
                        "/wechat/callback",
                        content=_xml_message(message["sender"], message["message_id"], message["text"]),
                        headers=headers,
                    )
                    assert response.status_code == 200
                    reply = ET.fromstring(response.content).findtext("Content", default="")
                    replies[message["expected"]] = reply

                assert "https://example.com/business-hours" in replies["faq"]
                assert "匹配置信度：高" in replies["faq"]
                assert "已为您转交人工客服" in replies["low_confidence"]
                assert "已为您转交人工客服" in replies["human_requested"]
                assert not generated_questions

                tickets = client.get("/api/faq-handoff/tickets").json()["tickets"]
                low_ticket = next(
                    ticket for ticket in tickets if ticket["reason"] == "low_confidence"
                )
                assignment = client.patch(
                    f"/api/faq-handoff/tickets/{low_ticket['id']}",
                    json={"assigned_to": "Smoke operator"},
                )
                assert assignment.json()["status"] == "assigned"
                note = client.post(
                    f"/api/faq-handoff/tickets/{low_ticket['id']}/notes",
                    json={"text": "Review the parking directions."},
                )
                assert note.json()["notes"]
                generated = client.post(
                    f"/api/faq-handoff/tickets/{low_ticket['id']}/response", json={},
                )
                assert generated.json()["response"]
                inbox = client.get("/api/faq-handoff/tickets").json()["tickets"]
                assert any(ticket["id"] == low_ticket["id"] for ticket in inbox)
                print("FAQ answer, low-confidence handoff, human request, assignment, and reply generation passed.")
    finally:
        try:
            temporary_root.rmdir()
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a local WeChat FAQ handoff webhook fixture.")
    parser.add_argument("--fixture", type=Path, default=_DEFAULT_FIXTURE)
    args = parser.parse_args(argv)
    run(args.fixture)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
