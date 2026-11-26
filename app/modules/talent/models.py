import enum
import uuid
from datetime import datetime
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.db_mixins import TimestampMixin


class ResumeLinkStatusEnum(str, enum.Enum):
    UNCHECKED = "UNCHECKED"
    ACCESSIBLE = "ACCESSIBLE"
    RESTRICTED_403 = "RESTRICTED_403"


class KYCStatusEnum(str, enum.Enum):
    UNVERIFIED = "UNVERIFIED"
    PENDING = "PENDING"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"


class TalentProfile(TimestampMixin, Base):
    __tablename__ = "talent_profiles"

    # Strict 1:1 Primary + Foreign Key with users.id
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )

    # Core Identity & Discovery
    headline: Mapped[str | None] = mapped_column(String(180), nullable=True)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_city: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    preferred_locations: Mapped[list[str]] = mapped_column(
        ARRAY(String(100)), default=list, server_default="{}", nullable=False
    )
    skills: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    total_exp_months: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False, index=True
    )

    # Google Drive Resume Link & External Portfolios (Zero File Storage)
    resume_drive_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    resume_link_status: Mapped[ResumeLinkStatusEnum] = mapped_column(
        Enum(ResumeLinkStatusEnum, name="resume_link_status_enum", native_enum=False, length=20),
        default=ResumeLinkStatusEnum.UNCHECKED,
        server_default=ResumeLinkStatusEnum.UNCHECKED.value,
        nullable=False,
    )
    portfolio_links: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )

    # Structured Career History (JSONB)
    experience_json: Mapped[list[dict]] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    education_json: Mapped[list[dict]] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    projects_json: Mapped[list[dict]] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )

    # Job Seeker Mode & Privacy Shield
    is_open_to_jobs: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False, index=True
    )
    current_ctc_inr: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    expected_ctc_inr: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    notice_period_days: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    blocked_employer_domains: Mapped[list[str]] = mapped_column(
        ARRAY(String(120)), default=list, server_default="{}", nullable=False
    )

    # Freelancer Mode & Payout KYC
    is_freelancer_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False, index=True
    )
    hourly_rate_inr: Mapped[int | None] = mapped_column(Integer, nullable=True)
    weekly_availability_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kyc_status: Mapped[KYCStatusEnum] = mapped_column(
        Enum(KYCStatusEnum, name="kyc_status_enum", native_enum=False, length=20),
        default=KYCStatusEnum.UNVERIFIED,
        server_default=KYCStatusEnum.UNVERIFIED.value,
        nullable=False,
    )
    pan_masked: Mapped[str | None] = mapped_column(String(10), nullable=True)
    upi_id: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Completeness & Freshness Ranking Signals
    profile_completion_pct: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    last_active_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )

    __table_args__ = (
        Index("ix_talent_profiles_skills_gin", "skills", postgresql_using="gin"),
        Index(
            "ix_talent_profiles_active_jobs",
            "is_open_to_jobs",
            "notice_period_days",
            "last_active_at",
        ),
    )