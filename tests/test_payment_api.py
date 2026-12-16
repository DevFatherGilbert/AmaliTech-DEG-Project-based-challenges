"""Integration tests for POST /process-payment_api validation, replay, and conflicts."""

import httpx
from app.models.payment import IdempotencyPaymentModel, IdempotencyStatus
from app.services.payment_provider import SimulatedPaymentProvider
from app.utils.fingerprint import compute_payload_fingerprint
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def test_first_payment_succeeds_with_standard_format(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    response = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "pay-001"},
        json={"amount": 100, "currency": "GHS"},
    )

    assert response.status_code == 200
    assert "X-Cache-Hit" not in response.headers
    body = response.json()
    assert body["success"] is True
    assert body["status_code"] == 200
    assert body["message"] == "Charged 100 GHS"
    assert body["data"]["amount"] == 100
    assert body["data"]["currency"] == "GHS"
    assert body["data"]["payment_status"] == "SUCCESS"
    assert body["data"]["payment_reference"].startswith("PAY-")
    assert provider.charge_executions == 1
    async with session_factory() as session:
        record = await session.scalar(
            select(IdempotencyPaymentModel).where(
                IdempotencyPaymentModel.idempotency_key == "pay-001"
            )
        )
    assert record is not None
    assert record.request_fingerprint == compute_payload_fingerprint(
        {"amount": 100, "currency": "GHS"}
    )
    assert record.status == IdempotencyStatus.SUCCEEDED.value
    assert record.payment_reference == body["data"]["payment_reference"]


async def test_same_key_and_same_payload_replays_response_with_cache_hit(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    first = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "pay-002"},
        json={"amount": 100, "currency": "GHS"},
    )
    second = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "pay-002"},
        json={"currency": "ghs", "amount": 100},
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.headers.get("X-Cache-Hit") == "true"
    assert second.json() == first.json()
    assert provider.charge_executions == 1

    async with session_factory() as session:
        count = await session.scalar(select(func.count(IdempotencyPaymentModel.id)))
        record = await session.scalar(
            select(IdempotencyPaymentModel).where(
                IdempotencyPaymentModel.idempotency_key == "pay-002"
            )
        )
        assert count == 1
    assert record is not None
    assert second.json()["data"]["payment_reference"] == record.payment_reference
    assert second.json()["data"]["amount"] == int(record.amount)
    assert second.json()["data"]["currency"] == record.currency


async def test_different_keys_with_same_payload_create_separate_payments(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    first = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "separate-001"},
        json={"amount": 100, "currency": "GHS"},
    )
    second = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "separate-002"},
        json={"amount": 100, "currency": "GHS"},
    )

    assert first.status_code == second.status_code == 200
    assert first.json()["data"]["payment_reference"] != second.json()["data"]["payment_reference"]
    assert provider.charge_executions == 2
    async with session_factory() as session:
        count = await session.scalar(select(func.count(IdempotencyPaymentModel.id)))
        assert count == 2


async def test_same_key_and_different_payload_returns_409_conflict(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    first = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "pay-003"},
        json={"amount": 100, "currency": "GHS"},
    )
    assert first.status_code == 200
    async with session_factory() as session:
        original = await session.scalar(
            select(IdempotencyPaymentModel).where(
                IdempotencyPaymentModel.idempotency_key == "pay-003"
            )
        )
        assert original is not None
        original_state = {
            "id": original.id,
            "request_fingerprint": original.request_fingerprint,
            "status": original.status,
            "payment_reference": original.payment_reference,
            "amount": original.amount,
            "currency": original.currency,
            "created_at": original.created_at,
            "updated_at": original.updated_at,
            "completed_at": original.completed_at,
        }

    conflict = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "pay-003"},
        json={"amount": 500, "currency": "GHS"},
    )

    assert conflict.status_code == 409
    assert conflict.json() == {
        "success": False,
        "status_code": 409,
        "message": "Idempotency key already used for a different request body.",
        "data": None,
    }
    assert provider.charge_executions == 1
    async with session_factory() as session:
        unchanged = await session.scalar(
            select(IdempotencyPaymentModel).where(
                IdempotencyPaymentModel.idempotency_key == "pay-003"
            )
        )
    assert unchanged is not None
    unchanged_state = {
        "id": unchanged.id,
        "request_fingerprint": unchanged.request_fingerprint,
        "status": unchanged.status,
        "payment_reference": unchanged.payment_reference,
        "amount": unchanged.amount,
        "currency": unchanged.currency,
        "created_at": unchanged.created_at,
        "updated_at": unchanged.updated_at,
        "completed_at": unchanged.completed_at,
    }
    assert unchanged_state == original_state


async def test_missing_idempotency_key_returns_400(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
) -> None:
    response = await client.post(
        "/process-payment_api",
        json={"amount": 100, "currency": "GHS"},
    )

    assert response.status_code == 400
    assert response.json() == {
        "success": False,
        "status_code": 400,
        "message": "Idempotency-Key header is required.",
        "data": None,
    }
    assert provider.charge_executions == 0


async def test_invalid_amount_returns_422(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
) -> None:
    response = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "pay-bad-amount"},
        json={"amount": 0, "currency": "GHS"},
    )

    assert response.status_code == 422
    body = response.json()
    assert body["success"] is False
    assert body["status_code"] == 422
    assert body["message"] == "Request validation failed."
    assert body["data"]["errors"][0]["field"] == "amount"
    assert body["data"]["errors"][0]["reason"] == "Amount must be greater than zero."
    assert provider.charge_executions == 0


async def test_invalid_currency_returns_422(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
) -> None:
    response = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "pay-bad-currency"},
        json={"amount": 100, "currency": "12A"},
    )

    assert response.status_code == 422
    body = response.json()
    assert body["success"] is False
    assert body["status_code"] == 422
    assert body["data"]["errors"][0]["field"] == "currency"
    assert provider.charge_executions == 0


async def test_invalid_request_structure_returns_422(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
) -> None:
    response = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "pay-bad-struct"},
        json={"amount": 100},
    )

    assert response.status_code == 422
    body = response.json()
    assert body["success"] is False
    assert body["status_code"] == 422
    assert provider.charge_executions == 0
