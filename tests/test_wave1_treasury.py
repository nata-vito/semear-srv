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


async def _bootstrap_wave1(client: AsyncClient) -> dict[str, object]:
    domain = "financeiro.onda1.org.br"
    reg = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja Onda 1",
            "slug": "igreja-onda-1",
            "custom_domain": domain,
            "initial_admin_name": "Pr. André",
            "initial_admin_email": "andre@onda1.org.br",
        },
    )
    assert reg.status_code == 201

    admin_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "andre@onda1.org.br", "full_name": "Pr. André"},
    )
    m1_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "carlos.silva@gmail.com", "full_name": "Carlos Silva"},
    )
    m2_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "maria.oliveira@gmail.com", "full_name": "Maria Oliveira"},
    )

    return {
        "domain": domain,
        "admin_headers": {
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {admin_login.json()['access_token']}",
        },
        "m1_id": m1_login.json()["session"]["user_id"],
        "m1_headers": {
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {m1_login.json()['access_token']}",
        },
        "m2_id": m2_login.json()["session"]["user_id"],
        "m2_headers": {
            "X-Tenant-Domain": domain,
            "Authorization": f"Bearer {m2_login.json()['access_token']}",
        },
    }


async def test_wave1_dynamic_categories_crud_and_soft_delete(client: AsyncClient) -> None:
    ctx = await _bootstrap_wave1(client)
    admin_headers = ctx["admin_headers"]  # type: ignore[assignment]
    m1_headers = ctx["m1_headers"]  # type: ignore[assignment]

    # Create a custom INCOME category subject to Dízimo dos Dízimos
    created = await client.post(
        "/api/v1/finance/admin/categories",
        headers=admin_headers,
        json={
            "name": "Primícias",
            "kind": "INCOME",
            "subject_to_tithe_of_tithes": True,
            "sort_order": 5,
        },
    )
    assert created.status_code == 201, created.text
    cat_id = created.json()["category_id"]
    assert created.json()["subject_to_tithe_of_tithes"] is True

    # Rename & deactivate (soft-delete)
    updated = await client.patch(
        f"/api/v1/finance/admin/categories/{cat_id}",
        headers=admin_headers,
        json={"name": "Primícias Especiais", "is_active": False},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Primícias Especiais"
    assert updated.json()["is_active"] is False

    # Active-only member categories endpoint excludes deactivated category
    active_list = await client.get("/api/v1/finance/categories?kind=INCOME", headers=m1_headers)
    assert active_list.status_code == 200
    assert all(c["category_id"] != cat_id for c in active_list.json())

    # Admin include_inactive=true still returns it
    admin_list = await client.get(
        "/api/v1/finance/admin/categories?include_inactive=true",
        headers=admin_headers,
    )
    assert admin_list.status_code == 200
    assert any(c["category_id"] == cat_id and not c["is_active"] for c in admin_list.json())


async def test_wave1_member_search_individual_report_batch_approve_and_annual_tithe(
    client: AsyncClient,
) -> None:
    ctx = await _bootstrap_wave1(client)
    admin_headers = ctx["admin_headers"]  # type: ignore[assignment]
    m1_headers = ctx["m1_headers"]  # type: ignore[assignment]
    m2_headers = ctx["m2_headers"]  # type: ignore[assignment]
    m1_id = str(ctx["m1_id"])

    # 1. Member search by name
    search_resp = await client.get(
        "/api/v1/finance/admin/members?search=Carlos",
        headers=admin_headers,
    )
    assert search_resp.status_code == 200
    assert len(search_resp.json()) == 1
    assert search_resp.json()[0]["user_id"] == m1_id

    cats = (await client.get("/api/v1/finance/categories", headers=admin_headers)).json()
    dizimo = next(c for c in cats if c["name"] == "Dízimo")
    oferta = next(c for c in cats if c["name"] == "Oferta")
    aluguel = next(c for c in cats if c["name"] == "Aluguel")
    assert dizimo["subject_to_tithe_of_tithes"] is True
    assert oferta["subject_to_tithe_of_tithes"] is False

    fake_png = b"\x89PNG\r\n\x1a\nwave1"

    # 2. Month 1 (Jan 2026): confirmed tithe 100.00 -> close Jan 2026
    await client.post(
        "/api/v1/finance/admin/inflows",
        headers=admin_headers,
        data={
            "category_id": dizimo["category_id"],
            "amount": "100.00",
            "competence_date": "2026-01-10",
            "member_user_id": m1_id,
        },
    )
    close_jan = await client.post(
        "/api/v1/finance/admin/balance-sheet/close",
        headers=admin_headers,
        json={"year": 2026, "month": 1},
    )
    assert close_jan.status_code == 200
    assert close_jan.json()["tithe_of_tithes"]["calculated_amount"] == "10.00"

    # 3. Create 2 pending inflows in Feb 2026 + 1 pending inflow in closed Jan 2026
    # Wait: member contribution in Jan 2026 is allowed as PENDING? Yes, member creation didn't block closed month,
    # so batch approval MUST skip Jan and only approve the 2 in Feb!
    p_jan = await client.post(
        "/api/v1/finance/contributions",
        headers=m1_headers,
        data={
            "category_id": dizimo["category_id"],
            "amount": "50.00",
            "competence_date": "2026-01-20",
        },
        files={"receipt": ("jan.png", fake_png, "image/png")},
    )
    assert p_jan.status_code == 201

    p_feb1 = await client.post(
        "/api/v1/finance/contributions",
        headers=m1_headers,
        data={
            "category_id": dizimo["category_id"],
            "amount": "1000.00",
            "competence_date": "2026-02-05",
            "description": "Dízimo Fevereiro Carlos",
        },
        files={"receipt": ("feb1.png", fake_png, "image/png")},
    )
    assert p_feb1.status_code == 201

    p_feb2 = await client.post(
        "/api/v1/finance/contributions",
        headers=m2_headers,
        data={
            "category_id": oferta["category_id"],
            "amount": "200.00",
            "competence_date": "2026-02-08",
            "description": "Oferta Fevereiro Maria",
        },
        files={"receipt": ("feb2.png", fake_png, "image/png")},
    )
    assert p_feb2.status_code == 201

    # Search inflows by member name before batch approval
    filtered_inflows = await client.get(
        "/api/v1/finance/admin/inflows?year=2026&status=PENDING&search=Carlos",
        headers=admin_headers,
    )
    assert filtered_inflows.status_code == 200
    assert len(filtered_inflows.json()) == 2  # Jan + Feb for Carlos

    # Batch approve all PENDING in 2026 -> approves 2 in Feb (1200.00) and skips 1 in closed Jan!
    batch_resp = await client.post(
        "/api/v1/finance/admin/inflows/review-batch",
        headers=admin_headers,
        json={"mode": "FILTERED", "year": 2026},
    )
    assert batch_resp.status_code == 200, batch_resp.text
    batch = batch_resp.json()
    assert batch["confirmed_count"] == 2
    assert batch["confirmed_total"] == "1200.00"
    assert batch["skipped_closed_period_count"] == 1

    # 4. Individual Member Report for Carlos (m1) -> Jan 100 + Feb 1000 confirmed = 1100.00
    report_resp = await client.get(
        f"/api/v1/finance/admin/members/{m1_id}/report?year=2026",
        headers=admin_headers,
    )
    assert report_resp.status_code == 200
    report = report_resp.json()
    assert report["member"]["full_name"] == "Carlos Silva"
    assert report["evolution"]["total_confirmed"] == "1100.00"
    assert report["evolution"]["total_pending"] == "50.00"

    # 5. Feb Balance Sheet: Dízimo = 1000 (subject to tithe), Oferta = 200 (not subject) -> 10% = 100.00
    bs_feb = await client.get(
        "/api/v1/finance/admin/balance-sheet?year=2026&month=2",
        headers=admin_headers,
    )
    assert bs_feb.status_code == 200
    feb = bs_feb.json()
    assert feb["tithe_of_tithes"]["base_amount"] == "1000.00"
    assert feb["tithe_of_tithes"]["calculated_amount"] == "100.00"
    assert feb["tithe_of_tithes"]["remaining_amount"] == "100.00"

    # 1-click Dízimo dos Dízimos transfer in Feb
    transfer = await client.post(
        "/api/v1/finance/admin/balance-sheet/tithe-transfer",
        headers=admin_headers,
        json={"year": 2026, "month": 2},
    )
    assert transfer.status_code == 201, transfer.text
    assert transfer.json()["amount"] == "100.00"
    assert transfer.json()["category_name"] == "Dízimo dos Dízimos"

    bs_feb_after = (
        await client.get("/api/v1/finance/admin/balance-sheet?year=2026&month=2", headers=admin_headers)
    ).json()
    assert bs_feb_after["tithe_of_tithes"]["transferred_amount"] == "100.00"
    assert bs_feb_after["tithe_of_tithes"]["remaining_amount"] == "0.00"

    # Also add an Aluguel expense of 300.00 in Feb
    await client.post(
        "/api/v1/finance/admin/outflows",
        headers=admin_headers,
        data={
            "category_id": aluguel["category_id"],
            "amount": "300.00",
            "competence_date": "2026-02-15",
        },
    )

    # 6. Update tithe rate to 15.00% -> closed Jan MUST remain 10.00 (10%), open Feb becomes 150.00 (15%)
    patch_rate = await client.patch(
        "/api/v1/tenants/me/branding",
        headers=admin_headers,
        json={"tithe_of_tithes_rate": "15.00"},
    )
    assert patch_rate.status_code == 200

    jan_after_rate = (
        await client.get("/api/v1/finance/admin/balance-sheet?year=2026&month=1", headers=admin_headers)
    ).json()
    assert jan_after_rate["tithe_of_tithes"]["rate"] == "10.00"
    assert jan_after_rate["tithe_of_tithes"]["calculated_amount"] == "10.00"

    # 7. Annual Balance Sheet 2026:
    # Income: 100 (Jan) + 1200 (Feb) = 1300.00
    # Expense: 100 (Tithe transfer) + 300 (Aluguel) = 400.00
    # Closing balance: 900.00
    # Tithe of tithes calculated: 10.00 (Jan closed snapshot) + 150.00 (Feb 15% of 1000) = 160.00
    annual_resp = await client.get(
        "/api/v1/finance/admin/balance-sheet/annual?year=2026",
        headers=admin_headers,
    )
    assert annual_resp.status_code == 200
    annual = annual_resp.json()
    assert annual["total_income"] == "1300.00"
    assert annual["total_expense"] == "400.00"
    assert annual["closing_balance"] == "900.00"
    assert annual["closed_months_count"] == 1
    assert annual["tithe_of_tithes_base_total"] == "1100.00"
    assert annual["tithe_of_tithes_calculated_total"] == "160.00"
    assert annual["tithe_of_tithes_transferred_total"] == "100.00"
    assert annual["tithe_of_tithes_remaining_total"] == "60.00"

    annual_csv = await client.get(
        "/api/v1/finance/admin/balance-sheet/annual/export?year=2026",
        headers=admin_headers,
    )
    assert annual_csv.status_code == 200
    assert "text/csv" in annual_csv.headers["content-type"]
    assert "1300.00" in annual_csv.text
    assert "160.00" in annual_csv.text
