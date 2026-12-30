"""Sentry set-up.

An error report must never carry what a customer typed: neither the variables
of the functions on the stack nor the body of the request are sent. Both are
sent by default, and both would contain third-party tokens (rule 7.10).
"""

import os
from typing import Any

import sentry_sdk

from app.core.config import settings


def error_tracking_options() -> dict[str, Any]:
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.fastapi import FastApiIntegration
    from sentry_sdk.integrations.httpx import HttpxIntegration
    from sentry_sdk.integrations.redis import RedisIntegration
    from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration

    return {
        "dsn": settings.SENTRY_DSN,
        "environment": settings.SENTRY_ENVIRONMENT,
        "traces_sample_rate": settings.SENTRY_TRACES_SAMPLE_RATE,
        "profiles_sample_rate": settings.SENTRY_PROFILES_SAMPLE_RATE,
        "integrations": [
            FastApiIntegration(transaction_style="endpoint"),
            SqlalchemyIntegration(),
            RedisIntegration(),
            CeleryIntegration(),
        ],
        # It records the URL of each call, and a Slack or Teams webhook URL is a secret.
        "disabled_integrations": [HttpxIntegration()],
        "send_default_pii": False,
        "include_local_variables": False,
        "max_request_body_size": "never",
        "release": f"cutcosts-backend@{os.getenv('GIT_COMMIT', 'dev')}",
        "attach_stacktrace": True,
        "max_breadcrumbs": 50,
    }


def init_error_tracking() -> bool:
    """Start Sentry when a DSN is set. Call it before creating the application."""
    if not settings.SENTRY_DSN:
        return False
    sentry_sdk.init(**error_tracking_options())
    return True
