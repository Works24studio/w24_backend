from uuid import UUID
from fastapi import APIRouter, Depends, Query, Request, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.redis import get_redis
from app.modules.auth.dependencies import (
    get_current_user,
    get_optional_current_user,
    require_persona,
)
from app.modules.auth.models import PersonaEnum, User
from app.modules.listings.models import ListingTypeEnum, WorkModeEnum
from app.modules.listings.schemas import (
    ApplicationProposalResponse,
    ApplyProposalRequest,
    HybridConvertRequest,
    ListingCreateRequest,
    ListingResponse,
    ListingUpdateRequest,
    UpdateApplicationStageRequest,
)
from app.modules.listings.service import ListingService

router = APIRouter(prefix="/listings", tags=["Unified Listings, Geo-Jobs & ATS"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.post("", response_model=ListingResponse, status_code=status.HTTP_201_CREATED)
async def create_listing(
    payload: ListingCreateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = ListingService(db, redis)
    return await service.create_listing(current_user, payload, _client_ip(request))


@router.get("", response_model=list[ListingResponse])
async def search_listings(
    q: str | None = Query(default=None, max_length=120),
    listing_type: ListingTypeEnum | None = None,
    city: str | None = None,
    work_mode: WorkModeEnum | None = None,
    skills: list[str] | None = Query(default=None),
    min_budget: int | None = Query(default=None, ge=0),
    lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    lng: float | None = Query(default=None, ge=-180.0, le=180.0),
    radius_km: int = Query(default=25, ge=1, le=200),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = ListingService(db, redis)
    return await service.search_listings(
        viewer=current_user,
        q=q,
        listing_type=listing_type,
        city=city,
        work_mode=work_mode,
        skills=skills,
        min_budget=min_budget,
        lat=lat,
        lng=lng,
        radius_km=radius_km,
        limit=limit,
        offset=offset,
    )


@router.get("/me/applications", response_model=list[ApplicationProposalResponse])
async def get_my_applications(
    current_user: User = Depends(require_persona(PersonaEnum.CANDIDATE, PersonaEnum.FREELANCER)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = ListingService(db, redis)
    return await service.list_my_applications(current_user)


@router.get("/{listing_id}", response_model=ListingResponse)
async def get_listing_detail(
    listing_id: UUID,
    request: Request,
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = ListingService(db, redis)
    return await service.get_listing_detail(
        listing_id=listing_id,
        viewer=current_user,
        viewer_ip=_client_ip(request),
    )


@router.patch("/{listing_id}", response_model=ListingResponse)
async def update_listing(
    listing_id: UUID,
    payload: ListingUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = ListingService(db, redis)
    return await service.update_listing(listing_id, current_user, payload)


@router.post(
    "/{listing_id}/convert-to-freelance",
    response_model=ListingResponse,
    status_code=status.HTTP_201_CREATED,
)
async def convert_job_to_freelance_sprint(
    listing_id: UUID,
    payload: HybridConvertRequest,
    request: Request,
    current_user: User = Depends(require_persona(PersonaEnum.EMPLOYER)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = ListingService(db, redis)
    return await service.convert_full_time_to_freelance(
        listing_id, current_user, payload, _client_ip(request)
    )


@router.post(
    "/{listing_id}/apply",
    response_model=ApplicationProposalResponse,
    status_code=status.HTTP_201_CREATED,
)
async def apply_or_bid_on_listing(
    listing_id: UUID,
    payload: ApplyProposalRequest,
    current_user: User = Depends(require_persona(PersonaEnum.CANDIDATE, PersonaEnum.FREELANCER)),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = ListingService(db, redis)
    return await service.apply_or_bid(listing_id, current_user, payload)


@router.get("/{listing_id}/applicants", response_model=list[ApplicationProposalResponse])
async def list_listing_applicants(
    listing_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = ListingService(db, redis)
    return await service.list_applicants_for_listing(listing_id, current_user)


@router.patch("/{listing_id}/applicants/{application_id}", response_model=ApplicationProposalResponse)
async def update_applicant_kanban_stage(
    listing_id: UUID,
    application_id: UUID,
    payload: UpdateApplicationStageRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = ListingService(db, redis)
    return await service.update_applicant_stage(
        listing_id, application_id, current_user, payload, _client_ip(request)
    )