"""A slow forum must not hold back another lookup, and a failed one must say why."""

import asyncio
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from tmd_grammers import UserError

from module import forum_topics
from module.forum_topics import ForumTopics

SLOW, OTHER = -1001, -1002


class TopicLookupTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []
        self.release = asyncio.Event()
        self.client = NS(me=NS(id=1), engine=NS(forum_topics=self.fetch))
        self.topics = ForumTopics(self.client)

    async def fetch(self, chat, *, query, cursor, limit, ids):
        self.calls.append((chat, query, ids))
        if chat == SLOW:
            await self.release.wait()
        return dict(topics=[dict(id=7, title="Seven")], next=None)

    async def test_a_silent_forum_does_not_delay_another_one(self):
        slow = asyncio.create_task(self.topics.page(SLOW))
        await asyncio.sleep(0)
        async with asyncio.timeout(1):
            page = await self.topics.page(OTHER)
        self.assertEqual(page["topics"], [dict(id=7, name="Seven")])
        self.assertIsNone(page["problem"])
        self.release.set()
        await slow

    async def test_a_number_is_looked_up_as_an_id_and_a_title_at_the_same_time(self):
        work = asyncio.create_task(self.topics.page(SLOW, "123"))
        async with asyncio.timeout(1):
            while len(self.calls) < 2:
                await asyncio.sleep(0)
        self.assertCountEqual(self.calls, [(SLOW, "123", None), (SLOW, "", [123])])
        self.release.set()
        self.assertFalse((await work)["limited"])

    async def test_equal_lookups_still_share_one_request(self):
        work = [asyncio.create_task(self.topics.page(SLOW)) for _ in range(3)]
        await asyncio.sleep(0.01)
        self.release.set()
        await asyncio.gather(*work)
        self.assertEqual(self.calls, [(SLOW, "", None)])
        self.assertFalse(self.topics.locks)

    async def test_the_reason_for_an_incomplete_list_is_kept(self):
        wait_for = asyncio.wait_for

        async def impatient(work, timeout):
            return await wait_for(work, 0.01)

        with patch.object(forum_topics.asyncio, "wait_for", impatient):
            for query in ("", "123"):
                page = await self.topics.page(SLOW, query)
                self.assertEqual((page["limited"], page["problem"]), (True, "timeout"))

        async def denied(*args, **kwargs):
            raise UserError("channel_private")

        self.client.engine.forum_topics = denied
        page = await self.topics.page(OTHER)
        self.assertEqual((page["limited"], page["problem"]), (True, "channel_private"))
