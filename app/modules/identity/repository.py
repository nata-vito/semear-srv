from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.identity.models import TenantMembership, User
from app.modules.tickets.models import AdminAccessTicket, TicketStatus


class IdentityRepository:
    """Data-access layer for users and tenant memberships."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_user_by_google_sub(self, google_sub: str) -> User | None:
        result = await self.db.execute(select(User).where(User.google_sub == google_sub))
        return result.scalar_one_or_none()

    async def get_user_by_email(self, email: str) -> User | None:
        result = await self.db.execute(select(User).where(User.email == email.lower()))
        return result.scalar_one_or_none()

    async def get_membership(self, tenant_id: str, user_id: str) -> TenantMembership | None:
        stmt = select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_pending_admin_ticket(
        self,
        tenant_id: str,
        user_id: str,
    ) -> AdminAccessTicket | None:
        stmt = select(AdminAccessTicket).where(
            AdminAccessTicket.tenant_id == tenant_id,
            AdminAccessTicket.requester_user_id == user_id,
            AdminAccessTicket.status == TicketStatus.PENDING,
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_latest_admin_ticket(
        self,
        tenant_id: str,
        user_id: str,
    ) -> AdminAccessTicket | None:
        stmt = (
            select(AdminAccessTicket)
            .where(
                AdminAccessTicket.tenant_id == tenant_id,
                AdminAccessTicket.requester_user_id == user_id,
            )
            .order_by(AdminAccessTicket.created_at.desc())
            .limit(1)
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()
