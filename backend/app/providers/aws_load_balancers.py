"""Whether a load balancer does its job without any target behind it."""

from typing import Any

import structlog

logger = structlog.get_logger(__name__)


def _answers(action: dict[str, Any]) -> bool:
    """A redirect to another domain, or a page the load balancer returns itself.

    Nearly every load balancer sends http to https on its own domain: that only
    leads back to itself, and proves nothing. A fixed error (404, 503) is what an
    empty load balancer answers by default: it does not count as serving something.
    """
    if action.get("Type") == "redirect":
        host = (action.get("RedirectConfig") or {}).get("Host") or "#{host}"
        return bool(host != "#{host}")
    status = str((action.get("FixedResponseConfig") or {}).get("StatusCode", ""))
    return action.get("Type") == "fixed-response" and status.startswith("2")


async def serves_without_targets(elbv2: Any, listeners: list[dict[str, Any]]) -> bool:
    """True for a load balancer that redirects to another domain.

    Also true when its rules cannot be read: unknown is not unused.
    """
    if any(_answers(action) for item in listeners for action in item.get("DefaultActions", [])):
        return True
    for listener in listeners:
        # Only an application load balancer has rules, on these two protocols.
        if listener.get("Protocol") not in ("HTTP", "HTTPS"):
            continue
        params = {"ListenerArn": listener["ListenerArn"]}
        while True:
            try:
                page = await elbv2.describe_rules(**params)
            except Exception as exc:  # noqa: BLE001 - the scan must go on
                logger.warning("load_balancer.rules_unreadable", error_type=type(exc).__name__)
                return True
            if any(_answers(a) for rule in page.get("Rules", []) for a in rule.get("Actions", [])):
                return True
            if not page.get("NextMarker"):
                break
            params["Marker"] = page["NextMarker"]
    return False
