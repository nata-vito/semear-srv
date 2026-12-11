from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field


class ReceiptExtractionResponse(BaseModel):
    amount: Decimal | None = None
    competence_date: date | None = None
    payment_method: str | None = None
    category_id: str | None = None
    category_name: str | None = None
    confidence: float = 0.0
    provider: str
    model: str | None = None
    notes: str | None = None


class AIStatusResponse(BaseModel):
    enabled: bool
    provider: str
    model: str | None = None
    configured: bool
    supported_providers: list[str] = Field(default_factory=list)
