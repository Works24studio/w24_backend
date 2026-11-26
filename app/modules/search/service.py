from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException, status
from redis.asyncio import Redis
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import AuditLog, User
from app.modules.organizations.models import Organization
from app.modules.search.models import SavedTalentSearch, TalentPIIUnlock
from app.modules.search.schemas import (
    ResdexSearchRequest,
    ResdexSearchResponse,
    ResdexTalentCard,
    SavedSearchCreateRequest,
    SavedSearchResponse,
    UnlockTalentPIIRequest,
    UnlockTalentPIIResponse,
)
from app.modules.talent.models import ResumeLinkStatusEnum, TalentProfile

DAILY_ORG_SEARCH_CAP = 250
PII_UNLOCK_WINDOW_DAYS = 30


def _compute_match_score(
    profile: TalentProfile,
    required_skills: list[str],
    now: datetime,
) -> int:
    # 1. Skill Overlap (45 pts)
    if required_skills:
        cand_skills = set(profile.skills or [])
        matched = sum(1 for s in required_skills if s in cand_skills)
        skill_pts = round((matched / len(required_skills)) * 45)
    else:
        skill_pts = 35

    # 2. Freshness Decay Curve (30 pts)
    last_active = profile.last_active_at
    if last_active.tzinfo is None:
        last_active = last_active.replace(tzinfo=timezone.utc)
    days_inactive = max(0, (now - last_active).days)
    if days_inactive <= 3:
        freshness_pts = 30
    elif days_inactive <= 7:
        freshness_pts = 25
    elif days_inactive <= 15:
        freshness_pts = 18
    elif days_inactive <= 30:
        freshness_pts = 10
    else:
        freshness_pts = 3

    # 3. Notice Period Readiness (15 pts)
    np = profile.notice_period_days
    if np is not None:
        if np == 0:
            notice_pts = 15
        elif np <= 15:
            notice_pts = 12
        elif np <= 30:
            notice_pts = 8
        else:
            notice_pts = 4
    else:
        notice_pts = 7

    # 4. Completeness & Accessible Drive Resume (10 pts)
    completeness_pts = round((profile.profile_completion_pct / 100) * 6)
    if profile.resume_drive_url and profile.resume_link_status != ResumeLinkStatusEnum.RESTRICTED_403:
        completeness_pts += 4

    return min(100, skill_pts + freshness_pts + notice_pts + completeness_pts)


class SearchService:
    def __init__(self, db: AsyncSession, redis: Redis):
        self.db = db
        self.redis = redis

    async def _check_and_increment_daily_quota(self, org_id: UUID) -> int:
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        key = f"rl:resdex:org:{org_id}:{today_str}"
        current = await self.redis.incr(key)
        if current == 1:
            await self.redis.expire(key, 86400)
        if current > DAILY_ORG_SEARCH_CAP:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Daily Resdex search cap ({DAILY_ORG_SEARCH_CAP}) reached for your organization.",
            )
        return max(0, DAILY_ORG_SEARCH_CAP - current)

    async def search_talent(
        self,
        org: Organization,
        payload: ResdexSearchRequest,
    ) -> ResdexSearchResponse:
        remaining_quota = await self._check_and_increment_daily_quota(org.id)
        now = datetime.now(timezone.utc)

        base_filters = [
            User.is_active.is_(True),
            User.is_email_verified.is_(True),
            # Current Employer Domain Shield: hide candidates who blocked org.domain
            ~TalentProfile.blocked_employer_domains.any(org.domain.lower()),
        ]

        if payload.open_to_jobs_only:
            base_filters.append(TalentProfile.is_open_to_jobs.is_(True))
        if payload.freelancers_only:
            base_filters.append(TalentProfile.is_freelancer_enabled.is_(True))
        if payload.verified_drive_resume_only:
            base_filters.append(TalentProfile.resume_drive_url.is_not(None))
            base_filters.append(
                TalentProfile.resume_link_status != ResumeLinkStatusEnum.RESTRICTED_403
            )

        if payload.min_exp_months is not None:
            base_filters.append(TalentProfile.total_exp_months >= payload.min_exp_months)
        if payload.max_exp_months is not None:
            base_filters.append(TalentProfile.total_exp_months <= payload.max_exp_months)
        if payload.max_expected_ctc_inr is not None:
            base_filters.append(
                or_(
                    TalentProfile.expected_ctc_inr.is_(None),
                    TalentProfile.expected_ctc_inr <= payload.max_expected_ctc_inr,
                )
            )
        if payload.max_hourly_rate_inr is not None:
            base_filters.append(
                or_(
                    TalentProfile.hourly_rate_inr.is_(None),
                    TalentProfile.hourly_rate_inr <= payload.max_hourly_rate_inr,
                )
            )
        if payload.max_notice_period_days is not None:
            base_filters.append(
                and_(
                    TalentProfile.notice_period_days.is_not(None),
                    TalentProfile.notice_period_days <= payload.max_notice_period_days,
                )
            )

        if payload.city:
            city_clean = payload.city.strip()
            if payload.include_relocating:
                base_filters.append(
                    or_(
                        func.lower(TalentProfile.current_city) == city_clean.lower(),
                        TalentProfile.preferred_locations.any(city_clean),
                    )
                )
            else:
                base_filters.append(func.lower(TalentProfile.current_city) == city_clean.lower())

        if payload.active_within_days is not None:
            cutoff = now - timedelta(days=payload.active_within_days)
            base_filters.append(TalentProfile.last_active_at >= cutoff)

        # Mandatory skills containment (@>)
        if payload.must_have_skills:
            base_filters.append(TalentProfile.skills.contains(payload.must_have_skills))

        # Optional skills overlap (?|)
        if payload.any_skills:
            base_filters.append(TalentProfile.skills.op("?|")(payload.any_skills))

        if payload.q and payload.q.strip():
            pattern = f"%{payload.q.strip()}%"
            base_filters.append(
                or_(
                    TalentProfile.headline.ilike(pattern),
                    TalentProfile.bio.ilike(pattern),
                )
            )

        count_stmt = (
            select(func.count(TalentProfile.user_id))
            .join(User, User.id == TalentProfile.user_id)
            .where(*base_filters)
        )
        total_matched = (await self.db.execute(count_stmt)).scalar_one()

        stmt = (
            select(TalentProfile, User)
            .join(User, User.id == TalentProfile.user_id)
            .where(*base_filters)
        )

        if payload.sort_by == "EXPERIENCE_DESC":
            stmt = stmt.order_by(TalentProfile.total_exp_months.desc(), TalentProfile.last_active_at.desc())
        elif payload.sort_by == "CTC_ASC":
            stmt = stmt.order_by(TalentProfile.expected_ctc_inr.asc().nulls_last())
        else:
            stmt = stmt.order_by(
                TalentProfile.last_active_at.desc(),
                TalentProfile.profile_completion_pct.desc(),
            )

        stmt = stmt.limit(payload.limit).offset(payload.offset)
        rows = (await self.db.execute(stmt)).all()

        # Batch-load active 30-day PII unlocks for this organization
        candidate_ids = [r[0].user_id for r in rows]
        active_unlocks: dict[UUID, datetime] = {}
        if candidate_ids:
            unlock_stmt = select(
                TalentPIIUnlock.talent_user_id,
                TalentPIIUnlock.expires_at,
            ).where(
                TalentPIIUnlock.org_id == org.id,
                TalentPIIUnlock.talent_user_id.in_(candidate_ids),
                TalentPIIUnlock.expires_at > now,
            )
            for t_id, exp_at in (await self.db.execute(unlock_stmt)).all():
                active_unlocks[t_id] = exp_at

        combined_target_skills = list(dict.fromkeys(payload.must_have_skills + payload.any_skills))
        cards: list[ResdexTalentCard] = []

        for profile, user in rows:
            unlocked_until = active_unlocks.get(user.id)
            is_unlocked = unlocked_until is not None

            if is_unlocked:
                display_name = user.full_name
                email_val = user.email
                drive_val = profile.resume_drive_url
            else:
                parts = user.full_name.strip().split()
                display_name = f"{parts[0]} {parts[-1][0]}." if len(parts) > 1 else user.full_name
                email_val = None
                drive_val = None

            score = _compute_match_score(profile, combined_target_skills, now)
            cards.append(
                ResdexTalentCard(
                    user_id=user.id,
                    display_name=display_name,
                    headline=profile.headline,
                    current_city=profile.current_city,
                    preferred_locations=profile.preferred_locations,
                    skills=profile.skills,
                    total_exp_months=profile.total_exp_months,
                    is_open_to_jobs=profile.is_open_to_jobs,
                    expected_ctc_inr=profile.expected_ctc_inr,
                    notice_period_days=profile.notice_period_days,
                    is_freelancer_enabled=profile.is_freelancer_enabled,
                    hourly_rate_inr=profile.hourly_rate_inr,
                    weekly_availability_hours=profile.weekly_availability_hours,
                    kyc_status=profile.kyc_status,
                    has_verified_drive_resume=bool(profile.resume_drive_url),
                    resume_link_status=profile.resume_link_status,
                    profile_completion_pct=profile.profile_completion_pct,
                    last_active_at=profile.last_active_at,
                    match_score=score,
                    is_pii_unlocked=is_unlocked,
                    unlocked_until=unlocked_until,
                    email=email_val,
                    resume_drive_url=drive_val,
                )
            )

        if payload.sort_by == "RELEVANCE":
            cards.sort(key=lambda c: (c.match_score, c.last_active_at), reverse=True)

        return ResdexSearchResponse(
            total_matched=total_matched,
            limit=payload.limit,
            offset=payload.offset,
            daily_searches_remaining=remaining_quota,
            results=cards,
        )

    async def unlock_talent_pii(
        self,
        org: Organization,
        actor: User,
        talent_user_id: UUID,
        payload: UnlockTalentPIIRequest,
        ip_address: str,
    ) -> UnlockTalentPIIResponse:
        target_user = await self.db.get(User, talent_user_id)
        profile = await self.db.get(TalentProfile, talent_user_id)

        if not target_user or not target_user.is_active or not profile:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Talent profile not found.")

        if org.domain.lower() in (profile.blocked_employer_domains or []):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Talent profile not found.")

        now = datetime.now(timezone.utc)
        existing_stmt = select(TalentPIIUnlock).where(
            TalentPIIUnlock.org_id == org.id,
            TalentPIIUnlock.talent_user_id == talent_user_id,
            TalentPIIUnlock.expires_at > now,
        )
        existing_unlock = (await self.db.execute(existing_stmt)).scalar_one_or_none()

        if existing_unlock:
            return UnlockTalentPIIResponse(
                talent_user_id=target_user.id,
                full_name=target_user.full_name,
                email=target_user.email,
                resume_drive_url=profile.resume_drive_url,
                resume_link_status=profile.resume_link_status,
                unlocked_at=existing_unlock.unlocked_at,
                expires_at=existing_unlock.expires_at,
                was_already_unlocked=True,
            )

        expires_at = now + timedelta(days=PII_UNLOCK_WINDOW_DAYS)
        unlock_row = TalentPIIUnlock(
            org_id=org.id,
            unlocked_by_user_id=actor.id,
            talent_user_id=target_user.id,
            source_listing_id=payload.source_listing_id,
            unlocked_at=now,
            expires_at=expires_at,
        )
        self.db.add(unlock_row)
        await self.db.flush()

        self.db.add(
            AuditLog(
                actor_user_id=actor.id,
                action="TALENT_PII_UNLOCKED",
                target_type="talent_pii_unlocks",
                target_id=unlock_row.id,
                metadata_json={
                    "org_id": str(org.id),
                    "talent_user_id": str(target_user.id),
                    "expires_at": expires_at.isoformat(),
                },
                ip_address=ip_address,
            )
        )
        await self.db.commit()
        await self.db.refresh(unlock_row)

        return UnlockTalentPIIResponse(
            talent_user_id=target_user.id,
            full_name=target_user.full_name,
            email=target_user.email,
            resume_drive_url=profile.resume_drive_url,
            resume_link_status=profile.resume_link_status,
            unlocked_at=unlock_row.unlocked_at,
            expires_at=unlock_row.expires_at,
            was_already_unlocked=False,
        )

    async def list_unlocked_talent(self, org: Organization) -> list[UnlockTalentPIIResponse]:
        now = datetime.now(timezone.utc)
        stmt = (
            select(TalentPIIUnlock, User, TalentProfile)
            .join(User, User.id == TalentPIIUnlock.talent_user_id)
            .join(TalentProfile, TalentProfile.user_id == TalentPIIUnlock.talent_user_id)
            .where(
                TalentPIIUnlock.org_id == org.id,
                TalentPIIUnlock.expires_at > now,
            )
            .order_by(TalentPIIUnlock.unlocked_at.desc())
        )
        rows = (await self.db.execute(stmt)).all()
        return [
            UnlockTalentPIIResponse(
                talent_user_id=user.id,
                full_name=user.full_name,
                email=user.email,
                resume_drive_url=profile.resume_drive_url,
                resume_link_status=profile.resume_link_status,
                unlocked_at=unlock.unlocked_at,
                expires_at=unlock.expires_at,
                was_already_unlocked=True,
            )
            for unlock, user, profile in rows
        ]

    async def save_search(
        self,
        org: Organization,
        actor: User,
        payload: SavedSearchCreateRequest,
    ) -> SavedSearchResponse:
        saved = SavedTalentSearch(
            org_id=org.id,
            created_by=actor.id,
            name=payload.name.strip(),
            filter_payload=payload.filter_payload.model_dump(mode="json"),
        )
        self.db.add(saved)
        await self.db.commit()
        await self.db.refresh(saved)
        return SavedSearchResponse.model_validate(saved)

    async def list_saved_searches(self, org: Organization) -> list[SavedSearchResponse]:
        stmt = (
            select(SavedTalentSearch)
            .where(SavedTalentSearch.org_id == org.id)
            .order_by(SavedTalentSearch.created_at.desc())
        )
        rows = (await self.db.execute(stmt)).scalars().all()
        return [SavedSearchResponse.model_validate(r) for r in rows]