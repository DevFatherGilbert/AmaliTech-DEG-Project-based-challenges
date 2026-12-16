"""Tests for payment persistence fields and retained table metadata."""

from app.models.payment import IdempotencyPaymentModel


def test_payment_model_keeps_operation_data_without_cached_response_fields() -> None:
    columns = set(IdempotencyPaymentModel.__table__.columns.keys())

    assert columns == {
        "id",
        "idempotency_key",
        "request_fingerprint",
        "status",
        "payment_reference",
        "amount",
        "currency",
        "created_at",
        "updated_at",
        "completed_at",
    }
