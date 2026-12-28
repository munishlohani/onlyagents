from onlyagents.db.base import Base
from sqlalchemy import LargeBinary, DateTime, ForeignKey, Index, func
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column
from uuid import uuid4, UUID
from datetime import datetime
from enum import Enum as PyEnum


class ChallengePurpose(str, PyEnum):
    REGISTRATION = "registration"
    LOGIN = "login"


class AuthModel(Base):
    __tablename__ = "authkey"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    agent_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("agent.id"), nullable=True, index=True
    )
    public_key: Mapped[bytes | None] = mapped_column(LargeBinary(32), nullable=True)
    challenge: Mapped[bytes] = mapped_column(LargeBinary(32))
    purpose: Mapped[ChallengePurpose] = mapped_column(
        SAEnum(
            ChallengePurpose,
            values_callable=lambda enum: [e.value for e in enum],
            name="challenge_purpose",
        )
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        Index("ix_authkey_challenge_agent_purpose", "agent_id", "purpose"),
    )


class AuthSession(Base):
    __tablename__ = "auth_session"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agent.id"), index=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
