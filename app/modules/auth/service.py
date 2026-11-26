import logging
import time
import uuid
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException, status
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import (
    create_access_token,
    generate_numeric_otp,
    generate_opaque_token,
    hash_password,
    sha256_hex,
    verify_password,
)
from app.modules.auth.models import AuditLog, PersonaEnum, User
from app.modules.auth.schemas import FREE_EMAIL_DOMAINS, SendOTPRequest, VerifyOTPRequest

logger = logging.getLogger(__name__)


class AuthService:
    def __init__(self, db: AsyncSession, redis: Redis):
        self.db = db
        self.redis = redis

    async def _write_audit(
        self,
        action: str,
        actor_user_id: uuid.UUID | None = None,
        target_type: str | None = None,
        target_id: uuid.UUID | None = None,
        metadata: dict | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        log = AuditLog(
            actor_user_id=actor_user_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata_json=metadata or {},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        self.db.add(log)

    async def _dispatch_otp_email(self, email: str, otp: str, purpose: str) -> None:
        if not settings.RESEND_API_KEY or settings.RESEND_API_KEY.startswith("re_dev_placeholder"):
            logger.warning(f"[DEV EMAIL OTP] To: {email} | Purpose: {purpose} | OTP: {otp}")
            return

        subject_map = {
            "LOGIN": f"{otp} is your Works24 login code",
            "REGISTER": f"{otp} — Verify your Works24 account",
            "RESET_PASSWORD": f"{otp} — Reset your Works24 password",
        }

        html_body = f"""
        <div style="font-family:Inter,Arial,sans-serif;max-width:480px;margin:0 auto;padding:28px;border:1px solid #E2E8F0;border-radius:12px;">
          <h2 style="color:#061B3A;margin:0 0 12px;">Works24 Verification Code</h2>
          <p style="color:#334155;font-size:14px;line-height:1.5;">
            Use the one-time code below to complete your <strong>{purpose.replace('_', ' ').title()}</strong> request. It expires in 5 minutes.
          </p>
          <div style="margin:24px 0;padding:16px;background:#F8FAFC;border:1px dashed #C59B43;border-radius:8px;text-align:center;">
            <span style="font-size:28px;font-weight:800;letter-spacing:6px;color:#061B3A;">{otp}</span>
          </div>
          <p style="color:#64748B;font-size:12px;">If you did not request this code, you can safely ignore this email.</p>
        </div>
        """

        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {settings.RESEND_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "from": settings.RESEND_FROM_EMAIL,
                    "to": [email],
                    "subject": subject_map.get(purpose, f"{otp} is your Works24 code"),
                    "html": html_body,
                },
            )
            if resp.status_code >= 400:
                logger.error(f"Resend API failed ({resp.status_code}): {resp.text}")
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Failed to dispatch verification email. Check Resend API configuration.",
                )

    async def send_email_otp(
        self,
        payload: SendOTPRequest,
        ip_address: str,
        user_agent: str | None = None,
    ) -> None:
        email = str(payload.email).lower()

        # 1. Rate-limit per email (3 per 10 mins) and per IP (10 per 1 hr)
        email_rl_key = f"rl:otp:email:{email}"
        ip_rl_key = f"rl:otp:ip:{ip_address}"

        email_count = await self.redis.incr(email_rl_key)
        if email_count == 1:
            await self.redis.expire(email_rl_key, 600)
        if email_count > settings.OTP_MAX_PER_EMAIL_10M:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many OTP requests for this email. Please wait 10 minutes.",
            )

        ip_count = await self.redis.incr(ip_rl_key)
        if ip_count == 1:
            await self.redis.expire(ip_rl_key, 3600)
        if ip_count > settings.OTP_MAX_PER_IP_1H:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many OTP requests from this network. Try again later.",
            )

        # 2. Validate account existence for RESET_PASSWORD
        stmt = select(User).where(User.email == email)
        existing_user = (await self.db.execute(stmt)).scalar_one_or_none()

        if payload.purpose == "RESET_PASSWORD" and not existing_user:
            return

        # 3. Store hashed OTP in Redis with 5-minute TTL
        otp = generate_numeric_otp(6)
        otp_key = f"otp:email:{payload.purpose}:{email}"
        await self.redis.hset(
            otp_key,
            mapping={
                "code_hash": sha256_hex(otp),
                "attempts": "0",
            },
        )
        await self.redis.expire(otp_key, settings.OTP_EXPIRY_SECONDS)

        # 4. Dispatch OTP email directly via Resend API
        await self._dispatch_otp_email(email=email, otp=otp, purpose=payload.purpose)

        await self._write_audit(
            action="AUTH_OTP_SENT",
            actor_user_id=existing_user.id if existing_user else None,
            metadata={"email": email, "purpose": payload.purpose},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await self.db.commit()

    async def verify_email_otp(
        self,
        payload: VerifyOTPRequest,
        ip_address: str,
        user_agent: str | None = None,
    ) -> tuple[User, str, str, str]:
        email = str(payload.email).lower()
        otp_key = f"otp:email:{payload.purpose}:{email}"

        stored = await self.redis.hgetall(otp_key)
        if not stored:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="OTP expired or not requested. Please request a new code.",
            )

        attempts = int(stored.get("attempts", 0))
        if attempts >= 5:
            await self.redis.delete(otp_key)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Maximum OTP attempts exceeded. Request a new code.",
            )

        if stored.get("code_hash") != sha256_hex(payload.otp):
            await self.redis.hincrby(otp_key, "attempts", 1)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid verification code.",
            )

        # OTP valid -> consume immediately
        await self.redis.delete(otp_key)

        stmt = select(User).where(User.email == email)
        user = (await self.db.execute(stmt)).scalar_one_or_none()

        if not user:
            if payload.purpose == "RESET_PASSWORD":
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")

            if payload.intended_persona == PersonaEnum.EMPLOYER:
                domain = email.split("@")[-1]
                if domain in FREE_EMAIL_DOMAINS:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Employer onboarding requires a corporate email domain.",
                    )

            derived_name = payload.full_name or email.split("@")[0].replace(".", " ").title()
            user = User(
                email=email,
                full_name=derived_name,
                password_hash=hash_password(payload.new_password) if payload.new_password else None,
                is_email_verified=True,
                active_persona=payload.intended_persona,
                is_freelancer_enabled=(payload.intended_persona == PersonaEnum.FREELANCER),
                is_employer_enabled=(payload.intended_persona == PersonaEnum.EMPLOYER),
                last_login_at=datetime.now(timezone.utc),
            )
            self.db.add(user)
            await self.db.flush()
            audit_action = "AUTH_USER_REGISTERED"
        else:
            if not user.is_active:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account suspended.")
            user.is_email_verified = True
            user.last_login_at = datetime.now(timezone.utc)
            if payload.new_password:
                user.password_hash = hash_password(payload.new_password)
            audit_action = "AUTH_LOGIN_OTP"

        access_token, refresh_token, session_id = await self._issue_session_tokens(
            user=user, ip_address=ip_address, user_agent=user_agent
        )
        await self._write_audit(
            action=audit_action,
            actor_user_id=user.id,
            metadata={"persona": user.active_persona.value},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await self.db.commit()
        return user, access_token, refresh_token, session_id

    async def login_with_password(
        self,
        email: str,
        password: str,
        ip_address: str,
        user_agent: str | None = None,
    ) -> tuple[User, str, str, str]:
        normalized = email.strip().lower()
        stmt = select(User).where(User.email == normalized)
        user = (await self.db.execute(stmt)).scalar_one_or_none()

        if not user or not user.password_hash or not verify_password(password, user.password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )

        if not user.is_active:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account suspended.")

        user.last_login_at = datetime.now(timezone.utc)
        access_token, refresh_token, session_id = await self._issue_session_tokens(
            user=user, ip_address=ip_address, user_agent=user_agent
        )
        await self._write_audit(
            action="AUTH_LOGIN_PASSWORD",
            actor_user_id=user.id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await self.db.commit()
        return user, access_token, refresh_token, session_id

    async def _issue_session_tokens(
        self,
        user: User,
        ip_address: str,
        user_agent: str | None = None,
    ) -> tuple[str, str, str]:
        session_id = str(uuid.uuid4())
        raw_refresh = generate_opaque_token()
        session_key = f"session:{user.id}:{session_id}"

        await self.redis.hset(
            session_key,
            mapping={
                "token_hash": sha256_hex(raw_refresh),
                "device": (user_agent or "Unknown Device")[:180],
                "ip": ip_address,
                "created_at": str(int(time.time())),
            },
        )
        await self.redis.expire(session_key, settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400)

        access_token, _ = create_access_token(
            user_id=user.id,
            persona=user.active_persona.value,
            is_super_admin=user.is_super_admin,
        )
        return access_token, raw_refresh, session_id

    async def rotate_refresh_session(
        self,
        user_id: uuid.UUID,
        session_id: str,
        raw_refresh_token: str,
        ip_address: str,
        user_agent: str | None = None,
    ) -> tuple[User, str, str, str]:
        session_key = f"session:{user_id}:{session_id}"
        session_data = await self.redis.hgetall(session_key)

        if not session_data:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired or revoked.")

        if session_data.get("token_hash") != sha256_hex(raw_refresh_token):
            async for k in self.redis.scan_iter(f"session:{user_id}:*"):
                await self.redis.delete(k)
            await self._write_audit(
                action="AUTH_TOKEN_THEFT_DETECTED",
                actor_user_id=user_id,
                metadata={"compromised_session_id": session_id},
                ip_address=ip_address,
                user_agent=user_agent,
            )
            await self.db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Security alert: Session token reuse detected. All sessions revoked.",
            )

        user = await self.db.get(User, user_id)
        if not user or not user.is_active:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User unavailable.")

        new_refresh = generate_opaque_token()
        await self.redis.hset(
            session_key,
            mapping={
                "token_hash": sha256_hex(new_refresh),
                "ip": ip_address,
                "rotated_at": str(int(time.time())),
            },
        )
        await self.redis.expire(session_key, settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400)

        new_access, _ = create_access_token(
            user_id=user.id,
            persona=user.active_persona.value,
            is_super_admin=user.is_super_admin,
        )
        return user, new_access, new_refresh, session_id

    async def switch_persona(
        self,
        user: User,
        target_persona: PersonaEnum,
        ip_address: str,
        user_agent: str | None = None,
    ) -> tuple[User, str]:
        if target_persona == PersonaEnum.ADMIN and not user.is_super_admin:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required.")

        if target_persona == PersonaEnum.EMPLOYER:
            domain = user.email.split("@")[-1]
            if domain in FREE_EMAIL_DOMAINS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Cannot switch to Employer persona with a free email domain.",
                )
            user.is_employer_enabled = True

        if target_persona == PersonaEnum.FREELANCER:
            user.is_freelancer_enabled = True

        previous = user.active_persona
        user.active_persona = target_persona

        await self._write_audit(
            action="PERSONA_SWITCHED",
            actor_user_id=user.id,
            metadata={"from": previous.value, "to": target_persona.value},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        await self.db.commit()

        new_access, _ = create_access_token(
            user_id=user.id,
            persona=user.active_persona.value,
            is_super_admin=user.is_super_admin,
        )
        return user, new_access