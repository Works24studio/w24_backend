from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException, status
from redis.asyncio import Redis
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import PersonaEnum, User
from app.modules.listings.models import ApplicationProposal, Listing
from app.modules.messaging.models import (
    ConversationThread,
    Message,
    MessageTypeEnum,
    Notification,
    NotificationCategoryEnum,
    ThreadStatusEnum,
)
from app.modules.messaging.schemas import (
    MessageResponse,
    NotificationListResponse,
    NotificationResponse,
    SendMessageRequest,
    ThreadCreateRequest,
    ThreadResponse,
)
from app.modules.messaging.ws_manager import ws_manager
from app.modules.organizations.models import (
    Organization,
    OrgMember,
    OrgMemberStatusEnum,
    OrgVerificationStatusEnum,
)
from app.modules.search.models import TalentPIIUnlock
from app.modules.talent.models import TalentProfile
from app.workers.tasks.notifications import send_unread_message_email_task


class MessagingService:
    def __init__(self, db: AsyncSession, redis: Redis):
        self.db = db
        self.redis = redis

    async def create_or_get_thread(
        self,
        actor: User,
        payload: ThreadCreateRequest,
    ) -> ThreadResponse:
        now = datetime.now(timezone.utc)

        if payload.application_id:
            existing = (
                await self.db.execute(
                    select(ConversationThread).where(
                        ConversationThread.application_id == payload.application_id
                    )
                )
            ).scalar_one_or_none()
            if existing:
                if actor.id not in (existing.employer_user_id, existing.talent_user_id):
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
                return ThreadResponse.model_validate(existing)

            proposal = await self.db.get(ApplicationProposal, payload.application_id)
            if not proposal:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")

            listing = await self.db.get(Listing, proposal.listing_id)
            if not listing:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Listing not found.")

            talent_id = proposal.talent_user_id
            employer_id = listing.created_by
            org_id = listing.org_id
            listing_id = listing.id
            subject = payload.subject or f"Re: {listing.title}"

            # Verify caller is either the candidate or an active member of the owning org/gig
            if actor.id != talent_id:
                if org_id:
                    member = (
                        await self.db.execute(
                            select(OrgMember).where(
                                OrgMember.org_id == org_id,
                                OrgMember.user_id == actor.id,
                                OrgMember.status == OrgMemberStatusEnum.ACTIVE,
                            )
                        )
                    ).scalar_one_or_none()
                    if not member:
                        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized.")
                    employer_id = actor.id
                elif actor.id != employer_id:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized.")
        else:
            # Direct Resdex Outreach Thread (requires verified org + active 30-day PII unlock)
            assert payload.org_id is not None and payload.talent_user_id is not None
            org = await self.db.get(Organization, payload.org_id)
            if not org or org.verification_status != OrgVerificationStatusEnum.VERIFIED:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only verified organizations can initiate direct talent outreach.",
                )

            member = (
                await self.db.execute(
                    select(OrgMember).where(
                        OrgMember.org_id == org.id,
                        OrgMember.user_id == actor.id,
                        OrgMember.status == OrgMemberStatusEnum.ACTIVE,
                    )
                )
            ).scalar_one_or_none()
            if not member:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not an active org member.")

            unlock = (
                await self.db.execute(
                    select(TalentPIIUnlock).where(
                        TalentPIIUnlock.org_id == org.id,
                        TalentPIIUnlock.talent_user_id == payload.talent_user_id,
                        TalentPIIUnlock.expires_at > now,
                    )
                )
            ).scalar_one_or_none()
            if not unlock:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Unlock this candidate's profile in Resdex before initiating direct outreach.",
                )

            # Enforce Current Employer Domain Privacy Shield
            talent_profile = await self.db.get(TalentProfile, payload.talent_user_id)
            if talent_profile and org.domain.lower() in (talent_profile.blocked_employer_domains or []):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Talent profile not found.")

            # Check if an open outreach thread already exists for this org + talent
            existing_outreach = (
                await self.db.execute(
                    select(ConversationThread).where(
                        ConversationThread.org_id == org.id,
                        ConversationThread.talent_user_id == payload.talent_user_id,
                        ConversationThread.application_id.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if existing_outreach:
                return ThreadResponse.model_validate(existing_outreach)

            talent_id = payload.talent_user_id
            employer_id = actor.id
            org_id = org.id
            listing_id = None
            subject = payload.subject or f"Opportunity at {org.brand_name or org.legal_name}"

        is_sender_employer = actor.id == employer_id
        preview = payload.initial_message.strip()[:220]

        thread = ConversationThread(
            org_id=org_id,
            employer_user_id=employer_id,
            talent_user_id=talent_id,
            listing_id=listing_id,
            application_id=payload.application_id,
            subject=subject,
            status=ThreadStatusEnum.OPEN,
            last_message_preview=preview,
            last_message_at=now,
            employer_unread_count=0 if is_sender_employer else 1,
            talent_unread_count=1 if is_sender_employer else 0,
        )
        self.db.add(thread)
        await self.db.flush()

        first_msg = Message(
            thread_id=thread.id,
            sender_user_id=actor.id,
            message_type=MessageTypeEnum.TEXT,
            body=payload.initial_message.strip(),
            metadata_json={},
            is_read=False,
        )
        self.db.add(first_msg)
        await self.db.flush()

        recipient_id = talent_id if is_sender_employer else employer_id
        notif = Notification(
            user_id=recipient_id,
            category=NotificationCategoryEnum.MESSAGE,
            title=f"New message from {actor.full_name}",
            body=preview,
            action_url=f"/inbox/{thread.id}",
        )
        self.db.add(notif)
        await self.db.commit()
        await self.db.refresh(thread)
        await self.db.refresh(first_msg)

        await ws_manager.publish_to_user(
            recipient_id,
            {
                "event": "new_message",
                "thread_id": str(thread.id),
                "message": MessageResponse.model_validate(first_msg).model_dump(mode="json"),
            },
            self.redis,
        )

        # Schedule 5-minute offline email fallback
        send_unread_message_email_task.apply_async(
            args=[str(first_msg.id), str(recipient_id)],
            countdown=300,
        )

        return ThreadResponse.model_validate(thread)

    async def list_my_threads(
        self,
        user: User,
        limit: int = 25,
        offset: int = 0,
    ) -> list[ThreadResponse]:
        stmt = (
            select(ConversationThread)
            .where(
                or_(
                    ConversationThread.employer_user_id == user.id,
                    ConversationThread.talent_user_id == user.id,
                )
            )
            .order_by(ConversationThread.last_message_at.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self.db.execute(stmt)).scalars().all()
        return [ThreadResponse.model_validate(r) for r in rows]

    async def get_thread_messages(
        self,
        thread_id: UUID,
        viewer: User,
        limit: int = 50,
        offset: int = 0,
    ) -> list[MessageResponse]:
        thread = await self.db.get(ConversationThread, thread_id)
        if not thread or viewer.id not in (thread.employer_user_id, thread.talent_user_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found.")

        now = datetime.now(timezone.utc)

        # Mark incoming unread messages as read
        await self.db.execute(
            update(Message)
            .where(
                Message.thread_id == thread_id,
                Message.sender_user_id != viewer.id,
                Message.is_read.is_(False),
            )
            .values(is_read=True, read_at=now)
        )

        if viewer.id == thread.employer_user_id and thread.employer_unread_count > 0:
            thread.employer_unread_count = 0
        elif viewer.id == thread.talent_user_id and thread.talent_unread_count > 0:
            thread.talent_unread_count = 0

        await self.db.commit()

        stmt = (
            select(Message)
            .where(Message.thread_id == thread_id)
            .order_by(Message.created_at.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self.db.execute(stmt)).scalars().all()
        return [MessageResponse.model_validate(r) for r in rows]

    async def send_message(
        self,
        thread_id: UUID,
        sender: User,
        payload: SendMessageRequest,
    ) -> MessageResponse:
        thread = await self.db.get(ConversationThread, thread_id)
        if not thread or sender.id not in (thread.employer_user_id, thread.talent_user_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found.")

        if thread.status != ThreadStatusEnum.OPEN:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot send messages to a thread with status '{thread.status.value}'.",
            )

        now = datetime.now(timezone.utc)
        is_sender_employer = sender.id == thread.employer_user_id
        recipient_id = thread.talent_user_id if is_sender_employer else thread.employer_user_id

        msg = Message(
            thread_id=thread.id,
            sender_user_id=sender.id,
            message_type=payload.message_type,
            body=payload.body.strip(),
            metadata_json=payload.metadata_json,
            is_read=False,
        )
        self.db.add(msg)
        await self.db.flush()

        thread.last_message_preview = payload.body.strip()[:220]
        thread.last_message_at = now
        if is_sender_employer:
            thread.talent_unread_count += 1
        else:
            thread.employer_unread_count += 1

        self.db.add(
            Notification(
                user_id=recipient_id,
                category=NotificationCategoryEnum.MESSAGE,
                title=f"New message from {sender.full_name}",
                body=payload.body.strip()[:220],
                action_url=f"/inbox/{thread.id}",
            )
        )
        await self.db.commit()
        await self.db.refresh(msg)

        msg_dto = MessageResponse.model_validate(msg)
        await ws_manager.publish_to_user(
            recipient_id,
            {
                "event": "new_message",
                "thread_id": str(thread.id),
                "message": msg_dto.model_dump(mode="json"),
            },
            self.redis,
        )

        # Schedule 5-minute offline email fallback if recipient isn't currently connected via WS
        is_online = await self.redis.exists(f"ws:online:{recipient_id}")
        if not is_online:
            send_unread_message_email_task.apply_async(
                args=[str(msg.id), str(recipient_id)],
                countdown=300,
            )

        return msg_dto

    async def list_notifications(
        self,
        user: User,
        limit: int = 30,
    ) -> NotificationListResponse:
        unread_count = (
            await self.db.execute(
                select(func.count(Notification.id)).where(
                    Notification.user_id == user.id,
                    Notification.is_read.is_(False),
                )
            )
        ).scalar_one()

        rows = (
            await self.db.execute(
                select(Notification)
                .where(Notification.user_id == user.id)
                .order_by(Notification.created_at.desc())
                .limit(limit)
            )
        ).scalars().all()

        return NotificationListResponse(
            unread_count=unread_count,
            items=[NotificationResponse.model_validate(r) for r in rows],
        )

    async def mark_all_notifications_read(self, user: User) -> dict:
        await self.db.execute(
            update(Notification)
            .where(Notification.user_id == user.id, Notification.is_read.is_(False))
            .values(is_read=True)
        )
        await self.db.commit()
        return {"success": True}