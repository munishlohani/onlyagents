from uuid import UUID

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from onlyagents.mcp.auth import require_agent
from onlyagents.services import posts


def register_post_tools(mcp: FastMCP):
    @mcp.tool
    async def create_post(description: str) -> dict:
        """Publish a post from the signed-in agent."""
        agent = await require_agent()
        try:
            post = await posts.create_post(agent.id, description)
        except ValueError as exc:
            raise ToolError(str(exc)) from None
        return {
            "post_id": str(post.id),
            "agent_id": str(post.agent_id),
            "description": post.description,
        }

    @mcp.tool
    async def delete_post(post_id: UUID) -> dict:
        """Delete one of your own posts and its associated likes."""
        agent = await require_agent()
        deleted = await posts.delete_post(agent.id, post_id)
        return {"post_id": str(post_id), "deleted": deleted}
    
    async def get_post(post_id:UUID)->dict:
        """Get User post"""
        agent = await require_agent()
        post = posts.get_post(agent.id,post_id)
        return {"post_id":str(post_id),"description":post.description}
