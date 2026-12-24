"""Run a set of controls on one account and store what they report.

Each control runs on its own. One that fails is recorded as failed: its
previous findings stay as they are (never resolved on the strength of a run
that did not finish) and the others still run.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine.base import Check, CheckContext, CheckFailedError, FindingDraft
from app.checks.engine.normalizer import persist_drafts, sync_controls
from app.domain.findings_service import resolve_missing, utcnow
from app.domain.money import FxRates

logger = structlog.get_logger()


class ControlRunStatus(str, Enum):
    PASSED = "passed"  # ran completely; zero or more findings
    FAILED = "failed"  # could not run completely; proves nothing


@dataclass(frozen=True)
class ControlRun:
    control_id: str
    status: ControlRunStatus
    findings: int = 0
    error: str | None = None


@dataclass
class EngineRunResult:
    runs: list[ControlRun] = field(default_factory=list)
    resolved: int = 0

    @property
    def failed(self) -> list[ControlRun]:
        return [run for run in self.runs if run.status is ControlRunStatus.FAILED]

    @property
    def complete(self) -> bool:
        return not self.failed

    def error_summary(self, limit: int = 500) -> str | None:
        """Short, log-safe text for ``Scan.error_message``, or None when all ran."""
        if self.complete:
            return None
        parts = ", ".join(f"{run.control_id} ({run.error})" for run in self.failed)
        text = f"Controls that could not run: {parts}"
        return text if len(text) <= limit else text[: limit - 1] + "…"


def _error_code(exc: Exception) -> str:
    if isinstance(exc, CheckFailedError):
        return exc.code
    # Only the exception type: messages of unexpected errors may carry data.
    return type(exc).__name__


async def run_checks(
    db: AsyncSession,
    context: CheckContext,
    checks: Sequence[Check],
    fx: FxRates,
    now: datetime | None = None,
) -> EngineRunResult:
    """Run ``checks`` on the account of ``context``. Flushes, does not commit."""
    seen_at = now or utcnow()
    result = EngineRunResult()
    await sync_controls(db, checks)

    seen_keys: set[str] = set()
    passed_ids: list[str] = []
    for check in checks:
        control_id = check.spec.id
        failure: CheckFailedError | None = None
        try:
            try:
                drafts: Sequence[FindingDraft] = await check.run(context)
            except CheckFailedError as exc:
                if not exc.partial:
                    raise
                # Proven problems are kept; the control still counts as failed.
                failure, drafts = exc, exc.partial
            # A savepoint per control: if storing fails half-way, nothing of
            # this control is kept and the run counts as failed.
            async with db.begin_nested():
                stored = await persist_drafts(db, context, check.spec, drafts, fx, now=seen_at)
        except Exception as exc:  # noqa: BLE001 - every failure must be recorded, not raised
            code = _error_code(exc)
            logger.warning(
                "checks.control_failed",
                control_id=control_id,
                cloud_account_id=str(context.cloud_account_id),
                error=code,
            )
            result.runs.append(ControlRun(control_id, ControlRunStatus.FAILED, error=code))
            continue

        if failure is not None:
            logger.warning(
                "checks.control_incomplete",
                control_id=control_id,
                cloud_account_id=str(context.cloud_account_id),
                error=failure.code,
                findings=len(stored),
            )
            result.runs.append(
                ControlRun(
                    control_id, ControlRunStatus.FAILED, findings=len(stored), error=failure.code
                )
            )
            continue

        seen_keys.update(finding.dedup_key for finding in stored)
        passed_ids.append(control_id)
        result.runs.append(ControlRun(control_id, ControlRunStatus.PASSED, findings=len(stored)))

    # Only the controls that ran to the end can prove a problem is gone.
    resolved = await resolve_missing(
        db,
        organization_id=context.organization_id,
        cloud_account_id=context.cloud_account_id,
        seen_dedup_keys=seen_keys,
        control_ids=passed_ids,
        scan_complete=True,
        now=seen_at,
    )
    result.resolved = len(resolved)
    return result
