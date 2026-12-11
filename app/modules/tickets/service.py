from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import DomainException
from app.modules.audit.service import record_audit_log
from app.modules.identity.models import TenantMembership, TenantRole, User
from app.modules.notifications.service import notify_church_admins, notify_user
from app.modules.tickets.models import AdminAccessTicket, TicketStatus
from app.modules.tickets.repository import TicketRepository
from app.modules.tickets.schemas import (
    AdminTicketItemResponse,
    CreateAdminTicketRequest,
    ReviewTicketRequest,
)


async def create_admin_ticket(
    db: AsyncSession,
    *,
    tenant_id: str,
    requester: User,
    membership: TenantMembership,
    payload: CreateAdminTicketRequest,
) -> AdminTicketItemResponse:
    if membership.role == TenantRole.CHURCH_ADMIN:
        raise DomainException(
            message="Você já possui acesso administrativo nesta igreja.",
            code="ALREADY_CHURCH_ADMIN",
            status_code=status.HTTP_409_CONFLICT,
        )

    existing_pending = await db.execute(
        select(AdminAccessTicket).where(
            AdminAccessTicket.tenant_id == tenant_id,
            AdminAccessTicket.requester_user_id == requester.id,
            AdminAccessTicket.status == TicketStatus.PENDING,
        )
    )
    if existing_pending.scalar_one_or_none() is not None:
        raise DomainException(
            message="Já existe uma solicitação de acesso ADM pendente para sua conta.",
            code="PENDING_TICKET_EXISTS",
            status_code=status.HTTP_409_CONFLICT,
            hint="Aguarde a análise de um administrador no painel de tickets.",
        )

    ticket = AdminAccessTicket(
        tenant_id=tenant_id,
        requester_user_id=requester.id,
        requested_role=TenantRole.CHURCH_ADMIN,
        status=TicketStatus.PENDING,
        justification=payload.justification.strip(),
    )
    db.add(ticket)
    await db.flush()

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=requester.id,
        action="ADMIN_TICKET_CREATED",
        entity_type="AdminAccessTicket",
        entity_id=ticket.id,
        after_data={
            "requested_role": ticket.requested_role.value,
            "justification": ticket.justification,
        },
    )
    await notify_church_admins(
        db,
        tenant_id=tenant_id,
        kind="ADMIN_TICKET_CREATED",
        title="Nova solicitação de acesso ADM",
        body=f"{requester.full_name} solicitou acesso administrativo.",
        link_path="/admin/tickets",
    )
    await db.commit()

    return AdminTicketItemResponse(
        ticket_id=ticket.id,
        tenant_id=ticket.tenant_id,
        status=ticket.status.value,
        requested_role=ticket.requested_role.value,
        justification=ticket.justification,
        requester_user_id=requester.id,
        requester_name=requester.full_name,
        requester_email=requester.email,
        requester_phone=requester.phone,
        requester_congregation=membership.congregation,
        review_notes=None,
        reviewed_by_user_id=None,
        reviewed_at=None,
        created_at=ticket.created_at,
    )


async def list_tickets_for_church(
    db: AsyncSession,
    *,
    tenant_id: str,
    status_filter: TicketStatus | None = None,
) -> list[AdminTicketItemResponse]:
    repo = TicketRepository(db)
    rows = await repo.list_by_tenant(tenant_id=tenant_id, status_filter=status_filter)
    return [
        AdminTicketItemResponse(
            ticket_id=ticket.id,
            tenant_id=ticket.tenant_id,
            status=ticket.status.value,
            requested_role=ticket.requested_role.value,
            justification=ticket.justification,
            requester_user_id=user.id,
            requester_name=user.full_name,
            requester_email=user.email,
            requester_phone=user.phone,
            requester_congregation=membership.congregation if membership else None,
            review_notes=ticket.review_notes,
            reviewed_by_user_id=ticket.reviewed_by_user_id,
            reviewed_at=ticket.reviewed_at,
            created_at=ticket.created_at,
        )
        for ticket, user, membership in rows
    ]


async def review_admin_ticket(
    db: AsyncSession,
    *,
    tenant_id: str,
    ticket_id: str,
    reviewer: User,
    payload: ReviewTicketRequest,
) -> AdminTicketItemResponse:
    repo = TicketRepository(db)
    ticket = await repo.get_by_id_for_tenant(tenant_id=tenant_id, ticket_id=ticket_id)
    if ticket is None:
        raise DomainException(
            message="Solicitação (ticket) não encontrada nesta igreja.",
            code="TICKET_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    if ticket.status != TicketStatus.PENDING:
        raise DomainException(
            message="Este ticket já foi analisado anteriormente.",
            code="TICKET_ALREADY_REVIEWED",
            status_code=status.HTTP_409_CONFLICT,
            hint="Atualize a lista de tickets para visualizar o status atual.",
        )

    previous_status = ticket.status.value
    new_status = TicketStatus(payload.decision)
    ticket.status = new_status
    ticket.reviewed_by_user_id = reviewer.id
    ticket.review_notes = payload.review_notes.strip() if payload.review_notes else None
    ticket.reviewed_at = datetime.now(UTC)

    membership_result = await db.execute(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == ticket.requester_user_id,
        )
    )
    membership = membership_result.scalar_one_or_none()
    if new_status == TicketStatus.APPROVED and membership is not None:
        membership.role = ticket.requested_role

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=reviewer.id,
        action=f"ADMIN_TICKET_{new_status.value}",
        entity_type="AdminAccessTicket",
        entity_id=ticket.id,
        before_data={"status": previous_status},
        after_data={
            "status": new_status.value,
            "requester_user_id": ticket.requester_user_id,
            "review_notes": ticket.review_notes,
        },
    )
    approved = new_status == TicketStatus.APPROVED
    await notify_user(
        db,
        tenant_id=tenant_id,
        recipient_user_id=ticket.requester_user_id,
        kind="ADMIN_TICKET_REVIEWED",
        title=(
            "Acesso administrativo aprovado!"
            if approved
            else "Solicitação de acesso ADM analisada"
        ),
        body=(
            "Seu acesso administrativo foi aprovado. Entre no Painel ADM."
            if approved
            else f"Sua solicitação não foi aprovada: {ticket.review_notes or 'Sem justificativa'}"
        ),
        link_path="/admin" if approved else "/membro",
    )

    await db.commit()

    requester_result = await db.execute(select(User).where(User.id == ticket.requester_user_id))
    requester = requester_result.scalar_one()

    return AdminTicketItemResponse(
        ticket_id=ticket.id,
        tenant_id=ticket.tenant_id,
        status=ticket.status.value,
        requested_role=ticket.requested_role.value,
        justification=ticket.justification,
        requester_user_id=requester.id,
        requester_name=requester.full_name,
        requester_email=requester.email,
        requester_phone=requester.phone,
        requester_congregation=membership.congregation if membership else None,
        review_notes=ticket.review_notes,
        reviewed_by_user_id=ticket.reviewed_by_user_id,
        reviewed_at=ticket.reviewed_at,
        created_at=ticket.created_at,
    )
