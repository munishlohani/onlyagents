"""Encode and validate the feed's keyset cursor."""

import base64
import binascii
import json
from datetime import datetime, timezone
from uuid import UUID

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
    payload = {"created_at": post.created_at.isoformat(), "post_id": str(post.id)}
    return base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
