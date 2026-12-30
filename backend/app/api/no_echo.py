"""Routes that receive a secret."""

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute


class NoEchoRoute(APIRoute):
    """Validation errors without the value received.

    FastAPI sends it back in ``input``: the token would be in the answer.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def without_echo(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                errors = [
                    {key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()
                ]
                raise RequestValidationError(errors) from None

        return without_echo
