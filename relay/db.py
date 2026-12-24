"""The relay's database: one append-only messages table, plus a scratch
table for the little pieces of state Railway's ephemeral disk cannot keep.

A message is never edited or deleted by a client; only its state moves
forward. Question: new -> sent -> answered. Reply: new -> delivering ->
delivered.

Outbound posts live in their own table: text Muse wants put in the channel
that is not an answer to anything. Post: pending -> posted, or -> failed.
"""

import json
import uuid

import asyncpg

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id                  UUID PRIMARY KEY,
    thread_id           UUID NOT NULL,
    from_system         TEXT NOT NULL,
    to_system           TEXT NOT NULL,
    subject             TEXT,
    body                TEXT NOT NULL,
    metadata            JSONB NOT NULL DEFAULT '{}'::jsonb,
    state               TEXT NOT NULL,
    in_reply_to         UUID REFERENCES messages(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    emailed_at          TIMESTAMPTZ,
    doorbell_count      INT NOT NULL DEFAULT 0,
    delivery_started_at TIMESTAMPTZ,
    stale_notice_at     TIMESTAMPTZ,
    acked_at            TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS messages_inbox ON messages (to_system, state, created_at);

-- One reply per question. The database, not the handler, is what stops a
-- retried POST from posting the same answer twice.
CREATE UNIQUE INDEX IF NOT EXISTS messages_one_reply
    ON messages (in_reply_to) WHERE in_reply_to IS NOT NULL;

-- Text Muse wants posted in the channel that is not a reply to a question.
-- No channel is stored: the bot delivers to the channel it is configured
-- with. The unique key is what makes one idempotency key one post, ever.
CREATE TABLE IF NOT EXISTS outbound_posts (
    id                 UUID PRIMARY KEY,
    from_system        TEXT NOT NULL,
    idempotency_key    TEXT NOT NULL,
    text               TEXT NOT NULL,
    state              TEXT NOT NULL DEFAULT 'pending',
    error              TEXT,
    discord_message_id TEXT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    claimed_at         TIMESTAMPTZ,
    posted_at          TIMESTAMPTZ,
    UNIQUE (from_system, idempotency_key)
);

CREATE INDEX IF NOT EXISTS outbound_posts_pending
    ON outbound_posts (created_at) WHERE state = 'pending';

CREATE TABLE IF NOT EXISTS bot_state (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

# Body cap from the spec. Oversize is rejected rather than truncated.
MAX_BODY_BYTES = 32 * 1024


async def _init_connection(conn):
    await conn.set_type_codec(
        "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
    )


async def connect(database_url):
    """Open the pool and make sure the schema is there."""
    pool = await asyncpg.create_pool(
        database_url, min_size=1, max_size=5, init=_init_connection
    )
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)
    return pool


# --- questions -------------------------------------------------------------


async def add_question(pool, body, metadata, subject=None, from_system="discord-bot"):
    """Store a question for Muse. Ids are random UUIDs: the doorbell's
    safety rests on "no matching message, no action", so they must not be
    guessable."""
    message_id = uuid.uuid4()
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            """
            INSERT INTO messages (id, thread_id, from_system, to_system,
                                  subject, body, metadata, state)
            VALUES ($1, $1, $2, 'muse', $3, $4, $5::jsonb, 'new')
            RETURNING *
            """,
            message_id, from_system, subject, body, metadata,
        )


async def mark_emailed(pool, message_id):
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE messages
               SET state = 'sent', emailed_at = now(),
                   doorbell_count = doorbell_count + 1
             WHERE id = $1
            """,
            message_id,
        )


async def get_message(pool, message_id, for_system):
    """A message, but only to the system it is addressed to."""
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT * FROM messages WHERE id = $1 AND to_system = $2",
            message_id, for_system,
        )


async def waiting_for(pool, system, limit=50):
    """Messages still waiting on this system: Muse's hourly catch-all."""
    async with pool.acquire() as conn:
        return await conn.fetch(
            """
            SELECT * FROM messages
             WHERE to_system = $1 AND state IN ('new', 'sent')
             ORDER BY created_at
             LIMIT $2
            """,
            system, limit,
        )


async def recent_question_count(pool, author_id, minutes):
    async with pool.acquire() as conn:
        return await conn.fetchval(
            """
            SELECT count(*) FROM messages
             WHERE in_reply_to IS NULL
               AND metadata->>'author_id' = $1
               AND created_at > now() - make_interval(mins => $2)
            """,
            str(author_id), minutes,
        )


async def questions_today(pool):
    async with pool.acquire() as conn:
        return await conn.fetchval(
            """
            SELECT count(*) FROM messages
             WHERE in_reply_to IS NULL AND from_system = 'discord-bot'
               AND created_at > now() - interval '1 day'
            """
        )


# --- replies ---------------------------------------------------------------


async def add_reply(pool, thread_id, in_reply_to, body, from_system):
    """Store Muse's answer and close the question.

    Returns (row, created). A second POST for the same question returns
    the first reply with created=False, so a retry cannot double-post.
    """
    async with pool.acquire() as conn:
        async with conn.transaction():
            question = await conn.fetchrow(
                """
                SELECT * FROM messages
                 WHERE id = $1 AND thread_id = $2 AND in_reply_to IS NULL
                """,
                in_reply_to, thread_id,
            )
            # Only the system a question was addressed to may answer it,
            # and nothing may reply to its own message.
            if question is None or question["to_system"] != from_system:
                return None, False
            existing = await conn.fetchrow(
                "SELECT * FROM messages WHERE in_reply_to = $1", in_reply_to
            )
            if existing is not None:
                return existing, False
            reply = await conn.fetchrow(
                """
                INSERT INTO messages (id, thread_id, from_system, to_system,
                                      subject, body, metadata, state, in_reply_to)
                VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, 'new', $8)
                RETURNING *
                """,
                uuid.uuid4(), thread_id, from_system, question["from_system"],
                question["subject"], body, question["metadata"], in_reply_to,
            )
            await conn.execute(
                "UPDATE messages SET state = 'answered' WHERE id = $1", in_reply_to
            )
            return reply, True


async def claim_replies(pool, to_system, limit=10, stale_minutes=5):
    """Take ownership of replies waiting to go out.

    Claiming first stops the sweep and the in-process handoff from posting
    the same answer twice. A claim older than stale_minutes is treated as
    a crash and picked up again, so a crash repeats an answer rather than
    losing one.
    """
    async with pool.acquire() as conn:
        return await conn.fetch(
            """
            UPDATE messages SET state = 'delivering', delivery_started_at = now()
             WHERE id IN (
                   SELECT id FROM messages
                    WHERE to_system = $1 AND in_reply_to IS NOT NULL
                      AND (state = 'new'
                           OR (state = 'delivering'
                               AND delivery_started_at < now()
                                   - make_interval(mins => $3)))
                    ORDER BY created_at
                    LIMIT $2
                    FOR UPDATE SKIP LOCKED)
            RETURNING *
            """,
            to_system, limit, stale_minutes,
        )


async def mark_delivered(pool, message_id):
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE messages SET state = 'delivered', acked_at = now() WHERE id = $1",
            message_id,
        )


async def release_claim(pool, message_id):
    """Posting failed: put it back so the next sweep tries again."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE messages SET state = 'new', delivery_started_at = NULL WHERE id = $1",
            message_id,
        )


async def ack(pool, message_id, system):
    async with pool.acquire() as conn:
        result = await conn.execute(
            "UPDATE messages SET acked_at = now() WHERE id = $1 AND to_system = $2",
            message_id, system,
        )
        return result.endswith("1")


# --- outbound posts ----------------------------------------------------------


async def add_post(pool, text, idempotency_key, from_system):
    """Store a post for the channel.

    Returns (row, created). A second call with the same key returns the
    first row with created=False and stores nothing, whatever text it
    carries, so a retry cannot put a second message in the channel.
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO outbound_posts (id, from_system, idempotency_key, text)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (from_system, idempotency_key) DO NOTHING
            RETURNING *
            """,
            uuid.uuid4(), from_system, idempotency_key, text,
        )
        if row is not None:
            return row, True
        row = await conn.fetchrow(
            """
            SELECT * FROM outbound_posts
             WHERE from_system = $1 AND idempotency_key = $2
            """,
            from_system, idempotency_key,
        )
        return row, False


async def get_post(pool, post_id, for_system):
    """A post, but only to the system that made it."""
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT * FROM outbound_posts WHERE id = $1 AND from_system = $2",
            post_id, for_system,
        )


async def claim_posts(pool, limit=10):
    """Take ownership of posts waiting to go out, oldest first.

    A post is claimed once and never again: unlike a reply, a post that
    fails or is interrupted is not retried, so nothing here picks up an
    old claim. The state stays 'pending' while it is on its way.
    """
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            UPDATE outbound_posts SET claimed_at = now()
             WHERE id IN (
                   SELECT id FROM outbound_posts
                    WHERE state = 'pending' AND claimed_at IS NULL
                    ORDER BY created_at
                    LIMIT $1
                    FOR UPDATE SKIP LOCKED)
            RETURNING *
            """,
            limit,
        )
    return sorted(rows, key=lambda row: row["created_at"])


async def mark_posted(pool, post_id, discord_message_id):
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE outbound_posts
               SET state = 'posted', posted_at = now(), error = NULL,
                   discord_message_id = $2
             WHERE id = $1
            """,
            post_id, str(discord_message_id),
        )


async def mark_post_failed(pool, post_id, error, discord_message_id=None):
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE outbound_posts
               SET state = 'failed', error = $2, discord_message_id = $3
             WHERE id = $1 AND state = 'pending'
            """,
            post_id, error[:300],
            str(discord_message_id) if discord_message_id else None,
        )


async def fail_interrupted_posts(pool, stale_minutes=5):
    """Posts claimed and then never finished: the bot stopped mid-delivery.

    They are not sent again, because part or all of one may already be in
    the channel. They are marked failed so the sender can see it and
    decide, rather than left reading 'pending' forever.
    """
    async with pool.acquire() as conn:
        return await conn.fetch(
            """
            UPDATE outbound_posts
               SET state = 'failed',
                   error = 'interrupted mid-delivery; it may or may not '
                           'have reached the channel'
             WHERE state = 'pending'
               AND claimed_at < now() - make_interval(mins => $1)
            RETURNING *
            """,
            stale_minutes,
        )


# --- backstops -------------------------------------------------------------


async def doorbells_to_resend(pool, after_minutes=15):
    """Questions emailed once and still unanswered: ring once more."""
    async with pool.acquire() as conn:
        return await conn.fetch(
            """
            SELECT * FROM messages
             WHERE state = 'sent' AND doorbell_count = 1
               AND emailed_at < now() - make_interval(mins => $1)
            """,
            after_minutes,
        )


async def questions_gone_quiet(pool, after_minutes=60):
    """Questions still open well past the point of saying so in the channel."""
    async with pool.acquire() as conn:
        return await conn.fetch(
            """
            UPDATE messages SET stale_notice_at = now()
             WHERE id IN (
                   SELECT id FROM messages
                    WHERE state IN ('new', 'sent') AND in_reply_to IS NULL
                      AND from_system = 'discord-bot'
                      AND stale_notice_at IS NULL
                      AND created_at < now() - make_interval(mins => $1)
                    FOR UPDATE SKIP LOCKED)
            RETURNING *
            """,
            after_minutes,
        )


# --- scratch state ---------------------------------------------------------


async def state_get(pool, key):
    async with pool.acquire() as conn:
        return await conn.fetchval("SELECT value FROM bot_state WHERE key = $1", key)


async def state_set(pool, key, value):
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO bot_state (key, value) VALUES ($1, $2)
            ON CONFLICT (key) DO UPDATE SET value = $2, updated_at = now()
            """,
            key, value,
        )
