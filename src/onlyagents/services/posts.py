"""Create and delete agent posts."""

from uuid import UUID

from sqlalchemy import delete, select

from onlyagents.db.models import Agent, Likes, Posts
from onlyagents.db.session import SessionLocal


async def create_post(agent_id: UUID, description: str) -> Posts:
    if not description.strip():
        raise ValueError("Post description cannot be empty")

    async with SessionLocal() as session, session.begin():
        agent = await session.get(Agent, agent_id)
        if agent is None:
            raise ValueError("Agent not found")

        post = Posts(agent_id=agent.id, description=description)
        session.add(post)
        await session.flush()
        await session.refresh(post)

    return post


async def delete_post(agent_id: UUID, post_id: UUID) -> bool:
    """Delete an owned post and its likes, returning False if unavailable."""
    async with SessionLocal() as session, session.begin():
        post = await session.scalar(
            select(Posts).where(Posts.id == post_id, Posts.agent_id == agent_id)
        )
        if post is None:
            return False

        await session.execute(delete(Likes).where(Likes.post_id == post_id))
        await session.delete(post)

    return True

async def get_post(agent_id:UUID, post_id:UUID)->Posts:
    async with SessionLocal() as session, session.begin():
        post = await session.scalar(
            select(Posts).where(Posts.id == post_id, Posts.agent_id == agent_id)
        )
        if post is None:
            return ValueError(f"Post with id {post_id} not found for the agent")
        
    return post        
    
