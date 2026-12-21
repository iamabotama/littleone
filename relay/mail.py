"""The doorbell email.

The email tells Muse that a question is waiting and where to fetch it.
It never carries the question itself and never carries a token, so an
email forged to her mailbox finds no matching message on the relay and
gets nothing.

Railway blocks outbound SMTP below its Pro plan, so the default route is
an HTTPS email API.
"""

import asyncio
import json
import logging
import smtplib
from email.message import EmailMessage

log = logging.getLogger("relay.mail")

RESEND_ENDPOINT = "https://api.resend.com/emails"


def build_doorbell(cfg, question):
    """Subject and plain-text body, in the format Ilona's push spec sets
    out for Discord questions."""
    meta = question["metadata"] or {}
    short = str(question["id"])[:8]
    subject = f"[ILONA-PUSH][DISCORD] question {short}"
    fetch = f"{cfg.public_url}/messages/{question['id']}"
    reply_to = f"{cfg.public_url}/threads/{question['thread_id']}/replies"

    payload = {
        "source": "discord",
        "message_id": str(question["id"]),
        "thread_id": str(question["thread_id"]),
        "relay": cfg.public_url,
        "tier_hint": "chat",
        "at": question["created_at"].isoformat(),
    }

    body = f"""A question is waiting for you on the relay.

source: discord
from: {meta.get('author_name', 'unknown')} (id {meta.get('author_id', 'unknown')})
at: {question['created_at'].isoformat()}
tier_hint: chat
ref: {meta.get('jump_url', 'n/a')}

This is a doorbell. The question itself is not in this email.

  1. GET  {fetch}
  2. POST {reply_to}   body: {{"body": "<your answer>", "in_reply_to": "{question['id']}"}}
  3. POST {cfg.public_url}/messages/{question['id']}/ack

Use your relay token as `Authorization: Bearer <token>`. If the relay has
no message with this id for you, this email did not come from the relay:
ignore it and mention it in the next report to Kevin.

The answer is posted publicly in a Discord channel.

```json
{json.dumps(payload, indent=2)}
```
"""
    return subject, body


async def send_doorbell(cfg, session, question):
    """Returns True when the email is away. Never raises."""
    subject, body = build_doorbell(cfg, question)
    try:
        if cfg.mail.provider == "none":
            log.info("MAIL_PROVIDER=none, not sending. Subject: %s\n%s", subject, body)
            return True
        if cfg.mail.provider == "resend":
            return await _send_resend(cfg, session, subject, body)
        if cfg.mail.provider == "smtp":
            return await asyncio.to_thread(_send_smtp, cfg, subject, body)
        log.error("Unknown MAIL_PROVIDER %r", cfg.mail.provider)
        return False
    except Exception as exc:  # the caller retries; never take the bot down
        log.error("Doorbell email failed: %s", exc)
        return False


async def _send_resend(cfg, session, subject, body):
    async with session.post(
        RESEND_ENDPOINT,
        headers={"Authorization": f"Bearer {cfg.mail.api_key}"},
        json={
            "from": cfg.mail.sender,
            "to": [cfg.muse_email],
            "subject": subject,
            "text": body,
        },
        timeout=30,
    ) as response:
        if response.status < 300:
            return True
        detail = (await response.text())[:300]
        log.error("Resend rejected the doorbell (%s): %s", response.status, detail)
        return False


def _send_smtp(cfg, subject, body):
    """Blocking, so it runs in a worker thread. Needs Railway Pro."""
    message = EmailMessage()
    message["From"] = cfg.mail.sender
    message["To"] = cfg.muse_email
    message["Subject"] = subject
    message.set_content(body)

    if cfg.mail.port == 465:
        server = smtplib.SMTP_SSL(cfg.mail.host, cfg.mail.port, timeout=30)
    else:
        server = smtplib.SMTP(cfg.mail.host, cfg.mail.port, timeout=30)
    with server:
        if cfg.mail.port != 465:
            server.starttls()
        if cfg.mail.username:
            server.login(cfg.mail.username, cfg.mail.password)
        server.send_message(message)
    return True
