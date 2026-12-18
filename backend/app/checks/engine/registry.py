"""Registry of the controls known to the engine."""

from collections.abc import Iterator

from app.checks.engine.base import Check


class DuplicateControlError(ValueError):
    """Two controls share the same public id."""


class CheckRegistry:
    def __init__(self) -> None:
        self._checks: dict[str, Check] = {}

    def register(self, check: Check) -> Check:
        control_id = check.spec.id
        if control_id in self._checks:
            raise DuplicateControlError(f"Control {control_id} is already registered")
        self._checks[control_id] = check
        return check

    def get(self, control_id: str) -> Check:
        return self._checks[control_id]

    def for_provider(self, provider: str) -> list[Check]:
        return [check for check in self._checks.values() if check.spec.provider == provider]

    def __iter__(self) -> Iterator[Check]:
        return iter(self._checks.values())

    def __len__(self) -> int:
        return len(self._checks)

    def __contains__(self, control_id: object) -> bool:
        return control_id in self._checks


# Default registry. Controls register themselves here from V0-11 on.
registry = CheckRegistry()
