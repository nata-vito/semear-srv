from datetime import datetime

from pydantic import BaseModel, Field

AVAILABLE_SCOPES = [
    "contributions:create",
    "contributions:read",
    "reports:read",
    "whatsapp:webhook",
]


class CreateApiKeyRequest(BaseModel):
    name: str = Field(
        min_length=2,
        max_length=100,
        description="Nome identificador da integração (ex: Bot WhatsApp Oficial, Agente n8n).",
    )
    scopes: list[str] = Field(
        default_factory=lambda: ["contributions:create", "contributions:read", "whatsapp:webhook"],
        description="Lista de permissões concedidas à chave.",
    )


class ApiKeyItemResponse(BaseModel):
    key_id: str
    name: str
    key_prefix: str
    scopes: list[str]
    is_active: bool
    last_used_at: datetime | None = None
    created_at: datetime


class CreateApiKeyResponse(ApiKeyItemResponse):
    raw_api_key: str = Field(
        description="Chave completa exibida UMA única vez. Guarde em local seguro.",
    )


class MemberLookupResponse(BaseModel):
    user_id: str
    full_name: str
    email: str
    phone: str | None = None
    congregation: str | None = None
    role: str
