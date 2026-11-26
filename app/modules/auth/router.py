import time
import uuid
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.redis import get_redis
from app.modules.auth.dependencies import get_current_token_payload, get_current_user
from app.modules.auth.models import User
from app.modules.auth.schemas import (
    PasswordLoginRequest,
    SendOTPRequest,
    SessionInfo,
    SwitchPersonaRequest,
    TokenResponse,
    UserPublic,
    VerifyOTPRequest,
)
from app.modules.auth.service import AuthService

router = APIRouter(prefix="/auth", tags=["Authentication & Sessions"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _set_refresh_cookie(response: Response, user_id: uuid.UUID, session_id: str, refresh_token: str) -> None:
    cookie_value = f"{user_id}:{session_id}:{refresh_token}"
    response.set_cookie(
        key="w24_refresh",
        value=cookie_value,
        httponly=True,
        secure=(settings.ENVIRONMENT == "production"),
        samesite="lax",
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        path="/api/v1/auth",
    )


@router.post("/otp/send", status_code=status.HTTP_202_ACCEPTED)
async def send_otp(
    payload: SendOTPRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = AuthService(db, redis)
    await service.send_email_otp(
        payload=payload,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    return {"success": True, "message": "Verification code dispatched to your email."}


@router.post("/otp/verify", response_model=TokenResponse)
async def verify_otp(
    payload: VerifyOTPRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = AuthService(db, redis)
    user, access_token, refresh_token, session_id = await service.verify_email_otp(
        payload=payload,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    _set_refresh_cookie(response, user.id, session_id, refresh_token)
    return TokenResponse(
        access_token=access_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        session_id=session_id,
        user=UserPublic.model_validate(user),
    )


@router.post("/login/password", response_model=TokenResponse)
async def password_login(
    payload: PasswordLoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = AuthService(db, redis)
    user, access_token, refresh_token, session_id = await service.login_with_password(
        email=str(payload.email),
        password=payload.password,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    _set_refresh_cookie(response, user.id, session_id, refresh_token)
    return TokenResponse(
        access_token=access_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        session_id=session_id,
        user=UserPublic.model_validate(user),
    )


@router.post("/token/refresh", response_model=TokenResponse)
async def refresh_tokens(
    request: Request,
    response: Response,
    w24_refresh: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    if not w24_refresh:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh cookie missing.")

    try:
        user_id_str, session_id, raw_refresh = w24_refresh.split(":", 2)
        user_id = uuid.UUID(user_id_str)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed refresh cookie.")

    service = AuthService(db, redis)
    user, new_access, new_refresh, session_id = await service.rotate_refresh_session(
        user_id=user_id,
        session_id=session_id,
        raw_refresh_token=raw_refresh,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    _set_refresh_cookie(response, user.id, session_id, new_refresh)
    return TokenResponse(
        access_token=new_access,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        session_id=session_id,
        user=UserPublic.model_validate(user),
    )


@router.post("/logout")
async def logout(
    response: Response,
    w24_refresh: str | None = Cookie(default=None),
    payload: dict = Depends(get_current_token_payload),
    redis: Redis = Depends(get_redis),
):
    # Blacklist current access token JTI until its natural expiry
    jti = payload.get("jti")
    exp = payload.get("exp", 0)
    remaining_ttl = max(1, exp - int(time.time()))
    if jti:
        await redis.setex(f"blacklist:jti:{jti}", remaining_ttl, "1")

    if w24_refresh and ":" in w24_refresh:
        parts = w24_refresh.split(":", 2)
        if len(parts) == 3:
            await redis.delete(f"session:{parts[0]}:{parts[1]}")

    response.delete_cookie(key="w24_refresh", path="/api/v1/auth")
    return {"success": True, "message": "Logged out cleanly."}


@router.post("/logout-all")
async def logout_all_devices(
    response: Response,
    current_user: User = Depends(get_current_user),
    payload: dict = Depends(get_current_token_payload),
    redis: Redis = Depends(get_redis),
):
    jti = payload.get("jti")
    exp = payload.get("exp", 0)
    if jti:
        await redis.setex(f"blacklist:jti:{jti}", max(1, exp - int(time.time())), "1")

    async for key in redis.scan_iter(f"session:{current_user.id}:*"):
        await redis.delete(key)

    response.delete_cookie(key="w24_refresh", path="/api/v1/auth")
    return {"success": True, "message": "All active device sessions terminated."}


@router.get("/me", response_model=UserPublic)
async def get_me(current_user: User = Depends(get_current_user)):
    return UserPublic.model_validate(current_user)


@router.post("/persona/switch", response_model=dict)
async def switch_active_persona(
    body: SwitchPersonaRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    service = AuthService(db, redis)
    user, new_access = await service.switch_persona(
        user=current_user,
        target_persona=body.target_persona,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    return {
        "access_token": new_access,
        "token_type": "bearer",
        "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "user": UserPublic.model_validate(user),
    }


@router.get("/sessions", response_model=list[SessionInfo])
async def list_active_sessions(
    w24_refresh: str | None = Cookie(default=None),
    current_user: User = Depends(get_current_user),
    redis: Redis = Depends(get_redis),
):
    current_sid = w24_refresh.split(":", 2)[1] if (w24_refresh and ":" in w24_refresh) else ""
    sessions: list[SessionInfo] = []

    async for key in redis.scan_iter(f"session:{current_user.id}:*"):
        sid = key.split(":")[-1]
        data = await redis.hgetall(key)
        if data:
            sessions.append(
                SessionInfo(
                    session_id=sid,
                    device=data.get("device", "Unknown"),
                    ip=data.get("ip", "unknown"),
                    created_at=data.get("created_at", "0"),
                    is_current=(sid == current_sid),
                )
            )
    return sessions