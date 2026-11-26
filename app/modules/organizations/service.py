from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import AuditLog, User
from app.modules.auth.schemas import FREE_EMAIL_DOMAINS
from app.modules.organizations.models import (
    Organization,
    OrgMember,
    OrgMemberStatusEnum,
    OrgRoleEnum,
    OrgVerificationStatusEnum,
)
from app.modules.organizations.schemas import (
    InviteOrgMemberRequest,
    MyOrgSummaryResponse,
    OrganizationCreateRequest,
    OrganizationDetailResponse,
    OrganizationResponse,
    OrganizationUpdateRequest,
    OrgMemberResponse,
    UpdateOrgMemberRequest,
    VerifyOrganizationAdminRequest,
)


class OrganizationService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_organization(
        self,
        creator: User,
        payload: OrganizationCreateRequest,
        ip_address: str,
    ) -> OrganizationDetailResponse:
        domain = creator.email.split("@")[-1].strip().lower()
        if domain in FREE_EMAIL_DOMAINS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Organizations can only be registered using a verified corporate email domain.",
            )

        existing = (
            await self.db.execute(select(Organization).where(Organization.domain == domain))
        ).scalar_one_or_none()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"An organization for '{domain}' already exists ({existing.legal_name}). "
                "Ask your workspace owner to invite your email.",
            )

        now = datetime.now(timezone.utc)
        org = Organization(
            legal_name=payload.legal_name.strip(),
            brand_name=payload.brand_name.strip() if payload.brand_name else None,
            domain=domain,
            website_url=payload.website_url,
            industry=payload.industry,
            company_size=payload.company_size,
            headquarters_city=payload.headquarters_city,
            about=payload.about,
            gstin=payload.gstin,
            cin=payload.cin,
            verification_status=OrgVerificationStatusEnum.PENDING,
            created_by=creator.id,
        )
        self.db.add(org)

        try:
            await self.db.flush()
        except IntegrityError:
            await self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An organization with this domain, GSTIN, or CIN is already registered.",
            )

        owner_member = OrgMember(
            org_id=org.id,
            user_id=creator.id,
            invited_email=creator.email.lower(),
            role=OrgRoleEnum.ORG_OWNER,
            status=OrgMemberStatusEnum.ACTIVE,
            invited_by=creator.id,
            joined_at=now,
        )
        self.db.add(owner_member)

        self.db.add(
            AuditLog(
                actor_user_id=creator.id,
                action="ORG_CREATED",
                target_type="organizations",
                target_id=org.id,
                metadata_json={"domain": domain, "gstin": payload.gstin, "cin": payload.cin},
                ip_address=ip_address,
            )
        )
        await self.db.commit()
        await self.db.refresh(org)
        await self.db.refresh(owner_member)

        return OrganizationDetailResponse(
            **OrganizationResponse.model_validate(org).model_dump(),
            active_seats_used=1,
            members=[OrgMemberResponse.model_validate(owner_member)],
            my_role=OrgRoleEnum.ORG_OWNER,
        )

    async def list_my_organizations(self, user: User) -> list[MyOrgSummaryResponse]:
        stmt = (
            select(Organization, OrgMember)
            .join(OrgMember, OrgMember.org_id == Organization.id)
            .where(
                (OrgMember.user_id == user.id) | (OrgMember.invited_email == user.email.lower()),
                OrgMember.status.in_([OrgMemberStatusEnum.ACTIVE, OrgMemberStatusEnum.INVITED]),
            )
            .order_by(Organization.created_at.desc())
        )
        rows = (await self.db.execute(stmt)).all()
        return [
            MyOrgSummaryResponse(
                org=OrganizationResponse.model_validate(org),
                membership_id=member.id,
                role=member.role,
                status=member.status,
            )
            for org, member in rows
        ]

    async def get_organization_detail(
        self,
        org: Organization,
        caller_member: OrgMember,
    ) -> OrganizationDetailResponse:
        members = (
            await self.db.execute(
                select(OrgMember)
                .where(OrgMember.org_id == org.id)
                .order_by(OrgMember.created_at.asc())
            )
        ).scalars().all()

        active_count = sum(1 for m in members if m.status != OrgMemberStatusEnum.SUSPENDED)
        return OrganizationDetailResponse(
            **OrganizationResponse.model_validate(org).model_dump(),
            active_seats_used=active_count,
            members=[OrgMemberResponse.model_validate(m) for m in members],
            my_role=caller_member.role,
        )

    async def update_organization(
        self,
        org: Organization,
        actor: User,
        payload: OrganizationUpdateRequest,
        ip_address: str,
    ) -> OrganizationResponse:
        updates = payload.model_dump(exclude_unset=True)
        statutory_changed = any(k in updates for k in ("gstin", "cin"))

        for field, value in updates.items():
            setattr(org, field, value)

        # Re-queue for review if statutory tax IDs were modified
        if statutory_changed and org.verification_status == OrgVerificationStatusEnum.REJECTED:
            org.verification_status = OrgVerificationStatusEnum.PENDING

        self.db.add(
            AuditLog(
                actor_user_id=actor.id,
                action="ORG_UPDATED",
                target_type="organizations",
                target_id=org.id,
                metadata_json={"updated_fields": list(updates.keys())},
                ip_address=ip_address,
            )
        )
        try:
            await self.db.commit()
        except IntegrityError:
            await self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Another organization already holds this GSTIN or CIN.",
            )

        await self.db.refresh(org)
        return OrganizationResponse.model_validate(org)

    async def invite_member(
        self,
        org: Organization,
        inviter: User,
        payload: InviteOrgMemberRequest,
        ip_address: str,
    ) -> OrgMemberResponse:
        target_email = str(payload.email).strip().lower()
        target_domain = target_email.split("@")[-1]

        if target_domain != org.domain:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invited teammates must use an official '@{org.domain}' corporate email.",
            )

        seat_count_stmt = select(func.count(OrgMember.id)).where(
            OrgMember.org_id == org.id,
            OrgMember.status.in_([OrgMemberStatusEnum.ACTIVE, OrgMemberStatusEnum.INVITED]),
        )
        used_seats = (await self.db.execute(seat_count_stmt)).scalar_one()
        if used_seats >= org.max_seats:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Seat limit reached ({org.max_seats}/{org.max_seats}). Upgrade plan or suspend an inactive seat.",
            )

        existing_member = (
            await self.db.execute(
                select(OrgMember).where(
                    OrgMember.org_id == org.id,
                    OrgMember.invited_email == target_email,
                )
            )
        ).scalar_one_or_none()
        if existing_member:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This email already has an active or pending seat in the organization.",
            )

        existing_user = (
            await self.db.execute(select(User).where(User.email == target_email))
        ).scalar_one_or_none()

        member = OrgMember(
            org_id=org.id,
            user_id=existing_user.id if existing_user else None,
            invited_email=target_email,
            role=payload.role,
            status=OrgMemberStatusEnum.INVITED,
            invited_by=inviter.id,
        )
        self.db.add(member)
        await self.db.flush()

        self.db.add(
            AuditLog(
                actor_user_id=inviter.id,
                action="ORG_MEMBER_INVITED",
                target_type="org_members",
                target_id=member.id,
                metadata_json={"org_id": str(org.id), "invited_email": target_email, "role": payload.role.value},
                ip_address=ip_address,
            )
        )
        await self.db.commit()
        await self.db.refresh(member)
        return OrgMemberResponse.model_validate(member)

    async def accept_invite(self, org_id: UUID, user: User) -> OrgMemberResponse:
        stmt = select(OrgMember).where(
            OrgMember.org_id == org_id,
            OrgMember.invited_email == user.email.lower(),
            OrgMember.status == OrgMemberStatusEnum.INVITED,
        )
        member = (await self.db.execute(stmt)).scalar_one_or_none()
        if not member:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No pending organization invite found for your email.",
            )

        member.user_id = user.id
        member.status = OrgMemberStatusEnum.ACTIVE
        member.joined_at = datetime.now(timezone.utc)
        user.is_employer_enabled = True

        await self.db.commit()
        await self.db.refresh(member)
        return OrgMemberResponse.model_validate(member)

    async def update_member(
        self,
        org: Organization,
        member_id: UUID,
        actor: User,
        payload: UpdateOrgMemberRequest,
        ip_address: str,
    ) -> OrgMemberResponse:
        target = await self.db.get(OrgMember, member_id)
        if not target or target.org_id != org.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization member not found.")

        # Prevent removing or suspending the final ORG_OWNER
        if target.role == OrgRoleEnum.ORG_OWNER and (
            (payload.role and payload.role != OrgRoleEnum.ORG_OWNER)
            or payload.status == OrgMemberStatusEnum.SUSPENDED
        ):
            owner_count = (
                await self.db.execute(
                    select(func.count(OrgMember.id)).where(
                        OrgMember.org_id == org.id,
                        OrgMember.role == OrgRoleEnum.ORG_OWNER,
                        OrgMember.status == OrgMemberStatusEnum.ACTIVE,
                    )
                )
            ).scalar_one()
            if owner_count <= 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Cannot demote or suspend the last active Organization Owner.",
                )

        if payload.role is not None:
            target.role = payload.role
        if payload.status is not None:
            target.status = payload.status

        self.db.add(
            AuditLog(
                actor_user_id=actor.id,
                action="ORG_MEMBER_UPDATED",
                target_type="org_members",
                target_id=target.id,
                metadata_json=payload.model_dump(exclude_none=True, mode="json"),
                ip_address=ip_address,
            )
        )
        await self.db.commit()
        await self.db.refresh(target)
        return OrgMemberResponse.model_validate(target)

    async def admin_verify_organization(
        self,
        org_id: UUID,
        admin_user: User,
        payload: VerifyOrganizationAdminRequest,
        ip_address: str,
    ) -> OrganizationResponse:
        org = await self.db.get(Organization, org_id)
        if not org:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found.")

        org.verification_status = payload.verification_status
        org.verification_notes = payload.verification_notes
        if payload.max_seats is not None:
            org.max_seats = payload.max_seats

        if payload.verification_status == OrgVerificationStatusEnum.VERIFIED:
            org.verified_at = datetime.now(timezone.utc)
            org.verified_by = admin_user.id

        self.db.add(
            AuditLog(
                actor_user_id=admin_user.id,
                action="ORG_VERIFICATION_UPDATED",
                target_type="organizations",
                target_id=org.id,
                metadata_json={
                    "status": payload.verification_status.value,
                    "notes": payload.verification_notes,
                    "gstin": org.gstin,
                },
                ip_address=ip_address,
            )
        )
        await self.db.commit()
        await self.db.refresh(org)
        return OrganizationResponse.model_validate(org)