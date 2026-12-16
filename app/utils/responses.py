"""Build standard API and payment responses."""

from typing import Any

from fastapi.responses import JSONResponse

from app.models.payment import IdempotencyStatus
from app.schemas.payment import StandardResponse
from app.services.payment_service import PaymentExecutionResult


def build_json_response(
    *,
    success: bool,
    status_code: int,
    message: str,
    data: dict[str, Any] | list[Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Create the standard JSON response envelope."""
    payload = StandardResponse(
        success=success,
        status_code=status_code,
        message=message,
        data=data,
    ).model_dump()
    return JSONResponse(status_code=status_code, content=payload, headers=headers)


def build_payment_response(result: PaymentExecutionResult) -> JSONResponse:
    """Build the HTTP response for the saved payment result."""
    headers = {"X-Cache-Hit": "true"} if result.cache_hit else None

    if result.status == IdempotencyStatus.SUCCEEDED:
        if result.amount == result.amount.to_integral_value():
            amount: int | float = int(result.amount)
        else:
            amount = float(result.amount)

        display_amount = f"{result.amount:.2f}".rstrip("0").rstrip(".")
        return build_json_response(
            success=True,
            status_code=200,
            message=f"Charged {display_amount} {result.currency}",
            data={
                "payment_reference": result.payment_reference,
                "amount": amount,
                "currency": result.currency,
                "payment_status": "SUCCESS",
            },
            headers=headers,
        )

    if result.status == IdempotencyStatus.FAILED:
        return build_json_response(
            success=False,
            status_code=502,
            message=result.provider_message or "Payment processing failed.",
            data={"payment_status": IdempotencyStatus.FAILED.value},
            headers=headers,
        )

    return build_json_response(
        success=True,
        status_code=202,
        message="Payment outcome is being verified.",
        data={
            "payment_reference": result.payment_reference,
            "payment_status": IdempotencyStatus.PENDING_RECONCILIATION.value,
        },
    )
