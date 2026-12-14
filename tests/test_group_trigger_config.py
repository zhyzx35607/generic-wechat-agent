from __future__ import annotations

import json

from G4W.wechat.group_trigger_config import (
    DEFAULT_ENTRY,
    GroupTriggerStore,
    normalize_config,
    normalize_entry,
)


def test_normalize_entry_uses_safe_defaults_and_canonicalizes_aliases():
    entry = normalize_entry(
        {
            "groupId": "room-ignored-here",
            "enabled": "off",
            "triggerMode": " KEYWORD ",
            "wakeWords": ["  你好  ", "你好", "HELP", 123, " help "],
            "botAlias": "  小助手  ",
            "custom": {"retained": True},
        }
    )

    assert entry == {
        "custom": {"retained": True},
        "enabled": False,
        "trigger_mode": "keyword",
        "wake_words": ["你好", "HELP"],
        "bot_alias": "小助手",
    }

    default = normalize_entry(None)
    assert default == DEFAULT_ENTRY
    default["wake_words"].append("changed")
    assert normalize_entry(None)["wake_words"] == []


def test_normalize_config_accepts_legacy_group_list_and_preserves_unknown_fields():
    value = {
        "version": 42,
        "groupConfigs": [
            {
                "groupId": "  room-a ",
                "enabled": 1,
                "triggerMode": "always",
                "wakeWords": "ping",
                "botAlias": "bot",
                "owner": "ops",
            },
            {"id": "room-b", "enabled": False},
            {"groupId": ""},
            "not-an-entry",
        ],
        "audit": {"source": "legacy"},
    }

    normalized = normalize_config(value)

    assert normalized["version"] == 1
    assert normalized["audit"] == {"source": "legacy"}
    assert normalized["groups"] == {
        "room-a": {
            "enabled": True,
            "trigger_mode": "always",
            "wake_words": ["ping"],
            "bot_alias": "bot",
            "owner": "ops",
        },
        "room-b": {
            "enabled": False,
            "trigger_mode": "mention",
            "wake_words": [],
            "bot_alias": "",
        },
    }


def test_group_trigger_store_crud_persists_across_instances_and_returns_copies(tmp_path):
    store = GroupTriggerStore(tmp_path)
    assert store.path == tmp_path / "group-trigger-config.json"
    assert store.get("missing") == DEFAULT_ENTRY
    assert store.is_enabled("missing") is True

    created = store.upsert(
        " room-a ",
        {
            "enabled": "yes",
            "trigger_mode": "keyword",
            "wake_words": ["  help  "],
            "bot_alias": " assistant ",
            "custom": {"priority": 2},
        },
    )
    assert created["enabled"] is True
    assert created["wake_words"] == ["help"]
    created["wake_words"].append("mutated")
    created["custom"]["priority"] = 99
    assert store.get("room-a")["wake_words"] == ["help"]
    assert store.get("room-a")["custom"] == {"priority": 2}

    updated = store.update("room-a", {"enabled": False, "wakeWords": ["你好", "你好"]})
    assert updated["enabled"] is False
    assert updated["wake_words"] == ["你好"]
    assert store.is_enabled("room-a") is False

    canonical_wins = store.update(
        "room-a",
        {"trigger_mode": "mention", "triggerMode": "always", "wake_words": ["canonical"], "wakeWords": ["alias"]},
    )
    assert canonical_wins["trigger_mode"] == "mention"
    assert canonical_wins["wake_words"] == ["canonical"]

    fresh = GroupTriggerStore(tmp_path)
    assert fresh.get_for_group("room-a") == {
        "enabled": False,
        "trigger_mode": "mention",
        "wake_words": ["canonical"],
        "bot_alias": "assistant",
        "custom": {"priority": 2},
    }
    assert fresh.list() == [
        {
            "group_id": "room-a",
            "enabled": False,
            "trigger_mode": "mention",
            "wake_words": ["canonical"],
            "bot_alias": "assistant",
            "custom": {"priority": 2},
        }
    ]

    assert fresh.remove(" room-a ") is True
    assert fresh.remove("room-a") is False
    assert fresh.all() == {}


def test_group_trigger_store_write_normalizes_legacy_json_and_recovers_bad_json(tmp_path):
    path = tmp_path / "settings.json"
    store = GroupTriggerStore(path)
    written = store.write(
        [
            {"group": "legacy-room", "triggerMode": "disabled"},
        ]
    )
    assert written["groups"]["legacy-room"]["trigger_mode"] == "disabled"
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 1

    path.write_text("{broken", encoding="utf-8")
    assert store.read() == {"version": 1, "groups": {}}


def test_group_trigger_store_rejects_empty_ids_and_non_object_values(tmp_path):
    store = GroupTriggerStore(tmp_path)

    for method, value in ((store.upsert, {"enabled": True}), (store.update, {"enabled": True})):
        try:
            method("  ", value)
        except ValueError as error:
            assert "group ID" in str(error)
        else:
            raise AssertionError("empty group IDs must be rejected")

    try:
        store.upsert("room", [])
    except ValueError as error:
        assert "object" in str(error)
    else:
        raise AssertionError("non-object entries must be rejected")
