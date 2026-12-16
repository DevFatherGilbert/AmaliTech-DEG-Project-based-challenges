"""Create and close the services used while the FastAPI application is running."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import get_settings
from app.database.connection import create_engine, create_session_factory
from app.services.payment_provider import SimulatedPaymentProvider
from app.services.payment_service import PaymentService
from app.services.reconciliation_service import ReconciliationService


@asynccontextmanager
async def payment_lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Create the database and payment services when the app starts."""
    settings = get_settings()
    engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    provider = SimulatedPaymentProvider(
        processing_delay_seconds=settings.payment_processing_delay_seconds,
    )
    reconciliation_service = ReconciliationService(
        session_factory=session_factory,
        provider=provider,
        stale_processing_timeout_seconds=settings.stale_processing_timeout_seconds,
    )
    _app.state.payment_service = PaymentService(
        session_factory=session_factory,
        provider=provider,
        reconciliation_service=reconciliation_service,
        poll_interval_seconds=settings.idempotency_poll_interval_seconds,
    )

    try:
        yield
    finally:
        await engine.dispose()
