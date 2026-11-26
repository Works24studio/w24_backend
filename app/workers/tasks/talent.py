import asyncio
import logging
import uuid
import httpx

from app.core.database import AsyncSessionLocal
from app.modules.talent.models import ResumeLinkStatusEnum, TalentProfile
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


async def _check_and_update_drive_link(user_id_str: str, drive_url: str) -> str:
    status_result = ResumeLinkStatusEnum.UNCHECKED

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=10.0) as client:
            resp = await client.get(drive_url)
            final_host = resp.url.host or ""

            if "accounts.google.com" in final_host or resp.status_code in (401, 403):
                status_result = ResumeLinkStatusEnum.RESTRICTED_403
            elif resp.status_code == 200:
                status_result = ResumeLinkStatusEnum.ACCESSIBLE
            else:
                status_result = ResumeLinkStatusEnum.RESTRICTED_403
    except httpx.HTTPError as exc:
        logger.warning(f"Drive link network check failed for {user_id_str}: {exc}")
        return ResumeLinkStatusEnum.UNCHECKED.value

    async with AsyncSessionLocal() as session:
        profile = await session.get(TalentProfile, uuid.UUID(user_id_str))
        if profile and profile.resume_drive_url == drive_url:
            profile.resume_link_status = status_result
            await session.commit()

    return status_result.value


@celery_app.task(
    name="app.workers.tasks.talent.verify_drive_resume_link_task",
    queue="default",
    max_retries=2,
)
def verify_drive_resume_link_task(user_id_str: str, drive_url: str) -> str:
    return asyncio.run(_check_and_update_drive_link(user_id_str, drive_url))