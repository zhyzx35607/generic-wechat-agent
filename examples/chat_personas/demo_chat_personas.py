"""Run production /角色 commands against a temporary persona store."""

from __future__ import annotations

from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from G4W.wechat.chat_personas import ChatPersonaStore
from G4W.wechat.commands import CommandRouter


ALICE_ROLE = "简洁的图书管理员：准确作答，优先给出简短建议。"
BOB_ROLE = "耐心的语言教练：用例句解释词语和语法。"
GROUP_ROLE = "活泼的群聊向导：热情交流，给出实用建议。"
OTHER_ACCOUNT_ROLE = "只用于另一个账号的群角色。"
UNSET_REPLY = "当前会话未设置自定义角色。"


class DemoConversations:
    """Provide the binding-key method CommandRouter needs before dispatch."""

    @staticmethod
    def binding_key(account_id: str, sender_id: str) -> str:
        return f"{account_id}:{sender_id}"


class DemoService:
    def __init__(self, persona_path: Path) -> None:
        self.chat_personas = ChatPersonaStore(persona_path)
        self.conversations = DemoConversations()


def run_command(
    router: CommandRouter,
    title: str,
    account_id: str,
    sender_id: str,
    command: str,
    group_id: str = "",
) -> str:
    binding = {
        "accountId": account_id,
        "senderId": sender_id,
        "groupId": group_id,
    }
    result = router.execute(binding, command)
    assert isinstance(result, str)
    scope = f"group {group_id}" if group_id else "private"
    print(f"[{title} | account {account_id} | {scope}] {command} -> {result}")
    return result


def main() -> None:
    with TemporaryDirectory(prefix="chat-personas-demo-") as temporary_directory:
        persona_path = Path(temporary_directory) / "chat-personas.json"
        router = CommandRouter(DemoService(persona_path))

        account_a = "demo-account-a"
        account_b = "demo-account-b"
        alice = "demo-alice"
        bob = "demo-bob"
        group_member = "demo-group-member"
        shared_group = "demo-shared-group"
        other_group = "demo-other-group"

        alice_initial = run_command(router, "Alice", account_a, alice, "/角色")
        bob_initial = run_command(router, "Bob", account_a, bob, "/角色")
        group_initial = run_command(
            router, "Group member", account_a, group_member, "/角色", shared_group
        )
        assert alice_initial == bob_initial == group_initial == UNSET_REPLY

        run_command(router, "Alice", account_a, alice, f"/角色 {ALICE_ROLE}")
        run_command(router, "Bob", account_a, bob, f"/角色 {BOB_ROLE}")
        alice_role = run_command(router, "Alice", account_a, alice, "/角色")
        bob_role = run_command(router, "Bob", account_a, bob, "/角色")
        assert alice_role.endswith(ALICE_ROLE)
        assert bob_role.endswith(BOB_ROLE)
        assert ALICE_ROLE not in bob_role
        assert BOB_ROLE not in alice_role

        run_command(
            router,
            "Group setter",
            account_a,
            alice,
            f"/角色 {GROUP_ROLE}",
            shared_group,
        )
        group_member_role = run_command(
            router, "Group member", account_a, group_member, "/角色", shared_group
        )
        assert group_member_role.endswith(GROUP_ROLE)

        other_account_initial = run_command(
            router, "Other account", account_b, group_member, "/角色", shared_group
        )
        other_group_initial = run_command(
            router, "Other group", account_a, group_member, "/角色", other_group
        )
        assert other_account_initial == other_group_initial == UNSET_REPLY

        run_command(
            router,
            "Other account",
            account_b,
            group_member,
            f"/角色 {OTHER_ACCOUNT_ROLE}",
            shared_group,
        )
        account_a_group_role = run_command(
            router, "Group member", account_a, group_member, "/角色", shared_group
        )
        account_b_group_role = run_command(
            router, "Other account", account_b, group_member, "/角色", shared_group
        )
        assert account_a_group_role.endswith(GROUP_ROLE)
        assert account_b_group_role.endswith(OTHER_ACCOUNT_ROLE)

        # Reopening the store confirms the production JSON persistence path.
        reopened_router = CommandRouter(DemoService(persona_path))
        persisted_role = run_command(
            reopened_router,
            "Reloaded store",
            account_a,
            group_member,
            "/角色",
            shared_group,
        )
        assert persisted_role.endswith(GROUP_ROLE)

        reset_group = run_command(
            router,
            "Group member",
            account_a,
            group_member,
            "/角色 重置",
            shared_group,
        )
        group_after_reset = run_command(
            router, "Group member", account_a, group_member, "/角色", shared_group
        )
        account_b_after_reset = run_command(
            router, "Other account", account_b, group_member, "/角色", shared_group
        )
        alice_after_reset = run_command(router, "Alice", account_a, alice, "/角色")
        bob_after_reset = run_command(router, "Bob", account_a, bob, "/角色")
        assert reset_group == "✅ 已清除当前会话的自定义角色。"
        assert group_after_reset == UNSET_REPLY
        assert account_b_after_reset.endswith(OTHER_ACCOUNT_ROLE)
        assert alice_after_reset.endswith(ALICE_ROLE)
        assert bob_after_reset.endswith(BOB_ROLE)

    print("Production chat-persona command checks passed.")


if __name__ == "__main__":
    main()
