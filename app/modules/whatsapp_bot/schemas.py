from datetime import datetime

from pydantic import BaseModel, Field


class BotActionOption(BaseModel):
    id: str
    title: str
    description: str | None = None


class BotReply(BaseModel):
    text: str
    buttons: list[BotActionOption] = Field(default_factory=list)
    list_title: str | None = None
    list_items: list[BotActionOption] = Field(default_factory=list)


class SimulatorTurnResponse(BaseModel):
    phone_e164: str
    resolved_tenant_id: str | None = None
    resolved_tenant_name: str | None = None
    resolved_role: str | None = None
    session_state: str
    queued_media_count: int = 0
    replies: list[BotReply] = Field(default_factory=list)
    created_transaction_id: str | None = None


class WhatsAppLogItemResponse(BaseModel):
    log_id: str
    phone_e164: str
    direction: str
    message_type: str
    content_text: str | None = None
    interactive_payload: dict | None = None
    created_at: datetime


class WhatsAppBotStatusResponse(BaseModel):
    mode: str
    display_number: str
    webhook_path: str
    active_sessions_count: int
    queued_media_count: int
    messages_count: int
    tenant_name: str


class ProactiveSummaryResponse(BaseModel):
    tenant_name: str
    period_label: str
    message_text: str
    recipients_count: int
    dispatched_via_meta: int
    recipients: list[str]
