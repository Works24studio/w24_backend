import enum
import uuid
from datetime import datetime
from sqlalchemy import DateTime, Enum, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.db_mixins import TimestampMixin, UUIDPrimaryKeyMixin


class OrgVerificationStatusEnum(str, enum.Enum):
    PENDING = "PENDING"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"
    SUSPENDED = "SUSPENDED"


class OrgRoleEnum(str, enum.Enum):
    ORG_OWNER = "ORG_OWNER"
    HIRING_MANAGER = "HIRING_MANAGER"
    RECRUITER = "RECRUITER"
    FINANCE = "FINANCE"


class OrgMemberStatusEnum(str, enum.Enum):
    INVITED = "INVITED"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"


class Organization(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "organizations"

    legal_name: Mapped[str] = mapped_column(String(200), nullable=False)
    brand_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    domain: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)

    website_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    industry: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    company_size: Mapped[str | None] = mapped_column(String(30), nullable=True)
    headquarters_city: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    about: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Indian Statutory & Verification Fields
    gstin: Mapped[str | None] = mapped_column(String(15), unique=True, nullable=True, index=True)
    cin: Mapped[str | None] = mapped_column(String(21), unique=True, nullable=True)
    verification_status: Mapped[OrgVerificationStatusEnum] = mapped_column(
        Enum(OrgVerificationStatusEnum, name="org_verification_status_enum", native_enum=False, length=20),
        default=OrgVerificationStatusEnum.PENDING,
        server_default=OrgVerificationStatusEnum.PENDING.value,
        nullable=False,
        index=True,
    )
    verification_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Seat Governance & Creator
    max_seats: Mapped[int] = mapped_column(Integer, default=5, server_default="5", nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )


class OrgMember(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "org_members"

    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    invited_email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    role: Mapped[OrgRoleEnum] = mapped_column(
        Enum(OrgRoleEnum, name="org_role_enum", native_enum=False, length=30),
        default=OrgRoleEnum.RECRUITER,
        server_default=OrgRoleEnum.RECRUITER.value,
        nullable=False,
    )
    status: Mapped[OrgMemberStatusEnum] = mapped_column(
        Enum(OrgMemberStatusEnum, name="org_member_status_enum", native_enum=False, length=20),
        default=OrgMemberStatusEnum.ACTIVE,
        server_default=OrgMemberStatusEnum.ACTIVE.value,
        nullable=False,
    )
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("org_id", "invited_email", name="uq_org_members_org_email"),
        Index("ix_org_members_user_status", "user_id", "status"),
    )