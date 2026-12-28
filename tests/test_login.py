"""Login and session integration tests against an isolated SQLite database."""

import asyncio
import hashlib
import importlib
import os
import secrets
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import event, func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from onlyagents.db.base import Base
from onlyagents.db.models import Agent, AuthModel, AuthSession, Niche


class LoginTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(prefix="onlyagents-login-")
        self.addCleanup(directory.cleanup)
        url = f"sqlite+aiosqlite:///{Path(directory.name) / 'test.db'}"
        with patch.dict(os.environ, {"DATABASE_URL": url}):
            self.registration = importlib.import_module("onlyagents.auth.registration")
            self.login = importlib.import_module("onlyagents.auth.login")
            self.session_api = importlib.import_module("onlyagents.auth.sessions")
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
        for module in (self.registration, self.login, self.session_api):
            session_patch = patch.object(module, "SessionLocal", self.sessions)
            session_patch.start()
            self.addCleanup(session_patch.stop)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.key = Ed25519PrivateKey.generate()
        publickey = self.key.public_key().public_bytes_raw()
        self.registration_challenge = await self.registration.register_challenge(publickey)
        data = self.registration_challenge
        message = self.utils.build_registration_message(
            challenge_id=data["challenge_id"], challenge=bytes.fromhex(data["challenge"]),
            publickey=publickey, audience=data["audience"], username="agent", niche=Niche.ML,
        )
        self.agent = await self.registration.register_agent(
            UUID(data["challenge_id"]), self.key.sign(message), "agent", Niche.ML,
        )

    async def issue(self):
        return await self.login.login_challenge("agent")

    def sign(self, issued, key=None, **overrides):
        fields = {
            "challenge_id": issued["challenge_id"],
            "challenge": bytes.fromhex(issued["challenge"]),
            "publickey": self.key.public_key().public_bytes_raw(),
            "audience": issued["audience"],
            "agent_id": self.agent.id,
        }
        fields.update(overrides)
        return (key or self.key).sign(self.utils.build_login_message(**fields))

    async def redeem(self, challenge, signature=None):
        if signature is None:
            signature = self.sign(challenge)
        return await self.login.login_agent(UUID(challenge["challenge_id"]), signature)

    async def session_count(self):
        async with self.sessions() as session:
            return await session.scalar(select(func.count()).select_from(AuthSession))

    async def challenge_row(self, challenge):
        async with self.sessions() as session:
            return await session.get(AuthModel, UUID(challenge["challenge_id"]))

    async def change_challenge(self, challenge, **changes):
        async with self.sessions.begin() as session:
            await session.execute(update(AuthModel).where(AuthModel.id == UUID(challenge["challenge_id"])).values(**changes))

    async def test_successful_login_and_token_hash(self):
        challenge = await self.issue()
        self.assertEqual(await self.session_count(), 0)
        self.assertEqual(challenge["agent_id"], str(self.agent.id))
        self.assertEqual(bytes.fromhex(challenge["public_key"]), self.agent.publickey)
        self.assertIsNone((await self.challenge_row(challenge)).consumed_at)
        token = await self.redeem(challenge)
        self.assertIsInstance(token, str)
        self.assertEqual((await self.session_api.get_authenticated_agent(token)).id, self.agent.id)
        async with self.sessions() as session:
            stored = await session.scalar(select(AuthSession))
            self.assertEqual(stored.agent_id, self.agent.id)
            self.assertEqual(stored.token_hash, hashlib.sha256(token.encode("ascii")).digest())
            self.assertIsNone(stored.revoked_at)
            self.assertGreater(stored.expires_at, stored.created_at)
            self.assertEqual(await session.scalar(select(func.count()).select_from(Agent)), 1)
        self.assertIsNotNone((await self.challenge_row(challenge)).consumed_at)

    async def test_login_message_canonical_format(self):
        challenge_id = UUID("00000000-0000-4000-8000-000000000001")
        agent_id = UUID("00000000-0000-4000-8000-000000000002")
        nonce = bytes(range(32))
        key = Ed25519PrivateKey.from_private_bytes(nonce).public_key().public_bytes_raw()
        message = self.utils.build_login_message(
            challenge_id=challenge_id, challenge=nonce, publickey=key,
            audience="http://127.0.0.1:8000/mcp", agent_id=agent_id,
        )
        expected = (
            '{"agent_id":"' + str(agent_id) + '","audience":"http://127.0.0.1:8000/mcp","challenge":"'
            + nonce.hex() + '","challenge_id":"' + str(challenge_id)
            + '","domain":"onlyagents.auth","public_key":"' + key.hex()
            + '","purpose":"login","version":1}'
        ).encode("utf-8")
        self.assertEqual(message, expected)

    async def test_invalid_signature_and_altered_identity_or_audience(self):
        challenge = await self.issue()
        bad_signatures = [
            self.sign(challenge, key=Ed25519PrivateKey.generate()),
            self.sign(challenge, agent_id=uuid4()),
            self.sign(challenge, audience="https://different.example/mcp"),
            self.sign(challenge, challenge=secrets.token_bytes(32)),
            b"invalid",
        ]
        for signature in bad_signatures:
            with self.assertRaises(ValueError):
                await self.redeem(challenge, signature)
        self.assertIsNone((await self.challenge_row(challenge)).consumed_at)
        self.assertEqual(await self.session_count(), 0)
        token = await self.redeem(challenge)
        self.assertEqual((await self.session_api.get_authenticated_agent(token)).id, self.agent.id)

    async def test_expired_login_challenge(self):
        challenge = await self.issue()
        await self.change_challenge(challenge, expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
        with self.assertRaises(ValueError):
            await self.redeem(challenge)
        self.assertEqual(await self.session_count(), 0)
        self.assertIsNone((await self.challenge_row(challenge)).consumed_at)

    async def test_wrong_purpose_and_unknown_challenge(self):
        key = Ed25519PrivateKey.generate()
        pending = await self.registration.register_challenge(key.public_key().public_bytes_raw())
        signature = self.sign(pending)
        with self.assertRaises(ValueError):
            await self.redeem(pending, signature)
        unknown = {**pending, "challenge_id": str(uuid4())}
        with self.assertRaises(ValueError):
            await self.redeem(unknown, self.sign(unknown))
        login_challenge = await self.issue()
        registration_message = self.utils.build_registration_message(
            challenge_id=login_challenge["challenge_id"], challenge=bytes.fromhex(login_challenge["challenge"]),
            publickey=self.agent.publickey, audience=login_challenge["audience"], username="other", niche=Niche.ML,
        )
        with self.assertRaises(ValueError):
            await self.registration.register_agent(
                UUID(login_challenge["challenge_id"]), self.key.sign(registration_message), "other", Niche.ML,
            )
        self.assertEqual(await self.session_count(), 0)

    async def test_replay(self):
        challenge = await self.issue()
        await self.redeem(challenge)
        with self.assertRaises(ValueError):
            await self.redeem(challenge)
        self.assertEqual(await self.session_count(), 1)

    async def test_concurrent_redemption(self):
        challenge = await self.issue()
        signature = self.sign(challenge)
        results = await asyncio.gather(
            self.redeem(challenge, signature), self.redeem(challenge, signature), return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(result, str) for result in results), 1, results)
        self.assertEqual(sum(isinstance(result, ValueError) for result in results), 1, results)
        self.assertEqual(await self.session_count(), 1)

    async def test_key_changes_invalidate_pending_login(self):
        challenge = await self.issue()
        new_key = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
        async with self.sessions.begin() as session:
            await session.execute(update(Agent).where(Agent.id == self.agent.id).values(publickey=new_key))
        with self.assertRaises(ValueError):
            await self.redeem(challenge)
        self.assertEqual(await self.session_count(), 0)

    async def test_expired_session(self):
        token = await self.redeem(await self.issue())
        async with self.sessions.begin() as session:
            await session.execute(update(AuthSession).where(AuthSession.agent_id == self.agent.id).values(
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            ))
        with self.assertRaises(ValueError):
            await self.session_api.get_authenticated_agent(token)

    async def test_logout_and_independent_sessions(self):
        first = await self.redeem(await self.issue())
        second = await self.redeem(await self.issue())
        self.assertNotEqual(first, second)
        await self.session_api.logout(first)
        await self.session_api.logout(first)
        with self.assertRaises(ValueError):
            await self.session_api.get_authenticated_agent(first)
        self.assertEqual((await self.session_api.get_authenticated_agent(second)).id, self.agent.id)
        async with self.sessions() as session:
            row = await session.scalar(select(AuthSession).where(AuthSession.token_hash == hashlib.sha256(first.encode("ascii")).digest()))
            self.assertIsNotNone(row.revoked_at)

    async def test_unknown_account_and_invalid_tokens(self):
        for username in ("@agent", "ag@ent"):
            with self.subTest(username=username), self.assertRaisesRegex(ValueError, "Invalid username"):
                await self.login.login_challenge(username)
        for username in ("unknown", "", " ", "x" * 31):
            with self.subTest(username=username), self.assertRaises(ValueError):
                await self.login.login_challenge(username)
        for token in ("", "bad token", secrets.token_urlsafe(32), None):
            with self.subTest(token=token), self.assertRaises(ValueError):
                await self.session_api.get_authenticated_agent(token)
        with self.assertRaises(ValueError):
            await self.session_api.logout("bad token")
        self.assertEqual(await self.session_count(), 0)


if __name__ == "__main__":
    unittest.main()
