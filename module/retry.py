"""Configured retry checkpoints and one task's ordered read window."""

from heapq import heappop, heappush

from loguru import logger

from module.config_yaml import ConfigError, retry_ids
from module.language import _t


def load_retry_context(row, ids_to_retry):
    """Check saved identities without expanding the list of retryable messages."""
    def valid_peer(value):
        return type(value) is int and 0 < abs(value) < 2**63

    route = row.get("retry_route")
    if "retry_route" in row and (
        not isinstance(route, list) or len(route) != 2
        or not valid_peer(route[0]) or route[0] == route[1]
        or (route[1] is not None and not valid_peer(route[1]))
    ):
        raise ConfigError("Invalid pending retry route")
    groups = row.get("retry_albums", [])
    if not isinstance(groups, list):
        raise ConfigError("Invalid pending album list")
    remaining = set(ids_to_retry)
    albums = {}
    for item in groups:
        legacy = isinstance(item, list)
        if not legacy and not (
            isinstance(item, dict) and set(item) == {"group_id", "ids"}
            and isinstance(item["group_id"], str) and item["group_id"]
        ):
            raise ConfigError("Invalid pending album")
        group = item if legacy else item["ids"]
        ids = retry_ids(group)
        minimum = 2 if legacy else 1
        if not minimum <= len(ids) <= 10 or sorted(ids) != group or not ids <= remaining:
            raise ConfigError("Invalid pending album members")
        key = group[0] if legacy else item["group_id"]
        if key in albums or (route and route[1] is None):
            raise ConfigError("Invalid pending album identity")
        remaining.difference_update(ids)
        albums[key] = tuple(group)
    # Hints only constrain an already-pending upload. They are never sent
    # without a real read, identity check and the matching pending members.
    gaps = row.get("retry_album_gaps", {})
    if not isinstance(gaps, dict):
        raise ConfigError("Invalid pending album gaps")
    used = set(ids_to_retry)
    waiting = {}
    for key, values in gaps.items():
        ids = retry_ids(values)
        members = albums.get(key)
        if (
            not route or not isinstance(key, str) or not members or not ids
            or ids & used or min(ids) <= min(members)
            or len(members) + len(ids) > 10 or sorted(ids) != values
        ):
            raise ConfigError("Invalid pending album gap")
        waiting[key] = ids
        used.update(ids)
    return tuple(route) if route else None, albums, waiting


def save_retry_context(rule, row, completed):
    """Settle only reported outcomes. Missing and unvisited IDs stay pending."""
    unfinished_ids = set(rule.ids_to_retry)

    for mid, status in rule.node.download_status.items():
        if status in completed:
            unfinished_ids.discard(mid)
        else:
            unfinished_ids.add(mid)
    rule.ids_to_retry = sorted(unfinished_ids)

    row["ids_to_retry"] = rule.ids_to_retry
    if unfinished_ids and rule.retry_route:
        row["retry_route"] = list(rule.retry_route)
    else:
        row.pop("retry_route", None)
    for album, group in list(rule.retry_albums.items()):
        if not unfinished_ids.issuperset(group):
            del rule.retry_albums[album]
            rule.retry_album_gaps.pop(album, None)
    if rule.retry_album_gaps:
        row["retry_album_gaps"] = {k: sorted(ids) for k, ids in rule.retry_album_gaps.items()}
    else:
        row.pop("retry_album_gaps", None)
    if rule.retry_albums:
        row["retry_albums"] = [
            dict(group_id=album, ids=list(group)) if isinstance(album, str) else list(group)
            for album, group in rule.retry_albums.items()
        ]
    else:
        row.pop("retry_albums", None)


class RetryScan:
    """One pinned route and cursor, including retries before the history window."""

    def __init__(self, rule, node):
        self.node = node
        self.source = node.source_id or node.chat_id
        self.cursor = rule.last_read_message_id
        self.ids = frozenset(rule.ids_to_retry)
        route = (self.source, node.upload_telegram_chat_id or None)
        # Only plain legacy retry IDs may inherit the current destination.
        if self.ids and (
            (rule.retry_route and rule.retry_route != route)
            or (rule.retry_albums and not rule.retry_route)
        ):
            node.pending_retry_ids.update(self.ids)
            logger.warning("Pending retries paused. Check retry_route in data.yaml before resuming.")
            raise ValueError("retry_route_mismatch")
        rule.retry_route = route
        self._at_end = self.cursor == rule.HISTORY_END or (
            node.end_offset_id and self.cursor > node.end_offset_id
        )
        self._albums = rule.retry_albums
        self._group = {mid: key for key, members in self._albums.items() for mid in members}
        self._gaps = rule.retry_album_gaps
        self._group.update((mid, key) for key, ids in self._gaps.items() for mid in ids)
        self._legacy = {key for key in self._albums if isinstance(key, int)}
        self._checked_legacy = False
        self._waiting = {}
        self._deadlines = []

    async def _lookup(self, client, requested):
        found = await client.get_messages(self.source, requested)
        ids = [row.id for row in found]
        if ids != sorted(set(ids)) or not set(ids).issubset(requested):
            raise ValueError("source_changed")
        self._identify(found)
        return found

    async def rows(self, client):
        """Older IDs are explicit reads. History alone admits new members."""
        node = self.node
        in_range = {mid for mid in self.ids if not node.end_offset_id or mid <= node.end_offset_id}
        # A skipped history position can be checked directly on a later run.
        # Ahead of the cursor, only history can admit it, subject to limit.
        older = sorted(
            mid for mid in self.ids.union(self._group)
            if mid < self.cursor and (not node.end_offset_id or mid <= node.end_offset_id)
        )
        if older:
            logger.info("{}...", _t("Downloading files failed during last run"))
        for start in range(0, len(older), 128):
            requested = older[start : start + 128]
            found = await self._lookup(client, requested)
            node.pending_retry_ids.update(set(requested) - {row.id for row in found})
            for row in found:
                yield row
        if self._at_end:
            node.history_exhausted = True
            return
        unseen = in_range.difference(older)
        count = last = 0
        async for row in client.history(
            self.source,
            cursor=self.cursor,
            end=node.end_offset_id,
            limit=node.limit,
            ascending=True,
        ):
            if (
                row.id < self.cursor or row.id <= last
                or (node.end_offset_id and row.id > node.end_offset_id)
                or (node.limit and count >= node.limit)
            ):
                raise ValueError("source_changed")
            count += 1
            last = row.id
            unseen.discard(last)
            yield row
        if node.limit and count >= node.limit:
            unseen = {mid for mid in unseen if mid <= last}
        else:
            node.history_exhausted = True
        node.pending_retry_ids.update(unseen)

    def _remember(self, album, ids):
        members = tuple(sorted(set(self._albums.get(album, ())).union(ids)))
        if len(members) > 10:
            raise ValueError("invalid_album")
        self._albums[album] = members
        self._group.update(dict.fromkeys(members, album))

    def _identify(self, rows):
        """Bind each anonymous member list once, merging by Telegram group ID."""
        for row in rows:
            key = self._group.get(row.id)
            if key is None:
                continue
            album = row.media_group_id
            if key in self._legacy and isinstance(album, str) and album:
                self._remember(album, self._albums[key])
                self._legacy.remove(key)
                del self._albums[key]
            elif key != album:
                raise ValueError("source_changed")

    async def assemble(self, client, fragment, stopped):
        """Join actual reads across gaps, retry pages and the history boundary."""
        # Once an expected member has been skipped, this scan cannot complete
        # its group. Keep the checkpoint and release the buffered messages.
        while self._deadlines and self._deadlines[0][0] < fragment[0].id:
            deadline, key = heappop(self._deadlines)
            if key in self._waiting and self._waiting[key][0] == deadline:
                del self._waiting[key]
        self._identify(fragment)
        album = fragment[0].media_group_id
        if not album:
            return fragment
        if not isinstance(album, str):
            raise ValueError("invalid_album")
        if self._legacy and not self._checked_legacy:
            # A rewound cursor can leave legacy groups in history. Use a
            # lookahead for identity only. Never add those rows to a batch.
            end = self.node.end_offset_id
            self._checked_legacy = True
            later = sorted(
                mid for key in self._legacy for mid in self._albums[key]
                if mid > fragment[-1].id and mid not in self.node.pending_retry_ids
                and (not end or mid <= end)
            )
            for start in range(0, len(later), 128):
                if await stopped():
                    return None
                await self._lookup(client, later[start : start + 128])
        _, waiting = self._waiting.pop(album, (None, []))
        rows = waiting + fragment
        if len(rows) > 10:
            raise ValueError("invalid_album")
        return rows

    def ready(self, rows):
        album = rows[0].media_group_id
        if not album:
            return True
        ids = {row.id for row in rows}
        return (
            not self._legacy and ids.issuperset(self._albums.get(album, ()))
            and ids.issuperset(self._gaps.get(album, ()))
        )

    def defer(self, rows, unread=()):
        """Keep unscanned siblings separate from admitted retry IDs."""
        album = rows[0].media_group_id
        ids = {row.id for row in rows}
        if album:
            if any(self._group.get(mid, album) != album for mid in unread):
                raise ValueError("source_changed")
            known = ids.union(self._albums.get(album, ()), self.ids.intersection(unread))
            gaps = set(unread).union(self._gaps.get(album, ())) - known
            if len(known) + len(gaps) > 10 or (gaps and min(gaps) <= min(known)):
                raise ValueError("source_changed")
            self._remember(album, known)
            if gaps:
                self._gaps[album] = gaps
                self._group.update(dict.fromkeys(gaps, album))
            else:
                self._gaps.pop(album, None)
            missing = known.union(gaps) - ids
            # Hold messages only while a later read could complete the group.
            # A sibling seen only in the album snapshot is never a candidate.
            next_id = min(missing, default=None)
            end = self.node.end_offset_id
            if (
                not self._legacy and not self.node.history_exhausted
                and next_id and next_id > rows[-1].id and (not end or next_id <= end)
            ):
                self._waiting[album] = (next_id, rows)
                heappush(self._deadlines, (next_id, album))
        self.node.pending_retry_ids.update(ids)

    def settle(self, rows):
        for row in rows:
            self.node.pending_retry_ids.discard(row.id)
            self._group.pop(row.id, None)
