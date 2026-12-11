import os
from functools import lru_cache

from dotenv import load_dotenv
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Carrega variáveis do .env para os.environ localmente sem sobrescrever variáveis já definidas no sistema (Render/Docker).
load_dotenv(override=False)

_DEFAULT_JWT_SECRET = "dev-secret-key-change-me-in-production-32bytes"


def _env_str(key: str, default: str = "") -> str:
    value = os.getenv(key)
    return default if value is None else value


def _env_bool(key: str, default: bool = False) -> bool:
    raw = os.getenv(key)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(key: str, default: int) -> int:
    raw = os.getenv(key)
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


def _env_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    if raw is None or not raw.strip():
        return default
    return float(raw.strip())


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = Field(default_factory=lambda: _env_str("APP_NAME", "Semear API"))
    APP_ENV: str = Field(default_factory=lambda: _env_str("APP_ENV", "development"))
    DEBUG: bool = Field(default_factory=lambda: _env_bool("DEBUG", True))
    API_V1_PREFIX: str = Field(default_factory=lambda: _env_str("API_V1_PREFIX", "/api/v1"))
    LOG_FORMAT: str = Field(default_factory=lambda: _env_str("LOG_FORMAT", "json"))
    LOG_LEVEL: str = Field(default_factory=lambda: _env_str("LOG_LEVEL", "INFO"))
    LOG_CATEGORIES: str = Field(default_factory=lambda: _env_str("LOG_CATEGORIES", "*"))
    LOG_SQL: bool = Field(default_factory=lambda: _env_bool("LOG_SQL", False))
    LOG_SLOW_REQUEST_MS: float = Field(
        default_factory=lambda: _env_float("LOG_SLOW_REQUEST_MS", 1000.0)
    )

    # Database (SQLite async by default for zero-dependency local dev; Postgres in Docker/Prod)
    DATABASE_URL: str = Field(
        default_factory=lambda: _env_str("DATABASE_URL", "sqlite+aiosqlite:///./semear_dev.db")
    )

    # Security / JWT / Cookies
    JWT_SECRET_KEY: str = Field(
        default_factory=lambda: _env_str("JWT_SECRET_KEY", _DEFAULT_JWT_SECRET)
    )
    JWT_ALGORITHM: str = Field(default_factory=lambda: _env_str("JWT_ALGORITHM", "HS256"))
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(
        default_factory=lambda: _env_int("ACCESS_TOKEN_EXPIRE_MINUTES", 30)
    )
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(
        default_factory=lambda: _env_int("REFRESH_TOKEN_EXPIRE_DAYS", 14)
    )
    COOKIE_SAMESITE: str = Field(default_factory=lambda: _env_str("COOKIE_SAMESITE", ""))

    # Google OAuth 2.0
    GOOGLE_CLIENT_ID: str = Field(default_factory=lambda: _env_str("GOOGLE_CLIENT_ID", ""))
    GOOGLE_CLIENT_SECRET: str = Field(
        default_factory=lambda: _env_str("GOOGLE_CLIENT_SECRET", "")
    )
    GOOGLE_REDIRECT_URI: str = Field(
        default_factory=lambda: _env_str(
            "GOOGLE_REDIRECT_URI", "http://localhost:5173/auth/google/callback"
        )
    )

    # CORS
    CORS_ORIGINS: str = Field(
        default_factory=lambda: _env_str(
            "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        )
    )

    # Storage
    STORAGE_BACKEND: str = Field(default_factory=lambda: _env_str("STORAGE_BACKEND", "local"))
    LOCAL_STORAGE_PATH: str = Field(
        default_factory=lambda: _env_str("LOCAL_STORAGE_PATH", "./storage_uploads")
    )
    S3_ENDPOINT_URL: str = Field(default_factory=lambda: _env_str("S3_ENDPOINT_URL", ""))
    S3_BUCKET_NAME: str = Field(default_factory=lambda: _env_str("S3_BUCKET_NAME", ""))
    S3_ACCESS_KEY_ID: str = Field(default_factory=lambda: _env_str("S3_ACCESS_KEY_ID", ""))
    S3_SECRET_ACCESS_KEY: str = Field(
        default_factory=lambda: _env_str("S3_SECRET_ACCESS_KEY", "")
    )
    S3_REGION: str = Field(default_factory=lambda: _env_str("S3_REGION", "auto"))

    # AI (Provider-agnostic Vision / Heuristic OCR Receipt Extraction)
    AI_ENABLED: bool = Field(default_factory=lambda: _env_bool("AI_ENABLED", False))
    AI_PROVIDER: str = Field(default_factory=lambda: _env_str("AI_PROVIDER", "heuristic"))
    AI_API_KEY: str = Field(default_factory=lambda: _env_str("AI_API_KEY", ""))
    AI_MODEL: str = Field(default_factory=lambda: _env_str("AI_MODEL", ""))
    AI_BASE_URL: str = Field(default_factory=lambda: _env_str("AI_BASE_URL", ""))
    AI_TIMEOUT_SECONDS: float = Field(
        default_factory=lambda: _env_float("AI_TIMEOUT_SECONDS", 25.0)
    )

    # WhatsApp Global Bot (Meta Cloud API; simulator works when token/phone_id are blank)
    WHATSAPP_VERIFY_TOKEN: str = Field(
        default_factory=lambda: _env_str("WHATSAPP_VERIFY_TOKEN", "semear-whatsapp-verify-dev")
    )
    WHATSAPP_ACCESS_TOKEN: str = Field(
        default_factory=lambda: _env_str("WHATSAPP_ACCESS_TOKEN", "")
    )
    WHATSAPP_PHONE_NUMBER_ID: str = Field(
        default_factory=lambda: _env_str("WHATSAPP_PHONE_NUMBER_ID", "")
    )
    WHATSAPP_APP_SECRET: str = Field(default_factory=lambda: _env_str("WHATSAPP_APP_SECRET", ""))
    WHATSAPP_API_VERSION: str = Field(
        default_factory=lambda: _env_str("WHATSAPP_API_VERSION", "v21.0")
    )
    WHATSAPP_BOT_DISPLAY_NUMBER: str = Field(
        default_factory=lambda: _env_str("WHATSAPP_BOT_DISPLAY_NUMBER", "+55 11 99999-0000")
    )

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        samesite = self.COOKIE_SAMESITE.strip().lower()
        if samesite and samesite not in {"lax", "strict", "none"}:
            raise ValueError("COOKIE_SAMESITE must be 'lax', 'strict', 'none', or empty.")

        log_fmt = self.LOG_FORMAT.strip().lower()
        if log_fmt not in {"json", "kv"}:
            raise ValueError("LOG_FORMAT must be 'json' or 'kv'.")

        if self.APP_ENV.strip().lower() == "production":
            if (
                self.JWT_SECRET_KEY.strip() == _DEFAULT_JWT_SECRET
                or len(self.JWT_SECRET_KEY.strip()) < 32
            ):
                raise ValueError(
                    "In production, JWT_SECRET_KEY must be overridden with >= 32 characters."
                )
            if self.DEBUG:
                raise ValueError("In production, DEBUG must be false.")
            if self.WHATSAPP_ACCESS_TOKEN.strip() and not self.WHATSAPP_APP_SECRET.strip():
                raise ValueError(
                    "In production, WHATSAPP_APP_SECRET is required when WHATSAPP_ACCESS_TOKEN is set."
                )
        return self

    @property
    def async_database_url(self) -> str:
        url = self.DATABASE_URL.strip()
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://") :]
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url[len("postgresql://") :]
        return url

    @property
    def effective_cookie_samesite(self) -> str:
        override = self.COOKIE_SAMESITE.strip().lower()
        if override in {"lax", "strict", "none"}:
            return override
        return "none" if self.APP_ENV.strip().lower() == "production" else "lax"

    @property
    def allowed_log_categories(self) -> set[str] | None:
        raw = self.LOG_CATEGORIES.strip()
        if not raw or raw == "*":
            return None
        return {c.strip().lower() for c in raw.split(",") if c.strip()}

    @property
    def cookie_secure(self) -> bool:
        return (
            self.APP_ENV.strip().lower() == "production"
            or self.effective_cookie_samesite == "none"
        )

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    load_dotenv(override=False)
    return Settings()
