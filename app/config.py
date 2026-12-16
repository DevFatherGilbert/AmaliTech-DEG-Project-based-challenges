"""Application configuration loaded from environment variables."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings backed by environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Idempotency Gateway"
    app_env: str = "development"

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/idempotency_gateway"
    test_database_url: str = (
        "postgresql+asyncpg://postgres:postgres@localhost:5432/idempotency_gateway_test"
    )

    payment_processing_delay_seconds: float = 2.0
    idempotency_poll_interval_seconds: float = 0.1
    stale_processing_timeout_seconds: float = 30.0


def get_settings() -> Settings:
    """Read application settings from environment variables and .env."""
    return Settings()
