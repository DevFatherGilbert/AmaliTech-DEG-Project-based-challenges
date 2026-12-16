"""Concurrency tests verifying PostgreSQL coordination across simultaneous requests."""

import asyncio
from decimal import Decimal

import httpx
from app.database.connection import create_session_factory
from app.models.payment import IdempotencyPaymentModel, IdempotencyStatus, ProviderPaymentStatus
from app.services.payment_provider import SimulatedPaymentProvider
from app.services.payment_service import PaymentService
from app.services.reconciliation_service import ReconciliationService
from app.utils.fingerprint import compute_payload_fingerprint
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker


async def test_concurrent_identical_requests_process_only_once(
    db_engine: AsyncEngine,
) -> None:
    provider = SimulatedPaymentProvider(processing_delay_seconds=0.2)
    request_count = 8
    query_session_factory = create_session_factory(db_engine)
    services = [
        PaymentService(
            session_factory=session_factory,
            provider=provider,
            reconciliation_service=ReconciliationService(
                session_factory=session_factory,
                provider=provider,
                stale_processing_timeout_seconds=1.0,
            ),
            poll_interval_seconds=0.02,
        )
        for session_factory in (
            create_session_factory(db_engine) for _ in range(request_count)
        )
    ]

    results = await asyncio.gather(
        *(
            service.process_payment(
                idempotency_key="concurrent-001",
                amount=Decimal("100.00"),
                currency="GHS",
            )
            for service in services
        )
    )

    assert all(result.status == IdempotencyStatus.SUCCEEDED for result in results)
    assert len({result.payment_reference for result in results}) == 1
    assert sum(not result.cache_hit for result in results) == 1
    assert sum(result.cache_hit for result in results) == request_count - 1
    assert provider.charge_executions == 1

    async with query_session_factory() as session:
        count = await session.scalar(select(func.count(IdempotencyPaymentModel.id)))
        assert count == 1


async def test_concurrent_conflicting_payloads_reject_one_with_409(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # Increase delay slightly so both requests overlap in flight.
    provider._processing_delay_seconds = 0.2

    r1, r2 = await asyncio.gather(
        client.post(
            "/process-payment_api",
            headers={"Idempotency-Key": "concurrent-conflict"},
            json={"amount": 100, "currency": "GHS"},
        ),
        client.post(
            "/process-payment_api",
            headers={"Idempotency-Key": "concurrent-conflict"},
            json={"amount": 250, "currency": "GHS"},
        ),
    )

    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [200, 409]
    assert provider.charge_executions == 1

    async with session_factory() as session:
        count = await session.scalar(select(func.count(IdempotencyPaymentModel.id)))
        assert count == 1


async def test_concurrent_retries_reconcile_one_existing_payment(
    client: httpx.AsyncClient,
    provider: SimulatedPaymentProvider,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment_reference = "PAY-RECONCILE-001"
    provider.seed_transaction(
        payment_reference=payment_reference,
        status=ProviderPaymentStatus.SUCCESS,
    )

    async with session_factory() as session:
        session.add(
            IdempotencyPaymentModel(
                idempotency_key="concurrent-reconcile",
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

    responses = await asyncio.gather(
        *(
            client.post(
                "/process-payment_api",
                headers={"Idempotency-Key": "concurrent-reconcile"},
                json={"amount": 100, "currency": "GHS"},
            )
            for _ in range(8)
        )
    )

    assert all(response.status_code == 200 for response in responses)
    assert all(response.headers.get("X-Cache-Hit") == "true" for response in responses)
    assert all(
        response.json()["data"]["payment_reference"] == payment_reference
        for response in responses
    )
    assert provider.charge_executions == 0
    async with session_factory() as session:
        count = await session.scalar(select(func.count(IdempotencyPaymentModel.id)))
        assert count == 1
