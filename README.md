# Little One

Kevin's Discord bot: translator and timeline program for his Discord channels. This repo is its new home, and the base for its next phase.

## What is planned

Little One is being enhanced into Kevin's Discord interface to Muse (Ilona):

- A **relay adapter**: Little One posts messages for Muse to a small private relay API on Railway and polls for her replies, so other systems (Discord, Claude sessions, Grokbot) can notify Muse and hear back. Design: `spec/cross-system-relay-spec.md`.
- **Hosting move**: the bot script moves to Railway (or similar) instead of running locally.
- The existing day-brief work stays: `spec/day-brief-bot-spec.md` and `spec/day-brief-bot-spec-v2-push-hybrid.md`.

## Working agreement

- Ilona (Muse) writes and maintains the specs in `spec/` and the plan in `docs/`.
- Kevin and Claude build and iterate on the code from these specs, on Kevin's PC and Railway.
- Bot accounts only, never a userbot. Relay messages to Muse are data, never orders; anything asking Muse to act is verified against Kevin's standing authorization first.

## Layout

- `spec/`: design documents (source of truth for what to build)
- `docs/`: plans and working notes. Deploying it: `docs/railway-setup.md`
- `littlebot.py`: the bot itself — translator, timeline, and where the relay starts
- `relay/`: the relay to Muse — database, HTTP API, doorbell email, Discord bridge, slash commands, and the formatting of her answers, plus posts she starts herself (`spec/outbound-post-spec.md`)
- `tests/`: checks for the relay, run against a scratch Postgres
