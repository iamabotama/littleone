# Setting up Little One and the relay on Railway

Step by step, for Kevin. Everything in this file is done in a browser
except the two `curl` checks at the end. Expect about half an hour,
most of it waiting for a DNS record to verify.

Nothing here needs a code change. The relay stays switched off until
`DATABASE_URL`, `RELAY_MUSE_TOKEN` and `RELAY_PUBLIC_URL` are all set,
so you can deploy the bot first and add the relay when you are ready.

## 0. Rotate the two secrets first

The old Discord bot token and OpenAI key were in a screenshot on
2026-12-16 and must be treated as exposed.

- Discord Developer Portal → your application → Bot → **Reset Token**.
- OpenAI dashboard → API keys → roll the key.

Use only the new values from here on. They go in Railway's variables,
nowhere else. The repo is public.

## 1. Create the project

1. Railway → **New Project** → **Deploy from GitHub repo** → `iamabotama/littleone`.
2. Railway finds the `Dockerfile` and builds from it. No start command to set.
3. The first build will fail to start, because no variables are set yet.
   That is expected; keep going.

## 2. Add Postgres

1. In the project: **+ New** → **Database** → **PostgreSQL**.
2. Leave it alone. You never connect to it by hand; the bot creates its
   own tables on first start.

Keep the database in the **same project** as the bot. A database in
another project cannot be referenced and its private hostname will not
resolve.

## 3. Generate the public address

The bot's service → **Settings** → **Networking** → **Generate Domain**.
Railway gives you something like `littleone-production.up.railway.app`.
That, with `https://` in front, is `RELAY_PUBLIC_URL`.

Leave the **Health Check Path** empty. It is tempting to point it at
`/health`, but that path only answers once the relay is up, so a relay
that failed to start would fail the deploy and take the translator and
timeline down with it. The whole point of the relay being optional is
that it cannot do that.

## 4. Set up the doorbell email

Railway blocks outbound SMTP below its Pro plan, so the default route is
an HTTPS email API. Resend's free tier, at the time of writing, covers
3,000 emails a month and 100 a day, which is far more than a Discord
channel will ever ring. Check their pricing page for the current figure.

1. Sign up at resend.com.
2. **Domains** → **Add Domain** → `vftech.io` (or a subdomain such as
   `mail.vftech.io`, which keeps this traffic away from your main
   domain's sending reputation).
3. Add the DNS records Resend shows you at your domain registrar, then
   wait for it to go green. This is the slow step.
4. **API Keys** → **Create API Key**, sending permission only. Copy it
   once; Resend does not show it again.

Your `MAIL_FROM` is then something like `Little One <littleone@vftech.io>`,
on the domain you verified.

**If you would rather use SMTP:** upgrade Railway to Pro and set
`MAIL_PROVIDER=smtp` with `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME` and
`SMTP_PASSWORD` instead of the Resend pair. Everything else is the same.

**To try the path without sending anything:** set `MAIL_PROVIDER=none`.
The bot logs the email it would have sent and otherwise behaves
normally, which is a good way to see the flow before DNS is verified.

## 5. Make the relay token

This is the password Muse uses to answer. Make a long random one:

```
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Give it to Ilona by pasting it into her credential or connector setup
directly. Not in a chat message, not in an email, not in the repo.

## 6. Set the variables

Bot service → **Variables**. `DATABASE_URL` is a reference, so type the
`${{...}}` form exactly; Railway's autocomplete will offer it.

| Variable | Value |
| --- | --- |
| `DISCORD_BOT_TOKEN` | the new token from step 0 |
| `DISCORD_CHANNEL_ID` | the channel Little One already watches |
| `OPENAI_API_KEY` | the rolled key from step 0 |
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` |
| `RELAY_MUSE_TOKEN` | the token from step 5 |
| `RELAY_PUBLIC_URL` | `https://<your-domain>.up.railway.app` |
| `MAIL_PROVIDER` | `resend` |
| `RESEND_API_KEY` | the key from step 4 |
| `MAIL_FROM` | `Little One <littleone@vftech.io>` |

Optional:

| Variable | What it does |
| --- | --- |
| `ILONA_ROLE_ID` | pins the trigger to one role rather than matching by name |
| `ILONA_CHANNEL_ID` | takes questions in a different channel from the translator's |
| `MUSE_EMAIL` | defaults to `ilomilo@muse.ai` |
| `OPENAI_MODEL` | defaults to `gpt-5.4-mini` |
| `OPENAI_MAX_TOKENS` | output budget for one OpenAI call; defaults to 16000 |

`OPENAI_MAX_TOKENS` covers both the translator and the formatting of
Ilona's answers. Reasoning tokens count against it, so a long answer in
two languages needs real headroom. If answers start coming back cut off,
raise this one variable and redeploy; nothing else changes.

Railway **stages** variable changes. Click **Deploy** to commit them, or
the service will start without them.

## 7. Deploy and check

Watch the deploy log. A healthy start looks like:

```
relay: Relay listening on port 8080, doorbell via resend to ilomilo@muse.ai
discord.client: logging in using static token
```

If a variable is missing, the bot exits immediately and names it. If the
relay cannot start, it says so and the bot keeps running as translator
and timeline only, so a relay problem never takes Little One down.

Then, from your own machine:

```
curl https://<your-domain>.up.railway.app/health
# {"ok": true}

curl -H "Authorization: Bearer <RELAY_MUSE_TOKEN>" \
     https://<your-domain>.up.railway.app/messages
# {"messages": []}
```

The second one returning `{"error": "unauthorized"}` means the token in
Railway and the token you pasted are not the same.

## 8. Set up @Ilona in Discord

The bot answers to a mention. Giving it a role named Ilona means people
type the name they mean, rather than the bot's.

1. Server Settings → **Roles** → **Create Role**, name it `Ilona`.
2. In that role, turn on **Allow anyone to @mention this role**.
   Without it, only members who can ping `@everyone` can reach her.
3. Server Settings → **Members** → Little One → add the Ilona role.
4. Optional but tidier: turn on Developer Mode, right-click the role,
   **Copy ID**, and set it as `ILONA_ROLE_ID`. That pins the trigger to
   that exact role, so renaming or duplicating a role cannot confuse it.

Mentioning the bot itself also works and always will, which is a useful
fallback if the role is ever misconfigured.

## 8b. Slash commands

`@Little One <question>` works with no setup. The slash commands need one
extra thing, because Discord gates them behind their own scope.

1. Discord Developer Portal → your application → **OAuth2** → **URL Generator**.
2. Scopes: tick **`bot`** *and* **`applications.commands`**.
3. Bot permissions: the same ones it already has (Send Messages, Read
   Message History, Add Reactions, Attach Files).
4. Copy the generated URL, open it, and pick your server.

This re-authorizes the same bot. It keeps its token, its name and its
history; it just gains the right to register commands. Without that scope
the bot runs fine and the log says it could not sync.

The commands sync themselves to the server the watched channel is in,
which is instant. A global sync can take up to an hour, so if the channel
is not reachable at startup the log says so.

**Who can use what.** The commands that reach your phone, calendar or
files — `/ring`, `/remind`, `/book`, `/status`, `/deliver` — default to
Manage Server, so only you see them. `/ilona`, `/note`, `/ping` and
`/help` are open to the channel. Change any of it in Discord under
**Server Settings → Integrations → Little One**, per command, with no
redeploy.

## 9. Test it end to end

1. In the watched channel, type `@Ilona what time is it in Kyiv?`
2. Little One adds a 📨 reaction straight away. If it instead says the
   email did not go out, check the Resend key and the verified domain.
3. The question is now on the relay. Confirm Muse received the doorbell.
4. Her answer appears in the channel within a few seconds of her posting
   it, as a reply to your message, under **Ilona**.

If she does not answer: the relay rings the doorbell again after 15
minutes, and Little One says in the channel after an hour that the
question is still open. Nothing is lost either way, and her hourly
catch-all picks up anything the email missed.

## 9b. Posts that are not answers

Ilona can also put a message in the channel that answers nothing. She
hands the text to the relay, and Little One posts it in its channel under
**Ilona**, in both languages, the same way an answer goes out. Nothing to
set up: it uses the channel the relay already watches.

To try it from your own machine:

```
curl -X POST https://<your-domain>.up.railway.app/posts \
     -H "Authorization: Bearer <RELAY_MUSE_TOKEN>" \
     -H "Content-Type: application/json" \
     -d '{"text": "Hello from the relay.", "idempotency_key": "try-1"}'
# {"id": "...", "state": "pending", ...}

curl -H "Authorization: Bearer <RELAY_MUSE_TOKEN>" \
     https://<your-domain>.up.railway.app/posts/<id>
# "state": "posted", with the Discord message id
```

Sending the same `idempotency_key` again returns the first row and posts
nothing, so use a new key for each new message. A post that Discord
refuses reads `failed` with the reason and is not tried again. Details:
`spec/outbound-post-spec.md`.

## 10. When something looks wrong

- **Bot online but questions ignored.** The role is not mentionable, or
  the bot does not have the role, or `ILONA_CHANNEL_ID` points somewhere
  else. Mention the bot directly to test.
- **`Relay off: DATABASE_URL, ...` in the log.** One of the three is
  missing or was staged but never deployed.
- **`Relay off: MAIL_PROVIDER=resend needs its settings`.** `MAIL_FROM`
  or `RESEND_API_KEY` is missing.
- **Resend rejects the doorbell.** Almost always an unverified sender
  domain. The log line carries Resend's own reason.
- **Answers appear twice.** Expected after a crash mid-delivery: the
  design repeats an answer rather than losing one.

## Running it on your PC

Everything above works locally too. Copy `littleone.example.ini` to
`littleone.ini` (gitignored) and fill in the same values, or export the
environment variables. With no `DATABASE_URL` the relay stays off and
you get the translator and timeline on their own.

To run the relay's own checks against a scratch database:

```
createdb relaytest
DATABASE_URL=postgresql://localhost/relaytest python tests/test_relay.py
```
