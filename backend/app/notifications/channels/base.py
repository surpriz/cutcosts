"""What a channel must do."""

from typing import Protocol

from app.notifications.content import Message


class DeliveryError(RuntimeError):
    """The message did not leave. It will be tried again."""


class Channel(Protocol):
    async def send(self, address: str, message: Message) -> None:
        """Send ``message`` to ``address``, or raise ``DeliveryError``."""
        ...
