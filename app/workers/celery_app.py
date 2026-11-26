from celery import Celery
from app.core.config import settings

celery_app = Celery(
    "works24_workers",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=["app.workers.tasks.email", "app.workers.tasks.talent","app.workers.tasks.notifications"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Kolkata",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    task_default_queue="default",
    task_routes={
        "app.workers.tasks.email.*": {"queue": "critical_email"},
        "app.workers.tasks.search.*": {"queue": "search_sync"},
        "app.workers.tasks.ai.*": {"queue": "ai_resume_parser"},
    },
)