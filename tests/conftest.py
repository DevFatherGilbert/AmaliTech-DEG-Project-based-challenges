"""Shared Pytest fixtures for PostgreSQL integration and HTTPX API tests."""

from collections.abc import AsyncGenerator

import httpx
import pytest
from app.config import Settings, get_settings
from app.database.base import Base
from app.database.connection import create_engine, create_session_factory
from app.main import app
from app.models.payment import IdempotencyPaymentModel  # noqa: F401
from app.services.payment_provider import SimulatedPaymentProvider
from app.services.payment_service import PaymentService
from app.services.reconciliation_service import ReconciliationService
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker


@pytest.fixture
def test_settings() -> Settings:
    """Return Settings pointing to TEST_DATABASE_URL with fast test timings."""
    base = get_settings()
    return Settings(
        app_env="test",
        database_url=base.test_database_url,
        test_database_url=base.test_database_url,
        payment_processing_delay_seconds=0.05,
        idempotency_poll_interval_seconds=0.02,
        stale_processing_timeout_seconds=1.0,
    )


@pytest.fixture
async def db_engine(test_settings: Settings) -> AsyncGenerator[AsyncEngine, None]:
    """Create schema on test PostgreSQL DB and truncate between tests."""
    engine = create_engine(test_settings.test_database_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("TRUNCATE TABLE idempotency_payments"))
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def session_factory(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Return an async session factory bound to the test engine."""
    return create_session_factory(db_engine)


@pytest.fixture
def provider() -> SimulatedPaymentProvider:
    """Return a fast deterministic payment provider for tests."""
    return SimulatedPaymentProvider(processing_delay_seconds=0.05)


@pytest.fixture
async def client(
    test_settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    provider: SimulatedPaymentProvider,
) -> AsyncGenerator[httpx.AsyncClient, None]:
    """Return an HTTPX AsyncClient wired to the FastAPI app and test DB."""
    reconciliation_service = ReconciliationService(
        session_factory=session_factory,
        provider=provider,
        stale_processing_timeout_seconds=test_settings.stale_processing_timeout_seconds,
    )
    app.state.payment_service = PaymentService(
        session_factory=session_factory,
        provider=provider,
        reconciliation_service=reconciliation_service,
        poll_interval_seconds=test_settings.idempotency_poll_interval_seconds,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        yield async_client
