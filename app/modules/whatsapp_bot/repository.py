from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.identity.models import TenantMembership, TenantRole, User
from app.modules.tenants.models import Tenant
from app.modules.whatsapp_bot.models import (
    MessageDirection,
    PendingMediaStatus,
    SessionState,
    WhatsAppMessageLog,
    WhatsAppPendingMedia,
    WhatsAppSession,
)


def brazil_phone_candidates(phone_e164: str) -> list[str]:
    """Generate exact E.164 phone plus Brazilian 9th-digit variant (+55XX9... <-> +55XX...)."""
    candidates = [phone_e164]
    if phone_e164.startswith("+55"):
        digits = phone_e164[3:]
        if len(digits) == 11 and digits[2] == "9":
            candidates.append(f"+55{digits[:2]}{digits[3:]}")
        elif len(digits) == 10:
            candidates.append(f"+55{digits[:2]}9{digits[2:]}")
    return candidates


class WhatsAppBotRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def find_memberships_by_phone(
        self,
        phone_e164: str,
    ) -> list[tuple[User, TenantMembership, Tenant]]:
        candidates = brazil_phone_candidates(phone_e164)
        stmt = (
            select(User, TenantMembership, Tenant)
            .join(TenantMembership, TenantMembership.user_id == User.id)
            .join(Tenant, Tenant.id == TenantMembership.tenant_id)
            .where(
                User.phone.in_(candidates),
                User.is_active.is_(True),
                TenantMembership.is_active.is_(True),
                Tenant.is_active.is_(True),
            )
            .order_by(Tenant.name.asc())
        )
        res = await self.db.execute(stmt)
        return [(row[0], row[1], row[2]) for row in res.all()]

    async def get_or_create_session(self, phone_e164: str) -> WhatsAppSession:
        stmt = select(WhatsAppSession).where(WhatsAppSession.phone_e164 == phone_e164)
        res = await self.db.execute(stmt)
        session = res.scalar_one_or_none()
        if session is not None:
            return session

        session = WhatsAppSession(
            phone_e164=phone_e164,
            state=SessionState.IDLE,
            context_data={},
            last_interaction_at=datetime.now(UTC),
        )
        self.db.add(session)
        await self.db.flush()
        return session

    async def has_processed_message(self, external_message_id: str) -> bool:
        log_res = await self.db.execute(
            select(WhatsAppMessageLog.id).where(
                WhatsAppMessageLog.external_message_id == external_message_id
            )
        )
        if log_res.scalar_one_or_none() is not None:
            return True

        media_res = await self.db.execute(
            select(WhatsAppPendingMedia.id).where(
                WhatsAppPendingMedia.external_message_id == external_message_id
            )
        )
        return media_res.scalar_one_or_none() is not None

    async def enqueue_media(
        self,
        *,
        session_id: str,
        tenant_id: str | None,
        external_message_id: str,
        storage_key: str,
        original_filename: str,
        content_type: str,
        size_bytes: int,
        caption: str | None,
    ) -> WhatsAppPendingMedia:
        item = WhatsAppPendingMedia(
            session_id=session_id,
            tenant_id=tenant_id,
            external_message_id=external_message_id,
            storage_key=storage_key,
            original_filename=original_filename,
            content_type=content_type,
            size_bytes=size_bytes,
            caption=caption,
            status=PendingMediaStatus.QUEUED,
        )
        self.db.add(item)
        await self.db.flush()
        return item

    async def list_queued_media(self, session_id: str) -> list[WhatsAppPendingMedia]:
        stmt = (
            select(WhatsAppPendingMedia)
            .where(
                WhatsAppPendingMedia.session_id == session_id,
                WhatsAppPendingMedia.status == PendingMediaStatus.QUEUED,
            )
            .order_by(WhatsAppPendingMedia.created_at.asc())
        )
        res = await self.db.execute(stmt)
        return list(res.scalars().all())

    async def get_pending_media(self, media_id: str) -> WhatsAppPendingMedia | None:
        res = await self.db.execute(
            select(WhatsAppPendingMedia).where(WhatsAppPendingMedia.id == media_id)
        )
        return res.scalar_one_or_none()

    async def log_message(
        self,
        *,
        tenant_id: str | None,
        phone_e164: str,
        direction: MessageDirection,
        message_type: str,
        content_text: str | None,
        external_message_id: str | None = None,
        interactive_payload: dict | None = None,
    ) -> WhatsAppMessageLog:
        entry = WhatsAppMessageLog(
            tenant_id=tenant_id,
            phone_e164=phone_e164,
            direction=direction,
            message_type=message_type,
            external_message_id=external_message_id,
            content_text=content_text,
            interactive_payload=interactive_payload,
        )
        self.db.add(entry)
        await self.db.flush()
        return entry

    async def list_logs_for_tenant(
        self,
        tenant_id: str,
        limit: int = 50,
    ) -> list[WhatsAppMessageLog]:
        stmt = (
            select(WhatsAppMessageLog)
            .where(WhatsAppMessageLog.tenant_id == tenant_id)
            .order_by(WhatsAppMessageLog.created_at.desc())
            .limit(limit)
        )
        res = await self.db.execute(stmt)
        return list(res.scalars().all())

    async def get_status_counts_for_tenant(self, tenant_id: str) -> tuple[int, int, int]:
        sess_res = await self.db.execute(
            select(func.count(WhatsAppSession.id)).where(
                WhatsAppSession.active_tenant_id == tenant_id
            )
        )
        media_res = await self.db.execute(
            select(func.count(WhatsAppPendingMedia.id)).where(
                WhatsAppPendingMedia.tenant_id == tenant_id,
                WhatsAppPendingMedia.status == PendingMediaStatus.QUEUED,
            )
        )
        msg_res = await self.db.execute(
            select(func.count(WhatsAppMessageLog.id)).where(
                WhatsAppMessageLog.tenant_id == tenant_id
            )
        )
        return (
            int(sess_res.scalar_one() or 0),
            int(media_res.scalar_one() or 0),
            int(msg_res.scalar_one() or 0),
        )

    async def list_admin_users_with_phone(
        self,
        tenant_id: str,
    ) -> list[tuple[User, TenantMembership]]:
        stmt = (
            select(User, TenantMembership)
            .join(TenantMembership, TenantMembership.user_id == User.id)
            .where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.role == TenantRole.CHURCH_ADMIN,
                TenantMembership.is_active.is_(True),
                User.is_active.is_(True),
                User.phone.is_not(None),
            )
        )
        res = await self.db.execute(stmt)
        return [(row[0], row[1]) for row in res.all()]
