from datetime import datetime

from pydantic import BaseModel, EmailStr, Field


class GoogleLoginRequest(BaseModel):
    id_token: str = Field(description="Google Identity Services JWT ID token.")


class DevGoogleLoginRequest(BaseModel):
    """Development-only mock Google login to test full onboarding & ticket flows locally."""

    email: EmailStr = Field(description="E-mail do usuário para simular login Google.")
    full_name: str = Field(min_length=2, max_length=160, description="Nome completo do usuário.")
    google_sub: str | None = Field(
        default=None,
        description="Identificador Google opcional (gerado a partir do e-mail se omitido).",
    )


class OnboardingRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=160, description="Nome completo do membro.")
    phone: str = Field(
        min_length=10,
        max_length=30,
        description="WhatsApp/Telefone com DDD (ex: 11999999999).",
    )
    congregation: str | None = Field(
        default=None,
        max_length=120,
        description="Congregação / Campus / Célula do membro (opcional).",
    )
    request_admin_access: bool = Field(
        default=False,
        description="Se true, abre um ticket no painel administrativo solicitando perfil CHURCH_ADMIN.",
    )
    admin_justification: str | None = Field(
        default=None,
        max_length=500,
        description="Justificativa para solicitação de acesso ADM (ex: Tesoureiro da igreja).",
    )


class PendingTicketSummary(BaseModel):
    ticket_id: str
    status: str
    requested_role: str
    justification: str | None = None
    review_notes: str | None = None
    reviewed_at: datetime | None = None


class SessionUserResponse(BaseModel):
    user_id: str
    email: str
    full_name: str
    avatar_url: str | None = None
    phone: str | None = None
    tenant_id: str
    tenant_name: str
    role: str
    congregation: str | None = None
    onboarding_completed: bool
    is_first_access: bool
    pending_admin_ticket: PendingTicketSummary | None = None
    latest_admin_ticket: PendingTicketSummary | None = None


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    session: SessionUserResponse
