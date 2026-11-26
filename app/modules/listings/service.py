import re
import secrets
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException, status
from geoalchemy2.elements import WKTElement
from geoalchemy2.functions import ST_DWithin, ST_Distance
from redis.asyncio import Redis
from sqlalchemy import Select, func, or_, select, update
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import AuditLog, User
from app.modules.listings.models import (
    ApplicationProposal,
    ApplicationStatusEnum,
    Listing,
    ListingStatusEnum,
    ListingTypeEnum,
    ProposalTypeEnum,
    WorkModeEnum,
)
from app.modules.listings.schemas import (
    ApplicationProposalResponse,
    ApplyProposalRequest,
    HybridConvertRequest,
    ListingCreateRequest,
    ListingResponse,
    ListingUpdateRequest,
    UpdateApplicationStageRequest,
)
from app.modules.organizations.models import (
    Organization,
    OrgMember,
    OrgMemberStatusEnum,
    OrgRoleEnum,
    OrgVerificationStatusEnum,
)
from app.modules.talent.models import TalentProfile


def _slugify(title: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:140]
    suffix = secrets.token_hex(3)
    return f"{base}-{suffix}"


class ListingService:
    def __init__(self, db: AsyncSession, redis: Redis):
        self.db = db
        self.redis = redis

    async def _verify_org_hiring_access(
        self,
        org_id: UUID,
        user: User,
        require_verified: bool = False,
    ) -> Organization:
        org = await self.db.get(Organization, org_id)
        if not org:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Organization not found.",
            )

        stmt = select(OrgMember).where(
            OrgMember.org_id == org_id,
            OrgMember.user_id == user.id,
            OrgMember.status == OrgMemberStatusEnum.ACTIVE,
            OrgMember.role.in_(
                [OrgRoleEnum.ORG_OWNER, OrgRoleEnum.HIRING_MANAGER, OrgRoleEnum.RECRUITER]
            ),
        )
        member = (await self.db.execute(stmt)).scalar_one_or_none()
        if not member:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have hiring permissions in this organization.",
            )

        if require_verified and org.verification_status != OrgVerificationStatusEnum.VERIFIED:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Organization must pass GSTIN/CIN verification before publishing live listings.",
            )
        return org

    async def create_listing(
        self,
        actor: User,
        payload: ListingCreateRequest,
        ip_address: str,
    ) -> ListingResponse:
        now = datetime.now(timezone.utc)

        if payload.listing_type == ListingTypeEnum.FREELANCE_GIG:
            if not actor.is_freelancer_enabled:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Enable Freelancer Mode on your talent profile before creating a gig.",
                )
            profile = await self.db.get(TalentProfile, actor.id)
            if not profile or profile.profile_completion_pct < 40:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Complete at least 40% of your Talent Profile before publishing a service gig.",
                )
        else:
            assert payload.org_id is not None
            await self._verify_org_hiring_access(
                org_id=payload.org_id,
                user=actor,
                require_verified=payload.publish_immediately,
            )

        geo_val = None
        if payload.latitude is not None and payload.longitude is not None:
            geo_val = WKTElement(f"POINT({payload.longitude} {payload.latitude})", srid=4326)

        initial_status = (
            ListingStatusEnum.ACTIVE if payload.publish_immediately else ListingStatusEnum.DRAFT
        )

        listing = Listing(
            org_id=payload.org_id,
            created_by=actor.id,
            listing_type=payload.listing_type,
            title=payload.title.strip(),
            slug=_slugify(payload.title),
            description=payload.description.strip(),
            skills_required=payload.skills_required,
            work_mode=payload.work_mode,
            min_exp_months=payload.min_exp_months,
            max_exp_months=payload.max_exp_months,
            notice_period_max_days=payload.notice_period_max_days,
            budget_type=payload.budget_type,
            budget_min_inr=payload.budget_min_inr,
            budget_max_inr=payload.budget_max_inr,
            openings_count=payload.openings_count,
            location_city=payload.location_city,
            location_locality=payload.location_locality,
            geo_point=geo_val,
            radius_km=payload.radius_km,
            screening_questions=[q.model_dump() for q in payload.screening_questions],
            gig_packages={k: v.model_dump() for k, v in payload.gig_packages.items()},
            status=initial_status,
            published_at=now if payload.publish_immediately else None,
        )
        self.db.add(listing)
        await self.db.flush()

        self.db.add(
            AuditLog(
                actor_user_id=actor.id,
                action="LISTING_CREATED",
                target_type="listings",
                target_id=listing.id,
                metadata_json={
                    "listing_type": listing.listing_type.value,
                    "status": initial_status.value,
                },
                ip_address=ip_address,
            )
        )
        await self.db.commit()
        await self.db.refresh(listing)
        return ListingResponse.model_validate(listing)

    async def search_listings(
        self,
        viewer: User | None = None,
        q: str | None = None,
        listing_type: ListingTypeEnum | None = None,
        city: str | None = None,
        work_mode: WorkModeEnum | None = None,
        skills: list[str] | None = None,
        min_budget: int | None = None,
        lat: float | None = None,
        lng: float | None = None,
        radius_km: int = 25,
        limit: int = 20,
        offset: int = 0,
    ) -> list[ListingResponse]:
        distance_expr = None
        if lat is not None and lng is not None:
            user_point = WKTElement(f"POINT({lng} {lat})", srid=4326)
            distance_expr = (ST_Distance(Listing.geo_point, user_point) / 1000.0).label("distance_km")
            stmt: Select = select(Listing, distance_expr)
        else:
            stmt = select(Listing)

        stmt = stmt.where(Listing.status == ListingStatusEnum.ACTIVE)

        # Hide listings from organizations blocked by candidate's employer domain shield
        if viewer is not None:
            viewer_profile = await self.db.get(TalentProfile, viewer.id)
            if viewer_profile and viewer_profile.blocked_employer_domains:
                blocked_domains = [d.lower() for d in viewer_profile.blocked_employer_domains]
                blocked_org_ids = select(Organization.id).where(
                    func.lower(Organization.domain).in_(blocked_domains)
                )
                stmt = stmt.where(
                    (Listing.org_id.is_(None)) | (Listing.org_id.notin_(blocked_org_ids))
                )

        if listing_type:
            stmt = stmt.where(Listing.listing_type == listing_type)
        if city:
            stmt = stmt.where(func.lower(Listing.location_city) == city.strip().lower())
        if work_mode:
            stmt = stmt.where(Listing.work_mode == work_mode)
        if min_budget is not None:
            stmt = stmt.where(Listing.budget_max_inr >= min_budget)

        # Safe PostgreSQL JSONB overlap (avoids asyncpg `?` placeholder crash)
        if skills:
            normalized = [s.strip().lower() for s in skills if s.strip()]
            if normalized:
                stmt = stmt.where(
                    Listing.skills_required.has_any(array(normalized))
                )

        if q and q.strip():
            pattern = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(
                    Listing.title.ilike(pattern),
                    Listing.description.ilike(pattern),
                )
            )

        if lat is not None and lng is not None:
            user_point = WKTElement(f"POINT({lng} {lat})", srid=4326)
            stmt = stmt.where(
                Listing.geo_point.is_not(None),
                ST_DWithin(Listing.geo_point, user_point, radius_km * 1000.0),
            )
            stmt = stmt.order_by(distance_expr.asc(), Listing.published_at.desc())
        else:
            stmt = stmt.order_by(
                Listing.boost_expires_at.desc().nulls_last(),
                Listing.published_at.desc().nulls_last(),
            )

        stmt = stmt.limit(limit).offset(offset)
        rows = (await self.db.execute(stmt)).all()

        listing_ids = [r[0].id for r in rows]
        applied_ids: set[UUID] = set()
        if viewer is not None and listing_ids:
            app_stmt = select(ApplicationProposal.listing_id).where(
                ApplicationProposal.talent_user_id == viewer.id,
                ApplicationProposal.listing_id.in_(listing_ids),
            )
            applied_ids = set((await self.db.execute(app_stmt)).scalars().all())

        results: list[ListingResponse] = []
        for row in rows:
            listing_obj: Listing = row[0]
            dist = (
                round(float(row[1]), 2)
                if (distance_expr is not None and row[1] is not None)
                else None
            )
            item = ListingResponse.model_validate(listing_obj)
            item.distance_km = dist
            item.has_applied = listing_obj.id in applied_ids
            results.append(item)

        return results

    async def get_listing_detail(
        self,
        listing_id: UUID,
        viewer: User | None = None,
        viewer_ip: str = "anon",
    ) -> ListingResponse:
        listing = await self.db.get(Listing, listing_id)
        if not listing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Listing not found.",
            )

        if listing.status != ListingStatusEnum.ACTIVE:
            if viewer is None or (listing.created_by != viewer.id and not viewer.is_super_admin):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Listing not found.",
                )

        viewer_identity = str(viewer.id) if viewer is not None else f"ip:{viewer_ip}"
        view_key = f"view:listing:{listing_id}:{viewer_identity}"
        if not await self.redis.exists(view_key):
            await self.redis.setex(view_key, 86400, "1")
            await self.db.execute(
                update(Listing)
                .where(Listing.id == listing_id)
                .values(views_count=Listing.views_count + 1)
            )
            await self.db.commit()
            await self.db.refresh(listing)

        applied = None
        if viewer is not None:
            applied = (
                await self.db.execute(
                    select(ApplicationProposal.id).where(
                        ApplicationProposal.listing_id == listing_id,
                        ApplicationProposal.talent_user_id == viewer.id,
                    )
                )
            ).scalar_one_or_none()

        resp = ListingResponse.model_validate(listing)
        resp.has_applied = applied is not None
        return resp

    async def update_listing(
        self,
        listing_id: UUID,
        actor: User,
        payload: ListingUpdateRequest,
    ) -> ListingResponse:
        listing = await self.db.get(Listing, listing_id)
        if not listing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Listing not found.",
            )

        publishing = payload.status == ListingStatusEnum.ACTIVE
        if listing.org_id:
            await self._verify_org_hiring_access(
                org_id=listing.org_id,
                user=actor,
                require_verified=publishing,
            )
        elif listing.created_by != actor.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to edit this gig.",
            )

        updates = payload.model_dump(exclude_unset=True)
        for field, value in updates.items():
            setattr(listing, field, value)

        if publishing and listing.published_at is None:
            listing.published_at = datetime.now(timezone.utc)

        await self.db.commit()
        await self.db.refresh(listing)
        return ListingResponse.model_validate(listing)

    async def convert_full_time_to_freelance(
        self,
        source_listing_id: UUID,
        actor: User,
        payload: HybridConvertRequest,
        ip_address: str,
    ) -> ListingResponse:
        source = await self.db.get(Listing, source_listing_id)
        if not source or not source.org_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Source job listing not found.",
            )

        if source.listing_type != ListingTypeEnum.FULL_TIME:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only FULL_TIME job requisitions can be converted into a Freelance Sprint.",
            )

        await self._verify_org_hiring_access(
            org_id=source.org_id,
            user=actor,
            require_verified=payload.publish_immediately,
        )

        now = datetime.now(timezone.utc)
        sprint_title = payload.sprint_title or f"{source.title} (Immediate Freelance Sprint)"
        sprint = Listing(
            org_id=source.org_id,
            created_by=actor.id,
            listing_type=ListingTypeEnum.FREELANCE_PROJECT,
            title=sprint_title,
            slug=_slugify(sprint_title),
            description=source.description,
            skills_required=source.skills_required,
            work_mode=WorkModeEnum.REMOTE,
            min_exp_months=source.min_exp_months,
            max_exp_months=source.max_exp_months,
            budget_type=payload.budget_type,
            budget_min_inr=payload.budget_min_inr,
            budget_max_inr=payload.budget_max_inr,
            openings_count=1,
            location_city=source.location_city,
            hybrid_converted_from_id=source.id,
            status=ListingStatusEnum.ACTIVE if payload.publish_immediately else ListingStatusEnum.DRAFT,
            published_at=now if payload.publish_immediately else None,
        )
        self.db.add(sprint)
        await self.db.flush()

        self.db.add(
            AuditLog(
                actor_user_id=actor.id,
                action="LISTING_HYBRID_CONVERTED",
                target_type="listings",
                target_id=sprint.id,
                metadata_json={"source_listing_id": str(source.id)},
                ip_address=ip_address,
            )
        )
        await self.db.commit()
        await self.db.refresh(sprint)
        return ListingResponse.model_validate(sprint)

    async def apply_or_bid(
        self,
        listing_id: UUID,
        talent: User,
        payload: ApplyProposalRequest,
    ) -> ApplicationProposalResponse:
        listing = await self.db.get(Listing, listing_id)
        if not listing or listing.status != ListingStatusEnum.ACTIVE:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Listing is not open for applications.",
            )

        if listing.created_by == talent.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You cannot apply or bid on your own listing.",
            )

        profile = await self.db.get(TalentProfile, talent.id)
        if not profile:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Complete your Talent Profile before applying or bidding.",
            )

        if listing.org_id and profile.blocked_employer_domains:
            org = await self.db.get(Organization, listing.org_id)
            blocked_domains = [d.lower() for d in profile.blocked_employer_domains]
            if org and org.domain.lower() in blocked_domains:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="This organization is in your blocked employer domains list.",
                )

        existing = (
            await self.db.execute(
                select(ApplicationProposal).where(
                    ApplicationProposal.listing_id == listing_id,
                    ApplicationProposal.talent_user_id == talent.id,
                )
            )
        ).scalar_one_or_none()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="You have already submitted an application or proposal for this listing.",
            )

        for q in listing.screening_questions or []:
            if q.get("required") and not payload.screening_answers.get(q["id"], "").strip():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Missing answer to required question: {q['question']}",
                )

        if listing.listing_type in (ListingTypeEnum.FULL_TIME, ListingTypeEnum.BLUE_COLLAR_QUICK):
            proposal_type = ProposalTypeEnum.JOB_APPLY
            bid_amount = payload.bid_amount_inr
        elif listing.listing_type == ListingTypeEnum.FREELANCE_PROJECT:
            if not payload.bid_amount_inr:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="bid_amount_inr is required when bidding on a Freelance Project.",
                )
            proposal_type = ProposalTypeEnum.FREELANCE_BID
            bid_amount = payload.bid_amount_inr
        else:
            tier = payload.selected_gig_tier or "BASIC"
            tier_obj = (listing.gig_packages or {}).get(tier)
            if not tier_obj:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Selected gig tier '{tier}' is not available on this gig.",
                )
            proposal_type = ProposalTypeEnum.GIG_ORDER
            bid_amount = tier_obj["price_inr"]

        proposal = ApplicationProposal(
            listing_id=listing_id,
            talent_user_id=talent.id,
            proposal_type=proposal_type,
            cover_note=payload.cover_note,
            screening_answers=payload.screening_answers,
            bid_amount_inr=bid_amount,
            estimated_days=payload.estimated_days,
            selected_gig_tier=payload.selected_gig_tier,
            snapshot_drive_url=profile.resume_drive_url,
            status=ApplicationStatusEnum.APPLIED,
        )
        self.db.add(proposal)
        await self.db.execute(
            update(Listing)
            .where(Listing.id == listing_id)
            .values(applications_count=Listing.applications_count + 1)
        )
        await self.db.commit()
        await self.db.refresh(proposal)
        return ApplicationProposalResponse.model_validate(proposal)

    async def list_my_applications(self, talent: User) -> list[ApplicationProposalResponse]:
        stmt = (
            select(ApplicationProposal)
            .where(ApplicationProposal.talent_user_id == talent.id)
            .order_by(ApplicationProposal.created_at.desc())
        )
        rows = (await self.db.execute(stmt)).scalars().all()
        return [ApplicationProposalResponse.model_validate(r) for r in rows]

    async def list_applicants_for_listing(
        self,
        listing_id: UUID,
        actor: User,
    ) -> list[ApplicationProposalResponse]:
        listing = await self.db.get(Listing, listing_id)
        if not listing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Listing not found.",
            )

        if listing.org_id:
            await self._verify_org_hiring_access(listing.org_id, actor, require_verified=False)
        elif listing.created_by != actor.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied.",
            )

        stmt = (
            select(ApplicationProposal)
            .where(ApplicationProposal.listing_id == listing_id)
            .order_by(ApplicationProposal.created_at.desc())
        )
        rows = (await self.db.execute(stmt)).scalars().all()
        return [ApplicationProposalResponse.model_validate(r) for r in rows]

    async def update_applicant_stage(
        self,
        listing_id: UUID,
        application_id: UUID,
        actor: User,
        payload: UpdateApplicationStageRequest,
        ip_address: str,
    ) -> ApplicationProposalResponse:
        listing = await self.db.get(Listing, listing_id)
        if not listing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Listing not found.",
            )

        if listing.org_id:
            await self._verify_org_hiring_access(listing.org_id, actor, require_verified=False)
        elif listing.created_by != actor.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied.",
            )

        proposal = await self.db.get(ApplicationProposal, application_id)
        if not proposal or proposal.listing_id != listing_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Application not found.",
            )

        prev_status = proposal.status
        proposal.status = payload.status
        if payload.employer_notes is not None:
            proposal.employer_notes = payload.employer_notes
        proposal.status_updated_by = actor.id
        proposal.status_updated_at = datetime.now(timezone.utc)

        self.db.add(
            AuditLog(
                actor_user_id=actor.id,
                action="ATS_STAGE_CHANGED",
                target_type="applications_proposals",
                target_id=proposal.id,
                metadata_json={
                    "listing_id": str(listing_id),
                    "from": prev_status.value,
                    "to": payload.status.value,
                },
                ip_address=ip_address,
            )
        )
        await self.db.commit()
        await self.db.refresh(proposal)
        return ApplicationProposalResponse.model_validate(proposal)