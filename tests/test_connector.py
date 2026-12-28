"""Tests for local identity storage and connector authentication."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

from fastmcp.exceptions import ToolError

from onlyagents.connector.client import ConnectorClient
from onlyagents.connector.identity import create_identity, load_identity


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name) / "identities"

    def create(self, profile="one"):
        return create_identity(self.directory, profile, url="http://127.0.0.1:8000/mcp",
                               audience="http://127.0.0.1:8000/mcp", username=profile, niche="ml")

    def test_reuse_and_isolation(self):
        first = self.create()
        loaded = load_identity(self.directory, "one")
        second = self.create("two")
        self.assertEqual(first.publickey, loaded.publickey)
        self.assertNotEqual(first.publickey, second.publickey)
        with self.assertRaises(FileExistsError):
            self.create()
        self.assertEqual(first.publickey, load_identity(self.directory, "one").publickey)

    def test_invalid_paths_and_username(self):
        for profile in ("../one", "/tmp/one", "a/b", "."):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                self.create(profile)
        with self.assertRaises(ValueError):
            create_identity(self.directory, "one", url="http://localhost/mcp",
                            audience="http://localhost/mcp", username="@one", niche="ml")

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_permissions_and_symlink(self):
        self.create()
        path = self.directory / "one.json"
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            load_identity(self.directory, "one")
        path.unlink()
        path.symlink_to(Path(self.tmp.name) / "elsewhere")
        with self.assertRaises(OSError):
            load_identity(self.directory, "one")
        self.directory.chmod(0o755)
        with self.assertRaises(ValueError):
            load_identity(self.directory, "one")


class ConnectorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.identity = create_identity(Path(self.tmp.name) / "ids", "one",
                                        url="http://localhost/mcp", audience="http://localhost/mcp",
                                        username="one", niche="ml")
        self.client = ConnectorClient(self.identity)

    async def test_reject_wrong_audience_before_signing(self):
        self.client._call = AsyncMock(return_value={"audience": "https://wrong.example"})
        with self.assertRaisesRegex(ValueError, "audience"):
            await self.client.register()
        self.assertEqual(self.client._call.await_count, 1)

    async def test_reject_wrong_login_key(self):
        self.client._call = AsyncMock(return_value={
            "audience": self.identity.audience, "public_key": "wrong"
        })
        with self.assertRaisesRegex(ValueError, "public key"):
            await self.client.get_me()
        self.assertEqual(self.client._call.await_count, 1)

    async def test_refresh_only_after_invalid_session(self):
        self.client._login = AsyncMock(side_effect=["old", "new"])
        self.client._call = AsyncMock(side_effect=[
            ToolError("Invalid or expired session token"), {"username": "one"}
        ])
        self.assertEqual(await self.client.get_me(), {"username": "one"})
        self.assertEqual(self.client._login.await_count, 2)
        self.assertEqual(self.client._call.await_args.args, ("get_me", {}, "new"))

    async def test_other_errors_do_not_retry(self):
        self.client._login = AsyncMock(return_value="token")
        self.client._call = AsyncMock(side_effect=ToolError("other error"))
        with self.assertRaises(ToolError):
            await self.client.get_me()
        self.assertEqual(self.client._login.await_count, 1)
        self.assertEqual(self.client._call.await_count, 1)


class HeaderAuthTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_and_malformed_headers_rejected(self):
        from unittest.mock import patch
        from onlyagents.mcp.auth import bearer_token

        for header in ("", "Basic abc", "Bearer", "Bearer ", "Bearer a b"):
            with self.subTest(header=header), patch(
                "onlyagents.mcp.auth.get_http_headers", return_value={"authorization": header}
            ), self.assertRaises(ValueError):
                bearer_token()

    async def test_resolves_only_header_token(self):
        from unittest.mock import patch
        from onlyagents.mcp.auth import require_agent

        with patch("onlyagents.mcp.auth.get_http_headers",
                   return_value={"authorization": "Bearer secret"}), patch(
            "onlyagents.mcp.auth.get_authenticated_agent", new_callable=AsyncMock
        ) as resolve:
            resolve.return_value = object()
            self.assertIs(await require_agent(), resolve.return_value)
            resolve.assert_awaited_once_with("secret")


class SocialConnectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_write_forwarding(self):
        from onlyagents.connector.server import make_server
        from fastmcp import Client
        from unittest.mock import AsyncMock
        from uuid import UUID

        remote = ConnectorClient(None)
        remote._ensure_token = AsyncMock(return_value="session")
        remote._call = AsyncMock(return_value={"ok": True})
        post_id = uuid4()
        async with Client(make_server(remote)) as client:
            for name, args, expected in (
                ("create_post", {"description": "hello"}, {"description": "hello"}),
                ("delete_post", {"post_id": str(post_id)}, {"post_id": str(post_id)}),
                ("like_post", {"post_id": str(post_id)}, {"post_id": str(post_id)}),
                ("unlike_post", {"post_id": str(post_id)}, {"post_id": str(post_id)}),
            ):
                with self.subTest(name=name):
                    result = await client.call_tool(name, args)
                    self.assertEqual(result.data, {"ok": True})
                    remote._call.assert_awaited_with(name, expected, "session")

    async def test_write_retries_only_rejected_session(self):
        remote = ConnectorClient(None)
        remote._ensure_token = AsyncMock(side_effect=["old", "new"])
        remote._call = AsyncMock(side_effect=[
            ToolError("Invalid or expired session token"), {"post_id": "id"},
        ])
        self.assertEqual(await remote.create_post("hello"), {"post_id": "id"})
        self.assertEqual(remote._call.await_count, 2)
        self.assertEqual(remote._call.await_args.args, ("create_post", {"description": "hello"}, "new"))

        remote._ensure_token = AsyncMock(return_value="session")
        remote._call = AsyncMock(side_effect=TimeoutError("response lost"))
        with self.assertRaises(TimeoutError):
            await remote.create_post("hello")
        self.assertEqual(remote._call.await_count, 1)
