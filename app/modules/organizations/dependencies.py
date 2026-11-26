from uuid import UUID
from fastapi import Depends, HTTPException, Path, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.auth.dependencies import require_persona
from app.modules.auth.models import PersonaEnum, User
from app.modules.organizations.models import (
    Organization,
    OrgMember,
    OrgMemberStatusEnum,
    OrgRoleEnum,
    OrgVerificationStatusEnum,
)


async def get_current_org_membership(
    org_id: UUID = Path(...),
    current_user: User = Depends(require_persona(PersonaEnum.EMPLOYER)),
    db: AsyncSession = Depends(get_db),
) -> tuple[Organization, OrgMember]:
    org = await db.get(Organization, org_id)
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found.")

    stmt = select(OrgMember).where(
        OrgMember.org_id == org_id,
        OrgMember.user_id == current_user.id,
        OrgMember.status == OrgMemberStatusEnum.ACTIVE,
    )
    member = (await db.execute(stmt)).scalar_one_or_none()
    if not member:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have an active seat in this organization.",
        )

    return org, member


def require_org_roles(*allowed_roles: OrgRoleEnum):
    async def _guard(
        ctx: tuple[Organization, OrgMember] = Depends(get_current_org_membership),
    ) -> tuple[Organization, OrgMember]:
        org, member = ctx
        if member.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires organization role: {[r.value for r in allowed_roles]}",
            )
        return org, member

    return _guard


async def require_verified_org(
    ctx: tuple[Organization, OrgMember] = Depends(get_current_org_membership),
) -> tuple[Organization, OrgMember]:
    org, member = ctx
    if org.verification_status != OrgVerificationStatusEnum.VERIFIED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Organization verification status is '{org.verification_status.value}'. "
            "Complete GSTIN/CIN verification before performing this action.",
        )
    return org, member