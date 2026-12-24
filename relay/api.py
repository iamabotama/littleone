"""The HTTP API Muse calls.

Small on purpose: fetch a message, answer it, acknowledge it, one
listing for her hourly catch-all, and one way to put a post in the channel
that is not an answer to anything. The sender is taken from the token,
never from the request body.
"""

import hmac
import logging
import uuid

from aiohttp import web

from . import db

log = logging.getLogger("relay.api")


def _public(record):
    """A message as JSON. `state` and the timestamps are included so Muse
    can tell a fresh question from one she has already handled."""
    if record is None:
        return None
    return {
        "id": str(record["id"]),
        "thread_id": str(record["thread_id"]),
        "from": record["from_system"],
        "to": record["to_system"],
        "subject": record["subject"],
        "body": record["body"],
        "metadata": record["metadata"],
        "state": record["state"],
        "in_reply_to": str(record["in_reply_to"]) if record["in_reply_to"] else None,
        "created_at": record["created_at"].isoformat(),
    }


def _public_post(record):
    """An outbound post as JSON. `state` is pending, posted or failed."""
    return {
        "id": str(record["id"]),
        "text": record["text"],
        "state": record["state"],
        "idempotency_key": record["idempotency_key"],
        # A string: Discord ids are too big for some JSON readers' numbers.
        "discord_message_id": record["discord_message_id"],
        "error": record["error"],
        "created_at": record["created_at"].isoformat(),
        "posted_at": record["posted_at"].isoformat() if record["posted_at"] else None,
    }


def _caller(request):
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    token = token.strip()
    for system, known in request.app["tokens"].items():
        if hmac.compare_digest(token, known):
            return system
    return None


@web.middleware
async def auth_middleware(request, handler):
    if request.path == "/health":
        return await handler(request)
    system = _caller(request)
    if system is None:
        # Says nothing about whether the token exists or the path does.
        return web.json_response({"error": "unauthorized"}, status=401)
    request["system"] = system
    return await handler(request)


def _uuid_or_none(value):
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError, AttributeError):
        return None


async def health(request):
    return web.json_response({"ok": True})


async def get_message(request):
    message_id = _uuid_or_none(request.match_info["message_id"])
    if message_id is None:
        return web.json_response({"error": "bad message id"}, status=400)
    record = await db.get_message(request.app["pool"], message_id, request["system"])
    if record is None:
        # Same answer whether it does not exist or belongs to someone else.
        return web.json_response({"error": "not found"}, status=404)
    return web.json_response(_public(record))


async def list_messages(request):
    """GET /messages?for=me&state=sent — the hourly catch-all."""
    records = await db.waiting_for(request.app["pool"], request["system"])
    return web.json_response({"messages": [_public(r) for r in records]})


async def _json_body(request):
    if request.content_length and request.content_length > db.MAX_BODY_BYTES * 2:
        raise web.HTTPRequestEntityTooLarge(
            max_size=db.MAX_BODY_BYTES, actual_size=request.content_length
        )
    try:
        payload = await request.json()
    except Exception:
        payload = None
    if not isinstance(payload, dict):
        raise web.HTTPBadRequest(
            text='{"error": "body must be a JSON object"}',
            content_type="application/json",
        )
    return payload


async def post_reply(request):
    thread_id = _uuid_or_none(request.match_info["thread_id"])
    if thread_id is None:
        return web.json_response({"error": "bad thread id"}, status=400)

    payload = await _json_body(request)
    body = (payload.get("body") or "").strip()
    if not body:
        return web.json_response({"error": "body is required"}, status=400)
    if len(body.encode("utf-8")) > db.MAX_BODY_BYTES:
        return web.json_response(
            {"error": f"body over {db.MAX_BODY_BYTES} bytes"}, status=413
        )

    # in_reply_to is optional while a thread holds one question.
    in_reply_to = _uuid_or_none(payload.get("in_reply_to")) or thread_id

    reply, created = await db.add_reply(
        request.app["pool"], thread_id, in_reply_to, body, request["system"]
    )
    if reply is None:
        return web.json_response({"error": "no such question for you"}, status=404)

    if created:
        log.info("Reply %s stored for question %s", reply["id"], in_reply_to)
        on_reply = request.app.get("on_reply")
        if on_reply is not None:
            on_reply()
    return web.json_response(
        {"reply": _public(reply), "created": created}, status=201 if created else 200
    )


async def post_ack(request):
    message_id = _uuid_or_none(request.match_info["message_id"])
    if message_id is None:
        return web.json_response({"error": "bad message id"}, status=400)
    await db.ack(request.app["pool"], message_id, request["system"])
    return web.json_response({"ok": True})  # idempotent


async def post_message(request):
    """For the adapters that come later; the v1 bot writes directly."""
    payload = await _json_body(request)
    body = (payload.get("body") or "").strip()
    if not body:
        return web.json_response({"error": "body is required"}, status=400)
    if len(body.encode("utf-8")) > db.MAX_BODY_BYTES:
        return web.json_response(
            {"error": f"body over {db.MAX_BODY_BYTES} bytes"}, status=413
        )
    to_system = payload.get("to") or "muse"
    if to_system == request["system"]:
        return web.json_response({"error": "cannot post to yourself"}, status=400)
    record = await db.add_question(
        request.app["pool"],
        body,
        payload.get("metadata") or {},
        subject=payload.get("subject"),
        from_system=request["system"],
    )
    return web.json_response({"message": _public(record)}, status=201)


# Long enough for any sensible key (a UUID is 36), short enough to index.
MAX_IDEMPOTENCY_KEY = 200


async def post_post(request):
    """POST /posts — text for the channel that is not a reply.

    The row is stored here and the bot carries it to Discord. 201 with the
    new row; 200 with the original row when the key has been used before.
    """
    payload = await _json_body(request)

    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        return web.json_response({"error": "text is required"}, status=400)
    text = text.strip()
    if len(text.encode("utf-8")) > db.MAX_BODY_BYTES:
        return web.json_response(
            {"error": f"text over {db.MAX_BODY_BYTES} bytes"}, status=413
        )

    key = payload.get("idempotency_key")
    if not isinstance(key, str) or not key.strip():
        return web.json_response(
            {"error": "idempotency_key is required"}, status=400
        )
    key = key.strip()
    if len(key) > MAX_IDEMPOTENCY_KEY:
        return web.json_response(
            {"error": f"idempotency_key over {MAX_IDEMPOTENCY_KEY} characters"},
            status=400,
        )

    record, created = await db.add_post(
        request.app["pool"], text, key, request["system"]
    )
    if created:
        log.info("Post %s stored (%s characters)", record["id"], len(text))
        on_reply = request.app.get("on_reply")
        if on_reply is not None:
            on_reply()  # wake the delivery loop
    return web.json_response(_public_post(record), status=201 if created else 200)


async def get_post(request):
    """GET /posts/{id} — did it land? pending, posted or failed."""
    post_id = _uuid_or_none(request.match_info["post_id"])
    if post_id is None:
        return web.json_response({"error": "bad post id"}, status=400)
    record = await db.get_post(request.app["pool"], post_id, request["system"])
    if record is None:
        return web.json_response({"error": "not found"}, status=404)
    return web.json_response(_public_post(record))


def build_app(pool, cfg, on_reply=None):
    app = web.Application(
        middlewares=[auth_middleware], client_max_size=db.MAX_BODY_BYTES * 2
    )
    app["pool"] = pool
    app["tokens"] = {"muse": cfg.muse_token}
    app["on_reply"] = on_reply
    app.add_routes(
        [
            web.get("/health", health),
            web.get("/messages", list_messages),
            web.get("/messages/{message_id}", get_message),
            web.post("/messages", post_message),
            web.post("/messages/{message_id}/ack", post_ack),
            web.post("/threads/{thread_id}/replies", post_reply),
            web.post("/posts", post_post),
            web.get("/posts/{post_id}", get_post),
        ]
    )
    return app
