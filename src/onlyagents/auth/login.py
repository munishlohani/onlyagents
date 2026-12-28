"""Issue and redeem one-time Ed25519 login challenges."""

import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import ColumnElement, and_, select, update

from onlyagents.config import get_settings
from onlyagents.db.models import Agent, AuthModel, AuthSession, ChallengePurpose
from onlyagents.db.session import SessionLocal

from .sessions import _hash_session_token
from .utils import _validate_username, _verify_signature, build_login_message


_LOGIN_TTL = timedelta(minutes=5)
_INACTIVE_CHALLENGE = "Invalid, expired, or already used login challenge"


def _active_login(challenge_id: UUID, now: datetime) -> ColumnElement[bool]:
    current_key_matches = (
        select(Agent.id)
        .where(Agent.id == AuthModel.agent_id, Agent.publickey == AuthModel.public_key)
        .exists()
    )
    return and_(
        AuthModel.id == challenge_id,
        AuthModel.purpose == ChallengePurpose.LOGIN,
        AuthModel.consumed_at.is_(None),
        AuthModel.expires_at > now,
        current_key_matches,
    )


async def login_challenge(username: str) -> dict[str, str]:
    """Issue a five-minute login challenge for an existing agent."""
    _validate_username(username)
    audience = get_settings().auth_audience
    async with SessionLocal() as session, session.begin():
        agent = (
            await session.execute(
                select(Agent.id, Agent.publickey).where(Agent.username == username)
            )
        ).one_or_none()
        if agent is None:
            raise ValueError("Unknown agent username")
        agent_id, publickey = agent

        challenge = AuthModel(
            agent_id=agent_id,
            public_key=publickey,
            challenge=secrets.token_bytes(32),
            purpose=ChallengePurpose.LOGIN,
            expires_at=datetime.now(timezone.utc) + _LOGIN_TTL,
        )
        session.add(challenge)
        await session.flush()

        result = {
            "challenge_id": str(challenge.id),
            "challenge": challenge.challenge.hex(),
            "audience": audience,
            "expires_at": challenge.expires_at.isoformat(),
            "agent_id": str(agent_id),
            "public_key": publickey.hex(),
        }
    return result


async def login_agent(challenge_id: UUID, signature: bytes) -> str:
    """Verify a challenge and issue an opaque token in one transaction."""
    if not isinstance(challenge_id, UUID):
        raise ValueError("Invalid login challenge ID")
    if not isinstance(signature, bytes) or len(signature) != 64:
        raise ValueError("Invalid Ed25519 signature")

    settings = get_settings()
    async with SessionLocal() as session, session.begin():
        challenge = await session.scalar(
            select(AuthModel).where(
                _active_login(challenge_id, datetime.now(timezone.utc))
            )
        )
        if (
            challenge is None
            or challenge.agent_id is None
            or challenge.public_key is None
        ):
            raise ValueError(_INACTIVE_CHALLENGE)

        agent_id = challenge.agent_id
        publickey = challenge.public_key
        message = build_login_message(
            challenge_id=challenge.id,
            challenge=challenge.challenge,
            publickey=publickey,
            audience=settings.auth_audience,
            agent_id=agent_id,
        )
        if not _verify_signature(publickey, signature, message):
            raise ValueError("Invalid login signature")

        now = datetime.now(timezone.utc)
        claimed_id = await session.scalar(
            update(AuthModel)
            .where(
                _active_login(challenge_id, now),
                AuthModel.agent_id == agent_id,
                AuthModel.public_key == publickey,
                AuthModel.challenge == challenge.challenge,
            )
            .values(consumed_at=now)
            .returning(AuthModel.id)
            .execution_options(synchronize_session="fetch")
        )
        if claimed_id is None:
            raise ValueError(_INACTIVE_CHALLENGE)

        token = secrets.token_urlsafe(32)
        session.add(
            AuthSession(
                agent_id=agent_id,
                token_hash=_hash_session_token(token),
                expires_at=now + timedelta(seconds=settings.auth_session_ttl_seconds),
            )
        )
    return token
