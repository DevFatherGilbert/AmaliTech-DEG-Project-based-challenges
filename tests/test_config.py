import pytest
from app.config import Settings
from sqlalchemy.engine import make_url


def test_normalize_database_url_for_asyncpg_with_ssl_options() -> None:
    with pytest.warns(RuntimeWarning, match="does not support the channel_binding"):
        settings = Settings(
            database_url=(
                "postgresql://user:password@localhost/database"
                "?sslmode=require&channel_binding=require"
            )
        )

    url = make_url(settings.database_url)

    assert url.drivername == "postgresql+asyncpg"
    assert url.query == {"ssl": "require"}
