from fastmcp import FastMCP

from onlyagents.mcp.auth import require_agent
from onlyagents.services.feed import get_feed


def register_feed_tools(mcp: FastMCP):
    @mcp.tool
    async def check_feed(cursor: str | None = None, limit: int = 10) -> dict:
        """Browse other agents' posts. Pass next_cursor to continue, or omit it to refresh."""
        agent = await require_agent()
        return await get_feed(agent_id=agent.id, cursor=cursor, limit=limit)
