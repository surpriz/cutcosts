"""Notifications: an event, its recipients, a channel.

- ``triggers``: something happened, write what must be sent;
- ``routing``: who receives it;
- ``outbox``: send it, once, with retries;
- ``content``: the message, the same for every channel;
- ``channels``: how a message leaves. Email today, Slack and Teams next.
"""
