"""Validation rules and cross verification."""
import datetime as dt
from decimal import Decimal as D

from app.extraction.schema import ExtractedInvoice, LineItem, Note
from app.validation import crosscheck
from app.validation.rules import validate


def make(**kw):
    base = dict(invoice_number="INV-1", invoice_date=dt.date(2026, 3, 1), supplier_name="Acme Ltd",
                customer_name="Contoso", currency="USD", subtotal=D("100.00"), tax=D("10.00"), total=D("110.00"),
                line_items=[LineItem("A", D("2"), D("25.00"), D("50.00")), LineItem("B", D("1"), D("50.00"), D("50.00"))],
                confidence={k: 0.95 for k in ["invoice_number", "invoice_date", "supplier_name", "total"]})
    base.update(kw)
    return ExtractedInvoice(**base)


def codes(inv, **kw):
    issues, status = validate(inv, today=dt.date(2026, 12, 1), **kw)
    return {i.code for i in issues}, status


def test_clean_invoice_passes():
    c, status = codes(make())
    assert status == "ok" and not c


def test_missing_required_field_needs_review():
    c, status = codes(make(invoice_number=None, total=None))
    assert "MISSING_FIELD" in c and status == "needs_review"


def test_missing_optional_field_is_warning_only():
    issues, status = validate(make(customer_name=None), today=dt.date(2026, 12, 1))
    assert [i.severity for i in issues if i.code == "MISSING_FIELD"] == ["warning"]
    assert status == "ok"


def test_total_mismatch():
    c, status = codes(make(total=D("120.00")))
    assert "TOTAL_MISMATCH" in c and status == "needs_review"


def test_rounding_within_tolerance_is_accepted():
    c, _ = codes(make(total=D("110.01")))
    assert "TOTAL_MISMATCH" not in c


def test_subtotal_vs_line_items():
    c, _ = codes(make(subtotal=D("90.00"), total=D("100.00")))
    assert "SUBTOTAL_MISMATCH" in c


def test_line_item_math():
    inv = make(line_items=[LineItem("A", D("2"), D("25.00"), D("60.00")), LineItem("B", D("1"), D("40.00"), D("40.00"))])
    c, _ = codes(inv)
    assert "LINE_ITEM_MATH" in c


def test_lines_total_mismatch_without_subtotal():
    c, _ = codes(make(subtotal=None, total=D("150.00")))
    assert "LINES_TOTAL_MISMATCH" in c


def test_negative_and_absurd_numbers():
    c, _ = codes(make(tax=D("-5.00"), subtotal=D("100.00"), total=D("95.00")))
    assert "INVALID_NUMBER" in c
    c, _ = codes(make(total=D("5000000000"), subtotal=None, line_items=[]))
    assert "INVALID_NUMBER" in c


def test_future_date_and_bad_currency():
    c, _ = codes(make(invoice_date=dt.date(2030, 1, 1), currency="XYZ"))
    assert {"INVALID_DATE", "INVALID_CURRENCY"} <= c


def test_unusual_tax_rate():
    c, _ = codes(make(tax=D("50.00"), total=D("150.00")))
    assert "UNUSUAL_TAX_RATE" in c


def test_duplicate_invoice():
    c, status = codes(make(), duplicates=[{"invoice_id": "x", "original_filename": "a.pdf"}])
    assert "DUPLICATE_INVOICE" in c and status == "needs_review"


def test_low_confidence_and_ungrounded_notes_flag_review():
    inv = make(confidence={"total": 0.4})
    inv.notes.append(Note("UNGROUNDED_VALUE", "warning", "customer_name", "discarded"))
    c, status = codes(inv)
    assert {"LOW_CONFIDENCE", "UNGROUNDED_VALUE"} <= c and status == "needs_review"


# --------------------------------------------------------- cross check
def row(doc, num, total, kind="document", ftype="pdf", **kw):
    r = dict(id=f"{doc}-{num}", document_id=doc, invoice_number=num, invoice_number_norm=num.replace("-", ""),
             original_filename=f"{doc}.{ftype}", source_kind=kind, file_type=ftype, created_at="2026-01-01",
             invoice_date=dt.date(2026, 1, 5), supplier_name="Acme Ltd", customer_name="Contoso", currency="USD",
             subtotal=D(total) - 10, tax=D("10"), total=D(total), line_count=2, line_sum=D(total) - 10)
    r.update(kw)
    return r


def test_crosscheck_match_and_mismatch():
    invs = [row("pdf1", "INV-1", "110"), row("xlsx", "INV-1", "110", "register", "xlsx", supplier_name="ACME LIMITED"),
            row("pdf2", "INV-2", "220"), row("xlsx", "INV-2", "320", "register", "xlsx")]
    findings, summary = crosscheck.run(invs, scoped_documents=3)
    assert summary["matched_pairs"] == 2 and summary["mismatches"] == 1
    mism = [f for f in findings if f["kind"] == "mismatch"]
    assert {f["field"] for f in mism} >= {"total"}
    assert all(f["invoice_number"] == "INV-2" for f in mism)


def test_crosscheck_reports_missing_counterpart():
    invs = [row("pdf1", "INV-1", "110"), row("xlsx", "INV-9", "50", "register", "xlsx")]
    findings, summary = crosscheck.run(invs, scoped_documents=2)
    assert summary["unmatched"] == 2
