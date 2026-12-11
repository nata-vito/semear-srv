from datetime import date

import pytest

from app.core.config import get_settings

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


async def _setup_church_with_member(client, tmp_path):
    settings = get_settings()
    settings.LOCAL_STORAGE_PATH = str(tmp_path)

    domain = "gov.wave3.org.br"
    reg = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja Governança W3",
            "slug": "igreja-gov-w3",
            "custom_domain": domain,
            "cnpj": "12.345.678/0001-99",
            "city": "São Paulo",
            "state": "SP",
            "initial_admin_email": "adm@wave3.org.br",
            "initial_admin_name": "Pastor Geral",
        },
    )
    assert reg.status_code == 201, reg.text

    adm_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "adm@wave3.org.br", "full_name": "Pastor Geral"},
    )
    adm_headers = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {adm_login.json()['access_token']}",
    }

    mem_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "carlos.w3@gmail.com", "full_name": "Carlos Silva"},
    )
    mem_headers = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {mem_login.json()['access_token']}",
    }
    onb = await client.post(
        "/api/v1/auth/onboarding",
        headers=mem_headers,
        json={
            "full_name": "Carlos Silva",
            "phone": "11999995555",
            "congregation": "Filial Norte",
            "request_admin_access": False,
        },
    )
    assert onb.status_code == 200
    mem_id = onb.json()["user_id"]
    return domain, adm_headers, mem_headers, mem_id


@pytest.mark.asyncio
async def test_wave3_reversals_member_mgmt_annual_receipt_and_congregations(client, tmp_path):
    _domain, adm_headers, mem_headers, carlos_id = await _setup_church_with_member(client, tmp_path)
    today = date.today()

    inc_cats = (
        await client.get("/api/v1/finance/categories?kind=INCOME", headers=adm_headers)
    ).json()
    dizimo_id = next(c["category_id"] for c in inc_cats if c["name"] == "Dízimo")
    oferta_id = next(c["category_id"] for c in inc_cats if c["name"] == "Oferta")

    # 1. Member submits two contributions (auto-tagged with congregation 'Filial Norte')
    c1 = await client.post(
        "/api/v1/finance/contributions",
        headers=mem_headers,
        data={
            "category_id": dizimo_id,
            "amount": "1000.00",
            "competence_date": today.isoformat(),
            "payment_method": "PIX",
        },
        files={"receipt": ("r1.png", PNG_BYTES, "image/png")},
    )
    assert c1.status_code == 201
    assert c1.json()["congregation"] == "Filial Norte"
    tx1_id = c1.json()["transaction_id"]

    # Confirm c1, and create an admin inflow for Sede ('Sede')
    rev1 = await client.post(
        f"/api/v1/finance/admin/inflows/{tx1_id}/review",
        headers=adm_headers,
        json={"decision": "CONFIRMED"},
    )
    assert rev1.status_code == 200

    c2 = await client.post(
        "/api/v1/finance/admin/inflows",
        headers=adm_headers,
        data={
            "category_id": oferta_id,
            "amount": "300.00",
            "competence_date": today.isoformat(),
            "payment_method": "CASH_ENVELOPE",
            "congregation": "Sede",
            "description": "Oferta de culto na Sede",
        },
    )
    assert c2.status_code == 201
    tx2_id = c2.json()["transaction_id"]

    # Extra confirmed inflow for Carlos that will be REVERSED with audit trail
    c3 = await client.post(
        "/api/v1/finance/admin/inflows",
        headers=adm_headers,
        data={
            "category_id": oferta_id,
            "amount": "200.00",
            "competence_date": today.isoformat(),
            "member_user_id": carlos_id,
            "description": "Lançamento duplicado",
        },
    )
    assert c3.status_code == 201
    tx3_id = c3.json()["transaction_id"]

    rev_tx3 = await client.post(
        f"/api/v1/finance/admin/transactions/{tx3_id}/reverse",
        headers=adm_headers,
        json={"reason": "Valor lançado em duplicidade na conferência"},
    )
    assert rev_tx3.status_code == 200
    assert rev_tx3.json()["status"] == "REVERSED"
    assert "duplicidade" in rev_tx3.json()["rejection_reason"]

    # Congregations & per-congregation vs consolidated balance sheet
    congs = (await client.get("/api/v1/finance/admin/congregations", headers=adm_headers)).json()
    assert "Filial Norte" in congs and "Sede" in congs

    bs_all = (
        await client.get(
            f"/api/v1/finance/admin/balance-sheet?year={today.year}&month={today.month}",
            headers=adm_headers,
        )
    ).json()
    assert bs_all["total_income"] == "1300.00"  # reversed 200 excluded!

    bs_filial = (
        await client.get(
            f"/api/v1/finance/admin/balance-sheet?year={today.year}&month={today.month}&congregation=Filial%20Norte",
            headers=adm_headers,
        )
    ).json()
    assert bs_filial["total_income"] == "1000.00"
    assert bs_filial["congregation"] == "Filial Norte"

    bs_sede = (
        await client.get(
            f"/api/v1/finance/admin/balance-sheet?year={today.year}&month={today.month}&congregation=Sede",
            headers=adm_headers,
        )
    ).json()
    assert bs_sede["total_income"] == "300.00"

    # Closed month blocks reversals
    assert (
        await client.post(
            "/api/v1/finance/admin/balance-sheet/close",
            headers=adm_headers,
            json={"year": today.year, "month": today.month},
        )
    ).status_code == 200
    blocked_rev = await client.post(
        f"/api/v1/finance/admin/transactions/{tx2_id}/reverse",
        headers=adm_headers,
        json={"reason": "Tentativa retroativa bloqueada"},
    )
    assert blocked_rev.status_code == 409

    # 2. Consolidated Annual Receipt (Member & Admin endpoints)
    mem_receipt = await client.get(
        f"/api/v1/finance/contributions/me/annual-receipt?year={today.year}",
        headers=mem_headers,
    )
    assert mem_receipt.status_code == 200
    r_data = mem_receipt.json()
    assert r_data["church_name"] == "Igreja Governança W3"
    assert r_data["church_cnpj"] == "12.345.678/0001-99"
    assert r_data["receipt_code"].startswith(f"SMR-{today.year}-")
    assert r_data["total_confirmed"] == "1000.00"
    assert r_data["contributions_count"] == 1

    adm_receipt = await client.get(
        f"/api/v1/finance/admin/members/{carlos_id}/annual-receipt?year={today.year}",
        headers=adm_headers,
    )
    assert adm_receipt.status_code == 200
    assert adm_receipt.json()["receipt_code"] == r_data["receipt_code"]

    # 3. Member Management + Last-Admin Demotion Protection
    # Cannot demote the sole admin
    members_list = (
        await client.get("/api/v1/finance/admin/members", headers=adm_headers)
    ).json()
    adm_id = next(m["user_id"] for m in members_list if m["role"] == "CHURCH_ADMIN")

    sole_demote = await client.patch(
        f"/api/v1/finance/admin/members/{adm_id}",
        headers=adm_headers,
        json={"role": "MEMBER"},
    )
    assert sole_demote.status_code == 400
    assert sole_demote.json()["error"]["code"] == "LAST_ADMIN_CANNOT_DEMOTE"

    # Promote Carlos, edit phone/congregation, then demote Carlos back cleanly
    promote = await client.patch(
        f"/api/v1/finance/admin/members/{carlos_id}",
        headers=adm_headers,
        json={"phone": "11988887777", "congregation": "Sede", "role": "CHURCH_ADMIN"},
    )
    assert promote.status_code == 200
    assert promote.json()["phone"] == "+5511988887777"
    assert promote.json()["congregation"] == "Sede"
    assert promote.json()["role"] == "CHURCH_ADMIN"

    demote = await client.patch(
        f"/api/v1/finance/admin/members/{carlos_id}",
        headers=adm_headers,
        json={"role": "MEMBER"},
    )
    assert demote.status_code == 200
    assert demote.json()["role"] == "MEMBER"


@pytest.mark.asyncio
async def test_wave3_recurring_bills_budgets_and_bank_reconciliation(client, tmp_path):
    _domain, adm_headers, mem_headers, _carlos_id = await _setup_church_with_member(client, tmp_path)
    today = date.today()

    exp_cats = (
        await client.get("/api/v1/finance/categories?kind=EXPENSE", headers=adm_headers)
    ).json()
    inc_cats = (
        await client.get("/api/v1/finance/categories?kind=INCOME", headers=adm_headers)
    ).json()
    energia_cat = next(c for c in exp_cats if "Energia" in c["name"])
    dizimo_cat = next(c for c in inc_cats if c["name"] == "Dízimo")

    # 1. Category budget ceiling -> test WARNING (>=80%) and EXCEEDED (>=100%)
    upd_budget = await client.patch(
        f"/api/v1/finance/admin/categories/{energia_cat['category_id']}",
        headers=adm_headers,
        json={"monthly_budget_limit": "500.00"},
    )
    assert upd_budget.status_code == 200
    assert upd_budget.json()["monthly_budget_limit"] == "500.00"

    # Create recurring bill for Energia (420.00 -> 84% WARNING after paying)
    bill_resp = await client.post(
        "/api/v1/governance/recurring-bills",
        headers=adm_headers,
        json={
            "category_id": energia_cat["category_id"],
            "title": "Conta de Luz Templo",
            "expected_amount": "420.00",
            "due_day": min(today.day, 28),
            "congregation": "Sede",
            "payment_method": "PIX",
        },
    )
    assert bill_resp.status_code == 201
    bill_id = bill_resp.json()["bill_id"]
    assert bill_resp.json()["period_status"] != "PAID"

    # Pay bill in 1 click -> generates outflow & marks PAID
    paid_resp = await client.post(
        f"/api/v1/governance/recurring-bills/{bill_id}/pay",
        headers=adm_headers,
        json={"year": today.year, "month": today.month},
    )
    assert paid_resp.status_code == 200
    assert paid_resp.json()["period_status"] == "PAID"
    assert paid_resp.json()["last_transaction_id"] is not None

    budgets_warn = (
        await client.get(
            f"/api/v1/governance/budgets?year={today.year}&month={today.month}",
            headers=adm_headers,
        )
    ).json()
    energia_b1 = next(b for b in budgets_warn if b["category_id"] == energia_cat["category_id"])
    assert energia_b1["spent_amount"] == "420.00"
    assert energia_b1["usage_percent"] == "84.00"
    assert energia_b1["alert_level"] == "WARNING"

    # Exceed budget with +100 expense -> EXCEEDED (104%)
    assert (
        await client.post(
            "/api/v1/finance/admin/outflows",
            headers=adm_headers,
            data={
                "category_id": energia_cat["category_id"],
                "amount": "100.00",
                "competence_date": today.isoformat(),
                "payment_method": "PIX",
                "description": "Taxa extra",
            },
        )
    ).status_code == 201

    budgets_exc = (
        await client.get(
            f"/api/v1/governance/budgets?year={today.year}&month={today.month}",
            headers=adm_headers,
        )
    ).json()
    energia_b2 = next(b for b in budgets_exc if b["category_id"] == energia_cat["category_id"])
    assert energia_b2["alert_level"] == "EXCEEDED"
    assert energia_b2["remaining_amount"] == "-20.00"

    # 2. Pending Member PIX + CSV Bank Reconciliation Auto-Match & Confirm
    pending_tx = await client.post(
        "/api/v1/finance/contributions",
        headers=mem_headers,
        data={
            "category_id": dizimo_cat["category_id"],
            "amount": "750.00",
            "competence_date": today.isoformat(),
            "payment_method": "PIX",
        },
        files={"receipt": ("pix.png", PNG_BYTES, "image/png")},
    )
    assert pending_tx.status_code == 201
    pending_tx_id = pending_tx.json()["transaction_id"]

    csv_content = (
        "Data;Descrição;Valor\n"
        f"{today.strftime('%d/%m/%Y')};PIX RECEBIDO CARLOS SILVA DIZIMO;750,00\n"
        f"{today.strftime('%d/%m/%Y')};TARIFA BANCARIA MENSAL;-29,90\n"
    ).encode()

    imp_csv = await client.post(
        "/api/v1/governance/reconciliation/import",
        headers=adm_headers,
        files={"file": ("extrato.csv", csv_content, "text/csv")},
    )
    assert imp_csv.status_code == 201, imp_csv.text
    detail = imp_csv.json()
    assert detail["summary"]["file_format"] == "CSV"
    assert detail["summary"]["total_lines"] == 2

    pix_line = next(ln for ln in detail["lines"] if ln["amount"] == "750.00")
    fee_line = next(ln for ln in detail["lines"] if ln["amount"] == "-29.90")
    assert pix_line["status"] == "SUGGESTED"
    assert pix_line["matched_transaction_id"] == pending_tx_id
    assert pix_line["suggested_tx_status"] == "PENDING"
    assert pix_line["match_score"] >= 80
    assert fee_line["status"] == "UNMATCHED"

    # Reconcile PIX line -> auto-confirms pending member contribution!
    rec = await client.post(
        f"/api/v1/governance/reconciliation/lines/{pix_line['line_id']}/reconcile",
        headers=adm_headers,
        json={"transaction_id": pending_tx_id, "confirm_pending": True},
    )
    assert rec.status_code == 200
    assert rec.json()["summary"]["matched_lines"] == 1
    assert next(ln for ln in rec.json()["lines"] if ln["line_id"] == pix_line["line_id"])["status"] == "RECONCILED"

    # Verify member contribution is now CONFIRMED in /admin/inflows
    confirmed = (
        await client.get("/api/v1/finance/admin/inflows?status=CONFIRMED", headers=adm_headers)
    ).json()
    assert any(tx["transaction_id"] == pending_tx_id for tx in confirmed)

    # Ignore unmatched bank fee line
    ign = await client.post(
        f"/api/v1/governance/reconciliation/lines/{fee_line['line_id']}/ignore",
        headers=adm_headers,
    )
    assert ign.status_code == 200
    assert next(ln for ln in ign.json()["lines"] if ln["line_id"] == fee_line["line_id"])["status"] == "IGNORED"

    # 3. Also test OFX import parsing
    ofx_bytes = (
        "<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKTRANLIST>"
        f"<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>{today.strftime('%Y%m%d')}120000"
        "<TRNAMT>-100.00<FITID>FIT999<MEMO>TAXA EXTRA</STMTTRN>"
        "</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"
    ).encode()
    imp_ofx = await client.post(
        "/api/v1/governance/reconciliation/import",
        headers=adm_headers,
        files={"file": ("banco.ofx", ofx_bytes, "application/x-ofx")},
    )
    assert imp_ofx.status_code == 201
    assert imp_ofx.json()["summary"]["file_format"] == "OFX"
    assert imp_ofx.json()["lines"][0]["status"] == "SUGGESTED"
