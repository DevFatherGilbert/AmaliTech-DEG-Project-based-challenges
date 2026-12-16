"""Simulated payment provider with provider-side idempotency and status lookup."""

import asyncio
from dataclasses import dataclass
from decimal import Decimal

from app.models.payment import ProviderPaymentStatus


@dataclass
class ProviderChargeResult:
    """Outcome of a provider charge or status lookup."""

    payment_reference: str
    status: ProviderPaymentStatus
    reason: str | None = None


class SimulatedPaymentProvider:
    """Deterministic provider simulator supporting idempotent charges and lookups."""

    def __init__(self, processing_delay_seconds: float = 2.0) -> None:
        self._processing_delay_seconds = processing_delay_seconds
        self._transactions: dict[str, ProviderChargeResult] = {}
        self.charge_executions: int = 0

    async def charge(
        self,
        *,
        payment_reference: str,
        amount: Decimal,
        currency: str,
    ) -> ProviderChargeResult:
        """Execute a charge idempotently by payment reference."""
        if payment_reference in self._transactions:
            return self._transactions[payment_reference]

        if self._processing_delay_seconds > 0:
            await asyncio.sleep(self._processing_delay_seconds)

        if payment_reference in self._transactions:
            return self._transactions[payment_reference]

        self.charge_executions += 1
        result = ProviderChargeResult(
            payment_reference=payment_reference,
            status=ProviderPaymentStatus.SUCCESS,
        )
        self._transactions[payment_reference] = result
        return result

    async def lookup(self, payment_reference: str) -> ProviderChargeResult:
        """Look up the current status of a transaction at the provider."""
        if payment_reference in self._transactions:
            return self._transactions[payment_reference]
        return ProviderChargeResult(
            payment_reference=payment_reference,
            status=ProviderPaymentStatus.UNKNOWN,
            reason="Transaction not found at provider.",
        )

    def seed_transaction(
        self,
        *,
        payment_reference: str,
        status: ProviderPaymentStatus,
        reason: str | None = None,
    ) -> None:
        """Seed a deterministic transaction outcome for recovery scenarios."""
        self._transactions[payment_reference] = ProviderChargeResult(
            payment_reference=payment_reference,
            status=status,
            reason=reason,
        )
