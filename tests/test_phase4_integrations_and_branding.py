from pathlib import Path

import pytest
from httpx import AsyncClient

from app.core.config import get_settings


@pytest.fixture(autouse=True)
def isolated_storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_STORAGE_PATH", str(tmp_path))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def test_phase4_api_keys_whatsapp_agent_and_branding_update(
    client: AsyncClient,
) -> None:
    domain = "financeiro.fase4.org.br"
    reg = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja Fase 4",
            "slug": "igreja-fase-4",
            "custom_domain": domain,
            "initial_admin_name": "Pr. Daniel",
            "initial_admin_email": "daniel@fase4.org.br",
        },
    )
    assert reg.status_code == 201

    admin_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "daniel@fase4.org.br", "full_name": "Pr. Daniel"},
    )
    admin_headers = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {admin_login.json()['access_token']}",
    }

    # Onboard a member with WhatsApp phone number
    m_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "lucas.wa@gmail.com", "full_name": "Lucas WhatsApp"},
    )
    m_headers = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {m_login.json()['access_token']}",
    }
    onboard = await client.post(
        "/api/v1/auth/onboarding",
        headers=m_headers,
        json={
            "full_name": "Lucas WhatsApp",
            "phone": "11955554444",
            "congregation": "Campus Norte",
            "request_admin_access": False,
        },
    )
    assert onboard.status_code == 200

    # 1. Admin creates a WhatsApp-scoped API key (without reports:read)
    key_resp = await client.post(
        "/api/v1/integrations/api-keys",
        headers=admin_headers,
        json={
            "name": "Bot WhatsApp Oficial",
            "scopes": ["contributions:create", "contributions:read", "whatsapp:webhook"],
        },
    )
    assert key_resp.status_code == 201, key_resp.text
    key_data = key_resp.json()
    raw_key = key_data["raw_api_key"]
    key_id = key_data["key_id"]
    assert raw_key.startswith("smr_live_")

    # Listing keys should never leak raw_api_key
    list_keys = await client.get("/api/v1/integrations/api-keys", headers=admin_headers)
    assert list_keys.status_code == 200
    assert len(list_keys.json()) == 1
    assert "raw_api_key" not in list_keys.json()[0]

    # 2. WhatsApp bot looks up member by phone using ONLY X-API-Key (no domain header needed!)
    lookup = await client.get(
        "/api/v1/integrations/members/by-phone?phone=11955554444",
        headers={"X-API-Key": raw_key},
    )
    assert lookup.status_code == 200, lookup.text
    assert lookup.json()["email"] == "lucas.wa@gmail.com"
    assert lookup.json()["phone"] == "+5511955554444"

    # 3. WhatsApp bot creates a contribution on behalf of the member + idempotent retry
    fake_png = b"\x89PNG\r\n\x1a\nwhatsapp-receipt"
    wa_tx = await client.post(
        "/api/v1/integrations/whatsapp/contributions",
        headers={"X-API-Key": raw_key, "Idempotency-Key": "wamid.12345"},
        data={
            "member_phone": "11955554444",
            "category_name": "Dízimo",
            "amount": "320.00",
            "competence_date": "2026-07-10",
            "payment_method": "PIX",
            "description": "Enviado via WhatsApp",
        },
        files={"receipt": ("wa_pix.png", fake_png, "image/png")},
    )
    assert wa_tx.status_code == 201, wa_tx.text
    assert wa_tx.json()["status"] == "PENDING"
    tx_id = wa_tx.json()["transaction_id"]

    wa_retry = await client.post(
        "/api/v1/integrations/whatsapp/contributions",
        headers={"X-API-Key": raw_key, "Idempotency-Key": "wamid.12345"},
        data={
            "member_phone": "11955554444",
            "category_name": "Dízimo",
            "amount": "320.00",
            "competence_date": "2026-07-10",
        },
        files={"receipt": ("wa_pix.png", fake_png, "image/png")},
    )
    assert wa_retry.status_code == 201
    assert wa_retry.json()["transaction_id"] == tx_id

    # 4. Scope enforcement: key without reports:read is rejected (403)
    forb_report = await client.get(
        "/api/v1/integrations/reports/balance-sheet?year=2026&month=7",
        headers={"X-API-Key": raw_key},
    )
    assert forb_report.status_code == 403
    assert forb_report.json()["error"]["code"] == "API_KEY_FORBIDDEN_SCOPE"

    # Key WITH reports:read succeeds (200)
    agent_key_resp = await client.post(
        "/api/v1/integrations/api-keys",
        headers=admin_headers,
        json={"name": "Agente Financeiro", "scopes": ["reports:read"]},
    )
    agent_key = agent_key_resp.json()["raw_api_key"]
    ok_report = await client.get(
        "/api/v1/integrations/reports/balance-sheet?year=2026&month=7",
        headers={"X-API-Key": agent_key},
    )
    assert ok_report.status_code == 200
    assert ok_report.json()["pending_income_count"] == 1

    # 5. Revoking key immediately blocks further requests (401)
    revoke = await client.delete(
        f"/api/v1/integrations/api-keys/{key_id}",
        headers=admin_headers,
    )
    assert revoke.status_code == 200
    assert revoke.json()["is_active"] is False

    after_revoke = await client.get(
        "/api/v1/integrations/members/by-phone?phone=11955554444",
        headers={"X-API-Key": raw_key},
    )
    assert after_revoke.status_code == 401

    # 6. Admin updates church white-label branding -> public config reflects immediately
    patch_resp = await client.patch(
        "/api/v1/tenants/me/branding",
        headers=admin_headers,
        json={
            "name": "Igreja Fase 4 Renovada",
            "primary_color": "#7C3AED",
            "accent_color": "#EC4899",
            "logo_url": "https://fase4.org.br/logo.png",
        },
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["theme"]["primary_color"] == "#7C3AED"

    public_cfg = await client.get(
        "/api/v1/tenants/public/config",
        headers={"X-Tenant-Domain": domain},
    )
    assert public_cfg.status_code == 200
    assert public_cfg.json()["name"] == "Igreja Fase 4 Renovada"
    assert public_cfg.json()["theme"]["primary_color"] == "#7C3AED"
    assert public_cfg.json()["theme"]["logo_url"] == "https://fase4.org.br/logo.png"
