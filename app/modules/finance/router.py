from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import (
    get_current_membership,
    get_current_tenant,
    get_current_user,
    require_church_admin,
)
from app.modules.finance.admin_service import (
    batch_approve_inflows,
    close_month,
    create_admin_inflow,
    create_admin_outflow,
    create_category,
    create_tithe_transfer_outflow,
    export_annual_balance_sheet_csv,
    export_balance_sheet_csv,
    get_admin_member_annual_receipt,
    get_annual_balance_sheet,
    get_balance_sheet,
    get_church_evolution,
    get_member_report,
    list_admin_categories,
    list_admin_transactions,
    list_church_members,
    list_congregations,
    reverse_transaction,
    review_inflow,
    update_category,
    update_church_member,
)
from app.modules.finance.models import (
    AttachmentType,
    PaymentMethod,
    TransactionKind,
    TransactionStatus,
)
from app.modules.finance.schemas import (
    AdminTransactionResponse,
    AnnualBalanceSheetResponse,
    AnnualReceiptResponse,
    BalanceSheetResponse,
    BatchApproveInflowsRequest,
    BatchApproveInflowsResponse,
    CategoryResponse,
    ChurchEvolutionResponse,
    ChurchMemberItemResponse,
    CloseMonthRequest,
    ContributionResponse,
    CreateCategoryRequest,
    CreateTitheTransferRequest,
    MemberEvolutionResponse,
    MemberReportResponse,
    ReverseTransactionRequest,
    ReviewContributionRequest,
    UpdateCategoryRequest,
    UpdateChurchMemberRequest,
)
from app.modules.finance.service import (
    create_member_contribution,
    get_attachment_bytes_for_user,
    get_member_annual_receipt,
    get_my_evolution,
    list_categories,
    list_my_contributions,
)
from app.modules.identity.models import TenantMembership, User
from app.modules.tenants.models import Tenant

router = APIRouter(prefix="/finance", tags=["Finance & Member Contributions"])


# =============================================================================
# Member & Shared Endpoints
# =============================================================================


@router.get(
    "/categories",
    response_model=list[CategoryResponse],
    operation_id="list_finance_categories",
    summary="Lista categorias financeiras ativas da igreja",
)
async def list_categories_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _membership: Annotated[TenantMembership, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
    kind: Annotated[TransactionKind | None, Query()] = None,
) -> list[CategoryResponse]:
    return await list_categories(db=db, tenant_id=tenant.id, kind=kind)


@router.post(
    "/contributions",
    response_model=ContributionResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_member_contribution",
    summary="Membro lança um dízimo ou oferta com comprovante obrigatório",
)
async def create_contribution_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    user: Annotated[User, Depends(get_current_user)],
    _membership: Annotated[TenantMembership, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
    category_id: Annotated[str, Form()],
    amount: Annotated[Decimal, Form()],
    competence_date: Annotated[date, Form()],
    receipt: Annotated[UploadFile, File()],
    payment_method: Annotated[PaymentMethod, Form()] = PaymentMethod.PIX,
    attachment_type: Annotated[AttachmentType, Form()] = AttachmentType.RECEIPT,
    description: Annotated[str | None, Form()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ContributionResponse:
    return await create_member_contribution(
        db=db,
        tenant_id=tenant.id,
        user=user,
        category_id=category_id,
        amount=amount,
        competence_date=competence_date,
        payment_method=payment_method,
        attachment_type=attachment_type,
        description=description,
        receipt=receipt,
        idempotency_key=idempotency_key,
    )


@router.get(
    "/contributions/me",
    response_model=list[ContributionResponse],
    operation_id="list_my_contributions",
    summary="Lista o histórico de dízimos e ofertas do membro autenticado",
)
async def list_my_contributions_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    user: Annotated[User, Depends(get_current_user)],
    _membership: Annotated[TenantMembership, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    month: Annotated[int | None, Query(ge=1, le=12)] = None,
    category_id: Annotated[str | None, Query()] = None,
    status_filter: Annotated[TransactionStatus | None, Query(alias="status")] = None,
) -> list[ContributionResponse]:
    return await list_my_contributions(
        db=db,
        tenant_id=tenant.id,
        user=user,
        year=year,
        month=month,
        category_id=category_id,
        status_filter=status_filter,
    )


@router.get(
    "/contributions/me/evolution",
    response_model=MemberEvolutionResponse,
    operation_id="get_my_contribution_evolution",
    summary="Retorna resumo e evolução mês a mês dos lançamentos do membro",
)
async def get_my_evolution_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    user: Annotated[User, Depends(get_current_user)],
    _membership: Annotated[TenantMembership, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> MemberEvolutionResponse:
    target_year = year or date.today().year
    return await get_my_evolution(
        db=db,
        tenant_id=tenant.id,
        user=user,
        year=target_year,
    )


@router.get(
    "/contributions/me/annual-receipt",
    response_model=AnnualReceiptResponse,
    operation_id="get_my_annual_receipt",
    summary="Membro emite o recibo consolidado anual (somente confirmados)",
)
async def get_my_annual_receipt_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[TenantMembership, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> AnnualReceiptResponse:
    target_year = year or date.today().year
    return await get_member_annual_receipt(
        db=db,
        tenant=tenant,
        member_user=user,
        membership=membership,
        year=target_year,
    )


@router.get(
    "/attachments/{attachment_id}/download",
    operation_id="download_finance_attachment",
    summary="Baixa/visualiza comprovante (restrito ao membro dono ou ADM da igreja)",
)
async def download_attachment_endpoint(
    attachment_id: str,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[TenantMembership, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    content, content_type, filename = await get_attachment_bytes_for_user(
        db=db,
        tenant_id=tenant.id,
        attachment_id=attachment_id,
        user=user,
        membership=membership,
    )
    return Response(
        content=content,
        media_type=content_type,
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


# =============================================================================
# Church Admin (CHURCH_ADMIN) Financial Management Endpoints
# =============================================================================


@router.get(
    "/admin/categories",
    response_model=list[CategoryResponse],
    operation_id="admin_list_categories",
    summary="ADM lista categorias da igreja (incluindo inativas e regras de Dízimo dos Dízimos)",
)
async def admin_list_categories_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    kind: Annotated[TransactionKind | None, Query()] = None,
    include_inactive: Annotated[bool, Query()] = True,
) -> list[CategoryResponse]:
    return await list_admin_categories(
        db=db,
        tenant_id=tenant.id,
        kind=kind,
        include_inactive=include_inactive,
    )


@router.post(
    "/admin/categories",
    response_model=CategoryResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="admin_create_category",
    summary="ADM cria uma nova categoria de entrada ou saída",
)
async def admin_create_category_endpoint(
    payload: CreateCategoryRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CategoryResponse:
    return await create_category(db=db, tenant_id=tenant.id, admin=admin, payload=payload)


@router.patch(
    "/admin/categories/{category_id}",
    response_model=CategoryResponse,
    operation_id="admin_update_category",
    summary="ADM edita categoria (renomear, Dízimo dos Dízimos, ordem ou ativar/desativar)",
)
async def admin_update_category_endpoint(
    category_id: str,
    payload: UpdateCategoryRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CategoryResponse:
    return await update_category(
        db=db,
        tenant_id=tenant.id,
        category_id=category_id,
        admin=admin,
        payload=payload,
    )


@router.get(
    "/admin/members",
    response_model=list[ChurchMemberItemResponse],
    operation_id="admin_list_church_members",
    summary="ADM busca/lista os membros ativos da igreja",
)
async def admin_list_members_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    search: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ChurchMemberItemResponse]:
    return await list_church_members(db=db, tenant_id=tenant.id, search=search, limit=limit)


@router.get(
    "/admin/members/{user_id}/report",
    response_model=MemberReportResponse,
    operation_id="admin_get_member_report",
    summary="ADM consulta o relatório financeiro individual de um membro (extrato e evolução)",
)
async def admin_get_member_report_endpoint(
    user_id: str,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> MemberReportResponse:
    target_year = year or date.today().year
    return await get_member_report(
        db=db,
        tenant_id=tenant.id,
        member_user_id=user_id,
        year=target_year,
    )


@router.patch(
    "/admin/members/{user_id}",
    response_model=ChurchMemberItemResponse,
    operation_id="admin_update_church_member",
    summary="ADM edita telefone, congregação ou permissão (MEMBER/CHURCH_ADMIN) de um membro",
)
async def admin_update_member_endpoint(
    user_id: str,
    payload: UpdateChurchMemberRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ChurchMemberItemResponse:
    return await update_church_member(
        db=db,
        tenant_id=tenant.id,
        member_user_id=user_id,
        admin=admin,
        payload=payload,
    )


@router.get(
    "/admin/members/{user_id}/annual-receipt",
    response_model=AnnualReceiptResponse,
    operation_id="admin_get_member_annual_receipt",
    summary="ADM emite o recibo consolidado anual de um membro específico",
)
async def admin_get_member_annual_receipt_endpoint(
    user_id: str,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> AnnualReceiptResponse:
    target_year = year or date.today().year
    return await get_admin_member_annual_receipt(
        db=db,
        tenant=tenant,
        member_user_id=user_id,
        year=target_year,
    )


@router.get(
    "/admin/congregations",
    response_model=list[str],
    operation_id="admin_list_congregations",
    summary="ADM lista as congregações/filiais registradas na igreja",
)
async def admin_list_congregations_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[str]:
    return await list_congregations(db=db, tenant_id=tenant.id)


@router.get(
    "/admin/inflows",
    response_model=list[AdminTransactionResponse],
    operation_id="admin_list_inflows",
    summary="ADM lista todas as entradas da igreja (com pesquisa por membro/descrição)",
)
async def admin_list_inflows_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    month: Annotated[int | None, Query(ge=1, le=12)] = None,
    category_id: Annotated[str | None, Query()] = None,
    member_user_id: Annotated[str | None, Query()] = None,
    status_filter: Annotated[TransactionStatus | None, Query(alias="status")] = None,
    search: Annotated[str | None, Query()] = None,
    congregation: Annotated[str | None, Query()] = None,
) -> list[AdminTransactionResponse]:
    return await list_admin_transactions(
        db=db,
        tenant_id=tenant.id,
        kind=TransactionKind.INCOME,
        year=year,
        month=month,
        category_id=category_id,
        member_user_id=member_user_id,
        status_filter=status_filter,
        search=search,
        congregation=congregation,
    )


@router.post(
    "/admin/inflows",
    response_model=AdminTransactionResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="admin_create_inflow",
    summary="ADM registra entrada manual (vinculada a um membro específico ou anônima)",
)
async def admin_create_inflow_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    category_id: Annotated[str, Form()],
    amount: Annotated[Decimal, Form()],
    competence_date: Annotated[date, Form()],
    payment_method: Annotated[PaymentMethod, Form()] = PaymentMethod.CASH_ENVELOPE,
    member_user_id: Annotated[str | None, Form()] = None,
    description: Annotated[str | None, Form()] = None,
    congregation: Annotated[str | None, Form()] = None,
    attachment_type: Annotated[AttachmentType, Form()] = AttachmentType.RECEIPT,
    receipt: Annotated[UploadFile | None, File()] = None,
) -> AdminTransactionResponse:
    return await create_admin_inflow(
        db=db,
        tenant_id=tenant.id,
        admin=admin,
        category_id=category_id,
        amount=amount,
        competence_date=competence_date,
        payment_method=payment_method,
        member_user_id=member_user_id or None,
        description=description,
        congregation=congregation,
        attachment_type=attachment_type,
        receipt=receipt,
    )


@router.post(
    "/admin/inflows/review-batch",
    response_model=BatchApproveInflowsResponse,
    operation_id="admin_batch_approve_inflows",
    summary="ADM aprova em lote lançamentos pendentes (todos do filtro ou selecionados)",
)
async def admin_batch_approve_inflows_endpoint(
    payload: BatchApproveInflowsRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> BatchApproveInflowsResponse:
    return await batch_approve_inflows(
        db=db,
        tenant_id=tenant.id,
        admin=admin,
        payload=payload,
    )


@router.post(
    "/admin/inflows/{transaction_id}/review",
    response_model=AdminTransactionResponse,
    operation_id="admin_review_inflow",
    summary="ADM confirma ou rejeita um lançamento pendente enviado por membro",
)
async def admin_review_inflow_endpoint(
    transaction_id: str,
    payload: ReviewContributionRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminTransactionResponse:
    return await review_inflow(
        db=db,
        tenant_id=tenant.id,
        transaction_id=transaction_id,
        admin=admin,
        payload=payload,
    )


@router.get(
    "/admin/outflows",
    response_model=list[AdminTransactionResponse],
    operation_id="admin_list_outflows",
    summary="ADM lista as saídas/despesas da igreja",
)
async def admin_list_outflows_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    month: Annotated[int | None, Query(ge=1, le=12)] = None,
    category_id: Annotated[str | None, Query()] = None,
    congregation: Annotated[str | None, Query()] = None,
) -> list[AdminTransactionResponse]:
    return await list_admin_transactions(
        db=db,
        tenant_id=tenant.id,
        kind=TransactionKind.EXPENSE,
        year=year,
        month=month,
        category_id=category_id,
        congregation=congregation,
    )


@router.post(
    "/admin/outflows",
    response_model=AdminTransactionResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="admin_create_outflow",
    summary="ADM registra uma saída/despesa da igreja (com nota/comprovante opcional)",
)
async def admin_create_outflow_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    category_id: Annotated[str, Form()],
    amount: Annotated[Decimal, Form()],
    competence_date: Annotated[date, Form()],
    payment_method: Annotated[PaymentMethod, Form()] = PaymentMethod.PIX,
    description: Annotated[str | None, Form()] = None,
    congregation: Annotated[str | None, Form()] = None,
    invoice: Annotated[UploadFile | None, File()] = None,
) -> AdminTransactionResponse:
    return await create_admin_outflow(
        db=db,
        tenant_id=tenant.id,
        admin=admin,
        category_id=category_id,
        amount=amount,
        competence_date=competence_date,
        payment_method=payment_method,
        description=description,
        congregation=congregation,
        invoice=invoice,
    )


@router.post(
    "/admin/transactions/{transaction_id}/reverse",
    response_model=AdminTransactionResponse,
    operation_id="admin_reverse_transaction",
    summary="ADM estorna um lançamento confirmado com trilha de auditoria (sem apagar histórico)",
)
async def admin_reverse_transaction_endpoint(
    transaction_id: str,
    payload: ReverseTransactionRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminTransactionResponse:
    return await reverse_transaction(
        db=db,
        tenant_id=tenant.id,
        transaction_id=transaction_id,
        admin=admin,
        payload=payload,
    )


@router.get(
    "/admin/balance-sheet",
    response_model=BalanceSheetResponse,
    operation_id="admin_get_balance_sheet",
    summary="ADM consulta o balancete mensal consolidado da igreja (inclui Dízimo dos Dízimos)",
)
async def admin_get_balance_sheet_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    month: Annotated[int | None, Query(ge=1, le=12)] = None,
    congregation: Annotated[str | None, Query()] = None,
) -> BalanceSheetResponse:
    today = date.today()
    return await get_balance_sheet(
        db=db,
        tenant_id=tenant.id,
        year=year or today.year,
        month=month or today.month,
        congregation=congregation,
    )


@router.post(
    "/admin/balance-sheet/close",
    response_model=BalanceSheetResponse,
    operation_id="admin_close_month",
    summary="ADM fecha o balancete oficial de um mês (bloqueia alterações retroativas)",
)
async def admin_close_month_endpoint(
    payload: CloseMonthRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> BalanceSheetResponse:
    return await close_month(db=db, tenant_id=tenant.id, admin=admin, payload=payload)


@router.post(
    "/admin/balance-sheet/tithe-transfer",
    response_model=AdminTransactionResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="admin_create_tithe_transfer",
    summary="ADM lança automaticamente a saída de repasse do Dízimo dos Dízimos do mês",
)
async def admin_create_tithe_transfer_endpoint(
    payload: CreateTitheTransferRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminTransactionResponse:
    return await create_tithe_transfer_outflow(
        db=db,
        tenant_id=tenant.id,
        admin=admin,
        payload=payload,
    )


@router.get(
    "/admin/balance-sheet/export",
    operation_id="admin_export_balance_sheet_csv",
    summary="Exporta o balancete mensal da igreja em CSV (Excel)",
)
async def admin_export_balance_sheet_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    month: Annotated[int | None, Query(ge=1, le=12)] = None,
) -> Response:
    today = date.today()
    target_year = year or today.year
    target_month = month or today.month
    csv_bytes = await export_balance_sheet_csv(
        db=db,
        tenant_id=tenant.id,
        church_name=tenant.name,
        year=target_year,
        month=target_month,
    )
    filename = f"balancete_{tenant.slug}_{target_year}_{target_month:02d}.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get(
    "/admin/balance-sheet/annual",
    response_model=AnnualBalanceSheetResponse,
    operation_id="admin_get_annual_balance_sheet",
    summary="ADM consulta o balancete anual consolidado (12 meses + Dízimo dos Dízimos)",
)
async def admin_get_annual_balance_sheet_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> AnnualBalanceSheetResponse:
    target_year = year or date.today().year
    return await get_annual_balance_sheet(db=db, tenant_id=tenant.id, year=target_year)


@router.get(
    "/admin/balance-sheet/annual/export",
    operation_id="admin_export_annual_balance_sheet_csv",
    summary="Exporta o balancete anual da igreja em CSV (Excel)",
)
async def admin_export_annual_balance_sheet_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> Response:
    target_year = year or date.today().year
    csv_bytes = await export_annual_balance_sheet_csv(
        db=db,
        tenant_id=tenant.id,
        church_name=tenant.name,
        year=target_year,
    )
    filename = f"balancete_anual_{tenant.slug}_{target_year}.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get(
    "/admin/evolution",
    response_model=ChurchEvolutionResponse,
    operation_id="admin_get_church_evolution",
    summary="ADM consulta a evolução mês a mês da igreja (Entradas × Saídas × Saldo)",
)
async def admin_get_evolution_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> ChurchEvolutionResponse:
    target_year = year or date.today().year
    return await get_church_evolution(db=db, tenant_id=tenant.id, year=target_year)
