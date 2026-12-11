import base64
import json
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.modules.ai.schemas import ReceiptExtractionResponse
from app.modules.finance.models import Category, PaymentMethod, TransactionKind
from app.modules.finance.repository import FinanceRepository
from app.modules.whatsapp_bot.nlu import extract_amount, extract_payment_method, match_category

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExtractedReceiptData:
    amount: Decimal | None
    competence_date: date | None
    payment_method: PaymentMethod | None
    matched_category: Category | None
    confidence: float
    provider: str
    notes: str | None = None


def _extract_date_from_text(text: str) -> date | None:
    dmy = re.search(r"\b(\d{2})/(\d{2})/(\d{4})\b", text)
    if dmy:
        try:
            return datetime.strptime(dmy.group(0), "%d/%m/%Y").date()
        except ValueError:
            pass
    ymd = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if ymd:
        try:
            return datetime.strptime(ymd.group(0), "%Y-%m-%d").date()
        except ValueError:
            pass
    return None


def _extract_printable_pdf_or_file_text(file_bytes: bytes, content_type: str, filename: str) -> str:
    parts = [re.sub(r"[_\-.]+", " ", filename or "")]
    if "pdf" in content_type.lower() or file_bytes.startswith(b"%PDF"):
        ascii_text = file_bytes.decode("latin-1", errors="ignore")
        # Extract literal strings inside PDF operators and readable tokens
        chunks = re.findall(r"[A-Za-zÀ-ÿ0-9R$,.:/\- ]{3,}", ascii_text)
        parts.extend(chunks[:200])
    return " ".join(parts)


class ReceiptExtractor(ABC):
    @abstractmethod
    async def extract(
        self,
        *,
        file_bytes: bytes,
        content_type: str,
        filename: str,
        categories: list[Category],
    ) -> ExtractedReceiptData:
        raise NotImplementedError


class HeuristicReceiptExtractor(ReceiptExtractor):
    """Zero-cost local extractor parsing filename hints and embedded PDF/text tokens."""

    async def extract(
        self,
        *,
        file_bytes: bytes,
        content_type: str,
        filename: str,
        categories: list[Category],
    ) -> ExtractedReceiptData:
        combined_text = _extract_printable_pdf_or_file_text(file_bytes, content_type, filename)
        amount = extract_amount(combined_text)
        payment_method = extract_payment_method(combined_text)
        comp_date = _extract_date_from_text(combined_text)
        category = match_category(combined_text, categories)

        if amount is not None and category is not None:
            confidence = 0.85
            notes = "Valor e categoria identificados automaticamente."
        elif amount is not None or category is not None or payment_method is not None:
            confidence = 0.60
            notes = "Extração parcial — revise os campos antes de salvar."
        else:
            confidence = 0.20
            notes = "Imagem sem texto legível no modo local; preencha manualmente."

        return ExtractedReceiptData(
            amount=amount,
            competence_date=comp_date,
            payment_method=payment_method,
            matched_category=category,
            confidence=confidence,
            provider="heuristic",
            notes=notes,
        )


class GeminiVisionExtractor(ReceiptExtractor):
    """Gemini Vision extractor using REST API with heuristic fallback on error."""

    async def extract(
        self,
        *,
        file_bytes: bytes,
        content_type: str,
        filename: str,
        categories: list[Category],
    ) -> ExtractedReceiptData:
        settings = get_settings()
        if not settings.AI_API_KEY:
            return await HeuristicReceiptExtractor().extract(
                file_bytes=file_bytes,
                content_type=content_type,
                filename=filename,
                categories=categories,
            )

        cat_names = ", ".join(c.name for c in categories)
        prompt = (
            "Extraia deste comprovante financeiro em JSON estrito sem markdown: "
            '{"amount": number|null, "competence_date": "YYYY-MM-DD"|null, '
            '"payment_method": "PIX"|"TRANSFER"|"CASH_ENVELOPE"|"CARD"|"OTHER"|null, '
            f'"category_name": string|null (escolha entre: {cat_names}), "confidence": number (0..1)}}.'
        )
        b64 = base64.b64encode(file_bytes).decode("ascii")
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{settings.AI_MODEL}:generateContent?key={settings.AI_API_KEY}"
        )
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": content_type, "data": b64}},
                    ]
                }
            ]
        }

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
                raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
                json_match = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
                parsed = json.loads(json_match.group(0) if json_match else raw_text)

            raw_amt = parsed.get("amount")
            amount = Decimal(str(raw_amt)).quantize(Decimal("0.01")) if raw_amt else None
            raw_date = parsed.get("competence_date")
            comp_date = date.fromisoformat(raw_date) if raw_date else None
            raw_pm = parsed.get("payment_method")
            pm = PaymentMethod(raw_pm) if raw_pm in PaymentMethod._value2member_map_ else None
            cat = match_category(parsed.get("category_name") or "", categories)
            conf = float(parsed.get("confidence") or 0.90)
            return ExtractedReceiptData(
                amount=amount,
                competence_date=comp_date,
                payment_method=pm,
                matched_category=cat,
                confidence=min(max(conf, 0.0), 1.0),
                provider="gemini",
                notes="Extraído via Gemini Vision.",
            )
        except (
            httpx.HTTPError,
            KeyError,
            IndexError,
            TypeError,
            ValueError,
            json.JSONDecodeError,
        ) as exc:
            logger.warning("Gemini extraction failed (%s); falling back to heuristic.", exc)
            return await HeuristicReceiptExtractor().extract(
                file_bytes=file_bytes,
                content_type=content_type,
                filename=filename,
                categories=categories,
            )


async def extract_receipt_for_tenant(
    db: AsyncSession,
    *,
    tenant_id: str,
    file_bytes: bytes,
    content_type: str,
    filename: str,
) -> ReceiptExtractionResponse:
    fin_repo = FinanceRepository(db)
    categories = await fin_repo.list_categories(
        tenant_id=tenant_id,
        kind=TransactionKind.INCOME,
        include_inactive=False,
    )
    settings = get_settings()

    if settings.AI_PROVIDER == "gemini" and settings.AI_API_KEY:
        extractor: ReceiptExtractor = GeminiVisionExtractor()
    else:
        extractor = HeuristicReceiptExtractor()

    result = await extractor.extract(
        file_bytes=file_bytes,
        content_type=content_type,
        filename=filename,
        categories=categories,
    )
    return ReceiptExtractionResponse(
        amount=result.amount,
        competence_date=result.competence_date,
        payment_method=result.payment_method.value if result.payment_method else None,
        category_id=result.matched_category.id if result.matched_category else None,
        category_name=result.matched_category.name if result.matched_category else None,
        confidence=result.confidence,
        provider=result.provider,
        notes=result.notes,
    )
