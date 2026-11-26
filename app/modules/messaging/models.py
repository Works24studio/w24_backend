import enum
import uuid
from datetime import datetime
from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.db_mixins import TimestampMixin, UUIDPrimaryKeyMixin


class ThreadStatusEnum(str, enum.Enum):
    OPEN = "OPEN"
    ARCHIVED = "ARCHIVED"
    BLOCKED = "BLOCKED"


class MessageTypeEnum(str, enum.Enum):
    TEXT = "TEXT"
    DRIVE_ATTACHMENT = "DRIVE_ATTACHMENT"
    INTERVIEW_INVITE = "INTERVIEW_INVITE"
    SYSTEM_EVENT = "SYSTEM_EVENT"


class NotificationCategoryEnum(str, enum.Enum):
    MESSAGE = "MESSAGE"
    ATS_UPDATE = "ATS_UPDATE"
    NEW_APPLICANT = "NEW_APPLICANT"
    ORG_VERIFY = "ORG_VERIFY"
    SYSTEM = "SYSTEM"


class ConversationThread(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "conversation_threads"

    org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    employer_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    talent_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    listing_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("listings.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    application_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("applications_proposals.id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
    )

    subject: Mapped[str] = mapped_column(String(180), nullable=False)
    status: Mapped[ThreadStatusEnum] = mapped_column(
        Enum(ThreadStatusEnum, name="thread_status_enum", native_enum=False, length=20),
        default=ThreadStatusEnum.OPEN,
        server_default=ThreadStatusEnum.OPEN.value,
        nullable=False,
        index=True,
    )
    last_message_preview: Mapped[str | None] = mapped_column(String(240), nullable=True)
    last_message_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )
    employer_unread_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    talent_unread_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)

    __table_args__ = (
        Index("ix_threads_employer_recent", "employer_user_id", "last_message_at"),
        Index("ix_threads_talent_recent", "talent_user_id", "last_message_at"),
    )


class Message(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "messages"

    thread_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversation_threads.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sender_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    message_type: Mapped[MessageTypeEnum] = mapped_column(
        Enum(MessageTypeEnum, name="message_type_enum", native_enum=False, length=25),
        default=MessageTypeEnum.TEXT,
        server_default=MessageTypeEnum.TEXT.value,
        nullable=False,
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)

    is_read: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )

    __table_args__ = (
        Index("ix_messages_thread_created", "thread_id", "created_at"),
    )


class Notification(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "notifications"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    category: Mapped[NotificationCategoryEnum] = mapped_column(
        Enum(NotificationCategoryEnum, name="notification_category_enum", native_enum=False, length=30),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body: Mapped[str] = mapped_column(String(400), nullable=False)
    action_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )

    __table_args__ = (
        Index("ix_notifications_user_unread", "user_id", "is_read", "created_at"),
    )