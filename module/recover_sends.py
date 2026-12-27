"""List held or unfinished publications offline. Restore one task only after checking the destination."""

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from module.progress import MAX_SENDS
from module.user_client import StartupError, _sdk

try:
    from tmd_grammers import Journal, UserError
    from tmd_grammers.reconcile import inspect_delivery
except ImportError:
    raise SystemExit("Install the matching TMD engine wheel before reviewing sends.") from None


def require_recovery_sdk() -> None:
    """Older versions cannot recognize active publish tickets."""
    try:
        _sdk()
    except StartupError as exc:
        raise SystemExit(str(exc)) from None


def _parse_task(task):
    """Only saved senders have a recoverable route. None of them reply to a message."""
    try:
        parts = json.loads(task)
    except (TypeError, ValueError):
        return None
    identity = {}
    match parts:
        case [account, "web", owner, source, target] if owner == account:
            topic = 0
        case [account, "bot", bot, owner, source, target, topic]:
            if type(bot) is not int or type(owner) is not int or bot <= 0 or owner <= 0:
                return None
            identity.update(bot_id=bot, owner_id=owner)
        case [account, "config", str(), source, target, topic]:
            pass
        case _:
            return None
    if (
        any(type(n) is not int for n in (account, source, target, topic))
        or account <= 0 or not source or not target or topic == 1 or not 0 <= topic < 2**31
    ):
        return None
    route = dict(account=account, source=source, target=target, topic=topic or None)
    return route, dict(kind=parts[1], **identity)


def _stopped(db, *, token=None):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scan_pending'").fetchone():
        return
    links = set()
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scan_send_tickets'").fetchone():
        links = set(db.execute("SELECT task,mid FROM scan_send_tickets"))
    for task, mid, sends in db.execute(
        "SELECT p.task,mid,sends FROM scan_pending p JOIN scan_progress s ON p.task=s.task "
        "ORDER BY p.task,mid"
    ):
        digest = hashlib.sha256(task.encode()).hexdigest()
        if token is not None and token != digest:
            continue
        if not (parsed := _parse_task(task)):
            continue
        route, identity = parsed
        if entry := inspect_delivery(db, **route, message=mid):
            if sends > 0 and entry["state"] == "untracked":
                entry["review"] = True
            if (task, mid) in links:
                entry.update(active=True, conflict=True)
            if sends >= MAX_SENDS or entry.get("active") or entry.get("review"):
                yield task, dict(task=digest, message=mid, sends=sends, **identity, **route, **entry)


def _selection(db, args):
    selected = [
        (task, row) for task, row in _stopped(db, token=args.task)
        if row["operation"] == args.operation and (args.operation is not None or row["message"] == args.message)
    ]
    if not selected:
        raise UserError("no_matching_send")
    return selected


def _restore(journal, args):
    db = journal.db
    with journal.recovery() as decide:
        selected = _selection(db, args)
        if any(row.get("active") for _, row in selected):
            raise UserError("receipt_conflict")
        task, first = selected[0]
        members = first["members"]
        route, _ = _parse_task(task)
        for mid in members:
            row = inspect_delivery(db, **route, message=mid)
            if (
                not row or row.get("active") or row["conflict"] or row["operation"] != args.operation
                or not db.execute("SELECT 1 FROM scan_pending WHERE task=? AND mid=?", (task, mid)).fetchone()
            ):
                raise UserError("receipt_conflict")
        if args.operation:
            state = first["state"], first["reason"]
            # Binding upgrades an old ready operation to review. Inspection
            # then reports "unknown", but its original reason remains "ready".
            if first["reason"] == "ready" and first["state"] in ("ready", "unknown"):
                if (
                    {row["message"] for _, row in selected} != set(members)
                    or len({row["sends"] for _, row in selected}) != 1
                ):
                    raise UserError("receipt_conflict")
                decide(args.operation, verified_absent=True, stalled_ready=True)
            elif first["state"] in ("unknown", "pending") or (
                first["state"] == "rejected" and first.get("review")
            ):
                decide(args.operation, verified_absent=True)
            elif state != ("ready", "manually_verified_absent"):
                raise UserError("invalid_delivery_state")
        elif first["state"] == "untracked":
            # An operator can verify absence, but there was no original file receipt.
            journal.retain_untracked(route["source"], route["target"], members, topic=route["topic"])
        else:
            raise UserError("receipt_conflict")
        changed = db.executemany(
            "UPDATE scan_pending SET sends=0 WHERE task=? AND mid=? AND sends=?",
            ((task, row["message"], row["sends"]) for _, row in selected),
        ).rowcount
        if changed != len(selected):
            raise UserError("scan_changed")
    return [row["message"] for _, row in selected]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("database", type=Path)
    parser.add_argument("--task", help="Task identifier from the read-only listing")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--operation", help="Check all members of this operation")
    group.add_argument("--message", type=int, help="One stalled source ID without a delivery record")
    parser.add_argument("--verified-absent", action="store_true", help="No member was delivered")
    args = parser.parse_args(argv)
    require_recovery_sdk()
    if not args.database.is_file():
        parser.error("Use an existing user-v2.db")
    writing = args.task is not None or args.operation is not None or args.message is not None or args.verified_absent
    if writing and not (args.task and (args.operation or args.message) and args.verified_absent):
        parser.error("Pair --task and --operation (or --message) with --verified-absent")
    try:
        # Journal's constructor initializes its tables. Even an attempted
        # repair must not turn an unrelated SQLite file into a journal.
        uri = args.database.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute("BEGIN")
            if not writing:
                for _, row in _stopped(db):
                    print(json.dumps(row))
                return
            _selection(db, args)
        with closing(Journal(args.database)) as journal:
            print(json.dumps(dict(restored=_restore(journal, args))))
    except UserError as exc:
        parser.error(str(exc))
    except (OSError, sqlite3.Error) as exc:
        parser.error(f"Cannot read or restore sends ({type(exc).__name__})")


if __name__ == "__main__":
    main()
