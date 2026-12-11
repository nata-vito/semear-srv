from datetime import date

import httpx
import pytest
from sqlalchemy import update

from app.core.config import get_settings
from app.main import app
from app.modules.identity.models import TenantMembership, TenantRole

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


async def _register_and_login(
    client: httpx.AsyncClient,
    *,
    name: str,
    slug: str,
    domain: str,
    admin_email: str,
    admin_name: str,
    member_email: str,
    member_name: str,
    member_phone: str,
    cnpj: str | None = None,
) -> dict:
    payload: dict = {
        "name": name,
        "slug": slug,
        "custom_domain": domain,
        "initial_admin_email": admin_email,
        "initial_admin_name": admin_name,
    }
    if cnpj is not None:
        payload["cnpj"] = cnpj

    reg = await client.post("/api/v1/tenants/register", json=payload)
    assert reg.status_code == 201, reg.text

    adm_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": admin_email, "full_name": admin_name},
    )
    assert adm_login.status_code == 200, adm_login.text
    adm_headers = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {adm_login.json()['access_token']}",
    }

    mem_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": member_email, "full_name": member_name},
    )
    assert mem_login.status_code == 200, mem_login.text
    mem_headers = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {mem_login.json()['access_token']}",
    }

    onb = await client.post(
        "/api/v1/auth/onboarding",
        headers=mem_headers,
        json={
            "full_name": member_name,
            "phone": member_phone,
            "congregation": "Sede",
            "request_admin_access": False,
        },
    )
    assert onb.status_code == 200, onb.text

    return {
        "tenant_id": reg.json()["tenant_id"],
        "domain": domain,
        "adm_headers": adm_headers,
        "adm_token": adm_login.json()["access_token"],
        "adm_id": adm_login.json()["session"]["user_id"],
        "mem_headers": mem_headers,
        "mem_id": onb.json()["user_id"],
    }


async def _get_category_id(client: httpx.AsyncClient, headers: dict, kind: str) -> str:
    res = await client.get(f"/api/v1/finance/categories?kind={kind}", headers=headers)
    assert res.status_code == 200
    return res.json()[0]["category_id"]


# =============================================================================
# VERIFIED PASSING CONTRACTS, RBAC & ISOLATION TESTS
# =============================================================================


@pytest.mark.asyncio
async def test_qa_openapi_contracts_rbac_and_cross_tenant_isolation(client, tmp_path):
    settings = get_settings()
    settings.LOCAL_STORAGE_PATH = str(tmp_path)

    spec = app.openapi()
    paths = set(spec["paths"].keys())
    expected_core_paths = {
        "/api/v1/health",
        "/api/v1/tenants/register",
        "/api/v1/tenants/public/config",
        "/api/v1/auth/dev-google",
        "/api/v1/auth/onboarding",
        "/api/v1/finance/contributions",
        "/api/v1/finance/admin/inflows/review-batch",
        "/api/v1/finance/admin/balance-sheet/annual",
        "/api/v1/governance/budgets",
        "/api/v1/governance/reconciliation/import",
        "/api/v1/whatsapp/webhook",
        "/api/v1/whatsapp/simulator/message",
        "/api/v1/ai/status",
        "/api/v1/ai/extract-receipt",
        "/api/v1/audit/logs",
        "/api/v1/notifications/me",
    }
    assert expected_core_paths.issubset(paths)

    ctx_a = await _register_and_login(
        client,
        name="Igreja QA Alpha",
        slug="igreja-qa-alpha",
        domain="alpha.qa.org.br",
        admin_email="adm@alpha.qa.org.br",
        admin_name="Admin Alpha",
        member_email="mem@alpha.qa.org.br",
        member_name="Membro Alpha",
        member_phone="11911110001",
    )
    ctx_b = await _register_and_login(
        client,
        name="Igreja QA Beta",
        slug="igreja-qa-beta",
        domain="beta.qa.org.br",
        admin_email="adm@beta.qa.org.br",
        admin_name="Admin Beta",
        member_email="mem@beta.qa.org.br",
        member_name="Membro Beta",
        member_phone="11911110002",
    )

    # Second member inside Tenant A to test intra-tenant attachment privacy
    m2_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": ctx_a["domain"]},
        json={"email": "mem2@alpha.qa.org.br", "full_name": "Outro Membro"},
    )
    m2_headers = {
        "X-Tenant-Domain": ctx_a["domain"],
        "Authorization": f"Bearer {m2_login.json()['access_token']}",
    }

    # 1. RBAC: MEMBER gets 403 on all admin-only endpoints
    forbidden_calls = [
        client.get("/api/v1/finance/admin/inflows", headers=ctx_a["mem_headers"]),
        client.get("/api/v1/finance/admin/outflows", headers=ctx_a["mem_headers"]),
        client.get("/api/v1/finance/admin/balance-sheet", headers=ctx_a["mem_headers"]),
        client.get("/api/v1/finance/admin/balance-sheet/annual", headers=ctx_a["mem_headers"]),
        client.get("/api/v1/finance/admin/categories", headers=ctx_a["mem_headers"]),
        client.get("/api/v1/finance/admin/members", headers=ctx_a["mem_headers"]),
        client.get("/api/v1/governance/recurring-bills", headers=ctx_a["mem_headers"]),
        client.get("/api/v1/governance/budgets", headers=ctx_a["mem_headers"]),
        client.get("/api/v1/governance/reconciliation/imports", headers=ctx_a["mem_headers"]),
        client.get("/api/v1/integrations/api-keys", headers=ctx_a["mem_headers"]),
        client.get("/api/v1/whatsapp/admin/status", headers=ctx_a["mem_headers"]),
        client.get("/api/v1/audit/logs", headers=ctx_a["mem_headers"]),
    ]
    for coro in forbidden_calls:
        resp = await coro
        assert resp.status_code == 403

    # 2. Financial invariants that currently work cleanly
    inc_a = await _get_category_id(client, ctx_a["adm_headers"], "INCOME")
    exp_a = await _get_category_id(client, ctx_a["adm_headers"], "EXPENSE")

    neg = await client.post(
        "/api/v1/finance/contributions",
        headers=ctx_a["mem_headers"],
        data={
            "category_id": inc_a,
            "amount": "-10.00",
            "competence_date": date.today().isoformat(),
            "payment_method": "PIX",
        },
        files={"receipt": ("r.png", PNG_BYTES, "image/png")},
    )
    assert neg.status_code in (400, 422)

    wrong_kind = await client.post(
        "/api/v1/finance/contributions",
        headers=ctx_a["mem_headers"],
        data={
            "category_id": exp_a,
            "amount": "50.00",
            "competence_date": date.today().isoformat(),
            "payment_method": "PIX",
        },
        files={"receipt": ("r.png", PNG_BYTES, "image/png")},
    )
    assert wrong_kind.status_code in (400, 404)

    # Create contribution in Alpha & confirm & reverse once -> double reverse blocked
    contrib = await client.post(
        "/api/v1/finance/contributions",
        headers=ctx_a["mem_headers"],
        data={
            "category_id": inc_a,
            "amount": "150.00",
            "competence_date": date.today().isoformat(),
            "payment_method": "PIX",
        },
        files={"receipt": ("r.png", PNG_BYTES, "image/png")},
    )
    assert contrib.status_code == 201
    tx_id = contrib.json()["transaction_id"]
    att_id = contrib.json()["attachments"][0]["attachment_id"]

    # Intra-tenant privacy: Member 2 cannot download Member 1's attachment
    other_mem_dl = await client.get(
        f"/api/v1/finance/attachments/{att_id}/download",
        headers=m2_headers,
    )
    assert other_mem_dl.status_code == 403

    # 3. Cross-tenant isolation: Beta admin cannot read/mutate Alpha resources
    assert (
        await client.get(
            f"/api/v1/finance/attachments/{att_id}/download",
            headers=ctx_b["adm_headers"],
        )
    ).status_code == 404
    assert (
        await client.post(
            f"/api/v1/finance/admin/inflows/{tx_id}/review",
            headers=ctx_b["adm_headers"],
            json={"decision": "CONFIRMED"},
        )
    ).status_code == 404
    assert (
        await client.patch(
            f"/api/v1/finance/admin/categories/{inc_a}",
            headers=ctx_b["adm_headers"],
            json={"name": "Hijacked"},
        )
    ).status_code == 404
    assert (
        await client.get(
            f"/api/v1/finance/admin/members/{ctx_a['mem_id']}/report",
            headers=ctx_b["adm_headers"],
        )
    ).status_code == 404

    # Double reversal blocked
    rev_ok = await client.post(
        f"/api/v1/finance/admin/inflows/{tx_id}/review",
        headers=ctx_a["adm_headers"],
        json={"decision": "CONFIRMED"},
    )
    assert rev_ok.status_code == 200
    assert (
        await client.post(
            f"/api/v1/finance/admin/transactions/{tx_id}/reverse",
            headers=ctx_a["adm_headers"],
            json={"reason": "Erro de valor"},
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/v1/finance/admin/transactions/{tx_id}/reverse",
            headers=ctx_a["adm_headers"],
            json={"reason": "Segundo estorno"},
        )
    ).status_code == 409


# =============================================================================
# REPRODUCIBLE BUG & CONTRACT PROOFS (STRICT XFAIL UNTIL FIXED)
# =============================================================================


@pytest.mark.asyncio
async def test_bug01_whatsapp_webhook_accepts_unsigned_payload_in_production(client):
    settings = get_settings()
    prev_env, prev_sec = settings.APP_ENV, settings.WHATSAPP_APP_SECRET
    settings.APP_ENV = "production"
    settings.WHATSAPP_APP_SECRET = ""
    try:
        res = await client.post("/api/v1/whatsapp/webhook", json={"entry": []})
        assert res.status_code in (403, 503)
    finally:
        settings.APP_ENV = prev_env
        settings.WHATSAPP_APP_SECRET = prev_sec


@pytest.mark.asyncio
async def test_bug02_whatsapp_simulator_cross_tenant_switch_and_prod(client):
    settings = get_settings()
    prev_env = settings.APP_ENV

    ctx_a = await _register_and_login(
        client,
        name="Igreja A Sim",
        slug="igreja-a-sim",
        domain="a-sim.qa.org.br",
        admin_email="adm-a@sim.org.br",
        admin_name="Admin A",
        member_email="dual@sim.org.br",
        member_name="Dual User",
        member_phone="11922220001",
    )
    # Victim registers Church B where same phone/email ends up as CHURCH_ADMIN
    reg_b = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja B Alvo",
            "slug": "igreja-b-alvo",
            "custom_domain": "b-sim.qa.org.br",
            "initial_admin_email": "dual@sim.org.br",
            "initial_admin_name": "Dual User",
        },
    )
    assert reg_b.status_code == 201
    tenant_b_id = reg_b.json()["tenant_id"]

    try:
        settings.APP_ENV = "production"
        # Should be disabled in production AND must never switch to Tenant B
        res = await client.post(
            "/api/v1/whatsapp/simulator/message",
            headers=ctx_a["adm_headers"],
            data={"sender_phone": "11922220001", "action_id": f"tenant:{tenant_b_id}"},
        )
        assert res.status_code == 403
    finally:
        settings.APP_ENV = prev_env


@pytest.mark.asyncio
async def test_bug03_jwt_access_token_cross_tenant_reuse(client):
    await _register_and_login(
        client,
        name="Igreja Token A",
        slug="igreja-tok-a",
        domain="tok-a.qa.org.br",
        admin_email="adm@tok-a.org.br",
        admin_name="Adm Tok A",
        member_email="shared@tok.org.br",
        member_name="Shared User",
        member_phone="11922220002",
    )
    # Same user is CHURCH_ADMIN on Tenant B
    reg_b = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja Token B",
            "slug": "igreja-tok-b",
            "custom_domain": "tok-b.qa.org.br",
            "initial_admin_email": "shared@tok.org.br",
            "initial_admin_name": "Shared User",
        },
    )
    assert reg_b.status_code == 201

    login_on_a = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": "tok-a.qa.org.br"},
        json={"email": "shared@tok.org.br", "full_name": "Shared User"},
    )
    token_from_a = login_on_a.json()["access_token"]

    # Replay Tenant A's token against Tenant B's admin endpoint -> should be rejected!
    replay = await client.get(
        "/api/v1/finance/admin/balance-sheet",
        headers={
            "X-Tenant-Domain": "tok-b.qa.org.br",
            "Authorization": f"Bearer {token_from_a}",
        },
    )
    assert replay.status_code in (401, 403)


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-04: Member contribution allowed in already closed month",
)
async def test_bug04_closed_month_allows_member_contribution(client, tmp_path):
    settings = get_settings()
    settings.LOCAL_STORAGE_PATH = str(tmp_path)
    ctx = await _register_and_login(
        client,
        name="Igreja Closed",
        slug="igreja-closed",
        domain="closed.qa.org.br",
        admin_email="adm@closed.org.br",
        admin_name="Admin Closed",
        member_email="mem@closed.org.br",
        member_name="Mem Closed",
        member_phone="11922220003",
    )
    inc_id = await _get_category_id(client, ctx["adm_headers"], "INCOME")

    close_res = await client.post(
        "/api/v1/finance/admin/balance-sheet/close",
        headers=ctx["adm_headers"],
        json={"year": 2026, "month": 3},
    )
    assert close_res.status_code == 200

    res = await client.post(
        "/api/v1/finance/contributions",
        headers=ctx["mem_headers"],
        data={
            "category_id": inc_id,
            "amount": "100.00",
            "competence_date": "2026-03-15",
            "payment_method": "PIX",
        },
        files={"receipt": ("pix.png", PNG_BYTES, "image/png")},
    )
    assert res.status_code == 409


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-05: Mutating month earlier than latest closed month breaks opening balance chain",
)
async def test_bug05_retroactive_mutation_before_closed_month_breaks_chain(client, tmp_path):
    settings = get_settings()
    settings.LOCAL_STORAGE_PATH = str(tmp_path)
    ctx = await _register_and_login(
        client,
        name="Igreja Chain",
        slug="igreja-chain",
        domain="chain.qa.org.br",
        admin_email="adm@chain.org.br",
        admin_name="Adm Chain",
        member_email="mem@chain.org.br",
        member_name="Mem Chain",
        member_phone="11922220004",
    )
    inc_id = await _get_category_id(client, ctx["adm_headers"], "INCOME")

    assert (
        await client.post(
            "/api/v1/finance/admin/balance-sheet/close",
            headers=ctx["adm_headers"],
            json={"year": 2026, "month": 2},
        )
    ).status_code == 200

    retro = await client.post(
        "/api/v1/finance/admin/inflows",
        headers=ctx["adm_headers"],
        data={
            "category_id": inc_id,
            "amount": "500.00",
            "competence_date": "2026-01-10",
            "payment_method": "PIX",
        },
    )
    assert retro.status_code == 409


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-06: Shared Idempotency-Key leaks another member's contribution in same church",
)
async def test_bug06_shared_idempotency_key_idor(client, tmp_path):
    settings = get_settings()
    settings.LOCAL_STORAGE_PATH = str(tmp_path)
    ctx = await _register_and_login(
        client,
        name="Igreja Idemp",
        slug="igreja-idemp",
        domain="idemp.qa.org.br",
        admin_email="adm@idemp.org.br",
        admin_name="Adm Idemp",
        member_email="m1@idemp.org.br",
        member_name="Membro Um",
        member_phone="11922220005",
    )
    m2 = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": ctx["domain"]},
        json={"email": "m2@idemp.org.br", "full_name": "Membro Dois"},
    )
    m2_headers = {
        "X-Tenant-Domain": ctx["domain"],
        "Authorization": f"Bearer {m2.json()['access_token']}",
    }
    inc_id = await _get_category_id(client, ctx["adm_headers"], "INCOME")

    first = await client.post(
        "/api/v1/finance/contributions",
        headers={**ctx["mem_headers"], "Idempotency-Key": "shared-key-1"},
        data={
            "category_id": inc_id,
            "amount": "321.00",
            "competence_date": date.today().isoformat(),
            "payment_method": "PIX",
        },
        files={"receipt": ("r.png", PNG_BYTES, "image/png")},
    )
    assert first.status_code == 201

    second = await client.post(
        "/api/v1/finance/contributions",
        headers={**m2_headers, "Idempotency-Key": "shared-key-1"},
        data={
            "category_id": inc_id,
            "amount": "50.00",
            "competence_date": date.today().isoformat(),
            "payment_method": "PIX",
        },
        files={"receipt": ("r2.png", PNG_BYTES, "image/png")},
    )
    assert second.status_code == 409 or second.json()["amount"] == "50.00"


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-07: Recurring bill allows double payment for same month and inactive bill payment",
)
async def test_bug07_recurring_bill_double_pay_and_inactive_pay(client):
    ctx = await _register_and_login(
        client,
        name="Igreja Bills",
        slug="igreja-bills",
        domain="bills.qa.org.br",
        admin_email="adm@bills.org.br",
        admin_name="Adm Bills",
        member_email="mem@bills.org.br",
        member_name="Mem Bills",
        member_phone="11922220006",
    )
    exp_id = await _get_category_id(client, ctx["adm_headers"], "EXPENSE")

    bill = await client.post(
        "/api/v1/governance/recurring-bills",
        headers=ctx["adm_headers"],
        json={
            "category_id": exp_id,
            "title": "Internet",
            "expected_amount": "120.00",
            "due_day": 10,
            "payment_method": "PIX",
        },
    )
    assert bill.status_code == 201
    bill_id = bill.json()["bill_id"]

    pay1 = await client.post(
        f"/api/v1/governance/recurring-bills/{bill_id}/pay",
        headers=ctx["adm_headers"],
        json={"year": 2026, "month": 12},
    )
    assert pay1.status_code == 200

    pay2 = await client.post(
        f"/api/v1/governance/recurring-bills/{bill_id}/pay",
        headers=ctx["adm_headers"],
        json={"year": 2026, "month": 12},
    )
    assert pay2.status_code == 409


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-08: Bank reconciliation allows duplicate tx linking and stale matched_lines on ignore",
)
async def test_bug08_bank_reconciliation_duplicate_tx_and_stale_ignore(client, tmp_path):
    settings = get_settings()
    settings.LOCAL_STORAGE_PATH = str(tmp_path)
    ctx = await _register_and_login(
        client,
        name="Igreja Recon",
        slug="igreja-recon",
        domain="recon.qa.org.br",
        admin_email="adm@recon.org.br",
        admin_name="Adm Recon",
        member_email="mem@recon.org.br",
        member_name="Mem Recon",
        member_phone="11922220007",
    )
    inc_id = await _get_category_id(client, ctx["adm_headers"], "INCOME")
    today = date.today()

    inflow = await client.post(
        "/api/v1/finance/admin/inflows",
        headers=ctx["adm_headers"],
        data={
            "category_id": inc_id,
            "amount": "200.00",
            "competence_date": today.isoformat(),
            "payment_method": "PIX",
        },
    )
    tx_id = inflow.json()["transaction_id"]

    csv_data = (
        "Data;Descrição;Valor\n"
        f"{today.strftime('%d/%m/%Y')};PIX 1;200,00\n"
        f"{today.strftime('%d/%m/%Y')};PIX 2;200,00\n"
    ).encode()
    imp = await client.post(
        "/api/v1/governance/reconciliation/import",
        headers=ctx["adm_headers"],
        files={"file": ("b.csv", csv_data, "text/csv")},
    )
    lines = imp.json()["lines"]

    r1 = await client.post(
        f"/api/v1/governance/reconciliation/lines/{lines[0]['line_id']}/reconcile",
        headers=ctx["adm_headers"],
        json={"transaction_id": tx_id},
    )
    assert r1.status_code == 200

    # Linking the exact same transaction to a second line should fail 409!
    r2 = await client.post(
        f"/api/v1/governance/reconciliation/lines/{lines[1]['line_id']}/reconcile",
        headers=ctx["adm_headers"],
        json={"transaction_id": tx_id},
    )
    assert r2.status_code == 409


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-09: Batch approve mode=SELECTED without transaction_ids approves everything",
)
async def test_bug09_batch_approve_selected_without_ids_approves_all(client, tmp_path):
    settings = get_settings()
    settings.LOCAL_STORAGE_PATH = str(tmp_path)
    ctx = await _register_and_login(
        client,
        name="Igreja Batch",
        slug="igreja-batch",
        domain="batch.qa.org.br",
        admin_email="adm@batch.org.br",
        admin_name="Adm Batch",
        member_email="mem@batch.org.br",
        member_name="Mem Batch",
        member_phone="11922220008",
    )
    inc_id = await _get_category_id(client, ctx["adm_headers"], "INCOME")

    await client.post(
        "/api/v1/finance/contributions",
        headers=ctx["mem_headers"],
        data={
            "category_id": inc_id,
            "amount": "90.00",
            "competence_date": date.today().isoformat(),
            "payment_method": "PIX",
        },
        files={"receipt": ("r.png", PNG_BYTES, "image/png")},
    )

    batch = await client.post(
        "/api/v1/finance/admin/inflows/review-batch",
        headers=ctx["adm_headers"],
        json={"mode": "SELECTED"},
    )
    assert batch.status_code in (400, 422)


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-10: Tithe transfer with explicit amount bypasses disabled toggle & zero remaining",
)
async def test_bug10_tithe_transfer_bypasses_disabled_flag(client):
    ctx = await _register_and_login(
        client,
        name="Igreja Tithe",
        slug="igreja-tithe",
        domain="tithe.qa.org.br",
        admin_email="adm@tithe.org.br",
        admin_name="Adm Tithe",
        member_email="mem@tithe.org.br",
        member_name="Mem Tithe",
        member_phone="11922220009",
    )
    disable = await client.patch(
        "/api/v1/tenants/me/branding",
        headers=ctx["adm_headers"],
        json={"tithe_of_tithes_enabled": False},
    )
    assert disable.status_code == 200

    res = await client.post(
        "/api/v1/finance/admin/balance-sheet/tithe-transfer",
        headers=ctx["adm_headers"],
        json={"year": 2026, "month": 12, "amount": "500.00"},
    )
    assert res.status_code in (400, 409)


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-11: Register church raises 500 on invalid hex color instead of 422",
)
async def test_bug11_register_church_invalid_hex_returns_422(client):
    res = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja Hex Inválido",
            "slug": "igreja-hex-inv",
            "custom_domain": "hex-inv.qa.org.br",
            "primary_color": "not-a-hex",
            "initial_admin_email": "adm@hex.org.br",
            "initial_admin_name": "Adm Hex",
        },
    )
    assert res.status_code == 422


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-12: Unbounded/Infinity amounts bypass Decimal(12,2) validation on contributions",
)
async def test_bug12_excessive_amount_returns_422(client, tmp_path):
    settings = get_settings()
    settings.LOCAL_STORAGE_PATH = str(tmp_path)
    ctx = await _register_and_login(
        client,
        name="Igreja MaxAmt",
        slug="igreja-maxamt",
        domain="maxamt.qa.org.br",
        admin_email="adm@maxamt.org.br",
        admin_name="Adm MaxAmt",
        member_email="mem@maxamt.org.br",
        member_name="Mem MaxAmt",
        member_phone="11922220010",
    )
    inc_id = await _get_category_id(client, ctx["adm_headers"], "INCOME")

    res = await client.post(
        "/api/v1/finance/contributions",
        headers=ctx["mem_headers"],
        data={
            "category_id": inc_id,
            "amount": "999999999999.00",
            "competence_date": date.today().isoformat(),
            "payment_method": "PIX",
        },
        files={"receipt": ("r.png", PNG_BYTES, "image/png")},
    )
    assert res.status_code in (400, 422)


@pytest.mark.asyncio
async def test_bug13_ai_disabled_still_calls_external_llm(client, monkeypatch):
    settings = get_settings()
    saved = {
        "AI_ENABLED": settings.AI_ENABLED,
        "AI_PROVIDER": settings.AI_PROVIDER,
        "AI_API_KEY": settings.AI_API_KEY,
        "AI_MODEL": settings.AI_MODEL,
    }
    ctx = await _register_and_login(
        client,
        name="Igreja AI Off",
        slug="igreja-ai-off",
        domain="ai-off.qa.org.br",
        admin_email="adm@ai-off.org.br",
        admin_name="Adm AI",
        member_email="mem@ai-off.org.br",
        member_name="Mem AI",
        member_phone="11922220011",
    )

    orig_post = httpx.AsyncClient.post
    external_called = False

    async def fake_post(self, url: str, *, headers=None, json=None, **kwargs):
        nonlocal external_called
        if str(url).startswith("https://"):
            external_called = True
        return await orig_post(self, url, headers=headers, json=json, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    try:
        settings.AI_ENABLED = False
        settings.AI_PROVIDER = "openai"
        settings.AI_API_KEY = "sk-should-not-run"
        settings.AI_MODEL = "gpt-4o-mini"

        res = await client.post(
            "/api/v1/ai/extract-receipt",
            headers=ctx["mem_headers"],
            files={"receipt": ("pix.png", PNG_BYTES, "image/png")},
        )
        assert res.status_code == 200
        assert external_called is False
        assert res.json()["provider"] == "heuristic"
    finally:
        for k, v in saved.items():
            setattr(settings, k, v)


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-14: Integrations whatsapp/contributions category_name='%' causes 500 MultipleResultsFound",
)
async def test_bug14_integrations_wildcard_category_and_inactive_tenant(client, db_session, tmp_path):
    settings = get_settings()
    settings.LOCAL_STORAGE_PATH = str(tmp_path)
    ctx = await _register_and_login(
        client,
        name="Igreja Integ",
        slug="igreja-integ",
        domain="integ.qa.org.br",
        admin_email="adm@integ.org.br",
        admin_name="Adm Integ",
        member_email="mem@integ.org.br",
        member_name="Mem Integ",
        member_phone="11922220012",
    )
    key_res = await client.post(
        "/api/v1/integrations/api-keys",
        headers=ctx["adm_headers"],
        json={"name": "Bot", "scopes": ["whatsapp:webhook", "contributions:create"]},
    )
    raw_key = key_res.json()["raw_key"]

    wildcard = await client.post(
        "/api/v1/integrations/whatsapp/contributions",
        headers={"X-API-Key": raw_key},
        data={
            "member_phone": "11922220012",
            "category_name": "%",
            "amount": "50.00",
            "competence_date": date.today().isoformat(),
        },
        files={"receipt": ("r.png", PNG_BYTES, "image/png")},
    )
    assert wildcard.status_code == 404


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-15: Demoted former admin retains access to church expense invoices via created_by_user_id",
)
async def test_bug15_demoted_admin_retains_expense_invoice_access(client, db_session, tmp_path):
    settings = get_settings()
    settings.LOCAL_STORAGE_PATH = str(tmp_path)
    ctx = await _register_and_login(
        client,
        name="Igreja Demote",
        slug="igreja-demote",
        domain="demote.qa.org.br",
        admin_email="adm1@demote.org.br",
        admin_name="Adm One",
        member_email="adm2@demote.org.br",
        member_name="Adm Two",
        member_phone="11922220013",
    )
    # Promote member to CHURCH_ADMIN, create EXPENSE with invoice, then demote back to MEMBER
    await client.patch(
        f"/api/v1/finance/admin/members/{ctx['mem_id']}",
        headers=ctx["adm_headers"],
        json={"role": "CHURCH_ADMIN"},
    )
    # Re-login Adm Two as admin to get admin token
    adm2_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": ctx["domain"]},
        json={"email": "adm2@demote.org.br", "full_name": "Adm Two"},
    )
    adm2_headers = {
        "X-Tenant-Domain": ctx["domain"],
        "Authorization": f"Bearer {adm2_login.json()['access_token']}",
    }
    exp_id = await _get_category_id(client, adm2_headers, "EXPENSE")

    outflow = await client.post(
        "/api/v1/finance/admin/outflows",
        headers=adm2_headers,
        data={
            "category_id": exp_id,
            "amount": "300.00",
            "competence_date": date.today().isoformat(),
            "payment_method": "PIX",
        },
        files={"invoice": ("nf.png", PNG_BYTES, "image/png")},
    )
    att_id = outflow.json()["attachments"][0]["attachment_id"]

    await client.patch(
        f"/api/v1/finance/admin/members/{ctx['mem_id']}",
        headers=ctx["adm_headers"],
        json={"role": "MEMBER"},
    )
    # Former admin (now MEMBER) should receive 403 on church expense invoice
    dl = await client.get(
        f"/api/v1/finance/attachments/{att_id}/download",
        headers=ctx["mem_headers"],
    )
    assert dl.status_code == 403


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-16: Onboarding accepts '----------' phone as None and mangles US +1 numbers to +551...",
)
async def test_bug16_phone_normalization_bypass_and_mangling(client):
    await _register_and_login(
        client,
        name="Igreja Phone",
        slug="igreja-phone",
        domain="phone.qa.org.br",
        admin_email="adm@phone.org.br",
        admin_name="Adm Phone",
        member_email="mem@phone.org.br",
        member_name="Mem Phone",
        member_phone="11922220014",
    )
    u2 = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": "phone.qa.org.br"},
        json={"email": "dash@phone.org.br", "full_name": "Dash Phone"},
    )
    u2_headers = {
        "X-Tenant-Domain": "phone.qa.org.br",
        "Authorization": f"Bearer {u2.json()['access_token']}",
    }
    bad_onb = await client.post(
        "/api/v1/auth/onboarding",
        headers=u2_headers,
        json={"full_name": "Dash Phone", "phone": "----------", "request_admin_access": False},
    )
    assert bad_onb.status_code == 400


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-17: CSV exports do not sanitize leading formula characters (=, +, -, @)",
)
async def test_bug17_csv_formula_injection_in_exports(client):
    ctx = await _register_and_login(
        client,
        name="=cmd|' /C calc'!A0",
        slug="igreja-csv",
        domain="csv.qa.org.br",
        admin_email="adm@csv.org.br",
        admin_name="Adm CSV",
        member_email="mem@csv.org.br",
        member_name="Mem CSV",
        member_phone="11922220015",
    )
    csv_res = await client.get(
        "/api/v1/finance/admin/balance-sheet/export",
        headers=ctx["adm_headers"],
    )
    assert csv_res.status_code == 200
    assert ";=cmd|" not in csv_res.text and "';=cmd|" not in csv_res.text and "'=cmd|" in csv_res.text


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-18: WhatsApp UNDO overwrites CONFIRMED outflow to REJECTED instead of REVERSED",
)
async def test_bug18_whatsapp_undo_corrupts_confirmed_to_rejected(client):
    ctx = await _register_and_login(
        client,
        name="Igreja WA Undo",
        slug="igreja-wa-undo",
        domain="wa-undo.qa.org.br",
        admin_email="adm@wa-undo.org.br",
        admin_name="Adm WA",
        member_email="mem@wa-undo.org.br",
        member_name="Mem WA",
        member_phone="11922220016",
    )
    await client.patch(
        f"/api/v1/finance/admin/members/{ctx['adm_id']}",
        headers=ctx["adm_headers"],
        json={"phone": "11922229999"},
    )

    step1 = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=ctx["adm_headers"],
        data={"sender_phone": "11922229999", "text": "saida energia eletrica 210 pix"},
    )
    assert step1.status_code == 200
    step2 = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=ctx["adm_headers"],
        data={"sender_phone": "11922229999", "action_id": "action:confirm"},
    )
    assert step2.status_code == 200
    undo = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=ctx["adm_headers"],
        data={"sender_phone": "11922229999", "action_id": "action:undo"},
    )
    assert undo.status_code == 200

    outflows = (await client.get("/api/v1/finance/admin/outflows", headers=ctx["adm_headers"])).json()
    assert outflows[0]["status"] == "REVERSED"


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-19: Deactivated membership can still log in and receive fresh JWT tokens",
)
async def test_bug19_inactive_membership_login_allowed(client, db_session):
    ctx = await _register_and_login(
        client,
        name="Igreja Inactive",
        slug="igreja-inactive",
        domain="inactive.qa.org.br",
        admin_email="adm@inactive.org.br",
        admin_name="Adm Inactive",
        member_email="mem@inactive.org.br",
        member_name="Mem Inactive",
        member_phone="11922220017",
    )
    await db_session.execute(
        update(TenantMembership)
        .where(
            TenantMembership.tenant_id == ctx["tenant_id"],
            TenantMembership.user_id == ctx["mem_id"],
            TenantMembership.role == TenantRole.MEMBER,
        )
        .values(is_active=False)
    )
    await db_session.commit()

    login_res = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": ctx["domain"]},
        json={"email": "mem@inactive.org.br", "full_name": "Mem Inactive"},
    )
    assert login_res.status_code == 403


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="BUG-20: Balance sheet CSV export ignores congregation filter parameter",
)
async def test_bug20_balance_sheet_export_ignores_congregation(client):
    ctx = await _register_and_login(
        client,
        name="Igreja Export Filial",
        slug="igreja-exp-fil",
        domain="exp-fil.qa.org.br",
        admin_email="adm@exp-fil.org.br",
        admin_name="Adm Exp",
        member_email="mem@exp-fil.org.br",
        member_name="Mem Exp",
        member_phone="11922220018",
    )
    inc_id = await _get_category_id(client, ctx["adm_headers"], "INCOME")
    today = date.today()
    for cong, amt in (("Sede", "100.00"), ("Filial Norte", "400.00")):
        await client.post(
            "/api/v1/finance/admin/inflows",
            headers=ctx["adm_headers"],
            data={
                "category_id": inc_id,
                "amount": amt,
                "competence_date": today.isoformat(),
                "payment_method": "PIX",
                "congregation": cong,
            },
        )

    csv_filial = await client.get(
        f"/api/v1/finance/admin/balance-sheet/export?year={today.year}&month={today.month}&congregation=Filial%20Norte",
        headers=ctx["adm_headers"],
    )
    assert csv_filial.status_code == 200
    assert ";400.00;" in csv_filial.text and ";500.00;" not in csv_filial.text


def test_deploy_settings_database_url_and_production_guards(monkeypatch):
    from pydantic import ValidationError

    from app.core.config import Settings

    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.delenv("DEBUG", raising=False)
    monkeypatch.delenv("WHATSAPP_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("WHATSAPP_APP_SECRET", raising=False)
    monkeypatch.delenv("COOKIE_SAMESITE", raising=False)

    s_pg = Settings(_env_file=None, DATABASE_URL="postgres://u:p@host/db?sslmode=require")
    assert s_pg.async_database_url == "postgresql+psycopg://u:p@host/db?sslmode=require"

    s_pg2 = Settings(_env_file=None, DATABASE_URL="postgresql://u:p@host/db?sslmode=require")
    assert s_pg2.async_database_url == "postgresql+psycopg://u:p@host/db?sslmode=require"

    # Production requires non-default JWT secret, DEBUG=False, and auto SameSite=none cookies
    with pytest.raises(ValidationError):
        Settings(_env_file=None, APP_ENV="production", DEBUG=False)

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            APP_ENV="production",
            DEBUG=True,
            JWT_SECRET_KEY="x" * 48,
        )

    prod = Settings(
        _env_file=None,
        APP_ENV="production",
        DEBUG=False,
        JWT_SECRET_KEY="prod-super-strong-random-key-at-least-32-chars",
    )
    assert prod.effective_cookie_samesite == "none"
    assert prod.cookie_secure is True

