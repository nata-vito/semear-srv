from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.identity.models import TenantMembership, User
from app.modules.tickets.models import AdminAccessTicket, TicketStatus


class TicketRepository:
    """Data-access layer for admin access approval tickets (strictly scoped by tenant_id)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_by_tenant(
        self,
        tenant_id: str,
        status_filter: TicketStatus | None = None,
    ) -> list[tuple[AdminAccessTicket, User, TenantMembership | None]]:
        stmt = (
            select(AdminAccessTicket, User, TenantMembership)
            .join(User, User.id == AdminAccessTicket.requester_user_id)
            .outerjoin(
                TenantMembership,
                (TenantMembership.tenant_id == AdminAccessTicket.tenant_id)
                & (TenantMembership.user_id == AdminAccessTicket.requester_user_id),
            )
            .where(AdminAccessTicket.tenant_id == tenant_id)
            .order_by(AdminAccessTicket.created_at.desc())
        )
        if status_filter is not None:
            stmt = stmt.where(AdminAccessTicket.status == status_filter)

        result = await self.db.execute(stmt)
        return list(result.all())

    async def get_by_id_for_tenant(
        self,
        tenant_id: str,
        ticket_id: str,
    ) -> AdminAccessTicket | None:
        stmt = select(AdminAccessTicket).where(
            AdminAccessTicket.id == ticket_id,
            AdminAccessTicket.tenant_id == tenant_id,
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()
