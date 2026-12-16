"""Tests for payment failure recovery and reconciliation workflows."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
from app import lifespan as payment_lifespan
from app.config import Settings
from app.main import app
from app.models.payment import IdempotencyPaymentModel, IdempotencyStatus, ProviderPaymentStatus
from app.services.payment_provider import (
    ProviderChargeResult,
    SimulatedPaymentProvider,
)
from app.utils.fingerprint import compute_payload_fingerprint
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def test_crash_after_provider_success_recovers_without_duplicate_charge(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # Simulate provider succeeded, but app crashed before persisting local result.
    payment_ref = "PAY-CRASH-001"
    provider.seed_transaction(
        payment_reference=payment_ref,
        status=ProviderPaymentStatus.SUCCESS,
    )

    async with session_factory() as session:
        session.add(
            IdempotencyPaymentModel(
                idempotency_key="recover-001",
                request_fingerprint=compute_payload_fingerprint(
                    {"amount": 100, "currency": "GHS"}
                ),
                status=IdempotencyStatus.PROCESSING.value,
                payment_reference=payment_ref,
                amount=Decimal("100.00"),
                currency="GHS",
                updated_at=datetime.now(UTC) - timedelta(seconds=10),
            )
        )
        await session.commit()

    retry = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "recover-001"},
        json={"amount": 100, "currency": "GHS"},
    )
    assert retry.status_code == 200
    assert retry.headers.get("X-Cache-Hit") == "true"
    assert retry.json()["data"]["payment_reference"] == payment_ref
    assert provider.charge_executions == 0


async def test_confirmed_provider_failure_returns_502_and_replays(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    provider_calls = 0

    async def failing_charge(**kwargs: object) -> ProviderChargeResult:
        nonlocal provider_calls
        provider_calls += 1
        payment_reference = str(kwargs["payment_reference"])
        provider.seed_transaction(
            payment_reference=payment_reference,
            status=ProviderPaymentStatus.FAILED,
            reason="Insufficient funds",
        )
        return ProviderChargeResult(
            payment_reference=payment_reference,
            status=ProviderPaymentStatus.FAILED,
            reason="Insufficient funds",
        )

    provider.charge = failing_charge  # type: ignore[method-assign]

    first = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "fail-001"},
        json={"amount": 100, "currency": "GHS"},
    )
    assert first.status_code == 502
    assert first.json() == {
        "success": False,
        "status_code": 502,
        "message": "Insufficient funds",
        "data": {"payment_status": "FAILED"},
    }

    replay = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "fail-001"},
        json={"amount": 100, "currency": "GHS"},
    )
    assert replay.status_code == 502
    assert replay.headers.get("X-Cache-Hit") == "true"
    assert replay.json() == first.json()
    assert provider_calls == 1

    async with session_factory() as session:
        record = await session.scalar(
            select(IdempotencyPaymentModel).where(
                IdempotencyPaymentModel.idempotency_key == "fail-001"
            )
        )
    assert record is not None
    assert record.status == IdempotencyStatus.FAILED.value


async def test_provider_confirmed_failure_reconciles_on_retry(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    provider_calls = 0

    async def timeout_charge(**_kwargs: object) -> ProviderChargeResult:
        nonlocal provider_calls
        provider_calls += 1
        raise TimeoutError("Provider gateway timed out")

    provider.charge = timeout_charge  # type: ignore[method-assign]
    first = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "reconcile-failed-001"},
        json={"amount": 100, "currency": "GHS"},
    )
    assert first.status_code == 202
    payment_reference = first.json()["data"]["payment_reference"]

    provider.seed_transaction(
        payment_reference=payment_reference,
        status=ProviderPaymentStatus.FAILED,
        reason="Insufficient funds",
    )
    retry = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "reconcile-failed-001"},
        json={"amount": 100, "currency": "GHS"},
    )

    assert retry.status_code == 502
    assert retry.json()["message"] == "Insufficient funds"
    assert retry.headers.get("X-Cache-Hit") == "true"
    assert provider_calls == 1
    async with session_factory() as session:
        record = await session.scalar(
            select(IdempotencyPaymentModel).where(
                IdempotencyPaymentModel.idempotency_key == "reconcile-failed-001"
            )
        )
    assert record is not None
    assert record.status == IdempotencyStatus.FAILED.value


async def test_unknown_provider_outcome_returns_202_and_reconciles_idempotently(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    provider_calls = 0
    lookup_calls = 0
    original_lookup = provider.lookup

    async def timeout_charge(**_kwargs: object) -> ProviderChargeResult:
        nonlocal provider_calls
        provider_calls += 1
        raise TimeoutError("Provider gateway timed out")

    async def uncertain_lookup(payment_reference: str) -> ProviderChargeResult:
        nonlocal lookup_calls
        lookup_calls += 1
        if lookup_calls == 1:
            raise TimeoutError("Provider status lookup timed out")
        return await original_lookup(payment_reference)

    provider.charge = timeout_charge  # type: ignore[method-assign]
    provider.lookup = uncertain_lookup  # type: ignore[method-assign]

    first = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "unknown-001"},
        json={"amount": 100, "currency": "GHS"},
    )
    assert first.status_code == 202
    body = first.json()
    assert body["success"] is True
    assert body["status_code"] == 202
    assert body["data"]["payment_status"] == "PENDING_RECONCILIATION"
    payment_ref = body["data"]["payment_reference"]
    async with session_factory() as session:
        record = await session.scalar(
            select(IdempotencyPaymentModel).where(
                IdempotencyPaymentModel.idempotency_key == "unknown-001"
            )
        )
    assert record is not None
    assert record.status == IdempotencyStatus.PENDING_RECONCILIATION.value

    # The request triggers a provider status check; a lookup timeout stays unresolved.
    retry_before = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "unknown-001"},
        json={"amount": 100, "currency": "GHS"},
    )
    assert retry_before.status_code == 202
    assert retry_before.json()["data"]["payment_reference"] == payment_ref
    assert lookup_calls == 1
    async with session_factory() as session:
        record = await session.scalar(
            select(IdempotencyPaymentModel).where(
                IdempotencyPaymentModel.idempotency_key == "unknown-001"
            )
        )
        assert record is not None
        assert record.status == IdempotencyStatus.PENDING_RECONCILIATION.value

    # A later retry finds the provider still cannot confirm the payment.
    retry_unknown = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "unknown-001"},
        json={"amount": 100, "currency": "GHS"},
    )
    assert retry_unknown.status_code == 202
    assert retry_unknown.json()["data"]["payment_reference"] == payment_ref
    assert lookup_calls == 2
    assert provider_calls == 1
    async with session_factory() as session:
        record = await session.scalar(
            select(IdempotencyPaymentModel).where(
                IdempotencyPaymentModel.idempotency_key == "unknown-001"
            )
        )
        assert record is not None
        assert record.status == IdempotencyStatus.PENDING_RECONCILIATION.value

    # A later retry sees the provider-confirmed success and returns it.
    provider.seed_transaction(
        payment_reference=payment_ref,
        status=ProviderPaymentStatus.SUCCESS,
    )
    retry_succeeded = await client.post(
        "/process-payment_api",
        headers={"Idempotency-Key": "unknown-001"},
        json={"amount": 100, "currency": "GHS"},
    )
    assert retry_succeeded.status_code == 200
    assert retry_succeeded.headers.get("X-Cache-Hit") == "true"
    assert retry_succeeded.json()["data"]["payment_reference"] == payment_ref
    assert provider_calls == 1
    assert lookup_calls == 3

    async with session_factory() as session:
        record = await session.scalar(
            select(IdempotencyPaymentModel).where(
                IdempotencyPaymentModel.idempotency_key == "unknown-001"
            )
        )
        assert record is not None
        assert record.status == IdempotencyStatus.SUCCEEDED.value


async def test_app_startup_does_not_reconcile_pending_payments_automatically(
    test_settings: Settings,
    provider: SimulatedPaymentProvider,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch,
) -> None:
    payment_reference = "PAY-NO-AUTO-001"
    async with session_factory() as session:
        session.add(
            IdempotencyPaymentModel(
                idempotency_key="no-auto-reconcile",
                request_fingerprint=compute_payload_fingerprint(
                    {"amount": 100, "currency": "GHS"}
                ),
                status=IdempotencyStatus.PENDING_RECONCILIATION.value,
                payment_reference=payment_reference,
                amount=Decimal("100.00"),
                currency="GHS",
            )
        )
        await session.commit()

    lookup_calls = 0
    original_lookup = provider.lookup

    async def count_lookup(reference: str) -> ProviderChargeResult:
        nonlocal lookup_calls
        lookup_calls += 1
        return await original_lookup(reference)

    provider.lookup = count_lookup  # type: ignore[method-assign]
    monkeypatch.setattr(payment_lifespan, "get_settings", lambda: test_settings)
    monkeypatch.setattr(
        payment_lifespan,
        "SimulatedPaymentProvider",
        lambda processing_delay_seconds: provider,
    )
    with TestClient(app):
        await asyncio.sleep(0.05)

    assert lookup_calls == 0
    async with session_factory() as session:
        record = await session.scalar(
            select(IdempotencyPaymentModel).where(
                IdempotencyPaymentModel.idempotency_key == "no-auto-reconcile"
            )
        )
    assert record is not None
    assert record.status == IdempotencyStatus.PENDING_RECONCILIATION.value
