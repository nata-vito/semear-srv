from pathlib import Path

import pytest
from httpx import AsyncClient

from app.core.config import get_settings


@pytest.fixture(autouse=True)
def isolated_storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirect local receipt uploads to a temporary directory during tests."""
    monkeypatch.setenv("LOCAL_STORAGE_PATH", str(tmp_path))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def _bootstrap_church_and_users(client: AsyncClient) -> dict[str, str]:
    domain = "financeiro.semear-fase2.org.br"
    reg = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja Semear Teste",
            "slug": "igreja-semear-teste",
            "custom_domain": domain,
            "initial_admin_name": "Admin Teste",
            "initial_admin_email": "admin@semear-fase2.org.br",
        },
    )
    assert reg.status_code == 201

    admin_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "admin@semear-fase2.org.br", "full_name": "Admin Teste"},
    )
    member_a = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "membro.a@gmail.com", "full_name": "Membro A"},
    )
    member_b = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "membro.b@gmail.com", "full_name": "Membro B"},
    )

    return {
        "domain": domain,
        "admin_token": admin_login.json()["access_token"],
        "member_a_token": member_a.json()["access_token"],
        "member_b_token": member_b.json()["access_token"],
    }


async def test_member_contribution_upload_idempotency_privacy_and_evolution(
    client: AsyncClient,
) -> None:
    ctx = await _bootstrap_church_and_users(client)
    domain = ctx["domain"]
    headers_a = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {ctx['member_a_token']}",
    }
    headers_b = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {ctx['member_b_token']}",
    }
    headers_admin = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {ctx['admin_token']}",
    }

    # 1. List INCOME categories seeded for the church
    cats_resp = await client.get("/api/v1/finance/categories?kind=INCOME", headers=headers_a)
    assert cats_resp.status_code == 200
    cats = cats_resp.json()
    dizimo = next(c for c in cats if c["name"] == "Dízimo")
    oferta = next(c for c in cats if c["name"] == "Oferta")

    # 2. Invalid file type must be rejected
    bad_file = await client.post(
        "/api/v1/finance/contributions",
        headers=headers_a,
        data={
            "category_id": dizimo["category_id"],
            "amount": "250.00",
            "competence_date": "2026-03-10",
            "payment_method": "PIX",
            "attachment_type": "RECEIPT",
        },
        files={"receipt": ("virus.txt", b"hello", "text/plain")},
    )
    assert bad_file.status_code == 400
    assert bad_file.json()["error"]["code"] == "INVALID_RECEIPT_TYPE"

    # 3. Valid contribution with PNG receipt + Idempotency-Key
    fake_png = b"\x89PNG\r\n\x1a\nfake-png-content"
    c1 = await client.post(
        "/api/v1/finance/contributions",
        headers={**headers_a, "Idempotency-Key": "wa-msg-001"},
        data={
            "category_id": dizimo["category_id"],
            "amount": "500.00",
            "competence_date": "2026-03-10",
            "payment_method": "PIX",
            "attachment_type": "RECEIPT",
            "description": "Dízimo de março",
        },
        files={"receipt": ("comprovante.png", fake_png, "image/png")},
    )
    assert c1.status_code == 201, c1.text
    tx1 = c1.json()
    assert tx1["status"] == "PENDING"
    assert tx1["amount"] == "500.00"
    assert len(tx1["attachments"]) == 1
    att_id = tx1["attachments"][0]["attachment_id"]

    # 4. Idempotent retry returns same transaction without duplicating
    c1_dup = await client.post(
        "/api/v1/finance/contributions",
        headers={**headers_a, "Idempotency-Key": "wa-msg-001"},
        data={
            "category_id": dizimo["category_id"],
            "amount": "500.00",
            "competence_date": "2026-03-10",
        },
        files={"receipt": ("comprovante.png", fake_png, "image/png")},
    )
    assert c1_dup.status_code == 201
    assert c1_dup.json()["transaction_id"] == tx1["transaction_id"]

    # 5. Second contribution in April (Envelope photo)
    c2 = await client.post(
        "/api/v1/finance/contributions",
        headers=headers_a,
        data={
            "category_id": oferta["category_id"],
            "amount": "120.50",
            "competence_date": "2026-04-05",
            "payment_method": "CASH_ENVELOPE",
            "attachment_type": "ENVELOPE_PHOTO",
        },
        files={"receipt": ("envelope.jpg", b"\xff\xd8\xff\xe0fake-jpg", "image/jpeg")},
    )
    assert c2.status_code == 201

    # 6. Member A sees 2 contributions; Member B sees 0 (privacy)
    hist_a = await client.get("/api/v1/finance/contributions/me?year=2026", headers=headers_a)
    assert hist_a.status_code == 200
    assert len(hist_a.json()) == 2

    hist_b = await client.get("/api/v1/finance/contributions/me?year=2026", headers=headers_b)
    assert hist_b.status_code == 200
    assert hist_b.json() == []

    # 7. Attachment download: Owner (200), Admin (200), Other Member (403)
    dl_owner = await client.get(f"/api/v1/finance/attachments/{att_id}/download", headers=headers_a)
    assert dl_owner.status_code == 200
    assert dl_owner.content == fake_png

    dl_admin = await client.get(
        f"/api/v1/finance/attachments/{att_id}/download", headers=headers_admin
    )
    assert dl_admin.status_code == 200

    dl_other = await client.get(f"/api/v1/finance/attachments/{att_id}/download", headers=headers_b)
    assert dl_other.status_code == 403

    # 8. Month-over-month evolution for Member A in 2026
    evo_resp = await client.get(
        "/api/v1/finance/contributions/me/evolution?year=2026",
        headers=headers_a,
    )
    assert evo_resp.status_code == 200
    evo = evo_resp.json()
    assert evo["year"] == 2026
    assert evo["total_pending"] == "620.50"
    assert evo["contributions_count"] == 2
    assert len(evo["monthly_series"]) == 12
    # March (index 2) = 500.00, April (index 3) = 120.50
    assert evo["monthly_series"][2]["pending_total"] == "500.00"
    assert evo["monthly_series"][3]["pending_total"] == "120.50"

    # 9. Filter history by specific month and status
    mar_only = await client.get(
        "/api/v1/finance/contributions/me?year=2026&month=3&status=PENDING",
        headers=headers_a,
    )
    assert mar_only.status_code == 200
    assert len(mar_only.json()) == 1
    assert mar_only.json()[0]["category_name"] == "Dízimo"

    confirmed_only = await client.get(
        "/api/v1/finance/contributions/me?year=2026&status=CONFIRMED",
        headers=headers_a,
    )
    assert confirmed_only.status_code == 200
    assert confirmed_only.json() == []


async def test_member_contribution_validation_edge_cases(client: AsyncClient) -> None:
    ctx = await _bootstrap_church_and_users(client)
    domain = ctx["domain"]
    headers_a = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {ctx['member_a_token']}",
    }

    cats_resp = await client.get("/api/v1/finance/categories", headers=headers_a)
    cats = cats_resp.json()
    dizimo = next(c for c in cats if c["kind"] == "INCOME")
    aluguel = next(c for c in cats if c["kind"] == "EXPENSE")
    fake_png = b"\x89PNG\r\n\x1a\nvalid"

    # 1. Zero or negative amount must fail (400)
    zero_resp = await client.post(
        "/api/v1/finance/contributions",
        headers=headers_a,
        data={
            "category_id": dizimo["category_id"],
            "amount": "0.00",
            "competence_date": "2026-05-01",
        },
        files={"receipt": ("r.png", fake_png, "image/png")},
    )
    assert zero_resp.status_code == 400
    assert zero_resp.json()["error"]["code"] == "INVALID_AMOUNT"

    # 2. Using an EXPENSE category for a member contribution must fail (400)
    wrong_cat = await client.post(
        "/api/v1/finance/contributions",
        headers=headers_a,
        data={
            "category_id": aluguel["category_id"],
            "amount": "100.00",
            "competence_date": "2026-05-01",
        },
        files={"receipt": ("r.png", fake_png, "image/png")},
    )
    assert wrong_cat.status_code == 400
    assert wrong_cat.json()["error"]["code"] == "INVALID_CATEGORY"

    # 3. Empty file must fail (400)
    empty_file = await client.post(
        "/api/v1/finance/contributions",
        headers=headers_a,
        data={
            "category_id": dizimo["category_id"],
            "amount": "100.00",
            "competence_date": "2026-05-01",
        },
        files={"receipt": ("empty.png", b"", "image/png")},
    )
    assert empty_file.status_code == 400
    assert empty_file.json()["error"]["code"] == "EMPTY_RECEIPT_FILE"

    # 4. Unauthenticated access must fail (401)
    client.cookies.clear()
    unauth = await client.get(
        "/api/v1/finance/contributions/me",
        headers={"X-Tenant-Domain": domain},
    )
    assert unauth.status_code == 401
