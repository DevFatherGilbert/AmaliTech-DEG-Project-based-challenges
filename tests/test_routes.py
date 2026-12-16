"""Tests that removed routes are not available."""

import httpx


async def test_health_endpoint_is_not_registered(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/health")

    assert response.status_code == 404
