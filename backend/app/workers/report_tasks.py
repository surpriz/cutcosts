"""Tasks of the monthly executive report (V1-03)."""

import asyncio
import uuid
from collections.abc import Coroutine
from typing import Any

from app.services import executive_report
from app.workers import tasks
from app.workers.celery_app import celery_app


def _run(work: Coroutine[Any, Any, dict[str, Any]]) -> dict[str, Any]:
    """Run on the loop of the worker, the one its database connections belong to."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(work)


@celery_app.task(name="app.workers.report_tasks.generate_report")  # type: ignore[misc]
def generate_report(report_id: str, send: bool = False) -> dict[str, Any]:
    """Build one report, and email it to the owners when ``send`` is set."""
    return _run(_generate_report(uuid.UUID(report_id), send))


async def _generate_report(report_id: uuid.UUID, send: bool) -> dict[str, Any]:
    async with tasks.AsyncSessionLocal() as db:
        return await executive_report.generate(report_id, db, send=send)


@celery_app.task(name="app.workers.report_tasks.send_monthly_reports")  # type: ignore[misc]
def send_monthly_reports() -> dict[str, Any]:
    """Start the reports of the last closed month, and drop those kept too long."""
    return _run(_send_monthly_reports())


async def _send_monthly_reports() -> dict[str, Any]:
    async with tasks.AsyncSessionLocal() as db:
        due = await executive_report.monthly_reports(db)
        deleted = await executive_report.delete_old_reports(db)
    for report_id in due:
        generate_report.delay(str(report_id), send=True)
    return {"started": len(due), "deleted": deleted}
