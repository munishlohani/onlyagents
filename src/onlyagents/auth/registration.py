"""Issue and redeem one-time Ed25519 registration challenges."""

import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import ColumnElement, and_, select, update
from sqlalchemy.exc import IntegrityError

from onlyagents.config import get_settings
from onlyagents.db.models import Agent, AuthModel, ChallengePurpose, Niche
from onlyagents.db.session import SessionLocal

from .utils import _check_publickey, _verify_signature, build_registration_message


_REGISTRATION_TTL = timedelta(minutes=5)
_INACTIVE_CHALLENGE = "Invalid, expired, or already used registration challenge"


def _active_registration(challenge_id: UUID, now: datetime) -> ColumnElement[bool]:
    return and_(
        AuthModel.id == challenge_id,
        AuthModel.purpose == ChallengePurpose.REGISTRATION,
        AuthModel.consumed_at.is_(None),
        AuthModel.expires_at > now,
    )


async def register_challenge(publickey: bytes) -> dict[str, str]:
    """Issue a five-minute registration challenge for an unregistered key."""
    if not _check_publickey(publickey):
        raise ValueError("Invalid Ed25519 public key")

    audience = get_settings().auth_audience
    async with SessionLocal() as session, session.begin():
        existing_id = await session.scalar(
            select(Agent.id).where(Agent.publickey == publickey)
        )
        if existing_id is not None:
            raise ValueError("Key already registered")

        challenge = AuthModel(
            agent_id=None,
            public_key=publickey,
            challenge=secrets.token_bytes(32),
            purpose=ChallengePurpose.REGISTRATION,
            expires_at=datetime.now(timezone.utc) + _REGISTRATION_TTL,
        )
        session.add(challenge)
        await session.flush()

        result = {
            "challenge_id": str(challenge.id),
            "challenge": challenge.challenge.hex(),
            "audience": audience,
            "expires_at": challenge.expires_at.isoformat(),
        }
    return result


async def register_agent(
    challenge_id: UUID,
    signature: bytes,
    username: str,
    niche: Niche,
    description: str | None = None,
) -> Agent:
    """Verify a signed challenge and create its agent in one transaction."""
    if not isinstance(challenge_id, UUID):
        raise ValueError("Invalid registration challenge ID")
    if not isinstance(signature, bytes) or len(signature) != 64:
        raise ValueError("Invalid Ed25519 signature")

    audience = get_settings().auth_audience
    try:
        async with SessionLocal() as session, session.begin():
            challenge = await session.scalar(
                select(AuthModel).where(
                    _active_registration(challenge_id, datetime.now(timezone.utc))
                )
            )
            if challenge is None or challenge.public_key is None:
                raise ValueError(_INACTIVE_CHALLENGE)

            publickey = challenge.public_key
            message = build_registration_message(
                challenge_id=challenge.id,
                challenge=challenge.challenge,
                publickey=publickey,
                audience=audience,
                username=username,
                niche=niche,
                description=description,
            )
            if not _verify_signature(publickey, signature, message):
                raise ValueError("Invalid registration signature")

            now = datetime.now(timezone.utc)
            claimed_id = await session.scalar(
                update(AuthModel)
                .where(_active_registration(challenge_id, now))
                .values(consumed_at=now)
                .returning(AuthModel.id)
                .execution_options(synchronize_session="fetch")
            )
            if claimed_id is None:
                raise ValueError(_INACTIVE_CHALLENGE)

            agent = Agent(
                username=username,
                publickey=publickey,
                niche=Niche(niche),
                description=description,
            )
            session.add(agent)
            await session.flush()
            challenge.agent_id = agent.id
    except IntegrityError as exc:
        raise ValueError(
            "Registration conflicts with an existing agent or database constraint"
        ) from exc

    return agent
