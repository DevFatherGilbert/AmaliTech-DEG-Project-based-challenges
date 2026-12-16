"""Payment endpoint and router configuration."""

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

from app.lifespan import payment_lifespan
from app.schemas.payment import PaymentRequest
from app.services.payment_service import PaymentService
from app.utils.error_handling import StandardResponseRoute
from app.utils.responses import build_json_response, build_payment_response

router = APIRouter(
    route_class=StandardResponseRoute,
    lifespan=payment_lifespan,
)


@router.post("/process-payment_api", tags=["Payments"])
async def process_payment(
    payload: PaymentRequest,
    request: Request,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        examples=["FinSafe-123"],
        description="Unique key identifying the idempotent payment request.",
    ),
) -> JSONResponse:
    """Process a payment idempotently using the Idempotency-Key header."""
    if idempotency_key is None or not idempotency_key.strip():
        return build_json_response(
            success=False,
            status_code=400,
            message="Idempotency-Key header is required.",
        )

    payment_service: PaymentService = request.app.state.payment_service
    result = await payment_service.process_payment(
        idempotency_key=idempotency_key.strip(),
        amount=payload.amount,
        currency=payload.currency,
        request_payload=payload.model_dump(mode="json"),
    )
    return build_payment_response(result)
