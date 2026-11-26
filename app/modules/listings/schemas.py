from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.listings.models import (
    ApplicationStatusEnum,
    BudgetTypeEnum,
    ListingStatusEnum,
    ListingTypeEnum,
    ProposalTypeEnum,
    WorkModeEnum,
)


class ScreeningQuestionItem(BaseModel):
    id: str = Field(..., min_length=1, max_length=32)
    question: str = Field(..., min_length=3, max_length=300)
    required: bool = True


class GigPackageTier(BaseModel):
    title: str = Field(..., min_length=2, max_length=80)
    price_inr: int = Field(..., ge=100, le=10_000_000)
    delivery_days: int = Field(..., ge=1, le=180)
    revisions: int = Field(1, ge=0, le=50)
    features: list[str] = Field(default_factory=list, max_length=15)


class ListingCreateRequest(BaseModel):
    org_id: UUID | None = None
    listing_type: ListingTypeEnum
    title: str = Field(..., min_length=4, max_length=180)
    description: str = Field(..., min_length=20, max_length=10000)
    skills_required: list[str] = Field(default_factory=list, max_length=35)
    work_mode: WorkModeEnum = WorkModeEnum.ONSITE

    min_exp_months: int = Field(0, ge=0, le=600)
    max_exp_months: int | None = Field(None, ge=0, le=600)
    notice_period_max_days: int | None = Field(None, ge=0, le=365)

    budget_type: BudgetTypeEnum = BudgetTypeEnum.ANNUAL_CTC
    budget_min_inr: int | None = Field(None, ge=0, le=500_000_000)
    budget_max_inr: int | None = Field(None, ge=0, le=500_000_000)
    openings_count: int = Field(1, ge=1, le=500)

    location_city: str | None = Field(None, max_length=100)
    location_locality: str | None = Field(None, max_length=150)
    latitude: float | None = Field(None, ge=-90.0, le=90.0)
    longitude: float | None = Field(None, ge=-180.0, le=180.0)
    radius_km: int = Field(15, ge=1, le=200)

    screening_questions: list[ScreeningQuestionItem] = Field(default_factory=list, max_length=10)
    gig_packages: dict[Literal["BASIC", "STANDARD", "PREMIUM"], GigPackageTier] = Field(
        default_factory=dict
    )
    publish_immediately: bool = False

    @field_validator("skills_required")
    @classmethod
    def normalize_skills(cls, items: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for raw in items:
            s = raw.strip().lower()
            if s and s not in seen:
                seen.add(s)
                out.append(s[:50])
        return out

    @model_validator(mode="after")
    def validate_polymorphic_rules(self) -> "ListingCreateRequest":
        if self.listing_type == ListingTypeEnum.FREELANCE_GIG:
            if self.org_id is not None:
                raise ValueError("FREELANCE_GIG listings belong to individual freelancers, not an org_id.")
            if "BASIC" not in self.gig_packages:
                raise ValueError("FREELANCE_GIG requires at least a 'BASIC' package tier.")
            self.budget_type = BudgetTypeEnum.TIERED_GIG
            prices = [pkg.price_inr for pkg in self.gig_packages.values()]
            self.budget_min_inr = min(prices)
            self.budget_max_inr = max(prices)
        else:
            if self.org_id is None:
                raise ValueError(f"{self.listing_type.value} requires a valid org_id.")

        if (
            self.budget_min_inr is not None
            and self.budget_max_inr is not None
            and self.budget_min_inr > self.budget_max_inr
        ):
            raise ValueError("budget_min_inr cannot exceed budget_max_inr.")

        return self


class ListingUpdateRequest(BaseModel):
    title: str | None = Field(None, min_length=4, max_length=180)
    description: str | None = Field(None, min_length=20, max_length=10000)
    skills_required: list[str] | None = Field(None, max_length=35)
    work_mode: WorkModeEnum | None = None
    min_exp_months: int | None = Field(None, ge=0, le=600)
    max_exp_months: int | None = Field(None, ge=0, le=600)
    notice_period_max_days: int | None = Field(None, ge=0, le=365)
    budget_min_inr: int | None = Field(None, ge=0, le=500_000_000)
    budget_max_inr: int | None = Field(None, ge=0, le=500_000_000)
    openings_count: int | None = Field(None, ge=1, le=500)
    location_city: str | None = Field(None, max_length=100)
    location_locality: str | None = Field(None, max_length=150)
    status: Literal[
        ListingStatusEnum.DRAFT,
        ListingStatusEnum.ACTIVE,
        ListingStatusEnum.PAUSED,
        ListingStatusEnum.CLOSED,
    ] | None = None


class HybridConvertRequest(BaseModel):
    sprint_title: str | None = Field(None, min_length=4, max_length=180)
    budget_type: Literal[BudgetTypeEnum.FIXED_PROJECT, BudgetTypeEnum.HOURLY_RATE] = (
        BudgetTypeEnum.FIXED_PROJECT
    )
    budget_min_inr: int = Field(..., ge=500, le=50_000_000)
    budget_max_inr: int = Field(..., ge=500, le=50_000_000)
    publish_immediately: bool = True


class ListingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID | None
    created_by: UUID
    listing_type: ListingTypeEnum
    title: str
    slug: str
    description: str
    skills_required: list[str]
    work_mode: WorkModeEnum
    min_exp_months: int
    max_exp_months: int | None
    notice_period_max_days: int | None
    budget_type: BudgetTypeEnum
    budget_min_inr: int | None
    budget_max_inr: int | None
    openings_count: int
    location_city: str | None
    location_locality: str | None
    radius_km: int
    screening_questions: list[dict]
    gig_packages: dict
    hybrid_converted_from_id: UUID | None
    status: ListingStatusEnum
    applications_count: int
    views_count: int
    boost_expires_at: datetime | None
    published_at: datetime | None
    created_at: datetime
    distance_km: float | None = None
    has_applied: bool = False


class ApplyProposalRequest(BaseModel):
    cover_note: str | None = Field(None, max_length=3000)
    screening_answers: dict[str, str] = Field(default_factory=dict)
    bid_amount_inr: int | None = Field(None, ge=100, le=100_000_000)
    estimated_days: int | None = Field(None, ge=1, le=365)
    selected_gig_tier: Literal["BASIC", "STANDARD", "PREMIUM"] | None = None


class UpdateApplicationStageRequest(BaseModel):
    status: ApplicationStatusEnum
    employer_notes: str | None = Field(None, max_length=2000)


class ApplicationProposalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    listing_id: UUID
    talent_user_id: UUID
    proposal_type: ProposalTypeEnum
    cover_note: str | None
    screening_answers: dict
    bid_amount_inr: int | None
    estimated_days: int | None
    selected_gig_tier: str | None
    snapshot_drive_url: str | None
    status: ApplicationStatusEnum
    employer_notes: str | None
    status_updated_at: datetime
    created_at: datetime