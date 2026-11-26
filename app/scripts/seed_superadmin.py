import asyncio
import sys
from sqlalchemy import select

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.core.security import hash_password
from app.modules.auth.models import AuditLog, PersonaEnum, User


async def seed_superadmin() -> None:
    if not settings.SUPERADMIN_EMAIL or not settings.SUPERADMIN_PASSWORD:
        print("ERROR: SUPERADMIN_EMAIL and SUPERADMIN_PASSWORD must be set in .env")
        sys.exit(1)

    email = settings.SUPERADMIN_EMAIL.strip().lower()
    full_name = (settings.SUPERADMIN_FULL_NAME or "Works24 Super Admin").strip()

    async with AsyncSessionLocal() as session:
        stmt = select(User).where(User.email == email)
        existing = (await session.execute(stmt)).scalar_one_or_none()

        if existing:
            existing.is_super_admin = True
            existing.is_email_verified = True
            existing.is_active = True
            existing.active_persona = PersonaEnum.ADMIN
            existing.password_hash = hash_password(settings.SUPERADMIN_PASSWORD)
            action = "SUPERADMIN_UPDATED"
            admin_user = existing
        else:
            admin_user = User(
                email=email,
                full_name=full_name,
                password_hash=hash_password(settings.SUPERADMIN_PASSWORD),
                is_email_verified=True,
                active_persona=PersonaEnum.ADMIN,
                is_freelancer_enabled=True,
                is_employer_enabled=True,
                is_super_admin=True,
                is_active=True,
            )
            session.add(admin_user)
            await session.flush()
            action = "SUPERADMIN_SEEDED"

        session.add(
            AuditLog(
                actor_user_id=admin_user.id,
                action=action,
                target_type="users",
                target_id=admin_user.id,
                metadata_json={"email": email, "source": "cli_seed_script"},
            )
        )
        await session.commit()
        print(f"SUCCESS [{action}]: {email} (user_id={admin_user.id})")


if __name__ == "__main__":
    asyncio.run(seed_superadmin())