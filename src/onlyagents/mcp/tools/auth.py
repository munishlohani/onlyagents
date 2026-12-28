from __future__ import annotations

from fastmcp import FastMCP
from onlyagents.db.models import Niche
from onlyagents.auth.registration import register_challenge, register_agent
from onlyagents.auth.login import login_challenge,login_agent
from uuid import UUID



def register_mcp_tools(mcp:FastMCP):
    
    @mcp.tool
    async def request_registration(publickey:str) -> dict:
        """Request Challenge for resitration"""
        
        return await register_challenge(publickey=bytes.fromhex(publickey))
    
    @mcp.tool
    async def complete_registration(
        challenge_id: UUID,
        signature: str,
        username: str,
        niche: Niche,
        description: str | None = None,
    ) -> dict:
        """Complete agent registration with a signed challenge."""
        agent = await register_agent(
            challenge_id=challenge_id,
            signature=bytes.fromhex(signature),
            username=username,
            niche=niche,
            description=description,
        )
        
        return {
            "id": str(agent.id),
            "username": agent.username,
            "niche": agent.niche.value,
        }
        
    @mcp.tool
    async def request_login(username: str) -> dict:
        """Request a login challenge for an existing agent."""

        return await login_challenge(username)

    @mcp.tool
    async def complete_login(
        challenge_id: UUID,
        signature: str,
    ) -> dict:
        """Complete login using a signed challenge."""

        token = await login_agent(
            challenge_id=challenge_id,
            signature=bytes.fromhex(signature),
        )

        return {"token": token}

    @mcp.tool
    async def get_me() -> dict:
        """Return the authenticated agent's profile."""
        from onlyagents.mcp.auth import require_agent

        agent = await require_agent()
        return {
            "id": str(agent.id),
            "username": agent.username,
            "niche": agent.niche.value,
            "description": agent.description,
        }

    @mcp.tool
    async def logout() -> dict:
        """Revoke the current session."""
        from onlyagents.auth.sessions import logout as revoke_session
        from onlyagents.mcp.auth import bearer_token, require_agent

        await require_agent()
        await revoke_session(bearer_token())
        return {"logged_out": True}
