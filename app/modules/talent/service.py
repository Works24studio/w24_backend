from datetime import datetime, timezone
import uuid

from fastapi import HTTPException, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import AuditLog, PersonaEnum, User
from app.modules.talent.models import KYCStatusEnum, ResumeLinkStatusEnum, TalentProfile
from app.modules.talent.schemas import (
    FreelancerKYCRequest,
    FreelancerModeRequest,
    TalentFullResponse,
    TalentMaskedPreviewResponse,
    TalentProfileUpsertRequest,
)
from app.workers.tasks.talent import verify_drive_resume_link_task


def compute_profile_completion(profile: TalentProfile) -> int:
    score = 10  # Base verified email identity
    if profile.headline and len(profile.headline.strip()) >= 8:
        score += 10
    if len(profile.skills) >= 3:
        score += 20
    elif len(profile.skills) > 0:
        score += 10
    if profile.resume_drive_url:
        score += 20
    if len(profile.experience_json) > 0 or len(profile.projects_json) > 0:
        score += 20
    if len(profile.education_json) > 0:
        score += 10
    if (
        (profile.is_open_to_jobs and profile.notice_period_days is not None)
        or (profile.is_freelancer_enabled and profile.hourly_rate_inr is not None)
    ):
        score += 10
    return min(100, score)


class TalentService:
    def __init__(self, db: AsyncSession, redis: Redis):
        self.db = db
        self.redis = redis

    async def get_or_create_profile(self, user: User) -> TalentFullResponse:
        profile = await self.db.get(TalentProfile, user.id)
        if not profile:
            profile = TalentProfile(
                user_id=user.id,
                is_freelancer_enabled=user.is_freelancer_enabled,
                profile_completion_pct=10,
                last_active_at=datetime.now(timezone.utc),
            )
            self.db.add(profile)
            await self.db.commit()
            await self.db.refresh(profile)

        return self._to_full_response(user, profile)

    async def upsert_profile(
        self,
        user: User,
        payload: TalentProfileUpsertRequest,
    ) -> TalentFullResponse:
        profile = await self.db.get(TalentProfile, user.id)
        if not profile:
            profile = TalentProfile(user_id=user.id)
            self.db.add(profile)

        drive_url_changed = payload.resume_drive_url != profile.resume_drive_url

        profile.headline = payload.headline
        profile.bio = payload.bio
        profile.current_city = payload.current_city
        profile.preferred_locations = payload.preferred_locations
        profile.skills = payload.skills
        profile.total_exp_months = payload.total_exp_months

        profile.resume_drive_url = payload.resume_drive_url
        if drive_url_changed:
            profile.resume_link_status = ResumeLinkStatusEnum.UNCHECKED

        profile.portfolio_links = payload.portfolio_links
        profile.experience_json = [item.model_dump() for item in payload.experience_json]
        profile.education_json = [item.model_dump() for item in payload.education_json]
        profile.projects_json = [item.model_dump() for item in payload.projects_json]

        profile.is_open_to_jobs = payload.is_open_to_jobs
        profile.current_ctc_inr = payload.current_ctc_inr
        profile.expected_ctc_inr = payload.expected_ctc_inr
        profile.notice_period_days = payload.notice_period_days
        profile.blocked_employer_domains = payload.blocked_employer_domains

        profile.profile_completion_pct = compute_profile_completion(profile)
        profile.last_active_at = datetime.now(timezone.utc)

        await self.db.commit()
        await self.db.refresh(profile)

        if drive_url_changed and profile.resume_drive_url:
            verify_drive_resume_link_task.delay(str(user.id), profile.resume_drive_url)

        return self._to_full_response(user, profile)

    async def configure_freelancer_mode(
        self,
        user: User,
        payload: FreelancerModeRequest,
    ) -> TalentFullResponse:
        profile = await self.db.get(TalentProfile, user.id)
        if not profile:
            profile = TalentProfile(user_id=user.id)
            self.db.add(profile)

        profile.is_freelancer_enabled = payload.is_freelancer_enabled
        profile.hourly_rate_inr = payload.hourly_rate_inr
        profile.weekly_availability_hours = payload.weekly_availability_hours
        if payload.portfolio_links is not None:
            profile.portfolio_links = {**profile.portfolio_links, **payload.portfolio_links}

        user.is_freelancer_enabled = payload.is_freelancer_enabled
        profile.profile_completion_pct = compute_profile_completion(profile)
        profile.last_active_at = datetime.now(timezone.utc)

        await self.db.commit()
        await self.db.refresh(profile)
        return self._to_full_response(user, profile)

    async def bump_freshness(self, user: User) -> dict:
        rl_key = f"rl:talent:freshness:{user.id}"
        if await self.redis.exists(rl_key):
            ttl = await self.redis.ttl(rl_key)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Freshness boost already used today. Try again in {max(1, ttl // 3600)} hour(s).",
            )

        profile = await self.db.get(TalentProfile, user.id)
        if not profile:
            profile = TalentProfile(user_id=user.id, profile_completion_pct=10)
            self.db.add(profile)

        now = datetime.now(timezone.utc)
        profile.last_active_at = now
        await self.db.commit()
        await self.redis.setex(rl_key, 86400, "1")

        return {
            "success": True,
            "last_active_at": now.isoformat(),
            "message": "Profile freshness boosted to the top of recruiter search results.",
        }

    async def submit_kyc(
        self,
        user: User,
        payload: FreelancerKYCRequest,
        ip_address: str,
    ) -> TalentFullResponse:
        profile = await self.db.get(TalentProfile, user.id)
        if not profile:
            profile = TalentProfile(user_id=user.id)
            self.db.add(profile)

        # Store only masked PAN (e.g., ABCDE****F)
        masked_pan = f"{payload.pan_number[:5]}****{payload.pan_number[-1]}"
        profile.pan_masked = masked_pan
        profile.upi_id = payload.upi_id
        profile.kyc_status = KYCStatusEnum.PENDING

        self.db.add(
            AuditLog(
                actor_user_id=user.id,
                action="TALENT_KYC_SUBMITTED",
                target_type="talent_profiles",
                target_id=user.id,
                metadata_json={"pan_masked": masked_pan, "upi_id": payload.upi_id},
                ip_address=ip_address,
            )
        )
        await self.db.commit()
        await self.db.refresh(profile)
        return self._to_full_response(user, profile)

    async def get_masked_preview(
        self,
        target_user_id: uuid.UUID,
        viewer: User,
    ) -> TalentMaskedPreviewResponse:
        target_user = await self.db.get(User, target_user_id)
        profile = await self.db.get(TalentProfile, target_user_id)

        if not target_user or not target_user.is_active or not profile:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Talent profile not found.")

        # Enforce Naukri-style current employer domain privacy blocker
        if viewer.id != target_user.id and viewer.active_persona == PersonaEnum.EMPLOYER:
            viewer_domain = viewer.email.split("@")[-1].lower()
            if viewer_domain in (profile.blocked_employer_domains or []):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Talent profile not found.",
                )

        # Mask last name for un-unlocked employer previews (e.g., "Aarav Sharma" -> "Aarav S.")
        parts = target_user.full_name.strip().split()
        display_name = (
            f"{parts[0]} {parts[-1][0]}." if len(parts) > 1 else target_user.full_name
        )

        # Mask current company names in experience_json before CV unlock
        masked_experience = []
        for exp in profile.experience_json or []:
            item = dict(exp)
            if item.get("is_current") and viewer.id != target_user.id:
                item["company"] = "Current Employer (Confidential)"
            masked_experience.append(item)

        return TalentMaskedPreviewResponse(
            user_id=target_user.id,
            display_name=display_name,
            headline=profile.headline,
            bio=profile.bio,
            current_city=profile.current_city,
            preferred_locations=profile.preferred_locations,
            skills=profile.skills,
            total_exp_months=profile.total_exp_months,
            has_verified_drive_resume=bool(profile.resume_drive_url),
            resume_link_status=profile.resume_link_status,
            portfolio_links=profile.portfolio_links,
            experience_json=masked_experience,
            education_json=profile.education_json,
            projects_json=profile.projects_json,
            is_open_to_jobs=profile.is_open_to_jobs,
            expected_ctc_inr=profile.expected_ctc_inr,
            notice_period_days=profile.notice_period_days,
            is_freelancer_enabled=profile.is_freelancer_enabled,
            hourly_rate_inr=profile.hourly_rate_inr,
            weekly_availability_hours=profile.weekly_availability_hours,
            kyc_status=profile.kyc_status,
            profile_completion_pct=profile.profile_completion_pct,
            last_active_at=profile.last_active_at,
            is_pii_unlocked=(viewer.id == target_user.id),
        )

    @staticmethod
    def _to_full_response(user: User, profile: TalentProfile) -> TalentFullResponse:
        return TalentFullResponse(
            user_id=user.id,
            full_name=user.full_name,
            email=user.email,
            headline=profile.headline,
            bio=profile.bio,
            current_city=profile.current_city,
            preferred_locations=profile.preferred_locations,
            skills=profile.skills,
            total_exp_months=profile.total_exp_months,
            resume_drive_url=profile.resume_drive_url,
            resume_link_status=profile.resume_link_status,
            portfolio_links=profile.portfolio_links,
            experience_json=profile.experience_json,
            education_json=profile.education_json,
            projects_json=profile.projects_json,
            is_open_to_jobs=profile.is_open_to_jobs,
            current_ctc_inr=profile.current_ctc_inr,
            expected_ctc_inr=profile.expected_ctc_inr,
            notice_period_days=profile.notice_period_days,
            blocked_employer_domains=profile.blocked_employer_domains,
            is_freelancer_enabled=profile.is_freelancer_enabled,
            hourly_rate_inr=profile.hourly_rate_inr,
            weekly_availability_hours=profile.weekly_availability_hours,
            kyc_status=profile.kyc_status,
            pan_masked=profile.pan_masked,
            upi_id=profile.upi_id,
            profile_completion_pct=profile.profile_completion_pct,
            last_active_at=profile.last_active_at,
            updated_at=profile.updated_at,
        )