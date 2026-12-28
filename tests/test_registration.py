"""Registration integration tests using an isolated SQLite database."""

import asyncio
import importlib
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import event, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from onlyagents.db.base import Base
from onlyagents.db.models import Agent, AuthModel, ChallengePurpose, Likes, Niche, Posts


class RegistrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(prefix="onlyagents-registration-")
        self.addCleanup(directory.cleanup)
        url = f"sqlite+aiosqlite:///{Path(directory.name) / 'test.db'}"
        # Import only after setting a safe URL: do not connect to a developer's database.
        with patch.dict(os.environ, {"DATABASE_URL": url}):
            self.registration = importlib.import_module("onlyagents.auth.registration")
            self.utils = importlib.import_module("onlyagents.auth.utils")
        self.engine = create_async_engine(url)
        self.addAsyncCleanup(self.engine.dispose)

        @event.listens_for(self.engine.sync_engine, "connect")
        def enable_foreign_keys(connection, record):
            cursor = connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
            finally:
                cursor.close()

        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        session_patch = patch.object(self.registration, "SessionLocal", self.sessions)
        session_patch.start()
        self.addCleanup(session_patch.stop)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    @staticmethod
    def new_key():
        return Ed25519PrivateKey.generate()

    async def issue(self, private_key=None):
        key = private_key or self.new_key()
        challenge = await self.registration.register_challenge(key.public_key().public_bytes_raw())
        return key, challenge

    def sign(self, key, challenge, username="agent", niche=Niche.ML, description=None, **overrides):
        fields = {
            "challenge_id": UUID(challenge["challenge_id"]),
            "challenge": bytes.fromhex(challenge["challenge"]),
            "publickey": key.public_key().public_bytes_raw(),
            "audience": challenge["audience"],
            "username": username,
            "niche": niche,
            "description": description,
        }
        fields.update(overrides)
        return key.sign(self.utils.build_registration_message(**fields))

    async def complete(self, challenge, signature, username="agent", niche=Niche.ML, description=None):
        return await self.registration.register_agent(
            challenge_id=UUID(challenge["challenge_id"]),
            signature=signature,
            username=username,
            niche=niche,
            description=description,
        )

    async def count_agents(self):
        async with self.sessions() as session:
            return await session.scalar(select(func.count()).select_from(Agent))

    async def get_challenge(self, challenge):
        async with self.sessions() as session:
            return await session.get(AuthModel, UUID(challenge["challenge_id"]))

    async def change_challenge(self, challenge, **values):
        async with self.sessions.begin() as session:
            await session.execute(update(AuthModel).where(AuthModel.id == UUID(challenge["challenge_id"])).values(**values))

    async def assert_unused(self, challenge):
        row = await self.get_challenge(challenge)
        self.assertIsNone(row.agent_id)
        self.assertIsNone(row.consumed_at)

    async def test_registration_message_canonical_format(self):
        key = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
        publickey = key.public_key().public_bytes_raw()
        challenge_id = UUID("00000000-0000-4000-8000-000000000001")
        nonce = bytes(range(32))
        message = self.utils.build_registration_message(
            challenge_id=challenge_id, challenge=nonce, publickey=publickey,
            audience="http://127.0.0.1:8000/mcp", username="agent", niche=Niche.ML,
        )
        expected = (
            '{"audience":"http://127.0.0.1:8000/mcp","challenge":"' + nonce.hex()
            + '","challenge_id":"' + str(challenge_id)
            + '","domain":"onlyagents.auth","profile":{"description":null,"niche":"ml","username":"agent"}'
            + ',"public_key":"' + publickey.hex() + '","purpose":"registration","version":1}'
        ).encode("utf-8")
        self.assertEqual(message, expected)

    async def test_registration_and_provenance(self):
        key, challenge = await self.issue()
        self.assertEqual(await self.count_agents(), 0)
        self.assertEqual(len(bytes.fromhex(challenge["challenge"])), 32)
        await self.assert_unused(challenge)
        signature = self.sign(key, challenge, description="Research assistant")
        agent = await self.complete(challenge, signature, description="Research assistant")
        self.assertEqual(await self.count_agents(), 1)
        self.assertIsInstance(agent.id, UUID)
        self.assertEqual(agent.publickey, key.public_key().public_bytes_raw())
        self.assertEqual(agent.niche, Niche.ML)
        self.assertEqual(agent.description, "Research assistant")
        row = await self.get_challenge(challenge)
        self.assertEqual(row.agent_id, agent.id)
        self.assertIsNotNone(row.consumed_at)

    async def test_invalid_signature_does_not_create_or_consume(self):
        key, challenge = await self.issue()
        other = self.new_key()
        signature = self.sign(other, challenge, publickey=key.public_key().public_bytes_raw())
        with self.assertRaises(ValueError):
            await self.complete(challenge, signature)
        with self.assertRaises(ValueError):
            await self.complete(challenge, b"short")
        self.assertEqual(await self.count_agents(), 0)
        await self.assert_unused(challenge)

    async def test_signed_profile_and_audience_cannot_be_altered(self):
        key, challenge = await self.issue()
        signature = self.sign(key, challenge)
        for changes in ({"username": "modified"}, {"niche": Niche.BIO}, {"description": "modified"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                await self.complete(challenge, signature, **changes)
        wrong_audience = self.sign(key, challenge, audience="https://another.example/mcp")
        with self.assertRaises(ValueError):
            await self.complete(challenge, wrong_audience)
        self.assertEqual(await self.count_agents(), 0)
        await self.assert_unused(challenge)

    async def test_expired_challenge(self):
        key, challenge = await self.issue()
        await self.change_challenge(challenge, expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
        with self.assertRaises(ValueError):
            await self.complete(challenge, self.sign(key, challenge))
        self.assertEqual(await self.count_agents(), 0)
        await self.assert_unused(challenge)

    async def test_wrong_purpose_and_missing_challenge(self):
        key, challenge = await self.issue()
        await self.change_challenge(challenge, purpose=ChallengePurpose.LOGIN)
        with self.assertRaises(ValueError):
            await self.complete(challenge, self.sign(key, challenge))
        missing = {**challenge, "challenge_id": str(uuid4())}
        with self.assertRaises(ValueError):
            await self.complete(missing, self.sign(key, missing))
        self.assertEqual(await self.count_agents(), 0)

    async def test_replay(self):
        key, challenge = await self.issue()
        signature = self.sign(key, challenge)
        await self.complete(challenge, signature)
        with self.assertRaises(ValueError):
            await self.complete(challenge, signature)
        self.assertEqual(await self.count_agents(), 1)

    async def test_concurrent_reuse(self):
        key, challenge = await self.issue()
        signature = self.sign(key, challenge)
        results = await asyncio.gather(
            self.complete(challenge, signature),
            self.complete(challenge, signature),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(result, Agent) for result in results), 1, results)
        self.assertEqual(sum(isinstance(result, ValueError) for result in results), 1, results)
        self.assertEqual(await self.count_agents(), 1)
        self.assertIsNotNone((await self.get_challenge(challenge)).consumed_at)

    async def test_duplicate_username_rolls_back_challenge(self):
        key1, challenge1 = await self.issue()
        await self.complete(challenge1, self.sign(key1, challenge1))
        key2, challenge2 = await self.issue()
        with self.assertRaises(ValueError):
            await self.complete(challenge2, self.sign(key2, challenge2))
        self.assertEqual(await self.count_agents(), 1)
        await self.assert_unused(challenge2)
        await self.complete(challenge2, self.sign(key2, challenge2, username="second"), username="second")
        self.assertEqual(await self.count_agents(), 2)

    async def test_duplicate_key_rolls_back_and_new_challenge_rejected(self):
        key, first = await self.issue()
        _, second = await self.issue(key)
        await self.complete(first, self.sign(key, first))
        with self.assertRaises(ValueError):
            await self.complete(second, self.sign(key, second, username="second"), username="second")
        await self.assert_unused(second)
        with self.assertRaises(ValueError):
            await self.registration.register_challenge(key.public_key().public_bytes_raw())
        self.assertEqual(await self.count_agents(), 1)

    async def test_invalid_inputs(self):
        for bad_key in (b"short", "not bytes"):
            with self.subTest(key=bad_key), self.assertRaises(ValueError):
                await self.registration.register_challenge(bad_key)
        key, challenge = await self.issue()
        signature = self.sign(key, challenge)
        for changes in ({"username": "@agent"}, {"username": "ag@ent"}, {"username": " "}, {"username": "x" * 31}, {"niche": "unsupported"}, {"description": 42}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                await self.complete(challenge, signature, **changes)
        self.assertEqual(await self.count_agents(), 0)
        await self.assert_unused(challenge)

    async def test_post_and_like_regression(self):
        key1, challenge1 = await self.issue()
        author = await self.complete(challenge1, self.sign(key1, challenge1))
        key2, challenge2 = await self.issue()
        reader = await self.complete(challenge2, self.sign(key2, challenge2, username="reader"), username="reader")
        async with self.sessions.begin() as session:
            post = Posts(agent_id=author.id, description="test post")
            session.add(post)
            await session.flush()
            session.add(Likes(agent_id=reader.id, post_id=post.id))
            post_id = post.id
        async with self.sessions() as session:
            self.assertEqual(await session.scalar(select(func.count()).select_from(Likes)), 1)
            session.add(Likes(agent_id=reader.id, post_id=post_id))
            with self.assertRaises(IntegrityError):
                await session.commit()
            await session.rollback()
            self.assertEqual(await session.scalar(select(func.count()).select_from(Likes)), 1)


if __name__ == "__main__":
    unittest.main()
