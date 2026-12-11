from datetime import date
from decimal import Decimal

from pydantic import BaseModel


class ReceiptExtractionResponse(BaseModel):
    amount: Decimal | None = None
    competence_date: date | None = None
    payment_method: str | None = None
    category_id: str | None = None
    category_name: str | None = None
    confidence: float = 0.0
    provider: str
    notes: str | None = None
