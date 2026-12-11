from datetime import date

import pytest

from app.core.config import get_settings

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


async def _register_church(
    client,
    *,
    name: str,
    slug: str,
    domain: str,
    admin_email: str,
    admin_name: str = "Pastor Admin",
) -> dict:
    resp = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": name,
            "slug": slug,
            "custom_domain": domain,
            "initial_admin_email": admin_email,
            "initial_admin_name": admin_name,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _dev_login_and_onboard(
    client,
    *,
    domain: str,
    email: str,
    full_name: str,
    phone: str | None = None,
) -> dict:
    login_resp = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": email, "full_name": full_name},
    )
    assert login_resp.status_code == 200, login_resp.text
    token = login_resp.json()["access_token"]
    headers = {"X-Tenant-Domain": domain, "Authorization": f"Bearer {token}"}

    if phone is not None:
        onb_resp = await client.post(
            "/api/v1/auth/onboarding",
            headers=headers,
            json={"full_name": full_name, "phone": phone, "request_admin_access": False},
        )
        assert onb_resp.status_code == 200, onb_resp.text
    return headers


@pytest.mark.asyncio
async def test_meta_webhook_verification_and_idempotency(client):
    settings = get_settings()

    ok_resp = await client.get(
        "/api/v1/whatsapp/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": settings.WHATSAPP_VERIFY_TOKEN,
            "hub.challenge": "challenge-123",
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.text == "challenge-123"

    bad_resp = await client.get(
        "/api/v1/whatsapp/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "challenge-123",
        },
    )
    assert bad_resp.status_code == 403

    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "from": "5511999990001",
                                    "id": "wamid.unknown.1",
                                    "type": "text",
                                    "text": {"body": "Oi"},
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    wh_1 = await client.post("/api/v1/whatsapp/webhook", json=payload)
    assert wh_1.status_code == 200
    assert wh_1.json() == {"status": "ok", "processed": 1}

    # Same wamid retried should not fail or duplicate actions
    wh_2 = await client.post("/api/v1/whatsapp/webhook", json=payload)
    assert wh_2.status_code == 200
    assert wh_2.json() == {"status": "ok", "processed": 1}


@pytest.mark.asyncio
async def test_whatsapp_photo_first_custom_cat_burst_and_undo(client, tmp_path):
    settings = get_settings()
    settings.LOCAL_STORAGE_PATH = str(tmp_path)

    domain = "bot.wave2.org.br"
    await _register_church(
        client,
        name="Igreja Bot Wave 2",
        slug="igreja-bot-w2",
        domain=domain,
        admin_email="adm@wave2.org.br",
    )
    adm_headers = await _dev_login_and_onboard(
        client,
        domain=domain,
        email="adm@wave2.org.br",
        full_name="Pastor ADM",
        phone="11988880000",
    )
    # Create a custom Wave 1 category to ensure bot loads categories dynamically
    cat_resp = await client.post(
        "/api/v1/finance/admin/categories",
        headers=adm_headers,
        json={
            "name": "Primícias",
            "kind": "INCOME",
            "subject_to_tithe_of_tithes": True,
            "sort_order": 5,
        },
    )
    assert cat_resp.status_code == 201
    primicias_id = cat_resp.json()["category_id"]

    await _dev_login_and_onboard(
        client,
        domain=domain,
        email="carlos.w2@gmail.com",
        full_name="Carlos Membro",
        phone="11977771111",
    )

    # 0-church unregistered number
    unreg = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=adm_headers,
        data={"sender_phone": "11911112222", "text": "oi"},
    )
    assert unreg.status_code == 200
    assert "não encontrei o telefone" in unreg.json()["replies"][0]["text"]

    # Burst ("rajada"): Photo 1 without caption + Photo 2 right behind it
    p1 = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=adm_headers,
        data={"sender_phone": "11977771111", "text": ""},
        files={"media": ("comp1.png", PNG_BYTES, "image/png")},
    )
    assert p1.status_code == 200, p1.text
    p1_data = p1.json()
    assert p1_data["resolved_tenant_name"] == "Igreja Bot Wave 2"
    assert p1_data["queued_media_count"] == 1
    assert p1_data["session_state"] == "AWAITING_CONTRIBUTION_DETAILS"
    # Verify custom Wave 1 category appears in dynamic list_items
    list_ids = [item["id"] for item in p1_data["replies"][0]["list_items"]]
    assert f"cat:{primicias_id}" in list_ids

    p2 = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=adm_headers,
        data={"sender_phone": "11977771111", "text": ""},
        files={"media": ("comp2.png", PNG_BYTES, "image/png")},
    )
    assert p2.status_code == 200
    assert p2.json()["queued_media_count"] == 2
    assert "fila" in p2.json()["replies"][0]["text"]

    # Tap dynamic category Primícias -> bot asks amount
    pick_cat = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=adm_headers,
        data={"sender_phone": "11977771111", "action_id": f"cat:{primicias_id}"},
    )
    assert pick_cat.status_code == 200
    assert "Primícias" in pick_cat.json()["replies"][0]["text"]

    # Provide amount -> confirmation button
    send_amt = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=adm_headers,
        data={"sender_phone": "11977771111", "text": "250"},
    )
    assert send_amt.status_code == 200
    assert send_amt.json()["session_state"] == "AWAITING_CONFIRMATION"
    assert "R$ 250,00" in send_amt.json()["replies"][0]["text"]

    # Confirm #1 -> receipt with Undo button + automatic prompt for #2
    conf1 = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=adm_headers,
        data={"sender_phone": "11977771111", "action_id": "action:confirm"},
    )
    assert conf1.status_code == 200, conf1.text
    conf1_data = conf1.json()
    assert conf1_data["created_transaction_id"] is not None
    assert conf1_data["queued_media_count"] == 1
    assert conf1_data["session_state"] == "AWAITING_CONTRIBUTION_DETAILS"
    assert len(conf1_data["replies"]) == 2
    assert conf1_data["replies"][0]["buttons"][0]["id"] == "action:undo"
    assert "comprovante #2" in conf1_data["replies"][1]["text"]

    # Complete #2 with text "80 oferta" and confirm
    txt2 = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=adm_headers,
        data={"sender_phone": "11977771111", "text": "80 oferta"},
    )
    assert txt2.status_code == 200
    assert txt2.json()["session_state"] == "AWAITING_CONFIRMATION"

    conf2 = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=adm_headers,
        data={"sender_phone": "11977771111", "action_id": "action:confirm"},
    )
    assert conf2.status_code == 200
    assert conf2.json()["queued_media_count"] == 0
    assert conf2.json()["session_state"] == "IDLE"

    # Undo #2 via Meu Assessor button
    undo = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=adm_headers,
        data={"sender_phone": "11977771111", "action_id": "action:undo"},
    )
    assert undo.status_code == 200
    assert "desfeito" in undo.json()["replies"][0]["text"].lower()

    # Member queries "extrato" -> should show 250 pending and exclude undone 80
    ext = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=adm_headers,
        data={"sender_phone": "11977771111", "text": "extrato"},
    )
    assert ext.status_code == 200
    assert "R$ 250,00" in ext.json()["replies"][0]["text"]


@pytest.mark.asyncio
async def test_whatsapp_multi_tenant_audio_and_admin_flows(client, tmp_path):
    settings = get_settings()
    settings.LOCAL_STORAGE_PATH = str(tmp_path)

    dom_a = "sede.wave2.org.br"
    dom_b = "filial.wave2.org.br"
    t_a = await _register_church(
        client,
        name="Igreja Sede A",
        slug="sede-a",
        domain=dom_a,
        admin_email="adm@sede.org.br",
    )
    t_b = await _register_church(
        client,
        name="Igreja Filial B",
        slug="filial-b",
        domain=dom_b,
        admin_email="adm@filial.org.br",
    )

    # Same phone linked to BOTH churches (ADM in Sede A, Member in Filial B)
    adm_a_headers = await _dev_login_and_onboard(
        client,
        domain=dom_a,
        email="multi@igreja.org.br",
        full_name="Pastor Multi",
        phone="11966665555",
    )
    # Also promote adm@sede as admin caller
    sede_adm = await _dev_login_and_onboard(
        client,
        domain=dom_a,
        email="adm@sede.org.br",
        full_name="Pastor Titular",
        phone="11955554444",
    )
    await _dev_login_and_onboard(
        client,
        domain=dom_b,
        email="multi@igreja.org.br",
        full_name="Pastor Multi",
        phone="11966665555",
    )
    # Regular member in Sede A
    await _dev_login_and_onboard(
        client,
        domain=dom_a,
        email="carlos@sede.org.br",
        full_name="Carlos Santos",
        phone="11944443333",
    )
    assert adm_a_headers is not None

    # 1. Photo-First from multi-church phone -> asks which church, preserves queued photo
    ask_tenant = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=sede_adm,
        data={"sender_phone": "11966665555", "text": ""},
        files={"media": ("multi.png", PNG_BYTES, "image/png")},
    )
    assert ask_tenant.status_code == 200
    assert ask_tenant.json()["session_state"] == "AWAITING_TENANT_CHOICE"
    tenant_btns = {b["title"]: b["id"] for b in ask_tenant.json()["replies"][0]["buttons"]}
    assert f"tenant:{t_a['tenant_id']}" in tenant_btns.values()
    assert f"tenant:{t_b['tenant_id']}" in tenant_btns.values()

    # Select Filial B -> resumes queued photo in Filial B
    picked_b = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=sede_adm,
        data={"sender_phone": "11966665555", "action_id": f"tenant:{t_b['tenant_id']}"},
    )
    assert picked_b.status_code == 200
    assert picked_b.json()["resolved_tenant_name"] == "Igreja Filial B"
    assert picked_b.json()["session_state"] == "AWAITING_CONTRIBUTION_DETAILS"

    # Send simulated audio transcript "dízimo de 300 reais" -> confirmation -> confirm!
    audio_msg = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=sede_adm,
        data={
            "sender_phone": "11966665555",
            "audio_transcript": "dízimo de 300 reais",
        },
    )
    assert audio_msg.status_code == 200
    assert audio_msg.json()["session_state"] == "AWAITING_CONFIRMATION"
    assert "R$ 300,00" in audio_msg.json()["replies"][0]["text"]

    conf_b = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=sede_adm,
        data={"sender_phone": "11966665555", "action_id": "action:confirm"},
    )
    assert conf_b.status_code == 200
    assert conf_b.json()["created_transaction_id"] is not None

    # 2. ADM of Sede A launches "500 dizimo para Carlos" via WhatsApp
    adm_inflow = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=sede_adm,
        data={"sender_phone": "11955554444", "text": "500 dizimo para Carlos"},
    )
    assert adm_inflow.status_code == 200, adm_inflow.text
    assert adm_inflow.json()["session_state"] == "AWAITING_CONFIRMATION"
    assert "Carlos Santos" in adm_inflow.json()["replies"][0]["text"]

    conf_inflow = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=sede_adm,
        data={"sender_phone": "11955554444", "action_id": "action:confirm"},
    )
    assert conf_inflow.status_code == 200
    assert "Carlos Santos" in conf_inflow.json()["replies"][0]["text"]

    # 3. ADM sends invoice photo with caption "saida energia 420" (Cofre de notas fiscais!)
    adm_out = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=sede_adm,
        data={"sender_phone": "11955554444", "text": "saida energia 420"},
        files={"media": ("luz.png", PNG_BYTES, "image/png")},
    )
    assert adm_out.status_code == 200
    assert adm_out.json()["session_state"] == "AWAITING_CONFIRMATION"
    assert "Saída" in adm_out.json()["replies"][0]["text"]

    conf_out = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=sede_adm,
        data={"sender_phone": "11955554444", "action_id": "action:confirm"},
    )
    assert conf_out.status_code == 200
    assert conf_out.json()["created_transaction_id"] is not None

    # 4. ADM queries "resumo" & triggers Proactive Summary
    adm_resumo = await client.post(
        "/api/v1/whatsapp/simulator/message",
        headers=sede_adm,
        data={"sender_phone": "11955554444", "text": "resumo"},
    )
    assert adm_resumo.status_code == 200
    assert "R$ 500,00" in adm_resumo.json()["replies"][0]["text"]
    assert "R$ 420,00" in adm_resumo.json()["replies"][0]["text"]

    today = date.today()
    proactive = await client.post(
        f"/api/v1/whatsapp/admin/proactive-summary?year={today.year}&month={today.month}",
        headers=sede_adm,
    )
    assert proactive.status_code == 200
    pro_data = proactive.json()
    assert pro_data["recipients_count"] >= 1
    assert "R$ 500,00" in pro_data["message_text"]
    assert "R$ 420,00" in pro_data["message_text"]

    # 5. Status & logs endpoints
    status_resp = await client.get("/api/v1/whatsapp/admin/status", headers=sede_adm)
    assert status_resp.status_code == 200
    assert status_resp.json()["mode"] == "SIMULATOR"
    assert status_resp.json()["messages_count"] > 0

    logs_resp = await client.get("/api/v1/whatsapp/admin/logs", headers=sede_adm)
    assert logs_resp.status_code == 200
    assert len(logs_resp.json()) > 0
