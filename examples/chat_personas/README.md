# Chat-persona command example

Run from the repository root:

```bash
python examples/chat_personas/demo_chat_personas.py
```

The script is a deterministic, credential-free example of `/角色`,
`/角色 <描述>`, and `/角色 重置` flows. It uses synthetic account, sender,
and group IDs with an in-memory implementation of the
`service.chat_personas.get(account_id, sender_id, group_id='')` lookup
contract; it does not connect to WeChat or start the live service.

The walkthrough begins with no saved role, then sets a concise librarian role
for a private chat and a playful guide role for a group chat. It shows that
private roles are scoped by account and sender, while group roles are scoped
by account and group (so group members see the same group role). Resetting one
scope leaves the other unchanged. The displayed prompt fragment uses
`# 当前会话对话角色`. This demonstrates persona-setting isolation only; it makes
no claim about transcript or conversation-history isolation.
