import json
import sys
from types import ModuleType, SimpleNamespace

import pytest

from G4W.core.config import Config
from G4W.core.service import G4WService


@pytest.fixture
def service_runtime(tmp_path, monkeypatch):
    previously_loaded = set(sys.modules)
    for module_name, symbol_name in (("agent_loop", "StepOutcome"), ("ga", "GenericAgentHandler")):
        module = ModuleType(module_name)
        setattr(module, symbol_name, type(symbol_name, (), {}))
        monkeypatch.setitem(sys.modules, module_name, module)
    monkeypatch.setattr(
        "G4W.agents.workers.WorkerManager._migrate_flat_worker_runs",
        lambda _manager: None,
    )
    config = Config(
        state_dir=tmp_path / "state",
        shared_memory_root=tmp_path / "sop",
        workspace_root=tmp_path,
        checkin_enabled=False,
    )
    config.operations_file.parent.mkdir(parents=True, exist_ok=True)
    config.operations_file.write_text("Temporary test operations SOP.\n", encoding="utf-8")
    service = G4WService(config, session_factory=lambda *_args: SimpleNamespace())
    try:
        yield service
    finally:
        if "G4W.agents.handlers" not in previously_loaded:
            sys.modules.pop("G4W.agents.handlers", None)


def binding(account_id, sender_id, group_id=""):
    return {"accountId": account_id, "senderId": sender_id, "groupId": group_id}


def persona_text(value):
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def set_persona(service, scope, text):
    return service.commands.execute(scope, f"/角色 set {text}")


def test_group_persona_is_shared_by_account_and_group_not_sender(service_runtime):
    service = service_runtime
    group_a = binding("account-a", "sender-a", "group-a")
    group_b_sender = binding("account-a", "sender-b", "group-a")
    other_group = binding("account-a", "sender-a", "group-b")
    other_account = binding("account-b", "sender-b", "group-a")
    marker = "group persona shared across senders"

    set_persona(service, group_a, marker)

    viewed_by_other_sender = service.commands.execute(group_b_sender, "/角色")
    assert marker in viewed_by_other_sender
    assert marker in persona_text(service.chat_personas.get("account-a", "sender-b", group_id="group-a"))
    assert marker not in persona_text(service.chat_personas.get("account-a", "sender-a", group_id="group-b"))
    assert marker not in persona_text(service.chat_personas.get("account-b", "sender-b", group_id="group-a"))
    assert marker not in service.commands.execute(other_group, "/角色")
    assert marker not in service.commands.execute(other_account, "/角色")


def test_dm_personas_are_isolated_by_account_and_sender(service_runtime):
    service = service_runtime
    sender_a_account_a = binding("account-a", "sender-a")
    sender_b_account_a = binding("account-a", "sender-b")
    sender_a_account_b = binding("account-b", "sender-a")
    marker_a = "personal persona account A sender A"
    marker_b = "personal persona account A sender B"
    marker_c = "personal persona account B sender A"

    set_persona(service, sender_a_account_a, marker_a)
    set_persona(service, sender_b_account_a, marker_b)
    set_persona(service, sender_a_account_b, marker_c)

    values = (
        (sender_a_account_a, marker_a, (marker_b, marker_c)),
        (sender_b_account_a, marker_b, (marker_a, marker_c)),
        (sender_a_account_b, marker_c, (marker_a, marker_b)),
    )
    for scope, own_marker, other_markers in values:
        value = persona_text(
            service.chat_personas.get(scope["accountId"], scope["senderId"], group_id="")
        )
        assert own_marker in value
        assert all(marker not in value for marker in other_markers)
        viewed = service.commands.execute(scope, "/角色")
        assert own_marker in viewed
        assert all(marker not in viewed for marker in other_markers)


def test_personas_persist_reset_only_the_target_scope_and_drive_binding_prompt(service_runtime):
    service = service_runtime
    personal = binding("account-a", "sender-a")
    group_a = binding("account-a", "sender-a", "group-a")
    group_b = binding("account-a", "sender-b", "group-b")
    personal_marker = "personal prompt persona"
    group_a_marker = "group A prompt persona"
    group_b_marker = "group B prompt persona"

    set_persona(service, personal, personal_marker)
    set_persona(service, group_a, group_a_marker)
    set_persona(service, group_b, group_b_marker)

    prompts = {
        "personal": service.controller.build_system_prompt("sender-a", binding=personal),
        "group-a": service.controller.build_system_prompt("sender-a", binding=group_a),
        "group-b": service.controller.build_system_prompt("sender-b", binding=group_b),
    }
    for scope, own_marker, other_markers in (
        ("personal", personal_marker, (group_a_marker, group_b_marker)),
        ("group-a", group_a_marker, (personal_marker, group_b_marker)),
        ("group-b", group_b_marker, (personal_marker, group_a_marker)),
    ):
        assert own_marker in prompts[scope]
        assert all(marker not in prompts[scope] for marker in other_markers)

    reset_reply = service.commands.execute(group_a, "/角色 reset")
    assert group_a_marker not in reset_reply
    assert group_a_marker not in persona_text(
        service.chat_personas.get("account-a", "sender-b", group_id="group-a")
    )
    assert personal_marker in persona_text(service.chat_personas.get("account-a", "sender-a", group_id=""))
    assert group_b_marker in persona_text(service.chat_personas.get("account-a", "sender-a", group_id="group-b"))

    reopened_service = G4WService(
        service.config,
        session_factory=lambda *_args: SimpleNamespace(),
    )
    assert personal_marker in persona_text(
        reopened_service.chat_personas.get("account-a", "sender-a", group_id="")
    )
    assert group_b_marker in persona_text(
        reopened_service.chat_personas.get("account-a", "sender-b", group_id="group-b")
    )
    assert group_a_marker not in persona_text(
        reopened_service.chat_personas.get("account-a", "sender-a", group_id="group-a")
    )
