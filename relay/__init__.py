"""Little One's relay to Muse.

Off by default: with no DATABASE_URL, RELAY_MUSE_TOKEN and
RELAY_PUBLIC_URL set, `start` returns None and the bot runs as
translator and timeline only.
"""

import logging

from .config import load_relay, setting  # noqa: F401  (re-exported for littlebot)

log = logging.getLogger("relay")


async def start(bot, default_channel_id=None, openai_client=None,
                openai_model=None, openai_max_tokens=16000):
    cfg = load_relay(default_channel_id=default_channel_id)
    if not cfg.enabled:
        log.info("Relay off: DATABASE_URL, RELAY_MUSE_TOKEN or RELAY_PUBLIC_URL not set")
        return None
    if not cfg.mail.usable:
        log.error(
            "Relay off: MAIL_PROVIDER=%s needs its settings (MAIL_FROM plus "
            "RESEND_API_KEY, or SMTP_HOST). Set MAIL_PROVIDER=none to test "
            "without sending.",
            cfg.mail.provider,
        )
        return None

    from .bridge import Relay  # imported late so the bot starts without asyncpg

    relay = Relay(bot, cfg, openai_client=openai_client,
                  openai_model=openai_model, openai_max_tokens=openai_max_tokens)
    await relay.start()
    return relay
