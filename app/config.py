"""Application configuration loaded from environment variables."""

import warnings

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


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

    @field_validator("database_url", "test_database_url")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        """Convert hosted PostgreSQL URLs and SSL options to asyncpg format."""
        url = make_url(value)
        if url.drivername in {"postgres", "postgresql"}:
            url = url.set(drivername="postgresql+asyncpg")

        if url.drivername != "postgresql+asyncpg":
            return url.render_as_string(hide_password=False)

        query = dict(url.query)
        sslmode = query.pop("sslmode", None)
        if sslmode is not None:
            query.setdefault("ssl", sslmode)
        if query.pop("channel_binding", None) is not None:
            warnings.warn(
                "asyncpg does not support the channel_binding URL option; "
                "TLS remains enabled according to sslmode.",
                RuntimeWarning,
                stacklevel=2,
            )
        return url.set(query=query).render_as_string(hide_password=False)


def get_settings() -> Settings:
    """Read application settings from environment variables and .env."""
    return Settings()
