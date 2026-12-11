from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_tenant, get_current_user, require_church_admin
from app.core.tenant import extract_request_domain
from app.modules.identity.models import TenantMembership, User
from app.modules.tenants.models import Tenant
from app.modules.tenants.schemas import (
    ChurchSummaryResponse,
    PublicTenantConfigResponse,
    RegisterChurchRequest,
    RegisterChurchResponse,
    UpdateChurchBrandingRequest,
)
from app.modules.tenants.service import (
    list_churches,
    register_church,
    resolve_public_tenant_config,
    update_church_branding,
)

router = APIRouter(prefix="/tenants", tags=["Tenants & White-Label"])


@router.get(
    "/public/config",
    response_model=PublicTenantConfigResponse,
    operation_id="get_public_tenant_config",
    summary="Retorna a configuração white-label da igreja pelo domínio",
    description=(
        "Resolve a igreja (tenant) a partir do domínio customizado (Header X-Tenant-Domain, "
        "Origin ou Host) e retorna nome, logo e paleta de cores."
    ),
)
async def get_public_tenant_config(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PublicTenantConfigResponse:
    domain = extract_request_domain(request)
    return await resolve_public_tenant_config(db=db, domain=domain)


@router.post(
    "/register",
    response_model=RegisterChurchResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="register_church",
    summary="Cadastra uma nova igreja (tenant white-label) com domínio customizado",
    description=(
        "Cria a igreja, vincula o domínio customizado, semeia categorias financeiras padrão "
        "e registra o primeiro administrador (CHURCH_ADMIN)."
    ),
)
async def register_church_endpoint(
    payload: RegisterChurchRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> RegisterChurchResponse:
    return await register_church(db=db, payload=payload)


@router.get(
    "",
    response_model=list[ChurchSummaryResponse],
    operation_id="list_churches",
    summary="Lista igrejas ativas cadastradas na plataforma",
)
async def list_churches_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[ChurchSummaryResponse]:
    return await list_churches(db=db)


@router.patch(
    "/me/branding",
    response_model=PublicTenantConfigResponse,
    operation_id="update_church_branding",
    summary="ADM atualiza a identidade visual white-label da igreja (nome, logo e cores)",
)
async def update_church_branding_endpoint(
    payload: UpdateChurchBrandingRequest,
    request: Request,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    admin: Annotated[User, Depends(get_current_user)],
    _admin_membership: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PublicTenantConfigResponse:
    return await update_church_branding(
        db=db,
        tenant=tenant,
        admin=admin,
        payload=payload,
        request_domain=extract_request_domain(request),
    )
