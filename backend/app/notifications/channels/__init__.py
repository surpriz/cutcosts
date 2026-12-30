"""How a message leaves. A new channel is one class and one line here."""

from app.notifications.channels.base import Channel
from app.notifications.channels.email import EmailChannel
from app.notifications.channels.slack import SlackChannel
from app.notifications.channels.teams import TeamsChannel
from app.notifications.events import ChannelName

CHANNELS: dict[str, Channel] = {
    ChannelName.EMAIL.value: EmailChannel(),
    ChannelName.SLACK.value: SlackChannel(),
    ChannelName.TEAMS.value: TeamsChannel(),
}
