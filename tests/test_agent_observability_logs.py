import json
import logging

import pytest

from app.core.config import get_settings
from app.core.logging import (
    MONITOR_LOGGER_NAME,
    AgentStreamFormatter,
    configure_logging,
    emit_log,
    mask_phone,
    safe_db_info,
)


def test_logging_redacts_secrets_masks_phones_and_formats_kv():
    settings = get_settings()
    prev_fmt = settings.LOG_FORMAT
    assert mask_phone("+5511988887766") == "***7766"
    assert mask_phone("123") == "***"
    assert safe_db_info("postgresql+psycopg://user:supersecret@ep-host.neon.tech/db") == {
        "db_scheme": "postgresql+psycopg",
        "db_host": "ep-host.neon.tech",
    }

    formatter = AgentStreamFormatter()
    rec = logging.LogRecord(
        name=MONITOR_LOGGER_NAME,
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="ai.extract.ok",
        args=(),
        exc_info=None,
    )
    rec.event_name = "ai.extract.ok"  # type: ignore[attr-defined]
    rec.event_category = "ai"  # type: ignore[attr-defined]
    rec.event_fields = {  # type: ignore[attr-defined]
        "api_key": "sk-live-secret-value",
        "nested": {"authorization": "Bearer 123", "model": "gpt-6-luna"},
        "duration_ms": 42.5,
    }

    try:
        settings.LOG_FORMAT = "json"
        as_json = json.loads(formatter.format(rec))
        assert as_json["category"] == "ai"
        assert as_json["event"] == "ai.extract.ok"
        assert as_json["api_key"] == "[REDACTED]"
        assert as_json["nested"]["authorization"] == "[REDACTED]"
        assert as_json["nested"]["model"] == "gpt-6-luna"
        assert as_json["duration_ms"] == 42.5

        settings.LOG_FORMAT = "kv"
        as_kv = formatter.format(rec)
        assert "category=ai" in as_kv
        assert "event=ai.extract.ok" in as_kv
        assert "api_key=[REDACTED]" in as_kv
        assert "sk-live-secret-value" not in as_kv
    finally:
        settings.LOG_FORMAT = prev_fmt


def test_log_category_filtering(capsys):
    settings = get_settings()
    prev_cats = settings.LOG_CATEGORIES
    logger = logging.getLogger(MONITOR_LOGGER_NAME)
    logger.handlers.clear()
    configure_logging()

    try:
        settings.LOG_CATEGORIES = "error,ai"
        emit_log("http.request", category="http", status=200)
        emit_log("error.domain", level="WARNING", category="error", code="TEST")
        emit_log("ai.extract.ok", category="ai", model="gpt-6-luna")

        out_lines = [
            json.loads(line)
            for line in capsys.readouterr().out.splitlines()
            if line.strip().startswith("{")
        ]
        cats = [item["category"] for item in out_lines]
        assert cats == ["error", "ai"]
    finally:
        settings.LOG_CATEGORIES = prev_cats


@pytest.mark.asyncio
async def test_http_middleware_correlates_request_id_context_and_errors(client, capsys):
    # Ensure handler writes to pytest-captured sys.stdout
    logger = logging.getLogger(MONITOR_LOGGER_NAME)
    logger.handlers.clear()
    configure_logging()

    health = await client.get(
        "/api/v1/health",
        headers={"X-Request-ID": "req_agent_probe_001"},
    )
    assert health.status_code == 200
    assert health.headers["X-Request-ID"] == "req_agent_probe_001"

    bad_reg = await client.post(
        "/api/v1/tenants/register",
        headers={"X-Request-ID": "req_agent_val_422"},
        json={
            "name": "Igreja Log Teste",
            "slug": "igreja-log-teste",
            "custom_domain": "log.qa.org.br",
            "state": "S",
            "initial_admin_email": "adm@log.qa.org.br",
            "initial_admin_name": "Adm Log",
        },
    )
    assert bad_reg.status_code == 422
    assert bad_reg.headers["X-Request-ID"] == "req_agent_val_422"

    reg = await client.post(
        "/api/v1/tenants/register",
        json={
            "name": "Igreja Log Teste",
            "slug": "igreja-log-teste",
            "custom_domain": "log.qa.org.br",
            "state": "SP",
            "initial_admin_email": "adm@log.qa.org.br",
            "initial_admin_name": "Adm Log",
        },
    )
    assert reg.status_code == 201
    login = await client.post(
        "/api/v1/auth/dev-google",
        headers={"X-Tenant-Domain": "log.qa.org.br"},
        json={"email": "adm@log.qa.org.br", "full_name": "Adm Log"},
    )
    token = login.json()["access_token"]

    not_found = await client.get(
        "/api/v1/finance/admin/members/00000000-0000-0000-0000-000000000000/annual-receipt",
        headers={
            "X-Tenant-Domain": "log.qa.org.br",
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "req_agent_dom_404",
        },
    )
    assert not_found.status_code == 404
    assert not_found.json()["error"]["request_id"] == "req_agent_dom_404"

    emit_log("agent.probe.done", category="system", status="ok")

    stdout_lines = [line for line in capsys.readouterr().out.splitlines() if line.strip().startswith("{")]
    parsed_lines = [json.loads(line) for line in stdout_lines]
    cats = {item["category"] for item in parsed_lines}
    assert {"http", "error", "audit", "auth", "system"}.issubset(cats)

    val_log = next(
        item
        for item in parsed_lines
        if item["event"] == "error.validation" and item.get("request_id") == "req_agent_val_422"
    )
    assert val_log["category"] == "error"
    assert "body.state" in val_log["fields"]

    auth_log = next(item for item in parsed_lines if item["event"] == "auth.login")
    assert auth_log["category"] == "auth"
    assert auth_log["provider"] == "dev-google"

    dom_http = next(
        item
        for item in parsed_lines
        if item["event"] == "http.request" and item.get("request_id") == "req_agent_dom_404"
    )
    assert dom_http["category"] == "http"
    assert dom_http["status"] == 404
    assert dom_http["role"] == "CHURCH_ADMIN"
    assert dom_http["tenant_id"] == reg.json()["tenant_id"]
    assert isinstance(dom_http["duration_ms"], (int, float))
