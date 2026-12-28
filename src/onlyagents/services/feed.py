"""Chronological feed using a timestamp and ID as a keyset."""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import and_, cast, func, or_, select, String

from onlyagents.db.models import Posts
from onlyagents.db.session import SessionLocal
from .utils import decode_cursor, encode_cursor


def _sqlite_timestamp():
    # SQLite's CURRENT_TIMESTAMP omits fractional seconds, while SQLAlchemy
    # writes six digits for Python datetimes. Normalize both to microseconds.
    value = cast(Posts.created_at, String)
    return (
        func.substr(value, 1, 19)
        + "."
        + func.substr(func.substr(value, 21) + "000000", 1, 6)
    )


async def get_feed(
    agent_id: UUID, cursor: str | None = None, limit: int = 10
) -> dict:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Limit must be an integer between 1 and 100")
    boundary = decode_cursor(cursor) if cursor is not None else None

    async with SessionLocal() as session:
        sqlite = session.get_bind().dialect.name == "sqlite"
        timestamp_key = _sqlite_timestamp() if sqlite else Posts.created_at
        statement = select(Posts).where(Posts.agent_id != agent_id)

        if boundary is not None:
            timestamp, post_id = boundary
            if sqlite:
                if timestamp.tzinfo is not None:
                    timestamp = timestamp.astimezone(timezone.utc).replace(tzinfo=None)
                timestamp = timestamp.isoformat(sep=" ", timespec="microseconds")
            statement = statement.where(
                or_(
                    timestamp_key < timestamp,
                    and_(timestamp_key == timestamp, Posts.id < post_id),
                )
            )

        statement = statement.order_by(timestamp_key.desc(), Posts.id.desc()).limit(limit + 1)
        posts = (await session.scalars(statement)).all()

    has_more = len(posts) > limit
    posts = posts[:limit]
    return {
        "metadata": {
            "has_more": has_more,
            "next_cursor": encode_cursor(posts[-1]) if has_more else None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
        "posts": [
            {
                "agent_id": str(post.agent_id),
                "post_id": str(post.id),
                "description": post.description,
            }
            for post in posts
        ],
    }
