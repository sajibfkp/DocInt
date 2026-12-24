"""AI extraction: grounding (no invented values), fallback chain, rule-based extractor, spreadsheet mapping."""
import datetime as dt
from decimal import Decimal

import pytest

from app.config import get_settings
from app.extraction.extractor import Extractor, segment_pages
from app.extraction.normalize import parse_amount, parse_date
from app.llm.router import LlmRouter
from app.processing.readers import read_pages
from conftest import FailingLlm, FakeLlm

TEXT = """Acme Industrial Supplies Inc   INVOICE
Invoice No: INV-1001
Invoice Date: March 14, 2026
Bill To:
Contoso Retail Group
Description   Qty   Unit Price   Amount
Widget   2   10.00   20.00
Gadget   1   5.50   5.50
Subtotal   USD 25.50
Tax (10%)   USD 2.55
Total Due   USD 28.05
"""

GOOD = {"invoice_number": "INV-1001", "invoice_date": "2026-03-14", "supplier_name": "Acme Industrial Supplies Inc",
        "customer_name": "Contoso Retail Group", "currency": "USD", "subtotal": 25.5, "tax": 2.55, "total": 28.05,
        "line_items": [{"description": "Widget", "quantity": 2, "unit_price": 10, "amount": 20},
                       {"description": "Gadget", "quantity": 1, "unit_price": 5.5, "amount": 5.5}],
        "confidence": {k: 0.95 for k in ["invoice_number", "invoice_date", "supplier_name", "customer_name",
                                         "currency", "subtotal", "tax", "total"]}}


def _ex(*providers):
    return Extractor(get_settings(), LlmRouter(get_settings(), providers=list(providers), embedders=[]))


# ------------------------------------------------------------ normalise
@pytest.mark.parametrize("raw,val", [("1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("€ 12,50", "12.50"),
                                     ("(45.00)", "-45.00"), ("USD 2,000", "2000"), ("abc", None)])
def test_parse_amount(raw, val):
    assert parse_amount(raw) == (Decimal(val) if val else None)


def test_parse_date_formats():
    assert parse_date("March 14, 2026")[0] == dt.date(2026, 3, 14)
    assert parse_date("14/03/2026")[0] == dt.date(2026, 3, 14)
    assert parse_date("03 Mar 2026")[0] == dt.date(2026, 3, 3)
    d, ambiguous = parse_date("03/04/2026", "MDY")
    assert d == dt.date(2026, 3, 4) and ambiguous


# ------------------------------------------------------------- LLM path
def test_llm_result_used_when_grounded():
    llm = FakeLlm(answer=GOOD)
    inv = _ex(llm).extract_text(TEXT)
    assert inv.provider == "fake-cloud"
    assert inv.invoice_number == "INV-1001" and inv.total == Decimal("28.05")
    assert inv.invoice_date == dt.date(2026, 3, 14)
    assert len(inv.line_items) == 2
    assert not [n for n in inv.notes if n.code == "UNGROUNDED_VALUE"]


def test_hallucinated_values_are_discarded():
    bad = dict(GOOD, invoice_number="INV-9999", total=999.99, customer_name="Imaginary Holdings",
               invoice_date="2025-01-01")
    inv = _ex(FakeLlm(answer=bad)).extract_text(TEXT)
    # invented values never survive; rules fill the gap from the real text instead
    assert inv.invoice_number == "INV-1001"
    assert inv.total == Decimal("28.05")
    assert inv.customer_name == "Contoso Retail Group"
    assert inv.invoice_date == dt.date(2026, 3, 14)
    ungrounded = {n.field for n in inv.notes if n.code == "UNGROUNDED_VALUE"}
    assert {"invoice_number", "total", "customer_name", "invoice_date"} <= ungrounded


def test_missing_values_stay_null():
    text = "Some Vendor Ltd\nINVOICE\nInvoice No: X-77\nThank you"
    answer = {"invoice_number": "X-77", "total": None, "tax": None, "confidence": {"invoice_number": 0.9}}
    inv = _ex(FakeLlm(answer=answer)).extract_text(text)
    assert inv.invoice_number == "X-77"
    assert inv.total is None and inv.tax is None and inv.subtotal is None


def test_falls_back_to_second_provider_when_cloud_fails():
    dead, local = FailingLlm("cloud"), FakeLlm("ollama", answer=GOOD)
    inv = _ex(dead, local).extract_text(TEXT)
    assert inv.provider == "ollama"
    assert dead.calls == 1 and local.calls == 1
    assert any(n.code == "AI_FALLBACK" for n in inv.notes)


def test_circuit_breaker_skips_dead_provider():
    dead, local = FailingLlm("cloud"), FakeLlm("ollama", answer=GOOD)
    ex = _ex(dead, local)
    ex.extract_text(TEXT)
    ex.extract_text(TEXT)
    assert dead.calls == 1  # second call skipped while the circuit is open
    assert local.calls == 2


def test_all_providers_down_uses_rules():
    inv = _ex(FailingLlm("cloud"), FailingLlm("ollama")).extract_text(TEXT)
    assert inv.provider == "heuristic"
    assert inv.invoice_number == "INV-1001" and inv.total == Decimal("28.05")
    assert any(n.code == "AI_UNAVAILABLE" for n in inv.notes)


def test_invalid_json_from_model_uses_rules():
    inv = _ex(FakeLlm(answer="Sure! Here is the invoice: total is 28.05")).extract_text(TEXT)
    assert inv.provider == "heuristic"
    assert any(n.code == "AI_BAD_OUTPUT" for n in inv.notes)


def test_no_provider_configured_uses_rules():
    inv = _ex().extract_text(TEXT)
    assert inv.provider == "heuristic" and inv.total == Decimal("28.05")


# ------------------------------------------------------ rule extraction
HEADLINE = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total"]


@pytest.mark.parametrize("name", ["pdf_classic_1.pdf", "pdf_twocol_1.pdf", "pdf_minimal_1.pdf", "pdf_receipt_1.pdf"])
def test_rules_match_labels_on_digital_layouts(data_dir, samples, name):
    pages = list(read_pages(data_dir / name, "pdf"))
    inv = Extractor(use_llm=False).extract_document(pages, "pdf")[0]
    exp = samples["files"][name]["invoices"][0]
    got = inv.to_json()
    for f in HEADLINE:
        e = exp[f]
        g = got[f]
        if f in ("subtotal", "tax", "total") and e is not None:
            e, g = Decimal(e), (Decimal(str(g)) if g is not None else None)
        assert g == e, f"{name}: {f} expected {e!r} got {g!r}"
    assert len(inv.line_items) == len(exp["line_items"])


def test_multi_invoice_pdf_is_segmented(data_dir, samples):
    pages = list(read_pages(data_dir / "pdf_three_invoices.pdf", "pdf"))
    segs = segment_pages(pages)
    assert len(segs) == 3
    invs = Extractor(use_llm=False).extract_document(pages, "pdf")
    assert [i.invoice_number for i in invs] == [x["invoice_number"] for x in samples["files"]["pdf_three_invoices.pdf"]["invoices"]]


def test_multipage_invoice_stays_one_segment(data_dir, samples):
    pages = list(read_pages(data_dir / "pdf_multipage_34_items.pdf", "pdf"))
    invs = Extractor(use_llm=False).extract_document(pages, "pdf")
    assert len(invs) == 1
    assert len(invs[0].line_items) == 34
    assert invs[0].page_to == len(pages)


# ---------------------------------------------------- spreadsheet mapping
def test_register_xlsx_joins_header_and_line_sheets(data_dir, samples):
    pages = list(read_pages(data_dir / "register_2026.xlsx", "xlsx"))
    invs = Extractor(use_llm=False).extract_document(pages, "xlsx")
    exp = samples["files"]["register_2026.xlsx"]["invoices"]
    assert [i.invoice_number for i in invs] == [e["invoice_number"] for e in exp]
    first = invs[0]
    assert first.provider == "structured" and first.source_kind == "register"
    assert first.total == Decimal(exp[0]["total"])
    assert len(first.line_items) == len(exp[0]["line_items"])


def test_csv_register_with_decimal_commas(data_dir, samples):
    pages = list(read_pages(data_dir / "payables_export.csv", "csv"))
    invs = Extractor(use_llm=False).extract_document(pages, "csv")
    exp = samples["files"]["payables_export.csv"]["invoices"]
    assert [str(i.total) for i in invs] == [e["total"] for e in exp]


def test_form_style_xlsx_goes_through_text_extraction(data_dir, samples):
    pages = list(read_pages(data_dir / "form_invoice.xlsx", "xlsx"))
    invs = Extractor(use_llm=False).extract_document(pages, "xlsx")
    exp = samples["files"]["form_invoice.xlsx"]["invoices"][0]
    assert len(invs) == 1 and invs[0].source_kind == "document"
    assert invs[0].invoice_number == exp["invoice_number"]
    assert str(invs[0].total) == exp["total"]


def test_ai_and_rules_disagreement_is_flagged():
    # model picks a real number from the page, but the wrong one (a line amount as subtotal)
    wrong = dict(GOOD, subtotal=20.0)
    inv = _ex(FakeLlm(answer=wrong)).extract_text(TEXT)
    assert inv.subtotal == Decimal("20.00")  # grounded, so kept...
    assert any(n.code == "AI_RULES_DISAGREE" and n.field == "subtotal" for n in inv.notes)  # ...but flagged
    assert inv.confidence["subtotal"] <= 0.6


def test_ocr_dates_without_spaces():
    assert parse_date("InvoiceDate:September07,2026")[0] == dt.date(2026, 9, 7)
    assert parse_date("Date:22Nov 2026")[0] == dt.date(2026, 11, 22)
    assert parse_date("Market 12 2026")[0] is None
