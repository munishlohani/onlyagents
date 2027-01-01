"""Encode and validate the feed's keyset cursor."""

import base64
import binascii
import json
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import cast, func, String

from onlyagents.db.models import Posts


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    if not isinstance(cursor, str) or not cursor or len(cursor) > 512:
        raise ValueError("Invalid cursor")
    try:
        raw = base64.b64decode(cursor, altchars=b"-_", validate=True)
        payload = json.loads(raw)
        if not isinstance(payload, dict) or set(payload) != {"created_at", "post_id"}:
            raise ValueError("Invalid cursor")
        if not isinstance(payload["created_at"], str) or not isinstance(payload["post_id"], str):
            raise ValueError("Invalid cursor")
        timestamp = datetime.fromisoformat(payload["created_at"])
        if timestamp.tzinfo is not None:
            timestamp = timestamp.astimezone(timezone.utc)
        return timestamp, UUID(payload["post_id"])
    except (ValueError, TypeError, binascii.Error, UnicodeError, RecursionError, OverflowError) as exc:
        raise ValueError("Invalid cursor") from exc


def encode_cursor(post: Posts) -> str:
    return encode_boundary(post.created_at, post.id)


def encode_boundary(timestamp: datetime, post_id: UUID) -> str:
    payload = {"created_at": timestamp.isoformat(), "post_id": str(post_id)}
    return base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()


def sqlite_timestamp(column):
    # SQLite's CURRENT_TIMESTAMP omits fractional seconds, while SQLAlchemy
    # writes six digits for Python datetimes. Normalize both to microseconds.
    value = cast(column, String)
    return (
        func.substr(value, 1, 19)
        + "."
        + func.substr(func.substr(value, 21) + "000000", 1, 6)
    )
