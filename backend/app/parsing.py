"""Pure helpers: money / date / currency parsing. No I/O, fully unit-tested."""
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .config import settings

CURRENCY_CODES = {"USD", "EUR", "GBP", "JPY", "INR", "CAD", "AUD", "CHF", "CNY", "SEK", "NOK", "DKK",
                  "NZD", "SGD", "HKD", "AED", "SAR", "PKR", "BRL", "MXN", "ZAR", "PLN", "TRY", "KRW"}
SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR"}


def parse_money(value):
    """'$1,234.56' / '1.234,56' / '1 234,56' / '(12.00)' / 12.5 -> Decimal | None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            d = Decimal(str(value))
            return d if d.is_finite() else None
        except InvalidOperation:
            return None
    s = str(value).strip()
    if not s:
        return None
    neg = (s.startswith("(") and s.endswith(")")) or s.startswith("-")
    s = re.sub(r"[^\d.,]", "", s)
    if not s or not re.search(r"\d", s):
        return None
    if "," in s and "." in s:
        dec, thou = (",", ".") if s.rfind(",") > s.rfind(".") else (".", ",")
        s = s.replace(thou, "").replace(dec, ".")
    elif "," in s:
        parts = s.split(",")
        s = s.replace(",", ".") if len(parts) == 2 and len(parts[1]) in (1, 2) else s.replace(",", "")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


def money_tokens(line):
    """All money-looking numbers in a line, in order, skipping percentages."""
    out = []
    for m in re.finditer(r"\d[\d.,]*\d|\d", line):
        after = line[m.end():m.end() + 2].strip()
        if after.startswith("%"):
            continue
        d = parse_money(m.group(0))
        if d is not None:
            out.append(d)
    return out


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
DATE_RE = re.compile(
    r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"
    r"|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}"
    r"|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?,?\s+\d{4}"
    r"|[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}")


def parse_date(value):
    """Returns (iso_string | None, ambiguous: bool)."""
    if value is None:
        return None, False
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d"), False
    s = str(value).strip()
    if not s:
        return None, False
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T].*)?", s)
    if m:
        return _mk(int(m[1]), int(m[2]), int(m[3])), False
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", s)
    if m:
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        y += 2000 if y < 100 else 0
        if a > 12:
            return _mk(y, b, a), False
        if b > 12:
            return _mk(y, a, b), False
        d, mo = (a, b) if settings.date_order.upper() == "DMY" else (b, a)
        return _mk(y, mo, d), a != b
    m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})", s)
    if m and m[2][:3].lower() in _MONTHS:
        return _mk(int(m[3]), _MONTHS[m[2][:3].lower()], int(m[1])), False
    m = re.fullmatch(r"([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", s)
    if m and m[1][:3].lower() in _MONTHS:
        return _mk(int(m[3]), _MONTHS[m[1][:3].lower()], int(m[2])), False
    return None, False


def _mk(y, m, d):
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None


def parse_currency(value):
    if not value:
        return None
    s = str(value).strip().upper()
    if s in CURRENCY_CODES:
        return s
    for sym, code in SYMBOLS.items():
        if sym in str(value):
            return code
    return None


def norm_key(s):
    """Normalised key for duplicate detection (case/space/punctuation-insensitive)."""
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def to_float(d):
    return None if d is None else float(round(d, 4))
