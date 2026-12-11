import enum
import re
import unicodedata
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from app.modules.finance.models import Category, PaymentMethod


class BotIntent(str, enum.Enum):
    HELP = "HELP"
    SWITCH_CHURCH = "SWITCH_CHURCH"
    MY_SUMMARY = "MY_SUMMARY"
    ADMIN_SUMMARY = "ADMIN_SUMMARY"
    UNDO = "UNDO"
    EDIT_DRAFT = "EDIT_DRAFT"
    CONFIRM_DRAFT = "CONFIRM_DRAFT"
    CANCEL_DRAFT = "CANCEL_DRAFT"
    OUTFLOW = "OUTFLOW"
    CONTRIBUTION = "CONTRIBUTION"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class ParsedIntent:
    intent: BotIntent
    amount: Decimal | None = None
    category: Category | None = None
    payment_method: PaymentMethod | None = None
    target_member_query: str | None = None


class AudioTranscriber(ABC):
    """Hook interface for future Whisper/Gemini audio transcription when AI_ENABLED=true."""

    @abstractmethod
    async def transcribe(self, audio_bytes: bytes, content_type: str) -> str | None:
        raise NotImplementedError


class NoopAudioTranscriber(AudioTranscriber):
    async def transcribe(self, audio_bytes: bytes, content_type: str) -> str | None:
        return None


def strip_accents(value: str) -> str:
    nfkd = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _normalize(value: str) -> str:
    cleaned = strip_accents(value.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _normalize_number_token(raw: str) -> Decimal | None:
    token = raw.strip().strip(".")
    if not token:
        return None

    # Brazilian format: 1.250,50 or 250,50
    if "," in token:
        normalized = token.replace(".", "").replace(",", ".")
    elif token.count(".") == 1:
        left, right = token.split(".", 1)
        # Treat 1.500 (3 digits after dot) as thousands separator; 250.50 as decimal
        normalized = f"{left}{right}" if len(right) == 3 else token
    elif token.count(".") > 1:
        normalized = token.replace(".", "")
    else:
        normalized = token

    try:
        dec = Decimal(normalized).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    return dec if dec > Decimal("0.00") else None


def extract_amount(text: str | None) -> Decimal | None:
    if not text:
        return None

    # Strip full dates (dd/mm/yyyy, dd/mm/yy, yyyy-mm-dd) before scanning numbers
    cleaned = re.sub(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b", " ", text)
    cleaned = re.sub(r"\b\d{4}-\d{1,2}-\d{1,2}\b", " ", cleaned)

    # Priority 1: explicit R$ prefix
    currency_match = re.search(r"r\$\s*(\d+(?:[.,]\d+)*)", cleaned, flags=re.IGNORECASE)
    if currency_match:
        val = _normalize_number_token(currency_match.group(1))
        if val is not None:
            return val

    # Priority 2: explicit "reais" / "real" suffix
    reais_match = re.search(
        r"(\d+(?:[.,]\d+)*)\s*(?:reais|real|conto|contos)\b",
        cleaned,
        flags=re.IGNORECASE,
    )
    if reais_match:
        val = _normalize_number_token(reais_match.group(1))
        if val is not None:
            return val

    # Priority 3: standalone numbers (skip isolated calendar years 2020..2039)
    for num_match in re.finditer(r"\b(\d+(?:[.,]\d+)*)\b", cleaned):
        raw_num = num_match.group(1)
        if re.fullmatch(r"20[2-3]\d", raw_num):
            continue
        val = _normalize_number_token(raw_num)
        if val is not None:
            return val

    return None


def extract_payment_method(text: str | None) -> PaymentMethod | None:
    if not text:
        return None
    norm = _normalize(text)
    if re.search(r"\bpix\b", norm):
        return PaymentMethod.PIX
    if re.search(r"\b(transferencia|ted|doc|deposito)\b", norm):
        return PaymentMethod.TRANSFER
    if re.search(r"\b(cartao|credito|debito)\b", norm):
        return PaymentMethod.CARD
    if re.search(r"\b(dinheiro|especie|envelope)\b", norm):
        return PaymentMethod.CASH_ENVELOPE
    return None


def _category_aliases(cat_name: str) -> list[str]:
    norm = _normalize(cat_name)
    aliases = {norm}
    words = [w for w in re.split(r"[\s/\-]+", norm) if len(w) >= 3]
    for w in words:
        if w not in {"dos", "das", "para", "com"}:
            aliases.add(w)
    if "dizimo" in norm:
        aliases.update({"dizimo", "dizimos", "dzimo"})
    if "oferta" in norm:
        aliases.update({"oferta", "ofertas"})
    if "missoes" in norm or "missao" in norm:
        aliases.update({"missoes", "missao"})
    if "energia" in norm or "agua" in norm:
        aliases.update({"energia", "luz", "agua", "eletrica"})
    if "aluguel" in norm:
        aliases.add("aluguel")
    if "manutencao" in norm:
        aliases.update({"manutencao", "reparo", "conserto"})
    return sorted(aliases, key=len, reverse=True)


def match_category(text: str | None, categories: list[Category]) -> Category | None:
    if not text or not categories:
        return None
    norm_text = _normalize(text)

    # First check full category names (longest first)
    for cat in sorted(categories, key=lambda c: len(c.name), reverse=True):
        cat_norm = _normalize(cat.name)
        if re.search(rf"\b{re.escape(cat_norm)}\b", norm_text):
            return cat

    # Second pass: category keyword aliases
    for cat in categories:
        for alias in _category_aliases(cat.name):
            if re.search(rf"\b{re.escape(alias)}\b", norm_text):
                return cat
    return None


def extract_target_member_query(text: str | None) -> str | None:
    if not text:
        return None
    match = re.search(
        r"\b(?:para(?:\s+o|\s+a)?|membro)\s+([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\s]{1,40})",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    raw = match.group(1).strip()
    # Stop at trailing filler/payment keywords or digits
    cleaned = re.split(
        r"\b(?:via|no|em|com|pix|dinheiro|cartao|transferencia|reais|r\$|\d)\b",
        raw,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    cleaned = cleaned.strip(" .,!?;:-")
    if len(cleaned) < 2:
        return None
    return " ".join(cleaned.split()[:3])


def parse_message(
    text: str | None,
    *,
    income_categories: list[Category],
    expense_categories: list[Category],
    is_admin: bool,
) -> ParsedIntent:
    norm = _normalize(text or "")
    amount = extract_amount(text)
    payment_method = extract_payment_method(text)

    if not norm:
        return ParsedIntent(intent=BotIntent.UNKNOWN)

    if re.search(r"\b(trocar igreja|mudar igreja|outra igreja|trocar de igreja)\b", norm):
        return ParsedIntent(intent=BotIntent.SWITCH_CHURCH)

    if re.search(r"\b(desfazer|estornar|anular)\b", norm):
        return ParsedIntent(intent=BotIntent.UNDO)

    if re.search(r"\b(corrigir|editar|alterar)\b", norm) and amount is None:
        return ParsedIntent(intent=BotIntent.EDIT_DRAFT)

    if re.search(r"\b(cancelar|descartar)\b", norm):
        return ParsedIntent(intent=BotIntent.CANCEL_DRAFT)

    if re.fullmatch(r"(confirmar|confirma|sim|ok|pode confirmar|fechar)", norm):
        return ParsedIntent(intent=BotIntent.CONFIRM_DRAFT)

    if re.search(r"\b(resumo|balancete|pendencias|pendentes)\b", norm):
        return ParsedIntent(intent=BotIntent.ADMIN_SUMMARY)

    if re.search(
        r"\b(extrato|meu historico|historico|quanto ja dei|quanto contribui|meus lancamentos)\b",
        norm,
    ):
        return ParsedIntent(intent=BotIntent.MY_SUMMARY)

    income_cat = match_category(text, income_categories)
    expense_cat = match_category(text, expense_categories)
    target_member = extract_target_member_query(text) if is_admin else None

    is_explicit_outflow = bool(
        re.search(r"\b(saida|saidas|despesa|despesas|paguei|pagar|conta|boleto|nota fiscal|nf)\b", norm)
    )

    if is_admin and (is_explicit_outflow or (expense_cat is not None and income_cat is None)):
        chosen_exp = expense_cat
        if chosen_exp is None and expense_categories:
            # Fallback to "Outras Despesas" only if explicit outflow keyword + amount
            chosen_exp = next(
                (c for c in expense_categories if "outra" in _normalize(c.name)),
                None,
            )
        return ParsedIntent(
            intent=BotIntent.OUTFLOW,
            amount=amount,
            category=chosen_exp,
            payment_method=payment_method,
        )

    if amount is not None or income_cat is not None or target_member is not None:
        return ParsedIntent(
            intent=BotIntent.CONTRIBUTION,
            amount=amount,
            category=income_cat,
            payment_method=payment_method,
            target_member_query=target_member,
        )

    if re.search(r"\b(oi|ola|bom dia|boa tarde|boa noite|menu|ajuda|comandos|inicio)\b", norm):
        return ParsedIntent(intent=BotIntent.HELP)

    return ParsedIntent(intent=BotIntent.UNKNOWN)
