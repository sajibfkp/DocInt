"""Generate the labeled sample dataset (synthetic, fictitious companies).

    python samples/generate_samples.py              -> samples/data/* + samples/labels.json
    python samples/generate_samples.py --large      -> also samples/large/invoices_1000_pages.pdf

Covers: digital PDFs in 4 layouts, multi-page and multi-invoice PDFs, scanned
(image-only) PDFs, PNG/JPG/TIFF (incl. poor quality and multi-frame TIFF),
XLSX (multi-sheet register), XLS, CSV (semicolon, cp1252), a form-style XLSX,
and failure cases (corrupted PDF/XLSX, encrypted PDF, empty CSV, fake PNG),
plus validation cases (wrong total, missing fields, duplicate invoice,
line-item math error) and register rows that deliberately disagree with the PDFs.
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import random
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import A4, LETTER
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
LARGE = ROOT / "large"

SUPPLIERS = ["Northwind Traders Ltd", "Acme Industrial Supplies Inc", "Blue Harbor Logistics GmbH",
             "Sunrise Office Solutions LLC", "Delta Electronics Pvt Ltd", "Greenleaf Catering Co",
             "Orion Facility Services", "Maple Leaf Printing Corp"]
CUSTOMERS = ["Contoso Retail Group", "Fabrikam Manufacturing", "Tailspin Toys Ltd", "Wide World Importers",
             "Litware Consulting", "Adventure Works Cycles", "Proseware Analytics"]
PRODUCTS = [("Office chair ergonomic", 80, 260), ("A4 copy paper (box)", 18, 45), ("Laser toner cartridge", 45, 140),
            ("Network switch 24-port", 150, 600), ("Consulting hours", 60, 180), ("Catering lunch package", 9, 25),
            ("Delivery and handling", 15, 90), ("Wireless keyboard", 20, 70), ("Monitor 27 inch", 160, 420),
            ("Cleaning service visit", 40, 160), ("Software licence (annual)", 99, 900), ("USB-C docking station", 70, 230),
            ("Safety gloves (pack of 12)", 8, 30), ("Printed brochures (100)", 35, 120), ("Pallet storage per week", 12, 40)]
TAX_RATES = [Decimal("0.05"), Decimal("0.075"), Decimal("0.10"), Decimal("0.15"), Decimal("0.20")]
D2 = Decimal("0.01")


def q2(x) -> Decimal:
    return Decimal(x).quantize(D2, rounding=ROUND_HALF_UP)


def fmt(x: Decimal, style: str = "us") -> str:
    s = f"{x:,.2f}"
    if style == "eu":
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    return s


def make_invoice(rng: random.Random, number: str, n_items: int | None = None, currency="USD", **over) -> dict:
    n = n_items or rng.randint(1, 7)
    items = []
    for prod, lo, hi in rng.sample(PRODUCTS, k=min(n, len(PRODUCTS))) if n <= len(PRODUCTS) else \
            [rng.choice(PRODUCTS) for _ in range(n)]:
        qty = rng.randint(1, 12)
        unit = q2(Decimal(rng.randint(lo * 100, hi * 100)) / 100)
        items.append({"description": prod, "quantity": qty, "unit_price": unit, "amount": q2(unit * qty)})
    subtotal = q2(sum(i["amount"] for i in items))
    rate = rng.choice(TAX_RATES)
    tax = q2(subtotal * rate)
    inv = {
        "invoice_number": number,
        "invoice_date": dt.date(2026, rng.randint(1, 11), rng.randint(1, 28)),
        "supplier_name": rng.choice(SUPPLIERS),
        "customer_name": rng.choice(CUSTOMERS),
        "currency": currency,
        "subtotal": subtotal, "tax": tax, "total": q2(subtotal + tax), "tax_rate": rate,
        "line_items": items,
    }
    inv.update(over)
    return inv


# ----------------------------------------------------------------- layouts
def _table(c, x_cols, y, rows, font=9, leading=15, page_h=None, on_new_page=None, bottom=120):
    c.setFont("Helvetica", font)
    for r in rows:
        if y < bottom and on_new_page:
            y = on_new_page()
            c.setFont("Helvetica", font)
        for (x, align), text in zip(x_cols, r):
            (c.drawRightString if align == "r" else c.drawString)(x, y, text)
        y -= leading
    return y


def draw_classic(c, inv, w, h):
    """Layout A: supplier header top-left, INVOICE top-right, Bill To block, USD 'Total Due'."""
    cur = inv["currency"]

    def header(cont=False):
        c.setFont("Helvetica-Bold", 16)
        c.drawString(50, h - 60, inv["supplier_name"])
        c.setFont("Helvetica", 9)
        c.drawString(50, h - 76, "221 Market Street, Springfield")
        c.setFont("Helvetica-Bold", 20)
        c.drawRightString(w - 50, h - 60, "INVOICE")
        c.setFont("Helvetica", 10)
        c.drawRightString(w - 50, h - 80, f"Invoice No: {inv['invoice_number']}")
        if inv.get("invoice_date"):
            c.drawRightString(w - 50, h - 95, f"Invoice Date: {inv['invoice_date'].strftime('%B %d, %Y')}")
        if cont:
            c.drawRightString(w - 50, h - 110, "(continued)")
        return h - 130

    y = header()
    if inv.get("customer_name"):
        c.setFont("Helvetica-Bold", 10)
        c.drawString(50, y, "Bill To:")
        c.setFont("Helvetica", 10)
        c.drawString(50, y - 15, inv["customer_name"])
        c.drawString(50, y - 29, "45 Harbour Road, Riverside")
    y -= 60
    cols = [(50, "l"), (330, "r"), (430, "r"), (w - 50, "r")]
    c.setFont("Helvetica-Bold", 9)
    for (x, a), t in zip(cols, ["Description", "Qty", "Unit Price", "Amount"]):
        (c.drawRightString if a == "r" else c.drawString)(x, y, t)
    y -= 16

    def new_page():
        c.showPage()
        return header(cont=True) - 20

    rows = [[i["description"], str(i["quantity"]), fmt(i["unit_price"]), fmt(i["amount"])] for i in inv["line_items"]]
    y = _table(c, cols, y, rows, on_new_page=new_page)
    if y < 140:
        y = new_page()
    y -= 10
    c.setFont("Helvetica", 10)
    c.drawRightString(430, y, "Subtotal")
    c.drawRightString(w - 50, y, f"{cur} {fmt(inv['subtotal'])}")
    if inv.get("tax") is not None:
        c.drawRightString(430, y - 16, f"Tax ({inv['tax_rate'] * 100:g}%)")
        c.drawRightString(w - 50, y - 16, f"{cur} {fmt(inv['tax'])}")
    c.setFont("Helvetica-Bold", 11)
    c.drawRightString(430, y - 34, "Total Due")
    c.drawRightString(w - 50, y - 34, f"{cur} {fmt(inv['printed_total'] if 'printed_total' in inv else inv['total'])}")
    c.setFont("Helvetica", 8)
    c.drawString(50, 60, "Payment terms: 30 days. Thank you for your business.")


def draw_twocol(c, inv, w, h):
    """Layout B: TAX INVOICE, From/Bill To columns, EUR with European number format, DD/MM/YYYY."""
    c.setFont("Helvetica-Bold", 18)
    c.drawString(50, h - 60, "TAX INVOICE")
    c.setFont("Helvetica", 10)
    c.drawString(50, h - 90, "From:")
    c.drawString(300, h - 90, "Bill To:")
    c.setFont("Helvetica-Bold", 10)
    c.drawString(50, h - 105, inv["supplier_name"])
    c.drawString(300, h - 105, inv["customer_name"])
    c.setFont("Helvetica", 9)
    c.drawString(50, h - 119, "Hafenstrasse 12, Hamburg")
    c.drawString(300, h - 119, "VAT No: DE811234567")
    c.setFont("Helvetica", 10)
    c.drawString(50, h - 150, f"Invoice #: {inv['invoice_number']}")
    c.drawString(300, h - 150, f"Date: {inv['invoice_date'].strftime('%d/%m/%Y')}")
    y = h - 185
    cols = [(50, "l"), (330, "r"), (430, "r"), (w - 50, "r")]
    c.setFont("Helvetica-Bold", 9)
    for (x, a), t in zip(cols, ["Item", "Qty", "Rate", "Line Total"]):
        (c.drawRightString if a == "r" else c.drawString)(x, y, t)
    rows = [[i["description"], str(i["quantity"]), fmt(i["unit_price"], "eu"), fmt(i["amount"], "eu")]
            for i in inv["line_items"]]
    y = _table(c, cols, y - 16, rows) - 10
    c.setFont("Helvetica", 10)
    c.drawRightString(430, y, "Sub-total")
    c.drawRightString(w - 50, y, f"€ {fmt(inv['subtotal'], 'eu')}")
    c.drawRightString(430, y - 16, f"VAT {inv['tax_rate'] * 100:g}%")
    c.drawRightString(w - 50, y - 16, f"€ {fmt(inv['tax'], 'eu')}")
    c.setFont("Helvetica-Bold", 11)
    c.drawRightString(430, y - 34, "Grand Total")
    c.drawRightString(w - 50, y - 34, f"€ {fmt(inv['total'], 'eu')}")
    c.setFont("Helvetica", 8)
    c.drawString(50, 60, "Amounts in EUR. Reverse charge does not apply.")


def draw_minimal(c, inv, w, h):
    """Layout C: labelled lines, invoice number on the line below its label, GBP, ISO dates."""
    c.setFont("Helvetica-Bold", 14)
    c.drawString(50, h - 55, "Invoice")
    c.setFont("Helvetica", 10)
    y = h - 85
    c.drawString(50, y, f"Supplier: {inv['supplier_name']}")
    if inv.get("customer_name"):
        c.drawString(50, y - 15, f"Customer: {inv['customer_name']}")
    c.drawString(380, y, "Invoice Number")
    c.setFont("Helvetica-Bold", 10)
    c.drawString(380, y - 15, inv["invoice_number"])
    c.setFont("Helvetica", 10)
    if inv.get("invoice_date"):
        c.drawString(380, y - 35, f"Issue Date: {inv['invoice_date'].isoformat()}")
    c.drawString(380, y - 50, f"Due Date: {(inv['invoice_date'] or dt.date(2026, 1, 1)) + dt.timedelta(days=30)}")
    y -= 90
    cols = [(50, "l"), (330, "r"), (430, "r"), (w - 50, "r")]
    c.setFont("Helvetica-Bold", 9)
    for (x, a), t in zip(cols, ["Description", "Quantity", "Price", "Amount"]):
        (c.drawRightString if a == "r" else c.drawString)(x, y, t)
    rows = [[i["description"], str(i["quantity"]), f"£{fmt(i['unit_price'])}", f"£{fmt(i['amount'])}"]
            for i in inv["line_items"]]
    y = _table(c, cols, y - 16, rows) - 10
    c.setFont("Helvetica", 10)
    c.drawRightString(430, y, "Net Amount")
    c.drawRightString(w - 50, y, f"£{fmt(inv['subtotal'])}")
    c.drawRightString(430, y - 16, f"GST {inv['tax_rate'] * 100:g}%")
    c.drawRightString(w - 50, y - 16, f"£{fmt(inv['tax'])}")
    c.setFont("Helvetica-Bold", 11)
    c.drawRightString(430, y - 34, "Amount Due")
    c.drawRightString(w - 50, y - 34, f"£{fmt(inv.get('printed_total', inv['total']))}")
    c.setFont("Helvetica", 8)
    c.drawString(50, 60, "All prices in GBP.")


def draw_receipt(c, inv, w, h):
    """Layout D: narrow receipt style, Vendor/Bill No, '03 Mar 2026', currency code totals."""
    cur = inv["currency"]
    c.setFont("Helvetica-Bold", 15)
    c.drawCentredString(w / 2, h - 55, inv["supplier_name"])
    c.setFont("Helvetica", 10)
    c.drawCentredString(w / 2, h - 72, "SALES INVOICE")
    y = h - 105
    c.drawString(60, y, f"Bill No: {inv['invoice_number']}")
    c.drawString(330, y, f"Date: {inv['invoice_date'].strftime('%d %b %Y')}")
    c.drawString(60, y - 16, f"Customer: {inv['customer_name']}")
    y -= 50
    cols = [(60, "l"), (330, "r"), (430, "r"), (w - 60, "r")]
    c.setFont("Helvetica-Bold", 9)
    for (x, a), t in zip(cols, ["Description", "Qty", "Rate", "Amount"]):
        (c.drawRightString if a == "r" else c.drawString)(x, y, t)
    rows = [[i["description"], str(i["quantity"]), fmt(i["unit_price"]), fmt(i["amount"])] for i in inv["line_items"]]
    y = _table(c, cols, y - 16, rows, font=10, leading=16) - 12
    c.setFont("Helvetica", 11)
    c.drawRightString(430, y, "Subtotal")
    c.drawRightString(w - 60, y, f"{cur} {fmt(inv['subtotal'])}")
    c.drawRightString(430, y - 18, "Sales Tax")
    c.drawRightString(w - 60, y - 18, f"{cur} {fmt(inv['tax'])}")
    c.setFont("Helvetica-Bold", 12)
    c.drawRightString(430, y - 38, "TOTAL")
    c.drawRightString(w - 60, y - 38, f"{cur} {fmt(inv['total'])}")


LAYOUTS = {"classic": draw_classic, "twocol": draw_twocol, "minimal": draw_minimal, "receipt": draw_receipt}


def pdf_bytes(invoices: list[tuple[str, dict]], pagesize=A4, encrypt: str | None = None) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=pagesize, encrypt=encrypt)
    w, h = pagesize
    for layout, inv in invoices:
        LAYOUTS[layout](c, inv, w, h)
        c.showPage()
    c.save()
    return buf.getvalue()


def render_pages(pdf: bytes, dpi: int) -> list[Image.Image]:
    import pymupdf as fitz

    out = []
    with fitz.open(stream=pdf, filetype="pdf") as d:
        for p in d:
            pix = p.get_pixmap(dpi=dpi)
            out.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
    return out


def degrade(img: Image.Image, rng: random.Random, angle: float, blur: float, noise: int) -> Image.Image:
    import numpy as np

    img = img.convert("L").rotate(angle, expand=True, fillcolor=255)
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    arr = np.asarray(img).astype("int16")
    if noise:
        nprng = np.random.default_rng(rng.randint(0, 10_000))
        arr = arr + nprng.normal(0, noise, arr.shape).astype("int16")
        arr = (arr * 0.9 + 18).clip(0, 255)          # greyish scan background
    return Image.fromarray(arr.astype("uint8"))


# ------------------------------------------------------------------ labels
def label(inv: dict, **extra) -> dict:
    return {
        "invoice_number": inv["invoice_number"],
        "invoice_date": inv["invoice_date"].isoformat() if inv.get("invoice_date") else None,
        "supplier_name": inv["supplier_name"],
        "customer_name": inv.get("customer_name"),
        "currency": inv["currency"],
        "subtotal": str(inv["subtotal"]) if inv.get("subtotal") is not None else None,
        "tax": str(inv["tax"]) if inv.get("tax") is not None else None,
        "total": str(inv.get("printed_total", inv["total"])),
        "line_items": [{"description": i["description"], "quantity": str(i["quantity"]),
                        "unit_price": str(i["unit_price"]), "amount": str(i["amount"])} for i in inv["line_items"]],
        **extra,
    }


def generate(seed: int = 2026) -> dict:
    rng = random.Random(seed)
    DATA.mkdir(parents=True, exist_ok=True)
    for f in DATA.iterdir():
        f.unlink()
    labels: dict[str, dict] = {}

    def save(name: str, data: bytes, entry: dict):
        (DATA / name).write_bytes(data)
        labels[name] = entry

    pool = []  # invoices reused by the registers (cross verification)

    # --- digital PDFs, 4 layouts -----------------------------------------
    specs = [("classic", "USD", "INV-2026-{:04d}"), ("twocol", "EUR", "NW/26/{:04d}"),
             ("minimal", "GBP", "AC-{:06d}"), ("receipt", "USD", "BH2026-{:03d}")]
    k = 0
    for layout, cur, pat in specs:
        for j in range(3):
            k += 1
            inv = make_invoice(rng, pat.format(100 + k * 7), currency=cur)
            if layout == "twocol":
                inv["invoice_date"] = inv["invoice_date"].replace(day=rng.randint(13, 28))
            pool.append(inv)
            save(f"pdf_{layout}_{j + 1}.pdf", pdf_bytes([(layout, inv)]),
                 {"type": "pdf", "category": "digital_pdf", "expect": "success", "invoices": [label(inv)],
                  "expect_issues": []})

    # --- multi-page (30 line items) --------------------------------------
    big = make_invoice(rng, "INV-2026-0901", n_items=34, currency="USD")
    save("pdf_multipage_34_items.pdf", pdf_bytes([("classic", big)], pagesize=LETTER),
         {"type": "pdf", "category": "multipage_pdf", "expect": "success", "invoices": [label(big)], "expect_issues": []})

    # --- multi-invoice PDF ------------------------------------------------
    multi = [make_invoice(rng, f"INV-2026-07{n:02d}") for n in range(1, 4)]
    save("pdf_three_invoices.pdf", pdf_bytes([("classic", m) for m in multi]),
         {"type": "pdf", "category": "multi_invoice_pdf", "expect": "success",
          "invoices": [label(m) for m in multi], "expect_issues": []})

    # --- validation cases -------------------------------------------------
    wrong = make_invoice(rng, "INV-2026-0666")
    wrong["printed_total"] = wrong["total"] + Decimal("100.00")
    save("pdf_wrong_total.pdf", pdf_bytes([("classic", wrong)]),
         {"type": "pdf", "category": "validation", "expect": "success", "invoices": [label(wrong)],
          "expect_issues": ["TOTAL_MISMATCH"]})

    missing = make_invoice(rng, "AC-000777", currency="GBP", invoice_date=None, customer_name=None)
    save("pdf_missing_fields.pdf", pdf_bytes([("minimal", missing)]),
         {"type": "pdf", "category": "validation", "expect": "success", "invoices": [label(missing)],
          "expect_issues": ["MISSING_FIELD"]})

    mathbad = make_invoice(rng, "INV-2026-0555", n_items=3)
    mathbad["line_items"][1] = dict(mathbad["line_items"][1], amount=mathbad["line_items"][1]["amount"] + Decimal("10.00"))
    mathbad["subtotal"] = q2(sum(i["amount"] for i in mathbad["line_items"]))
    mathbad["tax"] = q2(mathbad["subtotal"] * mathbad["tax_rate"])
    mathbad["total"] = mathbad["subtotal"] + mathbad["tax"]
    save("pdf_line_math_error.pdf", pdf_bytes([("classic", mathbad)]),
         {"type": "pdf", "category": "validation", "expect": "success", "invoices": [label(mathbad)],
          "expect_issues": ["LINE_ITEM_MATH"]})

    dup_src = pool[0]  # same invoice re-sent in another layout -> duplicate
    save("pdf_duplicate_of_classic_1.pdf", pdf_bytes([("receipt", dup_src)]),
         {"type": "pdf", "category": "validation", "expect": "success", "invoices": [label(dup_src)],
          "expect_issues": ["DUPLICATE_INVOICE"], "requires": ["pdf_classic_1.pdf"]})

    # --- scanned PDFs (image only) ---------------------------------------
    for j, layout in enumerate(["classic", "minimal", "twocol"], 1):
        cur = {"classic": "USD", "minimal": "GBP", "twocol": "EUR"}[layout]
        inv = make_invoice(rng, f"SC-2026-{300 + j}", currency=cur)
        if layout == "twocol":
            inv["invoice_date"] = inv["invoice_date"].replace(day=rng.randint(13, 28))
        img = degrade(render_pages(pdf_bytes([(layout, inv)]), 200)[0], rng, angle=rng.uniform(-1.2, 1.2),
                      blur=0.6, noise=10)
        buf = io.BytesIO()
        img.save(buf, format="PDF", resolution=200)
        save(f"scan_{layout}_{j}.pdf", buf.getvalue(),
             {"type": "pdf", "category": "scanned_pdf", "expect": "success", "invoices": [label(inv)],
              "expect_issues": []})

    # --- images ----------------------------------------------------------
    for j, (layout, fmt_, quality) in enumerate([("classic", "PNG", None), ("receipt", "PNG", None),
                                                  ("classic", "JPEG", 85), ("minimal", "JPEG", 30)], 1):
        cur = {"classic": "USD", "minimal": "GBP", "receipt": "USD"}[layout]
        inv = make_invoice(rng, f"IMG-{2026}-{j:03d}", currency=cur)
        poor = quality == 30
        img = render_pages(pdf_bytes([(layout, inv)]), 110 if poor else 160)[0]
        if poor:
            img = degrade(img, rng, angle=2.0, blur=0.8, noise=14)
        buf = io.BytesIO()
        ext = "png" if fmt_ == "PNG" else "jpg"
        img.save(buf, format=fmt_, **({"quality": quality} if quality else {}))
        save(f"image_{layout}_{j}{'_poor' if poor else ''}.{ext}", buf.getvalue(),
             {"type": "image", "category": "image_poor" if poor else "image", "expect": "success",
              "invoices": [label(inv)], "expect_issues": []})

    tif_invs = [make_invoice(rng, f"TIF-2026-{n}") for n in (1, 2)]
    frames = [degrade(render_pages(pdf_bytes([("classic", t)]), 170)[0], rng, 0.5, 0, 6) for t in tif_invs]
    buf = io.BytesIO()
    frames[0].save(buf, format="TIFF", save_all=True, append_images=frames[1:], compression="tiff_deflate")
    save("image_multipage.tiff", buf.getvalue(),
         {"type": "image", "category": "tiff_multipage", "expect": "success",
          "invoices": [label(t) for t in tif_invs], "expect_issues": []})

    # --- spreadsheets (registers matching PDFs for cross verification) ---
    import openpyxl

    reg = pool[:6]
    extra = make_invoice(rng, "INV-2026-0999")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoices"
    ws.append(["Invoice Register — Q1-Q4 2026"])
    ws.append([])
    ws.append(["Invoice No", "Invoice Date", "Supplier", "Customer", "Currency", "Subtotal", "Tax", "Total"])
    reg_labels = []
    for n, inv in enumerate(reg + [extra]):
        total = inv["total"] + (Decimal("100.00") if n == 1 else 0)   # deliberate mismatch vs the PDF
        ws.append([inv["invoice_number"], inv["invoice_date"], inv["supplier_name"], inv["customer_name"],
                   inv["currency"], float(inv["subtotal"]), float(inv["tax"]), float(total)])
        reg_labels.append(label(dict(inv, printed_total=total)))
    ws2 = wb.create_sheet("Line Items")
    ws2.append(["Invoice No", "Description", "Qty", "Unit Price", "Amount"])
    for inv in reg + [extra]:
        for it in inv["line_items"]:
            ws2.append([inv["invoice_number"], it["description"], it["quantity"], float(it["unit_price"]),
                        float(it["amount"])])
    ws3 = wb.create_sheet("Notes")
    ws3.append(["Prepared by accounts payable. Figures exported from the ERP."])
    buf = io.BytesIO()
    wb.save(buf)
    save("register_2026.xlsx", buf.getvalue(),
         {"type": "xlsx", "category": "spreadsheet_register", "expect": "success", "invoices": reg_labels,
          # the planted +100 on row 2 also breaks subtotal + tax = total inside the register itself
          "expect_issues": ["TOTAL_MISMATCH"], "crosscheck_mismatch": [reg[1]["invoice_number"]]})

    # form-style workbook: one invoice laid out like a document (needs AI / rules, not column mapping)
    form = make_invoice(rng, "FRM-2026-044", n_items=3)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoice"
    ws.append([form["supplier_name"]])
    ws.append(["INVOICE"])
    ws.append(["Invoice No:", form["invoice_number"]])
    ws.append(["Invoice Date:", form["invoice_date"].strftime("%B %d, %Y")])
    ws.append(["Bill To:", form["customer_name"]])
    ws.append([])
    ws.append(["Description", "Qty", "Unit Price", "Amount"])
    for it in form["line_items"]:
        ws.append([it["description"], it["quantity"], f"{it['unit_price']:.2f}", f"{it['amount']:.2f}"])
    ws.append([])
    ws.append(["", "", "Subtotal", f"USD {form['subtotal']:.2f}"])
    ws.append(["", "", "Tax", f"USD {form['tax']:.2f}"])
    ws.append(["", "", "Total Due", f"USD {form['total']:.2f}"])
    buf = io.BytesIO()
    wb.save(buf)
    save("form_invoice.xlsx", buf.getvalue(),
         {"type": "xlsx", "category": "spreadsheet_form", "expect": "success", "invoices": [label(form)],
          "expect_issues": []})

    import xlwt

    xreg = pool[6:9]
    book = xlwt.Workbook()
    sh = book.add_sheet("AP Ledger")
    for col, hname in enumerate(["Inv No", "Date", "Vendor", "Client", "Net", "VAT", "Gross", "Currency"]):
        sh.write(0, col, hname)
    date_style = xlwt.easyxf(num_format_str="YYYY-MM-DD")
    for r, inv in enumerate(xreg, 1):
        sh.write(r, 0, inv["invoice_number"])
        sh.write(r, 1, dt.datetime.combine(inv["invoice_date"], dt.time()), date_style)
        sh.write(r, 2, inv["supplier_name"])
        sh.write(r, 3, inv["customer_name"])
        sh.write(r, 4, float(inv["subtotal"]))
        sh.write(r, 5, float(inv["tax"]))
        sh.write(r, 6, float(inv["total"]))
        sh.write(r, 7, inv["currency"])
    buf = io.BytesIO()
    book.save(buf)
    xls_labels = [dict(label(i), line_items=[]) for i in xreg]
    save("ledger_legacy.xls", buf.getvalue(),
         {"type": "xls", "category": "spreadsheet_register", "expect": "success", "invoices": xls_labels,
          "expect_issues": []})

    creg = pool[9:12]
    lines = ["Invoice #;Date;Vendor;Client;Net;VAT;Gross;Currency"]
    for inv in creg:
        lines.append(";".join([inv["invoice_number"], inv["invoice_date"].isoformat(), inv["supplier_name"],
                               inv["customer_name"], f"{inv['subtotal']:.2f}".replace(".", ","),
                               f"{inv['tax']:.2f}".replace(".", ","), f"{inv['total']:.2f}".replace(".", ","),
                               inv["currency"]]))
    save("payables_export.csv", ("\r\n".join(lines) + "\r\n").encode("cp1252"),
         {"type": "csv", "category": "spreadsheet_register", "expect": "success",
          "invoices": [dict(label(i), line_items=[]) for i in creg], "expect_issues": []})

    # --- failure cases ----------------------------------------------------
    save("bad_corrupted.pdf", b"%PDF-1.7\n" + bytes(rng.randrange(256) for _ in range(4000)),
         {"type": "pdf", "category": "corrupted", "expect": "fail"})
    save("bad_encrypted.pdf", pdf_bytes([("classic", make_invoice(rng, "ENC-1"))], encrypt="secret-pass"),
         {"type": "pdf", "category": "corrupted", "expect": "fail"})
    save("bad_corrupted.xlsx", b"PK\x03\x04" + bytes(rng.randrange(256) for _ in range(3000)),
         {"type": "xlsx", "category": "corrupted", "expect": "fail"})
    save("bad_empty.csv", b"", {"type": "csv", "category": "corrupted", "expect": "reject"})
    save("bad_fake_image.png", b"this is not an image, just text renamed to .png\n" * 20,
         {"type": "image", "category": "corrupted", "expect": "reject"})

    out = {"generated": dt.date.today().isoformat(), "seed": seed, "files": labels}
    (ROOT / "labels.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out


def generate_large(pages: int = 1000, seed: int = 7) -> Path:
    """1000-page digital PDF: 500 two-page invoices (performance test)."""
    rng = random.Random(seed)
    LARGE.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=LETTER)
    w, h = LETTER
    labels = []
    for n in range(pages // 2):
        inv = make_invoice(rng, f"BULK-{n + 1:05d}", n_items=34)   # 34 items -> 2 pages in the classic layout
        draw_classic(c, inv, w, h)
        c.showPage()
        labels.append(label(inv))
    c.save()
    path = LARGE / f"invoices_{pages}_pages.pdf"
    path.write_bytes(buf.getvalue())
    (LARGE / "labels_large.json").write_text(json.dumps({"file": path.name, "invoices": labels}), encoding="utf-8")
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--large", action="store_true", help="also build the 1000-page PDF")
    a = ap.parse_args()
    res = generate()
    print(f"wrote {len(res['files'])} files to {DATA}")
    if a.large:
        p = generate_large()
        print(f"wrote {p}")
    sys.exit(0)
