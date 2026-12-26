"""Savings that are none: a pricier replacement, a load balancer that redirects."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.providers.aws import AWSProvider
from app.providers.base import OrphanResourceData
from app.services.inventory_scanner import AWSInventoryScanner
from tests.checks.aws_fakes import FakeAws

REGION = "eu-west-3"
OLD = datetime.now(timezone.utc) - timedelta(days=102)
ARN = "arn:aws:elasticloadbalancing:eu-west-3:1:loadbalancer/app/edge/50dc6c495c0c9188"

TO_HTTPS = {"Type": "redirect", "RedirectConfig": {"Protocol": "HTTPS", "Host": "#{host}"}}
TO_OTHER_DOMAIN = {"Type": "redirect", "RedirectConfig": {"Host": "www.example.com"}}
NOT_FOUND = {"Type": "fixed-response", "FixedResponseConfig": {"StatusCode": "404"}}
PAGE = {"Type": "fixed-response", "FixedResponseConfig": {"StatusCode": "200"}}


def account(default: dict[str, Any], rules: Any = None) -> FakeAws:
    """An ALB without target group: http goes to https, https does ``default``."""
    lb = {
        "LoadBalancerArn": ARN,
        "LoadBalancerName": "edge",
        "Type": "application",
        "Scheme": "internet-facing",
        "CreatedTime": OLD,
        "VpcId": "vpc-1",
        "State": {"Code": "active"},
        "AvailabilityZones": [],
        "SecurityGroups": [],
    }
    listeners = [
        {"ListenerArn": "l-80", "Protocol": "HTTP", "DefaultActions": [TO_HTTPS]},
        {"ListenerArn": "l-443", "Protocol": "HTTPS", "DefaultActions": [default]},
    ]
    return (
        FakeAws()
        .on("elbv2", "describe_load_balancers", {"LoadBalancers": [lb]})
        .on("elbv2", "describe_listeners", {"Listeners": listeners})
        .on("elbv2", "describe_rules", rules or {"Rules": []})
        .on("elbv2", "describe_target_groups", {"TargetGroups": []})
        .on("elbv2", "describe_tags", {"TagDescriptions": []})
        .on("elb", "describe_load_balancers", {"LoadBalancerDescriptions": []})
        .on("cloudwatch", "get_metric_statistics", {"Datapoints": [{"Sum": 90_000.0}]})
    )


def second_page(**params: Any) -> dict[str, Any]:
    if params.get("Marker") == "next":
        return {"Rules": [{"Actions": [TO_OTHER_DOMAIN]}]}
    return {"Rules": [{"Actions": [NOT_FOUND]}], "NextMarker": "next"}


@pytest.mark.parametrize(
    ("default", "rules", "useful"),
    [
        (TO_OTHER_DOMAIN, None, True),
        (PAGE, None, True),
        (NOT_FOUND, second_page, True),
        (NOT_FOUND, RuntimeError("AccessDenied"), True),
        (NOT_FOUND, None, False),
        (TO_HTTPS, None, False),
    ],
    ids=["other-domain", "page", "rule", "unreadable", "empty-404", "only-itself"],
)
async def test_a_load_balancer_that_redirects_elsewhere_is_in_use(
    default: dict[str, Any], rules: Any, useful: bool
) -> None:
    provider = AWSProvider(session=account(default, rules), regions=[REGION])  # type: ignore[arg-type]
    found = await provider.scan_unused_load_balancers(REGION)
    assert [o.resource_metadata["orphan_type"] for o in found] == (
        [] if useful else ["no_target_groups"]
    )

    owner = SimpleNamespace(session=account(default, rules), regions=[REGION])
    [listed] = await AWSInventoryScanner(owner).scan_aws_load_balancers(REGION)  # type: ignore[arg-type]
    assert (listed.is_orphan, listed.is_optimizable) == (not useful, not useful)


async def test_a_change_that_costs_more_is_not_a_saving(monkeypatch: pytest.MonkeyPatch) -> None:
    def found(resource_id: str, saving: float) -> OrphanResourceData:
        return OrphanResourceData(
            resource_type="ec2_instance",
            resource_id=resource_id,
            resource_name=None,
            region=REGION,
            estimated_monthly_cost=saving,
            resource_metadata={"scenario": f"{resource_id}{saving}"},
        )

    provider = AWSProvider(session=FakeAws(), regions=[REGION])  # type: ignore[arg-type]
    for name in dir(AWSProvider):
        if name.startswith("scan_") and name != "scan_all_resources":
            monkeypatch.setattr(provider, name, AsyncMock(return_value=[]))
    results = [found("i-1", -39.71), found("i-2", -39.71), found("i-2", 12.0), found("i-3", 0.0)]
    monkeypatch.setattr(provider, "scan_burstable_credit_waste", AsyncMock(return_value=results))

    kept = await provider.scan_all_resources(REGION, {})

    assert [(o.resource_id, o.estimated_monthly_cost) for o in kept] == [("i-2", 12.0), ("i-3", 0)]
