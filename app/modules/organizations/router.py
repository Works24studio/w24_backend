from uuid import UUID
from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.auth.dependencies import require_persona, require_super_admin
from app.modules.auth.models import PersonaEnum, User
from app.modules.organizations.dependencies import (
    get_current_org_membership,
    require_org_roles,
)
from app.modules.organizations.models import Organization, OrgMember, OrgRoleEnum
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
from app.modules.organizations.service import OrganizationService

router = APIRouter(prefix="/orgs", tags=["Organizations & Employer RBAC"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.post("", response_model=OrganizationDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_organization(
    payload: OrganizationCreateRequest,
    request: Request,
    current_user: User = Depends(require_persona(PersonaEnum.EMPLOYER)),
    db: AsyncSession = Depends(get_db),
):
    service = OrganizationService(db)
    return await service.create_organization(current_user, payload, _client_ip(request))


@router.get("/me", response_model=list[MyOrgSummaryResponse])
async def list_my_organizations(
    current_user: User = Depends(require_persona(PersonaEnum.EMPLOYER)),
    db: AsyncSession = Depends(get_db),
):
    service = OrganizationService(db)
    return await service.list_my_organizations(current_user)


@router.get("/{org_id}", response_model=OrganizationDetailResponse)
async def get_organization_detail(
    ctx: tuple[Organization, OrgMember] = Depends(get_current_org_membership),
    db: AsyncSession = Depends(get_db),
):
    org, member = ctx
    service = OrganizationService(db)
    return await service.get_organization_detail(org, member)


@router.patch("/{org_id}", response_model=OrganizationResponse)
async def update_organization(
    payload: OrganizationUpdateRequest,
    request: Request,
    ctx: tuple[Organization, OrgMember] = Depends(
        require_org_roles(OrgRoleEnum.ORG_OWNER, OrgRoleEnum.FINANCE)
    ),
    current_user: User = Depends(require_persona(PersonaEnum.EMPLOYER)),
    db: AsyncSession = Depends(get_db),
):
    org, _ = ctx
    service = OrganizationService(db)
    return await service.update_organization(org, current_user, payload, _client_ip(request))


@router.post("/{org_id}/members/invite", response_model=OrgMemberResponse, status_code=status.HTTP_201_CREATED)
async def invite_team_member(
    payload: InviteOrgMemberRequest,
    request: Request,
    ctx: tuple[Organization, OrgMember] = Depends(require_org_roles(OrgRoleEnum.ORG_OWNER)),
    current_user: User = Depends(require_persona(PersonaEnum.EMPLOYER)),
    db: AsyncSession = Depends(get_db),
):
    org, _ = ctx
    service = OrganizationService(db)
    return await service.invite_member(org, current_user, payload, _client_ip(request))


@router.post("/{org_id}/members/accept", response_model=OrgMemberResponse)
async def accept_team_invite(
    org_id: UUID,
    current_user: User = Depends(require_persona(PersonaEnum.EMPLOYER)),
    db: AsyncSession = Depends(get_db),
):
    service = OrganizationService(db)
    return await service.accept_invite(org_id, current_user)


@router.patch("/{org_id}/members/{member_id}", response_model=OrgMemberResponse)
async def update_team_member(
    member_id: UUID,
    payload: UpdateOrgMemberRequest,
    request: Request,
    ctx: tuple[Organization, OrgMember] = Depends(require_org_roles(OrgRoleEnum.ORG_OWNER)),
    current_user: User = Depends(require_persona(PersonaEnum.EMPLOYER)),
    db: AsyncSession = Depends(get_db),
):
    org, _ = ctx
    service = OrganizationService(db)
    return await service.update_member(org, member_id, current_user, payload, _client_ip(request))


@router.patch("/{org_id}/verify", response_model=OrganizationResponse)
async def admin_verify_organization(
    org_id: UUID,
    payload: VerifyOrganizationAdminRequest,
    request: Request,
    admin_user: User = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    service = OrganizationService(db)
    return await service.admin_verify_organization(org_id, admin_user, payload, _client_ip(request))