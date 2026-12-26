"""Run a set of controls on one account and store what they report.

Each control runs on its own. One that fails is recorded as failed: its
previous findings stay as they are (never resolved on the strength of a run
that did not finish) and the others still run.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine.base import Check, CheckContext, CheckFailedError, FindingDraft
from app.checks.engine.normalizer import persist_drafts, sync_controls
from app.core.concurrency import GLOBAL_LANE, RegionLanes, as_they_finish
from app.core.config import settings
from app.domain.findings_service import resolve_missing, utcnow
from app.domain.money import FxRates
from app.domain.scan_timing import ScanTimer
from app.models.finding import Finding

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


OnControl = Callable[[ControlRun], Awaitable[None]]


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


@dataclass(frozen=True)
class _Inspection:
    """What a control saw. With ``error`` set, the drafts are only a part of it."""

    check: Check
    drafts: Sequence[FindingDraft] = ()
    error: Exception | None = None


async def _inspect(
    check: Check, context: CheckContext, lanes: RegionLanes, timer: ScanTimer
) -> _Inspection:
    step = f"control.{check.spec.id}"

    async def visit(lane: str, scope: CheckContext) -> _Inspection:
        async def work() -> _Inspection:
            region = lane if lane != GLOBAL_LANE else None
            try:
                with timer.step(step, region):
                    return _Inspection(check, await check.run(scope))
            except CheckFailedError as exc:
                return _Inspection(check, exc.partial, exc)
            except Exception as exc:  # noqa: BLE001 - recorded as a failed control
                return _Inspection(check, (), exc)

        return await lanes.run(lane, work)

    if not (check.per_region and context.regions):
        return await visit(GLOBAL_LANE, context)

    visits = await asyncio.gather(
        *(visit(region, replace(context, regions=(region,))) for region in context.regions)
    )
    # One region that could not be read makes the control incomplete; the
    # problems proven in the others are kept.
    return _Inspection(
        check,
        [draft for visited in visits for draft in visited.drafts],
        next((visited.error for visited in visits if visited.error), None),
    )


async def run_checks(
    db: AsyncSession,
    context: CheckContext,
    checks: Sequence[Check],
    fx: FxRates,
    now: datetime | None = None,
    timer: ScanTimer | None = None,
    lanes: RegionLanes | None = None,
    on_control: OnControl | None = None,
) -> EngineRunResult:
    """Run ``checks`` on the account of ``context``. Flushes, does not commit.

    Controls read AWS concurrently, within ``lanes``; ``db`` is only used here,
    one control at a time. ``on_control`` is awaited after each control is
    stored: the caller can commit there to show findings before the end.
    """
    seen_at = now or utcnow()
    timer = timer or ScanTimer()
    lanes = lanes or RegionLanes(settings.SCAN_REGION_CONCURRENCY)
    await sync_controls(db, checks)

    runs: dict[str, ControlRun] = {}
    seen_keys: set[str] = set()
    async for inspection in as_they_finish(
        _inspect(check, context, lanes, timer) for check in checks
    ):
        spec = inspection.check.spec
        error = _error_code(inspection.error) if inspection.error else None
        stored: Sequence[Finding] = ()
        if inspection.drafts or error is None:
            try:
                # A savepoint per control: if storing fails half-way, nothing of
                # this control is kept and the run counts as failed.
                async with db.begin_nested():
                    stored = await persist_drafts(
                        db, context, spec, inspection.drafts, fx, now=seen_at
                    )
            except Exception as exc:  # noqa: BLE001 - every failure must be recorded, not raised
                error = _error_code(exc)

        if error is not None:
            logger.warning(
                "checks.control_failed",
                control_id=spec.id,
                cloud_account_id=str(context.cloud_account_id),
                error=error,
                findings=len(stored),
            )
        seen_keys.update(finding.dedup_key for finding in stored)
        run = ControlRun(
            spec.id,
            ControlRunStatus.FAILED if error else ControlRunStatus.PASSED,
            findings=len(stored),
            error=error,
        )
        runs[spec.id] = run
        if on_control is not None:
            await on_control(run)

    result = EngineRunResult(runs=[runs[check.spec.id] for check in checks])
    # Only the controls that ran to the end can prove a problem is gone.
    resolved = await resolve_missing(
        db,
        organization_id=context.organization_id,
        cloud_account_id=context.cloud_account_id,
        seen_dedup_keys=seen_keys,
        control_ids=[
            run.control_id for run in result.runs if run.status is ControlRunStatus.PASSED
        ],
        scan_complete=True,
        now=seen_at,
    )
    result.resolved = len(resolved)
    return result
