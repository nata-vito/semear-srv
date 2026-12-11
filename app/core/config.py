from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "Semear API"
    APP_ENV: str = "development"
    DEBUG: bool = True
    API_V1_PREFIX: str = "/api/v1"

    # Database (SQLite async by default for zero-dependency local dev; Postgres in Docker/Prod)
    DATABASE_URL: str = "sqlite+aiosqlite:///./semear_dev.db"

    # Security / JWT
    JWT_SECRET_KEY: str = "dev-secret-key-change-me-in-production-32bytes"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 14

    # Google OAuth 2.0
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URI: str = "http://localhost:5173/auth/google/callback"

    # CORS
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Storage
    STORAGE_BACKEND: str = "local"  # "local" | "s3"
    LOCAL_STORAGE_PATH: str = "./storage_uploads"
    S3_ENDPOINT_URL: str = ""
    S3_BUCKET_NAME: str = ""
    S3_ACCESS_KEY_ID: str = ""
    S3_SECRET_ACCESS_KEY: str = ""
    S3_REGION: str = "auto"

    # AI (Provider-agnostic Vision / Heuristic OCR Receipt Extraction)
    AI_ENABLED: bool = False
    AI_PROVIDER: str = "heuristic"  # "heuristic" | "openai" | "claude" | "gemini" | "openai_compatible"
    AI_API_KEY: str = ""
    AI_MODEL: str = ""  # Empty = provider default (gpt-4o-mini, claude-3-5-haiku-latest, gemini-2.0-flash)
    AI_BASE_URL: str = ""  # Optional custom endpoint (OpenRouter, Groq, Ollama, proxy)
    AI_TIMEOUT_SECONDS: float = 25.0

    # WhatsApp Global Bot (Meta Cloud API; simulator works when token/phone_id are blank)
    WHATSAPP_VERIFY_TOKEN: str = "semear-whatsapp-verify-dev"
    WHATSAPP_ACCESS_TOKEN: str = ""
    WHATSAPP_PHONE_NUMBER_ID: str = ""
    WHATSAPP_APP_SECRET: str = ""
    WHATSAPP_API_VERSION: str = "v21.0"
    WHATSAPP_BOT_DISPLAY_NUMBER: str = "+55 11 99999-0000"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
