"""Format API errors using the standard response envelope."""

from collections.abc import Callable

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException

from app.services.payment_service import IdempotencyConflictError
from app.utils.responses import build_json_response


def format_validation_errors(exc: RequestValidationError) -> list[dict[str, str]]:
    """Return validation errors in the API's standard format."""
    formatted: list[dict[str, str]] = []
    for error in exc.errors():
        location = [str(part) for part in error.get("loc", ()) if part != "body"]
        field = ".".join(location) if location else "body"
        message = error.get("msg", "Invalid value.")
        if error.get("type") == "greater_than" and field == "amount":
            message = "Amount must be greater than zero."
        formatted.append({"field": field, "reason": message})
    return formatted


class StandardResponseRoute(APIRoute):
    """Return API errors in the same envelope as successful responses."""

    def get_route_handler(self) -> Callable:
        original_handler = super().get_route_handler()

        async def handle_request(request: Request) -> JSONResponse:
            try:
                return await original_handler(request)
            except IdempotencyConflictError as exc:
                return build_json_response(
                    success=False,
                    status_code=409,
                    message=str(exc),
                )
            except RequestValidationError as exc:
                return build_json_response(
                    success=False,
                    status_code=422,
                    message="Request validation failed.",
                    data={"errors": format_validation_errors(exc)},
                )
            except HTTPException:
                raise
            except Exception:
                return build_json_response(
                    success=False,
                    status_code=500,
                    message="An internal server error occurred.",
                )

        return handle_request
