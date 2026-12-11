import re
from decimal import Decimal

from pydantic import BaseModel, EmailStr, Field, field_validator


class TenantThemeSchema(BaseModel):
    primary_color: str = Field(default="#1E40AF", description="Primary brand hex color.")
    secondary_color: str = Field(default="#0F172A", description="Secondary brand hex color.")
    accent_color: str = Field(default="#10B981", description="Accent brand hex color.")
    logo_url: str | None = Field(default=None, description="Church logo URL.")
    favicon_url: str | None = Field(default=None, description="Church favicon URL.")

    @field_validator("primary_color", "secondary_color", "accent_color")
    @classmethod
    def validate_hex_color(cls, value: str) -> str:
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
            raise ValueError("Cor deve estar no formato hexadecimal #RRGGBB.")
        return value.upper()


class PublicTenantConfigResponse(BaseModel):
    tenant_id: str | None = Field(default=None, description="Resolved church tenant UUID.")
    name: str = Field(description="Church or platform display name.")
    slug: str = Field(description="URL-safe identifier.")
    domain: str = Field(description="Domain used to resolve this config.")
    is_platform_default: bool = Field(
        default=False,
        description="True when no verified church custom domain matched.",
    )
    tithe_of_tithes_enabled: bool = Field(
        default=True,
        description="Whether Dízimo dos Dízimos calculation is enabled.",
    )
    tithe_of_tithes_rate: Decimal = Field(
        default=Decimal("10.00"),
        description="Percentage rate for Dízimo dos Dízimos.",
    )
    theme: TenantThemeSchema


class RegisterChurchRequest(BaseModel):
    name: str = Field(min_length=3, max_length=160, description="Nome oficial da igreja.")
    slug: str = Field(min_length=3, max_length=80, description="Identificador único (ex: igreja-vida).")
    custom_domain: str = Field(
        min_length=4,
        max_length=255,
        description="Domínio customizado da igreja (ex: financeiro.igrejavida.org.br).",
    )
    cnpj: str | None = Field(default=None, max_length=18)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=30)
    city: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, min_length=2, max_length=2)
    primary_color: str = Field(default="#1E40AF")
    secondary_color: str = Field(default="#0F172A")
    accent_color: str = Field(default="#10B981")
    logo_url: str | None = Field(default=None, max_length=500)
    initial_admin_name: str = Field(min_length=2, max_length=160, description="Nome do primeiro administrador.")
    initial_admin_email: EmailStr = Field(description="E-mail Google do primeiro administrador.")

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        clean = value.strip().lower()
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", clean):
            raise ValueError("Slug deve conter apenas letras minúsculas, números e hífens.")
        return clean

    @field_validator("custom_domain")
    @classmethod
    def normalize_domain(cls, value: str) -> str:
        clean = value.strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0]
        clean = clean.split(":")[0]
        if "." not in clean and clean != "localhost":
            raise ValueError("Informe um domínio válido (ex: financeiro.suaigreja.org.br).")
        return clean


class RegisterChurchResponse(BaseModel):
    tenant_id: str
    name: str
    slug: str
    custom_domain: str
    domain_status: str
    initial_admin_email: str
    theme: TenantThemeSchema


class ChurchSummaryResponse(BaseModel):
    tenant_id: str
    name: str
    slug: str
    custom_domain: str | None
    primary_color: str
    city: str | None
    state: str | None


class UpdateChurchBrandingRequest(BaseModel):
    name: str | None = Field(default=None, min_length=3, max_length=160)
    logo_url: str | None = Field(default=None, max_length=500)
    favicon_url: str | None = Field(default=None, max_length=500)
    primary_color: str | None = None
    secondary_color: str | None = None
    accent_color: str | None = None
    city: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, min_length=2, max_length=2)
    tithe_of_tithes_enabled: bool | None = None
    tithe_of_tithes_rate: Decimal | None = Field(default=None, ge=Decimal(0), le=Decimal(100))

    @field_validator("primary_color", "secondary_color", "accent_color")
    @classmethod
    def validate_optional_hex(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
            raise ValueError("Cor deve estar no formato hexadecimal #RRGGBB.")
        return value.upper()
