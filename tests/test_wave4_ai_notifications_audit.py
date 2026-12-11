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


@pytest.mark.asyncio
async def test_ai_extractors_support_openai_claude_gemini_and_fallback(client, monkeypatch):
    import httpx

    settings = get_settings()
    saved = {
        "AI_ENABLED": settings.AI_ENABLED,
        "AI_PROVIDER": settings.AI_PROVIDER,
        "AI_API_KEY": settings.AI_API_KEY,
        "AI_MODEL": settings.AI_MODEL,
        "AI_BASE_URL": settings.AI_BASE_URL,
    }

    domain = "ai-multi.wave4.org.br"
    reg = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja Multi IA",
            "slug": "igreja-multi-ia",
            "custom_domain": domain,
            "initial_admin_email": "adm@multi-ia.org.br",
            "initial_admin_name": "Pastor IA",
        },
    )
    assert reg.status_code == 201
    login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": domain},
        json={"email": "adm@multi-ia.org.br", "full_name": "Pastor IA"},
    )
    headers = {
        "X-Tenant-Domain": domain,
        "Authorization": f"Bearer {login.json()['access_token']}",
    }

    captured_calls: list[dict] = []

    class _FakeResponse:
        def __init__(self, status_code: int, payload: dict) -> None:
            self.status_code = status_code
            self._payload = payload

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                req = httpx.Request("POST", "https://mock.local")
                resp = httpx.Response(self.status_code, request=req)
                raise httpx.HTTPStatusError("mock error", request=req, response=resp)

        def json(self) -> dict:
            return self._payload

    orig_post = httpx.AsyncClient.post

    async def fake_post(self, url: str, *, headers=None, json=None, **kwargs):
        if not str(url).startswith("https://"):
            return await orig_post(self, url, headers=headers, json=json, **kwargs)
        captured_calls.append({"url": url, "headers": headers or {}, "json": json or {}})
        model_json = (
            '```json\n{"amount": "450,75", "competence_date": "2026-12-10", '
            '"payment_method": "pix", "category_name": "Dízimo", "confidence": 0.94}\n```'
        )
        if "chat/completions" in url:
            return _FakeResponse(
                200,
                {"choices": [{"message": {"content": model_json}}]},
            )
        if "/v1/messages" in url:
            return _FakeResponse(
                200,
                {"content": [{"type": "text", "text": model_json}]},
            )
        if ":generateContent" in url:
            return _FakeResponse(
                200,
                {"candidates": [{"content": {"parts": [{"text": model_json}]}}]},
            )
        return _FakeResponse(500, {})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n(COMPROVANTE PIX DIZIMO R$ 120,00 11/12/2026)\nendobj\n%%EOF"

    try:
        # 1. OpenAI (default gpt-4o-mini + PNG image_url)
        settings.AI_ENABLED = True
        settings.AI_PROVIDER = "openai"
        settings.AI_API_KEY = "sk-test-openai-secret"
        settings.AI_MODEL = ""
        settings.AI_BASE_URL = ""

        st_openai = await client.get("/api/v1/ai/status", headers=headers)
        assert st_openai.status_code == 200
        assert st_openai.json()["provider"] == "openai"
        assert st_openai.json()["model"] == "gpt-4o-mini"
        assert st_openai.json()["configured"] is True
        assert "openai" in st_openai.json()["supported_providers"]
        assert "claude" in st_openai.json()["supported_providers"]
        assert "gemini" in st_openai.json()["supported_providers"]
        assert "sk-test-openai-secret" not in st_openai.text

        res_openai_img = await client.post(
            "/api/v1/ai/extract-receipt",
            headers=headers,
            files={"receipt": ("pix.png", PNG_BYTES, "image/png")},
        )
        assert res_openai_img.status_code == 200
        data_openai = res_openai_img.json()
        assert data_openai["provider"] == "openai"
        assert data_openai["model"] == "gpt-4o-mini"
        assert data_openai["amount"] == "450.75"
        assert data_openai["payment_method"] == "PIX"
        assert data_openai["category_name"] == "Dízimo"
        assert captured_calls[-1]["url"] == "https://api.openai.com/v1/chat/completions"
        assert captured_calls[-1]["headers"]["Authorization"] == "Bearer sk-test-openai-secret"
        assert captured_calls[-1]["json"]["messages"][0]["content"][1]["type"] == "image_url"

        # OpenAI with PDF + custom base_url / model (openai_compatible)
        settings.AI_PROVIDER = "openai_compatible"
        settings.AI_BASE_URL = "https://openrouter.ai/api/v1/"
        settings.AI_MODEL = "openai/gpt-4.1-mini"
        res_compat_pdf = await client.post(
            "/api/v1/ai/extract-receipt",
            headers=headers,
            files={"receipt": ("comprovante.pdf", pdf_bytes, "application/pdf")},
        )
        assert res_compat_pdf.status_code == 200
        assert res_compat_pdf.json()["provider"] == "openai_compatible"
        assert res_compat_pdf.json()["model"] == "openai/gpt-4.1-mini"
        assert captured_calls[-1]["url"] == "https://openrouter.ai/api/v1/chat/completions"
        assert captured_calls[-1]["json"]["messages"][0]["content"][1]["type"] == "file"

        # 2. Claude (Anthropic alias) with image & PDF
        settings.AI_PROVIDER = "anthropic"
        settings.AI_API_KEY = "sk-ant-test"
        settings.AI_MODEL = ""
        settings.AI_BASE_URL = ""

        res_claude_img = await client.post(
            "/api/v1/ai/extract-receipt",
            headers=headers,
            files={"receipt": ("foto.png", PNG_BYTES, "image/png")},
        )
        assert res_claude_img.status_code == 200
        assert res_claude_img.json()["provider"] == "claude"
        assert res_claude_img.json()["model"] == "claude-3-5-haiku-latest"
        assert captured_calls[-1]["url"] == "https://api.anthropic.com/v1/messages"
        assert captured_calls[-1]["headers"]["x-api-key"] == "sk-ant-test"
        assert captured_calls[-1]["headers"]["anthropic-version"] == "2023-06-01"
        assert captured_calls[-1]["json"]["messages"][0]["content"][0]["type"] == "image"

        res_claude_pdf = await client.post(
            "/api/v1/ai/extract-receipt",
            headers=headers,
            files={"receipt": ("doc.pdf", pdf_bytes, "application/pdf")},
        )
        assert res_claude_pdf.status_code == 200
        assert captured_calls[-1]["json"]["messages"][0]["content"][0]["type"] == "document"

        # 3. Gemini with x-goog-api-key header (not in URL)
        settings.AI_PROVIDER = "gemini"
        settings.AI_API_KEY = "AIza-test-key"
        settings.AI_MODEL = ""
        res_gemini = await client.post(
            "/api/v1/ai/extract-receipt",
            headers=headers,
            files={"receipt": ("pix.png", PNG_BYTES, "image/png")},
        )
        assert res_gemini.status_code == 200
        assert res_gemini.json()["provider"] == "gemini"
        assert res_gemini.json()["model"] == "gemini-2.0-flash"
        assert "AIza-test-key" not in captured_calls[-1]["url"]
        assert captured_calls[-1]["headers"]["x-goog-api-key"] == "AIza-test-key"

        # 4. Fallback to heuristic on HTTP error
        async def failing_post(self, url: str, *, headers=None, json=None, **kwargs):
            if not str(url).startswith("https://"):
                return await orig_post(self, url, headers=headers, json=json, **kwargs)
            return _FakeResponse(500, {})

        monkeypatch.setattr(httpx.AsyncClient, "post", failing_post)
        res_fallback = await client.post(
            "/api/v1/ai/extract-receipt",
            headers=headers,
            files={"receipt": ("pix_dizimo_120_00.pdf", pdf_bytes, "application/pdf")},
        )
        assert res_fallback.status_code == 200
        assert res_fallback.json()["provider"] == "heuristic"
        assert res_fallback.json()["amount"] == "120.00"

        # 5. Blank AI_API_KEY reports configured=False and falls back to heuristic
        settings.AI_PROVIDER = "openai"
        settings.AI_API_KEY = ""
        st_unconf = await client.get("/api/v1/ai/status", headers=headers)
        assert st_unconf.status_code == 200
        assert st_unconf.json()["configured"] is False
    finally:
        for k, v in saved.items():
            setattr(settings, k, v)
