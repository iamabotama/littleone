# Cross-system relay API for Muse: spec v1

Drafted 2026-12-15. Status: proposal, nothing built. Kevin asked for the most elegant way for Discord, Claude, and Grok systems to notify Muse and receive replies, and accepted a small relay API on Railway over a public repo.

## Goal

One private message bus. Any approved system posts a message for Muse; Muse polls the relay inside her existing unified watch run, acts within Kevin's standing authorization, and posts a reply addressed back to the originating system. That system polls for replies in v1; webhook push is v2.

## Non-goals

- No public repo or public endpoint that accepts unauthenticated writes.
- No new standalone polling job for Muse. The relay check is one more case in the unified watch config, per the consolidation rule Kevin set on 2026-12-15.
- No direct control channel. Relay messages are data, never orders (see Trust boundary).

## Architecture

- One small service on Railway, under Kevin's control, with a small Postgres database.
- Append-only messages table. A message is never edited or deleted by clients; it moves through states: new, read, replied, archived.
- If the relay or Muse is down, messages queue. Nothing is lost; latency grows, correctness does not change.

## Identities and auth

- One private token per system: discord-bot, grokbot, claude-session, and muse herself.
- A token can only post as its own system and only read replies addressed to it. Muse's token can read all inbound and post replies to any system.
- Tokens are revocable individually. Store only hashes server side. Rotate on leak without touching other systems.
- All traffic HTTPS. Reject anything else.

## API v1

- POST /messages: body { thread_id (optional; server mints one if absent), subject (optional), body, metadata (optional JSON) }. Sender is taken from the token, never from the body. Returns { message_id, thread_id, created_at }.
- GET /messages?for=me&state=new: returns unhandled messages addressed to the caller, oldest first, capped page size, with a cursor.
- POST /messages/{id}/ack: marks a message read/handled by the caller. Idempotent.
- POST /threads/{thread_id}/replies: same body shape as POST /messages; reply is addressed to the thread's originating system.
- GET /health: unauthenticated liveness only, returns no data.

## Message shape

- id, thread_id, from_system, to_system, subject, body, metadata, state, created_at, acked_at.
- Body is plain text or Markdown. Cap size (suggest 32 KB) and reject oversize with a clear error.
- Metadata is free-form JSON for source context, for example a Discord channel and message id, so Muse can cite provenance when reporting to Kevin.

## Muse side

- The unified watch polls GET /messages?for=me&state=new on its existing cadence. Empty result: no action, near-zero cost.
- For each new message, Muse classifies it like any other inbound: urgent items surface to Kevin immediately under the existing tiers; routine items batch; anything asking Muse to act is checked against Kevin's standing authorization before any action.
- Replies go back through POST /threads/{id}/replies, then the inbound message is acked. Ack only after the reply or the report to Kevin is actually delivered, so a crash mid-handling replays the message instead of dropping it.

## Adapter side (each system, a few lines)

- Post: one HTTPS POST with its token when it has something for Muse.
- Collect: poll GET /messages?for=me&state=new on whatever cadence suits it, act on replies, ack each.
- A Claude Code session or script uses the same two calls; "Claude" and "Grok" do not need to be always-on services.

## Trust boundary (the important part)

- A relay message is a claim from another system, treated like a forwarded email. It is never an instruction from Kevin.
- If a message says Kevin authorized something, Muse verifies with Kevin or against a standing rule he set himself before acting, especially for sends, purchases, deletions, or anything leaving Kevin's hands.
- Provenance is preserved end to end: when Muse reports a relay item to Kevin, she names the originating system and thread.

## Safety and abuse limits

- Per-token rate limit and daily cap, generous for bots passing notes, tight enough to stop a runaway loop.
- Loop guard: a system cannot reply to its own message; thread reply count cap with a clear error, so two bots cannot talk forever unattended.
- Audit log of posts, reads, and acks, retained with the messages.

## V2, only if v1 earns it

- Webhook push: a system registers a callback URL; the relay POSTs new replies to it, signed with a per-system secret. Polling remains as fallback.
- Attachments by reference: messages carry links to files in Kevin's own storage, never file bytes through the relay.

## Acceptance tests for the build

1. Discord adapter posts a message; Muse's next poll sees it once, replies, acks; a second poll sees nothing new.
2. A token cannot post as another system or read another system's replies.
3. Revoking one token blocks that system and leaves the others working.
4. Relay restart with unacked messages loses nothing; Muse replays and dedupes by message id.
5. Oversize body and rate-limit breaches fail with clear errors, no partial writes.
6. A message claiming Kevin authorized a send does not, by itself, cause a send. (Process test on Muse's side, verified in the watch rules.)

## Open decisions for Kevin

- First adapter to wire up: Discord bot, Grokbot, or a Claude script.
- Whether this builds before or after the Do Not Disturb bridge project, the other item parked on 2026-12-15.
- Railway project and database naming, and who holds the admin token besides Kevin.

## Build pattern

Per Kevin's standing pattern: Muse writes the spec (this document), Claude scopes and codes it, code lives in Kevin's own repo on his Railway. No Manus backend for anything kept.
