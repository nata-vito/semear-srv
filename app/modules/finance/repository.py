from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from fastapi import status
from sqlalchemy import extract, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import DomainException
from app.modules.finance.models import (
    Attachment,
    Category,
    MonthlyClosing,
    Transaction,
    TransactionKind,
    TransactionStatus,
)
from app.modules.identity.models import TenantMembership, User

ALLOWED_RECEIPT_CONTENT_TYPES: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "application/pdf": ".pdf",
}
MAX_RECEIPT_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB


def validate_receipt_file(content_type: str | None, size_bytes: int, filename: str | None) -> str:
    """Validate receipt content type and size; return safe file extension."""
    ct = (content_type or "").lower().strip()
    if ct not in ALLOWED_RECEIPT_CONTENT_TYPES:
        raise DomainException(
            message="Formato de comprovante não suportado.",
            code="INVALID_RECEIPT_TYPE",
            status_code=status.HTTP_400_BAD_REQUEST,
            hint="Envie uma imagem (JPG, PNG, WEBP) ou arquivo PDF.",
        )
    if size_bytes <= 0:
        raise DomainException(
            message="O arquivo de comprovante está vazio.",
            code="EMPTY_RECEIPT_FILE",
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    if size_bytes > MAX_RECEIPT_SIZE_BYTES:
        raise DomainException(
            message="O comprovante excede o limite de 5 MB.",
            code="RECEIPT_TOO_LARGE",
            status_code=status.HTTP_400_BAD_REQUEST,
            hint="Reduza o tamanho da imagem ou envie um PDF menor que 5 MB.",
        )
    return ALLOWED_RECEIPT_CONTENT_TYPES[ct]


def build_receipt_storage_key(tenant_id: str, competence_date: date, ext: str) -> str:
    safe_ext = Path(f"file{ext}").suffix or ".bin"
    return (
        f"tenants/{tenant_id}/receipts/"
        f"{competence_date.year}/{competence_date.month:02d}/{uuid4()}{safe_ext}"
    )


class FinanceRepository:
    """Data-access layer for categories, transactions, and attachments (strictly tenant-scoped)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_categories(
        self,
        tenant_id: str,
        kind: TransactionKind | None = None,
        include_inactive: bool = False,
    ) -> list[Category]:
        stmt = (
            select(Category)
            .where(Category.tenant_id == tenant_id)
            .order_by(Category.sort_order.asc(), Category.is_system.desc(), Category.name.asc())
        )
        if not include_inactive:
            stmt = stmt.where(Category.is_active.is_(True))
        if kind is not None:
            stmt = stmt.where(Category.kind == kind)
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def get_category(
        self,
        tenant_id: str,
        category_id: str,
    ) -> Category | None:
        stmt = select(Category).where(
            Category.tenant_id == tenant_id,
            Category.id == category_id,
            Category.is_active.is_(True),
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_category_by_id_any_status(
        self,
        tenant_id: str,
        category_id: str,
    ) -> Category | None:
        stmt = select(Category).where(
            Category.tenant_id == tenant_id,
            Category.id == category_id,
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_transaction_by_idempotency(
        self,
        tenant_id: str,
        idempotency_key: str,
    ) -> Transaction | None:
        stmt = (
            select(Transaction)
            .options(selectinload(Transaction.attachments))
            .where(
                Transaction.tenant_id == tenant_id,
                Transaction.idempotency_key == idempotency_key,
            )
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def list_member_contributions(
        self,
        tenant_id: str,
        member_user_id: str,
        *,
        year: int | None = None,
        month: int | None = None,
        category_id: str | None = None,
        status_filter: TransactionStatus | None = None,
    ) -> list[tuple[Transaction, str]]:
        stmt = (
            select(Transaction, Category.name)
            .join(Category, Category.id == Transaction.category_id)
            .options(selectinload(Transaction.attachments))
            .where(
                Transaction.tenant_id == tenant_id,
                Transaction.member_user_id == member_user_id,
                Transaction.kind == TransactionKind.INCOME,
            )
            .order_by(Transaction.competence_date.desc(), Transaction.created_at.desc())
        )
        if year is not None:
            stmt = stmt.where(extract("year", Transaction.competence_date) == year)
        if month is not None:
            stmt = stmt.where(extract("month", Transaction.competence_date) == month)
        if category_id is not None:
            stmt = stmt.where(Transaction.category_id == category_id)
        if status_filter is not None:
            stmt = stmt.where(Transaction.status == status_filter)

        result = await self.db.execute(stmt)
        return list(result.all())

    async def get_attachment_with_transaction(
        self,
        tenant_id: str,
        attachment_id: str,
    ) -> tuple[Attachment, Transaction] | None:
        stmt = (
            select(Attachment, Transaction)
            .join(Transaction, Transaction.id == Attachment.transaction_id)
            .where(
                Attachment.tenant_id == tenant_id,
                Attachment.id == attachment_id,
            )
        )
        result = await self.db.execute(stmt)
        row = result.first()
        if row is None:
            return None
        return row[0], row[1]

    async def get_member_year_transactions(
        self,
        tenant_id: str,
        member_user_id: str,
        year: int,
    ) -> list[tuple[int, str, TransactionStatus, Decimal]]:
        stmt = (
            select(
                extract("month", Transaction.competence_date).label("month"),
                Category.name,
                Transaction.status,
                Transaction.amount,
            )
            .join(Category, Category.id == Transaction.category_id)
            .where(
                Transaction.tenant_id == tenant_id,
                Transaction.member_user_id == member_user_id,
                Transaction.kind == TransactionKind.INCOME,
                extract("year", Transaction.competence_date) == year,
            )
        )
        result = await self.db.execute(stmt)
        return [(int(r[0]), str(r[1]), r[2], Decimal(r[3])) for r in result.all()]

    # --- Admin (CHURCH_ADMIN) queries ---

    async def list_church_members(
        self,
        tenant_id: str,
        *,
        search: str | None = None,
        limit: int = 50,
    ) -> list[tuple[User, TenantMembership]]:
        stmt = (
            select(User, TenantMembership)
            .join(TenantMembership, TenantMembership.user_id == User.id)
            .where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.is_active.is_(True),
                User.is_active.is_(True),
            )
            .order_by(User.full_name.asc())
        )
        if search and search.strip():
            q = f"%{search.strip()}%"
            stmt = stmt.where(
                or_(
                    User.full_name.ilike(q),
                    User.email.ilike(q),
                    User.phone.ilike(q),
                )
            )
        stmt = stmt.limit(limit)
        result = await self.db.execute(stmt)
        return [(r[0], r[1]) for r in result.all()]

    async def get_member_with_membership_in_tenant(
        self,
        tenant_id: str,
        user_id: str,
    ) -> tuple[User, TenantMembership] | None:
        stmt = (
            select(User, TenantMembership)
            .join(TenantMembership, TenantMembership.user_id == User.id)
            .where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.user_id == user_id,
                TenantMembership.is_active.is_(True),
                User.is_active.is_(True),
            )
        )
        result = await self.db.execute(stmt)
        row = result.first()
        if row is None:
            return None
        return row[0], row[1]

    async def get_member_in_tenant(self, tenant_id: str, user_id: str) -> User | None:
        row = await self.get_member_with_membership_in_tenant(tenant_id, user_id)
        return row[0] if row else None

    async def list_church_transactions(
        self,
        tenant_id: str,
        *,
        kind: TransactionKind,
        year: int | None = None,
        month: int | None = None,
        category_id: str | None = None,
        member_user_id: str | None = None,
        status_filter: TransactionStatus | None = None,
        search: str | None = None,
        congregation: str | None = None,
    ) -> list[tuple[Transaction, str, str | None, str | None]]:
        stmt = (
            select(Transaction, Category.name, User.full_name, User.email)
            .join(Category, Category.id == Transaction.category_id)
            .outerjoin(User, User.id == Transaction.member_user_id)
            .options(selectinload(Transaction.attachments))
            .where(
                Transaction.tenant_id == tenant_id,
                Transaction.kind == kind,
            )
            .order_by(Transaction.competence_date.desc(), Transaction.created_at.desc())
        )
        if year is not None:
            stmt = stmt.where(extract("year", Transaction.competence_date) == year)
        if month is not None:
            stmt = stmt.where(extract("month", Transaction.competence_date) == month)
        if category_id is not None:
            stmt = stmt.where(Transaction.category_id == category_id)
        if member_user_id is not None:
            stmt = stmt.where(Transaction.member_user_id == member_user_id)
        if status_filter is not None:
            stmt = stmt.where(Transaction.status == status_filter)
        if congregation and congregation.strip():
            stmt = stmt.where(Transaction.congregation == congregation.strip())
        if search and search.strip():
            q = f"%{search.strip()}%"
            stmt = stmt.where(
                or_(
                    User.full_name.ilike(q),
                    User.email.ilike(q),
                    Transaction.description.ilike(q),
                    Category.name.ilike(q),
                )
            )

        result = await self.db.execute(stmt)
        return [(r[0], str(r[1]), r[2], r[3]) for r in result.all()]

    async def list_pending_inflows_for_batch(
        self,
        tenant_id: str,
        *,
        transaction_ids: list[str] | None = None,
        year: int | None = None,
        month: int | None = None,
        search: str | None = None,
    ) -> list[Transaction]:
        stmt = (
            select(Transaction)
            .join(Category, Category.id == Transaction.category_id)
            .outerjoin(User, User.id == Transaction.member_user_id)
            .where(
                Transaction.tenant_id == tenant_id,
                Transaction.kind == TransactionKind.INCOME,
                Transaction.status == TransactionStatus.PENDING,
            )
        )
        if transaction_ids is not None:
            if not transaction_ids:
                return []
            stmt = stmt.where(Transaction.id.in_(transaction_ids))
        else:
            if year is not None:
                stmt = stmt.where(extract("year", Transaction.competence_date) == year)
            if month is not None:
                stmt = stmt.where(extract("month", Transaction.competence_date) == month)
            if search and search.strip():
                q = f"%{search.strip()}%"
                stmt = stmt.where(
                    or_(
                        User.full_name.ilike(q),
                        User.email.ilike(q),
                        Transaction.description.ilike(q),
                        Category.name.ilike(q),
                    )
                )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def get_transaction_for_tenant(
        self,
        tenant_id: str,
        transaction_id: str,
    ) -> tuple[Transaction, str, str | None, str | None] | None:
        stmt = (
            select(Transaction, Category.name, User.full_name, User.email)
            .join(Category, Category.id == Transaction.category_id)
            .outerjoin(User, User.id == Transaction.member_user_id)
            .options(selectinload(Transaction.attachments))
            .where(
                Transaction.tenant_id == tenant_id,
                Transaction.id == transaction_id,
            )
        )
        result = await self.db.execute(stmt)
        row = result.first()
        if row is None:
            return None
        return row[0], str(row[1]), row[2], row[3]

    async def get_monthly_closing(
        self,
        tenant_id: str,
        year: int,
        month: int,
    ) -> MonthlyClosing | None:
        stmt = select(MonthlyClosing).where(
            MonthlyClosing.tenant_id == tenant_id,
            MonthlyClosing.year == year,
            MonthlyClosing.month == month,
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def list_monthly_closings_for_year(
        self,
        tenant_id: str,
        year: int,
    ) -> dict[int, MonthlyClosing]:
        stmt = select(MonthlyClosing).where(
            MonthlyClosing.tenant_id == tenant_id,
            MonthlyClosing.year == year,
        )
        result = await self.db.execute(stmt)
        return {mc.month: mc for mc in result.scalars().all()}

    async def get_confirmed_balance_before(
        self,
        tenant_id: str,
        before_date: date,
        congregation: str | None = None,
    ) -> Decimal:
        stmt = (
            select(Transaction.kind, func.coalesce(func.sum(Transaction.amount), 0))
            .where(
                Transaction.tenant_id == tenant_id,
                Transaction.status == TransactionStatus.CONFIRMED,
                Transaction.competence_date < before_date,
            )
            .group_by(Transaction.kind)
        )
        if congregation and congregation.strip():
            stmt = stmt.where(Transaction.congregation == congregation.strip())
        result = await self.db.execute(stmt)
        income = Decimal("0.00")
        expense = Decimal("0.00")
        for kind, total in result.all():
            if kind == TransactionKind.INCOME:
                income = Decimal(total).quantize(Decimal("0.01"))
            elif kind == TransactionKind.EXPENSE:
                expense = Decimal(total).quantize(Decimal("0.01"))
        return (income - expense).quantize(Decimal("0.01"))

    async def get_church_period_rows(
        self,
        tenant_id: str,
        year: int,
        month: int,
        congregation: str | None = None,
    ) -> list[tuple[TransactionKind, TransactionStatus, str, Decimal, bool]]:
        stmt = (
            select(
                Transaction.kind,
                Transaction.status,
                Category.name,
                Transaction.amount,
                Category.subject_to_tithe_of_tithes,
            )
            .join(Category, Category.id == Transaction.category_id)
            .where(
                Transaction.tenant_id == tenant_id,
                extract("year", Transaction.competence_date) == year,
                extract("month", Transaction.competence_date) == month,
            )
        )
        if congregation and congregation.strip():
            stmt = stmt.where(Transaction.congregation == congregation.strip())
        result = await self.db.execute(stmt)
        return [(r[0], r[1], str(r[2]), Decimal(r[3]), bool(r[4])) for r in result.all()]

    async def count_active_admins(self, tenant_id: str) -> int:
        from app.modules.identity.models import TenantRole

        stmt = (
            select(func.count(TenantMembership.id))
            .join(User, User.id == TenantMembership.user_id)
            .where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.role == TenantRole.CHURCH_ADMIN,
                TenantMembership.is_active.is_(True),
                User.is_active.is_(True),
            )
        )
        res = await self.db.execute(stmt)
        return int(res.scalar_one() or 0)

    async def list_distinct_congregations(self, tenant_id: str) -> list[str]:
        m_stmt = select(TenantMembership.congregation).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.is_active.is_(True),
            TenantMembership.congregation.is_not(None),
        )
        t_stmt = select(Transaction.congregation).where(
            Transaction.tenant_id == tenant_id,
            Transaction.congregation.is_not(None),
        )
        m_res = await self.db.execute(m_stmt)
        t_res = await self.db.execute(t_stmt)
        found = {
            c.strip()
            for c in [*m_res.scalars().all(), *t_res.scalars().all()]
            if c and c.strip()
        }
        return sorted(found)

    async def get_church_year_rows(
        self,
        tenant_id: str,
        year: int,
    ) -> list[tuple[int, TransactionKind, TransactionStatus, Decimal]]:
        stmt = select(
            extract("month", Transaction.competence_date).label("month"),
            Transaction.kind,
            Transaction.status,
            Transaction.amount,
        ).where(
            Transaction.tenant_id == tenant_id,
            extract("year", Transaction.competence_date) == year,
        )
        result = await self.db.execute(stmt)
        return [(int(r[0]), r[1], r[2], Decimal(r[3])) for r in result.all()]

    async def get_church_year_detailed_rows(
        self,
        tenant_id: str,
        year: int,
    ) -> list[tuple[int, TransactionKind, TransactionStatus, str, Decimal, bool]]:
        stmt = (
            select(
                extract("month", Transaction.competence_date).label("month"),
                Transaction.kind,
                Transaction.status,
                Category.name,
                Transaction.amount,
                Category.subject_to_tithe_of_tithes,
            )
            .join(Category, Category.id == Transaction.category_id)
            .where(
                Transaction.tenant_id == tenant_id,
                extract("year", Transaction.competence_date) == year,
            )
        )
        result = await self.db.execute(stmt)
        return [
            (int(r[0]), r[1], r[2], str(r[3]), Decimal(r[4]), bool(r[5]))
            for r in result.all()
        ]
