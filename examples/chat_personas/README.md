# Offline chat-persona example

Run the example from the repository root:

```bash
python examples/chat_personas/demo_chat_personas.py
```

The script is a deterministic, offline demonstration. It uses the supported
`Config`, `InstructionManager`, and `ConversationStore` APIs and keeps every
runtime write inside a `TemporaryDirectory`.

It demonstrates three behaviors:

- Two isolated persona files render different system-instruction text. The
  printed persona markers are loaded instruction text, not model-generated
  replies.
- When no runtime persona file exists, `InstructionManager` copies the
  packaged `G4W/templates/persona/weixin-instructions.md` template into the
  temporary state directory and renders it with the supplied identity values.
- Synthetic sender IDs (`synthetic-alice` and `synthetic-bob`) are stored in
  separate conversation directories, and each transcript excludes the other
  sender's messages.

No real WeChat account, credentials, model, network connection, or external
service is used.
