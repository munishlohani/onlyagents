from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from onlyagents.db.models import Agent, Likes, Posts
from onlyagents.db.session import SessionLocal
from onlyagents.services.utils import decode_cursor, encode_boundary, sqlite_timestamp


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


async def get_liked_posts(
    agent_id: UUID, cursor: str | None = None, limit: int = 10
) -> dict:
    """Browse the caller's likes, newest like first."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Limit must be an integer between 1 and 100")
    boundary = decode_cursor(cursor) if cursor is not None else None
    async with SessionLocal() as session:
        sqlite = session.get_bind().dialect.name == "sqlite"
        timestamp_key = sqlite_timestamp(Likes.created_at) if sqlite else Likes.created_at
        statement = (
            select(Posts, Likes.created_at)
            .join(Likes, Likes.post_id == Posts.id)
            .where(Likes.agent_id == agent_id)
        )
        if boundary is not None:
            timestamp, post_id = boundary
            if sqlite:
                if timestamp.tzinfo is not None:
                    timestamp = timestamp.astimezone(timezone.utc).replace(tzinfo=None)
                timestamp = timestamp.isoformat(sep=" ", timespec="microseconds")
            statement = statement.where(
                or_(
                    timestamp_key < timestamp,
                    and_(timestamp_key == timestamp, Likes.post_id < post_id),
                )
            )
        rows = (await session.execute(
            statement.order_by(timestamp_key.desc(), Likes.post_id.desc()).limit(limit + 1)
        )).all()

    has_more = len(rows) > limit
    rows = rows[:limit]
    return {
        "metadata": {
            "has_more": has_more,
            "next_cursor": encode_boundary(rows[-1][1], rows[-1][0].id) if has_more else None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
        "posts": [
            {"agent_id": str(post.agent_id), "post_id": str(post.id),
             "description": post.description}
            for post, _ in rows
        ],
    }
