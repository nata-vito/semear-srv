from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class CategoryResponse(BaseModel):
    category_id: str
    name: str
    kind: str
    is_system: bool


class AttachmentResponse(BaseModel):
    attachment_id: str
    original_filename: str
    content_type: str
    size_bytes: int
    attachment_type: str
    download_url: str


class ContributionResponse(BaseModel):
    transaction_id: str
    category_id: str
    category_name: str
    amount: Decimal = Field(description="Valor em reais (BRL).")
    competence_date: date = Field(description="Data de competência do dízimo/oferta.")
    payment_method: str
    status: str = Field(description="PENDING, CONFIRMED ou REJECTED.")
    description: str | None = None
    rejection_reason: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    attachments: list[AttachmentResponse] = Field(default_factory=list)


class MonthlyEvolutionPoint(BaseModel):
    month: int = Field(ge=1, le=12)
    label: str
    confirmed_total: Decimal
    pending_total: Decimal
    total: Decimal


class CategoryBreakdownItem(BaseModel):
    category_name: str
    confirmed_total: Decimal
    pending_total: Decimal
    total: Decimal


class MemberEvolutionResponse(BaseModel):
    year: int
    total_confirmed: Decimal
    total_pending: Decimal
    current_month_total: Decimal
    contributions_count: int
    monthly_series: list[MonthlyEvolutionPoint]
    by_category: list[CategoryBreakdownItem]


# --- Admin (CHURCH_ADMIN) schemas ---


class CreateCategoryRequest(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    kind: Literal["INCOME", "EXPENSE"]


class ChurchMemberItemResponse(BaseModel):
    user_id: str
    full_name: str
    email: str
    phone: str | None = None
    congregation: str | None = None
    role: str


class AdminTransactionResponse(BaseModel):
    transaction_id: str
    kind: str
    category_id: str
    category_name: str
    member_user_id: str | None = None
    member_name: str | None = None
    member_email: str | None = None
    amount: Decimal
    competence_date: date
    payment_method: str
    status: str
    description: str | None = None
    rejection_reason: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    attachments: list[AttachmentResponse] = Field(default_factory=list)


class ReviewContributionRequest(BaseModel):
    decision: Literal["CONFIRMED", "REJECTED"]
    rejection_reason: str | None = Field(
        default=None,
        max_length=500,
        description="Motivo obrigatório caso a decisão seja REJECTED.",
    )


class BalanceSheetCategoryLine(BaseModel):
    category_name: str
    total: Decimal


class BalanceSheetResponse(BaseModel):
    year: int
    month: int
    opening_balance: Decimal
    total_income: Decimal
    total_expense: Decimal
    closing_balance: Decimal
    pending_income_total: Decimal
    pending_income_count: int
    is_closed: bool
    closed_at: datetime | None = None
    closing_notes: str | None = None
    income_by_category: list[BalanceSheetCategoryLine]
    expense_by_category: list[BalanceSheetCategoryLine]


class CloseMonthRequest(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    notes: str | None = Field(default=None, max_length=500)


class ChurchMonthlyEvolutionPoint(BaseModel):
    month: int = Field(ge=1, le=12)
    label: str
    income_total: Decimal
    expense_total: Decimal
    net_balance: Decimal


class ChurchEvolutionResponse(BaseModel):
    year: int
    total_income: Decimal
    total_expense: Decimal
    net_balance: Decimal
    pending_inflows_count: int
    pending_inflows_total: Decimal
    monthly_series: list[ChurchMonthlyEvolutionPoint]
