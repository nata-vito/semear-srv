from httpx import AsyncClient


async def test_health_endpoint(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "Semear API"


async def test_public_tenant_config_fallback(client: AsyncClient) -> None:
    response = await client.get(
        "/api/v1/tenants/public/config",
        headers={"X-Tenant-Domain": "demo.igreja.local"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["is_platform_default"] is True
    assert body["domain"] == "demo.igreja.local"
    assert body["theme"]["primary_color"] == "#1E40AF"
