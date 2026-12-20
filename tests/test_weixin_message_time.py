import pytest

from G4W.core.config import Config
from G4W.wechat.weixin import WeixinChannel


@pytest.mark.parametrize(
    "time_fields",
    [
        pytest.param({}, id="missing"),
        pytest.param({"create_time_ms": None}, id="null"),
        pytest.param({"create_time_ms": 0}, id="zero"),
        pytest.param({"create_time_ms": -1}, id="negative"),
        pytest.param({"create_time_ms": "not-a-timestamp"}, id="invalid"),
        pytest.param({"create_time_ms": 10**30}, id="out-of-range"),
        pytest.param({"create_time_ms": True}, id="true"),
        pytest.param({"create_time_ms": False}, id="false"),
    ],
)
def test_normalize_leaves_unusable_message_time_unknown(tmp_path, time_fields):
    channel = WeixinChannel(Config(state_dir=tmp_path / "state"))

    normalized = channel.normalize(
        {
            "from_user_id": "sender",
            "message_id": "unknown-message-time",
            "item_list": [{"type": 1, "text_item": {"text": "Hello"}}],
            **time_fields,
        },
        "account-1",
        persist=False,
    )

    assert normalized is not None
    assert normalized["text"] == "Hello"
    assert normalized["receivedAt"] == ""


@pytest.mark.parametrize(
    ("created_ms", "expected_received_at"),
    [
        (1735689600000, "2025-01-01T00:00:00+00:00"),
        (1735689600123, "2025-01-01T00:00:00.123000+00:00"),
    ],
)
def test_normalize_preserves_exact_utc_message_time(tmp_path, created_ms, expected_received_at):
    channel = WeixinChannel(Config(state_dir=tmp_path / "state"))

    normalized = channel.normalize(
        {
            "from_user_id": "sender",
            "message_id": "known-message-time",
            "create_time_ms": created_ms,
            "item_list": [{"type": 1, "text_item": {"text": "Hello"}}],
        },
        "account-1",
        persist=False,
    )

    assert normalized is not None
    assert normalized["text"] == "Hello"
    assert normalized["receivedAt"] == expected_received_at
