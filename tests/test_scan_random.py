"""Random operations between and during runs, checked against rules a user can state.

Set SCAN_SEEDS=2000 for a long search, or SCAN_SEED=17 to replay one failure.
"""

import os
import random
from pathlib import Path

from ruamel.yaml import YAML

import media_downloader as md
import module.app
from tmd_grammers import UserError
from module.app import DownloadStatus
from module.scan_state import Work
from tests.test_album_evidence import AlbumEvidence, photo, single
from tests.test_user_ipc import DISC, DST


class Crash(BaseException):
    pass


class RandomForward(AlbumEvidence):
    """Hidden rows, failed reads, crashes, lost replies, and edits of the task itself."""

    def build(self, rng):
        self.rng, rows, mid, group = rng, [], 8, 100
        while mid < 20:
            if rng.random() < 0.6:
                group += 1
                for _ in range(rng.randint(2, 3)):
                    rows.append(photo(mid, group=str(group)))
                    mid += 1
                    if rng.random() < 0.2:
                        rows.append(single(mid))
                        mid += 1
            else:
                rows.append(single(mid))
                mid += 1
        self.full = rows
        self.albums = {}
        for item in rows:
            if item.get("group_id"):
                self.albums.setdefault(item["group_id"], set()).add(item["id"])
        self.album_of = {mid: ids for ids in self.albums.values() for mid in ids}
        self.target, self.route = DST, DST
        self.accepted = {DST: set(), DISC: set()}
        self.unknown = {DST: set(), DISC: set()}
        # A person verified that these never arrived, so they are owed again.
        self.absent = {DST: set(), DISC: set()}
        # Rows this route has really read, and siblings it has only seen.
        self.read, self.seen, self.faults = set(), set(), True
        self.floor = 8
        # Rows the filter excluded in a run that reached them. Only a start
        # moved back by the user may bring them up again.
        self.wanted, self.skipped = lambda mid: True, {DST: set(), DISC: set()}
        self.trail, self.broken = [], []

    def edit(self, **changes):
        yaml, path = YAML(), Path(self.app.config_file)
        doc = yaml.load(path)
        doc["chat"][0].update(changes)
        yaml.dump(doc, path)
        self.app.load_config()

    def fault(self, chance=0.04):
        """Any external step may fail or be the last thing this process does."""
        if self.faults and self.rng.random() < chance:
            raise self.rng.choice((TimeoutError(), UserError("network_error"), Crash()))

    def instrument(self):
        """Wrap the simulated RPC. Only answers that arrive count as evidence."""
        engine = self.client.engine
        query, album, by_id, call = engine._query, engine.read_album, engine.read_ids, engine._call
        yaml_write = self.real_yaml

        async def page(method, **options):
            self.fault()
            answer = await query(method, **options)
            self.read.update(m["id"] for m in answer["items"])
            return answer

        async def lookup(chat, mid):
            self.fault(0.08)
            answer = await album(chat, mid)
            if self.faults and self.rng.random() < 0.15:
                answer = [m for m in answer if m["id"] == mid]
            # Below a start chosen by the user, a new sibling is out of range.
            self.seen.update(m["id"] for m in answer if m["id"] >= self.floor)
            return answer

        async def rows(chat, ids):
            self.fault()
            answer = await by_id(chat, ids)
            self.seen.update(m["id"] for m in answer if m)
            return answer

        async def send(request, **options):
            ids = {m["message_id"] for m in request["args"]["members"]}
            self.check_send(ids)
            self.world.lose_reply = self.faults and self.rng.random() < 0.08
            lost = self.world.lose_reply
            try:
                answer = await call(request, **options)
            finally:
                (self.unknown if lost else self.accepted)[self.target].update(ids)
            return answer

        settle = self.app.set_download_id

        def outcome(node, mid, status):
            if status is DownloadStatus.SkipDownload and not self.wanted(mid) \
                    and mid not in self.unknown[self.target]:
                self.skipped[self.target].add(mid)
            return settle(node, mid, status)

        def write(*args):
            self.fault(0.02)
            yaml_write(*args)
            self.fault(0.02)

        engine._query, engine._call = page, send
        engine.album.side_effect, engine.messages.side_effect = lookup, rows
        self.app.set_download_id = outcome
        module.app.atomic_yaml = write

    def check_send(self, ids):
        sent = self.accepted[self.target] | self.unknown[self.target]
        # The task reports errors instead of raising them, so collect these.
        if ids & sent:
            self.broken.append(("sent twice", ids))
        if ids & self.skipped[self.target]:
            self.broken.append(("skipped before, and the start did not move back", ids))
        if not all(map(self.wanted, ids)):
            self.broken.append(("excluded by the filter", ids))
        if ids - self.allowed:
            self.broken.append(("outside the range and the retry list", ids))
        for album in {frozenset(self.album_of.get(mid, ())) for mid in ids}:
            waiting = (album & (self.read | self.seen) & self.allowed) - ids - sent
            waiting = {mid for mid in waiting - self.skipped[self.target] if self.wanted(mid)}
            if waiting:
                self.broken.append(("album split although the rest was known", ids, waiting))

    def position(self):
        """The start and retry list, including what a crash kept out of the YAML files."""
        rule, db = self.app.chat_download_config["source"], self.client.journal.db
        start, owed, route = rule.last_read_message_id, set(rule.ids_to_retry), f"%{self.target}]"
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='scan_tasks'").fetchone():
            owed |= {m for m, in db.execute(
                "SELECT mid FROM scan_members WHERE work=? AND route LIKE ?", (Work.OWED, route)
            )}
            for cursor, in db.execute(
                "SELECT cursor FROM scan_tasks WHERE exported_cursor=? AND route LIKE ?", (start, route)
            ):
                start = cursor
        return start, owed

    async def run_task(self):
        start, owed = self.position()
        related = set().union(owed, *(self.album_of.get(mid, ()) for mid in owed))
        self.allowed = related | self.absent[self.target] | {
            m["id"] for m in self.full if m["id"] >= start
        }
        if self.route != self.target and not owed:
            # The former target's reads do not carry over.
            self.route, self.read, self.seen = self.target, set(), set()
            self.floor = start
            self.reopen(start)
        self.app.is_running, self.app.download_failed = True, False
        self.instrument()
        error = None
        try:
            await md.download_all_chat(self.client)
            error = self.app.chat_download_config["source"].node.scan_error
            self.app.update_config()
        except (Crash, BaseExceptionGroup, TimeoutError, UserError) as exc:
            if isinstance(exc, BaseExceptionGroup) and exc.split(Crash)[1]:
                raise
            error = "crash"
        finally:
            module.app.atomic_yaml = self.real_yaml
        await self.client.stop()
        await self.connected()
        self.app.load_config()
        rule = self.app.chat_download_config["source"]
        self.trail.append((self.target, error, rule.last_read_message_id, rule.ids_to_retry))
        self.assertEqual(self.broken, [])
        return error

    def reconcile(self, everything=False):
        log = self.client.journal
        for item in list(log.unresolved()):
            if item["state"] == "ready" or not everything and self.rng.random() < 0.5:
                continue
            key = item["operation"]
            ids = {m for m, in log.db.execute("SELECT source_id FROM members WHERE operation=?", (key,))}
            target, = log.db.execute("SELECT target FROM deliveries WHERE operation=?", (key,)).fetchone()
            if self.rng.random() < 0.6:
                log.reconcile(key, confirmed=[9000 + mid for mid in sorted(ids)])
                self.accepted[int(target)].update(ids)
            else:
                log.reconcile(key, verified_absent=True)
                self.absent[int(target)] |= ids
            self.unknown[int(target)] -= ids

    def change_task(self):
        roll = self.rng.random()
        current, owed = self.position()
        if roll < 0.15:
            self.target = DISC if self.target == DST else DST
            self.edit(upload_telegram_chat_id=self.target)
        elif roll < 0.3:
            start = self.rng.randint(8, 20)
            if start > current:
                keep = set().union(*({mid} | self.album_of.get(mid, set()) for mid in owed), ())
                self.read = {m for m in self.read if m >= start or m in keep}
                self.seen = {m for m in self.seen if m >= start or m in keep}
            self.floor = start
            self.reopen(start)
            self.edit(last_read_message_id=start)
        elif roll < 0.5:
            self.edit(limit=self.rng.choice((0, 0, 1, 2, 3)))
        elif roll < 0.65:
            self.reconcile()
        elif roll < 0.8:
            self.choose_filter()

    def reopen(self, start):
        """A new scan from here knows only what Telegram returns to it."""
        again = {m for m in self.skipped[self.target] if m >= start}
        self.skipped[self.target] -= again
        self.read, self.seen = self.read - again, self.seen - again

    def choose_filter(self, everything=False):
        rule, self.wanted = ("id > 0", lambda mid: True) if everything else self.rng.choice((
            ("id > 0", lambda mid: True),
            ("id > 13", lambda mid: mid > 13),
            ("id < 13", lambda mid: mid < 13),
            ("id != 10 && id != 15", lambda mid: mid not in (10, 15)),
        ))
        self.edit(download_filter=rule)

    async def scenario(self, seed):
        await self.asyncSetUp()
        self.promised = set()
        self.build(random.Random(seed))
        await self.configure(upload_telegram_chat_id=DST)
        for _ in range(self.rng.randint(2, 6)):
            hide = self.rng.choice((0, 0.15, 0.4))
            self.world.rows = [m for m in self.full if self.rng.random() >= hide]
            await self.run_task()
            self.change_task()
        # Everything becomes readable and every open question is answered.
        self.faults, self.world.rows = False, self.full
        self.reconcile(everything=True)
        self.choose_filter(everything=True)
        rule = self.app.chat_download_config["source"]
        route = self.app.app_data["chat"][0].get("retry_route") if self.app.app_data.get("chat") else None
        self.target = route[1] if route else self.target
        self.edit(limit=0, upload_telegram_chat_id=self.target)
        rule = self.app.chat_download_config["source"]
        start, owed = self.position()
        self.promised = owed | {m["id"] for m in self.full if m["id"] >= start}
        if self.route == self.target:
            self.promised |= self.read
        for _ in range(3):
            error = await self.run_task()
            if error == "retry_route_mismatch":
                # Paused until the user restores the route named in data.yaml.
                self.target = self.app.app_data["chat"][0]["retry_route"][1]
                self.edit(upload_telegram_chat_id=self.target)
                error = await self.run_task()
        self.assertIsNone(error)
        rule = self.app.chat_download_config["source"]
        self.assertEqual(rule.ids_to_retry, [])
        self.assertFalse(
            self.promised - self.accepted[self.target] - self.skipped[self.target], "read but never sent"
        )
        left = self.client.journal.db.execute(
            "SELECT mid,work FROM scan_members WHERE work!=? AND route LIKE ?", (Work.DONE, f'%{self.target}]')
        ).fetchall()
        self.assertEqual(left, [], "finished messages still take space")

    async def test_no_loss_duplicate_or_split_under_random_operations(self):
        self.real_yaml = module.app.atomic_yaml
        only = os.environ.get("SCAN_SEED")
        first = int(os.environ.get("SCAN_FIRST", 0))
        seeds = [int(only)] if only else range(first, first + int(os.environ.get("SCAN_SEEDS", 60)))
        for seed in seeds:
            with self.subTest(seed=seed):
                try:
                    await self.scenario(seed)
                except BaseException as exc:
                    print("seed", seed, repr(exc)[:200], [(m["id"], m.get("group_id")) for m in self.full],
                          self.trail, self.accepted, self.unknown, self.promised, sep="\n  ")
                    raise


for _name in [n for n in dir(AlbumEvidence) if n.startswith("test_")]:
    setattr(RandomForward, _name, None)
del AlbumEvidence, _name
