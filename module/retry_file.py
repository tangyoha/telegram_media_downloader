"""The retry section of data.yaml: imported once, and exported after every checkpoint."""

from __future__ import annotations

from typing import TYPE_CHECKING

from module.config_yaml import ConfigError, retry_ids

if TYPE_CHECKING:
    from module.app import ChatDownloadConfig


def load_retry_context(
    row: dict, ids_to_retry: list[int]
) -> tuple[tuple[int, int | None] | None, dict[str | int, tuple[int, ...]], dict[str, set[int]]]:
    """Check saved identities without expanding the list of retryable messages."""
    def valid_peer(value: object) -> bool:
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
    # Users edit the ID list alone. An album hint for an ID they removed is
    # dropped with it, and the scan record settles that member.
    listed, claimed = set(ids_to_retry), set()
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
        if not minimum <= len(ids) <= 10 or sorted(ids) != group or ids & claimed:
            raise ConfigError("Invalid pending album members")
        key = group[0] if legacy else item["group_id"]
        if key in albums or (route and route[1] is None):
            raise ConfigError("Invalid pending album identity")
        claimed.update(ids)
        albums[key] = tuple(mid for mid in group if mid in listed)
    empty = {key for key, members in albums.items() if not members}
    albums = {key: members for key, members in albums.items() if members}
    # Hints only constrain an already-pending upload. They are never sent
    # without a real read, identity check and the matching pending members.
    gaps = row.get("retry_album_gaps", {})
    if not isinstance(gaps, dict):
        raise ConfigError("Invalid pending album gaps")
    used = set(ids_to_retry)
    waiting = {}
    for key, values in gaps.items():
        ids = retry_ids(values)
        if key in empty:
            continue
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


def save_progress(rule: ChatDownloadConfig, row: dict, cursor: int) -> None:
    """Commit this run's outcomes, then describe the owed messages in data.yaml."""
    outcomes = rule.node.download_status
    done = {mid for mid, status in outcomes.items() if status.name in ("SuccessDownload", "SkipDownload")}
    if rule.state:
        # Opening the record imported the rows an earlier preview had listed here.
        row.pop("pending_reads", None)
        rule.state.checkpoint(done, outcomes.keys() - done, cursor)
        rule.ids_to_retry = rule.state.export(row)
        return
    # No scan has opened a record. Keep the saved context for the one that will.
    rule.ids_to_retry = sorted(outcomes.keys() - done | set(rule.ids_to_retry) - done)
    row["ids_to_retry"] = rule.ids_to_retry
    if rule.ids_to_retry and rule.retry_route:
        row["retry_route"] = list(rule.retry_route)
    if not rule.ids_to_retry:
        for name in ("retry_route", "retry_albums", "retry_album_gaps"):
            row.pop(name, None)
