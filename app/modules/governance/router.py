from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_tenant, get_current_user, require_church_admin
from app.modules.governance.schemas import (
    BankStatementImportDetailResponse,
    BankStatementImportSummaryResponse,
    CategoryBudgetItemResponse,
    CreateRecurringBillRequest,
    PayRecurringBillRequest,
    ReconcileLineRequest,
    RecurringBillResponse,
    UpdateRecurringBillRequest,
)
from app.modules.governance.service import (
    create_recurring_bill,
    get_bank_import_detail,
    get_expense_budgets,
    ignore_statement_line,
    import_bank_statement,
    list_bank_imports,
    list_recurring_bills,
    pay_recurring_bill,
    reconcile_statement_line,
    update_recurring_bill,
)
from app.modules.identity.models import TenantMembership, User
from app.modules.tenants.models import Tenant

router = APIRouter(prefix="/governance", tags=["Governance & Scale"])


@router.get(
    "/recurring-bills",
    response_model=list[RecurringBillResponse],
    operation_id="governance_list_recurring_bills",
    summary="ADM lista contas recorrentes da igreja com status no mês",
)
async def list_recurring_bills_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    month: Annotated[int | None, Query(ge=1, le=12)] = None,
) -> list[RecurringBillResponse]:
    today = date.today()
    return await list_recurring_bills(
        db,
        tenant_id=tenant.id,
        year=year or today.year,
        month=month or today.month,
    )


@router.post(
    "/recurring-bills",
    response_model=RecurringBillResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="governance_create_recurring_bill",
    summary="ADM cadastra uma nova conta fixa/recorrente",
)
async def create_recurring_bill_endpoint(
    payload: CreateRecurringBillRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> RecurringBillResponse:
    return await create_recurring_bill(db, tenant_id=tenant.id, admin=admin, payload=payload)


@router.patch(
    "/recurring-bills/{bill_id}",
    response_model=RecurringBillResponse,
    operation_id="governance_update_recurring_bill",
    summary="ADM edita ou ativa/desativa uma conta recorrente",
)
async def update_recurring_bill_endpoint(
    bill_id: str,
    payload: UpdateRecurringBillRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> RecurringBillResponse:
    return await update_recurring_bill(db, tenant_id=tenant.id, bill_id=bill_id, payload=payload)


@router.post(
    "/recurring-bills/{bill_id}/pay",
    response_model=RecurringBillResponse,
    operation_id="governance_pay_recurring_bill",
    summary="ADM registra o pagamento de uma conta recorrente no mês (gera saída confirmada)",
)
async def pay_recurring_bill_endpoint(
    bill_id: str,
    payload: PayRecurringBillRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> RecurringBillResponse:
    return await pay_recurring_bill(
        db,
        tenant_id=tenant.id,
        bill_id=bill_id,
        admin=admin,
        payload=payload,
    )


@router.get(
    "/budgets",
    response_model=list[CategoryBudgetItemResponse],
    operation_id="governance_get_expense_budgets",
    summary="ADM consulta o uso do orçamento mensal por categoria de saída",
)
async def get_expense_budgets_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    month: Annotated[int | None, Query(ge=1, le=12)] = None,
) -> list[CategoryBudgetItemResponse]:
    today = date.today()
    return await get_expense_budgets(
        db,
        tenant_id=tenant.id,
        year=year or today.year,
        month=month or today.month,
    )


@router.get(
    "/reconciliation/imports",
    response_model=list[BankStatementImportSummaryResponse],
    operation_id="governance_list_bank_imports",
    summary="ADM lista importações de extrato bancário OFX/CSV",
)
async def list_bank_imports_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[BankStatementImportSummaryResponse]:
    return await list_bank_imports(db, tenant_id=tenant.id)


@router.post(
    "/reconciliation/import",
    response_model=BankStatementImportDetailResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="governance_import_bank_statement",
    summary="ADM importa extrato OFX/CSV e recebe sugestões de conciliação",
)
async def import_bank_statement_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    file: Annotated[UploadFile, File()],
) -> BankStatementImportDetailResponse:
    return await import_bank_statement(db, tenant_id=tenant.id, admin=admin, file=file)


@router.get(
    "/reconciliation/imports/{import_id}",
    response_model=BankStatementImportDetailResponse,
    operation_id="governance_get_bank_import_detail",
    summary="ADM consulta os movimentos de uma importação de extrato",
)
async def get_bank_import_detail_endpoint(
    import_id: str,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> BankStatementImportDetailResponse:
    return await get_bank_import_detail(db, tenant_id=tenant.id, import_id=import_id)


@router.post(
    "/reconciliation/lines/{line_id}/reconcile",
    response_model=BankStatementImportDetailResponse,
    operation_id="governance_reconcile_bank_line",
    summary="ADM concilia linha bancária com lançamento Semear (opcionalmente confirmando pendente)",
)
async def reconcile_statement_line_endpoint(
    line_id: str,
    payload: ReconcileLineRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> BankStatementImportDetailResponse:
    return await reconcile_statement_line(
        db,
        tenant_id=tenant.id,
        line_id=line_id,
        admin=admin,
        payload=payload,
    )


@router.post(
    "/reconciliation/lines/{line_id}/ignore",
    response_model=BankStatementImportDetailResponse,
    operation_id="governance_ignore_bank_line",
    summary="ADM ignora linha de extrato que não corresponde a um lançamento",
)
async def ignore_statement_line_endpoint(
    line_id: str,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> BankStatementImportDetailResponse:
    return await ignore_statement_line(db, tenant_id=tenant.id, line_id=line_id)
