import csv
import io
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from fastapi import status

from app.core.exceptions import DomainException


@dataclass(frozen=True)
class ParsedStatementLine:
    posted_date: date
    amount: Decimal
    description: str
    fit_id: str | None = None


def _strip_accents(value: str) -> str:
    nfkd = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _decode_bytes(raw_bytes: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DomainException(
        message="Não foi possível decodificar o arquivo de extrato.",
        code="INVALID_STATEMENT_ENCODING",
        status_code=status.HTTP_400_BAD_REQUEST,
        hint="Salve o extrato em UTF-8 ou padrão OFX.",
    )


def _parse_date_str(raw: str) -> date | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(cleaned[:10], fmt).date()
        except ValueError:
            continue
    return None


def _parse_signed_amount(raw: str) -> Decimal | None:
    token = raw.strip().replace("R$", "").replace(" ", "")
    if not token:
        return None

    negative = False
    if token.startswith("(") and token.endswith(")"):
        negative = True
        token = token[1:-1]
    elif token.endswith("-"):
        negative = True
        token = token[:-1]
    elif token.startswith("-"):
        negative = True
        token = token[1:]
    elif token.startswith("+"):
        token = token[1:]

    if "," in token:
        normalized = token.replace(".", "").replace(",", ".")
    elif token.count(".") > 1:
        normalized = token.replace(".", "")
    else:
        normalized = token

    try:
        dec = Decimal(normalized).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    if dec == Decimal("0.00"):
        return None
    return -dec if negative else dec


def _parse_ofx(text: str) -> list[ParsedStatementLine]:
    blocks = re.findall(r"<STMTTRN>(.*?)</STMTTRN>", text, flags=re.IGNORECASE | re.DOTALL)
    if not blocks:
        # Handle SGML-style OFX without closing tags
        parts = re.split(r"<STMTTRN>", text, flags=re.IGNORECASE)[1:]
        blocks = [p.split("</BANKTRANLIST>", 1)[0] for p in parts]

    lines: list[ParsedStatementLine] = []
    for blk in blocks:
        dt_match = re.search(r"<DTPOSTED>([^\r\n<]+)", blk, flags=re.IGNORECASE)
        amt_match = re.search(r"<TRNAMT>([^\r\n<]+)", blk, flags=re.IGNORECASE)
        fit_match = re.search(r"<FITID>([^\r\n<]+)", blk, flags=re.IGNORECASE)
        memo_match = re.search(r"<MEMO>([^\r\n<]+)", blk, flags=re.IGNORECASE)
        name_match = re.search(r"<NAME>([^\r\n<]+)", blk, flags=re.IGNORECASE)

        if not dt_match or not amt_match:
            continue
        digits = re.sub(r"\D", "", dt_match.group(1))
        if len(digits) < 8:
            continue
        try:
            posted_date = datetime.strptime(digits[:8], "%Y%m%d").date()
        except ValueError:
            continue

        amount = _parse_signed_amount(amt_match.group(1))
        if amount is None:
            continue

        desc = (memo_match.group(1) if memo_match else "") or (
            name_match.group(1) if name_match else ""
        )
        lines.append(
            ParsedStatementLine(
                posted_date=posted_date,
                amount=amount,
                description=desc.strip()[:500] or "Movimento bancário OFX",
                fit_id=fit_match.group(1).strip()[:120] if fit_match else None,
            )
        )
    return lines


def _parse_csv(text: str) -> list[ParsedStatementLine]:
    non_empty = [ln for ln in text.splitlines() if ln.strip()]
    if len(non_empty) < 2:
        return []

    sample = "\n".join(non_empty[:5])
    delimiter = ";" if sample.count(";") >= sample.count(",") else ","

    reader = csv.reader(io.StringIO("\n".join(non_empty)), delimiter=delimiter)
    rows = list(reader)
    if not rows:
        return []

    headers = [_strip_accents(col.strip().lower()) for col in rows[0]]
    date_idx = next(
        (i for i, h in enumerate(headers) if h in {"data", "date", "dt", "data lancamento"}),
        None,
    )
    desc_idx = next(
        (
            i
            for i, h in enumerate(headers)
            if any(k in h for k in ("descri", "histor", "memo", "lancamento", "detalhe"))
        ),
        None,
    )
    amt_idx = next(
        (i for i, h in enumerate(headers) if h in {"valor", "amount", "valor (r$)", "valor r$"}),
        None,
    )

    if date_idx is None or amt_idx is None:
        return []

    lines: list[ParsedStatementLine] = []
    for row in rows[1:]:
        if len(row) <= max(date_idx, amt_idx):
            continue
        posted = _parse_date_str(row[date_idx])
        amount = _parse_signed_amount(row[amt_idx])
        if posted is None or amount is None:
            continue
        desc = row[desc_idx].strip() if desc_idx is not None and len(row) > desc_idx else ""
        lines.append(
            ParsedStatementLine(
                posted_date=posted,
                amount=amount,
                description=desc[:500] or "Movimento CSV",
                fit_id=None,
            )
        )
    return lines


def parse_bank_statement(raw_bytes: bytes, filename: str) -> tuple[str, list[ParsedStatementLine]]:
    if not raw_bytes:
        raise DomainException(
            message="O arquivo de extrato enviado está vazio.",
            code="EMPTY_STATEMENT_FILE",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    text = _decode_bytes(raw_bytes)
    lower_name = (filename or "").lower()
    is_ofx = lower_name.endswith(".ofx") or "<OFX>" in text.upper()

    if is_ofx:
        lines = _parse_ofx(text)
        fmt = "OFX"
    else:
        lines = _parse_csv(text)
        fmt = "CSV"

    if not lines:
        raise DomainException(
            message="Não encontramos lançamentos válidos no arquivo enviado.",
            code="INVALID_STATEMENT_FILE",
            status_code=status.HTTP_400_BAD_REQUEST,
            hint="Envie um arquivo OFX ou CSV com colunas Data, Descrição e Valor.",
        )
    return fmt, lines
