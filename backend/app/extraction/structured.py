"""Deterministic mapping of tabular spreadsheets (invoice registers) to invoices.

A sheet is "structured" when a header row within its first 15 rows names an
invoice-number column plus at least one other known column. Rows are grouped by
invoice number; header-level columns (date, supplier, totals) and line-item
columns (description, qty, unit price, amount) may live on the same sheet or on
separate sheets of the same workbook — they are joined on invoice number.
No LLM is involved, so values are exact copies of the cells.
"""
from __future__ import annotations

import re
from collections import OrderedDict

import pandas as pd

from .normalize import money, normalize_currency, parse_amount, parse_date
from .schema import ExtractedInvoice, LineItem

SYNONYMS = {
    "invoice_number": ["invoice number", "invoice no", "invoice no.", "invoice #", "invoice_no", "invoice num",
                       "inv no", "inv #", "invoice id", "invoice", "inv number", "bill no", "invoice ref"],
    "invoice_date": ["invoice date", "date", "issue date", "inv date", "invoice_date", "bill date"],
    "supplier_name": ["supplier", "supplier name", "vendor", "vendor name", "seller", "from", "supplier_name"],
    "customer_name": ["customer", "customer name", "client", "bill to", "buyer", "customer_name", "billed to"],
    "currency": ["currency", "ccy", "cur", "currency code"],
    "subtotal": ["subtotal", "sub total", "sub-total", "net", "net amount", "amount before tax"],
    "tax": ["tax", "vat", "gst", "tax amount", "vat amount", "sales tax"],
    "total": ["total", "total amount", "grand total", "amount due", "gross", "gross amount", "invoice total", "invoice amount"],
    "description": ["description", "item", "item description", "product", "service", "details"],
    "quantity": ["quantity", "qty", "units"],
    "unit_price": ["unit price", "price", "rate", "unit cost", "unit_price"],
    "amount": ["amount", "line total", "line amount", "line_total", "extended", "ext. price"],
}
HEADER_KEYS = ["invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total"]
LINE_KEYS = ["description", "quantity", "unit_price", "amount"]


def _canon(cell) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_]", " ", str(cell))).strip().lower().rstrip(":")


def _match_header(row) -> dict[str, int]:
    cols: dict[str, int] = {}
    for idx, cell in enumerate(row):
        if cell is None or (isinstance(cell, float) and pd.isna(cell)):
            continue
        c = _canon(cell)
        for key, names in SYNONYMS.items():
            if key not in cols and c in names:
                cols[key] = idx
                break
    # "amount" is a line column only when a description column exists, otherwise treat as total
    if "amount" in cols and "description" not in cols and "total" not in cols:
        cols["total"] = cols.pop("amount")
    return cols


def find_header(df: pd.DataFrame) -> tuple[int, dict[str, int]] | None:
    for r in range(min(15, len(df))):
        cols = _match_header(list(df.iloc[r]))
        if "invoice_number" in cols and len(cols) >= 2:
            return r, cols
    return None


def _cell(row, idx):
    if idx is None or idx >= len(row):
        return None
    v = row[idx]
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, str) and not v.strip():
        return None
    return v


def map_sheets(pages, date_order: str = "MDY") -> tuple[list[ExtractedInvoice], set[str]]:
    """pages: readers.Page with .frame. Returns (invoices, names of sheets consumed)."""
    invoices: "OrderedDict[str, ExtractedInvoice]" = OrderedDict()
    consumed: set[str] = set()
    for page in pages:
        df = page.frame
        if df is None or df.empty:
            continue
        hdr = find_header(df)
        if not hdr:
            continue
        hrow, cols = hdr
        consumed.add(page.sheet_name)
        has_lines = any(k in cols for k in ("description", "quantity", "unit_price")) and "amount" in cols
        for r in range(hrow + 1, len(df)):
            row = list(df.iloc[r])
            num = _cell(row, cols.get("invoice_number"))
            if num is None:
                continue
            num = str(num).strip()
            if isinstance(row[cols["invoice_number"]], float) and float(num).is_integer():
                num = str(int(float(num)))
            inv = invoices.get(num.upper())
            if inv is None:
                inv = ExtractedInvoice(invoice_number=num, provider="structured", model="sheet-mapper",
                                       sheet_name=page.sheet_name, source_kind="register",
                                       page_from=page.page_no, page_to=page.page_no,
                                       segment_no=len(invoices) + 1)
                inv.confidence["invoice_number"] = 0.99
                invoices[num.upper()] = inv
            for key in HEADER_KEYS:
                if getattr(inv, key) is not None or key not in cols:
                    continue
                v = _cell(row, cols[key])
                if v is None:
                    continue
                if key == "invoice_date":
                    d, amb = parse_date(v, date_order)
                    if d:
                        inv.invoice_date, inv.confidence[key] = d, (0.6 if amb else 0.99)
                elif key in ("subtotal", "tax", "total"):
                    a = parse_amount(v)
                    if a is not None:
                        setattr(inv, key, money(a))
                        inv.confidence[key] = 0.99
                elif key == "currency":
                    c, cf = normalize_currency(v)
                    if c:
                        inv.currency, inv.confidence[key] = c, cf
                else:
                    inv.__setattr__(key, str(v).strip())
                    inv.confidence[key] = 0.99
            if has_lines:
                inv.line_items.append(LineItem(
                    description=None if _cell(row, cols.get("description")) is None else str(_cell(row, cols.get("description"))).strip(),
                    quantity=parse_amount(_cell(row, cols.get("quantity"))),
                    unit_price=parse_amount(_cell(row, cols.get("unit_price"))),
                    amount=money(parse_amount(_cell(row, cols.get("amount"))))))
    return list(invoices.values()), consumed
