from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from G4W.core.config import Config  # noqa: E402
from G4W.core.service import G4WService  # noqa: E402
from G4W.wechat.weixin import WeixinChannel  # noqa: E402


ACCOUNT_A = "smoke-group-poll-account-a"
ACCOUNT_B = "smoke-group-poll-account-b"
GROUP_A = "smoke-group-poll-group-a"
GROUP_B = "smoke-group-poll-group-b"


class IlinkFixtureHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/ilink/bot/sendmessage":
            self.send_error(404)
            return
        size = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(size).decode("utf-8"))
        self.server.messages.append(payload)
        response = json.dumps({"ret": 0}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, _format: str, *_args) -> None:
        return


def _raw_message(message_id: str, group_id: str, sender_id: str, text: str) -> dict:
    return {
        "from_user_id": sender_id,
        "message_id": message_id,
        "message_type": 1,
        "context_token": f"context-{message_id}",
        "create_time_ms": int(time.time() * 1000),
        "group_id": group_id,
        "item_list": [{"type": 1, "text_item": {"text": text}}],
    }


def _replay(
    service: G4WService,
    channel: WeixinChannel,
    server: ThreadingHTTPServer,
    message_id: str,
    account_id: str,
    group_id: str,
    sender_id: str,
    text: str,
) -> str:
    previous_count = len(server.messages)
    raw = _raw_message(message_id, group_id, sender_id, text)
    message = channel.normalize(raw, account_id, persist=False)
    if message is None:
        raise AssertionError(f"iLink fixture did not normalize: {message_id}")
    service._enqueue_inbound(message)
    service.process_events()
    service.deliver_outbox()
    sent = server.messages[previous_count:]
    if not sent:
        raise AssertionError(f"expected an iLink reply for {message_id}")
    reply_parts = []
    for payload in sent:
        message = payload.get("msg") or {}
        if message.get("to_user_id") != sender_id:
            raise AssertionError(f"reply for {message_id} went to {message.get('to_user_id')!r}")
        if message.get("context_token") != f"context-{message_id}":
            raise AssertionError(f"reply for {message_id} lost its context token")
        for item in message.get("item_list") or []:
            text_item = item.get("text_item") or {}
            if text_item.get("text"):
                reply_parts.append(text_item["text"])
    return "\n".join(reply_parts)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="g4w-group-poll-smoke-") as temporary_directory:
        root = Path(temporary_directory)
        with ThreadingHTTPServer(("127.0.0.1", 0), IlinkFixtureHandler) as server:
            server.messages = []
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            try:
                base_url = f"http://127.0.0.1:{server.server_port}"

                def make_service(account_id: str) -> tuple[G4WService, WeixinChannel]:
                    config = Config(
                        state_dir=root / "state",
                        env_path=root / "empty.env",
                        shared_memory_root=root / "sop",
                        workspace_root=root / "workspace",
                        account_id=account_id,
                        weixin_base_url=base_url,
                        weixin_cdn_base_url=base_url,
                        xiaoyi_bridge_url="http://127.0.0.1:1",
                        checkin_enabled=False,
                        location_enabled=False,
                        l4_sample_rate=0,
                    )
                    channel = WeixinChannel(config)
                    channel.accounts.write({"accounts": {account_id: {
                        "accountId": account_id,
                        "token": f"fixture-token-{account_id}",
                        "baseUrl": base_url,
                    }}})
                    return G4WService(config, channel=channel), channel

                service_a, channel_a = make_service(ACCOUNT_A)

                created = _replay(
                    service_a, channel_a, server, "poll-create", ACCOUNT_A, GROUP_A, "poll-creator",
                    "/投票 周末活动 徒步｜聚餐",
                )
                assert "已创建群投票 #1：周末活动" in created
                assert "1. 徒步" in created and "2. 聚餐" in created

                vote = _replay(
                    service_a, channel_a, server, "poll-vote", ACCOUNT_A, GROUP_A, "poll-member",
                    "/投票 1 聚餐",
                )
                assert "已记录你的投票" in vote

                duplicate = _replay(
                    service_a, channel_a, server, "poll-duplicate", ACCOUNT_A, GROUP_A, "poll-member",
                    "/投票 1 徒步",
                )
                assert "已投过此投票" in duplicate

                results = _replay(
                    service_a, channel_a, server, "poll-results", ACCOUNT_A, GROUP_A, "poll-creator",
                    "/投票 1",
                )
                assert "徒步 — 0 票" in results
                assert "聚餐 — 1 票" in results
                assert "参与人数：1" in results

                other_group = _replay(
                    service_a, channel_a, server, "poll-other-group", ACCOUNT_A, GROUP_B, "poll-outsider",
                    "/投票 1",
                )
                assert "当前群找不到投票 #1" in other_group

                service_b, channel_b = make_service(ACCOUNT_B)
                other_account = _replay(
                    service_b, channel_b, server, "poll-other-account", ACCOUNT_B, GROUP_A, "poll-outsider",
                    "/投票 1",
                )
                assert "当前群找不到投票 #1" in other_account

                numeric_poll = _replay(
                    service_a, channel_a, server, "numeric-create", ACCOUNT_A, GROUP_A, "poll-creator",
                    "/投票 满意度 5｜4｜3｜2｜1",
                )
                assert "已创建群投票 #2：满意度" in numeric_poll
                numeric_vote = _replay(
                    service_a, channel_a, server, "numeric-vote", ACCOUNT_A, GROUP_A, "poll-member",
                    "/投票 2 1",
                )
                assert "已记录你的投票" in numeric_vote
                numeric_results = _replay(
                    service_a, channel_a, server, "numeric-results", ACCOUNT_A, GROUP_A, "poll-creator",
                    "/投票 2",
                )
                assert "1. 5 — 1 票" in numeric_results
                assert "5. 1 — 0 票" in numeric_results
                assert "参与人数：1" in numeric_results
            finally:
                server.shutdown()
                server_thread.join()

    print("PASS: group poll create, vote, duplicate refusal, results, and scope isolation")


if __name__ == "__main__":
    main()
