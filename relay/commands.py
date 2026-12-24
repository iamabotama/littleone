"""Slash commands, in both languages.

The command word is the whole point: Ilona's worker reads it out of the
question text, so `/remind call the bank Friday` reaches her verbatim,
slash and all. Nothing here implements ringing, booking or reminding —
that all happens on her side. This is a nicer way to type a word, and a
help screen that explains them.

Command names stay in Latin script because they have to match her
parser, but everything a person reads — descriptions, help, every line
the bot says back — is in English and Ukrainian. Discord's own locale
machinery is not used on purpose: it only shows Ukrainian to someone
whose Discord client language is set to Ukrainian, which is not the same
thing as someone who reads Ukrainian.

`@Little One <question>` keeps working exactly as before.
"""

import logging

import discord
from discord import app_commands

log = logging.getLogger("relay.commands")


def both(english, ukrainian):
    """One message, both languages. Neither gets to be the small print."""
    return f"{english}\n{ukrainian}"


# Things the bot says for itself, as opposed to anything Ilona says.
SAY = {
    "relay_down": both(
        "The relay isn't running, so I can't reach Ilona right now.",
        "Реле не працює, тому зараз я не можу зв'язатися з Ілоною.",
    ),
    "wrong_channel": both(
        "Ask Ilona from the channel she watches.",
        "Запитуйте Ілону в тому каналі, який вона читає.",
    ),
    "empty": both(
        "Give me something to send her.",
        "Напишіть, що саме їй передати.",
    ),
    "no_question": both(
        "Ask Ilona something in the same message and I'll pass it on.",
        "Напишіть запитання до Ілони в тому самому повідомленні, і я передам його.",
    ),
    "mail_failed": both(
        "Saved your question, but the email to Ilona didn't go out. "
        "I'll keep trying.",
        "Запитання збережено, але лист до Ілони не відправився. "
        "Я спробую ще раз.",
    ),
    "still_waiting": both(
        "Still waiting on Ilona for this one. It stays open, and her answer "
        "will land here when it comes.",
        "Досі чекаю відповіді від Ілони. Питання лишається відкритим, "
        "її відповідь з'явиться тут.",
    ),
    "anchor": "**For Ilona · Для Ілони** · {name}\n> {body}",
    "too_many": both(
        "That's {n} questions for Ilona in the last {minutes} minutes. "
        "Give her a moment.",
        "Це вже {n} запитань до Ілони за останні {minutes} хвилин. "
        "Дайте їй хвилинку.",
    ),
    "daily_limit": both(
        "Ilona's question limit for today is used up.",
        "Ліміт запитань до Ілони на сьогодні вичерпано.",
    ),
}

# name, description (English · Ukrainian), word sent to Ilona, text
# required, restricted
#
# "restricted" puts the command behind Manage Server, so by default only
# Kevin sees it. Everything that reaches his phone, calendar or files
# starts that way; any of them can be opened up per command in Discord
# under Server Settings -> Integrations, with no redeploy. Discord caps a
# description at 100 characters, which both languages fit inside.
COMMANDS = [
    ("ilona", "Ask Ilona a question · Запитати Ілону",
     "", True, False),
    ("note", "Leave Kevin a quiet note, no alarm · Тиха нотатка Кевіну, без сигналу",
     "note", True, False),
    ("ping", "Check Ilona is listening · Перевірити, чи Ілона на зв'язку",
     "ping", False, False),
    ("ring", "Get Kevin's attention now, with an alarm · Терміново, із сигналом",
     "ring", True, True),
    ("text", "Text this message to Kevin's phone · Надіслати це Кевіну як SMS",
     "text", True, True),
    ("remind", "File a reminder for Kevin · Створити нагадування для Кевіна",
     "remind", True, True),
    ("book", "Ask for Kevin's open times · Запитати, коли Кевін вільний",
     "book", True, True),
    ("status", "Ask whether Kevin is around · Запитати, чи Кевін на місці",
     "status", False, True),
    ("deliver", "Leave a file or message for Kevin · Залишити файл чи повідомлення",
     "deliver", True, True),
]

HELP_EN = """Two ways to reach her, and they do the same thing:

- `@Little One <your question>`
- `/ilona <your question>`

Her answer posts in the channel, in English and Ukrainian.

**Open to everyone**
- `/ilona <question>` — ask her anything
- `/note <message>` — a note for when Kevin next looks. No alarm.
- `/ping` — check she's listening, when nothing seems to work

**Kevin only**
These reach his phone, calendar or files.
- `/ring <message>` — his attention now, with an alarm
- `/text <message>` — she texts it to his phone, word for word
- `/remind <what and when>` — `/remind call the bank Friday`
- `/book <what to arrange>` — his open times. Free/busy only, never what the entries are.
- `/status` — is he around? Answers at the level of "busy until 3".
- `/deliver <file, link or message>` — leaves something for him

**Worth knowing**
- Answers can take a minute or two. Her mailbox is the doorbell, and mail isn't instant.
- If she can't answer something well, she says so rather than guessing.
- Overnight a ring becomes a note first thing, unless it's a real emergency.
- A 📨 reaction means your question reached her. No reaction means it didn't."""

HELP_UK = """Два способи звернутися до неї, обидва роблять те саме:

- `@Little One <ваше запитання>`
- `/ilona <ваше запитання>`

Її відповідь з'явиться в каналі, англійською та українською.

**Доступно всім**
- `/ilona <запитання>` — запитати про будь-що
- `/note <повідомлення>` — нотатка, яку Кевін побачить згодом. Без сигналу.
- `/ping` — перевірити, чи вона на зв'язку, коли щось не працює

**Лише для Кевіна**
Ці команди доходять до його телефона, календаря або файлів.
- `/ring <повідомлення>` — привернути увагу негайно, із сигналом
- `/text <повідомлення>` — вона надішле це йому як SMS, слово в слово
- `/remind <що і коли>` — `/remind call the bank Friday`
- `/book <що потрібно узгодити>` — коли він вільний. Лише зайнятий/вільний, без деталей.
- `/status` — чи він на місці? Відповідь рівня «зайнятий до 15:00».
- `/deliver <файл, посилання чи повідомлення>` — залишити йому щось

**Варто знати**
- Відповідь може зайняти хвилину-дві. Її поштова скринька — це дзвінок у двері, а пошта не миттєва.
- Якщо вона не може відповісти впевнено, вона так і скаже, а не вигадає відповідь.
- Вночі сигнал стає нотаткою на ранок, якщо це не справжня терміновість.
- Реакція 📨 означає, що запитання дійшло. Немає реакції — не дійшло."""


def _build(relay, name, description, word, needs_text, restricted):
    """One command. Built in a factory so each closure keeps its own word."""
    if needs_text:

        @app_commands.command(name=name, description=description)
        @app_commands.describe(message="What to send to Ilona · Що передати Ілоні")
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

    @app_commands.command(
        name="help", description="How to talk to Ilona · Як звернутися до Ілони"
    )
    async def help_command(interaction: discord.Interaction):
        # Local, instant, and private to whoever asked. Works even when the
        # relay or Ilona is down, which is when it is most wanted. Two
        # embeds because the pair is well past a message's 2,000 characters.
        await interaction.response.send_message(
            embeds=[
                discord.Embed(title="Talking to Ilona", description=HELP_EN),
                discord.Embed(title="Як звернутися до Ілони", description=HELP_UK),
            ],
            ephemeral=True,
        )

    tree.add_command(help_command)
    for name, description, word, needs_text, restricted in COMMANDS:
        tree.add_command(_build(relay, name, description, word, needs_text, restricted))
    log.info("Registered %s slash commands", len(COMMANDS) + 1)
