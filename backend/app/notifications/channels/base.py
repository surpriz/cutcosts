"""What a channel must do."""

from typing import Protocol

from app.notifications.content import Message


class DeliveryError(RuntimeError):
    """The message did not leave. It will be tried again."""


class ChannelGoneError(DeliveryError):
    """This destination no longer takes messages. Trying again is useless."""


class Channel(Protocol):
    async def send(self, address: str, message: Message) -> None:
        """Send ``message`` to ``address``, or raise ``DeliveryError``.

        For Slack and Teams the address is the webhook URL, a secret: it must
        not appear in a log, an error or the text of an exception.
        """
        ...
