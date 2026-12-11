from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import (
    get_current_membership,
    get_current_tenant,
    get_current_user,
    require_church_admin,
)
from app.modules.identity.models import TenantMembership, User
from app.modules.tenants.models import Tenant
from app.modules.tickets.models import TicketStatus
from app.modules.tickets.schemas import (
    AdminTicketItemResponse,
    CreateAdminTicketRequest,
    ReviewTicketRequest,
)
from app.modules.tickets.service import (
    create_admin_ticket,
    list_tickets_for_church,
    review_admin_ticket,
)

router = APIRouter(prefix="/tickets", tags=["Admin Approval Tickets"])


@router.post(
    "",
    response_model=AdminTicketItemResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_admin_ticket",
    summary="Membro solicita acesso administrativo (ADM) após o cadastro inicial",
    description=(
        "Permite que um membro já cadastrado abra uma solicitação de acesso `CHURCH_ADMIN` "
        "(ou reenvie uma nova solicitação caso uma anterior tenha sido rejeitada)."
    ),
)
async def create_ticket_endpoint(
    payload: CreateAdminTicketRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[TenantMembership, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminTicketItemResponse:
    return await create_admin_ticket(
        db=db,
        tenant_id=tenant.id,
        requester=user,
        membership=membership,
        payload=payload,
    )


@router.get(
    "",
    response_model=list[AdminTicketItemResponse],
    operation_id="list_admin_tickets",
    summary="Lista solicitações de acesso ADM da igreja (Painel de Tickets)",
)
async def list_tickets_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    status_filter: Annotated[TicketStatus | None, Query(alias="status")] = None,
) -> list[AdminTicketItemResponse]:
    return await list_tickets_for_church(
        db=db,
        tenant_id=tenant.id,
        status_filter=status_filter,
    )


@router.post(
    "/{ticket_id}/review",
    response_model=AdminTicketItemResponse,
    operation_id="review_admin_ticket",
    summary="Aprova ou rejeita uma solicitação de acesso ADM",
    description=(
        "Quando aprovado (`APPROVED`), o membro é promovido automaticamente para `CHURCH_ADMIN` "
        "e a ação é registrada na trilha de auditoria."
    ),
)
async def review_ticket_endpoint(
    ticket_id: str,
    payload: ReviewTicketRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    reviewer: Annotated[User, Depends(get_current_user)],
    _admin: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminTicketItemResponse:
    return await review_admin_ticket(
        db=db,
        tenant_id=tenant.id,
        ticket_id=ticket_id,
        reviewer=reviewer,
        payload=payload,
    )
