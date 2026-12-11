import base64
import json
import logging
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.logging import emit_log
from app.modules.ai.schemas import AIStatusResponse, ReceiptExtractionResponse
from app.modules.finance.models import Category, PaymentMethod, TransactionKind
from app.modules.finance.repository import FinanceRepository
from app.modules.whatsapp_bot.nlu import extract_amount, extract_payment_method, match_category

logger = logging.getLogger(__name__)

SUPPORTED_AI_PROVIDERS: tuple[str, ...] = (
    "heuristic",
    "openai",
    "claude",
    "gemini",
    "openai_compatible",
)


@dataclass(frozen=True)
class ExtractedReceiptData:
    amount: Decimal | None
    competence_date: date | None
    payment_method: PaymentMethod | None
    matched_category: Category | None
    confidence: float
    provider: str
    model: str | None = None
    notes: str | None = None


def _is_pdf(content_type: str, file_bytes: bytes) -> bool:
    return "pdf" in (content_type or "").lower() or file_bytes.startswith(b"%PDF")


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
    if _is_pdf(content_type, file_bytes):
        ascii_text = file_bytes.decode("latin-1", errors="ignore")
        chunks = re.findall(r"[A-Za-zÀ-ÿ0-9R$,.:/\- ]{3,}", ascii_text)
        parts.extend(chunks[:200])
    return " ".join(parts)


def _parse_decimal_amount(raw_amt: object) -> Decimal | None:
    if raw_amt is None or isinstance(raw_amt, bool):
        return None
    if isinstance(raw_amt, (int, float, Decimal)):
        try:
            val = Decimal(str(raw_amt)).quantize(Decimal("0.01"))
            return val if val.is_finite() and val > 0 else None
        except (InvalidOperation, ValueError):
            return None

    cleaned = re.sub(r"[R$\s]", "", str(raw_amt).strip())
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")

    try:
        val = Decimal(cleaned).quantize(Decimal("0.01"))
        return val if val.is_finite() and val > 0 else None
    except (InvalidOperation, ValueError):
        return None


def _build_receipt_extraction_prompt(categories: list[Category]) -> str:
    cat_names = ", ".join(c.name for c in categories) or "Dízimo, Oferta"
    return (
        "Extraia deste comprovante financeiro em JSON estrito sem markdown: "
        '{"amount": number|null, "competence_date": "YYYY-MM-DD"|null, '
        '"payment_method": "PIX"|"TRANSFER"|"CASH_ENVELOPE"|"CARD"|"OTHER"|null, '
        f'"category_name": string|null (escolha entre: {cat_names}), "confidence": number (0..1)}}.'
    )


def _parse_llm_receipt_json(
    raw_text: str,
    *,
    categories: list[Category],
    provider: str,
    model: str,
) -> ExtractedReceiptData:
    cleaned = re.sub(r"```(?:json)?\s*|\s*```", "", raw_text or "", flags=re.IGNORECASE).strip()
    json_match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    parsed = json.loads(json_match.group(0) if json_match else cleaned)
    if not isinstance(parsed, dict):
        raise TypeError("LLM response JSON must be an object")

    amount = _parse_decimal_amount(parsed.get("amount"))

    comp_date: date | None = None
    raw_date = parsed.get("competence_date")
    if isinstance(raw_date, str) and raw_date.strip():
        try:
            comp_date = date.fromisoformat(raw_date.strip()[:10])
        except ValueError:
            comp_date = None

    pm: PaymentMethod | None = None
    raw_pm = parsed.get("payment_method")
    if isinstance(raw_pm, str):
        pm_norm = raw_pm.strip().upper()
        if pm_norm in PaymentMethod._value2member_map_:
            pm = PaymentMethod(pm_norm)

    cat = match_category(str(parsed.get("category_name") or ""), categories)

    try:
        conf = float(parsed.get("confidence") if parsed.get("confidence") is not None else 0.90)
    except (TypeError, ValueError):
        conf = 0.85

    return ExtractedReceiptData(
        amount=amount,
        competence_date=comp_date,
        payment_method=pm,
        matched_category=cat,
        confidence=min(max(conf, 0.0), 1.0),
        provider=provider,
        model=model,
        notes=f"Extraído via {provider} ({model}).",
    )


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
            model=None,
            notes=notes,
        )


class BaseLLMReceiptExtractor(ReceiptExtractor, ABC):
    """Shared template for REST-based multimodal LLM receipt extractors."""

    provider_name: str
    default_model: str
    default_base_url: str

    def resolve_model(self, settings: Settings) -> str:
        return settings.AI_MODEL.strip() or self.default_model

    def resolve_base_url(self, settings: Settings) -> str:
        return (settings.AI_BASE_URL.strip() or self.default_base_url).rstrip("/")

    @abstractmethod
    async def _invoke_provider(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str,
        model: str,
        prompt: str,
        file_bytes: bytes,
        content_type: str,
        filename: str,
    ) -> str:
        raise NotImplementedError

    async def extract(
        self,
        *,
        file_bytes: bytes,
        content_type: str,
        filename: str,
        categories: list[Category],
    ) -> ExtractedReceiptData:
        settings = get_settings()
        api_key = settings.AI_API_KEY.strip()
        if not api_key:
            return await HeuristicReceiptExtractor().extract(
                file_bytes=file_bytes,
                content_type=content_type,
                filename=filename,
                categories=categories,
            )

        model = self.resolve_model(settings)
        base_url = self.resolve_base_url(settings)
        prompt = _build_receipt_extraction_prompt(categories)
        start = time.perf_counter()

        try:
            async with httpx.AsyncClient(timeout=settings.AI_TIMEOUT_SECONDS) as client:
                raw_text = await self._invoke_provider(
                    client=client,
                    base_url=base_url,
                    api_key=api_key,
                    model=model,
                    prompt=prompt,
                    file_bytes=file_bytes,
                    content_type=content_type,
                    filename=filename,
                )
            parsed = _parse_llm_receipt_json(
                raw_text,
                categories=categories,
                provider=self.provider_name,
                model=model,
            )
            emit_log(
                "ai.extract.ok",
                category="ai",
                provider=self.provider_name,
                model=model,
                duration_ms=round((time.perf_counter() - start) * 1000, 2),
                confidence=parsed.confidence,
                has_amount=parsed.amount is not None,
                has_category=parsed.matched_category is not None,
            )
            return parsed
        except (
            httpx.HTTPError,
            KeyError,
            IndexError,
            TypeError,
            ValueError,
            json.JSONDecodeError,
        ) as exc:
            http_status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            emit_log(
                "ai.extract.fallback",
                level="WARNING",
                category="ai",
                provider=self.provider_name,
                model=model,
                duration_ms=round((time.perf_counter() - start) * 1000, 2),
                error_type=type(exc).__name__,
                http_status=http_status,
                fallback="heuristic",
            )
            logger.warning(
                "%s extraction failed (%s); falling back to heuristic.",
                self.provider_name,
                type(exc).__name__,
            )
            return await HeuristicReceiptExtractor().extract(
                file_bytes=file_bytes,
                content_type=content_type,
                filename=filename,
                categories=categories,
            )


class OpenAIVisionExtractor(BaseLLMReceiptExtractor):
    """OpenAI & OpenAI-compatible Vision/Document extractor via Chat Completions API."""

    provider_name = "openai"
    default_model = "gpt-4o-mini"
    default_base_url = "https://api.openai.com/v1"

    def __init__(self, *, provider_alias: str | None = None) -> None:
        if provider_alias:
            self.provider_name = provider_alias

    async def _invoke_provider(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str,
        model: str,
        prompt: str,
        file_bytes: bytes,
        content_type: str,
        filename: str,
    ) -> str:
        b64 = base64.b64encode(file_bytes).decode("ascii")
        media_mime = content_type or ("application/pdf" if _is_pdf(content_type, file_bytes) else "image/png")
        if _is_pdf(media_mime, file_bytes):
            attachment_block: dict = {
                "type": "file",
                "file": {
                    "filename": filename or "comprovante.pdf",
                    "file_data": f"data:application/pdf;base64,{b64}",
                },
            }
        else:
            attachment_block = {
                "type": "image_url",
                "image_url": {"url": f"data:{media_mime};base64,{b64}"},
            }

        url = f"{base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}"}
        payload = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        attachment_block,
                    ],
                }
            ],
        }
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        if isinstance(content, list):
            return "\n".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        return str(content)


class ClaudeVisionExtractor(BaseLLMReceiptExtractor):
    """Anthropic Claude Vision/PDF extractor via Messages API."""

    provider_name = "claude"
    default_model = "claude-3-5-haiku-latest"
    default_base_url = "https://api.anthropic.com"

    async def _invoke_provider(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str,
        model: str,
        prompt: str,
        file_bytes: bytes,
        content_type: str,
        filename: str,
    ) -> str:
        b64 = base64.b64encode(file_bytes).decode("ascii")
        is_pdf = _is_pdf(content_type, file_bytes)
        media_block = (
            {
                "type": "document",
                "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": b64,
                },
            }
            if is_pdf
            else {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": content_type or "image/png",
                    "data": b64,
                },
            }
        )

        url = f"{base_url}/v1/messages"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        payload = {
            "model": model,
            "max_tokens": 512,
            "temperature": 0,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        media_block,
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        blocks = data["content"]
        return "\n".join(
            block.get("text", "")
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        )


class GeminiVisionExtractor(BaseLLMReceiptExtractor):
    """Google Gemini Vision/PDF extractor via Generative Language REST API."""

    provider_name = "gemini"
    default_model = "gemini-2.0-flash"
    default_base_url = "https://generativelanguage.googleapis.com"

    async def _invoke_provider(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str,
        model: str,
        prompt: str,
        file_bytes: bytes,
        content_type: str,
        filename: str,
    ) -> str:
        b64 = base64.b64encode(file_bytes).decode("ascii")
        media_mime = content_type or ("application/pdf" if _is_pdf(content_type, file_bytes) else "image/png")
        url = f"{base_url}/v1beta/models/{model}:generateContent"
        headers = {"x-goog-api-key": api_key}
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": media_mime, "data": b64}},
                    ]
                }
            ],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
            },
        }
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        return str(data["candidates"][0]["content"]["parts"][0]["text"])


EXTRACTOR_REGISTRY: dict[str, type[ReceiptExtractor]] = {
    "heuristic": HeuristicReceiptExtractor,
    "noop": HeuristicReceiptExtractor,
    "openai": OpenAIVisionExtractor,
    "openai_compatible": OpenAIVisionExtractor,
    "claude": ClaudeVisionExtractor,
    "anthropic": ClaudeVisionExtractor,
    "gemini": GeminiVisionExtractor,
    "google": GeminiVisionExtractor,
}


def get_receipt_extractor(provider: str | None = None) -> ReceiptExtractor:
    settings = get_settings()
    if provider is None and not settings.AI_ENABLED:
        return HeuristicReceiptExtractor()
    raw_provider = (provider if provider is not None else settings.AI_PROVIDER) or "heuristic"
    normalized = raw_provider.strip().lower()
    extractor_cls = EXTRACTOR_REGISTRY.get(normalized)
    if extractor_cls is None:
        logger.warning("Unknown AI_PROVIDER=%r; defaulting to heuristic extractor.", normalized)
        return HeuristicReceiptExtractor()
    if normalized == "openai_compatible":
        return OpenAIVisionExtractor(provider_alias="openai_compatible")
    return extractor_cls()


def get_ai_status() -> AIStatusResponse:
    settings = get_settings()
    extractor = get_receipt_extractor(settings.AI_PROVIDER)
    if isinstance(extractor, BaseLLMReceiptExtractor):
        return AIStatusResponse(
            enabled=settings.AI_ENABLED,
            provider=extractor.provider_name,
            model=extractor.resolve_model(settings),
            configured=bool(settings.AI_API_KEY.strip()),
            supported_providers=list(SUPPORTED_AI_PROVIDERS),
        )
    return AIStatusResponse(
        enabled=settings.AI_ENABLED,
        provider="heuristic",
        model=None,
        configured=True,
        supported_providers=list(SUPPORTED_AI_PROVIDERS),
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
    extractor = get_receipt_extractor()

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
        model=result.model,
        notes=result.notes,
    )
