from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import DomainException
from app.modules.identity.models import TenantMembership, TenantRole, User
from app.modules.notifications.models import Notification
from app.modules.notifications.schemas import NotificationItemResponse, NotificationListResponse
from app.modules.whatsapp_bot.meta_client import send_meta_reply
from app.modules.whatsapp_bot.schemas import BotReply


def _map_notification(n: Notification) -> NotificationItemResponse:
    return NotificationItemResponse(
        notification_id=n.id,
        kind=n.kind,
        title=n.title,
        body=n.body,
        link_path=n.link_path,
        is_read=n.is_read,
        read_at=n.read_at,
        whatsapp_dispatched=n.whatsapp_dispatched,
        created_at=n.created_at,
    )


async def notify_user(
    db: AsyncSession,
    *,
    tenant_id: str,
    recipient_user_id: str,
    kind: str,
    title: str,
    body: str,
    link_path: str | None = None,
    recipient_phone: str | None = None,
) -> Notification:
    sent_whatsapp = False
    phone_to_use = recipient_phone
    if phone_to_use is None:
        user_res = await db.execute(select(User.phone).where(User.id == recipient_user_id))
        phone_to_use = user_res.scalar_one_or_none()

    if phone_to_use:
        sent_whatsapp = await send_meta_reply(
            phone_to_use,
            BotReply(text=f"🔔 *{title}*\n{body}"),
        )

    item = Notification(
        tenant_id=tenant_id,
        recipient_user_id=recipient_user_id,
        kind=kind,
        title=title[:160],
        body=body,
        link_path=link_path,
        is_read=False,
        whatsapp_dispatched=sent_whatsapp,
    )
    db.add(item)
    return item


async def notify_church_admins(
    db: AsyncSession,
    *,
    tenant_id: str,
    kind: str,
    title: str,
    body: str,
    link_path: str | None = None,
) -> int:
    stmt = (
        select(User.id, User.phone)
        .join(TenantMembership, TenantMembership.user_id == User.id)
        .where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.role == TenantRole.CHURCH_ADMIN,
            TenantMembership.is_active.is_(True),
            User.is_active.is_(True),
        )
    )
    res = await db.execute(stmt)
    admins = res.all()
    for admin_id, phone in admins:
        await notify_user(
            db,
            tenant_id=tenant_id,
            recipient_user_id=admin_id,
            kind=kind,
            title=title,
            body=body,
            link_path=link_path,
            recipient_phone=phone,
        )
    return len(admins)


async def list_my_notifications(
    db: AsyncSession,
    *,
    tenant_id: str,
    user_id: str,
    limit: int = 30,
) -> NotificationListResponse:
    unread_stmt = select(func.count(Notification.id)).where(
        Notification.tenant_id == tenant_id,
        Notification.recipient_user_id == user_id,
        Notification.is_read.is_(False),
    )
    unread_count = int((await db.execute(unread_stmt)).scalar_one() or 0)

    items_stmt = (
        select(Notification)
        .where(
            Notification.tenant_id == tenant_id,
            Notification.recipient_user_id == user_id,
        )
        .order_by(Notification.created_at.desc())
        .limit(limit)
    )
    rows = (await db.execute(items_stmt)).scalars().all()
    return NotificationListResponse(
        unread_count=unread_count,
        items=[_map_notification(n) for n in rows],
    )


async def mark_notification_read(
    db: AsyncSession,
    *,
    tenant_id: str,
    user_id: str,
    notification_id: str,
) -> NotificationItemResponse:
    res = await db.execute(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.tenant_id == tenant_id,
            Notification.recipient_user_id == user_id,
        )
    )
    notif = res.scalar_one_or_none()
    if notif is None:
        raise DomainException(
            message="Notificação não encontrada.",
            code="NOTIFICATION_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    if not notif.is_read:
        notif.is_read = True
        notif.read_at = datetime.now(UTC)
        await db.commit()
    return _map_notification(notif)


async def mark_all_notifications_read(
    db: AsyncSession,
    *,
    tenant_id: str,
    user_id: str,
) -> dict:
    now = datetime.now(UTC)
    await db.execute(
        update(Notification)
        .where(
            Notification.tenant_id == tenant_id,
            Notification.recipient_user_id == user_id,
            Notification.is_read.is_(False),
        )
        .values(is_read=True, read_at=now)
    )
    await db.commit()
    return {"status": "ok"}
