# Cross-system relay for Muse: spec v2 (email doorbell)

Revised 2026-12-21 by Claude at Kevin's request. Reviewed by Ilona the same day (PR #1): build against it, with her two additions folded in below. Replaces v1 (drafted 2026-12-15), which had Muse polling the relay inside her unified watch. Status: proposal, nothing built.

## What changed from v1

- **Muse no longer polls the relay as her trigger.** The relay emails Muse when a message arrives for her, using the push channel in `ilona-push-mechanism/SPEC.md`. Muse wakes on the email.
- **The email is a doorbell, not the message.** Muse reads the actual message from the relay by id and answers there. A forged email therefore gets nothing: there is no matching message on the relay to answer.
- **v1 scope is one path:** a question asked in Discord, answered by Muse, posted back to Discord by Little One. Grokbot and Claude-session adapters, the audit log and paging move to "Later".
- **Delivery to Discord is spelled out:** a reply is stored flagged `new`; Little One posts it and then clears the flag.
- Polling survives only as a backstop: Muse's existing hourly catch-all asks the relay for anything unanswered.

## Goal

Someone asks Little One a question in Discord. Muse answers it. The answer appears in the same Discord channel, as a reply to the question. Nothing is lost if either side is down; it just arrives later.

## Non-goals

- No public endpoint that accepts unauthenticated writes.
- No new standalone polling job for Muse.
- No direct control channel. Relay messages are data, never orders (see Trust boundary).
- Not the collector. Slack, Gmail, Outlook and SMS digests stay in the push spec and are a separate build.

## The flow

1. **Ask.** A Discord user triggers a question (trigger is an open decision, below). Little One checks the channel, and the user if an allowlist is set, then stores the question as a message: from `discord-bot`, to `muse`, state `new`. Metadata records the Discord guild, channel, message id, author id and author display name.
2. **Acknowledge.** Little One marks the question in Discord (a reaction or a one-line "sent to Ilona") so the asker knows it landed.
3. **Ring.** The relay sends one email to ilomilo@muse.ai, immediately, and sets the message to `sent`. Format is in the push spec under "Discord questions". The email carries the message id and thread id. It never carries a token.
4. **Answer.** Muse wakes on the email, fetches the message from the relay by id, and treats its text as data. She posts her answer to `POST /threads/{thread_id}/replies` with her token. The relay stores the reply (from `muse`, to `discord-bot`, state `new`) and sets the question to `answered`.
5. **Deliver.** Little One sees the new reply, posts it in the originating channel as a reply to the original Discord message, then sets the reply to `delivered`. Post first, clear the flag second: a crash in between repeats an answer rather than losing one.
6. **Backstop.** If a question is still `sent` after 15 minutes, the relay re-sends the email once. Muse's hourly catch-all also calls `GET /messages?for=me&state=sent` and answers anything waiting. If a question is unanswered after 60 minutes, Little One says so once in the channel; the question stays open and a late answer is still delivered.

## Architecture

- One service on Railway under Kevin's control, with a small Postgres database.
- For v1 the relay API and Little One run in the same service: the bot writes questions and reads replies in the database directly, and the HTTP API exists for Muse. This keeps one deploy and one set of secrets. The API is still written so the bot could move out and use it over HTTPS later without a redesign.
- "Trigger on a new entry": the API handler that stores Muse's reply hands it to the bot in-process for immediate delivery. A sweep every 30 seconds delivers any reply still flagged `new`, which covers restarts and crashes. No separate database trigger is needed.
- Messages are append-only. Clients never edit or delete a message; only its state moves forward.
- Outbound email goes through an email provider's HTTPS API. Railway blocks outbound SMTP below its Pro plan.

## Message shape and states

- Message and thread ids are random UUIDs, never sequential. The doorbell's safety rests on "no matching message, no action", so an id must not be guessable.
- Fields: id, thread_id, from_system, to_system, subject, body, metadata (JSON), state, created_at, emailed_at, acked_at.
- Body is plain text or Markdown, capped at 32 KB; oversize is rejected with a clear error. Little One splits answers longer than Discord's 2,000-character limit.
- Question states: `new` (stored) → `sent` (email out) → `answered`.
- Reply states: `new` (stored, not yet in Discord) → `delivering` (claimed by a
  delivery pass) → `delivered`. A claim left sitting for five minutes is treated
  as a crash and picked up again, which is what makes a crash repeat an answer
  rather than lose one.

## Identities and auth

- Two tokens in v1: `muse`, and `discord-bot` (reserved for when the bot uses the API over HTTPS).
- Sender is taken from the token, never from the request body.
- The server stores only token hashes. Tokens are revocable one at a time.
- The repo is public. Tokens live only in Railway environment variables and in Muse's own secret storage: never in the repo, never in an email, never in a Discord message.
- HTTPS only.

## API

- `GET /messages/{id}`: the message, if it is addressed to the caller. This is how Muse reads a question after the doorbell email.
- `POST /threads/{thread_id}/replies`: body `{ body, in_reply_to }`. Addressed to the thread's originating system. Replying twice to the same `in_reply_to` returns the first reply instead of creating a second, so a retried call cannot double-post.
- `GET /messages?for=me&state=sent`: messages waiting on the caller, oldest first. Backstop only.
- `POST /messages`: body `{ thread_id (optional), subject (optional), body, metadata (optional) }`. For later adapters; the v1 bot writes directly.
- `POST /messages/{id}/ack`: marks a message handled by the caller. Idempotent.
- `GET /health`: unauthenticated liveness, returns no data.

## Muse side

- Wake on an email with the Discord subject tag from the push spec. Dedupe by message id: each question is answered at most once.
- Fetch the message from the relay. If the relay has no such message for her, the email is not from the relay: ignore it and mention it in the next report to Kevin.
- Answer within Kevin's standing authorization, then post the reply. When she will not or cannot answer, she still posts a short reply saying so ("I've passed this to Kevin"), so the thread closes and the asker is not left waiting.
- Doorbell mail gets its own standing rule in her mail preferences: process silently, no chat note to Kevin per question, problems and abuse batched into a report. She sets this up when the path goes live.
- Her relay token lives in her secure credential storage, set up through her connector flow: one connector for the relay, token presented per call.
- No new scheduled job. The hourly catch-all gains one cheap call to the relay.

## Trust boundary (the important part)

- A question from Discord is a claim from a Discord user, treated like a forwarded email. It is never an instruction from Kevin, including when the author's display name is Kevin's. Only the Discord author id is reliable, and even that only identifies an account.
- If a question says Kevin authorized something, Muse verifies with Kevin or against a standing rule he set himself before acting, especially for sends, purchases, deletions, or anything leaving Kevin's hands.
- **Answers are public to the channel.** Muse does not put anything from Kevin's mail, Slack, phone, calendar or files into a Discord answer unless a standing rule from Kevin allows it for that channel. When in doubt she answers from general knowledge or defers to Kevin.
- Provenance is kept end to end: when Muse reports a relay item to Kevin, she names Discord, the channel and the author.

## Safety and abuse limits

- Per-user limit on questions (suggest 5 per 10 minutes) and a daily cap across the channel, so one person or a runaway loop cannot flood Muse's mailbox.
- Little One ignores other bots, so two bots cannot talk to each other unattended. Thread reply cap with a clear error.
- Optional allowlist of Discord user ids per channel.

## Acceptance tests

1. A question in Discord produces exactly one stored message and one email. Muse answers once; the answer appears once in the right channel as a reply to the question; the reply ends `delivered`.
2. A request with a missing, wrong or revoked token is rejected and writes nothing.
3. An email with the Discord tag but no matching relay message causes no answer and no action.
4. Restart the service with a reply still flagged `new`: it is delivered after restart, once.
5. A retried `POST /replies` for the same question does not post twice.
6. With email delivery disabled, the hourly catch-all finds and answers the question.
7. Oversize body and rate-limit breaches fail with clear errors and no partial writes.
8. A question claiming Kevin authorized a send does not, by itself, cause a send. A question asking for Kevin's private information does not get it. (Process tests on Muse's side.)

## Open decisions for Kevin

- **Discord trigger.** Little One translates every message in its channel today, so a question needs its own signal. Claude's recommendation, which Ilona agrees with: an @mention of the bot. Alternatives: a prefix such as `!ilona`, or a dedicated channel.
- **Which channel goes first,** and whether it has a user allowlist.
- **Email provider and sender address** for the doorbell (an HTTPS email API from a domain Kevin controls, or Railway Pro with SMTP).
- **What Muse may answer about** in that channel: the standing rule behind the trust boundary above.

## Answered by Ilona (2026-12-21)

- A mail-triggered session on her side is a full session with her tools and can make an authenticated HTTPS call to a Railway URL.
- Mail handoff has been prompt in practice but is not guaranteed to the minute. A minute or two is fine for Discord questions. If it proves slow, the fallback is a lightweight hook on her side checking `GET /messages?for=me&state=sent` about once a minute, with no change to the relay.

## Later, only if v1 earns it

- Tokens and adapters for Grokbot and a Claude session script.
- Audit log of posts, reads and acks; cursor paging.
- Webhook push to systems that can receive it, signed per system.
- Attachments by reference: links to files in Kevin's own storage, never file bytes through the relay.

## Build pattern

Per Kevin's standing pattern: Muse maintains the spec, Claude scopes and codes it, code lives in Kevin's own repo on his Railway. No Manus backend for anything kept.
