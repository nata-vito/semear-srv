from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class CreateRecurringBillRequest(BaseModel):
    category_id: str
    title: str = Field(min_length=2, max_length=160)
    expected_amount: Decimal = Field(gt=Decimal(0))
    due_day: int = Field(ge=1, le=31)
    congregation: str | None = Field(default=None, max_length=120)
    payment_method: Literal["PIX", "TRANSFER", "CASH_ENVELOPE", "CARD", "OTHER"] = "PIX"
    notes: str | None = Field(default=None, max_length=300)


class UpdateRecurringBillRequest(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=160)
    expected_amount: Decimal | None = Field(default=None, gt=Decimal(0))
    due_day: int | None = Field(default=None, ge=1, le=31)
    congregation: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=300)
    is_active: bool | None = None


class PayRecurringBillRequest(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    amount: Decimal | None = Field(default=None, gt=Decimal(0))
    competence_date: date | None = None


class RecurringBillResponse(BaseModel):
    bill_id: str
    category_id: str
    category_name: str
    title: str
    expected_amount: Decimal
    due_day: int
    congregation: str | None = None
    payment_method: str
    notes: str | None = None
    is_active: bool
    last_paid_year: int | None = None
    last_paid_month: int | None = None
    last_transaction_id: str | None = None
    period_status: Literal["PAID", "OVERDUE", "DUE_SOON", "UPCOMING"]


class CategoryBudgetItemResponse(BaseModel):
    category_id: str
    category_name: str
    monthly_budget_limit: Decimal | None = None
    spent_amount: Decimal
    remaining_amount: Decimal | None = None
    usage_percent: Decimal
    alert_level: Literal["OK", "WARNING", "EXCEEDED", "UNLIMITED"]


class BankStatementLineResponse(BaseModel):
    line_id: str
    posted_date: date
    amount: Decimal
    description: str
    fit_id: str | None = None
    status: str
    matched_transaction_id: str | None = None
    match_score: int | None = None
    suggested_transaction_summary: str | None = None
    suggested_member_name: str | None = None
    suggested_tx_status: str | None = None
    reconciled_at: datetime | None = None


class BankStatementImportSummaryResponse(BaseModel):
    import_id: str
    filename: str
    file_format: str
    total_lines: int
    matched_lines: int
    created_at: datetime


class BankStatementImportDetailResponse(BaseModel):
    summary: BankStatementImportSummaryResponse
    lines: list[BankStatementLineResponse]


class ReconcileLineRequest(BaseModel):
    transaction_id: str
    confirm_pending: bool = True
