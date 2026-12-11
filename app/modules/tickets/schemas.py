from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class AdminTicketItemResponse(BaseModel):
    ticket_id: str
    tenant_id: str
    status: str
    requested_role: str
    justification: str | None = None
    requester_user_id: str
    requester_name: str
    requester_email: str
    requester_phone: str | None = None
    requester_congregation: str | None = None
    review_notes: str | None = None
    reviewed_by_user_id: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime


class CreateAdminTicketRequest(BaseModel):
    justification: str = Field(
        min_length=5,
        max_length=500,
        description="Cargo ou justificativa para solicitar acesso administrativo na igreja.",
    )


class ReviewTicketRequest(BaseModel):
    decision: Literal["APPROVED", "REJECTED"] = Field(
        description="Decisão do administrador: APPROVED (promove a CHURCH_ADMIN) ou REJECTED.",
    )
    review_notes: str | None = Field(
        default=None,
        max_length=500,
        description="Observação ou motivo da aprovação/rejeição.",
    )
