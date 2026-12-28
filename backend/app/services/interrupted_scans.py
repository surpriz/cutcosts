"""Close the scans whose worker disappeared while it was running them.

A worker that is killed (restart, crash, lack of memory) cannot say so. Its
scan would stay "in progress" for ever, and the customer would wait for it.
"""

from datetime import datetime

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.findings_service import utcnow
from app.models.scan import Scan, ScanStatus

logger = structlog.get_logger(__name__)

# The scans page recognises this text to translate it (ScanIssueNotice.tsx).
INTERRUPTED_MESSAGE = "Interrupted on our side before the end. Please run the scan again."


async def fail_interrupted_scans(db: AsyncSession, started_before: datetime) -> int:
    """Mark as failed every scan still running that started before a date.

    Maintenance of the platform, on purpose across organizations. The caller
    picks a date from which no worker can still be running such a scan.
    """
    scans = (
        await db.scalars(
            select(Scan).where(
                Scan.status == ScanStatus.IN_PROGRESS.value,
                Scan.started_at < started_before,
                Scan.is_demo.is_(False),
            )
        )
    ).all()
    for scan in scans:
        scan.status = ScanStatus.FAILED.value
        scan.error_message = INTERRUPTED_MESSAGE
        scan.completed_at = utcnow()
        logger.warning("scan.interrupted", scan_id=str(scan.id))
    await db.commit()
    return len(scans)
