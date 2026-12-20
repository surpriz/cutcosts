"""Pieces shared by the native AWS controls."""

from typing import Any

from app.checks.aws.client import AwsCaller
from app.checks.aws.pricing import PriceBook
from app.checks.engine.base import Check, CheckContext, CheckFailedError


def tags_dict(
    tags: list[dict[str, Any]] | None, key: str = "Key", value: str = "Value"
) -> dict[str, str]:
    """AWS ``[{"Key": k, "Value": v}]`` lists as a plain dict."""
    return {str(t[key]): str(t.get(value, "")) for t in tags or [] if key in t}


def name_from_tags(tags: dict[str, str], default: str | None = None) -> str | None:
    return tags.get("Name") or default


class AwsCheck(Check):
    """A native control reading an AWS account through ``context.session``."""

    # IAM actions the control calls. A test checks the connection role grants them.
    required_actions: tuple[str, ...] = ()

    def caller(self) -> AwsCaller:
        return AwsCaller(self.spec.id)

    def session(self, context: CheckContext) -> Any:
        if context.session is None:
            raise CheckFailedError(self.spec.id, "NoSession", "no AWS session in the context")
        return context.session

    def prices(self, context: CheckContext) -> PriceBook:
        """One price book per scan, shared by every AWS control of the run."""
        book = context.shared.get("aws.price_book")
        if not isinstance(book, PriceBook):
            book = PriceBook(self.session(context))
            context.shared["aws.price_book"] = book
        return book
