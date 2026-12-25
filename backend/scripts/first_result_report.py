"""Print the measured time to first result, customer by customer (V0-14).

Reads the database only. Run it where DATABASE_URL points to it, for example
inside the backend container:

    python scripts/first_result_report.py              # every customer
    python scripts/first_result_report.py --steps      # plus the steps of each first scan
"""

import argparse
import asyncio
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.database import AsyncSessionLocal  # noqa: E402
from app.models.cloud_account import CloudAccount  # noqa: E402
from app.models.organization import Organization  # noqa: E402
from app.models.scan import Scan  # noqa: E402
from app.services.first_result import (  # noqa: E402
    FIRST_RESULT_TARGET_SECONDS,
    first_result_timeline,
)


def _show(seconds: float | None) -> str:
    return "not measured" if seconds is None else f"{seconds:.1f} s"


def _print_steps(scan: Scan) -> None:
    timings = sorted(scan.step_timings or [], key=lambda t: -t["seconds"])
    print(f"  scan {scan.id} ({scan.status}), worker busy {_show(scan.duration_seconds)}")
    for timing in timings:
        flag = "" if timing["ok"] else "  FAILED"
        print(
            f"    {timing['seconds']:8.1f} s  at {timing['start']:7.1f}  "
            f"{timing['step']}  {timing['region'] or '-'}{flag}"
        )


async def main(show_steps: bool) -> None:
    async with AsyncSessionLocal() as db:
        organizations = (
            (
                await db.execute(
                    select(Organization.id)
                    .where(Organization.is_demo.is_(False))
                    .order_by(Organization.created_at)
                )
            )
            .scalars()
            .all()
        )
        delays: list[float] = []
        for organization_id in organizations:
            timeline = await first_result_timeline(db, organization_id)
            print(f"\n{organization_id}")
            for start, end, seconds in timeline.steps():
                print(f"  {start:>18} -> {end:<18} {_show(seconds)}")
            delay = timeline.seconds_between("scan_requested_at", "first_finding_at")
            print(f"  scan requested -> first finding: {_show(delay)}")
            if delay is not None:
                delays.append(delay)
            if show_steps:
                scans = await db.execute(
                    select(Scan)
                    .join(CloudAccount, CloudAccount.id == Scan.cloud_account_id)
                    .where(CloudAccount.organization_id == organization_id)
                    .order_by(Scan.created_at)
                    .limit(1)
                )
                for scan in scans.scalars():
                    _print_steps(scan)

    print(f"\nMeasured customers: {len(delays)} of {len(organizations)}")
    if delays:
        within = sum(delay < FIRST_RESULT_TARGET_SECONDS for delay in delays)
        print(f"Median {statistics.median(delays):.1f} s, max {max(delays):.1f} s")
        print(f"Under {FIRST_RESULT_TARGET_SECONDS} s: {within} of {len(delays)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--steps", action="store_true", help="show each step of the first scan")
    asyncio.run(main(parser.parse_args().steps))
