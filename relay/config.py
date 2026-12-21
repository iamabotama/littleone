"""Configuration, read from environment variables with an .ini fallback.

Railway supplies DATABASE_URL and PORT; everything else is set by hand in
the service's variables. On Kevin's PC the same values can live in
littleone.ini instead, so the bot runs locally without exporting anything.

This module deliberately imports nothing beyond the standard library, so
littlebot.py can use `setting` even when the relay's own dependencies
(asyncpg, aiohttp) are not installed.
"""

import configparser
import os
import sys
from dataclasses import dataclass

_config = configparser.ConfigParser()
_config.read("littleone.ini")

# Where Muse's mailbox lives, per ilona-push-mechanism/SPEC.md
DEFAULT_MUSE_EMAIL = "ilomilo@muse.ai"


def setting(env_name, section=None, *keys, default=None, required=True):
    """Environment variable first, then littleone.ini, then the default.

    Exits with a clear message when a required value is missing, rather
    than starting on a half-config. Pass required=False for a value the
    bot can run without; that returns None.
    """
    value = os.environ.get(env_name, "").strip()
    if value:
        return value
    if section:
        for key in keys:
            value = _config.get(section, key, fallback="").strip()
            if value:
                return value
    if default is not None:
        return default
    if not required:
        return None
    where = f", or [{section}] {keys[0]} in littleone.ini" if section and keys else ""
    sys.exit(f"Missing config: set the {env_name} environment variable{where}")


def _int(value):
    return int(value) if value else None


@dataclass(frozen=True)
class MailConfig:
    """How the doorbell email leaves the service.

    Railway blocks outbound SMTP below its Pro plan, so "resend" (an
    HTTPS API) is the default. "smtp" needs Railway Pro. "none" logs the
    email instead of sending it, which is how the path is tested locally.
    """

    provider: str
    sender: str
    api_key: str = None
    host: str = None
    port: int = 587
    username: str = None
    password: str = None

    @property
    def usable(self):
        if self.provider == "none":
            return True
        if self.provider == "resend":
            return bool(self.api_key and self.sender)
        if self.provider == "smtp":
            return bool(self.host and self.sender)
        return False


@dataclass(frozen=True)
class RelayConfig:
    database_url: str
    muse_token: str
    public_url: str
    muse_email: str
    mail: MailConfig
    port: int
    channel_id: int = None
    role_id: int = None
    role_name: str = "ilona"
    # Abuse limits, per the relay spec's "Safety and abuse limits"
    per_user_limit: int = 5
    per_user_window_minutes: int = 10
    daily_limit: int = 100

    @property
    def enabled(self):
        return bool(self.database_url and self.muse_token and self.public_url)


def load_relay(default_channel_id=None):
    """Read the relay's settings. Every one of them is optional: with none
    set, the relay stays off and Little One runs as translator and timeline
    only, exactly as it did before."""
    mail = MailConfig(
        provider=setting("MAIL_PROVIDER", "mail", "provider", default="resend"),
        sender=setting("MAIL_FROM", "mail", "from", required=False),
        api_key=setting("RESEND_API_KEY", "mail", "resend_api_key", required=False),
        host=setting("SMTP_HOST", "mail", "smtp_host", required=False),
        port=_int(setting("SMTP_PORT", "mail", "smtp_port", default="587")),
        username=setting("SMTP_USERNAME", "mail", "smtp_username", required=False),
        password=setting("SMTP_PASSWORD", "mail", "smtp_password", required=False),
    )
    return RelayConfig(
        database_url=setting("DATABASE_URL", "relay", "database_url", required=False),
        muse_token=setting("RELAY_MUSE_TOKEN", "relay", "muse_token", required=False),
        # The address Muse calls back on, e.g. https://littleone.up.railway.app
        public_url=(setting("RELAY_PUBLIC_URL", "relay", "public_url", required=False) or "").rstrip("/") or None,
        muse_email=setting("MUSE_EMAIL", "relay", "muse_email", default=DEFAULT_MUSE_EMAIL),
        mail=mail,
        port=_int(setting("PORT", "relay", "port", default="8080")),
        channel_id=_int(setting("ILONA_CHANNEL_ID", "relay", "channel_id", required=False)) or default_channel_id,
        role_id=_int(setting("ILONA_ROLE_ID", "relay", "role_id", required=False)),
        role_name=setting("ILONA_ROLE_NAME", "relay", "role_name", default="ilona").lower(),
    )
