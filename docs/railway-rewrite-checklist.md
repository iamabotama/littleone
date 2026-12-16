# Little One: Railway rewrite checklist

For Claude working with Kevin on his PC. Goal: Little One (Discord translator and Ukraine timeline bot) runs on Railway instead of Kevin's PC, reading its config from environment variables. Keep the bot's behavior identical; this is a hosting and config change, not a feature change.

## 0. Secrets first (do not skip)

- The current Discord bot token and OpenAI API key appeared in a screenshot on 2026-12-16 and must be treated as exposed.
- Kevin resets the bot token in the Discord developer portal and rolls the OpenAI key in the OpenAI dashboard.
- Only the NEW values are used from here on, and they live only in: (a) Railway environment variables, or (b) a local `littleone.ini` that is gitignored. Never in code, never in a committed file.
- The repo is PUBLIC. `littleone.ini` and all `.ini` files are already gitignored; `littleone.example.ini` shows the shape with placeholders.

## 1. Config rewrite

- Change config loading so each value is read from an environment variable first (names: `DISCORD_BOT_TOKEN`, `DISCORD_APPLICATION_ID`, `DISCORD_PUBLIC_KEY`, `DISCORD_CHANNEL_ID`, `OPENAI_API_KEY`), falling back to the local `littleone.ini` file when the variable is absent, so Kevin can still run and test the bot on his PC.
- Fail fast at startup with a clear message naming the missing variable; do not start with a half-config.
- Do not change any translation, timeline, or channel behavior in this pass.

## 2. Railway readiness in the code

- Entry point: one clear start command (for example `python littleone.py`) that Railway can run; no interactive prompts, no input() calls.
- Dependencies pinned in `requirements.txt` (discord.py and the OpenAI client, at minimum).
- No writes to local disk that the bot depends on across restarts; Railway's filesystem is ephemeral. If the timeline feature keeps state, note what it is and flag it for the relay phase rather than solving it now.
- Logging to stdout/stderr only, so Railway's log view shows what the bot is doing.
- A crash should exit non-zero so Railway restarts it; no silent infinite retry loops.

## 3. Repo and Railway setup

- Kevin's existing bot script is added to this repo by Kevin; confirm `git status` shows no `.ini` file staged before any commit.
- Create the Railway project, connect this GitHub repo, set the five environment variables above with the NEW rotated values, and set the start command.
- Deploy, then verify in this order: bot shows online in Discord; a message in the watched channel gets a translation; the timeline function responds; Railway logs are clean for one full cycle.
- Kevin's PC copy stays as the fallback until the Railway instance has run clean for a day.

## 4. After this checklist

- The relay adapter work is specified in `spec/cross-system-relay-spec.md` and sequenced in `docs/little-one-enhancement-plan.md`. Do not start it in this pass.

Working agreement: Ilona (Muse) maintains the specs and plans in this repo; Kevin and Claude build and change the code.
