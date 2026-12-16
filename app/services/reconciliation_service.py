"""Check unresolved payments with the provider and save confirmed status changes."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.payment import IdempotencyPaymentModel, IdempotencyStatus, ProviderPaymentStatus
from app.services.payment_provider import SimulatedPaymentProvider


class ReconciliationService:
    """Look up an existing payment without submitting another charge."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        provider: SimulatedPaymentProvider,
        stale_processing_timeout_seconds: float = 30.0,
    ) -> None:
        self._session_factory = session_factory
        self._provider = provider
        self._stale_processing_timeout_seconds = stale_processing_timeout_seconds

    async def reconcile_payment(
        self,
        idempotency_key: str,
    ) -> IdempotencyPaymentModel | None:
        """Look up one unresolved payment and return its latest database record."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(IdempotencyPaymentModel).where(
                    IdempotencyPaymentModel.idempotency_key == idempotency_key
                )
            )
            payment = result.scalar_one_or_none()

        if payment is None:
            return None

        if payment.status not in (
            IdempotencyStatus.PROCESSING.value,
            IdempotencyStatus.PENDING_RECONCILIATION.value,
        ):
            return payment

        stale_before = datetime.now(UTC) - timedelta(
            seconds=self._stale_processing_timeout_seconds
        )
        if (
            payment.status == IdempotencyStatus.PROCESSING.value
            and payment.updated_at > stale_before
        ):
            # Another request may still be charging this payment. Let it finish first.
            return payment

        try:
            provider_result = await self._provider.lookup(payment.payment_reference)
        except Exception:
            # If the lookup fails, keep the payment unresolved for another retry.
            provider_result = None

        if provider_result is None or provider_result.status == ProviderPaymentStatus.UNKNOWN:
            if payment.status == IdempotencyStatus.PROCESSING.value:
                await self._update_status(
                    idempotency_key,
                    IdempotencyStatus.PENDING_RECONCILIATION,
                )
        elif provider_result.status == ProviderPaymentStatus.SUCCESS:
            await self._update_status(idempotency_key, IdempotencyStatus.SUCCEEDED)
        elif provider_result.status == ProviderPaymentStatus.FAILED:
            await self._update_status(idempotency_key, IdempotencyStatus.FAILED)

        async with self._session_factory() as session:
            result = await session.execute(
                select(IdempotencyPaymentModel).where(
                    IdempotencyPaymentModel.idempotency_key == idempotency_key
                )
            )
            return result.scalar_one_or_none()

    async def _update_status(
        self,
        idempotency_key: str,
        status: IdempotencyStatus,
    ) -> None:
        """Update an unresolved record without overwriting a terminal result."""
        now = datetime.now(UTC)
        values: dict[str, object] = {"status": status.value, "updated_at": now}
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
