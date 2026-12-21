"""Abstraction layer of the checks engine.

Controls are written against this interface, whatever runs underneath
(native code today, Prowler or Trivy later). Changing the engine must not
touch the rest of the application.
"""

from app.checks.engine.base import (
    ENGINE_VERSION,
    Check,
    CheckContext,
    ControlSpec,
    FindingDraft,
    ResourceRef,
    account_resource,
)
from app.checks.engine.normalizer import persist_drafts, sync_control_specs, sync_controls
from app.checks.engine.registry import CheckRegistry, registry

__all__ = [
    "ENGINE_VERSION",
    "Check",
    "CheckContext",
    "CheckRegistry",
    "ControlSpec",
    "FindingDraft",
    "ResourceRef",
    "account_resource",
    "persist_drafts",
    "registry",
    "sync_control_specs",
    "sync_controls",
]
