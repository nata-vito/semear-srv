from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_membership, get_current_tenant, get_current_user
from app.modules.identity.models import TenantMembership, User
from app.modules.notifications.schemas import NotificationItemResponse, NotificationListResponse
from app.modules.notifications.service import (
    list_my_notifications,
    mark_all_notifications_read,
    mark_notification_read,
)
from app.modules.tenants.models import Tenant

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get(
    "/me",
    response_model=NotificationListResponse,
    operation_id="notifications_list_mine",
    summary="Lista notificações in-app do usuário autenticado na igreja",
)
async def list_my_notifications_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    user: Annotated[User, Depends(get_current_user)],
    _membership: Annotated[TenantMembership, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> NotificationListResponse:
    return await list_my_notifications(
        db=db,
        tenant_id=tenant.id,
        user_id=user.id,
        limit=limit,
    )


@router.post(
    "/{notification_id}/read",
    response_model=NotificationItemResponse,
    operation_id="notifications_mark_read",
    summary="Marca uma notificação específica como lida",
)
async def mark_notification_read_endpoint(
    notification_id: str,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    user: Annotated[User, Depends(get_current_user)],
    _membership: Annotated[TenantMembership, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> NotificationItemResponse:
    return await mark_notification_read(
        db=db,
        tenant_id=tenant.id,
        user_id=user.id,
        notification_id=notification_id,
    )


@router.post(
    "/me/read-all",
    operation_id="notifications_mark_all_read",
    summary="Marca todas as notificações do usuário como lidas",
)
async def mark_all_notifications_read_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    user: Annotated[User, Depends(get_current_user)],
    _membership: Annotated[TenantMembership, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    return await mark_all_notifications_read(
        db=db,
        tenant_id=tenant.id,
        user_id=user.id,
    )
