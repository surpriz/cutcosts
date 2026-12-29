"""Celery application configuration."""

import asyncio

from celery import Celery
from celery.schedules import crontab
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings

# Create Celery application
celery_app = Celery(
    "cloudwaste",
    broker=str(settings.REDIS_URL),
    backend=str(settings.REDIS_URL),
    include=["app.workers.tasks", "app.workers.ml_tasks", "app.workers.report_tasks"],
)

# Celery configuration
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=3600,  # 1 hour max per task
    task_soft_time_limit=3300,  # 55 minutes soft limit
    worker_prefetch_multiplier=1,  # Fetch one task at a time
    worker_max_tasks_per_child=50,  # Restart worker after 50 tasks
    beat_schedule_filename="/tmp/celerybeat-schedule",  # Celery Beat schedule file
)


# Celery Beat schedule
# Check every hour if any accounts need to be scanned based on their schedule
celery_app.conf.beat_schedule = {
    "check-scheduled-scans": {
        "task": "app.workers.tasks.check_and_trigger_scheduled_scans",
        "schedule": crontab(minute=0),  # Every hour at minute 0
    },
    "cleanup-unverified-accounts": {
        "task": "app.workers.tasks.cleanup_unverified_accounts",
        "schedule": crontab(hour=3, minute=0),  # Every day at 3:00 AM UTC
    },
    "refresh-fx-rates": {
        "task": "app.workers.tasks.refresh_fx_rates",
        "schedule": crontab(hour=15, minute=30),  # ECB publishes around 16:00 CET
    },
    "wake-expired-snoozes": {
        "task": "app.workers.tasks.wake_expired_snoozes",
        "schedule": crontab(minute="*/15"),  # Every 15 minutes
    },
    "send-notifications": {
        "task": "app.workers.tasks.send_notifications",
        "schedule": crontab(minute="*/5"),  # Every 5 minutes
    },
    "queue-weekly-digests": {
        "task": "app.workers.tasks.queue_weekly_digests",
        # Monday morning. Several tries, one email: a worker may be restarting.
        "schedule": crontab(day_of_week="mon", hour="7-9", minute=0),
    },
    "close-interrupted-scans": {
        "task": "app.workers.tasks.close_interrupted_scans",
        "schedule": crontab(minute="*/15"),  # Every 15 minutes
    },
    "refresh-demo-data": {
        "task": "app.workers.tasks.refresh_demo_data",
        "schedule": crontab(hour=3, minute=30),  # Every day at 3:30 AM UTC
    },
    "send-monthly-reports": {
        # Five days, so a stopped worker or a mail failure on the 1st is caught
        # up. A report already sent is left alone.
        "task": "app.workers.report_tasks.send_monthly_reports",
        "schedule": crontab(day_of_month="1-5", hour=7, minute=0),
    },
    "update-pricing-cache": {
        "task": "app.workers.tasks.update_pricing_cache",
        "schedule": crontab(hour=2, minute=0),  # Every day at 2:00 AM UTC
    },
    "cleanup-old-ml-data": {
        "task": "app.workers.ml_tasks.cleanup_old_ml_data",
        "schedule": crontab(hour=4, minute=0),  # Every day at 4:00 AM UTC (3-year retention)
    },
}

if __name__ == "__main__":
    celery_app.start()
