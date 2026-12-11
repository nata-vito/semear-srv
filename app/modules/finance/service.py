import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import DomainException
from app.core.storage.local import LocalStorageProvider
from app.modules.audit.service import record_audit_log
from app.modules.finance.models import (
    Attachment,
    AttachmentType,
    PaymentMethod,
    Transaction,
    TransactionKind,
    TransactionStatus,
)
from app.modules.finance.repository import (
    FinanceRepository,
    build_receipt_storage_key,
    validate_receipt_file,
)
from app.modules.finance.schemas import (
    AnnualReceiptResponse,
    AttachmentResponse,
    CategoryBreakdownItem,
    CategoryResponse,
    ContributionResponse,
    MemberEvolutionResponse,
    MonthlyEvolutionPoint,
)
from app.modules.identity.models import TenantMembership, TenantRole, User
from app.modules.tenants.models import Tenant

MONTH_LABELS_PT = [
    "Jan", "Fev", "Mar", "Abr", "Mai", "Jun",
    "Jul", "Ago", "Set", "Out", "Nov", "Dez",
]


def _get_storage() -> LocalStorageProvider:
    settings = get_settings()
    return LocalStorageProvider(base_dir=settings.LOCAL_STORAGE_PATH)


def _map_contribution(
    tx: Transaction,
    category_name: str,
    attachments: list[Attachment] | None = None,
) -> ContributionResponse:
    att_list = attachments if attachments is not None else tx.attachments
    return ContributionResponse(
        transaction_id=tx.id,
        category_id=tx.category_id,
        category_name=category_name,
        amount=Decimal(tx.amount),
        competence_date=tx.competence_date,
        payment_method=tx.payment_method.value,
        status=tx.status.value,
        description=tx.description,
        congregation=tx.congregation,
        rejection_reason=tx.rejection_reason,
        reviewed_at=tx.reviewed_at,
        created_at=tx.created_at,
        attachments=[
            AttachmentResponse(
                attachment_id=att.id,
                original_filename=att.original_filename,
                content_type=att.content_type,
                size_bytes=att.size_bytes,
                attachment_type=att.attachment_type.value,
                download_url=f"/api/v1/finance/attachments/{att.id}/download",
            )
            for att in att_list
        ],
    )


async def list_categories(
    db: AsyncSession,
    *,
    tenant_id: str,
    kind: TransactionKind | None = None,
) -> list[CategoryResponse]:
    repo = FinanceRepository(db)
    categories = await repo.list_categories(tenant_id=tenant_id, kind=kind)
    return [
        CategoryResponse(
            category_id=c.id,
            name=c.name,
            kind=c.kind.value,
            is_system=c.is_system,
            is_active=c.is_active,
            subject_to_tithe_of_tithes=c.subject_to_tithe_of_tithes,
            sort_order=c.sort_order,
            monthly_budget_limit=c.monthly_budget_limit,
        )
        for c in categories
    ]


async def create_member_contribution(
    db: AsyncSession,
    *,
    tenant_id: str,
    user: User,
    category_id: str,
    amount: Decimal,
    competence_date: date,
    payment_method: PaymentMethod,
    attachment_type: AttachmentType,
    description: str | None,
    receipt: UploadFile,
    idempotency_key: str | None = None,
) -> ContributionResponse:
    repo = FinanceRepository(db)

    if idempotency_key:
        existing = await repo.get_transaction_by_idempotency(tenant_id, idempotency_key)
        if existing is not None:
            cat = await repo.get_category(tenant_id, existing.category_id)
            return _map_contribution(existing, cat.name if cat else "Categoria")

    if amount <= Decimal(0):
        raise DomainException(
            message="O valor do lançamento deve ser maior que zero.",
            code="INVALID_AMOUNT",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    category = await repo.get_category(tenant_id=tenant_id, category_id=category_id)
    if category is None or category.kind != TransactionKind.INCOME:
        raise DomainException(
            message="Categoria de entrada inválida para esta igreja.",
            code="INVALID_CATEGORY",
            status_code=status.HTTP_400_BAD_REQUEST,
            hint="Consulte GET /api/v1/finance/categories?kind=INCOME para obter as categorias válidas.",
        )

    file_bytes = await receipt.read()
    ext = validate_receipt_file(receipt.content_type, len(file_bytes), receipt.filename)

    storage_key = build_receipt_storage_key(tenant_id, competence_date, ext)
    storage = _get_storage()
    stored = await storage.upload(
        key=storage_key,
        data=file_bytes,
        content_type=receipt.content_type or "application/octet-stream",
    )

    tx = Transaction(
        tenant_id=tenant_id,
        kind=TransactionKind.INCOME,
        category_id=category.id,
        member_user_id=user.id,
        created_by_user_id=user.id,
        amount=amount,
        competence_date=competence_date,
        payment_method=payment_method,
        status=TransactionStatus.PENDING,
        description=description.strip() if description else None,
        congregation=await _resolve_member_congregation(repo, tenant_id, user.id),
        idempotency_key=idempotency_key,
    )
    db.add(tx)
    await db.flush()

    attachment = Attachment(
        tenant_id=tenant_id,
        transaction_id=tx.id,
        storage_key=stored.key,
        original_filename=receipt.filename or f"comprovante{ext}",
        content_type=stored.content_type,
        size_bytes=stored.size_bytes,
        attachment_type=attachment_type,
    )
    db.add(attachment)
    await db.flush()

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=user.id,
        action="MEMBER_CONTRIBUTION_CREATED",
        entity_type="Transaction",
        entity_id=tx.id,
        after_data={
            "category": category.name,
            "amount": str(amount),
            "competence_date": competence_date.isoformat(),
            "payment_method": payment_method.value,
            "attachment_type": attachment_type.value,
        },
    )

    await db.commit()
    return _map_contribution(tx, category.name, attachments=[attachment])


async def list_my_contributions(
    db: AsyncSession,
    *,
    tenant_id: str,
    user: User,
    year: int | None = None,
    month: int | None = None,
    category_id: str | None = None,
    status_filter: TransactionStatus | None = None,
) -> list[ContributionResponse]:
    repo = FinanceRepository(db)
    rows = await repo.list_member_contributions(
        tenant_id=tenant_id,
        member_user_id=user.id,
        year=year,
        month=month,
        category_id=category_id,
        status_filter=status_filter,
    )
    return [_map_contribution(tx, cat_name) for tx, cat_name in rows]


async def get_my_evolution(
    db: AsyncSession,
    *,
    tenant_id: str,
    user: User,
    year: int,
) -> MemberEvolutionResponse:
    repo = FinanceRepository(db)
    rows = await repo.get_member_year_transactions(
        tenant_id=tenant_id,
        member_user_id=user.id,
        year=year,
    )

    confirmed_by_month = [Decimal("0.00")] * 12
    pending_by_month = [Decimal("0.00")] * 12
    category_map: dict[str, list[Decimal]] = {}
    total_confirmed = Decimal("0.00")
    total_pending = Decimal("0.00")
    active_count = 0

    for month_num, cat_name, tx_status, amount in rows:
        if tx_status in (TransactionStatus.REJECTED, TransactionStatus.REVERSED):
            continue
        active_count += 1
        idx = month_num - 1
        if cat_name not in category_map:
            category_map[cat_name] = [Decimal("0.00"), Decimal("0.00")]

        if tx_status == TransactionStatus.CONFIRMED:
            confirmed_by_month[idx] += amount
            total_confirmed += amount
            category_map[cat_name][0] += amount
        elif tx_status == TransactionStatus.PENDING:
            pending_by_month[idx] += amount
            total_pending += amount
            category_map[cat_name][1] += amount

    today = date.today()
    current_month_idx = today.month - 1 if today.year == year else 11
    current_month_total = confirmed_by_month[current_month_idx] + pending_by_month[current_month_idx]

    monthly_series = [
        MonthlyEvolutionPoint(
            month=i + 1,
            label=MONTH_LABELS_PT[i],
            confirmed_total=confirmed_by_month[i],
            pending_total=pending_by_month[i],
            total=confirmed_by_month[i] + pending_by_month[i],
        )
        for i in range(12)
    ]

    by_category = [
        CategoryBreakdownItem(
            category_name=name,
            confirmed_total=vals[0],
            pending_total=vals[1],
            total=vals[0] + vals[1],
        )
        for name, vals in sorted(category_map.items(), key=lambda x: x[1][0] + x[1][1], reverse=True)
    ]

    return MemberEvolutionResponse(
        year=year,
        total_confirmed=total_confirmed,
        total_pending=total_pending,
        current_month_total=current_month_total,
        contributions_count=active_count,
        monthly_series=monthly_series,
        by_category=by_category,
    )


async def get_attachment_bytes_for_user(
    db: AsyncSession,
    *,
    tenant_id: str,
    attachment_id: str,
    user: User,
    membership: TenantMembership,
) -> tuple[bytes, str, str]:
    repo = FinanceRepository(db)
    found = await repo.get_attachment_with_transaction(
        tenant_id=tenant_id,
        attachment_id=attachment_id,
    )
    if found is None:
        raise DomainException(
            message="Comprovante não encontrado.",
            code="ATTACHMENT_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    attachment, tx = found
    is_admin = membership.role == TenantRole.CHURCH_ADMIN
    is_owner = tx.member_user_id == user.id or tx.created_by_user_id == user.id
    if not (is_admin or is_owner):
        raise DomainException(
            message="Você não tem permissão para visualizar este comprovante.",
            code="ATTACHMENT_FORBIDDEN",
            status_code=status.HTTP_403_FORBIDDEN,
        )

    storage = _get_storage()
    target = storage._safe_path(attachment.storage_key)
    if not target.exists():
        raise DomainException(
            message="Arquivo do comprovante não localizado no storage.",
            code="ATTACHMENT_FILE_MISSING",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    return target.read_bytes(), attachment.content_type, attachment.original_filename


async def _resolve_member_congregation(
    repo: FinanceRepository,
    tenant_id: str,
    user_id: str,
) -> str | None:
    found = await repo.get_member_with_membership_in_tenant(tenant_id, user_id)
    if found and found[1].congregation:
        return found[1].congregation.strip() or None
    return None


async def get_member_annual_receipt(
    db: AsyncSession,
    *,
    tenant: Tenant,
    member_user: User,
    membership: TenantMembership,
    year: int,
) -> AnnualReceiptResponse:
    repo = FinanceRepository(db)
    confirmed_rows = await repo.list_member_contributions(
        tenant_id=tenant.id,
        member_user_id=member_user.id,
        year=year,
        status_filter=TransactionStatus.CONFIRMED,
    )
    contributions = [_map_contribution(tx, cat_name) for tx, cat_name in confirmed_rows]

    confirmed_by_month = [Decimal("0.00")] * 12
    category_totals: dict[str, Decimal] = {}
    total_confirmed = Decimal("0.00")

    for tx, cat_name in confirmed_rows:
        amt = Decimal(tx.amount).quantize(Decimal("0.01"))
        idx = tx.competence_date.month - 1
        confirmed_by_month[idx] += amt
        total_confirmed += amt
        category_totals[cat_name] = category_totals.get(cat_name, Decimal("0.00")) + amt

    monthly_series = [
        MonthlyEvolutionPoint(
            month=i + 1,
            label=MONTH_LABELS_PT[i],
            confirmed_total=confirmed_by_month[i].quantize(Decimal("0.01")),
            pending_total=Decimal("0.00"),
            total=confirmed_by_month[i].quantize(Decimal("0.01")),
        )
        for i in range(12)
    ]
    by_category = [
        CategoryBreakdownItem(
            category_name=name,
            confirmed_total=val.quantize(Decimal("0.01")),
            pending_total=Decimal("0.00"),
            total=val.quantize(Decimal("0.01")),
        )
        for name, val in sorted(category_totals.items(), key=lambda x: x[1], reverse=True)
    ]
    digest = hashlib.sha256(f"{tenant.id}:{member_user.id}:{year}".encode()).hexdigest()[:10].upper()

    return AnnualReceiptResponse(
        church_name=tenant.name,
        church_cnpj=tenant.cnpj,
        church_city=tenant.city,
        church_state=tenant.state,
        church_logo_url=tenant.logo_url,
        primary_color=tenant.primary_color,
        member_name=member_user.full_name,
        member_email=member_user.email,
        member_phone=member_user.phone,
        member_congregation=membership.congregation,
        year=year,
        issued_at=datetime.now(UTC),
        receipt_code=f"SMR-{year}-{digest}",
        total_confirmed=total_confirmed.quantize(Decimal("0.01")),
        contributions_count=len(contributions),
        by_category=by_category,
        monthly_series=monthly_series,
        contributions=contributions,
    )
