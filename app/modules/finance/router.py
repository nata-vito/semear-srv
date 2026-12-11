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
    close_month,
    create_admin_inflow,
    create_admin_outflow,
    create_category,
    export_balance_sheet_csv,
    get_balance_sheet,
    get_church_evolution,
    list_admin_transactions,
    list_church_members,
    review_inflow,
)
from app.modules.finance.models import (
    AttachmentType,
    PaymentMethod,
    TransactionKind,
    TransactionStatus,
)
from app.modules.finance.schemas import (
    AdminTransactionResponse,
    BalanceSheetResponse,
    CategoryResponse,
    ChurchEvolutionResponse,
    ChurchMemberItemResponse,
    CloseMonthRequest,
    ContributionResponse,
    CreateCategoryRequest,
    MemberEvolutionResponse,
    ReviewContributionRequest,
)
from app.modules.finance.service import (
    create_member_contribution,
    get_attachment_bytes_for_user,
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


@router.get(
    "/admin/members",
    response_model=list[ChurchMemberItemResponse],
    operation_id="admin_list_church_members",
    summary="ADM lista os membros ativos da igreja (para vincular lançamentos manuais)",
)
async def admin_list_members_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[ChurchMemberItemResponse]:
    return await list_church_members(db=db, tenant_id=tenant.id)


@router.get(
    "/admin/inflows",
    response_model=list[AdminTransactionResponse],
    operation_id="admin_list_inflows",
    summary="ADM lista todas as entradas da igreja (fila de conferência e histórico)",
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
        attachment_type=attachment_type,
        receipt=receipt,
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
) -> list[AdminTransactionResponse]:
    return await list_admin_transactions(
        db=db,
        tenant_id=tenant.id,
        kind=TransactionKind.EXPENSE,
        year=year,
        month=month,
        category_id=category_id,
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
        invoice=invoice,
    )


@router.get(
    "/admin/balance-sheet",
    response_model=BalanceSheetResponse,
    operation_id="admin_get_balance_sheet",
    summary="ADM consulta o balancete mensal consolidado da igreja",
)
async def admin_get_balance_sheet_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    month: Annotated[int | None, Query(ge=1, le=12)] = None,
) -> BalanceSheetResponse:
    today = date.today()
    return await get_balance_sheet(
        db=db,
        tenant_id=tenant.id,
        year=year or today.year,
        month=month or today.month,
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
