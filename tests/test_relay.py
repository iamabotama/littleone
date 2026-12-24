"""End-to-end checks for the relay, against a real Postgres.

Discord and the email provider are stood in for; everything else is the
real thing: the real schema, the real HTTP API over a real socket, and
the real delivery loop.

    createdb relaytest
    DATABASE_URL=postgresql://localhost/relaytest python tests/test_relay.py

Exits non-zero on the first failure.
"""

import asyncio
import os
import socket
import sys
import uuid

import aiohttp

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from types import SimpleNamespace  # noqa: E402

from relay import commands as slash  # noqa: E402
from relay import db, present  # noqa: E402
from relay.bridge import Relay, _chunks  # noqa: E402
from relay.config import MailConfig, RelayConfig  # noqa: E402


class FakeOpenAI:
    """Stands in for AsyncOpenAI: client.chat.completions.create(...)."""

    def __init__(self, reply=None, fail=False):
        self.reply = reply
        self.fail = fail
        self.calls = []
        self.chat = self
        self.completions = self

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise RuntimeError("the model is having a day")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.reply))]
        )

MUSE_TOKEN = "test-muse-token"
checks = []


def check(name, condition, detail=""):
    checks.append((name, bool(condition), detail))
    print(f"{'PASS' if condition else 'FAIL'}  {name}{'  ' + str(detail) if detail and not condition else ''}")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# --- Discord stand-ins -----------------------------------------------------


class FakeTree:
    def __init__(self):
        self.commands = []
        self.synced_to = []

    def add_command(self, command, **kwargs):
        self.commands.append(command)

    def copy_global_to(self, guild=None):
        pass

    async def sync(self, guild=None):
        self.synced_to.append(guild)
        return self.commands


class FakeResponse:
    def __init__(self):
        self.messages = []
        self.deferred = False

    async def send_message(self, content=None, embeds=None, ephemeral=False):
        self.messages.append(
            {"content": content, "embeds": embeds or [], "ephemeral": ephemeral}
        )

    async def defer(self, thinking=False):
        self.deferred = True


class FakeFollowup:
    def __init__(self, channel):
        self.channel = channel
        self.messages = []

    async def send(self, content, wait=False, ephemeral=False):
        self.messages.append({"content": content, "ephemeral": ephemeral})
        return FakeMessage(content, None, self.channel,
                           message_id=90000 + len(self.messages))


class FakeInteraction:
    def __init__(self, channel, user, guild_id=999):
        self.channel_id = channel.id
        self.guild_id = guild_id
        self.user = user
        self.response = FakeResponse()
        self.followup = FakeFollowup(channel)


class FakeChannel:
    def __init__(self, channel_id):
        self.id = channel_id
        self.guild = FakeGuild()
        self.sent = []
        self.fail = False  # set to make Discord refuse the next sends

    async def send(self, content=None, reference=None, mention_author=None, file=None):
        if self.fail:
            raise RuntimeError("Discord said no")
        message_id = uuid.uuid4().int % 10**18
        self.sent.append(
            {"content": content, "reference": reference, "id": message_id}
        )
        return FakeMessage("", None, self, message_id=message_id)


class FakeAuthor:
    def __init__(self, author_id, name="Tester", bot=False):
        self.id = author_id
        self.display_name = name
        self.bot = bot

    def __str__(self):
        return self.display_name


class FakeGuild:
    id = 999


class FakeMessage:
    def __init__(self, content, author, channel, mentions=(), role_mentions=(),
                 message_id=12345):
        self.content = content
        self.author = author
        self.channel = channel
        self.mentions = list(mentions)
        self.role_mentions = list(role_mentions)
        self.id = message_id
        self.guild = FakeGuild()
        self.jump_url = f"https://discord.com/channels/999/{channel.id}/{message_id}"
        self.replies = []
        self.reactions = []

    async def reply(self, content, mention_author=None):
        self.replies.append(content)

    async def add_reaction(self, emoji):
        self.reactions.append(emoji)


class FakeRole:
    def __init__(self, role_id, name):
        self.id = role_id
        self.name = name


class FakeBot:
    def __init__(self, channel):
        self.user = FakeAuthor(777, "Little One", bot=True)
        self._channel = channel
        self.tree = FakeTree()

    async def wait_until_ready(self):
        return

    def get_channel(self, channel_id):
        return self._channel if channel_id == self._channel.id else None

    async def fetch_channel(self, channel_id):
        return self.get_channel(channel_id)


# --- the run ---------------------------------------------------------------


async def main():
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        sys.exit("Set DATABASE_URL to a scratch database")

    port = free_port()
    channel = FakeChannel(4242)
    bot = FakeBot(channel)
    cfg = RelayConfig(
        database_url=database_url,
        muse_token=MUSE_TOKEN,
        public_url=f"http://127.0.0.1:{port}",
        muse_email="ilomilo@muse.ai",
        mail=MailConfig(provider="none", sender="littleone@example.com"),
        port=port,
        channel_id=channel.id,
        role_name="ilona",
    )

    long_tail = "detail. " * 400
    formatted = (
        "**Standup** is at 9:15.\n- " + long_tail
        + "\n" + present.SPLIT + "\n"
        + "**Стендап** о 9:15.\n- " + long_tail
    )
    openai = FakeOpenAI(reply=formatted)

    relay = Relay(bot, cfg, openai_client=openai, openai_model="test-model",
                  openai_max_tokens=12345)
    await relay.start()
    # Start from a clean table so repeated runs do not trip the daily cap.
    async with relay.pool.acquire() as conn:
        await conn.execute("TRUNCATE messages, bot_state, outbound_posts")

    base = cfg.public_url
    auth = {"Authorization": f"Bearer {MUSE_TOKEN}"}

    try:
        async with aiohttp.ClientSession() as http:
            # 1. Health is open; everything else needs a token.
            async with http.get(f"{base}/health") as r:
                check("health is unauthenticated", r.status == 200, r.status)
            async with http.get(f"{base}/messages") as r:
                check("no token is rejected", r.status == 401, r.status)
            async with http.get(
                f"{base}/messages", headers={"Authorization": "Bearer wrong"}
            ) as r:
                check("wrong token is rejected", r.status == 401, r.status)

            # 2. A mention of the bot is a question; it is not translated.
            asked = FakeMessage(
                f"<@{bot.user.id}> what time does the standup start?",
                FakeAuthor(1001), channel, mentions=[bot.user],
            )
            check("bot mention is handled", await relay.handle_message(asked))
            check("asker gets a receipt", asked.reactions == ["📨"], asked.reactions)

            # A role named Ilona works the same way.
            by_role = FakeMessage(
                "<@&555> and what about Friday?", FakeAuthor(1001), channel,
                role_mentions=[FakeRole(555, "Ilona")], message_id=12346,
            )
            check("role mention is handled", await relay.handle_message(by_role))

            # An ordinary message is left alone for the translator.
            plain = FakeMessage("добрий ранок", FakeAuthor(1002), channel,
                                message_id=12347)
            check("plain message is not a question",
                  not await relay.handle_message(plain))

            # A mention with nothing else gets a nudge, not a stored question.
            empty = FakeMessage(f"<@{bot.user.id}>", FakeAuthor(1003), channel,
                                mentions=[bot.user], message_id=12348)
            await relay.handle_message(empty)
            check("empty question is nudged", len(empty.replies) == 1, empty.replies)

            async with relay.pool.acquire() as conn:
                stored = await conn.fetch(
                    "SELECT * FROM messages WHERE in_reply_to IS NULL ORDER BY created_at"
                )
            check("two questions stored", len(stored) == 2, len(stored))
            question = stored[0]
            check("mention stripped from the body",
                  question["body"] == "what time does the standup start?",
                  question["body"])
            check("doorbell marked sent",
                  question["state"] == "sent" and question["doorbell_count"] == 1,
                  dict(state=question["state"], n=question["doorbell_count"]))

            # 3. The doorbell carries no question text and no token.
            from relay.mail import build_doorbell
            subject, body = build_doorbell(cfg, question)
            check("subject carries no question text",
                  "standup" not in subject, subject)
            check("body carries no question text", "standup" not in body)
            check("body carries no token", MUSE_TOKEN not in body)
            check("body points at the fetch URL", str(question["id"]) in body)

            qid, tid = question["id"], question["thread_id"]

            # 4. Muse fetches the question, and only her own.
            async with http.get(f"{base}/messages/{qid}", headers=auth) as r:
                payload = await r.json()
                check("muse can fetch the question", r.status == 200, r.status)
                check("fetched body matches",
                      payload.get("body") == "what time does the standup start?")
            async with http.get(f"{base}/messages/{uuid.uuid4()}", headers=auth) as r:
                check("unknown id is 404", r.status == 404, r.status)

            # 5. Oversize bodies are refused.
            async with http.post(
                f"{base}/threads/{tid}/replies", headers=auth,
                json={"body": "x" * (32 * 1024 + 1), "in_reply_to": str(qid)},
            ) as r:
                check("oversize reply is refused", r.status == 413, r.status)

            # 6. The answer goes back, once.
            answer = "Standup is at 9:15 your time.\n\n" + ("detail. " * 400)
            async with http.post(
                f"{base}/threads/{tid}/replies", headers=auth,
                json={"body": answer, "in_reply_to": str(qid)},
            ) as r:
                first = await r.json()
                check("reply accepted", r.status == 201 and first["created"], r.status)
            async with http.post(
                f"{base}/threads/{tid}/replies", headers=auth,
                json={"body": "a different answer", "in_reply_to": str(qid)},
            ) as r:
                second = await r.json()
                check("retry does not double-post",
                      r.status == 200 and not second["created"]
                      and second["reply"]["id"] == first["reply"]["id"])

            # 7. The delivery loop posts it, in order, and marks it delivered.
            for _ in range(40):
                await asyncio.sleep(0.1)
                if channel.sent:
                    break
            await asyncio.sleep(0.5)
            check("answer posted to the channel", len(channel.sent) >= 1,
                  len(channel.sent))
            if channel.sent:
                sent = [m["content"] for m in channel.sent]
                check("answer is attributed to Ilona",
                      sent[0].startswith("**Ilona**\n"), sent[0][:30])
                check("formatting was applied",
                      "**Standup** is at 9:15." in sent[0], sent[0][:60])
                check("long answer is split",
                      len(sent) > 1 and all(len(m) <= 2000 for m in sent),
                      [len(m) for m in sent])
                check("answer replies to the question",
                      channel.sent[0]["reference"] is not None)
                check("the model was called with our model and budget",
                      openai.calls and openai.calls[0]["model"] == "test-model"
                      and openai.calls[0]["max_completion_tokens"] == 12345,
                      openai.calls[:1])
                ukrainian = [m for m in sent if "Стендап" in m]
                check("ukrainian version is posted", ukrainian, sent[-1][:40])
                check("ukrainian keeps the same formatting",
                      ukrainian and "**Стендап** о 9:15." in ukrainian[0])
                uk_index = sent.index(ukrainian[0]) if ukrainian else -1
                check("ukrainian follows the english",
                      uk_index > 0 and
                      channel.sent[uk_index]["reference"] is None, uk_index)
                check("the raw answer is not posted as well",
                      not any("Standup is at 9:15 your time." in m for m in sent))

            async with relay.pool.acquire() as conn:
                reply_state = await conn.fetchval(
                    "SELECT state FROM messages WHERE in_reply_to = $1", qid
                )
                question_state = await conn.fetchval(
                    "SELECT state FROM messages WHERE id = $1", qid
                )
            check("reply marked delivered", reply_state == "delivered", reply_state)
            check("question marked answered", question_state == "answered",
                  question_state)

            # Delivering twice is impossible: the claim is already gone.
            before = len(channel.sent)
            await relay._deliver_pending()
            check("a second sweep posts nothing", len(channel.sent) == before)

            # A crash mid-delivery leaves a stale claim. The sweep must pick
            # it up again, so a crash repeats an answer rather than losing one.
            async with relay.pool.acquire() as conn:
                await conn.execute(
                    """
                    UPDATE messages
                       SET state = 'delivering',
                           delivery_started_at = now() - interval '10 minutes'
                     WHERE in_reply_to = $1
                    """,
                    qid,
                )
            await relay._deliver_pending()
            check("a stale claim is retried", len(channel.sent) > before,
                  (before, len(channel.sent)))
            async with relay.pool.acquire() as conn:
                check("retried reply ends delivered",
                      await conn.fetchval(
                          "SELECT state FROM messages WHERE in_reply_to = $1", qid
                      ) == "delivered")

            # A fresh claim is left alone, so two sweeps cannot race.
            async with relay.pool.acquire() as conn:
                await conn.execute(
                    """
                    UPDATE messages SET state = 'delivering',
                                        delivery_started_at = now()
                     WHERE in_reply_to = $1
                    """,
                    qid,
                )
            check("a fresh claim is not stolen",
                  not await db.claim_replies(relay.pool, "discord-bot"))
            async with relay.pool.acquire() as conn:
                await conn.execute(
                    "UPDATE messages SET state = 'delivered' WHERE in_reply_to = $1", qid
                )

            # 8. Ack is idempotent.
            for _ in range(2):
                async with http.post(f"{base}/messages/{qid}/ack", headers=auth) as r:
                    check("ack succeeds", r.status == 200, r.status)

            # 9. Rate limit: the sixth question in the window is refused.
            noisy = FakeAuthor(2002, "Noisy")
            refused = None
            for i in range(6):
                m = FakeMessage(f"<@{bot.user.id}> question {i}", noisy, channel,
                                mentions=[bot.user], message_id=20000 + i)
                await relay.handle_message(m)
                refused = m
            check("sixth question is rate limited",
                  refused.replies and "moment" in refused.replies[0],
                  refused.replies)

            # 10. Backstops: a doorbell is rung again, and a quiet question
            #     is reported in the channel.
            async with relay.pool.acquire() as conn:
                old = await conn.fetchrow(
                    """
                    UPDATE messages SET emailed_at = now() - interval '20 minutes',
                                        created_at = now() - interval '90 minutes'
                     WHERE id = $1 RETURNING *
                    """,
                    stored[1]["id"],
                )
            check("a stale doorbell is found",
                  [r["id"] for r in await db.doorbells_to_resend(relay.pool)]
                  == [old["id"]])
            quiet = await db.questions_gone_quiet(relay.pool)
            check("a quiet question is found once",
                  len(quiet) == 1 and not await db.questions_gone_quiet(relay.pool))

            # 10a. Slash commands.
            names = [c.name for c in bot.tree.commands]
            check("every command is registered",
                  sorted(names) == sorted(
                      ["help"] + [c[0] for c in slash.COMMANDS]), names)
            check("the commands were synced to the guild",
                  bot.tree.synced_to and bot.tree.synced_to[0] is not None,
                  bot.tree.synced_to)
            restricted = {c[0] for c in slash.COMMANDS if c[4]}
            open_to_all = {c[0] for c in slash.COMMANDS if not c[4]}
            check("sensitive commands are behind Manage Server",
                  all(c.default_permissions is not None
                      for c in bot.tree.commands if c.name in restricted),
                  sorted(restricted))
            check("conversational commands are open",
                  all(c.default_permissions is None
                      for c in bot.tree.commands
                      if c.name in open_to_all | {"help"}),
                  sorted(open_to_all))
            check("help is one of them and needs no relay",
                  "help" in names and "/ilona" in slash.HELP_EN)

            help_command = next(c for c in bot.tree.commands if c.name == "help")
            help_interaction = FakeInteraction(channel, asker_en := FakeAuthor(5005))
            await help_command.callback(help_interaction)
            shown = help_interaction.response.messages[0]
            check("help answers privately with both languages",
                  shown["ephemeral"] and len(shown["embeds"]) == 2,
                  shown.get("embeds"))
            check("help carries the english and the ukrainian",
                  len(shown["embeds"]) == 2
                  and "Two ways to reach her" in shown["embeds"][0].description
                  and "Два способи" in shown["embeds"][1].description)
            check("every description carries both languages",
                  all(" · " in c[1] and len(c[1]) <= 100 for c in slash.COMMANDS),
                  [(c[0], len(c[1])) for c in slash.COMMANDS if len(c[1]) > 100])
            check("what the bot says is bilingual",
                  all("\n" in v for k, v in slash.SAY.items() if k != "anchor"),
                  [k for k, v in slash.SAY.items()
                   if k != "anchor" and "\n" not in v])

            asker = FakeAuthor(3003, "Rowan")
            interaction = FakeInteraction(channel, asker)
            await relay.handle_slash(interaction, "ring", "the roof is leaking")
            check("the slash command deferred first", interaction.response.deferred)
            anchor = interaction.followup.messages[0]
            check("the question is posted visibly",
                  "the roof is leaking" in anchor["content"]
                  and not anchor["ephemeral"], anchor)

            async with relay.pool.acquire() as conn:
                row = await conn.fetchrow(
                    """
                    SELECT * FROM messages
                     WHERE metadata->>'via' = 'slash' ORDER BY created_at DESC
                     LIMIT 1
                    """
                )
            check("the command word rides in the body, slash and all",
                  row and row["body"] == "/ring the roof is leaking",
                  row["body"] if row else None)
            check("the anchor is what the answer will reply to",
                  row and row["metadata"]["message_id"] == "90001",
                  row["metadata"].get("message_id") if row else None)
            check("the doorbell went out", row and row["state"] == "sent",
                  row["state"] if row else None)

            # A command with no text still carries its word.
            await relay.handle_slash(FakeInteraction(channel, asker), "ping", "")
            async with relay.pool.acquire() as conn:
                check("a wordless command still says something",
                      await conn.fetchval(
                          "SELECT body FROM messages ORDER BY created_at DESC LIMIT 1"
                      ) == "/ping")

            # Wrong channel is refused, privately, and stores nothing.
            elsewhere = FakeChannel(5555)
            wrong = FakeInteraction(elsewhere, asker)
            async with relay.pool.acquire() as conn:
                count_before = await conn.fetchval("SELECT count(*) FROM messages")
            await relay.handle_slash(wrong, "", "hello from another room")
            check("another channel is refused privately",
                  wrong.response.messages
                  and wrong.response.messages[0]["ephemeral"],
                  wrong.response.messages)
            async with relay.pool.acquire() as conn:
                check("a refused command stores nothing",
                      await conn.fetchval("SELECT count(*) FROM messages")
                      == count_before)

            # Empty input is refused before anything is stored.
            empty = FakeInteraction(channel, asker)
            await relay.handle_slash(empty, "", "   ")
            check("an empty question is refused",
                  empty.response.messages
                  and not empty.response.deferred, empty.response.messages)

            # The rate limit applies to slash commands too.
            noisy_interaction = None
            for i in range(6):
                noisy_interaction = FakeInteraction(channel, FakeAuthor(4004, "Loud"))
                await relay.handle_slash(noisy_interaction, "", f"question {i}")
            check("slash commands are rate limited too",
                  noisy_interaction.response.messages
                  and "moment" in noisy_interaction.response.messages[0]["content"],
                  noisy_interaction.response.messages)

            # 10b. Formatting never costs an answer.
            raw = "It is just past 2am here."
            check("a model failure falls back to the raw answer",
                  await present.bilingual(raw, FakeOpenAI(fail=True), "m") == (raw, ""))
            check("no client falls back to the raw answer",
                  await present.bilingual(raw, None, "m") == (raw, ""))
            check("an empty response falls back to the raw answer",
                  await present.bilingual(raw, FakeOpenAI(reply=""), "m") == (raw, ""))
            check("a missing marker still posts what came back",
                  await present.bilingual(raw, FakeOpenAI(reply="**Hi**"), "m")
                  == ("**Hi**", ""))
            check("a marked response splits in two",
                  await present.bilingual(
                      raw, FakeOpenAI(reply=f"EN{present.SPLIT}UK"), "m")
                  == ("EN", "UK"))
            huge = "x" * (present.MAX_INPUT_CHARS + 1)
            unused = FakeOpenAI(reply="should not be called")
            check("an oversize answer skips formatting without a call",
                  await present.bilingual(huge, unused, "m") == (huge, "")
                  and not unused.calls)

            # 11. Chunking never exceeds the limit.
            check("chunker respects the limit",
                  all(len(c) <= 1900 for c in _chunks("word " * 5000)))
            check("short text is one chunk", _chunks("hello") == ["hello"])

            # 12. Outbound posts: text for the channel that answers nothing.
            async with relay.pool.acquire() as conn:
                messages_before_posts = await conn.fetchval(
                    "SELECT count(*) FROM messages")
            async def wait_for_post(post_id, timeout=6.0):
                """Poll GET /posts/{id} until it leaves 'pending'."""
                row = None
                for _ in range(int(timeout / 0.1)):
                    async with http.get(f"{base}/posts/{post_id}", headers=auth) as r:
                        row = await r.json()
                    if row.get("state") != "pending":
                        break
                    await asyncio.sleep(0.1)
                await asyncio.sleep(0.3)  # let the Ukrainian half go out too
                return row

            async with http.post(
                f"{base}/posts", json={"text": "hi", "idempotency_key": "k0"}
            ) as r:
                check("a post needs a token", r.status == 401, r.status)
            async with http.post(
                f"{base}/posts", headers=auth,
                json={"text": "   ", "idempotency_key": "k0"},
            ) as r:
                check("an empty post is refused", r.status == 400, r.status)
            async with http.post(
                f"{base}/posts", headers=auth, json={"text": "hi"}
            ) as r:
                check("a post without a key is refused", r.status == 400, r.status)
            async with http.post(
                f"{base}/posts", headers=auth,
                json={"text": "x" * (32 * 1024 + 1), "idempotency_key": "k0"},
            ) as r:
                check("an oversize post is refused", r.status == 413, r.status)
            async with relay.pool.acquire() as conn:
                check("refused posts store nothing",
                      await conn.fetchval("SELECT count(*) FROM outbound_posts") == 0)

            openai.reply = (
                "The **deploy** is done." + present.SPLIT + "**Деплой** завершено."
            )
            before = len(channel.sent)
            key = str(uuid.uuid4())
            async with http.post(
                f"{base}/posts", headers=auth,
                json={"text": "The deploy is done.", "idempotency_key": key},
            ) as r:
                stored = await r.json()
                check("post accepted", r.status == 201, r.status)
                check("stored row comes back pending with an id",
                      stored.get("state") == "pending"
                      and uuid.UUID(stored["id"]) and stored.get("text")
                      == "The deploy is done.", stored)

            landed = await wait_for_post(stored["id"])
            new = channel.sent[before:]
            check("post reaches the channel", len(new) == 2,
                  [m["content"][:30] for m in new])
            check("post is under Ilona's name, shaped like an answer",
                  new and new[0]["content"] == "**Ilona**\nThe **deploy** is done.",
                  new[0]["content"] if new else None)
            check("post is not a reply to anything",
                  new and all(m["reference"] is None for m in new))
            check("post has its ukrainian version",
                  len(new) == 2 and new[1]["content"] == "**Деплой** завершено.")
            check("row reads posted with the Discord message id",
                  landed.get("state") == "posted"
                  and new and landed.get("discord_message_id") == str(new[0]["id"])
                  and landed.get("posted_at") and landed.get("error") is None,
                  landed)

            # The same key again, even with other text: the original row,
            # and nothing more in the channel.
            before = len(channel.sent)
            async with http.post(
                f"{base}/posts", headers=auth,
                json={"text": "Something else entirely.", "idempotency_key": key},
            ) as r:
                again = await r.json()
                check("a repeated key returns the original row",
                      r.status == 200 and again.get("id") == stored["id"]
                      and again.get("text") == "The deploy is done."
                      and again.get("state") == "posted", again)
            await relay._deliver_posts()
            async with relay.pool.acquire() as conn:
                check("a repeated key stores nothing",
                      await conn.fetchval("SELECT count(*) FROM outbound_posts") == 1)
            check("a repeated key posts nothing", len(channel.sent) == before)

            # Twenty at once with one key is still one post.
            before = len(channel.sent)
            race_key = str(uuid.uuid4())

            async def racer():
                async with http.post(
                    f"{base}/posts", headers=auth,
                    json={"text": "Only once.", "idempotency_key": race_key},
                ) as r:
                    return r.status, (await r.json()).get("id")

            results = await asyncio.gather(*[racer() for _ in range(20)])
            raced = await wait_for_post(results[0][1])
            check("a burst with one key creates one row",
                  sorted(s for s, _ in results) == [200] * 19 + [201]
                  and len({i for _, i in results}) == 1, results[:3])
            check("a burst with one key posts once",
                  raced.get("state") == "posted"
                  and len(channel.sent) - before == 2, len(channel.sent) - before)

            # A long post is split; the id on the row is the first piece.
            openai.reply = None  # formatting returns nothing: the text goes raw
            before = len(channel.sent)
            async with http.post(
                f"{base}/posts", headers=auth,
                json={"text": "word " * 1500, "idempotency_key": str(uuid.uuid4())},
            ) as r:
                long_post = await r.json()
            long_landed = await wait_for_post(long_post["id"])
            pieces = channel.sent[before:]
            check("a long post is split under the Discord limit",
                  len(pieces) > 1 and all(len(m["content"]) <= 2000 for m in pieces),
                  [len(m["content"]) for m in pieces])
            check("a split post records its first message",
                  long_landed.get("state") == "posted" and pieces
                  and long_landed.get("discord_message_id") == str(pieces[0]["id"]))

            # Discord refuses: the row says failed, and it is not tried again.
            channel.fail = True
            before = len(channel.sent)
            async with http.post(
                f"{base}/posts", headers=auth,
                json={"text": "This one will not make it.",
                      "idempotency_key": str(uuid.uuid4())},
            ) as r:
                doomed = await r.json()
            failed_row = await wait_for_post(doomed["id"])
            check("a refused post reads failed with a reason",
                  failed_row.get("state") == "failed"
                  and "Discord said no" in (failed_row.get("error") or "")
                  and failed_row.get("discord_message_id") is None, failed_row)
            channel.fail = False
            await relay._deliver_posts()
            await relay._deliver_posts()
            check("a failed post is not retried", len(channel.sent) == before,
                  len(channel.sent) - before)

            # The bot died mid-delivery: failed, and not sent a second time.
            orphan = uuid.uuid4()
            async with relay.pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO outbound_posts
                           (id, from_system, idempotency_key, text, claimed_at)
                    VALUES ($1, 'muse', $2, 'half sent', now() - interval '10 minutes')
                    """,
                    orphan, str(orphan),
                )
            await relay._deliver_posts()
            async with http.get(f"{base}/posts/{orphan}", headers=auth) as r:
                orphaned = await r.json()
            check("an interrupted post is marked failed, not resent",
                  orphaned.get("state") == "failed"
                  and "interrupted" in (orphaned.get("error") or "")
                  and len(channel.sent) == before, orphaned)

            async with http.get(f"{base}/posts/{uuid.uuid4()}", headers=auth) as r:
                check("an unknown post is 404", r.status == 404, r.status)
            async with http.get(f"{base}/posts/nonsense", headers=auth) as r:
                check("a malformed post id is 400", r.status == 400, r.status)
            async with http.get(f"{base}/posts/{stored['id']}") as r:
                check("reading a post needs a token", r.status == 401, r.status)

            # None of it touched the question-and-answer table.
            async with relay.pool.acquire() as conn:
                check("posts leave the messages table alone",
                      await conn.fetchval(
                          "SELECT count(*) FROM messages") == messages_before_posts)

    finally:
        await relay.close()

    failed = [name for name, ok, _ in checks if not ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    if failed:
        print("failed: " + ", ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
