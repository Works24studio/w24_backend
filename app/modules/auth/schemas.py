from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.modules.auth.models import PersonaEnum

FREE_EMAIL_DOMAINS = {
    "gmail.com",
    "yahoo.com",
    "yahoo.in",
    "hotmail.com",
    "outlook.com",
    "live.com",
    "rediffmail.com",
    "icloud.com",
    "proton.me",
    "protonmail.com",
}


class SendOTPRequest(BaseModel):
    email: EmailStr
    purpose: Literal["LOGIN", "REGISTER", "RESET_PASSWORD"] = "LOGIN"
    intended_persona: PersonaEnum = PersonaEnum.CANDIDATE

    @model_validator(mode="after")
    def validate_employer_corporate_domain(self) -> "SendOTPRequest":
        normalized = str(self.email).strip().lower()
        self.email = normalized  # type: ignore[assignment]
        if self.intended_persona == PersonaEnum.EMPLOYER:
            domain = normalized.split("@")[-1]
            if domain in FREE_EMAIL_DOMAINS:
                raise ValueError(
                    "Employer accounts require an official company domain email (free email providers are not permitted)."
                )
        return self


class VerifyOTPRequest(BaseModel):
    email: EmailStr
    otp: str = Field(..., min_length=6, max_length=6, pattern=r"^\d{6}$")
    purpose: Literal["LOGIN", "REGISTER", "RESET_PASSWORD"] = "LOGIN"
    intended_persona: PersonaEnum = PersonaEnum.CANDIDATE
    full_name: str | None = Field(None, min_length=2, max_length=120)
    new_password: str | None = Field(None, min_length=8, max_length=128)


class PasswordLoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)


class SwitchPersonaRequest(BaseModel):
    target_persona: PersonaEnum


class UserPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    full_name: str
    is_email_verified: bool
    active_persona: PersonaEnum
    is_freelancer_enabled: bool
    is_employer_enabled: bool
    is_super_admin: bool
    last_login_at: datetime | None = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    session_id: str
    user: UserPublic


class SessionInfo(BaseModel):
    session_id: str
    device: str
    ip: str
    created_at: str
    is_current: bool = False