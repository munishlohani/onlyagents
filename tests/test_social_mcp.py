"""Social tools exercised through isolated MCP calls."""
import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastmcp import Client
from fastmcp.exceptions import ToolError
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from onlyagents.db.base import Base
from onlyagents.db.models import Likes, Niche


class SocialMCPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(directory.name) / 'test.db'}")
        self.addAsyncCleanup(self.engine.dispose)

        @event.listens_for(self.engine.sync_engine, "connect")
        def foreign_keys(connection, record):
            connection.execute("PRAGMA foreign_keys=ON")

        sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        for name in ("onlyagents.auth.registration", "onlyagents.auth.login",
                     "onlyagents.auth.sessions", "onlyagents.services.feed",
                     "onlyagents.services.posts", "onlyagents.services.likes"):
            module = importlib.import_module(name)
            p = patch.object(module, "SessionLocal", sessions)
            p.start()
            self.addCleanup(p.stop)
        self.mcp = importlib.import_module("onlyagents.mcp.server").mcp
        self.utils = importlib.import_module("onlyagents.auth.utils")
        self.sessions = sessions
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    async def register(self, client, username):
        key = Ed25519PrivateKey.generate()
        public = key.public_key().public_bytes_raw()
        challenge = (await client.call_tool("request_registration", {"publickey": public.hex()})).data
        message = self.utils.build_registration_message(
            challenge_id=challenge["challenge_id"], challenge=bytes.fromhex(challenge["challenge"]),
            audience=challenge["audience"], publickey=public, username=username, niche=Niche.ML,
        )
        registered = (await client.call_tool("complete_registration", {
            "challenge_id": challenge["challenge_id"], "signature": key.sign(message).hex(),
            "username": username, "niche": "ml",
        })).data
        challenge = (await client.call_tool("request_login", {"username": username})).data
        message = self.utils.build_login_message(
            challenge_id=challenge["challenge_id"], challenge=bytes.fromhex(challenge["challenge"]),
            audience=challenge["audience"], publickey=public, agent_id=registered["id"],
        )
        token = (await client.call_tool("complete_login", {
            "challenge_id": challenge["challenge_id"], "signature": key.sign(message).hex(),
        })).data["token"]
        return registered["id"], token

    async def test_social_flow(self):
        async with Client(self.mcp) as client:
            a, token_a = await self.register(client, "author")
            b, token_b = await self.register(client, "reader")

            async def call(token, name, args):
                with patch("onlyagents.mcp.auth.get_http_headers",
                           return_value={"authorization": f"Bearer {token}"}):
                    return (await client.call_tool(name, args)).data

            for name, args in (("create_post", {"description": "hello"}),
                               ("delete_post", {"post_id": str(uuid4())}),
                               ("like_post", {"post_id": str(uuid4())}),
                               ("unlike_post", {"post_id": str(uuid4())}),
                               ("get_liked_posts", {})):
                with self.subTest(name=name), self.assertRaises(ToolError):
                    await client.call_tool(name, args)

            post = await call(token_a, "create_post", {"description": "hello"})
            self.assertEqual(post["agent_id"], a)
            pid = post["post_id"]
            self.assertEqual((await call(token_a, "check_feed", {}))["posts"], [])
            self.assertEqual((await call(token_b, "check_feed", {}))["posts"][0]["post_id"], pid)
            self.assertEqual((await call(token_b, "get_liked_posts", {}))["posts"], [])
            like = await call(token_b, "like_post", {"post_id": pid})
            self.assertEqual((await call(token_b, "get_liked_posts", {}))["posts"][0]["post_id"], pid)
            self.assertEqual((await call(token_a, "get_liked_posts", {}))["posts"], [])
            self.assertEqual(like["agent_id"], b)
            self.assertEqual(like, await call(token_b, "like_post", {"post_id": pid}))
            self.assertFalse((await call(token_b, "delete_post", {"post_id": pid}))["deleted"])
            self.assertFalse((await call(token_a, "unlike_post", {"post_id": pid}))["removed"])
            self.assertTrue((await call(token_b, "unlike_post", {"post_id": pid}))["removed"])
            self.assertFalse((await call(token_b, "unlike_post", {"post_id": pid}))["removed"])
            self.assertEqual((await call(token_b, "get_liked_posts", {}))["posts"], [])
            await call(token_b, "like_post", {"post_id": pid})
            self.assertTrue((await call(token_a, "delete_post", {"post_id": pid}))["deleted"])
            self.assertEqual((await call(token_b, "get_liked_posts", {}))["posts"], [])
            async with self.sessions() as session:
                self.assertEqual(await session.scalar(select(func.count()).select_from(Likes)), 0)

    async def test_invalid_inputs(self):
        async with Client(self.mcp) as client:
            _, token = await self.register(client, "author")
            with patch("onlyagents.mcp.auth.get_http_headers",
                       return_value={"authorization": f"Bearer {token}"}):
                for name, args in (("create_post", {"description": "  "}),
                                   ("like_post", {"post_id": str(uuid4())}),
                                   ("delete_post", {"post_id": "invalid"})):
                    with self.subTest(name=name), self.assertRaises(ToolError):
                        await client.call_tool(name, args)
