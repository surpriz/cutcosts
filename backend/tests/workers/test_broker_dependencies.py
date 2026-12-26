"""The installed kombu and redis-py must work together.

kombu checks the redis-py version only when it opens a channel. A mismatch
installs fine and the app starts, but no scan is ever queued.
"""

from kombu.transport.redis import Channel


def test_kombu_accepts_the_installed_redis_client() -> None:
    channel = Channel.__new__(Channel)  # no connection: only the version check matters

    assert channel._get_client() is not None
