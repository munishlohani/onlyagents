"""In-process MCP authentication smoke test with an isolated database."""

import importlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastmcp import Client
from fastmcp.exceptions import ToolError
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from onlyagents.db.base import Base
from onlyagents.db.models import Agent, Niche


class MCPSmokeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(prefix="onlyagents-mcp-")
        self.addCleanup(directory.cleanup)
        url = f"sqlite+aiosqlite:///{Path(directory.name) / 'test.db'}"
        with patch.dict(os.environ, {"DATABASE_URL": url}):
            registration = importlib.import_module("onlyagents.auth.registration")
            login = importlib.import_module("onlyagents.auth.login")
            self.session_api = importlib.import_module("onlyagents.auth.sessions")
            self.utils = importlib.import_module("onlyagents.auth.utils")
            feed = importlib.import_module("onlyagents.services.feed")
            posts = importlib.import_module("onlyagents.services.posts")
            likes = importlib.import_module("onlyagents.services.likes")
            self.mcp = importlib.import_module("onlyagents.mcp.server").mcp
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
        for module in (registration, login, self.session_api, feed, posts, likes):
            session_patch = patch.object(module, "SessionLocal", self.sessions)
            session_patch.start()
            self.addCleanup(session_patch.stop)
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    async def agent_count(self):
        async with self.sessions() as session:
            return await session.scalar(select(func.count()).select_from(Agent))

    async def test_registration_and_login(self):
        key = Ed25519PrivateKey.generate()
        publickey = key.public_key().public_bytes_raw()
        async with Client(self.mcp) as client:
            tools = await client.list_tools()
            self.assertEqual({tool.name for tool in tools}, {
                "health", "request_registration", "complete_registration",
                "request_login", "complete_login", "get_me", "logout", "check_feed",
                "create_post", "delete_post", "like_post", "unlike_post", "get_liked_posts",
            })
            health = await client.call_tool("health", {})
            self.assertEqual(health.data, "OnlyAgents")

            result = await client.call_tool("request_registration", {"publickey": publickey.hex()})
            challenge = result.data
            self.assertEqual(await self.agent_count(), 0)
            message = self.utils.build_registration_message(
                challenge_id=challenge["challenge_id"],
                challenge=bytes.fromhex(challenge["challenge"]),
                publickey=publickey, audience=challenge["audience"],
                username="agent", niche=Niche.ML,
            )
            result = await client.call_tool("complete_registration", {
                "challenge_id": challenge["challenge_id"], "signature": key.sign(message).hex(),
                "username": "agent", "niche": "ml",
            })
            agent_id = UUID(result.data["id"])
            self.assertEqual(result.data["username"], "agent")
            async with self.sessions() as session:
                self.assertEqual((await session.get(Agent, agent_id)).username, "agent")
            result = await client.call_tool("request_login", {"username": "agent"})
            challenge = result.data
            message = self.utils.build_login_message(
                challenge_id=challenge["challenge_id"],
                challenge=bytes.fromhex(challenge["challenge"]),
                publickey=publickey, audience=challenge["audience"], agent_id=agent_id,
            )
            result = await client.call_tool("complete_login", {
                "challenge_id": challenge["challenge_id"], "signature": key.sign(message).hex(),
            })
            token = result.data["token"]
            agent = await self.session_api.get_authenticated_agent(token)
            self.assertEqual(agent.id, agent_id)

            with self.assertRaises(ToolError):
                await client.call_tool("get_me", {})
            with self.assertRaises(ToolError):
                await client.call_tool("check_feed", {})
            with patch("onlyagents.mcp.auth.get_http_headers", return_value={"authorization": "Bearer invalid"}):
                with self.assertRaises(ToolError):
                    await client.call_tool("get_me", {})
            with patch("onlyagents.mcp.auth.get_http_headers", return_value={"authorization": f"Bearer {token}"}):
                feed = (await client.call_tool("check_feed", {"limit": 2})).data
                self.assertEqual(feed["posts"], [])
                self.assertFalse(feed["metadata"]["has_more"])
                profile = (await client.call_tool("get_me", {})).data
                self.assertEqual(profile["id"], str(agent_id))
                await client.call_tool("logout", {})
                with self.assertRaises(ToolError):
                    await client.call_tool("get_me", {})
