from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.talent.models import KYCStatusEnum, ResumeLinkStatusEnum


class ResdexSearchRequest(BaseModel):
    q: str | None = Field(None, max_length=120)
    must_have_skills: list[str] = Field(default_factory=list, max_length=20)
    any_skills: list[str] = Field(default_factory=list, max_length=25)

    min_exp_months: int | None = Field(None, ge=0, le=600)
    max_exp_months: int | None = Field(None, ge=0, le=600)
    max_expected_ctc_inr: int | None = Field(None, ge=0, le=500_000_000)
    max_hourly_rate_inr: int | None = Field(None, ge=0, le=100_000)
    max_notice_period_days: int | None = Field(None, ge=0, le=365)

    city: str | None = Field(None, max_length=100)
    include_relocating: bool = True

    open_to_jobs_only: bool = False
    freelancers_only: bool = False
    verified_drive_resume_only: bool = False
    active_within_days: int | None = Field(None, ge=1, le=365)

    sort_by: Literal["RELEVANCE", "FRESHNESS", "EXPERIENCE_DESC", "CTC_ASC"] = "RELEVANCE"
    limit: int = Field(20, ge=1, le=50)
    offset: int = Field(0, ge=0)

    @field_validator("must_have_skills", "any_skills")
    @classmethod
    def normalize_skill_list(cls, items: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for raw in items:
            s = raw.strip().lower()
            if s and s not in seen:
                seen.add(s)
                out.append(s[:50])
        return out


class ResdexTalentCard(BaseModel):
    user_id: UUID
    display_name: str
    headline: str | None
    current_city: str | None
    preferred_locations: list[str]
    skills: list[str]
    total_exp_months: int

    is_open_to_jobs: bool
    expected_ctc_inr: int | None
    notice_period_days: int | None

    is_freelancer_enabled: bool
    hourly_rate_inr: int | None
    weekly_availability_hours: int | None
    kyc_status: KYCStatusEnum

    has_verified_drive_resume: bool
    resume_link_status: ResumeLinkStatusEnum
    profile_completion_pct: int
    last_active_at: datetime

    match_score: int
    is_pii_unlocked: bool
    unlocked_until: datetime | None = None

    # Masked unless is_pii_unlocked == True
    email: str | None = None
    resume_drive_url: str | None = None


class ResdexSearchResponse(BaseModel):
    total_matched: int
    limit: int
    offset: int
    daily_searches_remaining: int
    results: list[ResdexTalentCard]


class UnlockTalentPIIRequest(BaseModel):
    source_listing_id: UUID | None = None


class UnlockTalentPIIResponse(BaseModel):
    talent_user_id: UUID
    full_name: str
    email: str
    resume_drive_url: str | None
    resume_link_status: ResumeLinkStatusEnum
    unlocked_at: datetime
    expires_at: datetime
    was_already_unlocked: bool


class SavedSearchCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    filter_payload: ResdexSearchRequest


class SavedSearchResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID
    created_by: UUID
    name: str
    filter_payload: dict
    created_at: datetime