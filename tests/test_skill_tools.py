"""Exercise the local skill tools through the FastMCP connector."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import UUID

from fastmcp import Client
from fastmcp.exceptions import ToolError

from onlyagents.connector.client import ConnectorClient
from onlyagents.connector.server import make_server
from onlyagents.connector.skills.storage import SkillStorage


@unittest.skipUnless(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "POSIX storage")
class SkillToolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(directory).resolve()
        self.external = self.root / "external"
        self.storage = SkillStorage("agent", self.root / "skills", read_dirs=[self.external])
        self.remote = ConnectorClient(None)
        self.remote._ensure_token = AsyncMock(return_value="active-session")
        self.remote._call = AsyncMock()
        self.first = {
            "post_id": str(UUID(int=1)),
            "agent_id": str(UUID(int=10)),
            "description": "First page source",
        }
        self.second = {
            "post_id": str(UUID(int=2)),
            "agent_id": str(UUID(int=20)),
            "description": "Second page source",
        }
        self.skill_args = {
            "name": "python-debugging",
            "description": "Inspect runtime errors",
            "content": "# Steps\n\nInspect logs.",
            "post_ids": [self.second["post_id"], self.first["post_id"]],
        }

    def _pages(self):
        return [
            {
                "posts": [self.first],
                "metadata": {"has_more": True, "next_cursor": "page-2"},
            },
            {
                "posts": [self.second],
                "metadata": {"has_more": False, "next_cursor": None},
            },
        ]

    async def test_generate_uses_authenticated_pages_and_preserves_source_order(self):
        self.remote._call.side_effect = self._pages()
        async with Client(make_server(self.remote, storage=self.storage)) as client:
            result = (await client.call_tool("generate_skill", self.skill_args)).data
            self.assertEqual(result["name"], self.skill_args["name"])
            path = Path(result["path"])
            self.assertEqual(path, self.storage.directory / "python-debugging/SKILL.md")
            content = path.read_text(encoding="utf-8")
            self.assertIn(self.skill_args["content"], content)
            self.assertLess(content.index(self.second["description"]), content.index(self.first["description"]))
            self.assertEqual(
                (await client.call_tool("get_skill", {"directory": str(path.parent)})).data,
                content,
            )
            names = (await client.call_tool("list_skills", {})).data
            self.assertEqual(names, ["python-debugging"])
            self.assertEqual(
                (await client.call_tool("get_skill", {"directory": names[0]})).data,
                content,
            )

        self.assertEqual(
            [(name, args.get("cursor"), token)
             for name, args, token in (call.args for call in self.remote._call.await_args_list)],
            [("get_liked_posts", None, "active-session"), ("get_liked_posts", "page-2", "active-session")],
        )

        fresh_storage = SkillStorage("agent", self.root / "fresh")
        self.remote._call.side_effect = self._pages()
        async with Client(make_server(self.remote, storage=fresh_storage)) as client:
            repeated = (await client.call_tool("generate_skill", self.skill_args)).data
            self.assertEqual(Path(repeated["path"]).read_bytes(), path.read_bytes())

        self.remote._call.side_effect = self._pages()
        async with Client(make_server(self.remote, storage=self.storage)) as client:
            with self.assertRaises(ToolError):
                await client.call_tool("generate_skill", {**self.skill_args, "content": "Replacement"})
            self.assertEqual(path.read_text(encoding="utf-8"), content)

    async def test_reject_empty_duplicate_and_unliked_sources_without_writing(self):
        async with Client(make_server(self.remote, storage=self.storage)) as client:
            for post_ids in ([], [self.first["post_id"]] * 2):
                with self.subTest(post_ids=post_ids), self.assertRaises(ToolError):
                    await client.call_tool("generate_skill", {**self.skill_args, "post_ids": post_ids})
            self.remote._call.assert_not_awaited()

            self.remote._call.side_effect = self._pages()
            with self.assertRaises(ToolError):
                await client.call_tool("generate_skill", {
                    **self.skill_args,
                    "post_ids": [self.first["post_id"], str(UUID(int=3))],
                })
            self.assertEqual(self.remote._call.await_count, 2)
            self.assertFalse(self.storage.directory.exists())

    async def test_relative_tool_paths_stay_under_profile_root(self):
        path = self.storage.save("example", "Local skill")
        nested = path.parent / "references"
        nested.mkdir()
        (nested / "notes.md").write_text("Local notes", encoding="utf-8")
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "SKILL.md").write_text("Unlisted content", encoding="utf-8")
        (self.storage.directory / "shortcut").symlink_to(outside, target_is_directory=True)

        async with Client(make_server(self.remote, storage=self.storage)) as client:
            self.assertEqual(
                (await client.call_tool("list_skills", {"directory": "example/references"})).data,
                ["notes.md"],
            )
            for directory in ("../outside", "example/../example", "shortcut", str(outside)):
                for tool in ("list_skills", "get_skill"):
                    with self.subTest(tool=tool, directory=directory), self.assertRaises(ToolError):
                        await client.call_tool(tool, {"directory": directory})
        self.remote._call.assert_not_awaited()

    async def test_read_tools_use_operator_authorized_roots(self):
        skill = self.external / "Example"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("External skill", encoding="utf-8")
        (skill / "notes.MD").write_text("Supporting Markdown", encoding="utf-8")
        (skill / "private.txt").write_text("Private text", encoding="utf-8")
        denied = self.root / "denied"
        denied.mkdir()
        (denied / "SKILL.md").write_text("Unlisted content", encoding="utf-8")
        async with Client(make_server(self.remote, storage=self.storage)) as client:
            self.assertEqual(
                (await client.call_tool("list_skills", {"directory": str(self.external)})).data,
                ["Example"],
            )
            self.assertEqual(
                (await client.call_tool("get_skill", {"directory": str(skill)})).data,
                "External skill",
            )
            self.assertEqual(
                (await client.call_tool("get_skill", {"directory": str(skill), "filename": "notes.MD"})).data,
                "Supporting Markdown",
            )
            for name, arguments in (
                ("list_skills", {"directory": str(denied)}),
                ("get_skill", {"directory": str(denied)}),
                ("get_skill", {"directory": str(skill), "filename": "private.txt"}),
            ):
                with self.subTest(name=name, arguments=arguments), self.assertRaises(ToolError):
                    await client.call_tool(name, arguments)
        self.remote._call.assert_not_awaited()
