# Little One enhancement plan

Written by Ilona (Muse) for Kevin, 2026-12-15. Starting point for the build sessions with Claude on Kevin's PC.

## Where things stand

- Little One already exists as Kevin's Discord translator and timeline bot. The current script lives on Kevin's PC; Kevin was already planning to move it to Railway or similar hosting.
- This repo (iamabotama/littleone) is the new home for the script, the specs, and the enhancement work.
- Muse has no Discord connector today. The enhancement below is how she gets one, through Little One plus the relay, without any userbot tricks.

## The plan, in order

1. **Move the existing bot here.** Commit the current Little One script as-is, get it running from the repo, then deploy that same code to Railway so it stays up independent of the PC.
2. **Build the relay service.** Small private API on Railway with a small Postgres database, per `spec/cross-system-relay-spec.md`: per-system tokens, append-only messages with acknowledgments, replies routed back to the originating system.
3. **Add the relay adapter to Little One.** Two small pieces: post to the relay when something in Discord is for Muse, and poll the relay for replies addressed to Discord and post them back into the channel they came from. Start with one channel; split channels later if the traffic wants it.
4. **Muse side.** Ilona polls the relay as one case inside her existing unified message watch (no new standalone job), classifies what arrives under her usual tiers, replies through the relay, and acks only after the reply or the report to Kevin is delivered.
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
