import re
from pathlib import Path


_HISTORY_ARCHIVE_REPLY = re.compile(
    r"^\s*长回复已归档[：:]\s*(?P<path>[^\r\n]+)"
    r"(?:\r?\n摘要[：:]\s*(?P<summary>[\s\S]*?))?\s*$",
    flags=re.I,
)


def _restore_history_archive_reply(text: str) -> str:
    """Keep clean-history archive references out of user-visible delivery."""
    value = str(text or "").strip()
    match = _HISTORY_ARCHIVE_REPLY.fullmatch(value)
    if not match:
        return value
    raw_path = str(match.group("path") or "").strip().strip("`\"'")
    summary = str(match.group("summary") or "").strip()
    try:
        path = Path(raw_path).resolve()
        parts = {part.lower() for part in path.parts}
        if path.suffix.lower() == ".md" and "assistant-replies" in parts and path.is_file():
            archived = path.read_text(encoding="utf-8-sig", errors="replace")
            marker = "\n## Reply\n"
            if marker in archived:
                restored = archived.split(marker, 1)[1].strip()
                if restored:
                    return restored
    except Exception:
        pass
    return summary


def clean_visible_reply(text: str) -> str:
    value = str(text or "").replace("\r\n", "\n")
    value = re.sub(r"<thinking>[\s\S]*?</thinking>", "", value, flags=re.I)
    value = re.sub(r"<summary>[\s\S]*?</summary>", "", value, flags=re.I)
    value = re.sub(r"<silent\s*/?>", "", value, flags=re.I)
    value = re.sub(r"(?im)^\s*(?:\*\*)?(?:LLM Running \(Turn \d+\)|Turn \d+) \.\.\.(?:\*\*)?\s*$", "", value)
    value = re.sub(r"(?im)^\s*\[ROUND END\]\s*$", "", value)
    value = re.sub(r"(?im)^\s*\[G4W\][^\n]*$", "", value)
    value = re.split(r"(?im)^\s*🛠️(?:\s+Tool:)?", value, maxsplit=1)[0]
    value = re.sub(r"\n{3,}", "\n\n", value)
    value = value.strip()
    value = _restore_history_archive_reply(value)
    if value.lower() in ("silent", "none", "null"):
        return ""
    return value
