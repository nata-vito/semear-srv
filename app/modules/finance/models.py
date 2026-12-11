import enum
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.models_base import TimestampMixin, UUIDPrimaryKeyMixin


class TransactionKind(str, enum.Enum):
    INCOME = "INCOME"
    EXPENSE = "EXPENSE"


class TransactionStatus(str, enum.Enum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    REVERSED = "REVERSED"


class PaymentMethod(str, enum.Enum):
    PIX = "PIX"
    TRANSFER = "TRANSFER"
    CASH_ENVELOPE = "CASH_ENVELOPE"
    CARD = "CARD"
    OTHER = "OTHER"


class AttachmentType(str, enum.Enum):
    RECEIPT = "RECEIPT"
    ENVELOPE_PHOTO = "ENVELOPE_PHOTO"
    INVOICE = "INVOICE"


class Category(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Income/expense categories customizable per church (e.g. Dízimo, Oferta, Missões, Aluguel)."""

    __tablename__ = "categories"
    __table_args__ = (
        UniqueConstraint("tenant_id", "kind", "name", name="uq_categories_tenant_kind_name"),
    )

    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[TransactionKind] = mapped_column(
        Enum(TransactionKind, native_enum=False),
        nullable=False,
    )
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    subject_to_tithe_of_tithes: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="0",
        nullable=False,
    )
    sort_order: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )
    monthly_budget_limit: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 2),
        nullable=True,
    )


class Transaction(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Unified financial entry for member tithes/offerings, church inflows, and church outflows."""

    __tablename__ = "transactions"
    __table_args__ = (
        Index(
            "ix_transactions_tenant_date_kind_status",
            "tenant_id",
            "competence_date",
            "kind",
            "status",
        ),
        Index(
            "ix_transactions_tenant_member_date",
            "tenant_id",
            "member_user_id",
            "competence_date",
        ),
        UniqueConstraint(
            "tenant_id",
            "idempotency_key",
            name="uq_transactions_tenant_idempotency_key",
        ),
    )

    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    kind: Mapped[TransactionKind] = mapped_column(
        Enum(TransactionKind, native_enum=False),
        nullable=False,
    )
    category_id: Mapped[str] = mapped_column(
        ForeignKey("categories.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    member_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    created_by_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    reviewed_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    competence_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    payment_method: Mapped[PaymentMethod] = mapped_column(
        Enum(PaymentMethod, native_enum=False),
        default=PaymentMethod.PIX,
        nullable=False,
    )
    status: Mapped[TransactionStatus] = mapped_column(
        Enum(TransactionStatus, native_enum=False),
        default=TransactionStatus.PENDING,
        nullable=False,
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Prevents duplicate entries from WhatsApp webhooks or AI agent retries
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    congregation: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)

    attachments: Mapped[list["Attachment"]] = relationship(
        back_populates="transaction",
        cascade="all, delete-orphan",
    )


class Attachment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Mandatory receipt/envelope photo for member submissions (and invoices for expenses)."""

    __tablename__ = "attachments"

    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    transaction_id: Mapped[str] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    attachment_type: Mapped[AttachmentType] = mapped_column(
        Enum(AttachmentType, native_enum=False),
        default=AttachmentType.RECEIPT,
        nullable=False,
    )

    transaction: Mapped["Transaction"] = relationship(back_populates="attachments")


class MonthlyClosing(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable monthly balance sheet snapshot (balancete mensal) per church."""

    __tablename__ = "monthly_closings"
    __table_args__ = (
        UniqueConstraint("tenant_id", "year", "month", name="uq_monthly_closings_tenant_period"),
    )

    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    opening_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    total_income: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    total_expense: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    closing_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    tithe_of_tithes_rate_snapshot: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        default=Decimal("10.00"),
        server_default="10.00",
        nullable=False,
    )
    tithe_of_tithes_base: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        default=Decimal("0.00"),
        server_default="0.00",
        nullable=False,
    )
    tithe_of_tithes_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        default=Decimal("0.00"),
        server_default="0.00",
        nullable=False,
    )
    closed_by_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    closed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
