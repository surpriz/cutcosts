"""What can be announced."""

from enum import Enum


class EventType(str, Enum):
    NEW_FINDINGS = "new_findings"
    SNOOZE_EXPIRED = "snooze_expired"
    WEEKLY_DIGEST = "weekly_digest"
    # Asks an outside address whether it wants the alerts. Not an alert itself.
    CONFIRM_ADDRESS = "confirm_address"
    # Sent when a chat channel is connected or tested. Never queued.
    TEST = "test"


# The kinds a recipient can turn off, and the column that holds the choice.
PREFERENCE_COLUMNS: dict[EventType, str] = {
    EventType.NEW_FINDINGS: "wants_new_findings",
    EventType.SNOOZE_EXPIRED: "wants_snooze_expired",
    EventType.WEEKLY_DIGEST: "wants_weekly_digest",
}


class ChannelName(str, Enum):
    EMAIL = "email"
    SLACK = "slack"
    TEAMS = "teams"


class ChatStatus(str, Enum):
    CONNECTED = "connected"
    # Refused the last message: its alerts go to the owners until a test passes.
    BROKEN = "broken"


class DeliveryStatus(str, Enum):
    PENDING = "pending"
    SENT = "sent"
    SKIPPED = "skipped"  # nothing left to say, or no longer allowed
    FAILED = "failed"
