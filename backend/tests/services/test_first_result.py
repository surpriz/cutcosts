"""The time to first result comes from recorded milestones only (V0-14)."""

from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.cloud_account import CloudAccount
from app.models.organization import AuditLog
from app.models.scan import Scan
from app.services import audit
from app.services.first_result import first_result_timeline
from tests.factories import Tenant, make_tenant

START = datetime(2026, 12, 25, 10, 0)


def _at(minutes: float) -> datetime:
    return START + timedelta(minutes=minutes)


def _log(
    tenant: Tenant, action: str, minutes: float, target: str | None = None, **details: int
) -> AuditLog:
    return AuditLog(
        organization_id=tenant.organization.id,
        actor="user",
        action=action,
        target=target,
        details=details or None,
        at=_at(minutes),
    )


async def test_timeline_goes_from_sign_up_to_first_display(db_session: AsyncSession) -> None:
    tenant = await make_tenant(db_session, "a@example.com")
    other = await make_tenant(db_session, "b@example.com")
    tenant.user.created_at = START
    account = str(tenant.account.id)
    db_session.add_all(
        [
            _log(tenant, audit.ACCOUNT_ROLE_ISSUED, 1, account),
            _log(tenant, audit.ACCOUNT_CONNECTED, 3, account),
            Scan(
                cloud_account_id=tenant.account.id,
                created_at=_at(4),
                started_at=_at(4.5),
                first_finding_at=_at(6),
                completed_at=_at(9),
            ),
            # An empty screen and another tenant's screen do not count.
            _log(tenant, audit.ACTIONS_LISTED, 6.1, returned=0),
            _log(other, audit.ACTIONS_LISTED, 6.2, returned=3),
            _log(tenant, audit.ACTIONS_LISTED, 6.5, returned=2),
        ]
    )
    await db_session.commit()

    timeline = await first_result_timeline(db_session, tenant.organization.id)

    assert timeline.seconds_between("signed_up_at", "first_displayed_at") == 6.5 * 60
    assert timeline.seconds_between("scan_requested_at", "first_finding_at") == 120
    assert timeline.seconds_between("role_issued_at", "connected_at") == 120


async def test_azure_is_measured_on_its_own_scan(db_session: AsyncSession) -> None:
    tenant = await make_tenant(db_session, "a@example.com")
    azure = CloudAccount(
        user_id=tenant.user.id,
        organization_id=tenant.organization.id,
        provider="azure",
        account_name="azure",
        account_identifier="sub",
        connection_method="app_consent",
    )
    db_session.add(azure)
    await db_session.flush()
    db_session.add_all(
        [
            Scan(cloud_account_id=tenant.account.id, created_at=_at(1), first_finding_at=_at(9)),
            _log(tenant, audit.ACCOUNT_CONSENT_REQUESTED, 10, str(azure.id)),
            _log(tenant, audit.ACCOUNT_CONNECTED, 14, str(azure.id)),
            Scan(cloud_account_id=azure.id, created_at=_at(15), first_finding_at=_at(15.5)),
        ]
    )
    await db_session.commit()

    timeline = await first_result_timeline(db_session, tenant.organization.id, "azure")

    assert timeline.seconds_between("role_issued_at", "connected_at") == 240
    assert timeline.seconds_between("scan_requested_at", "first_finding_at") == 30


async def test_missing_milestones_are_not_estimated(db_session: AsyncSession) -> None:
    tenant = await make_tenant(db_session, "a@example.com")
    db_session.add(Scan(cloud_account_id=tenant.account.id, completed_at=_at(9)))
    await db_session.commit()

    timeline = await first_result_timeline(db_session, tenant.organization.id)

    assert timeline.first_finding_at is None
    assert timeline.first_displayed_at is None
    assert timeline.seconds_between("connected_at", "scan_completed_at") is None


async def test_an_account_never_scanned_does_not_hide_the_others(db_session: AsyncSession) -> None:
    """Found on staging: the scans of the first account had been deleted."""
    tenant = await make_tenant(db_session, "a@example.com")
    tenant.account.created_at = _at(0)
    second = CloudAccount(
        user_id=tenant.user.id,
        organization_id=tenant.organization.id,
        client_id=tenant.client.id,
        provider="aws",
        account_name="second",
        account_identifier="210987654321",
        connection_method="role",
        created_at=_at(10),
    )
    db_session.add(second)
    await db_session.flush()
    db_session.add_all(
        [
            _log(tenant, audit.ACCOUNT_ROLE_ISSUED, 11, str(second.id)),
            _log(tenant, audit.ACCOUNT_CONNECTED, 12, str(second.id)),
            Scan(cloud_account_id=second.id, created_at=_at(13), first_finding_at=_at(14)),
        ]
    )
    await db_session.commit()

    timeline = await first_result_timeline(db_session, tenant.organization.id)

    assert timeline.seconds_between("scan_requested_at", "first_finding_at") == 60
    assert timeline.seconds_between("role_issued_at", "connected_at") == 60
