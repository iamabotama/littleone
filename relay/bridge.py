"""The Discord side: catch questions for Ilona, and post her answers back.

A question is any message in the watched channel that mentions Ilona,
either as a role or as the bot itself. The question is stored, the
doorbell email goes out, and the asker gets a reaction so they know it
landed. When Muse answers, the reply arrives flagged `new`; it is posted
in the channel it came from and only then marked delivered, so a crash
repeats an answer rather than losing one.

Muse can also hand over a post that answers nothing. That goes to the
channel the bot is configured with, once: it ends up posted or failed,
and a failed one is never sent again on its own.
"""

import asyncio
import logging

import aiohttp
import discord
from aiohttp import web

from . import commands as slash, db, mail, present
from .api import build_app

log = logging.getLogger("relay.bridge")

SWEEP_SECONDS = 30
BACKSTOP_SECONDS = 120
DISCORD_LIMIT = 1900  # Discord's cap is 2000; leave room for the name


def _chunks(text, size=DISCORD_LIMIT):
    """Split a long answer on line breaks where possible, words otherwise."""
    out = []
    for paragraph in text.split("\n"):
        while len(paragraph) > size:
            cut = paragraph.rfind(" ", 0, size)
            cut = cut if cut > size // 2 else size
            out.append(paragraph[:cut])
            paragraph = paragraph[cut:].lstrip()
        out.append(paragraph)

    messages, current = [], ""
    for line in out:
        if len(current) + len(line) + 1 > size:
            messages.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        messages.append(current)
    return messages or [text[:size]]


class Relay:
    def __init__(self, bot, cfg, openai_client=None, openai_model=None,
                 openai_max_tokens=16000):
        self.bot = bot
        self.cfg = cfg
        # Used to shape and translate Ilona's answers before they are posted.
        self.openai = openai_client
        self.openai_model = openai_model
        self.openai_max_tokens = openai_max_tokens
        self.pool = None
        self.session = None
        self._runner = None
        self._tasks = []
        self._wake = asyncio.Event()

    # --- lifecycle --------------------------------------------------------

    async def start(self):
        self.pool = await db.connect(self.cfg.database_url)
        self.session = aiohttp.ClientSession()

        app = build_app(self.pool, self.cfg, on_reply=self._wake.set)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        await web.TCPSite(self._runner, "0.0.0.0", self.cfg.port).start()

        slash.register(self.bot.tree, self)

        self._tasks = [
            asyncio.create_task(self._delivery_loop()),
            asyncio.create_task(self._backstop_loop()),
            asyncio.create_task(self._sync_commands()),
        ]
        log.info(
            "Relay listening on port %s, doorbell via %s to %s",
            self.cfg.port, self.cfg.mail.provider, self.cfg.muse_email,
        )

    async def close(self):
        for task in self._tasks:
            task.cancel()
        if self._runner:
            await self._runner.cleanup()
        if self.session:
            await self.session.close()
        if self.pool:
            await self.pool.close()

    # --- scratch state ----------------------------------------------------

    async def state_get(self, key):
        return await db.state_get(self.pool, key)

    async def state_set(self, key, value):
        await db.state_set(self.pool, key, value)

    # --- questions --------------------------------------------------------

    def _addressed_to_ilona(self, message):
        if self.bot.user in message.mentions:
            return True
        for role in message.role_mentions:
            if self.cfg.role_id and role.id == self.cfg.role_id:
                return True
            if not self.cfg.role_id and role.name.lower() == self.cfg.role_name:
                return True
        return False

    @staticmethod
    def _strip_mentions(message):
        text = message.content
        for user in message.mentions:
            for form in (f"<@{user.id}>", f"<@!{user.id}>"):
                text = text.replace(form, " ")
        for role in message.role_mentions:
            text = text.replace(f"<@&{role.id}>", " ")
        return " ".join(text.split())

    async def _limit_error(self, author_id):
        """The reason this question is refused, or None."""
        recent = await db.recent_question_count(
            self.pool, author_id, self.cfg.per_user_window_minutes
        )
        if recent >= self.cfg.per_user_limit:
            return slash.SAY["too_many"].format(
                n=recent, minutes=self.cfg.per_user_window_minutes
            )
        if await db.questions_today(self.pool) >= self.cfg.daily_limit:
            return slash.SAY["daily_limit"]
        return None

    async def _ask(self, text, metadata):
        """Store a question and ring the doorbell. Shared by both routes."""
        question = await db.add_question(
            self.pool, text, metadata, subject=text[:120]
        )
        log.info("Question %s from %s", question["id"], metadata.get("author_name"))
        sent = await mail.send_doorbell(self.cfg, self.session, question)
        if sent:
            await db.mark_emailed(self.pool, question["id"])
        return question, sent

    async def handle_message(self, message):
        """True when this message was a question for Ilona and is handled,
        so the caller should not also translate it."""
        if self.pool is None or message.author.bot:
            return False
        if self.cfg.channel_id and message.channel.id != self.cfg.channel_id:
            return False
        if not self._addressed_to_ilona(message):
            return False

        text = self._strip_mentions(message)
        if not text:
            await message.reply(slash.SAY["no_question"], mention_author=False)
            return True
        error = await self._limit_error(message.author.id)
        if error:
            await message.reply(error, mention_author=False)
            return True

        question, sent = await self._ask(
            text,
            {
                "author_id": str(message.author.id),
                "author_name": message.author.display_name,
                "channel_id": str(message.channel.id),
                "guild_id": str(message.guild.id) if message.guild else None,
                "message_id": str(message.id),
                "jump_url": message.jump_url,
                "via": "mention",
            },
        )

        if sent:
            try:
                await message.add_reaction("📨")
            except discord.HTTPException:
                pass
        else:
            # Stored either way: the backstop rings again, and Muse's
            # hourly catch-all finds it even if mail never works.
            await message.reply(slash.SAY["mail_failed"], mention_author=False)
        return True

    # --- slash commands ---------------------------------------------------

    async def handle_slash(self, interaction, word, text):
        """A slash command leaves no message to thread the answer under, so
        the bot posts the question visibly and uses that as the anchor. The
        question stays readable in the channel either way."""
        if self.pool is None:
            await interaction.response.send_message(
                slash.SAY["relay_down"], ephemeral=True
            )
            return
        if self.cfg.channel_id and interaction.channel_id != self.cfg.channel_id:
            await interaction.response.send_message(
                slash.SAY["wrong_channel"], ephemeral=True
            )
            return

        # Ilona's worker expects the slash: "/ring the roof is leaking".
        # /ilona is our own front door, not one of her commands, so that
        # one sends the bare question exactly as a mention would.
        body = f"/{word} {text}".strip() if word else (text or "").strip()
        if not body:
            await interaction.response.send_message(
                slash.SAY["empty"], ephemeral=True
            )
            return

        error = await self._limit_error(interaction.user.id)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return

        # Storing and ringing the doorbell take longer than Discord allows a
        # command to sit unanswered, so claim the interaction first.
        await interaction.response.defer(thinking=True)
        anchor = await interaction.followup.send(
            slash.SAY["anchor"].format(
                name=interaction.user.display_name, body=body
            ),
            wait=True,
        )

        question, sent = await self._ask(
            body,
            {
                "author_id": str(interaction.user.id),
                "author_name": interaction.user.display_name,
                "channel_id": str(interaction.channel_id),
                "guild_id": str(interaction.guild_id) if interaction.guild_id else None,
                "message_id": str(anchor.id),
                "jump_url": getattr(anchor, "jump_url", None),
                "via": "slash",
            },
        )

        if sent:
            try:
                await anchor.add_reaction("\U0001F4E8")
            except discord.HTTPException:
                pass
        else:
            await interaction.followup.send(slash.SAY["mail_failed"], ephemeral=True)

    async def _sync_commands(self):
        """Sync to the guild the watched channel is in, which is instant. A
        global sync can take up to an hour to show up in Discord."""
        await self.bot.wait_until_ready()
        try:
            guild = None
            if self.cfg.channel_id:
                guild = getattr(self.bot.get_channel(self.cfg.channel_id), "guild", None)
            if guild is not None:
                self.bot.tree.copy_global_to(guild=guild)
                synced = await self.bot.tree.sync(guild=guild)
                log.info("Synced %s slash commands to %s", len(synced), guild)
            else:
                synced = await self.bot.tree.sync()
                log.info(
                    "Synced %s slash commands globally; they can take up to an "
                    "hour to appear", len(synced),
                )
        except Exception as exc:
            log.error(
                "Could not sync slash commands: %s. Is the bot invited with the "
                "applications.commands scope?", exc,
            )

    # --- answers ----------------------------------------------------------

    async def _post(self, record, text, prefix="", reply_to=True):
        meta = record["metadata"] or {}
        channel = self.bot.get_channel(int(meta["channel_id"]))
        if channel is None:
            channel = await self.bot.fetch_channel(int(meta["channel_id"]))

        reference = None
        if reply_to and meta.get("message_id"):
            reference = discord.MessageReference(
                message_id=int(meta["message_id"]),
                channel_id=int(meta["channel_id"]),
                guild_id=int(meta["guild_id"]) if meta.get("guild_id") else None,
                fail_if_not_exists=False,
            )
        for index, chunk in enumerate(_chunks(text)):
            body = f"{prefix}{chunk}" if index == 0 else chunk
            await channel.send(
                body, reference=reference if index == 0 else None,
                mention_author=False,
            )

    async def _deliver_pending(self):
        for reply in await db.claim_replies(self.pool, "discord-bot"):
            # Never raises: a formatting failure returns the answer unchanged.
            english, ukrainian = await present.bilingual(
                reply["body"], self.openai, self.openai_model,
                self.openai_max_tokens,
            )
            try:
                await self._post(reply, english, prefix="**Ilona**\n")
                # A second message rather than one long one: each language
                # gets its own chunking and neither is buried in the other.
                if ukrainian:
                    await self._post(reply, ukrainian, reply_to=False)
            except Exception as exc:
                log.error("Could not post reply %s: %s", reply["id"], exc)
                await db.release_claim(self.pool, reply["id"])
                continue
            await db.mark_delivered(self.pool, reply["id"])
            log.info("Delivered reply %s", reply["id"])

    # --- outbound posts ---------------------------------------------------

    async def _post_channel(self):
        if not self.cfg.channel_id:
            raise RuntimeError("no channel configured for the bot")
        channel = self.bot.get_channel(self.cfg.channel_id)
        if channel is None:
            channel = await self.bot.fetch_channel(self.cfg.channel_id)
        if channel is None:
            raise RuntimeError(f"channel {self.cfg.channel_id} not found")
        return channel

    async def _deliver_posts(self):
        """Carry Muse's outbound posts into the channel, the way answers
        go: under Ilona's name, shaped, and in both languages.

        One try each. Whatever goes wrong is written on the row as
        'failed' for Muse to read back; nothing here sends a post twice.
        """
        for post in await db.fail_interrupted_posts(self.pool):
            log.error("Post %s was interrupted mid-delivery; marked failed", post["id"])

        for post in await db.claim_posts(self.pool):
            first_id = None
            try:
                channel = await self._post_channel()
                # Never raises: a formatting failure returns the text unchanged.
                english, ukrainian = await present.bilingual(
                    post["text"], self.openai, self.openai_model,
                    self.openai_max_tokens,
                )
                chunks = _chunks(english or post["text"])
                for index, chunk in enumerate(chunks):
                    try:
                        sent = await channel.send(
                            f"**Ilona**\n{chunk}" if index == 0 else chunk
                        )
                    except Exception as exc:
                        if index:
                            raise RuntimeError(
                                f"stopped after {index} of {len(chunks)} "
                                f"messages: {exc}"
                            ) from exc
                        raise
                    if first_id is None:
                        first_id = sent.id
            except Exception as exc:
                log.error("Could not post %s: %s", post["id"], exc)
                await db.mark_post_failed(
                    self.pool, post["id"], f"{type(exc).__name__}: {exc}",
                    discord_message_id=first_id,
                )
                continue

            # The post itself is in the channel, so it is 'posted' whatever
            # happens to the translation that follows it.
            await db.mark_posted(self.pool, post["id"], first_id)
            log.info("Delivered post %s as Discord message %s", post["id"], first_id)
            if ukrainian:
                try:
                    for chunk in _chunks(ukrainian):
                        await channel.send(chunk)
                except Exception as exc:
                    log.error(
                        "Post %s is up, but its Ukrainian version failed: %s",
                        post["id"], exc,
                    )

    async def _delivery_loop(self):
        """Woken by the API the moment an answer or a post lands, and in
        any case every SWEEP_SECONDS, which is what covers a restart."""
        await self.bot.wait_until_ready()
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=SWEEP_SECONDS)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
            try:
                await self._deliver_pending()
            except Exception as exc:
                log.error("Delivery sweep failed: %s", exc)
            try:
                await self._deliver_posts()
            except Exception as exc:
                log.error("Post sweep failed: %s", exc)

    async def _backstop_loop(self):
        await self.bot.wait_until_ready()
        while True:
            await asyncio.sleep(BACKSTOP_SECONDS)
            try:
                for question in await db.doorbells_to_resend(self.pool):
                    if await mail.send_doorbell(self.cfg, self.session, question):
                        await db.mark_emailed(self.pool, question["id"])
                        log.info("Rang the doorbell again for %s", question["id"])
                for question in await db.questions_gone_quiet(self.pool):
                    await self._post(
                        question,
                        slash.SAY["still_waiting"],
                    )
            except Exception as exc:
                log.error("Backstop failed: %s", exc)
