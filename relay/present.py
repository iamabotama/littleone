"""Give Ilona's answer a shape, and give it in both languages.

Her answers arrive as plain prose. Here they get whatever structure they
actually want — a one-liner stays a one-liner, a set of steps becomes a
numbered list — and then a Ukrainian version carrying the same structure,
so both readers get the same thing rather than one of them getting a
translation of a wall of text.

Formatting never costs an answer: if this fails, the raw text goes out.
"""

import logging

log = logging.getLogger("relay.present")

SPLIT = "===UK==="

# Past this, skip formatting and post the answer as it came. An answer this
# long is already a document, and a round trip would be slow and expensive.
MAX_INPUT_CHARS = 8000

PROMPT = f"""You are preparing another assistant's answer for a Discord
channel with two readers: one reads English, one reads Ukrainian.

Do three things, in order.

1. Work out what structure the answer actually wants. Most answers want
   none. A one-sentence answer stays one sentence. An answer that walks
   through steps wants a numbered list. An answer weighing options wants
   bullets. An answer with distinct sections wants headings. Do not impose
   structure on something that does not need it: over-formatting a short
   answer makes it harder to read, not easier.

2. Rewrite it with that structure in Discord markdown. Available:
   **bold**, *italics*, __underline__, `code`, ```code blocks```,
   > blockquotes, - bullets, 1. numbered lists, ## and ### headings,
   and -# small text. Discord has no inline colour, so do not attempt any.
   Keep every fact, number, name and nuance exactly as written. You are
   formatting, not editing, and never adding.

3. Produce a Ukrainian version with identical structure and formatting:
   the same headings, the same bullets, the same words in bold. Translate
   naturally rather than word for word. Leave code, URLs, numbers and
   proper names alone.

Return the English version, then a line containing only {SPLIT}, then the
Ukrainian version. Nothing before, after, or explaining.

The answer to prepare:
"""


async def bilingual(text, client, model, max_tokens=16000):
    """Returns (english, ukrainian). Ukrainian may be empty; english is
    never empty — at worst it is the original text unchanged."""
    text = (text or "").strip()
    if not text:
        return "", ""
    if client is None or len(text) > MAX_INPUT_CHARS:
        return text, ""

    try:
        response = await client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": PROMPT + text}],
            # Two languages plus reasoning tokens, which count against this.
            max_completion_tokens=max_tokens,
        )
        out = (response.choices[0].message.content or "").strip()
    except Exception as exc:
        log.error("Could not format the answer, posting it raw: %s", exc)
        return text, ""

    if not out:
        log.error("Formatting returned nothing, posting the answer raw")
        return text, ""

    if SPLIT in out:
        english, ukrainian = out.split(SPLIT, 1)
        return english.strip(), ukrainian.strip()

    # It formatted but gave one language. Better than nothing, and the
    # answer is still intact.
    log.warning("Formatting returned no %s marker; posting one version", SPLIT)
    return out, ""
