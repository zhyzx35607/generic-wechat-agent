"""Demonstrate scoped /角色 commands with synthetic data and no services."""

from __future__ import annotations

from dataclasses import dataclass, field


DEFAULT_ROLE = "未设置自定义角色，使用默认助手行为。"
LIBRARIAN_ROLE = "简洁的图书管理员：准确作答，优先给出简短建议。"
GROUP_GUIDE_ROLE = "活泼的群聊向导：热情交流，给出实用建议。"


@dataclass
class LocalChatPersonas:
    values: dict[tuple[str, str, str], str] = field(default_factory=dict)

    def get(self, account_id: str, sender_id: str, group_id: str = "") -> str:
        if group_id:
            return self.values.get((account_id, "group", group_id), "")
        return self.values.get((account_id, "sender", sender_id), "")

    def set(
        self,
        account_id: str,
        sender_id: str,
        persona: str,
        group_id: str = "",
    ) -> None:
        scope = (account_id, "group", group_id) if group_id else (
            account_id,
            "sender",
            sender_id,
        )
        self.values[scope] = persona

    def reset(self, account_id: str, sender_id: str, group_id: str = "") -> None:
        scope = (account_id, "group", group_id) if group_id else (
            account_id,
            "sender",
            sender_id,
        )
        self.values.pop(scope, None)


def role_command(
    personas: LocalChatPersonas,
    account_id: str,
    sender_id: str,
    group_id: str,
    command: str,
) -> str:
    if command == "/角色":
        return personas.get(account_id, sender_id, group_id) or DEFAULT_ROLE

    if command == "/角色 重置":
        personas.reset(account_id, sender_id, group_id)
        return personas.get(account_id, sender_id, group_id) or DEFAULT_ROLE

    prefix = "/角色 "
    if command.startswith(prefix):
        persona = command[len(prefix) :].strip()
        if persona:
            personas.set(account_id, sender_id, persona, group_id)
            return persona

    raise ValueError(f"unsupported local demo command: {command}")


def show_chat(
    personas: LocalChatPersonas,
    title: str,
    account_id: str,
    sender_id: str,
    group_id: str,
    command: str,
) -> str:
    result = role_command(personas, account_id, sender_id, group_id, command)
    scope = "private" if not group_id else f"group {group_id}"
    print(f"[{title} | {scope}] {command} -> {result}")
    return result


def prompt_section(persona: str) -> str:
    return f"# 当前会话对话角色\n{persona or DEFAULT_ROLE}"


def main() -> None:
    personas = LocalChatPersonas()
    account_id = "demo-account"
    sender_id = "demo-private-sender"
    group_setter_id = "demo-group-sender"
    group_member_id = "demo-group-member"
    group_id = "demo-group"

    initial_private = show_chat(
        personas, "private", account_id, sender_id, "", "/角色"
    )
    assert initial_private == DEFAULT_ROLE

    private_role = show_chat(
        personas,
        "private",
        account_id,
        sender_id,
        "",
        f"/角色 {LIBRARIAN_ROLE}",
    )
    assert private_role == LIBRARIAN_ROLE

    group_before_set = show_chat(
        personas, "group", account_id, group_setter_id, group_id, "/角色"
    )
    assert group_before_set == DEFAULT_ROLE

    group_role = show_chat(
        personas,
        "group",
        account_id,
        group_setter_id,
        group_id,
        f"/角色 {GROUP_GUIDE_ROLE}",
    )
    assert group_role == GROUP_GUIDE_ROLE

    private_after_group_set = show_chat(
        personas, "private", account_id, sender_id, "", "/角色"
    )
    group_after_private_set = show_chat(
        personas, "group", account_id, group_member_id, group_id, "/角色"
    )
    assert private_after_group_set == LIBRARIAN_ROLE
    assert group_after_private_set == GROUP_GUIDE_ROLE
    print(prompt_section(group_after_private_set))

    reset_group = show_chat(
        personas, "group", account_id, group_member_id, group_id, "/角色 重置"
    )
    private_after_reset = show_chat(
        personas, "private", account_id, sender_id, "", "/角色"
    )
    group_after_reset = show_chat(
        personas, "group", account_id, group_setter_id, group_id, "/角色"
    )
    assert reset_group == DEFAULT_ROLE
    assert group_after_reset == DEFAULT_ROLE
    assert private_after_reset == LIBRARIAN_ROLE

    print("Persona-setting scope checks passed.")


if __name__ == "__main__":
    main()
