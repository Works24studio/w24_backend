from uuid import UUID
from fastapi import APIRouter, Depends, Request, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.redis import get_redis
from app.modules.auth.dependencies import require_persona
from app.modules.auth.models import PersonaEnum, User
from app.modules.organizations.dependencies import (
    get_current_org_membership,
    require_org_roles,
    require_verified_org,
)
from app.modules.organizations.models import Organization, OrgMember, OrgRoleEnum
from app.modules.search.schemas import (
    ResdexSearchRequest,
    ResdexSearchResponse,
    SavedSearchCreateRequest,
    SavedSearchResponse,
    UnlockTalentPIIRequest,
    UnlockTalentPIIResponse,
)
from app.modules.search.service import SearchService

router = APIRouter(prefix="/search", tags=["Resdex Talent Search & PII Unlocks"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.post("/orgs/{org_id}/talent", response_model=ResdexSearchResponse)
async def resdex_search_talent(
    payload: ResdexSearchRequest,
    verified_ctx: tuple[Organization, OrgMember] = Depends(require_verified_org),
    role_ctx: tuple[Organization, OrgMember] = Depends(
        require_org_roles(OrgRoleEnum.ORG_OWNER, OrgRoleEnum.HIRING_MANAGER, OrgRoleEnum.RECRUITER)
    ),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    org, _ = verified_ctx
    service = SearchService(db, redis)
    return await service.search_talent(org, payload)


@router.post("/orgs/{org_id}/talent/{talent_user_id}/unlock", response_model=UnlockTalentPIIResponse)
async def unlock_candidate_pii(
    talent_user_id: UUID,
    payload: UnlockTalentPIIRequest,
    request: Request,
    verified_ctx: tuple[Organization, OrgMember] = Depends(require_verified_org),
    role_ctx: tuple[Organization, OrgMember] = Depends(
        require_org_roles(OrgRoleEnum.ORG_OWNER, OrgRoleEnum.HIRING_MANAGER, OrgRoleEnum.RECRUITER)
    ),
    current_user: User = Depends(require_persona(PersonaEnum.EMPLOYER)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    org, _ = verified_ctx
    service = SearchService(db, redis)
    return await service.unlock_talent_pii(
        org, current_user, talent_user_id, payload, _client_ip(request)
    )


@router.get("/orgs/{org_id}/unlocked", response_model=list[UnlockTalentPIIResponse])
async def list_unlocked_candidates(
    verified_ctx: tuple[Organization, OrgMember] = Depends(require_verified_org),
    role_ctx: tuple[Organization, OrgMember] = Depends(
        require_org_roles(OrgRoleEnum.ORG_OWNER, OrgRoleEnum.HIRING_MANAGER, OrgRoleEnum.RECRUITER)
    ),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    org, _ = verified_ctx
    service = SearchService(db, redis)
    return await service.list_unlocked_talent(org)


@router.post("/orgs/{org_id}/saved", response_model=SavedSearchResponse, status_code=status.HTTP_201_CREATED)
async def create_saved_talent_search(
    payload: SavedSearchCreateRequest,
    verified_ctx: tuple[Organization, OrgMember] = Depends(require_verified_org),
    role_ctx: tuple[Organization, OrgMember] = Depends(
        require_org_roles(OrgRoleEnum.ORG_OWNER, OrgRoleEnum.HIRING_MANAGER, OrgRoleEnum.RECRUITER)
    ),
    current_user: User = Depends(require_persona(PersonaEnum.EMPLOYER)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    org, _ = verified_ctx
    service = SearchService(db, redis)
    return await service.save_search(org, current_user, payload)


@router.get("/orgs/{org_id}/saved", response_model=list[SavedSearchResponse])
async def list_saved_talent_searches(
    ctx: tuple[Organization, OrgMember] = Depends(get_current_org_membership),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    org, _ = ctx
    service = SearchService(db, redis)
    return await service.list_saved_searches(org)