import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, emit_log, reset_log_context, safe_db_info
from app.modules.registry import build_v1_router


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    db_info = safe_db_info(settings.async_database_url)
    whatsapp_mode = (
        "META_CLOUD_API"
        if (settings.WHATSAPP_ACCESS_TOKEN.strip() and settings.WHATSAPP_PHONE_NUMBER_ID.strip())
        else "SIMULATOR"
    )
    emit_log(
        "app.startup",
        category="system",
        db_scheme=db_info["db_scheme"],
        db_host=db_info["db_host"],
        storage_backend=settings.STORAGE_BACKEND,
        ai_enabled=settings.AI_ENABLED,
        ai_provider=settings.AI_PROVIDER,
        ai_model=settings.AI_MODEL.strip() or "provider-default",
        whatsapp_mode=whatsapp_mode,
        log_format=settings.LOG_FORMAT,
        log_level=settings.LOG_LEVEL,
        log_categories=settings.LOG_CATEGORIES,
        cors_origins_count=len(settings.cors_origin_list),
    )
    try:
        yield
    finally:
        emit_log("app.shutdown", category="system")


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging()

    app = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=_lifespan,
    )

    @app.middleware("http")
    async def agent_observability_middleware(request: Request, call_next):
        req_id = (request.headers.get("X-Request-ID") or "").strip() or f"req_{uuid4().hex[:12]}"
        tenant_domain = request.headers.get("X-Tenant-Domain") or request.headers.get("Host")
        reset_log_context(request_id=req_id, tenant_domain=tenant_domain)

        start = time.perf_counter()
        query_keys = sorted(request.query_params.keys())
        client_ip = request.client.host if request.client else None

        try:
            response = await call_next(request)
        except Exception as exc:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            emit_log(
                "error.unhandled",
                level="ERROR",
                category="error",
                method=request.method,
                path=request.url.path,
                query_keys=query_keys,
                status=500,
                duration_ms=duration_ms,
                error_type=type(exc).__name__,
                client_ip=client_ip,
            )
            raise

        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        response.headers["X-Request-ID"] = req_id
        status_code = response.status_code
        level = "ERROR" if status_code >= 500 else ("WARNING" if status_code >= 400 else "INFO")
        emit_log(
            "http.request",
            level=level,
            category="http",
            method=request.method,
            path=request.url.path,
            query_keys=query_keys,
            status=status_code,
            duration_ms=duration_ms,
            slow=duration_ms >= settings.LOG_SLOW_REQUEST_MS,
            client_ip=client_ip,
        )
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)
    app.include_router(build_v1_router(), prefix=settings.API_V1_PREFIX)

    return app


app = create_app()
