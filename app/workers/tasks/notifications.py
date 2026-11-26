import asyncio
import html
import logging
import uuid
import httpx
import redis.asyncio as aioredis

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.modules.auth.models import User
from app.modules.messaging.models import ConversationThread, Message
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


async def _dispatch_unread_message_email(
    message_id_str: str,
    recipient_user_id_str: str,
) -> str:
    msg_id = uuid.UUID(message_id_str)
    recipient_id = uuid.UUID(recipient_user_id_str)

    async with AsyncSessionLocal() as session:
        message = await session.get(Message, msg_id)
        if not message or message.is_read:
            return "SKIPPED_ALREADY_READ"

        thread = await session.get(ConversationThread, message.thread_id)
        recipient = await session.get(User, recipient_id)
        sender = await session.get(User, message.sender_user_id) if message.sender_user_id else None

        if not thread or not recipient or not recipient.is_active:
            return "SKIPPED_INVALID_TARGET"

        # 30-minute per-thread email digest throttle in Redis
        r = aioredis.from_url(settings.REDIS_URL)
        try:
            throttle_key = f"rl:email:thread:{thread.id}:{recipient.id}"
            if await r.exists(throttle_key):
                return "SKIPPED_THROTTLED"
            await r.setex(throttle_key, 1800, "1")
        finally:
            await r.aclose()

        sender_name = html.escape(sender.full_name if sender else "Works24 Member")
        safe_subject = html.escape(thread.subject)
        safe_preview = html.escape(message.body[:220])
        inbox_url = f"{settings.FRONTEND_URL.rstrip('/')}/inbox/{thread.id}"

        if not settings.RESEND_API_KEY or settings.RESEND_API_KEY.startswith("re_dev_placeholder"):
            logger.info(
                f"[DEV UNREAD MESSAGE EMAIL] To: {recipient.email} | From: {sender_name} | "
                f"Subject: {thread.subject} | Preview: {message.body[:100]}"
            )
            return "DEV_LOGGED"

        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {settings.RESEND_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "from": settings.RESEND_FROM_EMAIL,
                    "to": [recipient.email],
                    "subject": f"New message from {sender_name} — {thread.subject}",
                    "html": f"""
                    <div style="font-family:sans-serif;background:#F8FAFC;padding:32px 16px;color:#061B3A;">
                      <div style="max-width:520px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;border-radius:14px;padding:28px;">
                        <p style="font-size:12px;font-weight:700;letter-spacing:1px;color:#C59B43;text-transform:uppercase;margin:0 0 8px;">
                          WORKS24 • DEAL ROOM ALERT
                        </p>
                        <h2 style="margin:0 0 12px;font-size:20px;color:#061B3A;">
                          {sender_name} sent you a message
                        </h2>
                        <p style="margin:0 0 14px;font-size:13px;color:#64748B;">
                          Re: <strong>{safe_subject}</strong>
                        </p>
                        <div style="background:#F1F5F9;border-left:4px solid #061B3A;padding:12px 16px;border-radius:6px;margin-bottom:20px;font-size:14px;color:#1E293B;">
                          "{safe_preview}"
                        </div>
                        <a href="{inbox_url}" style="display:inline-block;background:#061B3A;color:#FFFFFF;text-decoration:none;padding:12px 22px;border-radius:999px;font-size:14px;font-weight:600;">
                          Reply in Works24 Inbox →
                        </a>
                      </div>
                    </div>
                    """,
                },
            )
            resp.raise_for_status()
            return "SENT_RESEND"


@celery_app.task(
    name="app.workers.tasks.notifications.send_unread_message_email_task",
    queue="default",
    max_retries=2,
)
def send_unread_message_email_task(message_id_str: str, recipient_user_id_str: str) -> str:
    return asyncio.run(_dispatch_unread_message_email(message_id_str, recipient_user_id_str))