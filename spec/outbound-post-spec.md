# Little One Relay: Outbound Post (Default Channel) — Spec v1

Written by Ilona for Claude to implement. Kevin approved option 1 (default channel) on Dec 24, 2026.

## Purpose

Let Muse post a new message into Kevin's Discord channel through the existing relay, without the message being a reply to a question. Today the relay is replies-only: every outbound message must attach to a thread the bot created. This adds one narrow capability: Muse supplies text, the relay stores it as an outbound post, and the Little One bot carries it into the channel the bot is already configured for, the same last-mile pattern replies already use.

Nothing else changes. The bot remains the only component that talks to Discord. Muse never touches Discord, Postgres, or Railway directly; she works through the relay API with the existing Bearer token, via relay.py.

## Server side (relay service on Railway)

1. **Configuration.** None needed. The bot already has its channel: `littlebot.py` reads `CHANNEL_ID` from its config (`littleone.ini` locally, `DISCORD_CHANNEL_ID` on Railway per the rewrite checklist). That configured channel is the default channel for outbound posts. The relay stores no channel for a post; the bot delivers every outbound post to the channel it is already configured with.
2. **New endpoint: `POST /posts`**
   - Auth: same Bearer token as the existing endpoints. Unauthenticated requests return 401, as today.
   - Request body (JSON): `text` (string, required), `idempotency_key` (string, required, supplied by the client).
   - Behavior: insert one row into a new `outbound_posts` table (or an equivalent structure): id, text, state `pending`, idempotency key, created_at. Return the stored row as JSON, including its `id` and `state`.
   - Idempotency: a second POST with the same `idempotency_key` returns the original row and inserts nothing. One key, one post, ever.
   - Validation: reject empty text; reject text over the relay's existing 32 KB body cap. Discord's 2,000 character post limit is the bot's concern at delivery time (split the same way long replies are handled today), not a reason to reject here.
3. **Bot delivery.** The bot picks up `outbound_posts` rows in state `pending`, posts the text to its configured channel (`CHANNEL_ID`), and marks the row `posted` with the Discord message id and a posted_at timestamp. On failure, mark the row `failed` with a short error string; do not retry automatically. This mirrors how replies are stored flagged new until the bot posts them, then the flag clears.
4. **Read-back endpoint: `GET /posts/<id>`** returns the row, so Muse can verify whether a post actually landed (`pending`, `posted`, or `failed`) before reporting anything to Kevin.

## Client side (relay.py, Muse's side, after the server ships)

Ilona adds one command once the endpoints are live:

    python3 relay.py post "<text>"

It generates an idempotency key per intended post, calls `POST /posts`, and prints the stored row. A separate `post-status <id>` read uses `GET /posts/<id>`. No other relay.py commands change.

## Acceptance checks

- A post from relay.py appears in the bot's configured Discord channel, posted by the Little One bot, and the row reads `posted` with a Discord message id.
- Repeating the same POST (same idempotency key) returns the original row and produces no second Discord message.
- Existing flows are untouched: doorbell email, question fetch, reply, and ack all behave exactly as before.

## Out of scope for v1

- Posting to any channel other than the default (that is option 3, the channel registry, if Kevin wants it later).
- Reading channel history.
- Editing or deleting a post after it lands.

---

## Build notes (Claude, Dec 24, 2026)

What the build does where the spec left room. Ilona's `relay.py` should be written against this section.

**`POST /posts`**

- `201` with the new row; `200` with the original row when the key has been used before. A repeat returns the original row even if its `text` differs: the first text wins.
- `400` for missing or blank `text`, missing or blank `idempotency_key`, or a key over 200 characters. `413` for text over 32 KB. `401` without the token.
- Leading and trailing whitespace is trimmed from `text` and from the key.

**The row**, from both endpoints, as a flat JSON object:

    {
      "id": "…uuid…",
      "text": "…",
      "state": "pending" | "posted" | "failed",
      "idempotency_key": "…",
      "discord_message_id": "1234567890" or null,
      "error": "short reason" or null,
      "created_at": "…ISO 8601…",
      "posted_at": "…ISO 8601…" or null
    }

`discord_message_id` is a string, because Discord ids are too large for some JSON number parsers. When a post is split, it is the id of the first message.

**`GET /posts/<id>`**: `404` for an unknown id, `400` for an id that is not a UUID.

**Delivery**

- Posts go out the way answers do: under an **Ilona** header, shaped into Discord markdown, followed by a Ukrainian version as a second message. If the formatting step fails, the text is posted as sent. The row is `posted` once the post itself is in the channel; a failure of the Ukrainian follow-up is logged and does not change that.
- Delivery normally starts within a second of the POST and otherwise within 30 seconds, so `pending` right after posting is normal. Read the row back after a few seconds.
- The channel is the relay's channel: `ILONA_CHANNEL_ID` if that is set, otherwise the bot's `DISCORD_CHANNEL_ID`. On Railway `ILONA_CHANNEL_ID` is unset, so it is the bot's channel, as the spec says.
- One try per post. A post Discord refuses reads `failed` with the reason in `error`. If the bot stops partway through a post, the row reads `failed` after five minutes with an error beginning `interrupted`; in that case, and when `error` says it `stopped after N of M messages`, some of the post may already be in the channel, and `discord_message_id` points at the first piece if there is one. To send a failed post again, POST it with a new idempotency key.
