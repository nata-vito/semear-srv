from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class CategoryResponse(BaseModel):
    category_id: str
    name: str
    kind: str
    is_system: bool
    is_active: bool = True
    subject_to_tithe_of_tithes: bool = False
    sort_order: int = 0
    monthly_budget_limit: Decimal | None = None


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
    status: str = Field(description="PENDING, CONFIRMED, REJECTED ou REVERSED.")
    description: str | None = None
    congregation: str | None = None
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
    subject_to_tithe_of_tithes: bool = False
    sort_order: int = Field(default=0, ge=0, le=9999)
    monthly_budget_limit: Decimal | None = Field(default=None, gt=Decimal(0))


class UpdateCategoryRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=100)
    subject_to_tithe_of_tithes: bool | None = None
    sort_order: int | None = Field(default=None, ge=0, le=9999)
    is_active: bool | None = None
    monthly_budget_limit: Decimal | None = Field(default=None, ge=Decimal(0))


class ChurchMemberItemResponse(BaseModel):
    user_id: str
    full_name: str
    email: str
    phone: str | None = None
    congregation: str | None = None
    role: str


class UpdateChurchMemberRequest(BaseModel):
    phone: str | None = Field(default=None, max_length=30)
    congregation: str | None = Field(default=None, max_length=120)
    role: Literal["MEMBER", "CHURCH_ADMIN"] | None = None


class ReverseTransactionRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


class AnnualReceiptResponse(BaseModel):
    church_name: str
    church_cnpj: str | None = None
    church_city: str | None = None
    church_state: str | None = None
    church_logo_url: str | None = None
    primary_color: str
    member_name: str
    member_email: str
    member_phone: str | None = None
    member_congregation: str | None = None
    year: int
    issued_at: datetime
    receipt_code: str
    total_confirmed: Decimal
    contributions_count: int
    by_category: list[CategoryBreakdownItem]
    monthly_series: list[MonthlyEvolutionPoint]
    contributions: list[ContributionResponse]


class MemberReportResponse(BaseModel):
    member: ChurchMemberItemResponse
    evolution: MemberEvolutionResponse
    contributions: list[ContributionResponse]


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
    congregation: str | None = None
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


class BatchApproveInflowsRequest(BaseModel):
    mode: Literal["SELECTED", "FILTERED"] = "FILTERED"
    transaction_ids: list[str] | None = None
    year: int | None = Field(default=None, ge=2000, le=2100)
    month: int | None = Field(default=None, ge=1, le=12)
    search: str | None = None


class BatchApproveInflowsResponse(BaseModel):
    confirmed_count: int
    confirmed_total: Decimal
    skipped_closed_period_count: int


class BalanceSheetCategoryLine(BaseModel):
    category_name: str
    total: Decimal


class TitheOfTithesSummary(BaseModel):
    enabled: bool
    rate: Decimal
    base_amount: Decimal
    calculated_amount: Decimal
    transferred_amount: Decimal
    remaining_amount: Decimal


class BalanceSheetResponse(BaseModel):
    year: int
    month: int
    congregation: str | None = None
    opening_balance: Decimal
    total_income: Decimal
    total_expense: Decimal
    closing_balance: Decimal
    pending_income_total: Decimal
    pending_income_count: int
    is_closed: bool
    closed_at: datetime | None = None
    closing_notes: str | None = None
    tithe_of_tithes: TitheOfTithesSummary
    income_by_category: list[BalanceSheetCategoryLine]
    expense_by_category: list[BalanceSheetCategoryLine]


class CloseMonthRequest(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    notes: str | None = Field(default=None, max_length=500)


class CreateTitheTransferRequest(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    amount: Decimal | None = Field(default=None, gt=Decimal(0))
    payment_method: Literal["PIX", "TRANSFER", "CASH_ENVELOPE", "CARD", "OTHER"] = "PIX"
    description: str | None = Field(default=None, max_length=500)


class AnnualMonthSummary(BaseModel):
    month: int = Field(ge=1, le=12)
    label: str
    income_total: Decimal
    expense_total: Decimal
    net_balance: Decimal
    tithe_of_tithes_base: Decimal
    tithe_of_tithes_amount: Decimal
    is_closed: bool


class AnnualBalanceSheetResponse(BaseModel):
    year: int
    opening_balance: Decimal
    total_income: Decimal
    total_expense: Decimal
    closing_balance: Decimal
    tithe_of_tithes_enabled: bool
    tithe_of_tithes_base_total: Decimal
    tithe_of_tithes_calculated_total: Decimal
    tithe_of_tithes_transferred_total: Decimal
    tithe_of_tithes_remaining_total: Decimal
    closed_months_count: int
    monthly_breakdown: list[AnnualMonthSummary]
    income_by_category: list[BalanceSheetCategoryLine]
    expense_by_category: list[BalanceSheetCategoryLine]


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
