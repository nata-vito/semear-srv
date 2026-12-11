import csv
import io
from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import normalize_phone_e164
from app.core.exceptions import DomainException
from app.core.storage.local import LocalStorageProvider
from app.modules.audit.service import record_audit_log
from app.modules.finance.models import (
    Attachment,
    AttachmentType,
    Category,
    MonthlyClosing,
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
    AdminTransactionResponse,
    AnnualBalanceSheetResponse,
    AnnualMonthSummary,
    AnnualReceiptResponse,
    AttachmentResponse,
    BalanceSheetCategoryLine,
    BalanceSheetResponse,
    BatchApproveInflowsRequest,
    BatchApproveInflowsResponse,
    CategoryResponse,
    ChurchEvolutionResponse,
    ChurchMemberItemResponse,
    ChurchMonthlyEvolutionPoint,
    CloseMonthRequest,
    CreateCategoryRequest,
    CreateTitheTransferRequest,
    MemberReportResponse,
    ReverseTransactionRequest,
    ReviewContributionRequest,
    TitheOfTithesSummary,
    UpdateCategoryRequest,
    UpdateChurchMemberRequest,
)
from app.modules.finance.service import (
    MONTH_LABELS_PT,
    get_member_annual_receipt,
    get_my_evolution,
    list_my_contributions,
)
from app.modules.identity.models import TenantRole, User
from app.modules.notifications.service import notify_user
from app.modules.tenants.models import Tenant

TITHE_OF_TITHES_CATEGORY_NAMES = {"dízimo dos dízimos", "dizimo dos dizimos"}


def _is_tithe_transfer_category(name: str) -> bool:
    return name.strip().lower() in TITHE_OF_TITHES_CATEGORY_NAMES


def _get_storage() -> LocalStorageProvider:
    settings = get_settings()
    return LocalStorageProvider(base_dir=settings.LOCAL_STORAGE_PATH)


def _map_category(cat: Category) -> CategoryResponse:
    return CategoryResponse(
        category_id=cat.id,
        name=cat.name,
        kind=cat.kind.value,
        is_system=cat.is_system,
        is_active=cat.is_active,
        subject_to_tithe_of_tithes=cat.subject_to_tithe_of_tithes,
        sort_order=cat.sort_order,
        monthly_budget_limit=cat.monthly_budget_limit,
    )


def _map_admin_tx(
    tx: Transaction,
    category_name: str,
    member_name: str | None,
    member_email: str | None,
    attachments: list[Attachment] | None = None,
) -> AdminTransactionResponse:
    att_list = attachments if attachments is not None else tx.attachments
    return AdminTransactionResponse(
        transaction_id=tx.id,
        kind=tx.kind.value,
        category_id=tx.category_id,
        category_name=category_name,
        member_user_id=tx.member_user_id,
        member_name=member_name,
        member_email=member_email,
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


async def _ensure_period_not_closed(
    repo: FinanceRepository,
    tenant_id: str,
    competence_date: date,
) -> None:
    closed = await repo.get_monthly_closing(
        tenant_id=tenant_id,
        year=competence_date.year,
        month=competence_date.month,
    )
    if closed is not None:
        raise DomainException(
            message=(
                f"O balancete de {competence_date.month:02d}/{competence_date.year} "
                "já está fechado e não aceita novos lançamentos ou alterações."
            ),
            code="PERIOD_CLOSED",
            status_code=status.HTTP_409_CONFLICT,
        )


async def list_admin_categories(
    db: AsyncSession,
    *,
    tenant_id: str,
    kind: TransactionKind | None = None,
    include_inactive: bool = True,
) -> list[CategoryResponse]:
    repo = FinanceRepository(db)
    categories = await repo.list_categories(
        tenant_id=tenant_id,
        kind=kind,
        include_inactive=include_inactive,
    )
    return [_map_category(c) for c in categories]


async def create_category(
    db: AsyncSession,
    *,
    tenant_id: str,
    admin: User,
    payload: CreateCategoryRequest,
) -> CategoryResponse:
    kind = TransactionKind(payload.kind)
    name = payload.name.strip()
    existing = await db.execute(
        select(Category).where(
            Category.tenant_id == tenant_id,
            Category.kind == kind,
            Category.name == name,
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise DomainException(
            message=f"Já existe uma categoria '{name}' para {kind.value}.",
            code="CATEGORY_EXISTS",
            status_code=status.HTTP_409_CONFLICT,
        )

    subject_tithe = (
        payload.subject_to_tithe_of_tithes if kind == TransactionKind.INCOME else False
    )
    budget_limit = (
        payload.monthly_budget_limit
        if kind == TransactionKind.EXPENSE and payload.monthly_budget_limit
        else None
    )
    cat = Category(
        tenant_id=tenant_id,
        name=name,
        kind=kind,
        is_system=False,
        is_active=True,
        subject_to_tithe_of_tithes=subject_tithe,
        sort_order=payload.sort_order,
        monthly_budget_limit=budget_limit,
    )
    db.add(cat)
    await db.flush()
    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=admin.id,
        action="CATEGORY_CREATED",
        entity_type="Category",
        entity_id=cat.id,
        after_data={
            "name": cat.name,
            "kind": cat.kind.value,
            "subject_to_tithe_of_tithes": cat.subject_to_tithe_of_tithes,
            "sort_order": cat.sort_order,
        },
    )
    await db.commit()
    return _map_category(cat)


async def update_category(
    db: AsyncSession,
    *,
    tenant_id: str,
    category_id: str,
    admin: User,
    payload: UpdateCategoryRequest,
) -> CategoryResponse:
    repo = FinanceRepository(db)
    cat = await repo.get_category_by_id_any_status(tenant_id, category_id)
    if cat is None:
        raise DomainException(
            message="Categoria não encontrada nesta igreja.",
            code="CATEGORY_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    before_data = {
        "name": cat.name,
        "subject_to_tithe_of_tithes": cat.subject_to_tithe_of_tithes,
        "sort_order": cat.sort_order,
        "is_active": cat.is_active,
    }

    if payload.name is not None:
        new_name = payload.name.strip()
        if new_name != cat.name:
            dup = await db.execute(
                select(Category).where(
                    Category.tenant_id == tenant_id,
                    Category.kind == cat.kind,
                    Category.name == new_name,
                    Category.id != cat.id,
                )
            )
            if dup.scalar_one_or_none() is not None:
                raise DomainException(
                    message=f"Já existe outra categoria chamada '{new_name}'.",
                    code="CATEGORY_EXISTS",
                    status_code=status.HTTP_409_CONFLICT,
                )
            cat.name = new_name

    if payload.subject_to_tithe_of_tithes is not None and cat.kind == TransactionKind.INCOME:
        cat.subject_to_tithe_of_tithes = payload.subject_to_tithe_of_tithes
    if payload.sort_order is not None:
        cat.sort_order = payload.sort_order
    if payload.is_active is not None:
        cat.is_active = payload.is_active
    if "monthly_budget_limit" in payload.model_fields_set and cat.kind == TransactionKind.EXPENSE:
        cat.monthly_budget_limit = (
            payload.monthly_budget_limit
            if payload.monthly_budget_limit and payload.monthly_budget_limit > Decimal(0)
            else None
        )

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=admin.id,
        action="CATEGORY_UPDATED",
        entity_type="Category",
        entity_id=cat.id,
        before_data=before_data,
        after_data={
            "name": cat.name,
            "subject_to_tithe_of_tithes": cat.subject_to_tithe_of_tithes,
            "sort_order": cat.sort_order,
            "is_active": cat.is_active,
        },
    )
    await db.commit()
    return _map_category(cat)


async def list_church_members(
    db: AsyncSession,
    *,
    tenant_id: str,
    search: str | None = None,
    limit: int = 50,
) -> list[ChurchMemberItemResponse]:
    repo = FinanceRepository(db)
    rows = await repo.list_church_members(tenant_id, search=search, limit=limit)
    return [
        ChurchMemberItemResponse(
            user_id=u.id,
            full_name=u.full_name,
            email=u.email,
            phone=u.phone,
            congregation=m.congregation,
            role=m.role.value,
        )
        for u, m in rows
    ]


async def get_member_report(
    db: AsyncSession,
    *,
    tenant_id: str,
    member_user_id: str,
    year: int,
) -> MemberReportResponse:
    repo = FinanceRepository(db)
    found = await repo.get_member_with_membership_in_tenant(tenant_id, member_user_id)
    if found is None:
        raise DomainException(
            message="Membro não encontrado nesta igreja.",
            code="MEMBER_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    member_user, membership = found

    evolution = await get_my_evolution(
        db=db,
        tenant_id=tenant_id,
        user=member_user,
        year=year,
    )
    contributions = await list_my_contributions(
        db=db,
        tenant_id=tenant_id,
        user=member_user,
        year=year,
    )
    return MemberReportResponse(
        member=ChurchMemberItemResponse(
            user_id=member_user.id,
            full_name=member_user.full_name,
            email=member_user.email,
            phone=member_user.phone,
            congregation=membership.congregation,
            role=membership.role.value,
        ),
        evolution=evolution,
        contributions=contributions,
    )


async def list_admin_transactions(
    db: AsyncSession,
    *,
    tenant_id: str,
    kind: TransactionKind,
    year: int | None = None,
    month: int | None = None,
    category_id: str | None = None,
    member_user_id: str | None = None,
    status_filter: TransactionStatus | None = None,
    search: str | None = None,
    congregation: str | None = None,
) -> list[AdminTransactionResponse]:
    repo = FinanceRepository(db)
    rows = await repo.list_church_transactions(
        tenant_id=tenant_id,
        kind=kind,
        year=year,
        month=month,
        category_id=category_id,
        member_user_id=member_user_id,
        status_filter=status_filter,
        search=search,
        congregation=congregation,
    )
    return [_map_admin_tx(tx, cat_name, m_name, m_email) for tx, cat_name, m_name, m_email in rows]


async def create_admin_inflow(
    db: AsyncSession,
    *,
    tenant_id: str,
    admin: User,
    category_id: str,
    amount: Decimal,
    competence_date: date,
    payment_method: PaymentMethod,
    member_user_id: str | None = None,
    description: str | None = None,
    congregation: str | None = None,
    attachment_type: AttachmentType = AttachmentType.RECEIPT,
    receipt: UploadFile | None = None,
) -> AdminTransactionResponse:
    """Admin registers a confirmed inflow (linked to a specific member or anonymous)."""
    repo = FinanceRepository(db)
    await _ensure_period_not_closed(repo, tenant_id, competence_date)

    if amount <= Decimal(0):
        raise DomainException(
            message="O valor da entrada deve ser maior que zero.",
            code="INVALID_AMOUNT",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    category = await repo.get_category(tenant_id, category_id)
    if category is None or category.kind != TransactionKind.INCOME:
        raise DomainException(
            message="Categoria de entrada inválida para esta igreja.",
            code="INVALID_CATEGORY",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    member: User | None = None
    resolved_congregation = congregation.strip() if congregation and congregation.strip() else None
    if member_user_id:
        found_member = await repo.get_member_with_membership_in_tenant(tenant_id, member_user_id)
        if found_member is None:
            raise DomainException(
                message="Membro informado não pertence a esta igreja.",
                code="MEMBER_NOT_FOUND",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        member = found_member[0]
        if resolved_congregation is None and found_member[1].congregation:
            resolved_congregation = found_member[1].congregation.strip() or None

    now = datetime.now(UTC)
    tx = Transaction(
        tenant_id=tenant_id,
        kind=TransactionKind.INCOME,
        category_id=category.id,
        member_user_id=member.id if member else None,
        created_by_user_id=admin.id,
        reviewed_by_user_id=admin.id,
        amount=amount,
        competence_date=competence_date,
        payment_method=payment_method,
        status=TransactionStatus.CONFIRMED,
        description=description.strip() if description else None,
        congregation=resolved_congregation,
        reviewed_at=now,
    )
    db.add(tx)
    await db.flush()

    attachments: list[Attachment] = []
    if receipt is not None and receipt.filename:
        file_bytes = await receipt.read()
        ext = validate_receipt_file(receipt.content_type, len(file_bytes), receipt.filename)
        storage_key = build_receipt_storage_key(tenant_id, competence_date, ext)
        stored = await _get_storage().upload(
            key=storage_key,
            data=file_bytes,
            content_type=receipt.content_type or "application/octet-stream",
        )
        att = Attachment(
            tenant_id=tenant_id,
            transaction_id=tx.id,
            storage_key=stored.key,
            original_filename=receipt.filename,
            content_type=stored.content_type,
            size_bytes=stored.size_bytes,
            attachment_type=attachment_type,
        )
        db.add(att)
        await db.flush()
        attachments.append(att)

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=admin.id,
        action="ADMIN_INFLOW_CREATED",
        entity_type="Transaction",
        entity_id=tx.id,
        after_data={
            "category": category.name,
            "amount": str(amount),
            "member_user_id": member.id if member else None,
            "competence_date": competence_date.isoformat(),
        },
    )
    await db.commit()
    return _map_admin_tx(
        tx,
        category.name,
        member.full_name if member else None,
        member.email if member else None,
        attachments=attachments,
    )


async def review_inflow(
    db: AsyncSession,
    *,
    tenant_id: str,
    transaction_id: str,
    admin: User,
    payload: ReviewContributionRequest,
) -> AdminTransactionResponse:
    repo = FinanceRepository(db)
    found = await repo.get_transaction_for_tenant(tenant_id, transaction_id)
    if found is None or found[0].kind != TransactionKind.INCOME:
        raise DomainException(
            message="Lançamento de entrada não encontrado nesta igreja.",
            code="TRANSACTION_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    tx, cat_name, member_name, member_email = found
    await _ensure_period_not_closed(repo, tenant_id, tx.competence_date)

    if tx.status != TransactionStatus.PENDING:
        raise DomainException(
            message="Este lançamento já foi conferido anteriormente.",
            code="TRANSACTION_ALREADY_REVIEWED",
            status_code=status.HTTP_409_CONFLICT,
        )

    if payload.decision == "REJECTED" and not (
        payload.rejection_reason and payload.rejection_reason.strip()
    ):
        raise DomainException(
            message="Informe o motivo ao rejeitar um lançamento de membro.",
            code="REJECTION_REASON_REQUIRED",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    prev_status = tx.status.value
    tx.status = TransactionStatus(payload.decision)
    tx.reviewed_by_user_id = admin.id
    tx.reviewed_at = datetime.now(UTC)
    tx.rejection_reason = (
        payload.rejection_reason.strip() if payload.rejection_reason else None
    )

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=admin.id,
        action=f"INFLOW_{tx.status.value}",
        entity_type="Transaction",
        entity_id=tx.id,
        before_data={"status": prev_status},
        after_data={"status": tx.status.value, "rejection_reason": tx.rejection_reason},
    )
    if tx.member_user_id:
        is_confirmed = tx.status == TransactionStatus.CONFIRMED
        await notify_user(
            db,
            tenant_id=tenant_id,
            recipient_user_id=tx.member_user_id,
            kind="INFLOW_CONFIRMED" if is_confirmed else "INFLOW_REJECTED",
            title="Lançamento confirmado" if is_confirmed else "Lançamento rejeitado",
            body=(
                f"Seu lançamento de {cat_name} (R$ {tx.amount:.2f}) foi confirmado pela tesouraria."
                if is_confirmed
                else f"Seu lançamento de {cat_name} (R$ {tx.amount:.2f}) foi rejeitado: "
                f"{tx.rejection_reason}"
            ),
            link_path="/membro",
        )
    await db.commit()
    return _map_admin_tx(tx, cat_name, member_name, member_email)


async def batch_approve_inflows(
    db: AsyncSession,
    *,
    tenant_id: str,
    admin: User,
    payload: BatchApproveInflowsRequest,
) -> BatchApproveInflowsResponse:
    repo = FinanceRepository(db)
    candidates = await repo.list_pending_inflows_for_batch(
        tenant_id,
        transaction_ids=payload.transaction_ids if payload.mode == "SELECTED" else None,
        year=payload.year,
        month=payload.month,
        search=payload.search,
    )

    if not candidates:
        return BatchApproveInflowsResponse(
            confirmed_count=0,
            confirmed_total=Decimal("0.00"),
            skipped_closed_period_count=0,
        )

    closings_res = await db.execute(
        select(MonthlyClosing.year, MonthlyClosing.month).where(
            MonthlyClosing.tenant_id == tenant_id
        )
    )
    closed_periods = {(int(r[0]), int(r[1])) for r in closings_res.all()}

    now = datetime.now(UTC)
    confirmed_ids: list[str] = []
    confirmed_member_txs: list[tuple[str, Decimal]] = []
    confirmed_total = Decimal("0.00")
    skipped_closed = 0

    for tx in candidates:
        period = (tx.competence_date.year, tx.competence_date.month)
        if period in closed_periods:
            skipped_closed += 1
            continue
        tx.status = TransactionStatus.CONFIRMED
        tx.reviewed_by_user_id = admin.id
        tx.reviewed_at = now
        tx.rejection_reason = None
        confirmed_ids.append(tx.id)
        if tx.member_user_id:
            confirmed_member_txs.append((tx.member_user_id, Decimal(tx.amount)))
        confirmed_total += Decimal(tx.amount)

    confirmed_total = confirmed_total.quantize(Decimal("0.01"))

    if confirmed_ids:
        await record_audit_log(
            db,
            tenant_id=tenant_id,
            actor_user_id=admin.id,
            action="INFLOWS_BATCH_CONFIRMED",
            entity_type="TransactionBatch",
            entity_id=tenant_id,
            after_data={
                "confirmed_count": len(confirmed_ids),
                "confirmed_total": str(confirmed_total),
                "skipped_closed_period_count": skipped_closed,
                "transaction_ids": confirmed_ids,
            },
        )
        for member_uid, tx_amt in confirmed_member_txs:
            await notify_user(
                db,
                tenant_id=tenant_id,
                recipient_user_id=member_uid,
                kind="INFLOW_CONFIRMED",
                title="Lançamento confirmado",
                body=f"Sua contribuição de R$ {tx_amt:.2f} foi confirmada pela tesouraria.",
                link_path="/membro",
            )
        await db.commit()

    return BatchApproveInflowsResponse(
        confirmed_count=len(confirmed_ids),
        confirmed_total=confirmed_total,
        skipped_closed_period_count=skipped_closed,
    )


async def create_admin_outflow(
    db: AsyncSession,
    *,
    tenant_id: str,
    admin: User,
    category_id: str,
    amount: Decimal,
    competence_date: date,
    payment_method: PaymentMethod,
    description: str | None = None,
    congregation: str | None = None,
    invoice: UploadFile | None = None,
) -> AdminTransactionResponse:
    repo = FinanceRepository(db)
    await _ensure_period_not_closed(repo, tenant_id, competence_date)

    if amount <= Decimal(0):
        raise DomainException(
            message="O valor da saída deve ser maior que zero.",
            code="INVALID_AMOUNT",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    category = await repo.get_category(tenant_id, category_id)
    if category is None or category.kind != TransactionKind.EXPENSE:
        raise DomainException(
            message="Categoria de saída inválida para esta igreja.",
            code="INVALID_CATEGORY",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    now = datetime.now(UTC)
    tx = Transaction(
        tenant_id=tenant_id,
        kind=TransactionKind.EXPENSE,
        category_id=category.id,
        member_user_id=None,
        created_by_user_id=admin.id,
        reviewed_by_user_id=admin.id,
        amount=amount,
        competence_date=competence_date,
        payment_method=payment_method,
        status=TransactionStatus.CONFIRMED,
        description=description.strip() if description else None,
        congregation=congregation.strip() if congregation and congregation.strip() else None,
        reviewed_at=now,
    )
    db.add(tx)
    await db.flush()

    attachments: list[Attachment] = []
    if invoice is not None and invoice.filename:
        file_bytes = await invoice.read()
        ext = validate_receipt_file(invoice.content_type, len(file_bytes), invoice.filename)
        storage_key = build_receipt_storage_key(tenant_id, competence_date, ext)
        stored = await _get_storage().upload(
            key=storage_key,
            data=file_bytes,
            content_type=invoice.content_type or "application/octet-stream",
        )
        att = Attachment(
            tenant_id=tenant_id,
            transaction_id=tx.id,
            storage_key=stored.key,
            original_filename=invoice.filename,
            content_type=stored.content_type,
            size_bytes=stored.size_bytes,
            attachment_type=AttachmentType.INVOICE,
        )
        db.add(att)
        await db.flush()
        attachments.append(att)

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=admin.id,
        action="ADMIN_OUTFLOW_CREATED",
        entity_type="Transaction",
        entity_id=tx.id,
        after_data={
            "category": category.name,
            "amount": str(amount),
            "competence_date": competence_date.isoformat(),
            "description": tx.description,
        },
    )
    await db.commit()
    return _map_admin_tx(tx, category.name, None, None, attachments=attachments)


async def get_balance_sheet(
    db: AsyncSession,
    *,
    tenant_id: str,
    year: int,
    month: int,
    congregation: str | None = None,
) -> BalanceSheetResponse:
    repo = FinanceRepository(db)
    tenant_res = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = tenant_res.scalar_one()

    selected_congregation = (
        congregation.strip() if congregation and congregation.strip() else None
    )
    closing = await repo.get_monthly_closing(tenant_id, year, month)
    period_rows = await repo.get_church_period_rows(
        tenant_id,
        year,
        month,
        congregation=selected_congregation,
    )

    income_cats: dict[str, Decimal] = {}
    expense_cats: dict[str, Decimal] = {}
    total_income = Decimal("0.00")
    total_expense = Decimal("0.00")
    pending_income_total = Decimal("0.00")
    pending_income_count = 0
    tithe_base_live = Decimal("0.00")
    tithe_transferred = Decimal("0.00")

    for kind, tx_status, cat_name, amount, subject_tithe in period_rows:
        if kind == TransactionKind.INCOME:
            if tx_status == TransactionStatus.CONFIRMED:
                total_income += amount
                income_cats[cat_name] = income_cats.get(cat_name, Decimal("0.00")) + amount
                if subject_tithe:
                    tithe_base_live += amount
            elif tx_status == TransactionStatus.PENDING:
                pending_income_total += amount
                pending_income_count += 1
        elif kind == TransactionKind.EXPENSE and tx_status == TransactionStatus.CONFIRMED:
            total_expense += amount
            expense_cats[cat_name] = expense_cats.get(cat_name, Decimal("0.00")) + amount
            if _is_tithe_transfer_category(cat_name):
                tithe_transferred += amount

    if closing is not None and selected_congregation is None:
        opening_balance = Decimal(closing.opening_balance).quantize(Decimal("0.01"))
        total_income = Decimal(closing.total_income).quantize(Decimal("0.01"))
        total_expense = Decimal(closing.total_expense).quantize(Decimal("0.01"))
        closing_balance = Decimal(closing.closing_balance).quantize(Decimal("0.01"))
        tithe_rate = Decimal(closing.tithe_of_tithes_rate_snapshot).quantize(Decimal("0.01"))
        tithe_base = Decimal(closing.tithe_of_tithes_base).quantize(Decimal("0.01"))
        tithe_amount = Decimal(closing.tithe_of_tithes_amount).quantize(Decimal("0.01"))
        tithe_enabled = tenant.tithe_of_tithes_enabled or tithe_amount > Decimal("0.00")
    else:
        opening_balance = await repo.get_confirmed_balance_before(
            tenant_id=tenant_id,
            before_date=date(year, month, 1),
            congregation=selected_congregation,
        )
        closing_balance = (opening_balance + total_income - total_expense).quantize(Decimal("0.01"))
        tithe_rate = Decimal(tenant.tithe_of_tithes_rate).quantize(Decimal("0.01"))
        tithe_base = tithe_base_live.quantize(Decimal("0.01"))
        tithe_enabled = tenant.tithe_of_tithes_enabled
        tithe_amount = (
            (tithe_base * tithe_rate / Decimal(100)).quantize(Decimal("0.01"))
            if tithe_enabled
            else Decimal("0.00")
        )

    tithe_transferred = tithe_transferred.quantize(Decimal("0.01"))
    tithe_remaining = max(Decimal("0.00"), (tithe_amount - tithe_transferred).quantize(Decimal("0.01")))

    return BalanceSheetResponse(
        year=year,
        month=month,
        congregation=selected_congregation,
        opening_balance=opening_balance,
        total_income=total_income.quantize(Decimal("0.01")),
        total_expense=total_expense.quantize(Decimal("0.01")),
        closing_balance=closing_balance,
        pending_income_total=pending_income_total.quantize(Decimal("0.01")),
        pending_income_count=pending_income_count,
        is_closed=closing is not None,
        closed_at=closing.closed_at if closing else None,
        closing_notes=closing.notes if closing else None,
        tithe_of_tithes=TitheOfTithesSummary(
            enabled=tithe_enabled,
            rate=tithe_rate,
            base_amount=tithe_base,
            calculated_amount=tithe_amount,
            transferred_amount=tithe_transferred,
            remaining_amount=tithe_remaining,
        ),
        income_by_category=[
            BalanceSheetCategoryLine(category_name=k, total=v.quantize(Decimal("0.01")))
            for k, v in sorted(income_cats.items(), key=lambda x: x[1], reverse=True)
        ],
        expense_by_category=[
            BalanceSheetCategoryLine(category_name=k, total=v.quantize(Decimal("0.01")))
            for k, v in sorted(expense_cats.items(), key=lambda x: x[1], reverse=True)
        ],
    )


async def close_month(
    db: AsyncSession,
    *,
    tenant_id: str,
    admin: User,
    payload: CloseMonthRequest,
) -> BalanceSheetResponse:
    repo = FinanceRepository(db)
    existing = await repo.get_monthly_closing(tenant_id, payload.year, payload.month)
    if existing is not None:
        raise DomainException(
            message=f"O balancete de {payload.month:02d}/{payload.year} já foi fechado.",
            code="PERIOD_ALREADY_CLOSED",
            status_code=status.HTTP_409_CONFLICT,
        )

    sheet = await get_balance_sheet(
        db,
        tenant_id=tenant_id,
        year=payload.year,
        month=payload.month,
    )
    if sheet.pending_income_count > 0:
        raise DomainException(
            message=(
                f"Existem {sheet.pending_income_count} lançamento(s) pendente(s) de conferência "
                f"em {payload.month:02d}/{payload.year}."
            ),
            code="PENDING_INFLOWS_EXIST",
            status_code=status.HTTP_409_CONFLICT,
            hint="Confirme ou rejeite os lançamentos pendentes antes de fechar o balancete.",
        )

    closing = MonthlyClosing(
        tenant_id=tenant_id,
        year=payload.year,
        month=payload.month,
        opening_balance=sheet.opening_balance,
        total_income=sheet.total_income,
        total_expense=sheet.total_expense,
        closing_balance=sheet.closing_balance,
        tithe_of_tithes_rate_snapshot=sheet.tithe_of_tithes.rate,
        tithe_of_tithes_base=sheet.tithe_of_tithes.base_amount,
        tithe_of_tithes_amount=sheet.tithe_of_tithes.calculated_amount,
        closed_by_user_id=admin.id,
        closed_at=datetime.now(UTC),
        notes=payload.notes.strip() if payload.notes else None,
    )
    db.add(closing)
    await db.flush()
    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=admin.id,
        action="MONTHLY_BALANCE_CLOSED",
        entity_type="MonthlyClosing",
        entity_id=closing.id,
        after_data={
            "year": closing.year,
            "month": closing.month,
            "closing_balance": str(closing.closing_balance),
            "tithe_of_tithes_amount": str(closing.tithe_of_tithes_amount),
        },
    )
    await db.commit()
    return await get_balance_sheet(db, tenant_id=tenant_id, year=payload.year, month=payload.month)


async def create_tithe_transfer_outflow(
    db: AsyncSession,
    *,
    tenant_id: str,
    admin: User,
    payload: CreateTitheTransferRequest,
) -> AdminTransactionResponse:
    """Record the Dízimo dos Dízimos transfer as an official expense for the month."""
    repo = FinanceRepository(db)
    sheet = await get_balance_sheet(
        db,
        tenant_id=tenant_id,
        year=payload.year,
        month=payload.month,
    )
    if sheet.is_closed:
        raise DomainException(
            message=f"O balancete de {payload.month:02d}/{payload.year} já está fechado.",
            code="PERIOD_CLOSED",
            status_code=status.HTTP_409_CONFLICT,
        )

    transfer_amount = (
        payload.amount.quantize(Decimal("0.01"))
        if payload.amount is not None
        else sheet.tithe_of_tithes.remaining_amount
    )
    if transfer_amount <= Decimal(0):
        raise DomainException(
            message="Não há saldo remanescente de Dízimo dos Dízimos para repassar neste mês.",
            code="NO_TITHE_TRANSFER_REMAINING",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    # Locate or create the 'Dízimo dos Dízimos' expense category
    expense_cats = await repo.list_categories(
        tenant_id=tenant_id,
        kind=TransactionKind.EXPENSE,
        include_inactive=True,
    )
    tithe_cat = next((c for c in expense_cats if _is_tithe_transfer_category(c.name)), None)
    if tithe_cat is None:
        tithe_cat = Category(
            tenant_id=tenant_id,
            name="Dízimo dos Dízimos",
            kind=TransactionKind.EXPENSE,
            is_system=True,
            is_active=True,
            sort_order=1,
        )
        db.add(tithe_cat)
        await db.flush()
    elif not tithe_cat.is_active:
        tithe_cat.is_active = True
        await db.flush()

    last_day = date(payload.year, payload.month, 28)
    competence_date = min(date.today(), last_day) if (
        date.today().year == payload.year and date.today().month == payload.month
    ) else last_day

    desc = (
        payload.description.strip()
        if payload.description
        else f"Repasse Dízimo dos Dízimos ({payload.month:02d}/{payload.year} - {sheet.tithe_of_tithes.rate}%)"
    )

    return await create_admin_outflow(
        db=db,
        tenant_id=tenant_id,
        admin=admin,
        category_id=tithe_cat.id,
        amount=transfer_amount,
        competence_date=competence_date,
        payment_method=PaymentMethod(payload.payment_method),
        description=desc,
        invoice=None,
    )


async def export_balance_sheet_csv(
    db: AsyncSession,
    *,
    tenant_id: str,
    church_name: str,
    year: int,
    month: int,
) -> bytes:
    sheet = await get_balance_sheet(db, tenant_id=tenant_id, year=year, month=month)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow([f"Balancete Mensal - {church_name}", f"{month:02d}/{year}"])
    writer.writerow([])
    writer.writerow(["Resumo", "Valor (BRL)"])
    writer.writerow(["Saldo Anterior", f"{sheet.opening_balance:.2f}"])
    writer.writerow(["Total de Entradas (Confirmadas)", f"{sheet.total_income:.2f}"])
    writer.writerow(["Total de Saídas", f"{sheet.total_expense:.2f}"])
    writer.writerow(["Saldo Final", f"{sheet.closing_balance:.2f}"])
    if sheet.tithe_of_tithes.enabled:
        writer.writerow([])
        writer.writerow(["Dízimo dos Dízimos", "Valor (BRL)"])
        writer.writerow(["Base de Cálculo", f"{sheet.tithe_of_tithes.base_amount:.2f}"])
        writer.writerow([f"Apurado ({sheet.tithe_of_tithes.rate:.2f}%)", f"{sheet.tithe_of_tithes.calculated_amount:.2f}"])
        writer.writerow(["Já Repassado", f"{sheet.tithe_of_tithes.transferred_amount:.2f}"])
        writer.writerow(["Saldo a Repassar", f"{sheet.tithe_of_tithes.remaining_amount:.2f}"])
    writer.writerow([])
    writer.writerow(["Entradas por Categoria", "Valor (BRL)"])
    for line in sheet.income_by_category:
        writer.writerow([line.category_name, f"{line.total:.2f}"])
    writer.writerow([])
    writer.writerow(["Saídas por Categoria", "Valor (BRL)"])
    for line in sheet.expense_by_category:
        writer.writerow([line.category_name, f"{line.total:.2f}"])
    return buf.getvalue().encode("utf-8-sig")


async def get_annual_balance_sheet(
    db: AsyncSession,
    *,
    tenant_id: str,
    year: int,
) -> AnnualBalanceSheetResponse:
    repo = FinanceRepository(db)
    tenant_res = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = tenant_res.scalar_one()

    opening_balance = await repo.get_confirmed_balance_before(
        tenant_id=tenant_id,
        before_date=date(year, 1, 1),
    )
    closings = await repo.list_monthly_closings_for_year(tenant_id, year)
    rows = await repo.get_church_year_detailed_rows(tenant_id, year)

    income_by_month = [Decimal("0.00")] * 12
    expense_by_month = [Decimal("0.00")] * 12
    tithe_base_by_month = [Decimal("0.00")] * 12
    income_cats: dict[str, Decimal] = {}
    expense_cats: dict[str, Decimal] = {}
    tithe_transferred_total = Decimal("0.00")

    for month_num, kind, tx_status, cat_name, amount, subject_tithe in rows:
        if tx_status != TransactionStatus.CONFIRMED:
            continue
        idx = month_num - 1
        if kind == TransactionKind.INCOME:
            income_by_month[idx] += amount
            income_cats[cat_name] = income_cats.get(cat_name, Decimal("0.00")) + amount
            if subject_tithe:
                tithe_base_by_month[idx] += amount
        elif kind == TransactionKind.EXPENSE:
            expense_by_month[idx] += amount
            expense_cats[cat_name] = expense_cats.get(cat_name, Decimal("0.00")) + amount
            if _is_tithe_transfer_category(cat_name):
                tithe_transferred_total += amount

    rate = Decimal(tenant.tithe_of_tithes_rate).quantize(Decimal("0.01"))
    monthly_breakdown: list[AnnualMonthSummary] = []
    total_income = Decimal("0.00")
    total_expense = Decimal("0.00")
    tithe_base_total = Decimal("0.00")
    tithe_calculated_total = Decimal("0.00")

    for m in range(1, 13):
        idx = m - 1
        closing = closings.get(m)
        if closing is not None:
            m_inc = Decimal(closing.total_income).quantize(Decimal("0.01"))
            m_exp = Decimal(closing.total_expense).quantize(Decimal("0.01"))
            m_tithe_base = Decimal(closing.tithe_of_tithes_base).quantize(Decimal("0.01"))
            m_tithe_amt = Decimal(closing.tithe_of_tithes_amount).quantize(Decimal("0.01"))
            is_closed = True
        else:
            m_inc = income_by_month[idx].quantize(Decimal("0.01"))
            m_exp = expense_by_month[idx].quantize(Decimal("0.01"))
            m_tithe_base = tithe_base_by_month[idx].quantize(Decimal("0.01"))
            m_tithe_amt = (
                (m_tithe_base * rate / Decimal(100)).quantize(Decimal("0.01"))
                if tenant.tithe_of_tithes_enabled
                else Decimal("0.00")
            )
            is_closed = False

        total_income += m_inc
        total_expense += m_exp
        tithe_base_total += m_tithe_base
        tithe_calculated_total += m_tithe_amt

        monthly_breakdown.append(
            AnnualMonthSummary(
                month=m,
                label=MONTH_LABELS_PT[idx],
                income_total=m_inc,
                expense_total=m_exp,
                net_balance=(m_inc - m_exp).quantize(Decimal("0.01")),
                tithe_of_tithes_base=m_tithe_base,
                tithe_of_tithes_amount=m_tithe_amt,
                is_closed=is_closed,
            )
        )

    tithe_transferred_total = tithe_transferred_total.quantize(Decimal("0.01"))
    tithe_remaining_total = max(
        Decimal("0.00"),
        (tithe_calculated_total - tithe_transferred_total).quantize(Decimal("0.01")),
    )
    closing_balance = (opening_balance + total_income - total_expense).quantize(Decimal("0.01"))

    return AnnualBalanceSheetResponse(
        year=year,
        opening_balance=opening_balance,
        total_income=total_income.quantize(Decimal("0.01")),
        total_expense=total_expense.quantize(Decimal("0.01")),
        closing_balance=closing_balance,
        tithe_of_tithes_enabled=tenant.tithe_of_tithes_enabled or tithe_calculated_total > Decimal("0.00"),
        tithe_of_tithes_base_total=tithe_base_total.quantize(Decimal("0.01")),
        tithe_of_tithes_calculated_total=tithe_calculated_total.quantize(Decimal("0.01")),
        tithe_of_tithes_transferred_total=tithe_transferred_total,
        tithe_of_tithes_remaining_total=tithe_remaining_total,
        closed_months_count=len(closings),
        monthly_breakdown=monthly_breakdown,
        income_by_category=[
            BalanceSheetCategoryLine(category_name=k, total=v.quantize(Decimal("0.01")))
            for k, v in sorted(income_cats.items(), key=lambda x: x[1], reverse=True)
        ],
        expense_by_category=[
            BalanceSheetCategoryLine(category_name=k, total=v.quantize(Decimal("0.01")))
            for k, v in sorted(expense_cats.items(), key=lambda x: x[1], reverse=True)
        ],
    )


async def export_annual_balance_sheet_csv(
    db: AsyncSession,
    *,
    tenant_id: str,
    church_name: str,
    year: int,
) -> bytes:
    annual = await get_annual_balance_sheet(db, tenant_id=tenant_id, year=year)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow([f"Balancete Anual - {church_name}", str(year)])
    writer.writerow([])
    writer.writerow(["Resumo Anual", "Valor (BRL)"])
    writer.writerow(["Saldo Inicial do Ano", f"{annual.opening_balance:.2f}"])
    writer.writerow(["Total de Entradas", f"{annual.total_income:.2f}"])
    writer.writerow(["Total de Saídas", f"{annual.total_expense:.2f}"])
    writer.writerow(["Saldo Final do Ano", f"{annual.closing_balance:.2f}"])
    if annual.tithe_of_tithes_enabled:
        writer.writerow(["Dízimo dos Dízimos - Base Total", f"{annual.tithe_of_tithes_base_total:.2f}"])
        writer.writerow(["Dízimo dos Dízimos - Apurado", f"{annual.tithe_of_tithes_calculated_total:.2f}"])
        writer.writerow(["Dízimo dos Dízimos - Repassado", f"{annual.tithe_of_tithes_transferred_total:.2f}"])
        writer.writerow(["Dízimo dos Dízimos - A Repassar", f"{annual.tithe_of_tithes_remaining_total:.2f}"])
    writer.writerow([])
    writer.writerow(["Mês", "Entradas", "Saídas", "Saldo Mês", "Base Dízimo dos Dízimos", "Dízimo dos Dízimos", "Status"])
    for m in annual.monthly_breakdown:
        writer.writerow([
            m.label,
            f"{m.income_total:.2f}",
            f"{m.expense_total:.2f}",
            f"{m.net_balance:.2f}",
            f"{m.tithe_of_tithes_base:.2f}",
            f"{m.tithe_of_tithes_amount:.2f}",
            "Fechado" if m.is_closed else "Aberto",
        ])
    writer.writerow([])
    writer.writerow(["Entradas por Categoria", "Valor (BRL)"])
    for line in annual.income_by_category:
        writer.writerow([line.category_name, f"{line.total:.2f}"])
    writer.writerow([])
    writer.writerow(["Saídas por Categoria", "Valor (BRL)"])
    for line in annual.expense_by_category:
        writer.writerow([line.category_name, f"{line.total:.2f}"])
    return buf.getvalue().encode("utf-8-sig")


async def get_church_evolution(
    db: AsyncSession,
    *,
    tenant_id: str,
    year: int,
) -> ChurchEvolutionResponse:
    repo = FinanceRepository(db)
    rows = await repo.get_church_year_rows(tenant_id, year)

    income_by_month = [Decimal("0.00")] * 12
    expense_by_month = [Decimal("0.00")] * 12
    total_income = Decimal("0.00")
    total_expense = Decimal("0.00")
    pending_count = 0
    pending_total = Decimal("0.00")

    for month_num, kind, tx_status, amount in rows:
        idx = month_num - 1
        if kind == TransactionKind.INCOME:
            if tx_status == TransactionStatus.CONFIRMED:
                income_by_month[idx] += amount
                total_income += amount
            elif tx_status == TransactionStatus.PENDING:
                pending_count += 1
                pending_total += amount
        elif kind == TransactionKind.EXPENSE and tx_status == TransactionStatus.CONFIRMED:
            expense_by_month[idx] += amount
            total_expense += amount

    series = [
        ChurchMonthlyEvolutionPoint(
            month=i + 1,
            label=MONTH_LABELS_PT[i],
            income_total=income_by_month[i],
            expense_total=expense_by_month[i],
            net_balance=income_by_month[i] - expense_by_month[i],
        )
        for i in range(12)
    ]

    return ChurchEvolutionResponse(
        year=year,
        total_income=total_income,
        total_expense=total_expense,
        net_balance=total_income - total_expense,
        pending_inflows_count=pending_count,
        pending_inflows_total=pending_total,
        monthly_series=series,
    )


async def reverse_transaction(
    db: AsyncSession,
    *,
    tenant_id: str,
    transaction_id: str,
    admin: User,
    payload: ReverseTransactionRequest,
) -> AdminTransactionResponse:
    """Audited reversal of a confirmed transaction (never deletes financial history)."""
    repo = FinanceRepository(db)
    found = await repo.get_transaction_for_tenant(tenant_id, transaction_id)
    if found is None:
        raise DomainException(
            message="Lançamento não encontrado nesta igreja.",
            code="TRANSACTION_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    tx, cat_name, member_name, member_email = found
    await _ensure_period_not_closed(repo, tenant_id, tx.competence_date)

    if tx.status != TransactionStatus.CONFIRMED:
        raise DomainException(
            message="Apenas lançamentos confirmados podem ser estornados.",
            code="ONLY_CONFIRMED_REVERSIBLE",
            status_code=status.HTTP_409_CONFLICT,
            hint="Lançamentos pendentes podem ser rejeitados diretamente na conferência.",
        )

    prev_status = tx.status.value
    reason = payload.reason.strip()
    tx.status = TransactionStatus.REVERSED
    tx.rejection_reason = f"Estorno: {reason}"
    tx.reviewed_by_user_id = admin.id
    tx.reviewed_at = datetime.now(UTC)

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=admin.id,
        action="TRANSACTION_REVERSED",
        entity_type="Transaction",
        entity_id=tx.id,
        before_data={"status": prev_status, "amount": str(tx.amount)},
        after_data={"status": tx.status.value, "reason": reason},
    )
    if tx.member_user_id:
        await notify_user(
            db,
            tenant_id=tenant_id,
            recipient_user_id=tx.member_user_id,
            kind="TRANSACTION_REVERSED",
            title="Lançamento estornado",
            body=(
                f"O lançamento de {cat_name} (R$ {tx.amount:.2f}) foi estornado "
                f"pela tesouraria: {reason}"
            ),
            link_path="/membro",
        )
    await db.commit()
    return _map_admin_tx(tx, cat_name, member_name, member_email)


async def update_church_member(
    db: AsyncSession,
    *,
    tenant_id: str,
    member_user_id: str,
    admin: User,
    payload: UpdateChurchMemberRequest,
) -> ChurchMemberItemResponse:
    repo = FinanceRepository(db)
    found = await repo.get_member_with_membership_in_tenant(tenant_id, member_user_id)
    if found is None:
        raise DomainException(
            message="Membro não encontrado nesta igreja.",
            code="MEMBER_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    member_user, membership = found
    before_data = {
        "phone": member_user.phone,
        "congregation": membership.congregation,
        "role": membership.role.value,
    }

    if "phone" in payload.model_fields_set:
        if payload.phone and payload.phone.strip():
            normalized = normalize_phone_e164(payload.phone)
            if not normalized:
                raise DomainException(
                    message="Telefone WhatsApp inválido.",
                    code="INVALID_PHONE",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            member_user.phone = normalized
        else:
            member_user.phone = None

    if "congregation" in payload.model_fields_set:
        membership.congregation = (
            payload.congregation.strip()
            if payload.congregation and payload.congregation.strip()
            else None
        )

    if payload.role is not None:
        target_role = TenantRole(payload.role)
        if membership.role == TenantRole.CHURCH_ADMIN and target_role == TenantRole.MEMBER:
            admin_count = await repo.count_active_admins(tenant_id)
            if admin_count <= 1:
                raise DomainException(
                    message="Não é possível rebaixar o único administrador ativo da igreja.",
                    code="LAST_ADMIN_CANNOT_DEMOTE",
                    status_code=status.HTTP_400_BAD_REQUEST,
                    hint="Promova outro membro para ADM antes de alterar esta permissão.",
                )
        membership.role = target_role

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=admin.id,
        action="MEMBER_UPDATED",
        entity_type="TenantMembership",
        entity_id=membership.id,
        before_data=before_data,
        after_data={
            "phone": member_user.phone,
            "congregation": membership.congregation,
            "role": membership.role.value,
        },
    )
    await db.commit()
    return ChurchMemberItemResponse(
        user_id=member_user.id,
        full_name=member_user.full_name,
        email=member_user.email,
        phone=member_user.phone,
        congregation=membership.congregation,
        role=membership.role.value,
    )


async def get_admin_member_annual_receipt(
    db: AsyncSession,
    *,
    tenant: Tenant,
    member_user_id: str,
    year: int,
) -> AnnualReceiptResponse:
    repo = FinanceRepository(db)
    found = await repo.get_member_with_membership_in_tenant(tenant.id, member_user_id)
    if found is None:
        raise DomainException(
            message="Membro não encontrado nesta igreja.",
            code="MEMBER_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return await get_member_annual_receipt(
        db=db,
        tenant=tenant,
        member_user=found[0],
        membership=found[1],
        year=year,
    )


async def list_congregations(db: AsyncSession, *, tenant_id: str) -> list[str]:
    repo = FinanceRepository(db)
    return await repo.list_distinct_congregations(tenant_id)
