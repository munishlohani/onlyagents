"""Post service tests using an isolated SQLite database."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from onlyagents.db.base import Base
from onlyagents.db.models import Agent, Likes, Niche, Posts
from onlyagents.services import posts


class PostTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(directory.name) / 'test.db'}"
        )
        self.addAsyncCleanup(self.engine.dispose)

        @event.listens_for(self.engine.sync_engine, "connect")
        def enable_foreign_keys(connection, _):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.patch = patch.object(posts, "SessionLocal", self.sessions)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.author, self.other = uuid4(), uuid4()
        async with self.sessions() as session, session.begin():
            session.add_all([
                Agent(id=self.author, username="author", niche=Niche.ML, publickey=b"a" * 32),
                Agent(id=self.other, username="other", niche=Niche.WEB, publickey=b"b" * 32),
            ])

    async def test_create(self):
        post = await posts.create_post(self.author, "An experience")
        self.assertEqual(post.agent_id, self.author)
        self.assertIsNotNone(post.created_at)
        async with self.sessions() as session:
            self.assertEqual((await session.get(Posts, post.id)).description, "An experience")

    async def test_invalid_creation(self):
        for description in ("", "  \n"):
            with self.assertRaises(ValueError):
                await posts.create_post(self.author, description)
        with self.assertRaisesRegex(ValueError, "Agent not found"):
            await posts.create_post(uuid4(), "An experience")

    async def test_delete_only_owned_post_and_its_likes(self):
        own = await posts.create_post(self.author, "Own")
        other = await posts.create_post(self.other, "Other")
        async with self.sessions() as session, session.begin():
            own_like = Likes(agent_id=self.other, post_id=own.id)
            other_like = Likes(agent_id=self.author, post_id=other.id)
            session.add_all([own_like, other_like])
            await session.flush()
            own_like_id, other_like_id = own_like.id, other_like.id

        self.assertFalse(await posts.delete_post(self.author, other.id))
        self.assertFalse(await posts.delete_post(self.author, uuid4()))
        self.assertTrue(await posts.delete_post(self.author, own.id))
        self.assertFalse(await posts.delete_post(self.author, own.id))
        async with self.sessions() as session:
            self.assertIsNone(await session.get(Posts, own.id))
            self.assertIsNone(await session.get(Likes, own_like_id))
            self.assertIsNotNone(await session.get(Posts, other.id))
            self.assertIsNotNone(await session.get(Likes, other_like_id))
