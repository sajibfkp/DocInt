"""Parsing and normalising amounts, dates, currencies, identifiers."""
from __future__ import annotations

import datetime as dt
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CURRENCY_SYMBOLS = {
    "US$": "USD", "C$": "CAD", "A$": "AUD", "NZ$": "NZD", "HK$": "HKD", "S$": "SGD",
    "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR", "৳": "BDT", "₩": "KRW", "₺": "TRY", "R$": "BRL",
    "$": "USD", "Tk": "BDT",
}
ISO_CURRENCIES = {
    "USD", "EUR", "GBP", "JPY", "CNY", "INR", "BDT", "CAD", "AUD", "NZD", "CHF", "SEK", "NOK", "DKK", "PLN",
    "CZK", "HUF", "SGD", "HKD", "KRW", "TRY", "BRL", "MXN", "ZAR", "AED", "SAR", "QAR", "KWD", "PKR", "LKR",
    "MYR", "THB", "IDR", "PHP", "VND", "EGP", "NGN", "KES", "RUB", "ILS",
}

_AMOUNT_RE = re.compile(r"(?<![\w.])[-(]?\d{1,3}(?:[,\s.]\d{3})*(?:[.,]\d{1,2})?\)?(?![\w])|(?<![\w.])\d+(?:[.,]\d{1,2})?(?![\w])")


def parse_amount(v) -> Decimal | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float, Decimal)):
        try:
            d = Decimal(str(v))
        except InvalidOperation:
            return None
        return d if d.is_finite() else None
    s = str(v).strip()
    neg = (s.startswith("(") and s.endswith(")")) or s.startswith("-") or s.endswith("-")
    s = re.sub(r"[^\d,.]", "", s)
    if not re.search(r"\d", s):
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")      # 1.234,56
        else:
            s = s.replace(",", "")                        # 1,234.56
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2):
            s = s.replace(",", ".")                       # 12,50
        else:
            s = s.replace(",", "")                        # 1,234
    elif s.count(".") > 1:
        parts = s.split(".")
        s = "".join(parts[:-1]) + "." + parts[-1] if len(parts[-1]) <= 2 else "".join(parts)
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


def money(d: Decimal | None) -> Decimal | None:
    return None if d is None else d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def amounts_in_text(text: str) -> set[Decimal]:
    out = set()
    for m in _AMOUNT_RE.finditer(text):
        d = parse_amount(m.group(0))
        if d is not None:
            out.add(money(abs(d)))
    return out


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MONTH_NAMES = {"january", "february", "march", "april", "may", "june", "july", "august", "september",
                "october", "november", "december", "sept"} | set(_MONTHS)


def _month(word: str) -> int | None:
    w = word.lower()
    return _MONTHS[w[:3]] if w in _MONTH_NAMES else None
_DATE_PATTERNS = [
    re.compile(r"\b(?P<y>\d{4})[-/.](?P<m>\d{1,2})[-/.](?P<d>\d{1,2})\b"),
    re.compile(r"\b(?P<a>\d{1,2})[-/.](?P<b>\d{1,2})[-/.](?P<y>\d{4}|\d{2})\b"),
    # separators optional: OCR often drops spaces ("September07,2026", "22Nov 2026")
    re.compile(r"(?<![A-Za-z0-9])(?P<d>\d{1,2})(?:st|nd|rd|th)?[\s-]*(?P<mon>[A-Za-z]{3,9})\.?,?[\s-]*(?P<y>\d{4})\b"),
    re.compile(r"(?<![A-Za-z])(?P<mon>[A-Za-z]{3,9})\.?[\s-]*(?P<d>\d{1,2})(?:st|nd|rd|th)?,?[\s-]*(?P<y>\d{4})\b"),
]


def _mk(y, m, d) -> dt.date | None:
    try:
        y = int(y)
        if y < 100:
            y += 2000
        return dt.date(y, int(m), int(d))
    except (ValueError, TypeError):
        return None


def dates_in_text(text: str, order: str = "MDY") -> list[tuple[dt.date, bool]]:
    """All dates found, with an 'ambiguous' flag for numeric day/month swaps."""
    found: list[tuple[dt.date, bool]] = []
    for pat in _DATE_PATTERNS:
        for m in pat.finditer(text):
            g = m.groupdict()
            amb = False
            if "mon" in g and g.get("mon"):
                mon = _month(g["mon"])
                if not mon:
                    continue
                d = _mk(g["y"], mon, g["d"])
            elif "a" in g and g.get("a"):
                a, b = int(g["a"]), int(g["b"])
                if a > 12:
                    d = _mk(g["y"], b, a)
                elif b > 12:
                    d = _mk(g["y"], a, b)
                else:
                    amb = a != b
                    d = _mk(g["y"], a, b) if order.upper() == "MDY" else _mk(g["y"], b, a)
            else:
                d = _mk(g["y"], g["m"], g["d"])
            if d:
                found.append((d, amb))
    return found


def parse_date(v, order: str = "MDY") -> tuple[dt.date | None, bool]:
    if v is None or v == "":
        return None, False
    if isinstance(v, dt.datetime):
        return v.date(), False
    if isinstance(v, dt.date):
        return v, False
    try:
        import pandas as pd

        if isinstance(v, pd.Timestamp):
            return v.date(), False
    except ImportError:  # pragma: no cover
        pass
    found = dates_in_text(str(v), order)
    return found[0] if found else (None, False)


def normalize_currency(v, text: str = "") -> tuple[str | None, float]:
    """Return (ISO code, confidence)."""
    if v:
        s = str(v).strip().upper()
        if s in ISO_CURRENCIES:
            return s, 0.95
        for sym, code in CURRENCY_SYMBOLS.items():
            if str(v).strip() == sym:
                return code, 0.6 if sym == "$" else 0.85
    if text:
        codes = re.findall(r"\b([A-Z]{3})\b", text)
        hits = [c for c in codes if c in ISO_CURRENCIES]
        if hits:
            return max(set(hits), key=hits.count), 0.9
        for sym, code in CURRENCY_SYMBOLS.items():
            if sym in text and sym not in ("Tk",):
                return code, 0.6 if sym == "$" else 0.85
    return None, 0.0


def norm_key(s: str | None) -> str | None:
    if not s:
        return None
    k = re.sub(r"[^A-Z0-9]", "", s.upper())
    return k or None


_SUFFIXES = r"\b(INC|LLC|LTD|LIMITED|CORP|CORPORATION|CO|COMPANY|GMBH|PLC|SA|BV|PVT|PTE)\b"


def norm_party(s: str | None) -> str | None:
    if not s:
        return None
    k = re.sub(_SUFFIXES, "", s.upper())
    k = re.sub(r"[^A-Z0-9]", "", k)
    return k or None


def text_norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s.lower())).strip()
