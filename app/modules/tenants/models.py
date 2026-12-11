import enum
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.models_base import TimestampMixin, UUIDPrimaryKeyMixin


class DomainVerificationStatus(str, enum.Enum):
    PENDING_DNS = "PENDING_DNS"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"


class Tenant(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Represents a church (white-label tenant)."""

    __tablename__ = "tenants"

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    cnpj: Mapped[str | None] = mapped_column(String(18), unique=True, nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    state: Mapped[str | None] = mapped_column(String(2), nullable=True)

    # White-label branding
    logo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    favicon_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    primary_color: Mapped[str] = mapped_column(String(7), default="#1E40AF", nullable=False)
    secondary_color: Mapped[str] = mapped_column(String(7), default="#0F172A", nullable=False)
    accent_color: Mapped[str] = mapped_column(String(7), default="#10B981", nullable=False)

    # Financial rules (Tithe of Tithes / Dízimo dos Dízimos)
    tithe_of_tithes_enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="1",
        nullable=False,
    )
    tithe_of_tithes_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        default=Decimal("10.00"),
        server_default="10.00",
        nullable=False,
    )

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    domains: Mapped[list["CustomDomain"]] = relationship(
        back_populates="tenant",
        cascade="all, delete-orphan",
    )


class CustomDomain(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Custom domain bound to a church tenant (e.g. financeiro.minhaigreja.org.br)."""

    __tablename__ = "custom_domains"

    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    domain: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    verification_status: Mapped[DomainVerificationStatus] = mapped_column(
        Enum(DomainVerificationStatus, native_enum=False),
        default=DomainVerificationStatus.PENDING_DNS,
        nullable=False,
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    tenant: Mapped["Tenant"] = relationship(back_populates="domains")
