from datetime import date

import pytest

from app.core.config import get_settings

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


@pytest.mark.asyncio
async def test_wave4_notifications_audit_logs_and_ai_receipt_extraction(client, tmp_path):
    settings = get_settings()
    settings.LOCAL_STORAGE_PATH = str(tmp_path)

    domain = "ai.wave4.org.br"
    reg = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja Visão Onda 4",
            "slug": "igreja-w4",
            "custom_domain": domain,
            "initial_admin_email": "adm@wave4.org.br",
            "initial_admin_name": "Pastor ADM",
        },
    )
    assert reg.status_code == 201

    adm_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "adm@wave4.org.br", "full_name": "Pastor ADM"},
    )
    adm_headers = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {adm_login.json()['access_token']}",
    }

    # Member onboards requesting ADM access -> generates ADMIN_TICKET_CREATED notification to ADM
    mem_login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "membro@wave4.org.br", "full_name": "Ana Lima"},
    )
    mem_headers = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {mem_login.json()['access_token']}",
    }
    onb = await client.post(
        "/api/v1/auth/onboarding",
        headers=mem_headers,
        json={
            "full_name": "Ana Lima",
            "phone": "11977774444",
            "request_admin_access": True,
            "admin_justification": "Tesoureira auxiliar",
        },
    )
    assert onb.status_code == 200

    adm_notifs = (await client.get("/api/v1/notifications/me", headers=adm_headers)).json()
    assert adm_notifs["unread_count"] >= 1
    assert any(n["kind"] == "ADMIN_TICKET_CREATED" for n in adm_notifs["items"])

    # Reject ticket -> notifies member
    tickets = (await client.get("/api/v1/tickets?status=PENDING", headers=adm_headers)).json()
    assert len(tickets) == 1
    rej_ticket = await client.post(
        f"/api/v1/tickets/{tickets[0]['ticket_id']}/review",
        headers=adm_headers,
        json={"decision": "REJECTED", "review_notes": "Aguardando assembleia"},
    )
    assert rej_ticket.status_code == 200

    # 1. AI Receipt Extraction via PDF text + filename hints
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n(COMPROVANTE PIX DIZIMO R$ 345,50 11/12/2026)\nendobj\n%%EOF"
    ai_resp = await client.post(
        "/api/v1/ai/extract-receipt",
        headers=mem_headers,
        files={"receipt": ("pix_dizimo_345_50.pdf", pdf_bytes, "application/pdf")},
    )
    assert ai_resp.status_code == 200, ai_resp.text
    ai_data = ai_resp.json()
    assert ai_data["amount"] == "345.50"
    assert ai_data["category_name"] == "Dízimo"
    assert ai_data["payment_method"] == "PIX"
    assert ai_data["competence_date"] == "2026-12-11"
    assert ai_data["confidence"] == 0.85
    assert ai_data["provider"] == "heuristic"

    # 2. Member submits contribution and ADM confirms -> notifies member
    contrib = await client.post(
        "/api/v1/finance/contributions",
        headers=mem_headers,
        data={
            "category_id": ai_data["category_id"],
            "amount": ai_data["amount"],
            "competence_date": date.today().isoformat(),
            "payment_method": "PIX",
        },
        files={"receipt": ("pix.png", PNG_BYTES, "image/png")},
    )
    assert contrib.status_code == 201
    tx_id = contrib.json()["transaction_id"]

    rev = await client.post(
        f"/api/v1/finance/admin/inflows/{tx_id}/review",
        headers=adm_headers,
        json={"decision": "CONFIRMED"},
    )
    assert rev.status_code == 200

    mem_notifs = (await client.get("/api/v1/notifications/me", headers=mem_headers)).json()
    assert mem_notifs["unread_count"] >= 2
    kinds = {n["kind"] for n in mem_notifs["items"]}
    assert "ADMIN_TICKET_REVIEWED" in kinds
    assert "INFLOW_CONFIRMED" in kinds

    # Mark one read and then read-all
    first_id = mem_notifs["items"][0]["notification_id"]
    mark_one = await client.post(f"/api/v1/notifications/{first_id}/read", headers=mem_headers)
    assert mark_one.status_code == 200
    assert mark_one.json()["is_read"] is True

    mark_all = await client.post("/api/v1/notifications/me/read-all", headers=mem_headers)
    assert mark_all.status_code == 200
    after_notifs = (await client.get("/api/v1/notifications/me", headers=mem_headers)).json()
    assert after_notifs["unread_count"] == 0

    # 3. Audit Trail Viewer & CSV Export
    audit_res = await client.get("/api/v1/audit/logs?action=INFLOW_CONFIRMED", headers=adm_headers)
    assert audit_res.status_code == 200
    logs = audit_res.json()
    assert len(logs) == 1
    assert logs[0]["entity_id"] == tx_id
    assert logs[0]["actor_email"] == "adm@wave4.org.br"

    csv_res = await client.get("/api/v1/audit/logs/export", headers=adm_headers)
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert "INFLOW_CONFIRMED" in csv_res.text

    # 4. WhatsApp Photo-First Zero-Typing AI OCR when AI_ENABLED=True
    prev_ai = settings.AI_ENABLED
    settings.AI_ENABLED = True
    try:
        wa_ai = await client.post(
            "/api/v1/whatsapp/simulator/message",
            headers=adm_headers,
            data={"sender_phone": "11977774444", "text": ""},
            files={"media": ("pix_dizimo_150_00.pdf", pdf_bytes, "application/pdf")},
        )
        assert wa_ai.status_code == 200, wa_ai.text
        wa_data = wa_ai.json()
        assert wa_data["session_state"] == "AWAITING_CONFIRMATION"
        assert "Confirmar Lançamento" in wa_data["replies"][0]["text"]
    finally:
        settings.AI_ENABLED = prev_ai
