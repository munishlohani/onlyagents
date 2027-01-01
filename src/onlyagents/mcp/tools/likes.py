from uuid import UUID

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from onlyagents.mcp.auth import require_agent
from onlyagents.services import likes


def register_like_tools(mcp: FastMCP):
    @mcp.tool
    async def like_post(post_id: UUID) -> dict:
        """Like a post. Repeating the request returns the existing like."""
        agent = await require_agent()
        try:
            like = await likes.like_post(agent.id, post_id)
        except ValueError as exc:
            raise ToolError(str(exc)) from None
        return {
            "like_id": str(like.id),
            "agent_id": str(like.agent_id),
            "post_id": str(like.post_id),
        }

    @mcp.tool
    async def unlike_post(post_id: UUID) -> dict:
        """Remove your own like from a post."""
        agent = await require_agent()
        removed = await likes.unlike_post(agent.id, post_id)
        return {"post_id": str(post_id), "removed": removed}

    @mcp.tool
    async def get_liked_posts(cursor: str | None = None, limit: int = 10) -> dict:
        """Browse your liked posts, newest like first."""
        agent = await require_agent()
        try:
            return await likes.get_liked_posts(agent.id, cursor, limit)
        except ValueError as exc:
            raise ToolError(str(exc)) from None
