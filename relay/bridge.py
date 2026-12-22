"""The Discord side: catch questions for Ilona, and post her answers back.

A question is any message in the watched channel that mentions Ilona,
either as a role or as the bot itself. The question is stored, the
doorbell email goes out, and the asker gets a reaction so they know it
landed. When Muse answers, the reply arrives flagged `new`; it is posted
in the channel it came from and only then marked delivered, so a crash
repeats an answer rather than losing one.
"""

import asyncio
import logging

import aiohttp
import discord
from aiohttp import web

from . import db, mail, present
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

        self._tasks = [
            asyncio.create_task(self._delivery_loop()),
            asyncio.create_task(self._backstop_loop()),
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

    async def _within_limits(self, message):
        recent = await db.recent_question_count(
            self.pool, message.author.id, self.cfg.per_user_window_minutes
        )
        if recent >= self.cfg.per_user_limit:
            await message.reply(
                f"That's {recent} questions for Ilona in the last "
                f"{self.cfg.per_user_window_minutes} minutes. Give her a moment.",
                mention_author=False,
            )
            return False
        if await db.questions_today(self.pool) >= self.cfg.daily_limit:
            await message.reply(
                "Ilona's question limit for today is used up.", mention_author=False
            )
            return False
        return True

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
            await message.reply(
                "Ask Ilona something in the same message and I'll pass it on.",
                mention_author=False,
            )
            return True
        if not await self._within_limits(message):
            return True

        question = await db.add_question(
            self.pool,
            text,
            {
                "author_id": str(message.author.id),
                "author_name": message.author.display_name,
                "channel_id": str(message.channel.id),
                "guild_id": str(message.guild.id) if message.guild else None,
                "message_id": str(message.id),
                "jump_url": message.jump_url,
            },
            subject=text[:120],
        )
        log.info("Question %s from %s", question["id"], message.author)

        if await mail.send_doorbell(self.cfg, self.session, question):
            await db.mark_emailed(self.pool, question["id"])
            try:
                await message.add_reaction("📨")
            except discord.HTTPException:
                pass
        else:
            # Stored either way: the backstop rings again, and Muse's
            # hourly catch-all finds it even if mail never works.
            await message.reply(
                "Saved your question, but the email to Ilona didn't go out. "
                "I'll keep trying.",
                mention_author=False,
            )
        return True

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

    async def _delivery_loop(self):
        """Woken by the API the moment an answer lands, and in any case
        every SWEEP_SECONDS, which is what covers a restart."""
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
                        "Still waiting on Ilona for this one. It stays open, "
                        "and her answer will land here when it comes.\n"
                        "Досі чекаю відповіді від Ілони. Питання лишається "
                        "відкритим, її відповідь з'явиться тут.",
                    )
            except Exception as exc:
                log.error("Backstop failed: %s", exc)
