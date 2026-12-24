"""Rule-based extractor: last resort when no LLM answers, and a gap-filler for LLM output.

Every value it returns was read from the text (so it is grounded by construction);
confidence is lower for positional guesses than for labelled values.
"""
from __future__ import annotations

import re
from decimal import Decimal

from .normalize import money, normalize_currency, parse_amount, parse_date
from .schema import ExtractedInvoice, LineItem

INV_NO = re.compile(
    r"\b(?:invoice|inv|bill)\s*(?:no\.?|number|num|nr\.?|#|id)\s*[:#.\-]?\s*"
    r"([A-Z0-9][A-Z0-9\-/_.]*\d[A-Z0-9\-/_.]*)", re.I)
INV_NO_COLON = re.compile(r"\binvoice\s*[:#]\s*([A-Z0-9][A-Z0-9\-/_.]*\d[A-Z0-9\-/_.]*)", re.I)
INV_NO_LABEL_ONLY = re.compile(r"\b(?:invoice|inv)\s*(?:no\.?|number|num|nr\.?|#)\s*[:#]?\s*$", re.I)

DATE_LABEL = re.compile(r"\b(invoice\s*date|date\s*of\s*issue|issue\s*date|issued\s*on|date\s*issued|date)\b\s*[:.]?", re.I)
DUE_LABEL = re.compile(r"\b(due|delivery|ship|order|po|payment)\b", re.I)

SUPPLIER_LABEL = re.compile(r"^\s*(from|supplier|vendor|seller|issued\s*by|billed\s*by|sold\s*by)\b\s*[:\-]?\s*", re.I)
CUSTOMER_LABEL = re.compile(r"\b(bill(?:ed)?\s*to|sold\s*to|customer|client|buyer|invoice\s*to)\b\s*[:\-]?\s*", re.I)

SUBTOTAL_LABEL = re.compile(r"\b(sub\s*-?\s*total|net\s*(?:amount|total)|total\s*(?:before|excl\.?|excluding)\s*(?:tax|vat))\b", re.I)
TAX_LABEL = re.compile(r"\b(tax|vat|gst|hst|sales\s*tax)(?![a-z])", re.I)
TAX_NOT = re.compile(r"\b(tax|vat|gst)\s*(id|no\.?|number|reg|registration|#)|\bgstin\b|\bincl(?:uding|\.)?\s*(?:tax|vat)\b", re.I)
TOTAL_STRONG = re.compile(r"\b(grand\s*total|total\s*due|total\s*amount|amount\s*due|balance\s*due|invoice\s*total|total\s*payable|amount\s*payable)\b", re.I)
TOTAL_WEAK = re.compile(r"\btotal\b", re.I)

AMOUNT_TOKEN = re.compile(r"\(?-?(?:\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)\)?(?![\d%])")
LINE_ITEM = re.compile(
    r"^(?P<desc>.*?[A-Za-z].*?)\s+(?P<qty>\d+(?:[.,]\d+)?)\s+(?:[A-Z]{3}\s*|[$€£¥₹৳]\s*)?(?P<unit>-?[\d.,]*\d[.,]\d{2})"
    r"\s+(?:[A-Z]{3}\s*|[$€£¥₹৳]\s*)?(?P<amt>-?[\d.,]*\d[.,]\d{2})\s*$")
HEADER_WORDS = re.compile(r"\b(description|qty|quantity|unit\s*price|rate|amount)\b", re.I)


def _lines(text: str) -> list[str]:
    return [l.strip() for l in text.splitlines() if l.strip()]


def line_amounts(line: str) -> list[Decimal]:
    out = []
    for m in AMOUNT_TOKEN.finditer(line):
        tail = line[m.end():m.end() + 2]
        if "%" in tail:
            continue
        d = parse_amount(m.group(0))
        if d is not None:
            out.append(d)
    return out


def find_invoice_number(text: str) -> str | None:
    lines = _lines(text)
    for i, line in enumerate(lines):
        if re.search(r"\bdate\b", line, re.I) and not re.search(r"(no\.?|number|#)", line, re.I):
            continue
        m = INV_NO.search(line) or INV_NO_COLON.search(line)
        if m:
            return m.group(1).rstrip(".")
        if INV_NO_LABEL_ONLY.search(line) and i + 1 < len(lines):
            # label alone (possibly in a right-hand column): value sits below it on the next line
            col = len(re.split(r"\s{3,}", line)) - 1
            below = re.split(r"\s{3,}", lines[i + 1])
            cands = ([below[col]] if col < len(below) else []) + below[::-1]
            for seg in cands:
                for tok in seg.split():
                    if (re.search(r"\d", tok) and re.match(r"^[A-Z0-9][A-Z0-9\-/_.]*$", tok, re.I)
                            and not re.match(r"^\d{4}-\d{2}-\d{2}$", tok)):
                        return tok
    return None


def _value_after(label_re: re.Pattern, line: str) -> str:
    m = label_re.search(line)
    return line[m.end():].strip(" :-\t") if m else ""


def _clean_party(s: str) -> str | None:
    s = re.split(r"\s{3,}", s.strip())[0].strip(" ,:-")
    if not s or not re.search(r"[A-Za-z]{2}", s) or len(s) > 120:
        return None
    return s


def extract(text: str, date_order: str = "MDY") -> ExtractedInvoice:
    inv = ExtractedInvoice(provider="heuristic", model="rules-v1")
    lines = _lines(text)
    conf: dict[str, float] = {}

    # invoice number
    num = find_invoice_number(text)
    if num:
        inv.invoice_number, conf["invoice_number"] = num, 0.8

    # date
    for i, line in enumerate(lines):
        m = DATE_LABEL.search(line)
        if not m or DUE_LABEL.search(line[:m.start() + 12]):
            continue
        d, amb = parse_date(line[m.end():], date_order)
        if not d and i + 1 < len(lines):
            d, amb = parse_date(lines[i + 1], date_order)
        if d:
            inv.invoice_date, conf["invoice_date"] = d, (0.5 if amb else 0.8)
            break
    if not inv.invoice_date:
        for line in lines:
            if DUE_LABEL.search(line):
                continue
            d, amb = parse_date(line, date_order)
            if d:
                inv.invoice_date, conf["invoice_date"] = d, 0.45
                break

    # parties
    for i, line in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        sup_m = SUPPLIER_LABEL.search(line)
        cus_m = CUSTOMER_LABEL.search(line)
        if sup_m and cus_m and cus_m.start() > sup_m.start():
            # two-column header: "From:      Bill To:" then "Acme Ltd      Globex Inc"
            same_sup = line[sup_m.end():cus_m.start()].strip()
            same_cus = line[cus_m.end():].strip()
            cols = re.split(r"\s{3,}", nxt)
            if not inv.supplier_name:
                inv.supplier_name = _clean_party(same_sup) or (_clean_party(cols[0]) if cols else None)
            if not inv.customer_name:
                inv.customer_name = _clean_party(same_cus) or (_clean_party(cols[1]) if len(cols) > 1 else None)
            continue
        if sup_m and not inv.supplier_name:
            inv.supplier_name = _clean_party(line[sup_m.end():]) or _clean_party(nxt)
        elif cus_m and not inv.customer_name and not re.search(r"customer\s*(id|no|number|#)", line, re.I):
            inv.customer_name = _clean_party(line[cus_m.end():]) or _clean_party(nxt)
    if inv.supplier_name:
        conf["supplier_name"] = 0.75
    if inv.customer_name:
        conf["customer_name"] = 0.75
    if not inv.supplier_name:
        for line in lines[:6]:
            if re.fullmatch(r"(tax\s*)?invoice|receipt|bill", line.strip(), re.I) or ":" in line:
                continue
            cand = _clean_party(line)
            if cand and not re.search(r"\binvoice\b", cand, re.I) and not re.search(r"\d{3,}", cand):
                # letterhead next to / above an "INVOICE" title is a strong layout cue
                idx = lines.index(line)
                near_title = re.search(r"\binvoice\b", " ".join(lines[idx:idx + 2]), re.I)
                inv.supplier_name, conf["supplier_name"] = cand, 0.7 if near_title else 0.5
                break

    # totals (read bottom-up: summary block is at the end)
    strong_total = weak_total = None
    for line in lines:
        amts = line_amounts(line)
        if not amts:
            continue
        val = money(abs(amts[-1]))
        if SUBTOTAL_LABEL.search(line):
            inv.subtotal, conf["subtotal"] = val, 0.8
        elif TAX_LABEL.search(line) and not TAX_NOT.search(line) and not TOTAL_STRONG.search(line):
            inv.tax, conf["tax"] = val, 0.75
        elif TOTAL_STRONG.search(line):
            strong_total = val
        elif TOTAL_WEAK.search(line) and not re.search(r"total\s*(tax|vat|qty|items)", line, re.I):
            weak_total = val
    if strong_total is not None or weak_total is not None:
        inv.total = strong_total if strong_total is not None else weak_total
        conf["total"] = 0.85 if strong_total is not None else (0.75 if inv.subtotal is not None else 0.6)

    # currency
    cur, c = normalize_currency(None, text)
    if cur:
        inv.currency, conf["currency"] = cur, c

    # line items
    in_table = False
    for line in lines:
        if HEADER_WORDS.search(line) and len(HEADER_WORDS.findall(line)) >= 2:
            in_table = True
            continue
        if SUBTOTAL_LABEL.search(line) or TOTAL_STRONG.search(line) or TOTAL_WEAK.search(line) and in_table:
            if inv.line_items:
                in_table = False
            continue
        m = LINE_ITEM.match(line)
        if m:
            desc = re.sub(r"^\d{1,3}\s+(?=[A-Za-z])", "", m.group("desc")).strip()
            if TAX_LABEL.fullmatch(desc) or re.search(r"\b(total|subtotal|balance)\b", desc, re.I):
                continue
            inv.line_items.append(LineItem(
                description=desc, quantity=parse_amount(m.group("qty")),
                unit_price=parse_amount(m.group("unit")), amount=money(parse_amount(m.group("amt")))))

    inv.confidence = conf
    return inv
