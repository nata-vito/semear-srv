import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from app.core.config import get_settings

MONITOR_LOGGER_NAME = "semear.monitor"

VALID_LOG_CATEGORIES: tuple[str, ...] = (
    "system",
    "http",
    "error",
    "auth",
    "audit",
    "ai",
    "whatsapp",
    "domain",
)

# Um único dict por requisição compartilhado entre middleware BaseHTTPMiddleware e handlers async.
_log_ctx: ContextVar[dict[str, str | None] | None] = ContextVar("semear_log_ctx", default=None)

_SENSITIVE_KEY_TOKENS = (
    "secret",
    "password",
    "token",
    "api_key",
    "authorization",
    "cookie",
    "raw_key",
    "database_url",
    "dsn",
)


def _infer_category(event: str) -> str:
    prefix = (event or "").split(".", 1)[0].strip().lower()
    if prefix == "app":
        return "system"
    if prefix in {"http", "error", "auth", "audit", "ai", "whatsapp", "domain", "system"}:
        return prefix
    return prefix or "general"


def reset_log_context(request_id: str, tenant_domain: str | None = None) -> None:
    _log_ctx.set(
        {
            "request_id": request_id,
            "tenant_domain": tenant_domain,
            "tenant_id": None,
            "user_id": None,
            "role": None,
        }
    )


def set_log_context(
    *,
    tenant_id: str | None = None,
    user_id: str | None = None,
    role: str | None = None,
) -> None:
    ctx = _log_ctx.get()
    if ctx is None:
        ctx = {
            "request_id": None,
            "tenant_domain": None,
            "tenant_id": None,
            "user_id": None,
            "role": None,
        }
        _log_ctx.set(ctx)
    if tenant_id is not None:
        ctx["tenant_id"] = tenant_id
    if user_id is not None:
        ctx["user_id"] = user_id
    if role is not None:
        ctx["role"] = role


def get_request_id() -> str | None:
    ctx = _log_ctx.get()
    return ctx.get("request_id") if ctx else None


def mask_phone(phone: str | None) -> str | None:
    if not phone:
        return None
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) <= 4:
        return "***"
    return f"***{digits[-4:]}"


def _sanitize_value(key: str, value: Any) -> Any:
    lowered = key.lower()
    if any(tok in lowered for tok in _SENSITIVE_KEY_TOKENS):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): _sanitize_value(str(k), v) for k, v in value.items()}
    return value


def safe_db_info(url: str) -> dict[str, str]:
    parsed = urlparse(url)
    scheme = parsed.scheme or "unknown"
    if scheme.startswith("sqlite"):
        return {"db_scheme": scheme, "db_host": "local-sqlite"}
    return {"db_scheme": scheme, "db_host": parsed.hostname or "unknown"}


class AgentStreamFormatter(logging.Formatter):
    """Formats single-line NDJSON or compact key=value logs segmented by category."""

    def format(self, record: logging.LogRecord) -> str:
        settings = get_settings()
        log_format = settings.LOG_FORMAT.strip().lower()
        event_name = getattr(record, "event_name", None) or record.name
        category = getattr(record, "event_category", None) or _infer_category(event_name)
        extra_fields = getattr(record, "event_fields", None) or {}

        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": "semear-srv",
            "env": settings.APP_ENV,
            "category": category,
            "event": event_name,
        }

        ctx = _log_ctx.get() or {}
        for k in ("request_id", "tenant_domain", "tenant_id", "user_id", "role"):
            v = ctx.get(k)
            if v is not None and k not in extra_fields:
                payload[k] = v

        for k, v in extra_fields.items():
            if v is not None:
                payload[k] = _sanitize_value(k, v)

        if not extra_fields and record.getMessage():
            payload["message"] = record.getMessage()

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        if log_format == "kv":
            parts: list[str] = []
            for k, v in payload.items():
                if isinstance(v, (dict, list)):
                    serialized = json.dumps(v, ensure_ascii=False, default=str)
                elif isinstance(v, str) and (" " in v or "=" in v or not v):
                    serialized = json.dumps(v, ensure_ascii=False)
                else:
                    serialized = str(v)
                parts.append(f"{k}={serialized}")
            return " ".join(parts)

        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging() -> logging.Logger:
    settings = get_settings()
    level = getattr(logging, settings.LOG_LEVEL.strip().upper(), logging.INFO)

    monitor_logger = logging.getLogger(MONITOR_LOGGER_NAME)
    monitor_logger.setLevel(level)
    monitor_logger.propagate = False

    if not any(getattr(h, "_semear_agent_handler", False) for h in monitor_logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(AgentStreamFormatter())
        handler._semear_agent_handler = True  # type: ignore[attr-defined]
        monitor_logger.addHandler(handler)

    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    return monitor_logger


def emit_log(
    event: str,
    *,
    level: str = "INFO",
    category: str | None = None,
    **fields: Any,
) -> None:
    settings = get_settings()
    resolved_category = (category or _infer_category(event)).strip().lower()
    allowed = settings.allowed_log_categories
    if allowed is not None and resolved_category not in allowed:
        return

    root_monitor = logging.getLogger(MONITOR_LOGGER_NAME)
    if not root_monitor.handlers:
        configure_logging()

    cat_logger = logging.getLogger(f"{MONITOR_LOGGER_NAME}.{resolved_category}")
    numeric_level = getattr(logging, level.strip().upper(), logging.INFO)
    cat_logger.log(
        numeric_level,
        event,
        extra={
            "event_name": event,
            "event_category": resolved_category,
            "event_fields": fields,
        },
    )
