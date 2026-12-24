"""Validation rules. Pure functions: the caller supplies duplicate candidates from the DB.

Codes
  MISSING_FIELD        required field absent (error) / optional field absent (warning)
  INVALID_NUMBER       negative, zero or absurd amount; non-positive quantity
  INVALID_DATE         date in the far future or before 2000
  INVALID_CURRENCY     not an ISO 4217 code
  LINE_ITEM_MATH       quantity x unit price != line amount
  SUBTOTAL_MISMATCH    sum(line amounts) != subtotal
  TOTAL_MISMATCH       subtotal + tax != total
  LINES_TOTAL_MISMATCH sum(lines) + tax != total (when there is no subtotal)
  UNUSUAL_TAX_RATE     tax / subtotal above 35 %
  DUPLICATE_INVOICE    same invoice number + supplier already stored in another document
  LOW_CONFIDENCE       extraction confidence below threshold
  (+ notes from extraction: UNGROUNDED_VALUE, AI_UNAVAILABLE, NO_TEXT, ...)

An invoice needs manual review when it has any error, or a warning from
REVIEW_WARNINGS.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from ..extraction.normalize import ISO_CURRENCIES
from ..extraction.schema import REQUIRED_FIELDS, ExtractedInvoice

OPTIONAL_FIELDS = ["customer_name", "currency", "subtotal", "tax"]
REVIEW_WARNINGS = {"LOW_CONFIDENCE", "UNGROUNDED_VALUE", "UNUSUAL_TAX_RATE", "AI_BAD_OUTPUT", "INVALID_DATE",
                   "AI_RULES_DISAGREE"}
MAX_AMOUNT = Decimal("1000000000")


@dataclass
class Issue:
    code: str
    severity: str  # error | warning | info
    field: str | None
    message: str
    expected: str | None = None
    actual: str | None = None


def _tol(value: Decimal) -> Decimal:
    """Rounding tolerance: 2 cents or 0.1 %, whichever is larger."""
    return max(Decimal("0.02"), abs(value) * Decimal("0.001"))


def _fmt(d) -> str | None:
    return None if d is None else f"{d:,.2f}"


def validate(inv: ExtractedInvoice, duplicates: list[dict] | None = None,
             low_conf: float = 0.7, today: dt.date | None = None) -> tuple[list[Issue], str]:
    today = today or dt.date.today()
    issues: list[Issue] = []
    add = issues.append

    # extraction notes become issues
    for n in inv.notes:
        add(Issue(n.code, n.severity, n.field, n.message))

    # 1. missing fields
    for f in REQUIRED_FIELDS:
        if getattr(inv, f) in (None, ""):
            add(Issue("MISSING_FIELD", "error", f, f"required field '{f}' was not found"))
    for f in OPTIONAL_FIELDS:
        if getattr(inv, f) in (None, ""):
            add(Issue("MISSING_FIELD", "warning", f, f"'{f}' was not found"))
    if not inv.line_items and inv.source_kind == "document":
        add(Issue("MISSING_FIELD", "info", "line_items", "no line items were found"))

    # 2. numeric sanity
    for f in ("subtotal", "tax", "total"):
        v = getattr(inv, f)
        if v is None:
            continue
        if v < 0:
            add(Issue("INVALID_NUMBER", "error", f, f"{f} is negative ({_fmt(v)})", actual=_fmt(v)))
        elif v > MAX_AMOUNT:
            add(Issue("INVALID_NUMBER", "error", f, f"{f} is implausibly large ({_fmt(v)})", actual=_fmt(v)))
        elif v == 0 and f == "total":
            add(Issue("INVALID_NUMBER", "warning", f, "total is zero", actual="0.00"))
    for i, li in enumerate(inv.line_items, 1):
        if li.quantity is not None and li.quantity <= 0:
            add(Issue("INVALID_NUMBER", "warning", f"line_items[{i}].quantity", f"line {i}: quantity is {li.quantity}"))
        if li.amount is not None and li.amount < 0:
            add(Issue("INVALID_NUMBER", "warning", f"line_items[{i}].amount", f"line {i}: amount is negative"))

    # 3. dates / currency
    if inv.invoice_date:
        if inv.invoice_date > today + dt.timedelta(days=60):
            add(Issue("INVALID_DATE", "warning", "invoice_date", f"invoice date {inv.invoice_date} is in the future"))
        elif inv.invoice_date.year < 2000:
            add(Issue("INVALID_DATE", "warning", "invoice_date", f"invoice date {inv.invoice_date} is before 2000"))
    if inv.currency and inv.currency not in ISO_CURRENCIES:
        add(Issue("INVALID_CURRENCY", "warning", "currency", f"'{inv.currency}' is not a known ISO 4217 code"))

    # 4. arithmetic consistency
    lines_sum = None
    for i, li in enumerate(inv.line_items, 1):
        if li.quantity is not None and li.unit_price is not None and li.amount is not None:
            exp = (li.quantity * li.unit_price).quantize(Decimal("0.01"))
            if abs(exp - li.amount) > _tol(li.amount):
                add(Issue("LINE_ITEM_MATH", "error", f"line_items[{i}].amount",
                          f"line {i}: {li.quantity} x {li.unit_price} = {_fmt(exp)}, but amount is {_fmt(li.amount)}",
                          expected=_fmt(exp), actual=_fmt(li.amount)))
    amounts = [li.amount for li in inv.line_items]
    if amounts and all(a is not None for a in amounts):
        lines_sum = sum(amounts, Decimal("0"))

    if lines_sum is not None and inv.subtotal is not None and abs(lines_sum - inv.subtotal) > _tol(inv.subtotal):
        add(Issue("SUBTOTAL_MISMATCH", "error", "subtotal",
                  f"line items add up to {_fmt(lines_sum)} but subtotal is {_fmt(inv.subtotal)}",
                  expected=_fmt(lines_sum), actual=_fmt(inv.subtotal)))
    if inv.subtotal is not None and inv.total is not None:
        exp = inv.subtotal + (inv.tax or Decimal("0"))
        if abs(exp - inv.total) > _tol(inv.total):
            add(Issue("TOTAL_MISMATCH", "error", "total",
                      f"subtotal {_fmt(inv.subtotal)} + tax {_fmt(inv.tax or 0)} = {_fmt(exp)}, but total is {_fmt(inv.total)}",
                      expected=_fmt(exp), actual=_fmt(inv.total)))
    elif inv.subtotal is None and lines_sum is not None and inv.total is not None:
        exp = lines_sum + (inv.tax or Decimal("0"))
        if abs(exp - inv.total) > _tol(inv.total):
            add(Issue("LINES_TOTAL_MISMATCH", "error", "total",
                      f"line items {_fmt(lines_sum)} + tax {_fmt(inv.tax or 0)} = {_fmt(exp)}, but total is {_fmt(inv.total)}",
                      expected=_fmt(exp), actual=_fmt(inv.total)))
    if inv.subtotal and inv.tax is not None and inv.subtotal > 0 and inv.tax / inv.subtotal > Decimal("0.35"):
        add(Issue("UNUSUAL_TAX_RATE", "warning", "tax",
                  f"tax is {inv.tax / inv.subtotal:.0%} of subtotal"))

    # 5. duplicates
    for d in duplicates or []:
        add(Issue("DUPLICATE_INVOICE", "error", "invoice_number",
                  f"invoice {inv.invoice_number} from {inv.supplier_name or 'same supplier'} already exists in "
                  f"'{d.get('original_filename')}'", actual=str(d.get("invoice_id"))))

    # 6. confidence
    for f, c in inv.confidence.items():
        if getattr(inv, f, None) is not None and c < low_conf:
            add(Issue("LOW_CONFIDENCE", "warning", f, f"'{f}' extracted with low confidence ({c:.2f})"))

    needs_review = any(i.severity == "error" or (i.severity == "warning" and i.code in REVIEW_WARNINGS)
                       for i in issues)
    return issues, ("needs_review" if needs_review else "ok")
