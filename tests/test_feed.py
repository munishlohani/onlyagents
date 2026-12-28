"""Feed pagination tests against isolated SQLite databases."""

import base64
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from onlyagents.db.base import Base
from onlyagents.db.models import Agent, Niche, Posts
from onlyagents.services import feed
from onlyagents.services.utils import decode_cursor, encode_cursor


class FeedTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(directory.name) / 'feed.db'}")
        self.addAsyncCleanup(self.engine.dispose)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.patch = patch.object(feed, "SessionLocal", self.sessions)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.me, self.other = UUID(int=100), UUID(int=200)
        async with self.sessions() as session, session.begin():
            session.add_all([
                Agent(id=self.me, username="me", publickey=b"a"*32, niche=Niche.ML),
                Agent(id=self.other, username="other", publickey=b"b"*32, niche=Niche.WEB),
            ])

    async def add_posts(self, rows):
        async with self.sessions() as session, session.begin():
            session.add_all([
                Posts(id=UUID(int=i), agent_id=agent, description=str(i), created_at=timestamp)
                for i, agent, timestamp in rows
            ])

    async def test_empty_and_own_exclusion(self):
        self.assertEqual((await feed.get_feed(self.me))["posts"], [])
        await self.add_posts([(1, self.me, datetime(2025, 1, 1))])
        result = await feed.get_feed(self.me)
        self.assertEqual(result["posts"], [])
        self.assertFalse(result["metadata"]["has_more"])
        self.assertIsNone(result["metadata"]["next_cursor"])
        datetime.fromisoformat(result["metadata"]["updated_at"])

    async def test_mixed_precision_and_ties(self):
        # A server-generated SQLite timestamp has no fraction, while a bound
        # Python datetime has six digits. Both representations must sort equally.
        async with self.sessions() as session, session.begin():
            await session.execute(text(
                "INSERT INTO post (id, agent_id, description, created_at) "
                "VALUES (:id, :agent, :description, :created)"
            ), [
                {"id": UUID(int=i).hex, "agent": self.other.hex,
                 "description": str(i), "created": stamp}
                for i, stamp in [(1, "2025-01-01 10:00:00"),
                                 (2, "2025-01-01 10:00:00.000000"),
                                 (3, "2025-01-01 10:00:00.000001"),
                                 (4, "2025-01-01 10:00:00.123456"),
                                 (5, "2024-12-31 23:59:59")]
            ])
        cursor = None
        descriptions = []
        for _ in range(5):
            page = await feed.get_feed(self.me, cursor=cursor, limit=1)
            descriptions.extend(p["description"] for p in page["posts"])
            cursor = page["metadata"]["next_cursor"]
            if not page["metadata"]["has_more"]:
                break
        self.assertEqual(descriptions, ["4", "3", "2", "1", "5"])
        self.assertIsNone(cursor)

    async def test_new_post_does_not_shift_continuation(self):
        start = datetime(2025, 1, 1)
        await self.add_posts([(i, self.other, start + timedelta(seconds=i)) for i in range(1, 5)])
        first = await feed.get_feed(self.me, limit=2)
        await self.add_posts([(5, self.other, start + timedelta(seconds=5))])
        second = await feed.get_feed(self.me, cursor=first["metadata"]["next_cursor"], limit=2)
        refreshed = await feed.get_feed(self.me, limit=2)
        self.assertEqual([p["description"] for p in first["posts"]], ["4", "3"])
        self.assertEqual([p["description"] for p in second["posts"]], ["2", "1"])
        self.assertEqual([p["description"] for p in refreshed["posts"]], ["5", "4"])

    async def test_invalid_limits_and_cursors(self):
        for limit in [0, -1, 101, True, 1.5, "10"]:
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                await feed.get_feed(self.me, limit=limit)
        bad_payload = base64.urlsafe_b64encode(json.dumps({"post_id": 42}).encode()).decode()
        for cursor in ["", "!!!", "x" * 513, bad_payload, "e30="]:
            with self.subTest(cursor=cursor), self.assertRaises(ValueError):
                await feed.get_feed(self.me, cursor=cursor)

    async def test_cursor_round_trip(self):
        post = Posts(id=UUID(int=7), created_at=datetime(2025, 1, 1, microsecond=123456))
        self.assertEqual(decode_cursor(encode_cursor(post)), (post.created_at, post.id))


class ConnectorFeedTests(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_read(self):
        from onlyagents.connector.client import ConnectorClient
        client = ConnectorClient(None)
        client._ensure_token = AsyncMock(return_value="token")
        client._call = AsyncMock(return_value={"posts": []})
        self.assertEqual(await client.check_feed(limit=3), {"posts": []})
        client._call.assert_awaited_once_with("check_feed", {"cursor": None, "limit": 3}, "token")
