"""Who a rate limit counts: the user, or the caller's own address."""

import re
import uuid
from pathlib import Path

import pytest
from limits import parse
from starlette.requests import Request

import app.api.v1.auth  # noqa: F401 - registers the limits of its routes
from app.core.config import settings
from app.core.rate_limit import get_address_identifier, get_user_identifier, limiter
from app.core.security import create_access_token, create_refresh_token

NGINX = "172.18.0.5"


def request(peer: str = NGINX, **headers: str) -> Request:
    raw = [(k.replace("_", "-").lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "client": (peer, 1234), "headers": raw})


def test_two_customers_behind_the_proxy_do_not_share_a_limit() -> None:
    assert get_user_identifier(request(X_Real_IP="203.0.113.7")) == "ip:203.0.113.7"
    assert get_user_identifier(request(X_Real_IP="198.51.100.2")) == "ip:198.51.100.2"


def test_a_signed_in_user_has_their_own_limit_wherever_they_are() -> None:
    user_id = str(uuid.uuid4())
    bearer = f"Bearer {create_access_token({'sub': user_id})}"
    for address in ("203.0.113.7", "198.51.100.2"):
        found = get_user_identifier(request(X_Real_IP=address, Authorization=bearer))
        assert found == f"user:{user_id}"


@pytest.mark.parametrize(
    "authorization",
    ["", "Bearer ", "Bearer made-up", "Basic abc", "refresh"],
)
def test_an_invalid_token_buys_no_extra_allowance(authorization: str) -> None:
    if authorization == "refresh":
        authorization = f"Bearer {create_refresh_token({'sub': str(uuid.uuid4())})}"
    caller = request(X_Real_IP="203.0.113.7", Authorization=authorization)
    assert get_user_identifier(caller) == "ip:203.0.113.7"


def test_the_header_is_ignored_without_our_proxy() -> None:
    assert get_address_identifier(request("8.8.8.8", X_Real_IP="1.2.3.4")) == "ip:8.8.8.8"
    assert get_address_identifier(request(X_Real_IP="not an address")) == f"ip:{NGINX}"
    assert get_address_identifier(request()) == f"ip:{NGINX}"


def test_sign_in_is_limited_by_address_even_with_a_token() -> None:
    [rule] = limiter._route_limits["app.api.v1.auth.login"]
    bearer = f"Bearer {create_access_token({'sub': str(uuid.uuid4())})}"
    assert rule.key_func(request(X_Real_IP="203.0.113.7", Authorization=bearer)) == (
        "ip:203.0.113.7"
    )


def test_passwords_cannot_be_guessed_through_the_other_routes() -> None:
    user_id = str(uuid.uuid4())
    bearer = f"Bearer {create_access_token({'sub': user_id})}"
    caller = request(X_Real_IP="203.0.113.7", Authorization=bearer)
    allowed = parse(settings.RATE_LIMIT_AUTH_LOGIN)
    for route, counted in (
        ("change_password", f"user:{user_id}"),
        ("reset_password", "ip:203.0.113.7"),
    ):
        [rule] = limiter._route_limits[f"app.api.v1.auth.{route}"]
        assert (rule.limit, rule.key_func(caller)) == (allowed, counted)


@pytest.mark.parametrize("name", ["nginx.conf", "nginx/staging.conf"])
def test_nginx_always_sends_the_real_address(name: str) -> None:
    """Else a caller could write the header, and get a new allowance each time."""
    config = (Path(__file__).parents[3] / "deployment" / name).read_text()
    blocks = [b.split("}")[0] for b in re.split(r"\n\s*location ", config)[1:]]
    own_headers = [b for b in blocks if "proxy_set_header" in b]
    assert own_headers
    for block in own_headers:
        assert "proxy_set_header X-Real-IP $remote_addr;" in block, block
