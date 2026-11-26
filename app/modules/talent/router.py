from uuid import UUID
from fastapi import APIRouter, Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.redis import get_redis
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.talent.schemas import (
    FreelancerKYCRequest,
    FreelancerModeRequest,
    TalentFullResponse,
    TalentMaskedPreviewResponse,
    TalentProfileUpsertRequest,
)
from app.modules.talent.service import TalentService

router = APIRouter(prefix="/talent", tags=["Talent & Freelancer Profiles"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.get("/me", response_model=TalentFullResponse)
async def get_my_talent_profile(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = TalentService(db, redis)
    return await service.get_or_create_profile(current_user)


@router.put("/me", response_model=TalentFullResponse)
async def upsert_my_talent_profile(
    payload: TalentProfileUpsertRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = TalentService(db, redis)
    return await service.upsert_profile(current_user, payload)


@router.post("/me/freelancer-mode", response_model=TalentFullResponse)
async def set_freelancer_mode(
    payload: FreelancerModeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = TalentService(db, redis)
    return await service.configure_freelancer_mode(current_user, payload)


@router.post("/me/bump-freshness")
async def bump_my_freshness(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = TalentService(db, redis)
    return await service.bump_freshness(current_user)


@router.post("/me/kyc", response_model=TalentFullResponse)
async def submit_freelancer_kyc(
    payload: FreelancerKYCRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = TalentService(db, redis)
    return await service.submit_kyc(current_user, payload, _client_ip(request))


@router.get("/{user_id}/preview", response_model=TalentMaskedPreviewResponse)
async def get_talent_masked_preview(
    user_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = TalentService(db, redis)
    return await service.get_masked_preview(user_id, current_user)