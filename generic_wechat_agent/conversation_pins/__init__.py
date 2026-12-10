"""置顶与未读状态的会话列表行为。"""


def with_status_defaults(conversation: dict) -> dict:
    """Add persisted pin and unread fields when reading older conversation records."""
    result = dict(conversation)
    result.setdefault("pinned", False)
    result.setdefault("unread", False)
    return result


def sort_key(conversation: dict) -> tuple:
    """Place pinned conversations first, then keep the newest activity first."""
    return (
        conversation.get("pinned", False),
        conversation.get("last_message_at", ""),
        conversation.get("updated_at", ""),
    )
