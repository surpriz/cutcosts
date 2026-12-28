"""Pieces shared by the native Azure controls."""

import re
from shlex import quote
from typing import Any

from app.checks.azure.client import AzureCaller, AzureSession
from app.checks.azure.inventory import Inventory
from app.checks.azure.pricing import CostBook, CostEstimate
from app.checks.engine.base import (
    Check,
    CheckContext,
    CheckFailedError,
    ControlSpec,
    ResourceRef,
)
from app.domain.enums import ActionType, FindingCategory, Severity
from app.domain.fix_guidance import IacSnippets


def q(value: str) -> str:
    """Quote a value of the customer account before it goes in a command (rule 7.11)."""
    return quote(value)


def one_line(value: str) -> str:
    """A name that cannot leave the comment or the string it is written in.

    Used in Bicep and Terraform snippets, where shell quoting means nothing.
    """
    return re.sub(r"[^A-Za-z0-9_.()/@ -]", "_", value)


def security_spec(
    control_id: str,
    title_en: str,
    title_fr: str,
    category: FindingCategory,
    severity: Severity,
) -> ControlSpec:
    return ControlSpec(
        id=control_id,
        provider="azure",
        title_en=title_en,
        title_fr=title_fr,
        action_type=ActionType.SECURE,
        finding_category=category,
        default_severity=severity,
    )


def resource_group(resource_id: str) -> str:
    match = re.search(r"/resourcegroups/([^/]+)", resource_id, re.IGNORECASE)
    return match.group(1) if match else ""


def last_segment(resource_id: str) -> str:
    return resource_id.rstrip("/").rsplit("/", 1)[-1]


def properties(item: dict[str, Any]) -> dict[str, Any]:
    return item.get("properties") or {}


def resource_ref(item: dict[str, Any], resource_type: str) -> ResourceRef:
    """Azure ids ignore case and come back in varying case: stored in lower case."""
    return ResourceRef(
        resource_id=str(item["id"]).lower(),
        resource_type=resource_type,
        region=str(item["location"]).replace(" ", "").lower() if item.get("location") else None,
        name=str(item.get("name") or last_segment(str(item["id"]))),
        tags=item.get("tags") or None,
    )


def iac(terraform: str, bicep: str) -> IacSnippets:
    return IacSnippets(terraform=terraform, bicep=bicep)


class AzureCheck(Check):
    """A native control reading a subscription through ``context.session``."""

    # Azure operations the control calls. A test checks the CutCosts role allows them.
    required_actions: tuple[str, ...] = ()

    def session(self, context: CheckContext) -> AzureSession:
        if not isinstance(context.session, AzureSession):
            raise CheckFailedError(self.spec.id, "NoSession", "no Azure session in the context")
        return context.session

    def caller(self, context: CheckContext) -> AzureCaller:
        return AzureCaller(self.spec.id, self.session(context))

    def inventory(self, context: CheckContext) -> Inventory:
        found = context.shared.setdefault("azure.inventory", Inventory())
        assert isinstance(found, Inventory)
        return found

    def costs(self, context: CheckContext) -> CostBook:
        found = context.shared.setdefault(
            "azure.costs",
            CostBook(context.billing_currency, transport=self.session(context).transport),
        )
        assert isinstance(found, CostBook)
        return found

    async def billed(self, context: CheckContext, resource_id: str) -> CostEstimate:
        return await self.costs(context).billed(self.caller(context), resource_id)
