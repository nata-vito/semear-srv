from datetime import datetime

from pydantic import BaseModel


class AuditLogItemResponse(BaseModel):
    log_id: str
    action: str
    entity_type: str
    entity_id: str
    actor_user_id: str | None = None
    actor_name: str | None = None
    actor_email: str | None = None
    before_data: dict | None = None
    after_data: dict | None = None
    created_at: datetime
