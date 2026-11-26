import re
from datetime import datetime
from urllib.parse import urlparse
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.talent.models import KYCStatusEnum, ResumeLinkStatusEnum

DRIVE_URL_PATTERN = re.compile(
    r"^https:\/\/(drive|docs)\.google\.com\/(file\/d\/|open\?id=|document\/d\/|uc\?id=)[a-zA-Z0-9_-]+.*$"
)
PAN_PATTERN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]{1}$")
UPI_PATTERN = re.compile(r"^[a-zA-Z0-9._-]{2,256}@[a-zA-Z]{2,64}$")


class ExperienceItem(BaseModel):
    company: str = Field(..., min_length=1, max_length=120)
    role: str = Field(..., min_length=1, max_length=120)
    start_date: str = Field(..., max_length=20)
    end_date: str | None = Field(None, max_length=20)
    is_current: bool = False
    highlights: str | None = Field(None, max_length=1500)


class EducationItem(BaseModel):
    institution: str = Field(..., min_length=1, max_length=150)
    degree: str = Field(..., min_length=1, max_length=100)
    field: str | None = Field(None, max_length=100)
    graduation_year: int | None = Field(None, ge=1960, le=2035)


class ProjectItem(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    description: str | None = Field(None, max_length=1500)
    tech_stack: list[str] = Field(default_factory=list, max_length=20)
    live_url: str | None = Field(None, max_length=300)


class TalentProfileUpsertRequest(BaseModel):
    headline: str | None = Field(None, max_length=180)
    bio: str | None = Field(None, max_length=3000)
    current_city: str | None = Field(None, max_length=100)
    preferred_locations: list[str] = Field(default_factory=list, max_length=15)
    skills: list[str] = Field(default_factory=list, max_length=40)
    total_exp_months: int = Field(0, ge=0, le=600)

    resume_drive_url: str | None = Field(None, max_length=500)
    portfolio_links: dict[str, str] = Field(default_factory=dict)

    experience_json: list[ExperienceItem] = Field(default_factory=list, max_length=20)
    education_json: list[EducationItem] = Field(default_factory=list, max_length=10)
    projects_json: list[ProjectItem] = Field(default_factory=list, max_length=15)

    is_open_to_jobs: bool = True
    current_ctc_inr: int | None = Field(None, ge=0, le=500_000_000)
    expected_ctc_inr: int | None = Field(None, ge=0, le=500_000_000)
    notice_period_days: int | None = Field(None, ge=0, le=365)
    blocked_employer_domains: list[str] = Field(default_factory=list, max_length=25)

    @field_validator("resume_drive_url")
    @classmethod
    def validate_google_drive_url(cls, val: str | None) -> str | None:
        if val is None or val.strip() == "":
            return None
        cleaned = val.strip()
        if not DRIVE_URL_PATTERN.match(cleaned):
            raise ValueError(
                "Resume must be a valid HTTPS Google Drive or Google Docs share URL "
                "(e.g. https://drive.google.com/file/d/...)."
            )
        return cleaned

    @field_validator("skills")
    @classmethod
    def normalize_skills(cls, items: list[str]) -> list[str]:
        seen: set[str] = set()
        normalized: list[str] = []
        for raw in items:
            s = raw.strip().lower()
            if s and s not in seen:
                seen.add(s)
                normalized.append(s[:50])
        return normalized

    @field_validator("blocked_employer_domains")
    @classmethod
    def normalize_domains(cls, domains: list[str]) -> list[str]:
        seen: set[str] = set()
        cleaned_list: list[str] = []
        for raw in domains:
            d = raw.strip().lower()
            if not d:
                continue
            if "://" in d:
                d = urlparse(d).netloc or d
            if "@" in d:
                d = d.split("@")[-1]
            d = d.removeprefix("www.").strip("/")
            if "." in d and d not in seen:
                seen.add(d)
                cleaned_list.append(d[:120])
        return cleaned_list


class FreelancerModeRequest(BaseModel):
    is_freelancer_enabled: bool = True
    hourly_rate_inr: int = Field(..., ge=100, le=100_000)
    weekly_availability_hours: int = Field(..., ge=1, le=80)
    portfolio_links: dict[str, str] | None = None


class FreelancerKYCRequest(BaseModel):
    pan_number: str = Field(..., min_length=10, max_length=10)
    upi_id: str = Field(..., min_length=5, max_length=100)

    @field_validator("pan_number")
    @classmethod
    def validate_pan(cls, val: str) -> str:
        cleaned = val.strip().upper()
        if not PAN_PATTERN.match(cleaned):
            raise ValueError("Invalid Indian PAN format (expected e.g. ABCDE1234F).")
        return cleaned

    @field_validator("upi_id")
    @classmethod
    def validate_upi(cls, val: str) -> str:
        cleaned = val.strip().lower()
        if not UPI_PATTERN.match(cleaned):
            raise ValueError("Invalid UPI ID format (expected e.g. name@okaxis).")
        return cleaned


class TalentFullResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    full_name: str
    email: str
    headline: str | None
    bio: str | None
    current_city: str | None
    preferred_locations: list[str]
    skills: list[str]
    total_exp_months: int

    resume_drive_url: str | None
    resume_link_status: ResumeLinkStatusEnum
    portfolio_links: dict

    experience_json: list[dict]
    education_json: list[dict]
    projects_json: list[dict]

    is_open_to_jobs: bool
    current_ctc_inr: int | None
    expected_ctc_inr: int | None
    notice_period_days: int | None
    blocked_employer_domains: list[str]

    is_freelancer_enabled: bool
    hourly_rate_inr: int | None
    weekly_availability_hours: int | None
    kyc_status: KYCStatusEnum
    pan_masked: str | None
    upi_id: str | None

    profile_completion_pct: int
    last_active_at: datetime
    updated_at: datetime


class TalentMaskedPreviewResponse(BaseModel):
    user_id: UUID
    display_name: str
    headline: str | None
    bio: str | None
    current_city: str | None
    preferred_locations: list[str]
    skills: list[str]
    total_exp_months: int

    has_verified_drive_resume: bool
    resume_link_status: ResumeLinkStatusEnum
    portfolio_links: dict

    experience_json: list[dict]
    education_json: list[dict]
    projects_json: list[dict]

    is_open_to_jobs: bool
    expected_ctc_inr: int | None
    notice_period_days: int | None

    is_freelancer_enabled: bool
    hourly_rate_inr: int | None
    weekly_availability_hours: int | None
    kyc_status: KYCStatusEnum

    profile_completion_pct: int
    last_active_at: datetime
    is_pii_unlocked: bool = False