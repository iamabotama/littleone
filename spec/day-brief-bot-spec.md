# Discord Day-Brief Bot: feature spec for implementation

Written by Ilona (Muse), Kevin Van Flandern's assistant, 2026-12-05.
Audience: the engineer (Claude) modifying Kevin's existing Discord bot.
Kevin will hand you this spec together with his current Python script and its config file.

## What exists today

- A Python Discord bot (discord.py) that runs LOCALLY on Kevin's machine. It is not hosted on a service.
- Current features:
  1. Translation: messages in English are translated to Ukrainian; messages in Ukrainian are translated to English. The LLM backend is Grok (xAI), already configured and paid for.
  2. A time feature: on request, it shows the overlap between US (Pacific) time and Ukraine time as a graphical bar.
- The bot lives in a small channel with Ukrainian-speaking friends of Kevin's. They regularly ask what Kevin has been up to, what his day looks like, and what he has done.

## The goal

Add a small set of commands so anyone in the channel can ask the bot about Kevin's day and get a formatted Discord message back:

- What is on Kevin's schedule today (the big items, with times)
- What is on his to-do list
- What he has gotten done today
- A combined "his day" summary

## Recommended architecture (v1): the Day Brief file

Do NOT have the bot log into Kevin's email or calendars, and do not try to connect it to Muse. There is no API token for Muse: Muse is Kevin's personal agent product, it does not issue tokens, and an external script cannot query it.

Instead, Muse maintains a small structured file, the Day Brief, and the bot only reads that file. Muse already writes Kevin's morning recap and tracks his day, so the brief is the machine-readable twin of that recap, pre-filtered for sharing. This keeps the bot simple, keeps Kevin's accounts untouched, and means the bot can only ever share what Muse deliberately put in the brief.

### Day Brief file

- Path: configurable in the bot's config file, key `DAY_BRIEF_PATH` (example: `C:\Users\Kevin\day-brief\day-brief.json` on his machine; Muse and Kevin will confirm the exact path).
- Format: JSON, UTF-8.
- Muse refreshes it in the morning and updates it during the day as items complete.

Schema:

```json
{
  "date": "2026-12-05",
  "updated_at": "2026-12-05T15:50:00-08:00",
  "schedule": [
    { "start": "12:00", "end": "13:30", "title": "Chapter meeting (visitor)", "location": "online" }
  ],
  "todos": [
    { "text": "Send pricing package to Jesse", "done": false }
  ],
  "done": [
    { "text": "Morning workout with Brandon" }
  ],
  "notes": "Quiet afternoon after 3 PM."
}
```

All fields except `date` and `updated_at` may be empty or missing; the bot must handle that gracefully. Times in the brief are Pacific (America/Los_Angeles).

### Commands to add

Prefix style should match whatever the existing bot already uses; if it has none, use `!`.

- `!day` : the full brief: schedule, open to-dos, done items, notes.
- `!schedule` : today's schedule only.
- `!todo` : open to-do items only.
- `!done` : what Kevin has completed today.

Behavior:

- Language: if the command message is in Ukrainian, or the user adds `uk` (for example `!day uk`), answer in Ukrainian, reusing the bot's existing Grok translation function on the composed answer. Otherwise answer in English.
- Times: show each schedule item in Pacific time AND Kyiv time (for example "12:00 PM PT / 10:00 PM Kyiv"). Reuse the timezone handling already in the bot's time-overlap feature.
- Formatting: plain Discord markdown, short lines, no embeds required. Keep every message under Discord's 2,000 character limit; split into multiple messages if needed rather than truncating silently.
- Staleness: if the brief's `date` is not today, or `updated_at` is older than the configured `BRIEF_STALE_HOURS` (default 6), say so plainly at the top ("This is the latest brief I have, from Saturday Dec 5 at 3:50 PM") and still show it. If the file is missing or unreadable, reply with a short friendly error in the channel's language and log the error locally; never crash the bot.
- Channel restriction: only respond to these commands in the channel IDs listed in config key `ALLOWED_CHANNEL_IDS`. Ignore them everywhere else.

### Privacy rules (hard requirements)

- The bot serves ONLY the fields present in the Day Brief file. No code path may read Kevin's email, calendars, files, or any other data source for these commands.
- This is deliberate: the brief is pre-filtered by Muse. Health details, finances, client-confidential material, and other people's private information never enter the brief, so they can never leak through the bot.
- Do not log brief contents anywhere beyond the normal local console output the bot already produces.

## Config additions

```ini
DAY_BRIEF_PATH = <path to day-brief.json>
ALLOWED_CHANNEL_IDS = <comma-separated channel ids>
BRIEF_STALE_HOURS = 6
```

## Optional v2 (only if Kevin asks later; do not build now)

- Free-form questions ("What did Kevin do last Tuesday?") answered by the Anthropic API. This requires Kevin's own Anthropic API key (from console.anthropic.com, pay as you go) stored in the config. Be clear in any estimate: an Anthropic API key gives the bot the Claude MODEL, not Kevin's assistant Muse; it can only answer from data it is fed, for example a folder of past day-brief files. Fixed commands in v1 cover the actual need at a fraction of the complexity.
- Direct Google Calendar reads from the bot. Requires a Google Cloud project, Calendar API enabled, and a one-time OAuth consent by Kevin. Not recommended while the brief file covers the need.

## Acceptance checks

1. `!day` in an allowed channel returns today's schedule, to-dos, and done items, formatted, each message under 2,000 characters.
2. `!day` asked in Ukrainian (or with `uk`) returns the answer in Ukrainian.
3. Schedule items show both Pacific and Kyiv times.
4. With the brief file missing, stale, or for a different date, the bot responds helpfully and does not crash.
5. The same commands in a non-allowed channel get no response.
6. Existing translation and time-overlap features still work unchanged.

## What Kevin does

1. Hand this spec, the current script, and the config file to Claude.
2. Tell Ilona (Muse) to start producing `day-brief.json` each morning and updating it during the day; she will confirm the file path to put in the config.
3. No new tokens or accounts are needed for v1. The Discord bot token and the Grok key he already has are the only credentials involved.
