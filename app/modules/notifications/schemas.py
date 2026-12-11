from datetime import datetime

from pydantic import BaseModel


class NotificationItemResponse(BaseModel):
    notification_id: str
    kind: str
    title: str
    body: str
    link_path: str | None = None
    is_read: bool
    read_at: datetime | None = None
    whatsapp_dispatched: bool
    created_at: datetime


class NotificationListResponse(BaseModel):
    unread_count: int
    items: list[NotificationItemResponse]
