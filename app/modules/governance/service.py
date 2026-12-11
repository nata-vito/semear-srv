import calendar
import re
import unicodedata
from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import UploadFile, status
from sqlalchemy import extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import DomainException
from app.modules.audit.service import record_audit_log
from app.modules.finance.admin_service import _ensure_period_not_closed, create_admin_outflow
from app.modules.finance.models import (
    Category,
    PaymentMethod,
    Transaction,
    TransactionKind,
    TransactionStatus,
)
from app.modules.finance.repository import FinanceRepository
from app.modules.governance.models import (
    BankStatementImport,
    BankStatementLine,
    ReconciliationStatus,
    RecurringBill,
)
from app.modules.governance.parsers import parse_bank_statement
from app.modules.governance.schemas import (
    BankStatementImportDetailResponse,
    BankStatementImportSummaryResponse,
    BankStatementLineResponse,
    CategoryBudgetItemResponse,
    CreateRecurringBillRequest,
    PayRecurringBillRequest,
    ReconcileLineRequest,
    RecurringBillResponse,
    UpdateRecurringBillRequest,
)
from app.modules.identity.models import User


def _normalize_tokens(text: str) -> set[str]:
    nfkd = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return {tok for tok in re.split(r"[^a-z0-9]+", plain) if len(tok) >= 3}


def _compute_bill_period_status(
    bill: RecurringBill,
    *,
    year: int,
    month: int,
    today: date,
) -> str:
    if bill.last_paid_year == year and bill.last_paid_month == month:
        return "PAID"
    last_day = calendar.monthrange(year, month)[1]
    due_date = date(year, month, min(bill.due_day, last_day))
    if due_date < today:
        return "OVERDUE"
    if (due_date - today).days <= 5:
        return "DUE_SOON"
    return "UPCOMING"


def _map_bill(
    bill: RecurringBill,
    category_name: str,
    *,
    year: int,
    month: int,
    today: date,
) -> RecurringBillResponse:
    return RecurringBillResponse(
        bill_id=bill.id,
        category_id=bill.category_id,
        category_name=category_name,
        title=bill.title,
        expected_amount=Decimal(bill.expected_amount).quantize(Decimal("0.01")),
        due_day=bill.due_day,
        congregation=bill.congregation,
        payment_method=bill.payment_method.value,
        notes=bill.notes,
        is_active=bill.is_active,
        last_paid_year=bill.last_paid_year,
        last_paid_month=bill.last_paid_month,
        last_transaction_id=bill.last_transaction_id,
        period_status=_compute_bill_period_status(bill, year=year, month=month, today=today),  # type: ignore[arg-type]
    )


async def list_recurring_bills(
    db: AsyncSession,
    *,
    tenant_id: str,
    year: int,
    month: int,
) -> list[RecurringBillResponse]:
    today = date.today()
    stmt = (
        select(RecurringBill, Category.name)
        .join(Category, Category.id == RecurringBill.category_id)
        .where(RecurringBill.tenant_id == tenant_id)
        .order_by(RecurringBill.is_active.desc(), RecurringBill.due_day.asc(), RecurringBill.title.asc())
    )
    res = await db.execute(stmt)
    return [
        _map_bill(bill, str(cat_name), year=year, month=month, today=today)
        for bill, cat_name in res.all()
    ]


async def create_recurring_bill(
    db: AsyncSession,
    *,
    tenant_id: str,
    admin: User,
    payload: CreateRecurringBillRequest,
) -> RecurringBillResponse:
    fin_repo = FinanceRepository(db)
    cat = await fin_repo.get_category(tenant_id, payload.category_id)
    if cat is None or cat.kind != TransactionKind.EXPENSE:
        raise DomainException(
            message="Categoria de saída inválida para conta recorrente.",
            code="INVALID_CATEGORY",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    bill = RecurringBill(
        tenant_id=tenant_id,
        category_id=cat.id,
        title=payload.title.strip(),
        expected_amount=payload.expected_amount.quantize(Decimal("0.01")),
        due_day=payload.due_day,
        congregation=payload.congregation.strip() if payload.congregation else None,
        payment_method=PaymentMethod(payload.payment_method),
        notes=payload.notes.strip() if payload.notes else None,
        is_active=True,
    )
    db.add(bill)
    await db.flush()
    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=admin.id,
        action="RECURRING_BILL_CREATED",
        entity_type="RecurringBill",
        entity_id=bill.id,
        after_data={"title": bill.title, "expected_amount": str(bill.expected_amount)},
    )
    await db.commit()
    today = date.today()
    return _map_bill(bill, cat.name, year=today.year, month=today.month, today=today)


async def update_recurring_bill(
    db: AsyncSession,
    *,
    tenant_id: str,
    bill_id: str,
    payload: UpdateRecurringBillRequest,
) -> RecurringBillResponse:
    res = await db.execute(
        select(RecurringBill, Category.name)
        .join(Category, Category.id == RecurringBill.category_id)
        .where(RecurringBill.tenant_id == tenant_id, RecurringBill.id == bill_id)
    )
    row = res.first()
    if row is None:
        raise DomainException(
            message="Conta recorrente não encontrada.",
            code="BILL_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    bill, cat_name = row
    if payload.title is not None:
        bill.title = payload.title.strip()
    if payload.expected_amount is not None:
        bill.expected_amount = payload.expected_amount.quantize(Decimal("0.01"))
    if payload.due_day is not None:
        bill.due_day = payload.due_day
    if "congregation" in payload.model_fields_set:
        bill.congregation = payload.congregation.strip() if payload.congregation else None
    if payload.notes is not None:
        bill.notes = payload.notes.strip() or None
    if payload.is_active is not None:
        bill.is_active = payload.is_active

    await db.commit()
    today = date.today()
    return _map_bill(bill, str(cat_name), year=today.year, month=today.month, today=today)


async def pay_recurring_bill(
    db: AsyncSession,
    *,
    tenant_id: str,
    bill_id: str,
    admin: User,
    payload: PayRecurringBillRequest,
) -> RecurringBillResponse:
    res = await db.execute(
        select(RecurringBill, Category.name)
        .join(Category, Category.id == RecurringBill.category_id)
        .where(RecurringBill.tenant_id == tenant_id, RecurringBill.id == bill_id)
    )
    row = res.first()
    if row is None:
        raise DomainException(
            message="Conta recorrente não encontrada.",
            code="BILL_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    bill, cat_name = row
    cat_name_str = str(cat_name)
    category_id = bill.category_id
    amount = (payload.amount or Decimal(bill.expected_amount)).quantize(Decimal("0.01"))
    last_day = calendar.monthrange(payload.year, payload.month)[1]
    comp_date = payload.competence_date or date(
        payload.year,
        payload.month,
        min(bill.due_day, last_day),
    )
    pay_method = bill.payment_method
    congregation = bill.congregation
    title = bill.title

    tx = await create_admin_outflow(
        db=db,
        tenant_id=tenant_id,
        admin=admin,
        category_id=category_id,
        amount=amount,
        competence_date=comp_date,
        payment_method=pay_method,
        description=f"Conta recorrente: {title} ({payload.month:02d}/{payload.year})",
        congregation=congregation,
        invoice=None,
    )

    # Reload bill after inner commit in create_admin_outflow
    b_res = await db.execute(select(RecurringBill).where(RecurringBill.id == bill_id))
    fresh_bill = b_res.scalar_one()
    fresh_bill.last_paid_year = payload.year
    fresh_bill.last_paid_month = payload.month
    fresh_bill.last_transaction_id = tx.transaction_id
    await db.commit()

    return _map_bill(
        fresh_bill,
        cat_name_str,
        year=payload.year,
        month=payload.month,
        today=date.today(),
    )


async def get_expense_budgets(
    db: AsyncSession,
    *,
    tenant_id: str,
    year: int,
    month: int,
) -> list[CategoryBudgetItemResponse]:
    fin_repo = FinanceRepository(db)
    expense_cats = await fin_repo.list_categories(
        tenant_id=tenant_id,
        kind=TransactionKind.EXPENSE,
        include_inactive=False,
    )

    spent_stmt = (
        select(Transaction.category_id, func.coalesce(func.sum(Transaction.amount), 0))
        .where(
            Transaction.tenant_id == tenant_id,
            Transaction.kind == TransactionKind.EXPENSE,
            Transaction.status == TransactionStatus.CONFIRMED,
            extract("year", Transaction.competence_date) == year,
            extract("month", Transaction.competence_date) == month,
        )
        .group_by(Transaction.category_id)
    )
    spent_res = await db.execute(spent_stmt)
    spent_by_cat = {
        row[0]: Decimal(row[1]).quantize(Decimal("0.01"))
        for row in spent_res.all()
    }

    items: list[CategoryBudgetItemResponse] = []
    for cat in expense_cats:
        spent = spent_by_cat.get(cat.id, Decimal("0.00"))
        limit = (
            Decimal(cat.monthly_budget_limit).quantize(Decimal("0.01"))
            if cat.monthly_budget_limit is not None
            else None
        )
        if limit is None or limit <= Decimal("0.00"):
            items.append(
                CategoryBudgetItemResponse(
                    category_id=cat.id,
                    category_name=cat.name,
                    monthly_budget_limit=None,
                    spent_amount=spent,
                    remaining_amount=None,
                    usage_percent=Decimal("0.00"),
                    alert_level="UNLIMITED",
                )
            )
            continue

        usage_pct = ((spent / limit) * Decimal(100)).quantize(Decimal("0.01"))
        remaining = (limit - spent).quantize(Decimal("0.01"))
        if spent >= limit:
            level = "EXCEEDED"
        elif usage_pct >= Decimal("80.00"):
            level = "WARNING"
        else:
            level = "OK"

        items.append(
            CategoryBudgetItemResponse(
                category_id=cat.id,
                category_name=cat.name,
                monthly_budget_limit=limit,
                spent_amount=spent,
                remaining_amount=remaining,
                usage_percent=usage_pct,
                alert_level=level,  # type: ignore[arg-type]
            )
        )
    return items


async def _load_import_detail(
    db: AsyncSession,
    *,
    tenant_id: str,
    import_id: str,
) -> BankStatementImportDetailResponse:
    imp_res = await db.execute(
        select(BankStatementImport).where(
            BankStatementImport.id == import_id,
            BankStatementImport.tenant_id == tenant_id,
        )
    )
    imp = imp_res.scalar_one_or_none()
    if imp is None:
        raise DomainException(
            message="Importação de extrato não encontrada.",
            code="IMPORT_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    lines_stmt = (
        select(BankStatementLine, Transaction, Category.name, User.full_name)
        .outerjoin(Transaction, Transaction.id == BankStatementLine.matched_transaction_id)
        .outerjoin(Category, Category.id == Transaction.category_id)
        .outerjoin(User, User.id == Transaction.member_user_id)
        .where(
            BankStatementLine.import_id == imp.id,
            BankStatementLine.tenant_id == tenant_id,
        )
        .order_by(BankStatementLine.posted_date.asc(), BankStatementLine.created_at.asc())
    )
    lines_res = await db.execute(lines_stmt)

    mapped_lines: list[BankStatementLineResponse] = []
    for line, tx, cat_name, member_name in lines_res.all():
        summary_str: str | None = None
        if tx is not None:
            kind_lbl = "Entrada" if tx.kind == TransactionKind.INCOME else "Saída"
            who = member_name or tx.description or "Sem vínculo"
            summary_str = f"{kind_lbl} • {cat_name} • R$ {tx.amount:.2f} ({who})"
        mapped_lines.append(
            BankStatementLineResponse(
                line_id=line.id,
                posted_date=line.posted_date,
                amount=Decimal(line.amount).quantize(Decimal("0.01")),
                description=line.description,
                fit_id=line.fit_id,
                status=line.status.value,
                matched_transaction_id=line.matched_transaction_id,
                match_score=line.match_score,
                suggested_transaction_summary=summary_str,
                suggested_member_name=member_name,
                suggested_tx_status=tx.status.value if tx else None,
                reconciled_at=line.reconciled_at,
            )
        )

    return BankStatementImportDetailResponse(
        summary=BankStatementImportSummaryResponse(
            import_id=imp.id,
            filename=imp.filename,
            file_format=imp.file_format,
            total_lines=imp.total_lines,
            matched_lines=imp.matched_lines,
            created_at=imp.created_at,
        ),
        lines=mapped_lines,
    )


async def import_bank_statement(
    db: AsyncSession,
    *,
    tenant_id: str,
    admin: User,
    file: UploadFile,
) -> BankStatementImportDetailResponse:
    raw_bytes = await file.read()
    filename = file.filename or "extrato.csv"
    fmt, parsed_lines = parse_bank_statement(raw_bytes, filename)

    # Candidate transactions in tenant (PENDING or CONFIRMED) not yet reconciled
    reconciled_ids_res = await db.execute(
        select(BankStatementLine.matched_transaction_id).where(
            BankStatementLine.tenant_id == tenant_id,
            BankStatementLine.status == ReconciliationStatus.RECONCILED,
            BankStatementLine.matched_transaction_id.is_not(None),
        )
    )
    already_reconciled = {r for r in reconciled_ids_res.scalars().all() if r}

    tx_stmt = (
        select(Transaction, Category.name, User.full_name)
        .join(Category, Category.id == Transaction.category_id)
        .outerjoin(User, User.id == Transaction.member_user_id)
        .where(
            Transaction.tenant_id == tenant_id,
            Transaction.status.in_([TransactionStatus.PENDING, TransactionStatus.CONFIRMED]),
        )
    )
    tx_rows = (await db.execute(tx_stmt)).all()

    imp = BankStatementImport(
        tenant_id=tenant_id,
        uploaded_by_user_id=admin.id,
        filename=filename[:255],
        file_format=fmt,
        total_lines=len(parsed_lines),
        matched_lines=0,
    )
    db.add(imp)
    await db.flush()

    used_tx_ids: set[str] = set(already_reconciled)

    for parsed in parsed_lines:
        target_kind = (
            TransactionKind.INCOME if parsed.amount > Decimal("0.00") else TransactionKind.EXPENSE
        )
        abs_amt = abs(parsed.amount).quantize(Decimal("0.01"))
        desc_tokens = _normalize_tokens(parsed.description)

        best_tx: Transaction | None = None
        best_score = -1

        for tx, cat_name, member_name in tx_rows:
            if tx.id in used_tx_ids or tx.kind != target_kind:
                continue
            if Decimal(tx.amount).quantize(Decimal("0.01")) != abs_amt:
                continue
            day_diff = abs((tx.competence_date - parsed.posted_date).days)
            if day_diff > 5:
                continue

            score = 80 - (day_diff * 5)
            candidate_tokens = _normalize_tokens(f"{member_name or ''} {cat_name} {tx.description or ''}")
            if desc_tokens and candidate_tokens and (desc_tokens & candidate_tokens):
                score += 20
            # Slight preference for PENDING transactions to help treasurers auto-confirm PIX
            if tx.status == TransactionStatus.PENDING:
                score += 2

            score = min(score, 100)
            if score > best_score:
                best_score = score
                best_tx = tx

        if best_tx is not None:
            used_tx_ids.add(best_tx.id)
            line_status = ReconciliationStatus.SUGGESTED
        else:
            line_status = ReconciliationStatus.UNMATCHED

        db.add(
            BankStatementLine(
                tenant_id=tenant_id,
                import_id=imp.id,
                fit_id=parsed.fit_id,
                posted_date=parsed.posted_date,
                amount=parsed.amount,
                description=parsed.description,
                status=line_status,
                matched_transaction_id=best_tx.id if best_tx else None,
                match_score=best_score if best_tx else None,
            )
        )

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=admin.id,
        action="BANK_STATEMENT_IMPORTED",
        entity_type="BankStatementImport",
        entity_id=imp.id,
        after_data={"filename": imp.filename, "format": fmt, "total_lines": len(parsed_lines)},
    )
    await db.commit()
    return await _load_import_detail(db, tenant_id=tenant_id, import_id=imp.id)


async def list_bank_imports(
    db: AsyncSession,
    *,
    tenant_id: str,
) -> list[BankStatementImportSummaryResponse]:
    res = await db.execute(
        select(BankStatementImport)
        .where(BankStatementImport.tenant_id == tenant_id)
        .order_by(BankStatementImport.created_at.desc())
    )
    return [
        BankStatementImportSummaryResponse(
            import_id=imp.id,
            filename=imp.filename,
            file_format=imp.file_format,
            total_lines=imp.total_lines,
            matched_lines=imp.matched_lines,
            created_at=imp.created_at,
        )
        for imp in res.scalars().all()
    ]


async def get_bank_import_detail(
    db: AsyncSession,
    *,
    tenant_id: str,
    import_id: str,
) -> BankStatementImportDetailResponse:
    return await _load_import_detail(db, tenant_id=tenant_id, import_id=import_id)


async def reconcile_statement_line(
    db: AsyncSession,
    *,
    tenant_id: str,
    line_id: str,
    admin: User,
    payload: ReconcileLineRequest,
) -> BankStatementImportDetailResponse:
    line_res = await db.execute(
        select(BankStatementLine).where(
            BankStatementLine.id == line_id,
            BankStatementLine.tenant_id == tenant_id,
        )
    )
    line = line_res.scalar_one_or_none()
    if line is None:
        raise DomainException(
            message="Linha do extrato não encontrada.",
            code="STATEMENT_LINE_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    fin_repo = FinanceRepository(db)
    found_tx = await fin_repo.get_transaction_for_tenant(tenant_id, payload.transaction_id)
    if found_tx is None:
        raise DomainException(
            message="Lançamento selecionado não encontrado nesta igreja.",
            code="TRANSACTION_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    tx = found_tx[0]
    if tx.status in (TransactionStatus.REJECTED, TransactionStatus.REVERSED):
        raise DomainException(
            message="Não é possível conciliar com um lançamento rejeitado ou estornado.",
            code="INVALID_RECONCILE_TRANSACTION",
            status_code=status.HTTP_409_CONFLICT,
        )

    confirmed_now = False
    if tx.status == TransactionStatus.PENDING and payload.confirm_pending:
        await _ensure_period_not_closed(fin_repo, tenant_id, tx.competence_date)
        tx.status = TransactionStatus.CONFIRMED
        tx.reviewed_by_user_id = admin.id
        tx.reviewed_at = datetime.now(UTC)
        confirmed_now = True

    line.status = ReconciliationStatus.RECONCILED
    line.matched_transaction_id = tx.id
    line.match_score = line.match_score or 100
    line.reconciled_at = datetime.now(UTC)
    await db.flush()

    cnt_res = await db.execute(
        select(func.count(BankStatementLine.id)).where(
            BankStatementLine.import_id == line.import_id,
            BankStatementLine.status == ReconciliationStatus.RECONCILED,
        )
    )
    reconciled_total = int(cnt_res.scalar_one() or 0)
    imp_res = await db.execute(
        select(BankStatementImport).where(BankStatementImport.id == line.import_id)
    )
    imp = imp_res.scalar_one()
    imp.matched_lines = reconciled_total

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=admin.id,
        action="BANK_LINE_RECONCILED",
        entity_type="BankStatementLine",
        entity_id=line.id,
        after_data={
            "transaction_id": tx.id,
            "auto_confirmed_pending": confirmed_now,
        },
    )
    await db.commit()
    return await _load_import_detail(db, tenant_id=tenant_id, import_id=line.import_id)


async def ignore_statement_line(
    db: AsyncSession,
    *,
    tenant_id: str,
    line_id: str,
) -> BankStatementImportDetailResponse:
    line_res = await db.execute(
        select(BankStatementLine).where(
            BankStatementLine.id == line_id,
            BankStatementLine.tenant_id == tenant_id,
        )
    )
    line = line_res.scalar_one_or_none()
    if line is None:
        raise DomainException(
            message="Linha do extrato não encontrada.",
            code="STATEMENT_LINE_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    line.status = ReconciliationStatus.IGNORED
    import_id = line.import_id
    await db.commit()
    return await _load_import_detail(db, tenant_id=tenant_id, import_id=import_id)
