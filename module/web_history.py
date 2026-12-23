"""Authenticated, account-scoped access to channel results and explicit retries."""

import hashlib
import re

from module.user_client import operator_can_access, user_problem
from module.web_login import WebError


def _check(ok):
    if not ok:
        raise WebError("invalid_history")


def _number(value, low, high):
    _check(type(value) is int and low <= value <= high)
    return value


def _link(chat, mid):
    username = getattr(chat, "username", None)
    if username and re.fullmatch(r"[a-zA-Z0-9_]+", username):
        return f"https://t.me/{username}/{mid}"
    if str(chat.id).startswith("-100"):
        return f"https://t.me/c/{str(chat.id)[4:]}/{mid}"
    return ""


async def history_request(registry, body):
    store = registry.ledger
    if not store or registry.closing:
        raise WebError("history_unavailable", 503)
    _check(isinstance(body, dict))
    action = body.get("action")
    offset = _number(body.get("offset", 0), 0, 2**31 - 1)
    limit = _number(body.get("limit", 20), 1, 100)
    if action == "list":
        return store.list_tasks(offset, limit)
    history = body.get("history")
    _check(isinstance(history, str) and re.fullmatch("[0-9a-f]{32}", history))
    if action == "page":
        reason, query = body.get("reason", ""), body.get("query", "")
        _check(isinstance(reason, str) and len(reason) <= 32)
        _check(isinstance(query, str) and len(query) <= 512)
        _check(body.get("status") in ("saved", "filtered", "existing", "failed"))
        return store.page(history, body["status"], reason, query, offset, limit)
    if action == "clear":
        job = registry.jobs.get(history)
        if job and ("remove" not in job.actions(job.state) or job.pending):
            raise WebError("history_active", 409)
        store.clear(history)
        if job:
            job.history = None
        return {"ok": True}

    _check(action in ("message", "retry"))
    # Resolve only the immutable numeric source and messages already in this
    # account's result set. A browser cannot substitute a chat ID or a path.
    run = store.get(history)
    chat_id = run["chatId"]
    client = registry.client
    owner = client.me.id
    if not operator_can_access(chat_id, owner, owner):
        raise WebError("message_unavailable", 404)
    if action == "message":
        mid = _number(body.get("id"), 1, 2**31 - 1)
        store.lookup(history, mid)
        try:
            message = await client.get_messages(chat_id, mid)
            if (
                not message
                or message.empty
                or message.id != mid
                or message.chat.id != chat_id
                or client.me.id != owner
            ):
                raise WebError("message_unavailable", 404)
        except WebError:
            raise
        except Exception as exc:
            raise WebError(user_problem(exc)) from None
        # Recheck ownership after the asynchronous fetch. Never save the body.
        store.lookup(history, mid)
        return {"text": message.original_text, "link": _link(message.chat, mid)}
    ids, key = body.get("ids"), body.get("key")
    _check(body.get("confirm") is True)
    _check(isinstance(key, str) and re.fullmatch("[A-Za-z0-9_-]{16,48}", key))
    _check(isinstance(ids, list) and 1 <= len(ids) <= 20)
    for mid in ids:
        _number(mid, 1, 2**31 - 1)
    _check(len(set(ids)) == len(ids))
    for mid in ids:
        _check(store.lookup(history, mid)["status"] in ("filtered", "failed"))
    accepted, failed = [], []
    for mid in ids:
        request_key = hashlib.sha256(f"{history}:{key}:{mid}".encode()).hexdigest()
        try:
            response = registry._create(
                {"key": request_key, "kind": "download", "peer": chat_id, "msg": mid},
                retry_result=True,
            )
        except WebError:
            failed.append(mid)
        else:
            accepted.append(response["id"])
    return {"ids": accepted, "failed": failed}
