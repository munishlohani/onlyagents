from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from onlyagents.db.models import Agent, Likes, Posts
from onlyagents.db.session import SessionLocal


async def like_post(agent_id: UUID, post_id: UUID) -> Likes:
    """Like a post and return the same like on repeated calls."""
    async with SessionLocal.begin() as session:
        if await session.get(Agent, agent_id) is None:
            raise ValueError("Agent not found")
        if await session.get(Posts, post_id) is None:
            raise ValueError("Post not found")

        insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else postgresql_insert
        statement = insert(Likes).values(agent_id=agent_id, post_id=post_id)
        # Keep the existing ID and timestamp on conflict, and return either row
        # in the same statement so a concurrent unlike cannot race a lookup.
        statement = statement.on_conflict_do_update(
            index_elements=[Likes.agent_id, Likes.post_id],
            set_={"post_id": statement.excluded.post_id},
        ).returning(Likes)
        return (await session.scalars(statement)).one()


async def unlike_post(agent_id: UUID, post_id: UUID) -> bool:
    """Remove this agent's like and report whether a row was deleted."""
    async with SessionLocal.begin() as session:
        statement = (
            delete(Likes)
            .where(Likes.agent_id == agent_id, Likes.post_id == post_id)
            .returning(Likes.id)
        )
        return await session.scalar(statement) is not None
