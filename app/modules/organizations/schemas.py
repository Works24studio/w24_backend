import re
from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.modules.organizations.models import (
    OrgMemberStatusEnum,
    OrgRoleEnum,
    OrgVerificationStatusEnum,
)

GSTIN_PATTERN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$")
CIN_PATTERN = re.compile(r"^[LU][0-9]{5}[A-Z]{2}[0-9]{4}[A-Z]{3}[0-9]{6}$")


def _validate_gstin(val: str | None) -> str | None:
    if not val or not val.strip():
        return None
    cleaned = val.strip().upper()
    if not GSTIN_PATTERN.match(cleaned):
        raise ValueError("Invalid 15-character Indian GSTIN format (e.g. 27AABCU9603R1ZM).")
    return cleaned


def _validate_cin(val: str | None) -> str | None:
    if not val or not val.strip():
        return None
    cleaned = val.strip().upper()
    if not CIN_PATTERN.match(cleaned):
        raise ValueError("Invalid 21-character MCA CIN format (e.g. U72900DL2020PTC365432).")
    return cleaned


class OrganizationCreateRequest(BaseModel):
    legal_name: str = Field(..., min_length=2, max_length=200)
    brand_name: str | None = Field(None, max_length=150)
    website_url: str | None = Field(None, max_length=300)
    industry: str | None = Field(None, max_length=100)
    company_size: Literal["1-10", "11-50", "51-200", "201-1000", "1000+"] | None = None
    headquarters_city: str | None = Field(None, max_length=100)
    about: str | None = Field(None, max_length=3000)
    gstin: str | None = Field(None, max_length=15)
    cin: str | None = Field(None, max_length=21)

    @field_validator("gstin")
    @classmethod
    def check_gstin(cls, val: str | None) -> str | None:
        return _validate_gstin(val)

    @field_validator("cin")
    @classmethod
    def check_cin(cls, val: str | None) -> str | None:
        return _validate_cin(val)


class OrganizationUpdateRequest(BaseModel):
    legal_name: str | None = Field(None, min_length=2, max_length=200)
    brand_name: str | None = Field(None, max_length=150)
    website_url: str | None = Field(None, max_length=300)
    industry: str | None = Field(None, max_length=100)
    company_size: Literal["1-10", "11-50", "51-200", "201-1000", "1000+"] | None = None
    headquarters_city: str | None = Field(None, max_length=100)
    about: str | None = Field(None, max_length=3000)
    gstin: str | None = Field(None, max_length=15)
    cin: str | None = Field(None, max_length=21)

    @field_validator("gstin")
    @classmethod
    def check_gstin(cls, val: str | None) -> str | None:
        return _validate_gstin(val)

    @field_validator("cin")
    @classmethod
    def check_cin(cls, val: str | None) -> str | None:
        return _validate_cin(val)


class InviteOrgMemberRequest(BaseModel):
    email: EmailStr
    role: OrgRoleEnum = OrgRoleEnum.RECRUITER


class UpdateOrgMemberRequest(BaseModel):
    role: OrgRoleEnum | None = None
    status: Literal[OrgMemberStatusEnum.ACTIVE, OrgMemberStatusEnum.SUSPENDED] | None = None


class VerifyOrganizationAdminRequest(BaseModel):
    verification_status: Literal[
        OrgVerificationStatusEnum.VERIFIED,
        OrgVerificationStatusEnum.REJECTED,
        OrgVerificationStatusEnum.SUSPENDED,
    ]
    verification_notes: str | None = Field(None, max_length=1000)
    max_seats: int | None = Field(None, ge=1, le=500)


class OrgMemberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID
    user_id: UUID | None
    invited_email: str
    role: OrgRoleEnum
    status: OrgMemberStatusEnum
    joined_at: datetime | None
    created_at: datetime


class OrganizationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    legal_name: str
    brand_name: str | None
    domain: str
    website_url: str | None
    industry: str | None
    company_size: str | None
    headquarters_city: str | None
    about: str | None
    gstin: str | None
    cin: str | None
    verification_status: OrgVerificationStatusEnum
    verification_notes: str | None
    verified_at: datetime | None
    max_seats: int
    created_at: datetime


class OrganizationDetailResponse(OrganizationResponse):
    active_seats_used: int
    members: list[OrgMemberResponse]
    my_role: OrgRoleEnum


class MyOrgSummaryResponse(BaseModel):
    org: OrganizationResponse
    membership_id: UUID
    role: OrgRoleEnum
    status: OrgMemberStatusEnum