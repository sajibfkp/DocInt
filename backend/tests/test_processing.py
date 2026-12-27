"""Document processing: type detection, digital PDF, OCR, spreadsheets, corrupted files."""
from pathlib import Path

import pytest

from app.processing.detect import UnsupportedFile, sniff
from app.processing.layout import boxes_to_lines
from app.processing.readers import CorruptFile, read_pages


def _sniff(path: Path):
    return sniff(path.read_bytes()[:8192], path.name, path)


# ------------------------------------------------------------- detection
@pytest.mark.parametrize("name,kind", [
    ("pdf_classic_1.pdf", "pdf"), ("image_classic_1.png", "image"), ("image_classic_3.jpg", "image"),
    ("image_multipage.tiff", "image"), ("register_2026.xlsx", "xlsx"), ("ledger_legacy.xls", "xls"),
    ("payables_export.csv", "csv"),
])
def test_sniff_supported(data_dir, name, kind):
    assert _sniff(data_dir / name)[0] == kind


def test_sniff_rejects_fake_image(data_dir):
    with pytest.raises(UnsupportedFile):
        _sniff(data_dir / "bad_fake_image.png")


def test_sniff_rejects_empty(data_dir):
    with pytest.raises(UnsupportedFile, match="empty"):
        _sniff(data_dir / "bad_empty.csv")


def test_sniff_rejects_extension_mismatch(data_dir, tmp_path):
    p = tmp_path / "invoice.csv"
    p.write_bytes((data_dir / "pdf_classic_1.pdf").read_bytes())
    with pytest.raises(UnsupportedFile):
        _sniff(p)


def test_sniff_rejects_unknown_extension(tmp_path):
    p = tmp_path / "evil.exe"
    p.write_bytes(b"MZ\x90\x00")
    with pytest.raises(UnsupportedFile):
        _sniff(p)


# --------------------------------------------------------------- layout
def test_boxes_to_lines_keeps_table_rows_together():
    boxes = [(10, 100, 60, 110, "Widget"), (200, 101, 210, 111, "2"), (300, 99, 340, 109, "10.00"),
             (10, 120, 60, 130, "Total"), (300, 121, 340, 131, "20.00")]
    assert boxes_to_lines(boxes).splitlines() == ["Widget   2   10.00", "Total   20.00"]


# ------------------------------------------------------------------ PDF
def test_digital_pdf_uses_text_layer(data_dir):
    pages = list(read_pages(data_dir / "pdf_classic_1.pdf", "pdf"))
    assert len(pages) == 1 and pages[0].source == "text"
    assert "Invoice No" in pages[0].text


def test_multipage_pdf(data_dir):
    pages = list(read_pages(data_dir / "pdf_multipage_34_items.pdf", "pdf"))
    assert len(pages) >= 2
    assert all(p.source == "text" for p in pages)


def test_scanned_pdf_falls_back_to_ocr(data_dir, samples):
    pages = list(read_pages(data_dir / "scan_classic_1.pdf", "pdf"))
    assert pages[0].source == "ocr"
    assert pages[0].ocr_confidence > 0.8
    assert samples["files"]["scan_classic_1.pdf"]["invoices"][0]["invoice_number"] in pages[0].text


def test_corrupted_pdf_raises(data_dir):
    with pytest.raises(CorruptFile) as err:
        list(read_pages(data_dir / "bad_corrupted.pdf", "pdf"))
    # the message reaches API clients: it must not reveal server paths
    assert str(data_dir) not in str(err.value) and "bad_corrupted" not in str(err.value)


def test_encrypted_pdf_raises(data_dir):
    with pytest.raises(CorruptFile, match="password"):
        list(read_pages(data_dir / "bad_encrypted.pdf", "pdf"))


# ---------------------------------------------------------------- images
def test_png_ocr(data_dir, samples):
    pages = list(read_pages(data_dir / "image_classic_1.png", "image"))
    assert pages[0].source == "ocr"
    assert samples["files"]["image_classic_1.png"]["invoices"][0]["invoice_number"] in pages[0].text


def test_multiframe_tiff_gives_one_page_per_frame(data_dir):
    pages = list(read_pages(data_dir / "image_multipage.tiff", "image"))
    assert len(pages) == 2
    assert "TIF-2026-1" in pages[0].text and "TIF-2026-2" in pages[1].text


def test_poor_quality_jpeg_still_reads_text(data_dir):
    pages = list(read_pages(data_dir / "image_minimal_4_poor.jpg", "image"))
    assert len(pages[0].text) > 100
    assert pages[0].ocr_confidence is not None


def test_truncated_image_raises(data_dir, tmp_path):
    p = tmp_path / "half.png"
    p.write_bytes((data_dir / "image_classic_1.png").read_bytes()[:3000])
    with pytest.raises(CorruptFile):
        list(read_pages(p, "image"))


# ---------------------------------------------------------- spreadsheets
def test_xlsx_multiple_sheets(data_dir):
    pages = list(read_pages(data_dir / "register_2026.xlsx", "xlsx"))
    assert [p.sheet_name for p in pages] == ["Invoices", "Line Items", "Notes"]
    assert all(p.source == "sheet" and p.frame is not None for p in pages)


def test_xls_legacy(data_dir):
    pages = list(read_pages(data_dir / "ledger_legacy.xls", "xls"))
    assert pages[0].sheet_name == "AP Ledger" and "Inv No" in pages[0].text


def test_csv_semicolon_cp1252(data_dir):
    pages = list(read_pages(data_dir / "payables_export.csv", "csv"))
    assert pages[0].frame.shape[1] == 8


def test_corrupted_xlsx_raises(data_dir):
    with pytest.raises(CorruptFile):
        list(read_pages(data_dir / "bad_corrupted.xlsx", "xlsx"))


def test_with_database_keeps_unix_socket_path():
    from app.db import with_database

    # Linux pgserver: socket directory in the query string (must not be touched)
    assert with_database("postgresql://postgres:@/postgres?host=/home/user/app/storage/pgdata", "docint") == \
        "postgresql://postgres:@/docint?host=/home/user/app/storage/pgdata"
    # Windows pgserver: TCP host and port
    assert with_database("postgresql://postgres:@localhost:5432/postgres", "docint") == \
        "postgresql://postgres:@localhost:5432/docint"
