"""Slash commands.

The command word is the whole point: Ilona's worker reads it out of the
question text, so `/remind call the bank Friday` just sends her
`remind call the bank Friday`. Nothing here implements ringing, booking
or reminding — that all happens on her side. This is a nicer way to type
a word, and a help screen that lists them.

`@Little One <question>` keeps working exactly as before. These are an
addition, not a replacement.
"""

import logging

import discord
from discord import app_commands

log = logging.getLogger("relay.commands")

# name, description, the word sent to Ilona, is text required, restricted
#
# "restricted" puts the command behind Manage Server, so by default only
# you see it. Everything that reaches your phone, calendar or files starts
# that way; you can open any of them up per command in Discord under
# Server Settings -> Integrations without a redeploy.
COMMANDS = [
    ("ilona",   "Ask Ilona a question",                          "",         True,  False),
    ("note",    "Leave Kevin a quiet note, no alarm",            "note",     True,  False),
    ("ping",    "Check Ilona is listening",                      "ping",     False, False),
    ("ring",    "Get Kevin's attention now, with an alarm",      "ring",     True,  True),
    ("remind",  "Ask Ilona to file a reminder for Kevin",        "remind",   True,  True),
    ("book",    "Ask for Kevin's open times",                    "book",     True,  True),
    ("status",  "Ask whether Kevin is around",                   "status",   False, True),
    ("deliver", "Leave a file, link or message for Kevin",       "deliver",  True,  True),
]

HELP = """## Talking to Ilona

Two ways to reach her, and they do the same thing:

- `@Little One <your question>`
- `/ilona <your question>`

Her answer posts in the channel, in English and Ukrainian.

### Commands

- `/ilona <question>` — ask her anything
- `/note <message>` — leave Kevin a note for when he next looks. No alarm.
- `/ping` — check she's listening. Useful when nothing seems to be working.

### Commands that reach Kevin directly

These are limited to Kevin by default, because they reach his phone,
calendar or files.

- `/ring <message>` — get his attention now, with an alarm
- `/remind <what and when>` — e.g. `/remind call the bank Friday`
- `/book <what you want to arrange>` — asks for his open times. Free/busy only, never what the entries are.
- `/status` — is he around? Answers at the level of "busy until 3".
- `/deliver <file, link or message>` — leaves something for him and confirms it landed

### Worth knowing

- Answers can take a minute or two. Her mailbox is the doorbell, and mail isn't instant.
- If she can't answer something well, she says so rather than guessing, and flags it to Kevin.
- Overnight, a ring becomes a note first thing instead, unless it's a real emergency.
- A 📨 reaction means your question reached her. No reaction means it didn't.

-# Everything after the command word is passed to Ilona as written.
"""


def _build(relay, name, description, word, needs_text, restricted):
    """One command. Built in a factory so each closure keeps its own word."""
    if needs_text:

        @app_commands.command(name=name, description=description)
        @app_commands.describe(message="What to send to Ilona")
        async def command(interaction: discord.Interaction, message: str):
            await relay.handle_slash(interaction, word, message)

    else:

        @app_commands.command(name=name, description=description)
        async def command(interaction: discord.Interaction):
            await relay.handle_slash(interaction, word, "")

    if restricted:
        app_commands.default_permissions(manage_guild=True)(command)
    return command


def register(tree, relay):
    """Add every command to the bot's tree. Does not sync; Relay does that
    once the bot is ready and the guild is known."""

    @app_commands.command(name="help", description="How to talk to Ilona")
    async def help_command(interaction: discord.Interaction):
        # Local, instant, and private to whoever asked. Works even when the
        # relay or Ilona is down, which is when you most want it.
        await interaction.response.send_message(HELP, ephemeral=True)

    tree.add_command(help_command)
    for name, description, word, needs_text, restricted in COMMANDS:
        tree.add_command(_build(relay, name, description, word, needs_text, restricted))
    log.info("Registered %s slash commands", len(COMMANDS) + 1)
