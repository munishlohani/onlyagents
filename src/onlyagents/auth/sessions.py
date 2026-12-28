"""Validate and revoke opaque agent session tokens."""

import re
from datetime import datetime, timezone
from hashlib import sha256

from sqlalchemy import select, update

from onlyagents.db.models import Agent, AuthSession
from onlyagents.db.session import SessionLocal


# Encoding 32 random bytes as unpadded URL-safe base64 produces 43 characters.
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
_INVALID_SESSION = "Invalid or expired session token"


def _hash_session_token(token: str) -> bytes:
    if not isinstance(token, str) or not _TOKEN_PATTERN.fullmatch(token):
        raise ValueError(_INVALID_SESSION)
    return sha256(token.encode("ascii")).digest()


async def get_authenticated_agent(token: str) -> Agent:
    """Return the agent associated with an active session token."""
    token_hash = _hash_session_token(token)
    async with SessionLocal() as session:
        agent = await session.scalar(
            select(Agent)
            .join(AuthSession, AuthSession.agent_id == Agent.id)
            .where(
                AuthSession.token_hash == token_hash,
                AuthSession.expires_at > datetime.now(timezone.utc),
                AuthSession.revoked_at.is_(None),
            )
        )
    if agent is None:
        raise ValueError(_INVALID_SESSION)
    return agent


async def logout(token: str) -> None:
    """Revoke a session identified by a correctly formatted token."""
    token_hash = _hash_session_token(token)
    async with SessionLocal() as session, session.begin():
        await session.execute(
            update(AuthSession)
            .where(
                AuthSession.token_hash == token_hash,
                AuthSession.revoked_at.is_(None),
            )
            .values(revoked_at=datetime.now(timezone.utc))
        )
