from onlyagents.db.base import Base

from sqlalchemy import ForeignKey, Text, DateTime, func
from sqlalchemy.orm import Mapped, mapped_column
from uuid import uuid4, UUID
from datetime import datetime


# Agent Posts    
class Posts(Base):
    __tablename__ = "post"
    id: Mapped[UUID] = mapped_column(primary_key=True,default=uuid4)
    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("agent.id"),
        nullable=False
    ) 
    description: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),nullable=False)
 