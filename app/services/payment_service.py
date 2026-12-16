"""Payment processing, idempotency, and PostgreSQL concurrency coordination."""

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.payment import IdempotencyPaymentModel, IdempotencyStatus, ProviderPaymentStatus
from app.services.payment_provider import SimulatedPaymentProvider
from app.services.reconciliation_service import ReconciliationService
from app.utils.fingerprint import (
    compute_payload_fingerprint,
    normalize_amount,
    normalize_currency,
)


class IdempotencyConflictError(Exception):
    """An idempotency key was reused with a different normalized request."""


@dataclass
class PaymentExecutionResult:
    """Payment state needed by the API to construct an HTTP response."""

    status: IdempotencyStatus
    payment_reference: str
    amount: Decimal
    currency: str
    provider_message: str | None = None
    cache_hit: bool = False


class PaymentService:
    """Coordinate payment execution and idempotent requests across workers."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        provider: SimulatedPaymentProvider,
        reconciliation_service: ReconciliationService,
        poll_interval_seconds: float = 0.1,
    ) -> None:
        self._session_factory = session_factory
        self._provider = provider
        self._reconciliation_service = reconciliation_service
        self._poll_interval_seconds = poll_interval_seconds

    async def process_payment(
        self,
        *,
        idempotency_key: str,
        amount: Decimal | int | float,
        currency: str,
        request_payload: dict[str, Any] | None = None,
    ) -> PaymentExecutionResult:
        """Reserve the key, charge once, and return the resulting payment state."""
        normalized_amount = normalize_amount(amount)
        normalized_currency = normalize_currency(currency)
        fingerprint_payload = dict(request_payload or {})
        fingerprint_payload["amount"] = normalized_amount
        fingerprint_payload["currency"] = normalized_currency
        request_fingerprint = compute_payload_fingerprint(fingerprint_payload)
        payment_reference = f"PAY-{uuid.uuid4().hex[:12].upper()}"

        async with self._session_factory() as session:
            # PostgreSQL's unique key constraint chooses one request to own this payment.
            stmt = (
                pg_insert(IdempotencyPaymentModel)
                .values(
                    idempotency_key=idempotency_key,
                    request_fingerprint=request_fingerprint,
                    status=IdempotencyStatus.PROCESSING.value,
                    payment_reference=payment_reference,
                    amount=normalized_amount,
                    currency=normalized_currency,
                )
                .on_conflict_do_nothing(index_elements=["idempotency_key"])
                .returning(IdempotencyPaymentModel)
            )
            inserted = (await session.execute(stmt)).scalar_one_or_none()
            if inserted is not None:
                # Save the reservation before contacting the provider.
                await session.commit()
                record = inserted
                created = True
            else:
                result = await session.execute(
                    select(IdempotencyPaymentModel).where(
                        IdempotencyPaymentModel.idempotency_key == idempotency_key
                    )
                )
                record = result.scalar_one_or_none()
                if record is None:
                    raise RuntimeError(
                        f"Idempotency key '{idempotency_key}' conflicted on insert "
                        "but was not found."
                    )
                created = False

        if not created:
            if record.request_fingerprint != request_fingerprint:
                raise IdempotencyConflictError(
                    "Idempotency key already used for a different request body."
                )
            if record.status in (
                IdempotencyStatus.SUCCEEDED.value,
                IdempotencyStatus.FAILED.value,
            ):
                return await self._result_for_record(record, cache_hit=True)
            return await self._reconcile_existing_payment(record)

        return await self._execute_as_owner(
            idempotency_key=idempotency_key,
            payment_reference=record.payment_reference,
            amount=normalized_amount,
            currency=normalized_currency,
        )

    async def _wait_for_completion(
        self,
        initial_record: IdempotencyPaymentModel,
    ) -> PaymentExecutionResult:
        """Poll short independent sessions while another worker owns this key."""
        while True:
            await asyncio.sleep(self._poll_interval_seconds)
            async with self._session_factory() as session:
                result = await session.execute(
                    select(IdempotencyPaymentModel).where(
                        IdempotencyPaymentModel.idempotency_key
                        == initial_record.idempotency_key
                    )
                )
                latest = result.scalar_one_or_none()

            if latest is None:
                return self._pending_result(initial_record)
            if latest.status in (
                IdempotencyStatus.SUCCEEDED.value,
                IdempotencyStatus.FAILED.value,
            ):
                return await self._result_for_record(latest, cache_hit=True)
            if latest.status == IdempotencyStatus.PENDING_RECONCILIATION.value:
                return await self._reconcile_existing_payment(latest)

            # Check whether this PROCESSING record has become stale and needs reconciliation.
            await self._reconciliation_service.reconcile_payment(
                latest.idempotency_key
            )

    async def _reconcile_existing_payment(
        self,
        payment: IdempotencyPaymentModel,
    ) -> PaymentExecutionResult:
        """Check an existing unresolved payment without submitting another charge."""
        latest = await self._reconciliation_service.reconcile_payment(
            payment.idempotency_key
        )
        if latest is None:
            return self._pending_result(payment)

        if latest.status in (
            IdempotencyStatus.SUCCEEDED.value,
            IdempotencyStatus.FAILED.value,
        ):
            return await self._result_for_record(latest, cache_hit=True)

        if latest.status == IdempotencyStatus.PROCESSING.value:
            return await self._wait_for_completion(latest)

        return self._pending_result(latest)

    @staticmethod
    def _pending_result(payment: IdempotencyPaymentModel) -> PaymentExecutionResult:
        return PaymentExecutionResult(
            status=IdempotencyStatus.PENDING_RECONCILIATION,
            payment_reference=payment.payment_reference,
            amount=payment.amount,
            currency=payment.currency,
        )

    async def _execute_as_owner(
        self,
        *,
        idempotency_key: str,
        payment_reference: str,
        amount: Decimal,
        currency: str,
    ) -> PaymentExecutionResult:
        """Call the provider once and persist only the resulting operation state."""
        try:
            provider_result = await self._provider.charge(
                payment_reference=payment_reference,
                amount=amount,
                currency=currency,
            )
        except Exception:
            # A timeout may happen after the provider has already processed the payment.
            await self._update_status(
                idempotency_key,
                IdempotencyStatus.PENDING_RECONCILIATION,
            )
            return PaymentExecutionResult(
                status=IdempotencyStatus.PENDING_RECONCILIATION,
                payment_reference=payment_reference,
                amount=amount,
                currency=currency,
            )

        if provider_result.status == ProviderPaymentStatus.SUCCESS:
            status = IdempotencyStatus.SUCCEEDED
        elif provider_result.status == ProviderPaymentStatus.FAILED:
            status = IdempotencyStatus.FAILED
        else:
            status = IdempotencyStatus.PENDING_RECONCILIATION

        await self._update_status(idempotency_key, status)
        return PaymentExecutionResult(
            status=status,
            payment_reference=payment_reference,
            amount=amount,
            currency=currency,
            provider_message=provider_result.reason,
        )

    async def _update_status(
        self,
        idempotency_key: str,
        status: IdempotencyStatus,
    ) -> None:
        """Update an unresolved record without overwriting a terminal state."""
        now = datetime.now(UTC)
        values: dict[str, object] = {
            "status": status.value,
            "updated_at": now,
        }
        if status in (IdempotencyStatus.SUCCEEDED, IdempotencyStatus.FAILED):
            values["completed_at"] = now

        async with self._session_factory() as session:
            await session.execute(
                update(IdempotencyPaymentModel)
                .where(
                    IdempotencyPaymentModel.idempotency_key == idempotency_key,
                    IdempotencyPaymentModel.status.in_(
                        [
                            IdempotencyStatus.PROCESSING.value,
                            IdempotencyStatus.PENDING_RECONCILIATION.value,
                        ]
                    ),
                )
                .values(**values)
            )
            await session.commit()

    async def _result_for_record(
        self,
        record: IdempotencyPaymentModel,
        *,
        cache_hit: bool,
    ) -> PaymentExecutionResult:
        """Build a replay result, consulting the provider for a failure explanation."""
        failure_message = None
        if record.status == IdempotencyStatus.FAILED.value:
            try:
                provider_result = await self._provider.lookup(record.payment_reference)
                if provider_result.status == ProviderPaymentStatus.FAILED:
                    failure_message = provider_result.reason
            except Exception:
                pass
        return PaymentExecutionResult(
            status=IdempotencyStatus(record.status),
            payment_reference=record.payment_reference,
            amount=record.amount,
            currency=record.currency,
            cache_hit=cache_hit,
            provider_message=failure_message,
        )
