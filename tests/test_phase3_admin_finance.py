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


async def test_phase3_admin_inflows_for_member_outflows_balance_sheet_and_closing(
    client: AsyncClient,
) -> None:
    domain = "financeiro.fase3.org.br"
    reg = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja Fase 3",
            "slug": "igreja-fase-3",
            "custom_domain": domain,
            "initial_admin_name": "Pr. Roberto",
            "initial_admin_email": "roberto@fase3.org.br",
        },
    )
    assert reg.status_code == 201

    admin_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "roberto@fase3.org.br", "full_name": "Pr. Roberto"},
    )
    admin_token = admin_login.json()["access_token"]
    admin_headers = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {admin_token}",
    }

    member_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "jose.membro@gmail.com", "full_name": "José Ferreira"},
    )
    member_token = member_login.json()["access_token"]
    member_user_id = member_login.json()["session"]["user_id"]
    member_headers = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {member_token}",
    }

    # Member must be forbidden from admin endpoints
    forb = await client.get("/api/v1/finance/admin/inflows", headers=member_headers)
    assert forb.status_code == 403

    # 1. Admin lists church members
    members_resp = await client.get("/api/v1/finance/admin/members", headers=admin_headers)
    assert members_resp.status_code == 200
    assert any(m["user_id"] == member_user_id for m in members_resp.json())

    # 2. Fetch categories & create a custom EXPENSE category
    cats_resp = await client.get("/api/v1/finance/categories", headers=admin_headers)
    cats = cats_resp.json()
    dizimo = next(c for c in cats if c["name"] == "Dízimo")
    oferta = next(c for c in cats if c["name"] == "Oferta")
    aluguel = next(c for c in cats if c["name"] == "Aluguel")

    custom_cat = await client.post(
        "/api/v1/finance/admin/categories",
        headers=admin_headers,
        json={"name": "Som e Mídia", "kind": "EXPENSE"},
    )
    assert custom_cat.status_code == 201

    # 3. Admin creates an inflow ON BEHALF OF a specific member (e.g. elderly member envelope)
    on_behalf = await client.post(
        "/api/v1/finance/admin/inflows",
        headers=admin_headers,
        data={
            "category_id": dizimo["category_id"],
            "amount": "800.00",
            "competence_date": "2026-06-05",
            "payment_method": "CASH_ENVELOPE",
            "member_user_id": member_user_id,
            "description": "Envelope entregue no culto de domingo",
        },
    )
    assert on_behalf.status_code == 201, on_behalf.text
    assert on_behalf.json()["status"] == "CONFIRMED"
    assert on_behalf.json()["member_user_id"] == member_user_id

    # Verify it appears immediately in José's own Member Portal history & evolution!
    jose_hist = await client.get(
        "/api/v1/finance/contributions/me?year=2026&month=6",
        headers=member_headers,
    )
    assert jose_hist.status_code == 200
    assert len(jose_hist.json()) == 1
    assert jose_hist.json()[0]["status"] == "CONFIRMED"
    assert jose_hist.json()[0]["amount"] == "800.00"

    # 4. Admin creates an anonymous worship offering
    anon = await client.post(
        "/api/v1/finance/admin/inflows",
        headers=admin_headers,
        data={
            "category_id": oferta["category_id"],
            "amount": "350.00",
            "competence_date": "2026-06-08",
            "payment_method": "CASH_ENVELOPE",
            "description": "Oferta geral do culto",
        },
    )
    assert anon.status_code == 201
    assert anon.json()["member_user_id"] is None

    # 5. Member submits a PENDING contribution; Admin tries closing month while pending -> 409!
    fake_png = b"\x89PNG\r\n\x1a\nreceipt"
    pending_tx = await client.post(
        "/api/v1/finance/contributions",
        headers=member_headers,
        data={
            "category_id": dizimo["category_id"],
            "amount": "200.00",
            "competence_date": "2026-06-15",
            "payment_method": "PIX",
        },
        files={"receipt": ("pix.png", fake_png, "image/png")},
    )
    assert pending_tx.status_code == 201
    pending_id = pending_tx.json()["transaction_id"]

    blocked_close = await client.post(
        "/api/v1/finance/admin/balance-sheet/close",
        headers=admin_headers,
        json={"year": 2026, "month": 6},
    )
    assert blocked_close.status_code == 409
    assert blocked_close.json()["error"]["code"] == "PENDING_INFLOWS_EXIST"

    # 6. Admin confirms the pending contribution
    confirm_resp = await client.post(
        f"/api/v1/finance/admin/inflows/{pending_id}/review",
        headers=admin_headers,
        json={"decision": "CONFIRMED"},
    )
    assert confirm_resp.status_code == 200
    assert confirm_resp.json()["status"] == "CONFIRMED"

    # 7. Admin registers an expense (outflow) in June
    outflow = await client.post(
        "/api/v1/finance/admin/outflows",
        headers=admin_headers,
        data={
            "category_id": aluguel["category_id"],
            "amount": "450.00",
            "competence_date": "2026-06-10",
            "payment_method": "TRANSFER",
            "description": "Aluguel do templo - Junho",
        },
    )
    assert outflow.status_code == 201

    # 8. Balance sheet for June 2026: 0 + (800 + 350 + 200) - 450 = 900.00
    bs_resp = await client.get(
        "/api/v1/finance/admin/balance-sheet?year=2026&month=6",
        headers=admin_headers,
    )
    assert bs_resp.status_code == 200
    bs = bs_resp.json()
    assert bs["opening_balance"] == "0.00"
    assert bs["total_income"] == "1350.00"
    assert bs["total_expense"] == "450.00"
    assert bs["closing_balance"] == "900.00"
    assert bs["is_closed"] is False

    # 9. Close June 2026 balance sheet -> succeeds, then blocks retroactive entries!
    closed_resp = await client.post(
        "/api/v1/finance/admin/balance-sheet/close",
        headers=admin_headers,
        json={"year": 2026, "month": 6, "notes": "Aprovado em assembleia."},
    )
    assert closed_resp.status_code == 200
    assert closed_resp.json()["is_closed"] is True

    retro_blocked = await client.post(
        "/api/v1/finance/admin/outflows",
        headers=admin_headers,
        data={
            "category_id": aluguel["category_id"],
            "amount": "50.00",
            "competence_date": "2026-06-20",
        },
    )
    assert retro_blocked.status_code == 409
    assert retro_blocked.json()["error"]["code"] == "PERIOD_CLOSED"

    # 10. Export CSV & check church evolution
    csv_resp = await client.get(
        "/api/v1/finance/admin/balance-sheet/export?year=2026&month=6",
        headers=admin_headers,
    )
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "1350.00" in csv_resp.text
    assert "900.00" in csv_resp.text

    evo_resp = await client.get(
        "/api/v1/finance/admin/evolution?year=2026",
        headers=admin_headers,
    )
    assert evo_resp.status_code == 200
    evo = evo_resp.json()
    assert evo["total_income"] == "1350.00"
    assert evo["total_expense"] == "450.00"
    assert evo["net_balance"] == "900.00"
    # June is index 5
    assert evo["monthly_series"][5]["income_total"] == "1350.00"
    assert evo["monthly_series"][5]["expense_total"] == "450.00"
