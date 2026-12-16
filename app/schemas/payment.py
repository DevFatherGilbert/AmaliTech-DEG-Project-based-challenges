"""Pydantic request and response schemas for payment endpoints."""

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class PaymentRequest(BaseModel):
    """Validating incoming payload for POST /process-payment_api."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"amount": 300, "currency": "USD"}],
        }
    )

    amount: Decimal = Field(
        ...,
        gt=0,
        examples=[300],
        description="Payment amount, must be greater than zero.",
    )
    currency: str = Field(
        ...,
        min_length=3,
        max_length=3,
        examples=["USD"],
        description="3-letter currency code (e.g. USD, GHS).",
    )

    @field_validator("amount", mode="before")
    @classmethod
    def reject_boolean_amount(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Amount must be a valid number greater than zero.")
        return value

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        normalized = value.strip().upper()
        if len(normalized) != 3 or not normalized.isalpha():
            raise ValueError("Currency must be a 3-letter alphabetic code (e.g. GHS, USD).")
        return normalized


class StandardResponse(BaseModel):
    """this is the Standard response format to return in  API."""

    success: bool
    status_code: int
    message: str
    data: dict[str, Any] | list[Any] | None = None
