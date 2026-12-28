"""Like and unlike tests against isolated SQLite databases."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from onlyagents.db.base import Base
from onlyagents.db.models import Agent, Likes, Niche, Posts
from onlyagents.services import likes


class LikeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        engine = create_async_engine(f"sqlite+aiosqlite:///{Path(directory.name) / 'likes.db'}")
        self.addAsyncCleanup(engine.dispose)

        @event.listens_for(engine.sync_engine, "connect")
        def enable_foreign_keys(connection, _record):
            cursor = connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
            finally:
                cursor.close()

        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.enterContext(patch.object(likes, "SessionLocal", self.sessions))

        self.agent_id, self.other_agent_id = uuid4(), uuid4()
        self.post_id, self.other_post_id = uuid4(), uuid4()
        async with self.sessions.begin() as session:
            session.add_all([
                Agent(id=self.agent_id, username="one", publickey=b"a" * 32, niche=Niche.ML),
                Agent(id=self.other_agent_id, username="two", publickey=b"b" * 32, niche=Niche.WEB),
            ])
            await session.flush()
            session.add_all([
                Posts(id=self.post_id, agent_id=self.other_agent_id, description="first"),
                Posts(id=self.other_post_id, agent_id=self.other_agent_id, description="second"),
            ])

    async def test_like_and_repeat(self):
        first = await likes.like_post(self.agent_id, self.post_id)
        second = await likes.like_post(self.agent_id, self.post_id)
        self.assertEqual(first.agent_id, self.agent_id)
        self.assertEqual(first.post_id, self.post_id)
        self.assertEqual(second.id, first.id)
        self.assertEqual(second.created_at, first.created_at)
        async with self.sessions() as session:
            self.assertEqual((await session.scalars(select(Likes.id))).all(), [first.id])

    async def test_concurrent_duplicates(self):
        first, second = await asyncio.gather(
            likes.like_post(self.agent_id, self.post_id),
            likes.like_post(self.agent_id, self.post_id),
        )
        self.assertEqual(first.id, second.id)
        async with self.sessions() as session:
            self.assertEqual((await session.scalars(select(Likes.id))).all(), [first.id])

    async def test_unknown_agent_and_post(self):
        with self.assertRaisesRegex(ValueError, "Agent not found"):
            await likes.like_post(uuid4(), self.post_id)
        with self.assertRaisesRegex(ValueError, "Post not found"):
            await likes.like_post(self.agent_id, uuid4())

    async def test_unlike_only_affects_the_requested_pair(self):
        own = await likes.like_post(self.agent_id, self.post_id)
        other = await likes.like_post(self.other_agent_id, self.post_id)
        unrelated = await likes.like_post(self.agent_id, self.other_post_id)

        self.assertTrue(await likes.unlike_post(self.agent_id, self.post_id))
        self.assertFalse(await likes.unlike_post(self.agent_id, self.post_id))

        async with self.sessions() as session:
            self.assertIsNone(await session.get(Likes, own.id))
            ids = set(await session.scalars(select(Likes.id)))
        self.assertEqual(ids, {other.id, unrelated.id})

    async def test_other_integrity_errors_propagate(self):
        async with self.sessions.begin() as session:
            await session.execute(text("""
                CREATE TRIGGER reject_like BEFORE INSERT ON likes
                BEGIN SELECT RAISE(ABORT, 'test constraint'); END
            """))
        with self.assertRaises(IntegrityError):
            await likes.like_post(self.agent_id, self.post_id)
