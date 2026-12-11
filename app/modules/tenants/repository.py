from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.tenants.models import CustomDomain, DomainVerificationStatus, Tenant


class TenantRepository:
    """Data-access layer for tenants and custom domains."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_active_by_verified_domain(self, domain: str) -> Tenant | None:
        stmt = (
            select(Tenant)
            .join(CustomDomain, CustomDomain.tenant_id == Tenant.id)
            .where(
                CustomDomain.domain == domain,
                CustomDomain.verification_status == DomainVerificationStatus.VERIFIED,
                Tenant.is_active.is_(True),
            )
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_slug(self, slug: str) -> Tenant | None:
        result = await self.db.execute(select(Tenant).where(Tenant.slug == slug))
        return result.scalar_one_or_none()

    async def get_domain(self, domain: str) -> CustomDomain | None:
        result = await self.db.execute(select(CustomDomain).where(CustomDomain.domain == domain))
        return result.scalar_one_or_none()

    async def list_active_churches(self) -> list[Tenant]:
        stmt = (
            select(Tenant)
            .options(selectinload(Tenant.domains))
            .where(Tenant.is_active.is_(True))
            .order_by(Tenant.created_at.desc())
        )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())
