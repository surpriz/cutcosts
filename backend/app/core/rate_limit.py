"""Rate limiting configuration using SlowAPI and Redis."""

from ipaddress import ip_address
from typing import Callable

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import settings
from app.core.security import decode_token


def client_ip(request: Request) -> str:
    """The caller's own address, not the one of our proxy.

    nginx sits in front of the backend: without this, every customer shares one
    address, hence one limit. The header is only read when the connection comes
    from a private address: nginx always overwrites it with the real one, while a
    caller reaching us directly could write anything.
    """
    peer = get_remote_address(request)
    forwarded = request.headers.get("X-Real-IP", "").strip()
    try:
        if forwarded and ip_address(peer).is_private:
            return str(ip_address(forwarded))
    except ValueError:
        pass
    return peer


def get_user_identifier(request: Request) -> str:
    """One allowance per signed-in user, else per address.

    The limit applies before the route resolves its user, so the token is read
    here. Its signature is checked: a made-up user id buys no extra allowance.
    """
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() == "bearer" and token:
        payload = decode_token(token.strip())
        if payload and payload.get("type") == "access" and payload.get("sub"):
            return f"user:{payload['sub']}"
    return get_address_identifier(request)


def get_address_identifier(request: Request) -> str:
    return f"ip:{client_ip(request)}"


# Initialize SlowAPI limiter with Redis backend
limiter = Limiter(
    key_func=get_user_identifier,
    storage_uri=str(settings.REDIS_URL),
    enabled=settings.RATE_LIMIT_ENABLED,
    default_limits=[settings.RATE_LIMIT_API_DEFAULT],
    headers_enabled=True,  # Add X-RateLimit-* headers to responses
)


def rate_limit_by_ip(limit: str) -> Callable:
    """
    Decorator for rate limiting by IP address only.

    Useful for public endpoints (login, register) where user is not authenticated.

    Args:
        limit: Rate limit string (e.g., "5/minute", "100/hour")

    Returns:
        Rate limit decorator

    Example:
        @rate_limit_by_ip("5/minute")
        async def login(...)
    """
    return limiter.limit(limit, key_func=get_address_identifier)


# Pre-configured rate limit decorators for common use cases
# These can be applied directly to endpoints

# Authentication endpoints (most critical - prevent brute-force). By address
# only: signing in as someone must not give another allowance.
auth_login_limit = rate_limit_by_ip(settings.RATE_LIMIT_AUTH_LOGIN)
auth_register_limit = rate_limit_by_ip(settings.RATE_LIMIT_AUTH_REGISTER)
auth_refresh_limit = rate_limit_by_ip(settings.RATE_LIMIT_AUTH_REFRESH)

# Per account, wherever the calls come from: a stolen session must not be able to
# guess the current password.
password_change_limit = limiter.limit(settings.RATE_LIMIT_AUTH_LOGIN)

# Scan endpoints (resource-intensive operations)
scan_limit = limiter.limit(settings.RATE_LIMIT_SCANS)

# Admin endpoints
admin_limit = limiter.limit(settings.RATE_LIMIT_ADMIN)

# General API endpoints (default)
api_default_limit = limiter.limit(settings.RATE_LIMIT_API_DEFAULT)
