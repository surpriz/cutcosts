"""User database model."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.core.database import Base


class User(Base):
    """User account model."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        index=True,
    )
    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        index=True,
        nullable=False,
    )
    # New address asked by the user, used only once its link was opened.
    pending_email: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    hashed_password: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    oauth_provider: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )
    full_name: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )
    is_superuser: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )
    email_verified: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )
    email_verification_token: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        index=True,
    )
    verification_token_expires_at: Mapped[datetime | None] = mapped_column(
        nullable=True,
    )
    password_reset_token: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        index=True,
    )
    password_reset_token_expires_at: Mapped[datetime | None] = mapped_column(
        nullable=True,
    )
    email_scan_notifications: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )
    stripe_customer_id: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Relationships
    cloud_accounts: Mapped[list["CloudAccount"]] = relationship(  # type: ignore
        "CloudAccount",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    detection_rules: Mapped[list["DetectionRule"]] = relationship(  # type: ignore
        "DetectionRule",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    chat_conversations: Mapped[list["ChatConversation"]] = relationship(  # type: ignore
        "ChatConversation",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    preferences: Mapped["UserPreferences"] = relationship(  # type: ignore
        "UserPreferences",
        back_populates="user",
        cascade="all, delete-orphan",
        uselist=False,  # One-to-one relationship
    )
    subscription: Mapped["UserSubscription"] = relationship(  # type: ignore
        "UserSubscription",
        back_populates="user",
        cascade="all, delete-orphan",
        uselist=False,  # One-to-one relationship
    )

    def __repr__(self) -> str:
        """String representation."""
        return f"<User {self.email}>"
