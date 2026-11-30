from __future__ import annotations

import asyncio

from .adapters import CLIChannel
from .base import InboundMessage
from .runtime import HELP, PersonalRuntime, configured_responder


async def cli_session(runtime: PersonalRuntime, read=input, write=print) -> None:
    channel = CLIChannel(runtime)
    cursor = 0

    async def reminders() -> None:
        nonlocal cursor
        while True:
            for event in channel.events(cursor):
                cursor = event["id"]
                if event["kind"] == "reminder":
                    write(f"\nReminder: {event['data']['text']}")
            await asyncio.sleep(0.5)

    while page := channel.events(cursor):
        cursor = page[-1]["id"]
    runtime.start()
    reader = asyncio.create_task(reminders())
    try:
        write(f"G4W console. Type /exit to close.\n{HELP}")
        while True:
            try:
                text = await asyncio.to_thread(read, "You > ")
            except EOFError:
                break
            if text.strip() in ("/exit", "/quit"):
                break
            if text.strip():
                reply = await channel.receive(InboundMessage(text))
                write(f"G4W > {reply['reply']}")
    finally:
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)
        await runtime.stop()


async def run_cli(config, *, use_model=False) -> None:
    from ..web.app import quiet_hours_from_env

    runtime = PersonalRuntime(
        config.state_dir, timeline_dir=config.timeline_dir, quiet_hours=quiet_hours_from_env(),
        responder=configured_responder(config.conductor_model) if use_model else None,
    )
    await cli_session(runtime)
