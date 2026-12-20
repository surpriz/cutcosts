"""Deduce the environment and the owner of a resource from its tags and names.

Tags and names come from the customer's cloud: they are data, never commands
(security rule 7.11). The user can correct the result in the interface.
"""

import re
from collections.abc import Mapping

from app.domain.enums import UNASSIGNED_OWNER, Environment

ENVIRONMENT_TAG_KEYS = ("environment", "env", "stage", "tier")
OWNER_TAG_KEYS = ("owner", "team", "created-by", "createdby", "created_by", "contact")

_ALIASES: dict[str, Environment] = {
    **dict.fromkeys(("prod", "production", "prd", "live"), Environment.PROD),
    **dict.fromkeys(
        ("staging", "stage", "stg", "preprod", "pre-prod", "uat", "qa", "recette"),
        Environment.STAGING,
    ),
    **dict.fromkeys(
        ("dev", "development", "develop", "test", "testing", "sandbox", "demo", "lab"),
        Environment.DEV,
    ),
}

_TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")
_MAX_OWNER_LENGTH = 255


def _lowered(tags: Mapping[str, object] | None) -> dict[str, str]:
    if not tags:
        return {}
    return {str(key).strip().lower(): str(value).strip() for key, value in tags.items()}


def _from_text(text: str | None) -> Environment | None:
    if not text:
        return None
    lowered = text.strip().lower()
    if lowered in _ALIASES:
        return _ALIASES[lowered]
    for token in _TOKEN_SPLIT.split(lowered):
        if token in _ALIASES:
            return _ALIASES[token]
    return None


def infer_environment(
    tags: Mapping[str, object] | None,
    account_name: str | None = None,
    resource_name: str | None = None,
) -> Environment:
    """Tags first, then the account name, then the resource name."""
    lowered = _lowered(tags)
    for key in ENVIRONMENT_TAG_KEYS:
        found = _from_text(lowered.get(key))
        if found is not None:
            return found
    for text in (account_name, resource_name):
        found = _from_text(text)
        if found is not None:
            return found
    return Environment.UNKNOWN


def infer_owner(tags: Mapping[str, object] | None) -> str:
    lowered = _lowered(tags)
    for key in OWNER_TAG_KEYS:
        value = lowered.get(key)
        if value:
            return value[:_MAX_OWNER_LENGTH]
    return UNASSIGNED_OWNER
