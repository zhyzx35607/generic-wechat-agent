from types import SimpleNamespace

import pytest

from G4W.agents.controller import G4WController
from G4W.wechat.commands import CommandRouter, SessionMarkdownExport


class CapturingWorkers:
    def __init__(self, item):
        self.item = item
        self.exported = []

    def get(self, worker_id):
        if self.item.get("id") == worker_id:
            return self.item
        return None

    def export_report(self, worker_id):
        self.exported.append(worker_id)
        return "# Worker report\n"


def make_controller(item):
    controller = object.__new__(G4WController)
    controller.workers = CapturingWorkers(item)
    return controller


def test_export_worker_report_requires_matching_binding_key():
    controller = make_controller({
        "id": "worker-1",
        "senderId": "sender-1",
        "bindingKey": "binding-a",
    })

    assert controller.export_worker_report("sender-1", "worker-1", "binding-a") == "# Worker report\n"
    assert controller.workers.exported == ["worker-1"]

    with pytest.raises(PermissionError):
        controller.export_worker_report("sender-1", "worker-1", "binding-b")
    assert controller.workers.exported == ["worker-1"]


def test_worker_export_command_passes_current_binding_key():
    controller = SimpleNamespace(
        export_worker_report=lambda sender_id, worker_id, binding_key: (
            f"{sender_id}:{worker_id}:{binding_key}"
        )
    )
    service = SimpleNamespace(
        controller=controller,
        conversations=SimpleNamespace(binding_key=lambda account_id, sender_id: "binding-a"),
    )
    router = CommandRouter(service)

    result = router.execute(
        {"accountId": "account-a", "senderId": "sender-1"},
        "/worker worker-1 导出",
    )

    assert isinstance(result, SessionMarkdownExport)
    assert result.content == "sender-1:worker-1:binding-a"
