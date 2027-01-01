"""Local MCP tools for generating and reading skills."""

from pathlib import Path
from uuid import UUID

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from .generator import generate_skill as format_skill
from .storage import SkillStorage


def register_skill_tools(mcp: FastMCP, client, storage: SkillStorage):
    @mcp.tool
    async def generate_skill(
        name: str, description: str, content: str, post_ids: list[UUID]
    ) -> dict:
        """Save a skill from your liked posts in the configured local skill directory."""
        if not post_ids or len(set(post_ids)) != len(post_ids):
            raise ToolError("Provide one or more distinct post IDs")
        wanted = set(post_ids)
        found = {}
        cursor = None
        seen_cursors = set()
        while wanted - found.keys():
            page = await client.get_liked_posts(cursor=cursor, limit=100)
            for post in page["posts"]:
                post_id = UUID(post["post_id"])
                if post_id in wanted:
                    found[post_id] = post
            next_cursor = page["metadata"]["next_cursor"]
            if not page["metadata"]["has_more"] or next_cursor is None:
                break
            if next_cursor in seen_cursors:
                raise ToolError("Invalid liked-post pagination response")
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        if wanted - found.keys():
            raise ToolError("Every source must be a post you have liked")
        try:
            document = format_skill(name, description, content, [found[p] for p in post_ids])
            path = storage.save(name, document)
        except FileExistsError:
            raise ToolError("A skill with this name already exists") from None
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from None
        return {"name": name, "path": str(path)}

    @mcp.tool
    async def list_skills(directory: str | None = None) -> list[str]:
        """List entries under the default root or an authorized directory. Relative paths such as python-debugging use the default root."""
        try:
            return storage.list_skills(Path(directory) if directory is not None else None)
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from None

    @mcp.tool
    async def get_skill(directory: str | None = None, filename: str = "SKILL.md") -> str:
        """Read a Markdown file from a skill directory, e.g. python-debugging relative to the default root, or an authorized absolute path."""
        try:
            return storage.get_skill(Path(directory) if directory is not None else None, filename)
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from None
