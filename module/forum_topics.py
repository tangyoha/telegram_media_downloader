"""Forum metadata and stable per-account, per-source folder assignments."""

import asyncio
import re
import sqlite3
import unicodedata
from collections import OrderedDict
from itertools import count
from secrets import randbelow
from time import monotonic
from weakref import WeakValueDictionary

from utils.format import validate_title


FORMATS = {"both": "title_id", "name": "title", "id": "id"}
PARTS = ("chat_title", "topic", "media_datetime", "media_type")


def archive_spec(app):
    order = getattr(app, "file_path_prefix", ["chat_title", "media_datetime"])
    fmt = getattr(app, "topic_folder_format", "title_id")
    return dict(
        order=list(dict.fromkeys(key for key in order if key in PARTS)),
        mode=next((k for k, v in FORMATS.items() if v == fmt), "both"),
    )


def valid_archive(value):
    return (
        isinstance(value, dict)
        and set(value) == {"order", "mode"}
        and value["mode"] in tuple(FORMATS)
        and isinstance(value["order"], list)
        and len(value["order"]) <= len(PARTS)
        and all(k in PARTS for k in value["order"])
        and len(value["order"]) == len(set(value["order"]))
    )


def _title(value):
    value = unicodedata.normalize("NFC", value)
    return re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", value).strip()[:256]


def folder_name(topic, title, mode):
    """Return exactly one component, with room for an ID on all platforms."""
    fallback = f"Topic_{topic}"
    if mode == "id" or title == fallback:
        return fallback
    base = (
        validate_title(_title(title))
        .encode()[:160]
        .decode(errors="ignore")
        .rstrip(". ")
    )
    if not base:
        return fallback
    if re.fullmatch(
        r"(?i)CON|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³]", base.split(".")[0].rstrip()
    ):
        base = "_" + base
    # Earlier ID-only downloads did not leave a journal row. Keep those
    # paths available to their own topics even when the directory is offline.
    if mode == "name" and (
        not re.fullmatch(r"topic_[1-9][0-9]{0,9}", base.casefold())
        or base.casefold() == fallback.casefold()
    ):
        return base
    return f"{base} ({topic})"


class ForumTopics:
    """Cache Telegram pages briefly. Only folder assignments survive a restart."""

    def __init__(self, client):
        self.client = client
        self.owner = client.me.id
        self.journal = getattr(client, "journal", None)
        self.names = OrderedDict()
        self.pages = OrderedDict()
        # Keep the Web API numeric and increasing, but never reuse the same
        # page number after a refresh. Start each client in a fresh range.
        self.offsets = count(randbelow(1 << 30) + 1)
        self.folders = OrderedDict()
        self.previews = OrderedDict()
        # One lookup must not hold back another chat or search.
        self.locks = WeakValueDictionary()
        self.ready = False

    def current(self):
        return self.owner == getattr(
            self.client.me, "id", None
        ) and self.journal is getattr(self.client, "journal", None)

    @staticmethod
    def _put(cache, key, value, bound=4096):
        cache[key] = value
        cache.move_to_end(key)
        if len(cache) > bound:
            cache.popitem(last=False)

    def folder(self, chat, topic, title, mode, *, reserve):
        if not self.current() or self.journal is None:
            if reserve:
                raise ValueError("topic_folder_unavailable")
            return f"Topic_{topic}"
        key = (chat, topic, mode)
        if key in self.folders:
            return self.folders[key]
        if not reserve and (key, title) in self.previews:
            return self.previews[key, title]
        preferred = folder_name(topic, title, mode)
        try:
            db = self.journal.db
            with self.journal.transaction():
                if self.journal.account != self.owner:
                    raise sqlite3.DatabaseError("wrong_account")
                if not self.ready:
                    db.execute("""CREATE TABLE IF NOT EXISTS forum_folders (
                        owner INTEGER, chat INTEGER, topic INTEGER, mode TEXT,
                        folder TEXT NOT NULL, normalized TEXT NOT NULL,
                        PRIMARY KEY(owner,chat,topic,mode),
                        UNIQUE(owner,chat,mode,normalized))""")
                    db.execute("""CREATE INDEX IF NOT EXISTS forum_folder_owners
                                  ON forum_folders(owner,chat,normalized,topic)""")
                    self.ready = True

                def taken(name):
                    # Different modes of one topic may share a path. Check
                    # other topics under the same transaction as the insert.
                    return db.execute(
                        """SELECT 1 FROM forum_folders
                           WHERE owner=? AND chat=? AND normalized=? AND topic<>?""",
                        (self.owner, chat, name.casefold(), topic),
                    ).fetchone()

                row = db.execute(
                    "SELECT folder FROM forum_folders WHERE owner=? AND chat=? AND topic=? AND mode=?",
                    (self.owner, *key),
                ).fetchone()
                if row:
                    preferred = row[0]
                    if (
                        not preferred
                        or preferred.rstrip(". ") != preferred
                        or validate_title(preferred) != preferred
                        or taken(preferred)
                    ):
                        raise sqlite3.DatabaseError("invalid_topic_folder")
                else:
                    marker = f" ({topic})"
                    base = preferred if preferred.endswith(marker) else preferred + marker
                    suffix = 1 if base == preferred else 0
                    while taken(preferred):
                        suffix += 1
                        preferred = base if suffix == 1 else f"{base}_{suffix}"
                    if not reserve:
                        self._put(self.previews, (key, title), preferred, 256)
                        return preferred
                    db.execute(
                        "INSERT INTO forum_folders VALUES(?,?,?,?,?,?)",
                        (self.owner, *key, preferred, preferred.casefold()),
                    )
            # Reserving a previously unused name changes collision previews.
            self.previews.clear()
            self._put(self.folders, key, preferred)
            return preferred
        except sqlite3.Error:
            # A title such as "Topic_42" can already belong to another topic.
            # Preview a fallback, but never write into an unverified directory.
            self.ready = False
            if reserve:
                raise ValueError("topic_folder_unavailable") from None
            return f"Topic_{topic}"

    def _chain(self, scope):
        """Most recent window first, within one chat, query and topic."""
        for key in reversed(self.pages):
            if key[:3] == scope:
                yield key

    def _discard_pages(self, scope):
        for key in tuple(self._chain(scope)):
            del self.pages[key]

    async def _fetch(self, chat, query, cursor, topic):
        fetch = getattr(getattr(self.client, "engine", None), "forum_topics", None)
        if not fetch:
            raise NotImplementedError
        try:
            return await asyncio.wait_for(
                fetch(
                    chat,
                    query=query,
                    cursor=cursor,
                    limit=100,
                    ids=[topic] if topic else None,
                ),
                timeout=10,
            )
        except TimeoutError:
            raise ValueError("timeout") from None

    async def page(self, chat, query="", offset=0, *, topic=None):
        """Expose numeric offsets only for cursors returned by this account."""
        scope = (chat, query, topic)
        async with self.locks.setdefault(scope, asyncio.Lock()):
            if not self.current():
                raise ValueError("user_session_closed")
            key = (*scope, offset)
            cached = self.pages.get(key)
            if cached and cached[0] > monotonic():
                return cached[1]
            cursor = None
            included_id = None
            if offset:
                # Accept only the token returned by a still-live predecessor.
                prev = next(
                    (
                        self.pages[k]
                        for k in self._chain(scope)
                        if self.pages[k][1]["offset"] == offset
                    ),
                    None,
                )
                if not prev or prev[0] <= monotonic() or not prev[2]:
                    raise ValueError("invalid_offset")
                cursor, included_id = prev[2:]
            else:
                # Later pages can outlive page zero after a refresh or eviction.
                # Their numeric offsets belong to the previous Telegram order.
                self._discard_pages(scope)
            rows = []
            next_cursor = None
            limited = False
            problem = None
            lookups = []
            # Bare numbers are also valid titles. Look up the exact ID separately
            # from Telegram's text search and keep the latter's cursor unchanged.
            if not offset and re.fullmatch(r"[0-9]+", query) and 0 < int(query) < 2**31:
                lookups.append(self.page(chat, topic=int(query)))
            lookups.append(self._fetch(chat, query, cursor, topic))
            *exact, result = await asyncio.gather(*lookups, return_exceptions=True)
            exact = exact[0] if exact else None
            if isinstance(exact, BaseException):
                raise exact
            try:
                if isinstance(result, BaseException):
                    raise result
                for entry in result["topics"]:
                    tid, title = entry["id"], entry["title"]
                    if type(tid) is int and 0 < tid < 2**31 and isinstance(title, str):
                        rows.append((tid, _title(title) or f"Topic_{tid}"))
                next_cursor = result.get("next") if not topic else None
            except Exception as exc:
                if offset:
                    # The picker retries from page zero. Never reuse a failed
                    # cursor or substitute cached names for a continuation.
                    self._discard_pages(scope)
                    raise
                # A forum may still have downloadable messages after a topic
                # was deleted, or when Telegram denies the list request.
                from module.user_client import user_problem

                limited = True
                problem = user_problem(exc)
                rows = [
                    (tid, name)
                    for (peer, tid), (_, name) in self.names.items()
                    if peer == chat
                    and (not topic or tid == topic)
                    and query.casefold() in name.casefold()
                ][:100]
            if not self.current():
                raise ValueError("user_session_closed")
            if exact:
                limited |= exact["limited"]
                problem = problem or exact["problem"]
                if exact["topics"]:
                    included_id = exact["topics"][0]["id"]
            if included_id:
                if offset:
                    rows = [row for row in rows if row[0] != included_id]
                else:
                    # Prefer a fresh title from this search to a cached ID reply.
                    titles = dict(rows)
                    name = titles.pop(included_id, exact["topics"][0]["name"])
                    rows = [(included_id, name), *titles.items()]
            expiry = monotonic() + (60 if limited else 300)
            for tid, title in rows:
                self._put(self.names, (chat, tid), (expiry, title))
            result = dict(
                topics=[dict(id=tid, name=name) for tid, name in rows],
                more=bool(next_cursor),
                offset=next(self.offsets) if next_cursor else 0,
                limited=limited,
                problem=problem,
            )
            self._put(self.pages, key, (expiry, result, next_cursor, included_id), 64)
            return result

    async def resolve(self, chat, topic):
        key = (chat, topic)

        def missing():
            return self.names.get(key, (0,))[0] <= monotonic()

        if not self.current():
            raise ValueError("user_session_closed")
        if not missing():
            return self.names[key][1]
        initial = await self.page(chat)
        if missing() and initial["more"]:
            # Load at most one additional window per miss. Other messages
            # and the picker reuse it. Sparse lookups still have an ID
            # fallback instead of walking a large forum to its end.
            latest = next(self._chain((chat, "", None)), None)
            offset = self.pages[latest][1]["offset"] if latest else 0
            if offset:
                try:
                    await self.page(chat, offset=offset)
                except Exception:
                    # An expired SDK window should not abort a download.
                    if not self.current():
                        raise
        if missing() and not initial["limited"]:
            await self.page(chat, topic=topic)
        if missing():
            self._put(self.names, key, (monotonic() + 60, f"Topic_{topic}"))
        return self.names[key][1]


def catalog(client):
    store = getattr(client, "topic_catalog", None)
    if store is None or not store.current():
        client.topic_catalog = store = ForumTopics(client)
    return store


async def prepare_topic(client, app, node, message, *, reserve=False, track_history=False):
    """Use only a verified source forum, never the upload destination thread."""
    from module.user_message import UserMessage

    if not isinstance(message, UserMessage):
        return
    message.archive = getattr(node, "archive", None) or archive_spec(app)
    if not message.chat.is_forum or not message.message_thread_id:
        return
    chat, topic = message.chat.id, message.message_thread_id
    grouped = "topic" in message.archive["order"]
    mode = message.archive["mode"]
    # Avoid Telegram metadata RPCs for untracked downloads that need no title.
    track = track_history or getattr(getattr(node, "web_job", None), "ledger", None)
    if not track and not grouped:
        return
    store = catalog(client)
    title = ""
    if track or mode != "id":
        title = message.topic_name = await store.resolve(chat, topic)
    if grouped:
        message.topic_folder = store.folder(
            chat, topic, title, mode, reserve=reserve
        )
