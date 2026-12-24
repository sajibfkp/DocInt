"""Cross verification: the same invoice seen in several documents (PDF<->PDF, PDF<->Excel/CSV register).

Invoices are matched on normalised invoice number. For each match the header
fields and line-item totals are compared; any difference is a finding.
"""
from __future__ import annotations

from decimal import Decimal

from ..extraction.normalize import norm_party

COMPARE = [
    ("invoice_date", "error"),
    ("supplier_name", "warning"),
    ("customer_name", "warning"),
    ("currency", "error"),
    ("subtotal", "error"),
    ("tax", "error"),
    ("total", "error"),
]


def _eq(field: str, a, b) -> bool:
    if a is None or b is None:
        return True  # absence is reported by validation, not as a cross-document mismatch
    if field in ("supplier_name", "customer_name"):
        na, nb = norm_party(a), norm_party(b)
        return na == nb or (na and nb and (na in nb or nb in na))
    if isinstance(a, (Decimal, int, float)) or isinstance(b, (Decimal, int, float)):
        return abs(Decimal(str(a)) - Decimal(str(b))) <= Decimal("0.02")
    return str(a).strip().upper() == str(b).strip().upper()


def compare(left: dict, right: dict) -> list[dict]:
    """left/right: invoice rows (+ 'line_count', 'line_sum'). Returns mismatch findings."""
    out = []
    for field, sev in COMPARE:
        if not _eq(field, left.get(field), right.get(field)):
            out.append({"field": field, "left_value": _s(left.get(field)), "right_value": _s(right.get(field)),
                        "severity": sev})
    lc, rc = left.get("line_count") or 0, right.get("line_count") or 0
    if lc and rc and lc != rc:
        out.append({"field": "line_items.count", "left_value": str(lc), "right_value": str(rc), "severity": "warning"})
    ls, rs = left.get("line_sum"), right.get("line_sum")
    if lc and rc and ls is not None and rs is not None and abs(Decimal(ls) - Decimal(rs)) > Decimal("0.02"):
        out.append({"field": "line_items.sum", "left_value": _s(ls), "right_value": _s(rs), "severity": "error"})
    return out


def _s(v):
    if v is None:
        return None
    if isinstance(v, Decimal):
        return f"{v:.2f}"
    return str(v)


def run(invoices: list[dict], scoped_documents: int) -> tuple[list[dict], dict]:
    """Group by invoice number across documents and compare. Returns (findings, summary)."""
    groups: dict[str, list[dict]] = {}
    for inv in invoices:
        key = inv.get("invoice_number_norm")
        if key:
            groups.setdefault(key, []).append(inv)
    findings, matched, mismatches, unmatched = [], 0, 0, 0
    for key, rows in groups.items():
        docs = {r["document_id"] for r in rows}
        if len(docs) < 2:
            if scoped_documents >= 2:
                unmatched += 1
                findings.append({"invoice_number": rows[0]["invoice_number"], "kind": "missing_counterpart",
                                 "left_invoice_id": rows[0]["id"], "right_invoice_id": None, "field": None,
                                 "left_value": rows[0]["original_filename"], "right_value": None, "severity": "warning"})
            continue
        # prefer an actual invoice document as the reference side
        rows = sorted(rows, key=lambda r: (r["source_kind"] != "document", r["file_type"] != "pdf", str(r["created_at"])))
        ref = rows[0]
        for other in rows[1:]:
            if other["document_id"] == ref["document_id"]:
                continue
            matched += 1
            diffs = compare(ref, other)
            if diffs:
                mismatches += 1
                for d in diffs:
                    findings.append({"invoice_number": ref["invoice_number"], "kind": "mismatch",
                                     "left_invoice_id": ref["id"], "right_invoice_id": other["id"], **d})
            else:
                findings.append({"invoice_number": ref["invoice_number"], "kind": "match",
                                 "left_invoice_id": ref["id"], "right_invoice_id": other["id"], "field": None,
                                 "left_value": None, "right_value": None, "severity": "info"})
    return findings, {"matched_pairs": matched, "mismatches": mismatches, "unmatched": unmatched}
