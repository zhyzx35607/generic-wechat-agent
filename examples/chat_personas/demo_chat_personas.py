"""Show persona loading and sender isolation without contacting any service."""

from __future__ import annotations

import sys
from pathlib import Path
from tempfile import TemporaryDirectory


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from G4W.core.config import Config
from G4W.memory.conversation import ConversationStore
from G4W.memory.instructions import InstructionManager


LIBRARIAN_MARKER = "demo-persona: concise-librarian"
COACH_MARKER = "demo-persona: playful-coach"

LIBRARIAN_PERSONA = """# Offline persona A

Persona marker: demo-persona: concise-librarian
Address {{USER_NAME}} as {{USER_IDENTITY}}.
Behavior: keep each answer to one sentence and prefer a calm, precise tone.
"""

COACH_PERSONA = """# Offline persona B

Persona marker: demo-persona: playful-coach
Address {{USER_NAME}} as {{USER_IDENTITY}}.
Behavior: use an upbeat tone and finish with one motivating question.
"""


def _config_with_persona(state_dir: Path, persona_text: str) -> Config:
    config = Config(state_dir=state_dir)
    config.persona_file.parent.mkdir(parents=True, exist_ok=True)
    config.persona_file.write_text(persona_text, encoding="utf-8")
    return config


def _load_custom_persona(state_dir: Path, persona_text: str) -> tuple[Config, str]:
    config = _config_with_persona(state_dir, persona_text)
    manager = InstructionManager(config)
    rendered_persona, operations = manager.load(
        user_name="Synthetic Reader",
        user_identity="reader",
        user_gender="neutral",
        bot_name="Offline Demo",
    )
    assert operations
    assert "Synthetic Reader" in rendered_persona
    assert "{{USER_NAME}}" not in rendered_persona
    return config, rendered_persona


def _demonstrate_personas(root: Path) -> None:
    librarian_config, librarian = _load_custom_persona(
        root / "librarian-state", LIBRARIAN_PERSONA
    )
    coach_config, coach = _load_custom_persona(root / "coach-state", COACH_PERSONA)

    assert librarian_config.persona_file != coach_config.persona_file
    assert LIBRARIAN_MARKER in librarian
    assert COACH_MARKER not in librarian
    assert COACH_MARKER in coach
    assert LIBRARIAN_MARKER not in coach
    assert librarian != coach

    print(f"Persona A rendered instruction: {LIBRARIAN_MARKER}")
    print(f"Persona B rendered instruction: {COACH_MARKER}")
    print("  Different persona files produce different instruction text.")


def _demonstrate_default_persona(root: Path) -> None:
    config = Config(state_dir=root / "default-state")
    assert not config.persona_file.exists()

    manager = InstructionManager(config)
    assert config.persona_file.is_file()
    packaged_text = config.persona_template_file.read_text(encoding="utf-8-sig")
    runtime_text = config.persona_file.read_text(encoding="utf-8-sig")
    assert runtime_text == packaged_text

    rendered_persona, _ = manager.load(
        user_name="Default Reader",
        user_identity="reader",
        user_gender="neutral",
        bot_name="Default Demo",
    )
    assert "# 写给未来的自己" in rendered_persona
    assert "Default Reader" in rendered_persona
    assert "Default Demo" in rendered_persona
    assert "{{USER_NAME}}" not in rendered_persona

    print("Default persona: copied from the packaged template when none exists.")


def _demonstrate_sender_isolation(root: Path) -> None:
    store = ConversationStore(
        root=root / "conversation-store",
        memory_root=root / "shared-memory",
    )
    alice = "synthetic-alice"
    bob = "synthetic-bob"

    assert store.append(
        alice,
        "User",
        "Alice-only message",
        timestamp="2026-12-23T01:00:00+00:00",
    )
    assert store.append(
        alice,
        "Assistant",
        "Alice-only reply",
        timestamp="2026-12-23T01:01:00+00:00",
    )
    assert store.append(
        bob,
        "User",
        "Bob-only message",
        timestamp="2026-12-23T01:02:00+00:00",
    )
    assert store.append(
        bob,
        "Assistant",
        "Bob-only reply",
        timestamp="2026-12-23T01:03:00+00:00",
    )

    alice_transcript = store.read_transcript(alice)
    bob_transcript = store.read_transcript(bob)
    assert "Alice-only message" in alice_transcript
    assert "Alice-only reply" in alice_transcript
    assert "Bob-only message" not in alice_transcript
    assert "Bob-only reply" not in alice_transcript
    assert "Bob-only message" in bob_transcript
    assert "Bob-only reply" in bob_transcript
    assert "Alice-only message" not in bob_transcript
    assert "Alice-only reply" not in bob_transcript
    assert store.transcript_path(alice) != store.transcript_path(bob)
    assert store.conversation_dir(alice).parent == store.root
    assert store.conversation_dir(bob).parent == store.root

    print(
        "Sender isolation: synthetic-alice and synthetic-bob have separate transcripts."
    )


def main() -> None:
    with TemporaryDirectory(prefix="g4w-chat-personas-") as temporary_root:
        root = Path(temporary_root)
        _demonstrate_personas(root)
        _demonstrate_default_persona(root)
        _demonstrate_sender_isolation(root)

    print("All offline chat-persona assertions passed.")


if __name__ == "__main__":
    main()
