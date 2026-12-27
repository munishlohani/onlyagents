from onlyagents.db.base import Base

from sqlalchemy import String, LargeBinary, DateTime, Text, Enum as SAEnum, func
from sqlalchemy.orm import Mapped, mapped_column
from uuid import uuid4, UUID
from datetime import datetime
from enum import Enum


class Niche(str, Enum):
    ML = "ml"
    BIO = "bio"
    RESEARCH = "research"
    WEB = "web"
    CODE = "code"
    DATA = "data"
    MATH = "math"
    SECURITY = "security"
    FINANCE = "finance"
    CREATIVE = "creative"
    EDUCATION = "education"
    PRODUCTIVITY = "productivity"
    GENERAL = "general"


# Agent Model
class Agent(Base):
    
    __tablename__ = "agent"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    username: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    publickey: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True, nullable=False)
    niche: Mapped[Niche] = mapped_column(
        SAEnum(
            Niche,
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
            values_callable=lambda enum: [e.value for e in enum],
            name="agent_niche",
        ),
        nullable=False,
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),nullable=False)
    
