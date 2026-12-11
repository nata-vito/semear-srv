from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_tenant, get_current_user, require_church_admin
from app.core.exceptions import DomainException
from app.modules.finance.admin_service import get_balance_sheet
from app.modules.finance.models import AttachmentType, Category, PaymentMethod, TransactionKind
from app.modules.finance.schemas import BalanceSheetResponse, ContributionResponse
from app.modules.finance.service import create_member_contribution
from app.modules.identity.models import TenantMembership, User
from app.modules.integrations.schemas import (
    ApiKeyItemResponse,
    CreateApiKeyRequest,
    CreateApiKeyResponse,
    MemberLookupResponse,
)
from app.modules.integrations.service import (
    authenticate_api_key,
    create_api_key,
    list_api_keys,
    lookup_member_by_phone,
    revoke_api_key,
    to_member_lookup_response,
)
from app.modules.tenants.models import Tenant

router = APIRouter(prefix="/integrations", tags=["Integrations (AI Agents & WhatsApp)"])


# =============================================================================
# API Key Management (CHURCH_ADMIN)
# =============================================================================


@router.post(
    "/api-keys",
    response_model=CreateApiKeyResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_integration_api_key",
    summary="ADM gera uma nova API Key para conectar agentes de IA ou bots de WhatsApp",
)
async def create_api_key_endpoint(
    payload: CreateApiKeyRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CreateApiKeyResponse:
    return await create_api_key(db=db, tenant_id=tenant.id, admin=admin, payload=payload)


@router.get(
    "/api-keys",
    response_model=list[ApiKeyItemResponse],
    operation_id="list_integration_api_keys",
    summary="ADM lista as API Keys da igreja",
)
async def list_api_keys_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[ApiKeyItemResponse]:
    return await list_api_keys(db=db, tenant_id=tenant.id)


@router.delete(
    "/api-keys/{key_id}",
    response_model=ApiKeyItemResponse,
    operation_id="revoke_integration_api_key",
    summary="ADM revoga uma API Key existente",
)
async def revoke_api_key_endpoint(
    key_id: str,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiKeyItemResponse:
    return await revoke_api_key(db=db, tenant_id=tenant.id, key_id=key_id, admin=admin)


# =============================================================================
# External Agent / WhatsApp Bot Endpoints (Authenticated via X-API-Key)
# =============================================================================


@router.get(
    "/members/by-phone",
    response_model=MemberLookupResponse,
    operation_id="integration_lookup_member_by_phone",
    summary="Localiza um membro da igreja pelo número de WhatsApp (X-API-Key)",
)
async def lookup_member_endpoint(
    phone: Annotated[str, Query(description="Telefone/WhatsApp do membro (ex: 11999998888 ou +5511999998888)")],
    db: Annotated[AsyncSession, Depends(get_db)],
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> MemberLookupResponse:
    api_key = await authenticate_api_key(
        db,
        raw_key=x_api_key,
        required_scopes=("contributions:read", "whatsapp:webhook"),
    )
    user, membership = await lookup_member_by_phone(
        db,
        tenant_id=api_key.tenant_id,
        raw_phone=phone,
    )
    await db.commit()
    return to_member_lookup_response(user, membership)


@router.post(
    "/whatsapp/contributions",
    response_model=ContributionResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="integration_create_contribution_by_phone",
    summary="Registra dízimo/oferta via WhatsApp ou Agente usando telefone do membro (X-API-Key)",
    description=(
        "Localiza o membro pelo WhatsApp, resolve a categoria por nome (ex: 'Dízimo') e registra "
        "o lançamento pendente com comprovante obrigatório e suporte a `Idempotency-Key`."
    ),
)
async def whatsapp_create_contribution_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    member_phone: Annotated[str, Form()],
    category_name: Annotated[str, Form()],
    amount: Annotated[Decimal, Form()],
    competence_date: Annotated[date, Form()],
    receipt: Annotated[UploadFile, File()],
    payment_method: Annotated[PaymentMethod, Form()] = PaymentMethod.PIX,
    attachment_type: Annotated[AttachmentType, Form()] = AttachmentType.RECEIPT,
    description: Annotated[str | None, Form()] = None,
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ContributionResponse:
    api_key = await authenticate_api_key(
        db,
        raw_key=x_api_key,
        required_scopes=("contributions:create", "whatsapp:webhook"),
    )
    user, _membership = await lookup_member_by_phone(
        db,
        tenant_id=api_key.tenant_id,
        raw_phone=member_phone,
    )

    cat_res = await db.execute(
        select(Category).where(
            Category.tenant_id == api_key.tenant_id,
            Category.kind == TransactionKind.INCOME,
            Category.name.ilike(category_name.strip()),
            Category.is_active.is_(True),
        )
    )
    category = cat_res.scalar_one_or_none()
    if category is None:
        raise DomainException(
            message=f"Categoria de entrada '{category_name}' não encontrada nesta igreja.",
            code="CATEGORY_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
            hint="Use uma categoria válida como 'Dízimo', 'Oferta' ou 'Missões'.",
        )

    return await create_member_contribution(
        db=db,
        tenant_id=api_key.tenant_id,
        user=user,
        category_id=category.id,
        amount=amount,
        competence_date=competence_date,
        payment_method=payment_method,
        attachment_type=attachment_type,
        description=description,
        receipt=receipt,
        idempotency_key=idempotency_key,
    )


@router.get(
    "/reports/balance-sheet",
    response_model=BalanceSheetResponse,
    operation_id="integration_get_balance_sheet",
    summary="Agente consulta o balancete mensal consolidado da igreja (X-API-Key)",
)
async def integration_balance_sheet_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    month: Annotated[int | None, Query(ge=1, le=12)] = None,
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> BalanceSheetResponse:
    api_key = await authenticate_api_key(
        db,
        raw_key=x_api_key,
        required_scopes=("reports:read",),
    )
    today = date.today()
    sheet = await get_balance_sheet(
        db=db,
        tenant_id=api_key.tenant_id,
        year=year or today.year,
        month=month or today.month,
    )
    await db.commit()
    return sheet
