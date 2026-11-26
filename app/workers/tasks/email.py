import logging
import httpx
from app.core.config import settings
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    name="app.workers.tasks.email.send_otp_email_task",
    queue="critical_email",
    autoretry_for=(httpx.HTTPError,),
    retry_backoff=True,
    max_retries=3,
)
def send_otp_email_task(email: str, otp: str, purpose: str) -> bool:
    if not settings.RESEND_API_KEY or settings.RESEND_API_KEY.startswith("re_dev_placeholder"):
        logger.warning(f"[DEV EMAIL OTP] To: {email} | Purpose: {purpose} | OTP: {otp}")
        return True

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

    with httpx.Client(timeout=8.0) as client:
        resp = client.post(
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
        resp.raise_for_status()
    return True