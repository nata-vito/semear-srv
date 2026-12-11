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
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models_base import TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.finance.models import PaymentMethod


class ReconciliationStatus(str, enum.Enum):
    UNMATCHED = "UNMATCHED"
    SUGGESTED = "SUGGESTED"
    RECONCILED = "RECONCILED"
    IGNORED = "IGNORED"


class RecurringBill(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Fixed or recurring church obligations (rent, utilities, tithe transfers, missions)."""

    __tablename__ = "recurring_bills"
    __table_args__ = (
        Index("ix_recurring_bills_tenant_active", "tenant_id", "is_active"),
    )

    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    category_id: Mapped[str] = mapped_column(
        ForeignKey("categories.id", ondelete="RESTRICT"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    expected_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    due_day: Mapped[int] = mapped_column(Integer, nullable=False)
    congregation: Mapped[str | None] = mapped_column(String(120), nullable=True)
    payment_method: Mapped[PaymentMethod] = mapped_column(
        Enum(PaymentMethod, native_enum=False),
        default=PaymentMethod.PIX,
        nullable=False,
    )
    notes: Mapped[str | None] = mapped_column(String(300), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_paid_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_paid_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_transaction_id: Mapped[str | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL"),
        nullable=True,
    )


class BankStatementImport(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Uploaded OFX/CSV bank statement batch for treasury reconciliation."""

    __tablename__ = "bank_statement_imports"

    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    uploaded_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_format: Mapped[str] = mapped_column(String(10), nullable=False)
    total_lines: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    matched_lines: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class BankStatementLine(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Single bank statement movement cross-referenced against Semear transactions."""

    __tablename__ = "bank_statement_lines"
    __table_args__ = (
        Index("ix_bank_lines_import_status", "import_id", "status"),
    )

    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    import_id: Mapped[str] = mapped_column(
        ForeignKey("bank_statement_imports.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    fit_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    posted_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[ReconciliationStatus] = mapped_column(
        Enum(ReconciliationStatus, native_enum=False),
        default=ReconciliationStatus.UNMATCHED,
        nullable=False,
    )
    matched_transaction_id: Mapped[str | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL"),
        nullable=True,
    )
    match_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
