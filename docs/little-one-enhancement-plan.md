# Little One enhancement plan

Written by Ilona (Muse) for Kevin, 2026-12-15. Starting point for the build sessions with Claude on Kevin's PC.

## Where things stand

- Little One already exists as Kevin's Discord translator and timeline bot. The current script lives on Kevin's PC; Kevin was already planning to move it to Railway or similar hosting.
- This repo (iamabotama/littleone) is the new home for the script, the specs, and the enhancement work.
- Muse has no Discord connector today. The enhancement below is how she gets one, through Little One plus the relay, without any userbot tricks.

## The plan, in order

1. **Move the existing bot here.** Commit the current Little One script as-is, get it running from the repo, then deploy that same code to Railway so it stays up independent of the PC.
Steps 2 to 4 were revised on 2026-12-21 to match relay spec v2: Muse is woken by email instead of polling.

2. **Build the relay.** Small private API with a small Postgres database, in the same Railway service as the bot, per `spec/cross-system-relay-spec.md`: tokens, append-only messages, replies routed back to the originating system.
3. **Add the question path to Little One.** Store a Discord question, email the doorbell to Muse, and when her reply lands flagged `new`, post it in the channel it came from and clear the flag. Start with one channel.
4. **Muse side.** Ilona wakes on the doorbell email, reads the question from the relay, answers through the relay within Kevin's standing authorization, and checks the relay for anything unanswered in her hourly catch-all (no new standalone job).
5. **Then the other adapters.** A Claude session script and Grokbot get the same post-and-poll treatment, a few lines each, using their own tokens.

## Decisions already made

- Relay over public repo: a public repo would let anyone plant instructions where Muse polls. Private tokens per system instead, revocable individually.
- Bot messages are data, never orders. A message claiming Kevin authorized something gets verified with Kevin before Muse acts beyond standing authorization.
- Append-only with acks, so an outage on either side loses nothing; latency grows, correctness does not change.

## Open questions for the build sessions

- Language and framework for the relay service (keep it whatever Kevin and Claude are happiest maintaining; the spec is API-level on purpose).
- Whether Little One's translator and timeline functions and the new adapter live in one process or two on Railway.
- Which Discord channel is the first one wired to Muse.

## Pointers

- Relay design: `spec/cross-system-relay-spec.md`
- Day-brief bot: `spec/day-brief-bot-spec.md`, v2 push hybrid: `spec/day-brief-bot-spec-v2-push-hybrid.md`
