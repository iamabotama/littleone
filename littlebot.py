import discord
from openai import AsyncOpenAI
import configparser
import asyncio
import re
import signal
import sys
import emoji
import datetime
from pytz import timezone, utc
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from astral import LocationInfo
from astral.sun import elevation
from babel.dates import format_datetime
from discord.ext import commands
import os

# Load config
config = configparser.ConfigParser()
config.read("littleone.ini")



def setting(env_name, section, *keys, default=None):
    """Environment variable first (Railway), then littleone.ini (local PC)."""
    value = os.environ.get(env_name, "").strip()
    if value:
        return value
    for key in keys:
        value = config.get(section, key, fallback="").strip()
        if value:
            return value
    if default is not None:
        return default
    sys.exit(
        f"Missing config: set the {env_name} environment variable, "
        f"or [{section}] {keys[0]} in littleone.ini"
    )


DISCORD_TOKEN = setting("DISCORD_BOT_TOKEN", "discord", "bot_token", "token")
CHANNEL_ID = int(setting("DISCORD_CHANNEL_ID", "discord", "channel_id"))
OPENAI_API_KEY = setting("OPENAI_API_KEY", "openai", "api_key")
# Model is configurable so the next deprecation is a config edit, not a code change
OPENAI_MODEL = setting("OPENAI_MODEL", "openai", "model", default="gpt-5.4-mini")

# OpenAI client (v1.x / v2.x SDK)
client = AsyncOpenAI(api_key=OPENAI_API_KEY)

# Set up Discord bot
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

# Palette
BG_TOP = (10, 12, 24)
BG_BOTTOM = (24, 28, 48)
CARD_FILL = (26, 30, 48)
CARD_BORDER = (60, 70, 102)
TEXT_BRIGHT = (245, 245, 250)
TEXT_DIM = (145, 155, 180)
TEXT_LABEL = (185, 192, 215)

# Phase colors for smooth gradient
NIGHT = (28, 38, 82)
DAWN = (240, 145, 95)
DAY = (255, 205, 80)
DUSK = (215, 85, 75)

NOW_FILL = (250, 250, 252)
NOW_TEXT = (32, 36, 52)

LAST_DISPLAY_FILE = "last_timeline_display.txt"


# Graceful shutdown
def handle_exit(*args):
    print("\U0001F319 Little One is curling up to rest...")
    loop = asyncio.get_event_loop()
    loop.stop()
    sys.exit(0)


signal.signal(signal.SIGINT, handle_exit)
signal.signal(signal.SIGTERM, handle_exit)


# Input filter
def is_translatable(text):
    if not text.strip():
        return False
    if re.match(r'^https?://', text.strip()):
        return False
    if all(char in "!@#$%^&*()_+={}[]|\\:;\"'<>,.?/~`😀😁😂😅😉😊🥺❤️💔💀🚀" for char in text.strip()):
        return False
    return True


def split_text_and_tail(text):
    match = re.match(r'^(.*?)([\W\U0001F300-\U0001FAFF\s]*)$', text.strip(), re.UNICODE)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return text.strip(), ""


# Translation with emoji-tail reinjection
async def detect_and_translate(text):
    main_text, tail = split_text_and_tail(text)
    prompt = f"""
You are a translator between Ukrainian and English.
Detect the language of the following input. If it is Ukrainian, translate it to English.
If it is English, translate it to Ukrainian.
If the language is uncertain or mixed, assume it is Ukrainian and translate to English.
Ignore emojis or special symbols and leave them untranslated.

Input:
{main_text}
Translation:
"""
    try:
        # GPT-5-family models reject max_tokens/temperature; use max_completion_tokens.
        # Headroom is generous because reasoning tokens count against this limit.
        response = await client.chat.completions.create(
            model=OPENAI_MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_completion_tokens=2000,
        )
        translated = (response.choices[0].message.content or "").strip()
        if not translated:
            print("⚠️ Empty translation returned")
            return None
        return f"{translated} {tail}" if tail else translated
    except Exception as e:
        # Log it; don't spam the channel with API errors
        print(f"❌ Translation error: {e}")
        return None


# Font loader with fallback (Arial on Windows, DejaVu on Linux)
def _load_font(size, bold=False):
    candidates = (
        ["arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
        if bold else
        ["arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except (OSError, IOError):
            continue
    return ImageFont.load_default()


def _lerp(c1, c2, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(c1[i] * (1 - t) + c2[i] * t) for i in range(3))


def _smooth_color(city, dt_local):
    """Sun-altitude driven color. Smoothly transitions night → twilight → day."""
    try:
        alt = elevation(city.observer, dt_local)
    except Exception:
        alt = 0
    # Dawn vs dusk based on whether sun is rising
    later = dt_local + datetime.timedelta(minutes=30)
    try:
        alt_later = elevation(city.observer, later)
    except Exception:
        alt_later = alt
    twilight = DAWN if alt_later > alt else DUSK

    if alt < -12:
        return NIGHT
    if alt < 0:
        return _lerp(NIGHT, twilight, (alt + 12) / 12)
    if alt < 18:
        return _lerp(twilight, DAY, alt / 18)
    return DAY


def _render_gradient_strip(city, tz, strip_w, strip_h, start_utc, num_hours, radius):
    """Smooth horizontal gradient, pill-shaped, returned as RGBA image."""
    gradient = Image.new("RGBA", (strip_w, strip_h), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(gradient)
    total_seconds = num_hours * 3600
    samples = num_hours * 10  # 6-minute sampling, interpolated between
    sample_colors = []
    for i in range(samples + 1):
        utc_at = start_utc + datetime.timedelta(seconds=i / samples * total_seconds)
        local_at = utc_at.astimezone(tz)
        sample_colors.append(_smooth_color(city, local_at))
    for x in range(strip_w):
        s_pos = x / strip_w * samples
        s_low = int(s_pos)
        s_high = min(s_low + 1, samples)
        t = s_pos - s_low
        c = _lerp(sample_colors[s_low], sample_colors[s_high], t)
        g_draw.line([(x, 0), (x, strip_h)], fill=c + (255,))
    # Pill mask
    mask = Image.new("L", (strip_w, strip_h), 0)
    m_draw = ImageDraw.Draw(mask)
    m_draw.rounded_rectangle([0, 0, strip_w - 1, strip_h - 1], radius=radius, fill=255)
    out = Image.new("RGBA", (strip_w, strip_h), (0, 0, 0, 0))
    out.paste(gradient, (0, 0), mask)
    return out


def generate_timeline_image(language="en", filename="timeline.png"):
    NUM_HOURS = 25
    NOW_COL = 12  # 12 hours back, current, 12 hours forward

    IMG_W = 1300
    IMG_H = 580

    CARD_MARGIN_X = 60
    CARD_W = IMG_W - 2 * CARD_MARGIN_X
    CARD_H = 220
    CARD_Y_US = 50
    CARD_GAP = 30
    CARD_Y_UA = CARD_Y_US + CARD_H + CARD_GAP
    CARD_RADIUS = 22

    STRIP_PADDING_X = 60
    STRIP_HEIGHT = 30
    STRIP_Y_OFFSET = 110
    STRIP_W = CARD_W - 2 * STRIP_PADDING_X
    STRIP_RADIUS = STRIP_HEIGHT // 2

    NOW_PILL_W = 54
    NOW_PILL_H = 110
    NOW_PILL_RADIUS = NOW_PILL_W // 2

    city_us = LocationInfo("San Francisco", "USA", "US/Pacific", 37.7749, -122.4194)
    city_ua = LocationInfo("Kyiv", "Ukraine", "Europe/Kyiv", 50.4501, 30.5234)
    tz_us = timezone("US/Pacific")
    tz_ua = timezone("Europe/Kyiv")

    actual_now_utc = datetime.datetime.now(utc)
    now_utc = actual_now_utc.replace(minute=0, second=0, microsecond=0)
    start_utc = now_utc - datetime.timedelta(hours=NOW_COL)
    now_us = actual_now_utc.astimezone(tz_us)
    now_ua = actual_now_utc.astimezone(tz_ua)

    # Background gradient
    img = Image.new("RGB", (IMG_W, IMG_H), BG_TOP)
    base_draw = ImageDraw.Draw(img)
    for y in range(IMG_H):
        t = y / IMG_H
        r = int(BG_TOP[0] * (1 - t) + BG_BOTTOM[0] * t)
        g = int(BG_TOP[1] * (1 - t) + BG_BOTTOM[1] * t)
        b = int(BG_TOP[2] * (1 - t) + BG_BOTTOM[2] * t)
        base_draw.line([(0, y), (IMG_W, y)], fill=(r, g, b))

    img = img.convert("RGBA")
    draw = ImageDraw.Draw(img, "RGBA")

    f_title = _load_font(22, bold=True)
    f_hour = _load_font(13, bold=True)
    f_now_label = _load_font(11, bold=True)
    f_now_hour = _load_font(15, bold=True)
    f_date = _load_font(11)

    def draw_card(card_y, city, tz, label_en, label_uk, now_local):
        # Card
        draw.rounded_rectangle(
            [CARD_MARGIN_X, card_y, CARD_MARGIN_X + CARD_W, card_y + CARD_H],
            radius=CARD_RADIUS,
            fill=CARD_FILL,
            outline=CARD_BORDER,
            width=1,
        )

        # Title
        label = label_uk if language == "uk" else label_en
        if language == "uk":
            time_str = format_datetime(now_local, format="d MMMM, HH:mm", locale="uk")
        else:
            time_str = now_local.strftime("%B %d, %I:%M %p").replace(" 0", " ")
        title_text = f"{label}  •  {time_str}"
        draw.text(
            (CARD_MARGIN_X + STRIP_PADDING_X, card_y + 30),
            title_text,
            fill=TEXT_BRIGHT,
            font=f_title,
        )

        # Gradient strip
        strip_x = CARD_MARGIN_X + STRIP_PADDING_X
        strip_y = card_y + STRIP_Y_OFFSET
        gradient_img = _render_gradient_strip(
            city, tz, STRIP_W, STRIP_HEIGHT, start_utc, NUM_HOURS, STRIP_RADIUS
        )
        img.paste(gradient_img, (strip_x, strip_y), gradient_img)

        # Hour labels and date roll markers
        prev_date = None
        for i in range(NUM_HOURS):
            col_utc = start_utc + datetime.timedelta(hours=i)
            local = col_utc.astimezone(tz)
            if language == "en":
                h = local.hour
                hour_text = f"{(h % 12) or 12}{'a' if h < 12 else 'p'}"
            else:
                hour_text = f"{local.hour:02d}"
            x_center = strip_x + (i + 0.5) * STRIP_W / NUM_HOURS
            bbox = f_hour.getbbox(hour_text)
            tw = bbox[2] - bbox[0]
            color = TEXT_LABEL if i == NOW_COL else TEXT_DIM
            draw.text(
                (x_center - tw / 2, strip_y + STRIP_HEIGHT + 14),
                hour_text,
                fill=color,
                font=f_hour,
            )
            if prev_date is not None and local.date() != prev_date:
                if language == "uk":
                    date_label = format_datetime(local, format="d MMM", locale="uk")
                else:
                    date_label = local.strftime("%b %d").replace(" 0", " ")
                bx = strip_x + i * STRIP_W / NUM_HOURS
                draw.text(
                    (bx + 4, strip_y + STRIP_HEIGHT + 40),
                    date_label,
                    fill=TEXT_DIM,
                    font=f_date,
                )
            prev_date = local.date()

        # NOW pill with soft glow
        now_x = strip_x + (NOW_COL + 0.5) * STRIP_W / NUM_HOURS
        pill_x0 = now_x - NOW_PILL_W / 2
        pill_x1 = now_x + NOW_PILL_W / 2
        pill_y0 = strip_y + STRIP_HEIGHT / 2 - NOW_PILL_H / 2
        pill_y1 = strip_y + STRIP_HEIGHT / 2 + NOW_PILL_H / 2

        glow_pad = 24
        glow_img = Image.new(
            "RGBA",
            (int(NOW_PILL_W + glow_pad * 2), int(NOW_PILL_H + glow_pad * 2)),
            (0, 0, 0, 0),
        )
        glow_draw = ImageDraw.Draw(glow_img)
        glow_draw.rounded_rectangle(
            [glow_pad, glow_pad, glow_pad + NOW_PILL_W, glow_pad + NOW_PILL_H],
            radius=NOW_PILL_RADIUS,
            fill=NOW_FILL + (160,),
        )
        glow_img = glow_img.filter(ImageFilter.GaussianBlur(radius=12))
        img.paste(glow_img, (int(pill_x0 - glow_pad), int(pill_y0 - glow_pad)), glow_img)

        # Solid pill
        draw.rounded_rectangle(
            [pill_x0, pill_y0, pill_x1, pill_y1],
            radius=NOW_PILL_RADIUS,
            fill=NOW_FILL,
        )

        # "NOW" near top
        now_label = "ЗАРАЗ" if language == "uk" else "NOW"
        nbbox = f_now_label.getbbox(now_label)
        nw = nbbox[2] - nbbox[0]
        draw.text((now_x - nw / 2, pill_y0 + 16), now_label, fill=NOW_TEXT, font=f_now_label)

        # Current hour near bottom
        if language == "en":
            h = now_local.hour
            now_hour_text = f"{(h % 12) or 12}{'a' if h < 12 else 'p'}"
        else:
            now_hour_text = f"{now_local.hour:02d}"
        hbbox = f_now_hour.getbbox(now_hour_text)
        hw = hbbox[2] - hbbox[0]
        draw.text((now_x - hw / 2, pill_y1 - 32), now_hour_text, fill=NOW_TEXT, font=f_now_hour)

    draw_card(CARD_Y_US, city_us, tz_us, "US · Pacific Time", "США · Тихоокеанський час", now_us)
    draw_card(CARD_Y_UA, city_ua, tz_ua, "Ukraine · Kyiv Time", "Україна · Київський час", now_ua)

    img.convert("RGB").save(filename)


# Auto-display check
def should_auto_display():
    tz_pst = timezone("US/Pacific")
    now = datetime.datetime.now(utc).astimezone(tz_pst)
    try:
        with open(LAST_DISPLAY_FILE, "r") as f:
            last_time_str = f.read().strip()
            last_time = datetime.datetime.fromisoformat(last_time_str).astimezone(tz_pst)
            print(f"📁 Last timeline shown at PST: {last_time.isoformat()}")
    except Exception as e:
        print(f"⚠️ No valid display file found or unreadable: {e}")
        return True

    delta = now - last_time
    print(f"⏳ Time since last timeline: {delta.total_seconds() / 3600:.2f} hours")
    return delta.total_seconds() > 8 * 3600


def update_last_display():
    now = datetime.datetime.now(utc).astimezone(timezone("US/Pacific"))
    with open(LAST_DISPLAY_FILE, "w") as f:
        f.write(now.isoformat())


# Bot events
@bot.event
async def on_message(message):
    if message.author.bot or message.channel.id != CHANNEL_ID:
        return

    tz_us = timezone("US/Pacific")
    now_us = datetime.datetime.now(utc).astimezone(tz_us)
    if should_auto_display() and (23 <= now_us.hour or now_us.hour < 9):
        generate_timeline_image(language="uk")
        update_last_display()
        await message.channel.send("🕰️ Час нашого світу", file=discord.File("timeline.png", filename="timeline.png"))

    print(f"📨 Received: '{message.content}' from {message.author}")
    content = message.content.strip().lower()

    if content == "time" or content == "час":
        is_ukrainian = content == "час"
        generate_timeline_image(language="uk" if is_ukrainian else "en")
        update_last_display()
        file = discord.File("timeline.png", filename="timeline.png")
        await message.channel.send(
            "🕰️ Час нашого світу" if is_ukrainian else "🕰️ Time Across Our Worlds",
            file=file,
        )
        return

    if not is_translatable(message.content):
        print("🔕 Skipped: not translatable input.")
        return

    translated_text = await detect_and_translate(message.content)
    if translated_text is None:
        return
    if translated_text.lower().startswith("unsupported"):
        print("🔕 Skipped: unsupported content.")
        return

    await message.channel.send(f"🔁 {translated_text}")
    await bot.process_commands(message)


# Run bot
if __name__ == "__main__":
    try:
        bot.run(DISCORD_TOKEN)
    except KeyboardInterrupt:
        handle_exit()