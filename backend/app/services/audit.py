"""Audit trail of sensitive actions (account connection, role change, export...)."""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.organization import AuditLog

# Keys that must never reach the audit trail, whatever the caller passes.
_FORBIDDEN_KEY_PARTS = ("secret", "password", "token", "credential", "private_key", "access_key")

ACCOUNT_CONNECTED = "cloud_account.connected"
ACCOUNT_DELETED = "cloud_account.deleted"
ACCOUNT_CONNECTION_REFUSED = "cloud_account.connection_refused"
ACCOUNT_ROLE_ISSUED = "cloud_account.role_issued"  # ExternalId issued, role pending
ACCOUNT_CONSENT_REQUESTED = "cloud_account.consent_requested"  # Azure, app not accepted yet
ACCOUNT_CONSENT_RECEIVED = "cloud_account.consent_received"
ACCOUNT_SECRET_REMOVED = "cloud_account.secret_removed"  # legacy keys erased after a reconnection
ACCOUNT_VERIFICATION_FAILED = "cloud_account.verification_failed"
ACTIONS_LISTED = "action.listed"
FINDINGS_LISTED = "finding.listed"
FINDING_VIEWED = "finding.viewed"
FINDING_STATUS_CHANGED = "finding.status_changed"
FINDING_SNOOZE_EXPIRED = "finding.snooze_expired"
RESOURCE_CORRECTED = "resource.corrected"
REPORT_REQUESTED = "report.requested"
REPORT_GENERATED = "report.generated"
REPORT_DOWNLOADED = "report.downloaded"
REPORT_EMAILED = "report.emailed"
REPORT_SETTINGS_CHANGED = "report.settings_changed"
REPORT_UNSUBSCRIBED = "report.unsubscribed"
NOTIFICATION_RULE_CREATED = "notification_rule.created"
NOTIFICATION_RULE_DELETED = "notification_rule.deleted"
NOTIFICATION_CONFIRMATION_SENT = "notification_recipient.confirmation_sent"
NOTIFICATION_ADDRESS_CONFIRMED = "notification_recipient.confirmed"
NOTIFICATION_UNSUBSCRIBED = "notification_recipient.unsubscribed"
NOTIFICATION_PREFERENCES_CHANGED = "notification_recipient.preferences_changed"
CHAT_CHANNEL_CONNECTED = "chat_channel.connected"
CHAT_CHANNEL_TESTED = "chat_channel.tested"
CHAT_CHANNEL_BROKEN = "chat_channel.broken"
CHAT_CHANNEL_DISCONNECTED = "chat_channel.disconnected"
SERVICE_TOKEN_ADDED = "service_token.added"
SERVICE_TOKEN_USED = "service_token.used"
SERVICE_TOKEN_ROTATED = "service_token.rotated"
SERVICE_TOKEN_REVOKED = "service_token.revoked"

SCHEDULER_ACTOR = "system:scheduler"
SCAN_ACTOR = "system:scan"
REPORT_ACTOR = "system:report"


def _scrub(details: dict[str, Any] | None) -> dict[str, Any] | None:
    if not details:
        return None
    return {
        key: value
        for key, value in details.items()
        if not any(part in key.lower() for part in _FORBIDDEN_KEY_PARTS)
    }


async def record(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    actor: str,
    action: str,
    target: str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    """Add an audit entry to the session. The caller commits."""
    entry = AuditLog(
        organization_id=organization_id,
        actor=actor,
        action=action,
        target=target,
        details=_scrub(details),
    )
    db.add(entry)
    await db.flush()
    return entry
