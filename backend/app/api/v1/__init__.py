"""API v1 router configuration."""

from fastapi import APIRouter

from app.api.v1 import (
    accounts,
    actions,
    aws_connection,
    azure_connection,
    admin,
    admin_pricing,
    auth,
    chat,
    chat_channels,
    demo,
    detection_rules,
    email_change,
    findings,
    gdpr,
    health_score,
    impact,
    inventory,
    notifications,
    reports,
    resources,
    scans,
    service_tokens,
    subscriptions,
    test_detection,
    test_sentry,
    user_preferences,
)

api_router = APIRouter()

# Include all v1 routers
api_router.include_router(auth.router, prefix="/auth", tags=["authentication"])
api_router.include_router(email_change.router, prefix="/auth", tags=["authentication"])
# Role connection first: its literal paths must win over /accounts/{account_id}.
api_router.include_router(aws_connection.router, prefix="/accounts", tags=["cloud-accounts"])
api_router.include_router(azure_connection.router, prefix="/accounts", tags=["cloud-accounts"])
api_router.include_router(azure_connection.template_router, prefix="/azure", tags=["cloud-accounts"])
api_router.include_router(accounts.router, prefix="/accounts", tags=["cloud-accounts"])
api_router.include_router(scans.router, prefix="/scans", tags=["scans"])
api_router.include_router(actions.router, prefix="/actions", tags=["actions"])
api_router.include_router(health_score.router, prefix="/health-score", tags=["actions"])
api_router.include_router(reports.router, prefix="/reports", tags=["reports"])
api_router.include_router(demo.router, prefix="/demo", tags=["demo"])
api_router.include_router(findings.router, prefix="/findings", tags=["findings"])
api_router.include_router(findings.assets_router, prefix="/assets", tags=["findings"])
api_router.include_router(resources.router, prefix="/resources", tags=["resources"])
api_router.include_router(inventory.router, prefix="/inventory", tags=["cost-intelligence"])
api_router.include_router(detection_rules.router, prefix="/detection-rules", tags=["detection-rules"])
api_router.include_router(impact.router, prefix="/impact", tags=["impact-savings"])
api_router.include_router(
    notifications.router, prefix="/notifications", tags=["notifications"]
)
api_router.include_router(
    service_tokens.router, prefix="/service-tokens", tags=["service-tokens"]
)
api_router.include_router(
    chat_channels.router, prefix="/notifications/channels", tags=["notifications"]
)
api_router.include_router(chat.router, prefix="/chat", tags=["ai-assistant"])
api_router.include_router(user_preferences.router, prefix="/preferences", tags=["user-preferences"])
api_router.include_router(gdpr.router, prefix="/gdpr", tags=["gdpr-compliance"])
api_router.include_router(subscriptions.router, prefix="", tags=["subscriptions"])
api_router.include_router(admin.router, prefix="/admin", tags=["admin"])
api_router.include_router(admin_pricing.router, prefix="/admin", tags=["admin-pricing"])
api_router.include_router(test_detection.router, prefix="", tags=["testing"])  # Test endpoints at root /api/v1/test/...
api_router.include_router(test_sentry.router, prefix="", tags=["testing"])  # Sentry test endpoints at root /api/v1/test/sentry/...

# Future routers:
# api_router.include_router(costs.router, prefix="/costs", tags=["costs"])
