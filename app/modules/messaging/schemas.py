import re
from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.messaging.models import (
    MessageTypeEnum,
    NotificationCategoryEnum,
    ThreadStatusEnum,
)

DRIVE_LINK_REGEX = re.compile(
    r"^https:\/\/(drive|docs)\.google\.com\/(file\/d\/|open\?id=|document\/d\/|spreadsheets\/d\/|presentation\/d\/)[a-zA-Z0-9_-]+.*$"
)


class ThreadCreateRequest(BaseModel):
    application_id: UUID | None = None
    org_id: UUID | None = None
    talent_user_id: UUID | None = None
    subject: str | None = Field(None, min_length=2, max_length=180)
    initial_message: str = Field(..., min_length=1, max_length=4000)

    @model_validator(mode="after")
    def check_anchor(self) -> "ThreadCreateRequest":
        if not self.application_id and not (self.org_id and self.talent_user_id):
            raise ValueError(
                "Provide either 'application_id' or both 'org_id' and 'talent_user_id' (for an unlocked Resdex candidate)."
            )
        return self


class SendMessageRequest(BaseModel):
    message_type: MessageTypeEnum = MessageTypeEnum.TEXT
    body: str = Field(..., min_length=1, max_length=4000)
    metadata_json: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_structured_message(self) -> "SendMessageRequest":
        if self.message_type == MessageTypeEnum.DRIVE_ATTACHMENT:
            drive_url = str(self.metadata_json.get("drive_url", "")).strip()
            if not DRIVE_LINK_REGEX.match(drive_url):
                raise ValueError(
                    "DRIVE_ATTACHMENT requires metadata_json.drive_url to be a valid HTTPS Google Drive/Docs link."
                )
        elif self.message_type == MessageTypeEnum.INTERVIEW_INVITE:
            if not self.metadata_json.get("scheduled_at"):
                raise ValueError(
                    "INTERVIEW_INVITE requires metadata_json.scheduled_at (ISO timestamp)."
                )
        return self


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    thread_id: UUID
    sender_user_id: UUID | None
    message_type: MessageTypeEnum
    body: str
    metadata_json: dict
    is_read: bool
    read_at: datetime | None
    created_at: datetime


class ThreadResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID | None
    employer_user_id: UUID
    talent_user_id: UUID
    listing_id: UUID | None
    application_id: UUID | None
    subject: str
    status: ThreadStatusEnum
    last_message_preview: str | None
    last_message_at: datetime
    employer_unread_count: int
    talent_unread_count: int
    created_at: datetime


class NotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    category: NotificationCategoryEnum
    title: str
    body: str
    action_url: str | None
    is_read: bool
    created_at: datetime


class NotificationListResponse(BaseModel):
    unread_count: int
    items: list[NotificationResponse]