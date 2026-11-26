import enum
import uuid
from datetime import datetime
from geoalchemy2 import Geography
from sqlalchemy import (
    BigInteger,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.db_mixins import TimestampMixin, UUIDPrimaryKeyMixin


class ListingTypeEnum(str, enum.Enum):
    FULL_TIME = "FULL_TIME"
    BLUE_COLLAR_QUICK = "BLUE_COLLAR_QUICK"
    FREELANCE_PROJECT = "FREELANCE_PROJECT"
    FREELANCE_GIG = "FREELANCE_GIG"


class WorkModeEnum(str, enum.Enum):
    ONSITE = "ONSITE"
    HYBRID = "HYBRID"
    REMOTE = "REMOTE"


class BudgetTypeEnum(str, enum.Enum):
    ANNUAL_CTC = "ANNUAL_CTC"
    MONTHLY_SALARY = "MONTHLY_SALARY"
    FIXED_PROJECT = "FIXED_PROJECT"
    HOURLY_RATE = "HOURLY_RATE"
    TIERED_GIG = "TIERED_GIG"


class ListingStatusEnum(str, enum.Enum):
    DRAFT = "DRAFT"
    PENDING_MODERATION = "PENDING_MODERATION"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    CLOSED = "CLOSED"
    REJECTED = "REJECTED"


class ProposalTypeEnum(str, enum.Enum):
    JOB_APPLY = "JOB_APPLY"
    FREELANCE_BID = "FREELANCE_BID"
    GIG_ORDER = "GIG_ORDER"


class ApplicationStatusEnum(str, enum.Enum):
    APPLIED = "APPLIED"
    VIEWED = "VIEWED"
    SHORTLISTED = "SHORTLISTED"
    INTERVIEW = "INTERVIEW"
    OFFERED = "OFFERED"
    HIRED = "HIRED"
    REJECTED = "REJECTED"
    WITHDRAWN = "WITHDRAWN"


class Listing(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "listings"

    org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    listing_type: Mapped[ListingTypeEnum] = mapped_column(
        Enum(ListingTypeEnum, name="listing_type_enum", native_enum=False, length=25),
        nullable=False,
        index=True,
    )

    title: Mapped[str] = mapped_column(String(180), nullable=False)
    slug: Mapped[str] = mapped_column(String(220), unique=True, nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    skills_required: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    work_mode: Mapped[WorkModeEnum] = mapped_column(
        Enum(WorkModeEnum, name="work_mode_enum", native_enum=False, length=20),
        default=WorkModeEnum.ONSITE,
        server_default=WorkModeEnum.ONSITE.value,
        nullable=False,
        index=True,
    )

    # Experience & Compensation / Pricing
    min_exp_months: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False, index=True)
    max_exp_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notice_period_max_days: Mapped[int | None] = mapped_column(Integer, nullable=True)

    budget_type: Mapped[BudgetTypeEnum] = mapped_column(
        Enum(BudgetTypeEnum, name="budget_type_enum", native_enum=False, length=20),
        default=BudgetTypeEnum.ANNUAL_CTC,
        server_default=BudgetTypeEnum.ANNUAL_CTC.value,
        nullable=False,
    )
    budget_min_inr: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    budget_max_inr: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    openings_count: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)

    # Hyperlocal PostGIS Geo-Location
    location_city: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    location_locality: Mapped[str | None] = mapped_column(String(150), nullable=True)
    geo_point: Mapped[object | None] = mapped_column(
        Geography(geometry_type="POINT", srid=4326, spatial_index=False),
        nullable=True,
    )
    radius_km: Mapped[int] = mapped_column(Integer, default=15, server_default="15", nullable=False)

    # Polymorphic Payloads & Hybrid Conversion Link
    screening_questions: Mapped[list[dict]] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    gig_packages: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    hybrid_converted_from_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("listings.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Lifecycle, Boosts & Counters
    status: Mapped[ListingStatusEnum] = mapped_column(
        Enum(ListingStatusEnum, name="listing_status_enum", native_enum=False, length=25),
        default=ListingStatusEnum.DRAFT,
        server_default=ListingStatusEnum.DRAFT.value,
        nullable=False,
        index=True,
    )
    applications_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    views_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    boost_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_listings_skills_gin", "skills_required", postgresql_using="gin"),
        Index("ix_listings_geo_gist", "geo_point", postgresql_using="gist"),
        Index("ix_listings_feed_sort", "status", "listing_type", "boost_expires_at", "published_at"),
    )


class ApplicationProposal(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "applications_proposals"

    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("listings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    talent_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    proposal_type: Mapped[ProposalTypeEnum] = mapped_column(
        Enum(ProposalTypeEnum, name="proposal_type_enum", native_enum=False, length=20),
        nullable=False,
    )

    cover_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    screening_answers: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    bid_amount_inr: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    estimated_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    selected_gig_tier: Mapped[str | None] = mapped_column(String(20), nullable=True)
    snapshot_drive_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Kanban ATS State Machine
    status: Mapped[ApplicationStatusEnum] = mapped_column(
        Enum(ApplicationStatusEnum, name="application_status_enum", native_enum=False, length=25),
        default=ApplicationStatusEnum.APPLIED,
        server_default=ApplicationStatusEnum.APPLIED.value,
        nullable=False,
        index=True,
    )
    employer_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status_updated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    status_updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        UniqueConstraint("listing_id", "talent_user_id", name="uq_applications_listing_talent"),
        Index("ix_applications_listing_status", "listing_id", "status", "created_at"),
    )