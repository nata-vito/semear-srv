import csv
import io
from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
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
    AttachmentResponse,
    BalanceSheetCategoryLine,
    BalanceSheetResponse,
    CategoryResponse,
    ChurchEvolutionResponse,
    ChurchMemberItemResponse,
    ChurchMonthlyEvolutionPoint,
    CloseMonthRequest,
    CreateCategoryRequest,
    ReviewContributionRequest,
)
from app.modules.finance.service import MONTH_LABELS_PT
from app.modules.identity.models import User


def _get_storage() -> LocalStorageProvider:
    settings = get_settings()
    return LocalStorageProvider(base_dir=settings.LOCAL_STORAGE_PATH)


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

    cat = Category(
        tenant_id=tenant_id,
        name=name,
        kind=kind,
        is_system=False,
        is_active=True,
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
        after_data={"name": cat.name, "kind": cat.kind.value},
    )
    await db.commit()
    return CategoryResponse(
        category_id=cat.id,
        name=cat.name,
        kind=cat.kind.value,
        is_system=cat.is_system,
    )


async def list_church_members(
    db: AsyncSession,
    *,
    tenant_id: str,
) -> list[ChurchMemberItemResponse]:
    repo = FinanceRepository(db)
    rows = await repo.list_church_members(tenant_id)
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
    if member_user_id:
        member = await repo.get_member_in_tenant(tenant_id, member_user_id)
        if member is None:
            raise DomainException(
                message="Membro informado não pertence a esta igreja.",
                code="MEMBER_NOT_FOUND",
                status_code=status.HTTP_404_NOT_FOUND,
            )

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
    await db.commit()
    return _map_admin_tx(tx, cat_name, member_name, member_email)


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
) -> BalanceSheetResponse:
    repo = FinanceRepository(db)
    closing = await repo.get_monthly_closing(tenant_id, year, month)
    period_rows = await repo.get_church_period_rows(tenant_id, year, month)

    income_cats: dict[str, Decimal] = {}
    expense_cats: dict[str, Decimal] = {}
    total_income = Decimal("0.00")
    total_expense = Decimal("0.00")
    pending_income_total = Decimal("0.00")
    pending_income_count = 0

    for kind, tx_status, cat_name, amount in period_rows:
        if kind == TransactionKind.INCOME:
            if tx_status == TransactionStatus.CONFIRMED:
                total_income += amount
                income_cats[cat_name] = income_cats.get(cat_name, Decimal("0.00")) + amount
            elif tx_status == TransactionStatus.PENDING:
                pending_income_total += amount
                pending_income_count += 1
        elif kind == TransactionKind.EXPENSE and tx_status == TransactionStatus.CONFIRMED:
            total_expense += amount
            expense_cats[cat_name] = expense_cats.get(cat_name, Decimal("0.00")) + amount

    if closing is not None:
        opening_balance = Decimal(closing.opening_balance)
        total_income = Decimal(closing.total_income)
        total_expense = Decimal(closing.total_expense)
        closing_balance = Decimal(closing.closing_balance)
    else:
        opening_balance = await repo.get_confirmed_balance_before(
            tenant_id=tenant_id,
            before_date=date(year, month, 1),
        )
        closing_balance = opening_balance + total_income - total_expense

    return BalanceSheetResponse(
        year=year,
        month=month,
        opening_balance=opening_balance,
        total_income=total_income,
        total_expense=total_expense,
        closing_balance=closing_balance,
        pending_income_total=pending_income_total,
        pending_income_count=pending_income_count,
        is_closed=closing is not None,
        closed_at=closing.closed_at if closing else None,
        closing_notes=closing.notes if closing else None,
        income_by_category=[
            BalanceSheetCategoryLine(category_name=k, total=v)
            for k, v in sorted(income_cats.items(), key=lambda x: x[1], reverse=True)
        ],
        expense_by_category=[
            BalanceSheetCategoryLine(category_name=k, total=v)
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
        },
    )
    await db.commit()
    return await get_balance_sheet(db, tenant_id=tenant_id, year=payload.year, month=payload.month)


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
    writer.writerow([])
    writer.writerow(["Entradas por Categoria", "Valor (BRL)"])
    for line in sheet.income_by_category:
        writer.writerow([line.category_name, f"{line.total:.2f}"])
    writer.writerow([])
    writer.writerow(["Saídas por Categoria", "Valor (BRL)"])
    for line in sheet.expense_by_category:
        writer.writerow([line.category_name, f"{line.total:.2f}"])
    # UTF-8 with BOM so Excel on Windows opens accents cleanly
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
