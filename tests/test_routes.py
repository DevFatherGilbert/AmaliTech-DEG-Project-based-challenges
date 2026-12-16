"""Tests that removed routes are not available."""

import httpx


async def test_health_endpoint_is_registered(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
