import discord
from openai import AsyncOpenAI
import asyncio
import logging
import re
import signal
import sys
import emoji
import datetime
from pytz import timezone, utc
from PIL import Image, ImageDraw, ImageFont
from discord.ext import commands

import relay
from relay.config import setting

# Railway shows stdout in its log view, so everything goes there.
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)

DISCORD_TOKEN = setting("DISCORD_BOT_TOKEN", "discord", "bot_token", "token")
CHANNEL_ID = int(setting("DISCORD_CHANNEL_ID", "discord", "channel_id"))
OPENAI_API_KEY = setting("OPENAI_API_KEY", "openai", "api_key")
# Model is configurable so the next deprecation is a config edit, not a code change
OPENAI_MODEL = setting("OPENAI_MODEL", "openai", "model", default="gpt-5.4-mini")
# Output budget for one OpenAI call. Reasoning tokens count against it, so
# a long bilingual answer needs real headroom. Tunable without a deploy.
OPENAI_MAX_TOKENS = int(setting("OPENAI_MAX_TOKENS", "openai", "max_tokens", default="16000"))

# OpenAI client (v1.x / v2.x SDK)
client = AsyncOpenAI(api_key=OPENAI_API_KEY)

# Set up Discord bot
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

# Timeline look: one card, one 24-hour strip, a marker per city
BG_TOP = (5, 10, 32)
BG_BOTTOM = (9, 17, 46)
CARD_FILL = (12, 22, 54)
CARD_BORDER = (38, 52, 94)
TEXT_BRIGHT = (246, 247, 251)
TEXT_DIM = (150, 160, 190)
MARKER_FILL = (9, 15, 44)
MARKER_US = (250, 250, 252)
MARKER_UA = (245, 186, 52)

# Colour of the strip by local hour of day: night, dawn, day, dusk, night
DAY_GRADIENT = [
    (0.0, (12, 22, 72)),
    (4.0, (38, 50, 118)),
    (6.0, (84, 74, 150)),
    (7.5, (190, 96, 84)),
    (9.0, (240, 122, 42)),
    (12.5, (255, 222, 40)),
    (15.5, (240, 128, 44)),
    (17.0, (196, 88, 78)),
    (18.0, (124, 62, 112)),
    (20.0, (56, 42, 104)),
    (22.0, (20, 28, 82)),
    (24.0, (12, 22, 72)),
]

PHASES = [
    (0, "Night", "Ніч"),
    (6, "Dawn", "Світанок"),
    (12, "Day", "День"),
    (18, "Dusk", "Сутінки"),
    (24, "Night", "Ніч"),
]

LAST_DISPLAY_FILE = "last_timeline_display.txt"
LAST_DISPLAY_KEY = "last_timeline_display"

# Set once the relay is up; None means the bot is running as translator
# and timeline only.
relay_runtime = None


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
        response = await client.chat.completions.create(
            model=OPENAI_MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_completion_tokens=OPENAI_MAX_TOKENS,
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


def _day_color(hour):
    """Strip colour for a local hour of day, 0 to 24."""
    for (h0, c0), (h1, c1) in zip(DAY_GRADIENT, DAY_GRADIENT[1:]):
        if hour <= h1:
            return _lerp(c0, c1, (hour - h0) / (h1 - h0))
    return DAY_GRADIENT[-1][1]


def generate_timeline_image(language="en", filename="timeline.png", now=None):
    """One 24-hour strip with a marker for Pacific time and one for Kyiv.

    Drawn at 2x and scaled down so edges come out smooth.
    `now` (an aware datetime) is for testing; it defaults to the current time.
    """
    S = 2  # supersampling factor
    W, H = 1600, 720

    CARD_X0, CARD_Y0, CARD_X1, CARD_Y1 = 50, 50, W - 50, H - 50
    STRIP_X0, STRIP_X1 = 130, W - 130
    STRIP_Y0, STRIP_H = 430, 48
    STRIP_W = STRIP_X1 - STRIP_X0
    LABEL_PAD = 40  # keeps the big labels inside the card

    actual_now = now or datetime.datetime.now(utc)
    now_us = actual_now.astimezone(timezone("US/Pacific"))
    now_ua = actual_now.astimezone(timezone("Europe/Kyiv"))

    def px(v):
        return int(round(v * S))

    # Background
    img = Image.new("RGB", (W * S, H * S), BG_TOP)
    draw = ImageDraw.Draw(img)
    for y in range(H * S):
        draw.line([(0, y), (W * S, y)], fill=_lerp(BG_TOP, BG_BOTTOM, y / (H * S)))

    # Card
    draw.rounded_rectangle(
        [px(CARD_X0), px(CARD_Y0), px(CARD_X1), px(CARD_Y1)],
        radius=px(36), fill=CARD_FILL, outline=CARD_BORDER, width=px(1.5),
    )

    # Day strip: gradient clipped to a pill
    strip = Image.new("RGB", (px(STRIP_W), px(STRIP_H)))
    s_draw = ImageDraw.Draw(strip)
    for x in range(px(STRIP_W)):
        s_draw.line([(x, 0), (x, px(STRIP_H))], fill=_day_color(24 * x / px(STRIP_W)))
    mask = Image.new("L", strip.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, strip.size[0] - 1, strip.size[1] - 1], radius=px(STRIP_H / 2), fill=255
    )
    img.paste(strip, (px(STRIP_X0), px(STRIP_Y0)), mask)

    f_name = _load_font(px(46))
    f_time = _load_font(px(112), bold=True)
    f_small = _load_font(px(23))

    def text_w(text, font):
        box = font.getbbox(text)
        return (box[2] - box[0]) / S

    def draw_centered(text, cx, y, font, fill):
        draw.text((px(cx), px(y)), text, font=font, fill=fill, anchor="ma")

    def x_for(local):
        hours = local.hour + local.minute / 60 + local.second / 3600
        return STRIP_X0 + STRIP_W * hours / 24

    # Phase ticks under the strip
    tick_y = STRIP_Y0 + STRIP_H + 14
    taken = []  # horizontal spans already used on the label row
    for hour, name_en, name_uk in PHASES:
        x = STRIP_X0 + STRIP_W * hour / 24
        draw.line([(px(x), px(tick_y)), (px(x), px(tick_y + 12))], fill=TEXT_DIM, width=px(2))
        name = name_uk if language == "uk" else name_en
        clock = f"{hour:02d}:00"
        draw_centered(name, x, tick_y + 26, f_small, TEXT_DIM)
        draw_centered(clock, x, tick_y + 58, f_small, TEXT_DIM)
        half = max(text_w(name, f_small), text_w(clock, f_small)) / 2
        taken.append((x - half, x + half))

    # City markers
    def draw_marker(local, name, color):
        x = x_for(local)
        clock = local.strftime("%H:%M")

        # Big label, centred on the marker but kept inside the card
        half = max(text_w(name, f_name), text_w(clock, f_time)) / 2
        cx = min(max(x, CARD_X0 + LABEL_PAD + half), CARD_X1 - LABEL_PAD - half)
        draw_centered(name, cx, 108, f_name, TEXT_BRIGHT)
        draw_centered(clock, cx, 172, f_time, TEXT_BRIGHT)

        # Stem and pointer
        tri_top = STRIP_Y0 - 8
        tri_tip = STRIP_Y0 + STRIP_H + 6
        draw.line([(px(x), px(322)), (px(x), px(tri_top))], fill=color, width=px(2.5))
        draw.polygon(
            [(px(x - 32), px(tri_top)), (px(x + 32), px(tri_top)), (px(x), px(tri_tip))],
            fill=MARKER_FILL, outline=color, width=px(4),
        )

        # Small label on the tick row, only where it does not sit on a tick label
        small = f"{name} {clock}"
        s_half = text_w(small, f_small) / 2
        gap = 14
        if all(x + s_half + gap < a or x - s_half - gap > b for a, b in taken):
            draw_centered(small, x, tick_y + 26, f_small, TEXT_DIM)
            taken.append((x - s_half, x + s_half))

    # %Z gives PST or PDT as the season requires
    draw_marker(now_us, now_us.strftime("%Z"), MARKER_US)
    draw_marker(now_ua, "Київ" if language == "uk" else "Kyiv", MARKER_UA)

    img.resize((W, H), Image.LANCZOS).save(filename)


# Auto-display check. The timestamp lives in the relay's database when
# there is one, because Railway's filesystem is wiped on every deploy.
async def _read_last_display():
    if relay_runtime is not None:
        return await relay_runtime.state_get(LAST_DISPLAY_KEY)
    try:
        with open(LAST_DISPLAY_FILE, "r") as f:
            return f.read().strip()
    except OSError:
        return None


async def _write_last_display(value):
    if relay_runtime is not None:
        await relay_runtime.state_set(LAST_DISPLAY_KEY, value)
        return
    with open(LAST_DISPLAY_FILE, "w") as f:
        f.write(value)


async def should_auto_display():
    tz_pst = timezone("US/Pacific")
    now = datetime.datetime.now(utc).astimezone(tz_pst)
    raw = await _read_last_display()
    if not raw:
        logging.info("No record of a previous timeline; showing one")
        return True
    try:
        last_time = datetime.datetime.fromisoformat(raw).astimezone(tz_pst)
    except ValueError:
        return True
    hours = (now - last_time).total_seconds() / 3600
    logging.info("Last timeline was %.2f hours ago", hours)
    return hours > 8


async def update_last_display():
    now = datetime.datetime.now(utc).astimezone(timezone("US/Pacific"))
    await _write_last_display(now.isoformat())


# Bot events
@bot.event
async def setup_hook():
    """Start the relay alongside the bot. A relay that cannot start is
    logged and skipped: the translator and timeline keep working."""
    global relay_runtime
    try:
        relay_runtime = await relay.start(
            bot,
            default_channel_id=CHANNEL_ID,
            openai_client=client,
            openai_model=OPENAI_MODEL,
            openai_max_tokens=OPENAI_MAX_TOKENS,
        )
    except Exception as e:
        logging.error("Relay did not start, carrying on without it: %s", e)
        relay_runtime = None


@bot.event
async def on_message(message):
    if message.author.bot:
        return

    # A question for Ilona is not also a message to translate.
    if relay_runtime is not None and await relay_runtime.handle_message(message):
        return

    if message.channel.id != CHANNEL_ID:
        return

    tz_us = timezone("US/Pacific")
    now_us = datetime.datetime.now(utc).astimezone(tz_us)
    if await should_auto_display() and (23 <= now_us.hour or now_us.hour < 9):
        generate_timeline_image(language="uk")
        await update_last_display()
        await message.channel.send("🕰️ Час нашого світу", file=discord.File("timeline.png", filename="timeline.png"))

    logging.info("Received %r from %s", message.content, message.author)
    content = message.content.strip().lower()

    if content == "time" or content == "час":
        is_ukrainian = content == "час"
        generate_timeline_image(language="uk" if is_ukrainian else "en")
        await update_last_display()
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