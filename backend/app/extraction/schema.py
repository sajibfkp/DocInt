from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass, field
from decimal import Decimal

HEADER_FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name",
                 "currency", "subtotal", "tax", "total"]
REQUIRED_FIELDS = ["invoice_number", "invoice_date", "supplier_name", "total"]


@dataclass
class LineItem:
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


@dataclass
class Note:
    code: str
    severity: str
    field: str | None
    message: str


@dataclass
class ExtractedInvoice:
    invoice_number: str | None = None
    invoice_date: dt.date | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    currency: str | None = None
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None
    line_items: list[LineItem] = field(default_factory=list)
    confidence: dict[str, float] = field(default_factory=dict)
    provider: str = "heuristic"
    model: str = ""
    raw: dict | None = None
    notes: list[Note] = field(default_factory=list)
    segment_no: int = 1
    page_from: int | None = None
    page_to: int | None = None
    sheet_name: str | None = None
    source_kind: str = "document"   # document | register

    def to_json(self) -> dict:
        d = asdict(self)
        def conv(v):
            if isinstance(v, Decimal):
                return float(v)
            if isinstance(v, dt.date):
                return v.isoformat()
            if isinstance(v, list):
                return [conv(x) for x in v]
            if isinstance(v, dict):
                return {k: conv(x) for k, x in v.items()}
            return v
        return conv(d)
