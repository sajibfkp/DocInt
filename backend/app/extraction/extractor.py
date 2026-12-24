"""AI information extraction with anti-hallucination grounding.

Pipeline per invoice segment:
  1. ask the LLM chain (cloud -> Ollama) for JSON
  2. normalise values (amounts, ISO dates, ISO currency)
  3. GROUND every value against the source text: a value that does not appear in
     the text is removed (set to null) and an UNGROUNDED_VALUE note is recorded,
     so the system never stores an invented value
  4. fill remaining gaps from the rule-based extractor (also grounded by construction)
  5. if no LLM answered, the rule-based result is used on its own
"""
from __future__ import annotations

import difflib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from ..config import Settings, get_settings
from ..llm.router import LlmRouter, get_router
from . import heuristics
from .normalize import (amounts_in_text, dates_in_text, money, norm_key, normalize_currency, parse_amount,
                        parse_date, text_norm)
from .prompts import SYSTEM_PROMPT, USER_TEMPLATE
from .schema import HEADER_FIELDS, ExtractedInvoice, LineItem, Note
from .structured import map_sheets

log = logging.getLogger("docint.extract")


@dataclass
class Segment:
    segment_no: int
    page_from: int
    page_to: int
    text: str
    sheet_name: str | None = None


# ------------------------------------------------------------ segmentation
def segment_pages(pages) -> list[Segment]:
    """Split a multi-invoice PDF/TIFF into invoice segments using invoice-number changes per page."""
    segs: list[Segment] = []
    cur_num: str | None = None
    for p in pages:
        if not p.text.strip():
            if segs:
                segs[-1].page_to = p.page_no
            continue
        num = norm_key(heuristics.find_invoice_number(p.text))
        starts_new = (not segs) or (num is not None and cur_num is not None and num != cur_num)
        if starts_new:
            segs.append(Segment(len(segs) + 1, p.page_no, p.page_no, p.text, p.sheet_name))
            cur_num = num
        else:
            segs[-1].page_to = p.page_no
            segs[-1].text += f"\n\n--- page {p.page_no} ---\n" + p.text
            cur_num = cur_num or num
    return segs


def _budget(text: str, limit: int) -> str:
    """Keep head and tail of very long segments: header fields are at the top, totals at the end."""
    if len(text) <= limit:
        return text
    head = text[: int(limit * 0.6)]
    tail = text[-int(limit * 0.4):]
    return head + "\n\n[... middle of document omitted ...]\n\n" + tail


# ---------------------------------------------------------------- parsing
def _parse_json(text: str) -> dict | None:
    if not text:
        return None
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
                return obj if isinstance(obj, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def _clamp(v) -> float:
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return 0.5


# --------------------------------------------------------------- grounding
class Grounder:
    def __init__(self, text: str, date_order: str):
        self.text = text
        self.norm = text_norm(text)
        self.keyed = norm_key(text) or ""
        self.tokens = set(self.norm.split())
        self.amounts = amounts_in_text(text)
        self.dates = {d for d, _ in dates_in_text(text, date_order)} | {d for d, _ in dates_in_text(text, "DMY")}

    def string(self, value: str) -> bool:
        v = text_norm(value)
        if not v:
            return False
        if v in self.norm:
            return True
        toks = v.split()
        hits = sum(1 for t in toks if t in self.tokens or difflib.get_close_matches(t, self.tokens, n=1, cutoff=0.8))
        return hits / len(toks) >= 0.8

    def ident(self, value: str) -> bool:
        k = norm_key(value)
        return bool(k) and k in self.keyed

    def amount(self, value) -> bool:
        return value is not None and money(abs(value)) in self.amounts

    def date(self, value) -> bool:
        return value in self.dates


def _from_llm(obj: dict, grounder: Grounder, date_order: str) -> ExtractedInvoice:
    inv = ExtractedInvoice()
    conf_in = obj.get("confidence") if isinstance(obj.get("confidence"), dict) else {}
    conf: dict[str, float] = {}

    def note(code, sev, field, msg):
        inv.notes.append(Note(code, sev, field, msg))

    num = obj.get("invoice_number")
    if num not in (None, ""):
        num = str(num).strip()
        if grounder.ident(num):
            inv.invoice_number, conf["invoice_number"] = num, _clamp(conf_in.get("invoice_number", 0.8))
        else:
            note("UNGROUNDED_VALUE", "warning", "invoice_number", f"model returned '{num}' which is not in the text; discarded")

    d, amb = parse_date(obj.get("invoice_date"), date_order) if obj.get("invoice_date") else (None, False)
    if d:
        if grounder.date(d):
            inv.invoice_date = d
            conf["invoice_date"] = min(_clamp(conf_in.get("invoice_date", 0.8)), 0.5 if amb else 1.0)
        else:
            note("UNGROUNDED_VALUE", "warning", "invoice_date", f"model returned {d} which is not in the text; discarded")

    for key in ("supplier_name", "customer_name"):
        v = obj.get(key)
        if v not in (None, ""):
            v = str(v).strip()
            if grounder.string(v):
                setattr(inv, key, v)
                conf[key] = _clamp(conf_in.get(key, 0.8))
            else:
                note("UNGROUNDED_VALUE", "warning", key, f"model returned '{v}' which is not in the text; discarded")

    for key in ("subtotal", "tax", "total"):
        a = parse_amount(obj.get(key))
        if a is not None:
            if grounder.amount(a):
                setattr(inv, key, money(a))
                conf[key] = _clamp(conf_in.get(key, 0.8))
            elif a == 0 and key == "tax":
                note("UNGROUNDED_VALUE", "info", key, "model returned 0 tax that is not printed; treated as missing")
            else:
                note("UNGROUNDED_VALUE", "warning", key, f"model returned {a} which is not in the text; discarded")

    cur, cconf = normalize_currency(obj.get("currency"))
    if cur:
        printed, pconf = normalize_currency(None, grounder.text)
        if printed == cur or cur in grounder.text:
            inv.currency, conf["currency"] = cur, min(_clamp(conf_in.get("currency", 0.8)), max(cconf, pconf))
        else:
            note("UNGROUNDED_VALUE", "warning", "currency", f"model returned {cur} which is not printed; discarded")

    items = obj.get("line_items") if isinstance(obj.get("line_items"), list) else []
    for it in items:
        if not isinstance(it, dict):
            continue
        li = LineItem(
            description=(str(it.get("description")).strip() if it.get("description") else None),
            quantity=parse_amount(it.get("quantity")),
            unit_price=parse_amount(it.get("unit_price")),
            amount=money(parse_amount(it.get("amount"))),
        )
        if li.amount is not None and not grounder.amount(li.amount):
            li.amount = None
        if li.unit_price is not None and not grounder.amount(li.unit_price):
            li.unit_price = None
        if li.description and not grounder.string(li.description):
            li.description = None
        if any(v is not None for v in (li.description, li.amount)):
            inv.line_items.append(li)
    inv.confidence = conf
    return inv


def _same(key: str, a, b) -> bool:
    if key == "invoice_number":
        return norm_key(a) == norm_key(b)
    if key in ("supplier_name", "customer_name"):
        return text_norm(a) == text_norm(b)
    return a == b


def _merge_gaps(primary: ExtractedInvoice, rules: ExtractedInvoice) -> None:
    rejected = {n.field for n in primary.notes if n.code == "UNGROUNDED_VALUE"}
    for key in HEADER_FIELDS:
        ai, rv = getattr(primary, key), getattr(rules, key)
        if ai is None and rv is not None:
            setattr(primary, key, rv)
            # AI gave an invented value here -> the two sources disagree, keep it in review;
            # AI simply had no value -> trust the labelled rule match a little less than its own score
            cap = 0.6 if key in rejected else 0.75
            primary.confidence[key] = min(rules.confidence.get(key, 0.6), cap)
            primary.notes.append(Note("FILLED_BY_RULES", "info", key,
                                      "value not returned by the AI model; taken from rule-based extraction"))
        elif ai is not None and rv is not None and not _same(key, ai, rv) and rules.confidence.get(key, 0) >= 0.75:
            # both sources read a printed value but not the same one (e.g. AI took a line amount as subtotal)
            primary.confidence[key] = min(primary.confidence.get(key, 0.8), 0.6)
            primary.notes.append(Note("AI_RULES_DISAGREE", "warning", key,
                                      f"AI read {ai}, rule-based extraction read {rv}; please confirm"))
    if not primary.line_items and rules.line_items:
        primary.line_items = rules.line_items


# ------------------------------------------------------------- extraction
class Extractor:
    def __init__(self, settings: Settings | None = None, router: LlmRouter | None = None, use_llm: bool = True):
        self.settings = settings or get_settings()
        self.router = router
        self.use_llm = use_llm

    @property
    def _router(self) -> LlmRouter:
        return self.router or get_router()

    def extract_text(self, text: str, where: str = "document") -> ExtractedInvoice:
        order = self.settings.Extraction.DateOrder
        rules = heuristics.extract(text, order)
        if not self.use_llm or not text.strip():
            if not text.strip():
                rules.notes.append(Note("NO_TEXT", "error", None, "no readable text in this segment"))
            return rules

        res = self._router.complete_json(SYSTEM_PROMPT, USER_TEMPLATE.format(
            where=where, text=_budget(text, self.settings.Extraction.MaxCharsPerCall)))
        if res is None or not res.text:
            rules.notes.append(Note("AI_UNAVAILABLE", "warning", None,
                                    "no AI provider answered; rule-based extraction used"
                                    + (f" ({'; '.join(res.errors)[:300]})" if res and res.errors else "")))
            return rules
        obj = _parse_json(res.text)
        if obj is None:
            rules.notes.append(Note("AI_BAD_OUTPUT", "warning", None,
                                    f"{res.provider} returned invalid JSON; rule-based extraction used"))
            return rules

        grounder = Grounder(text, order)
        inv = _from_llm(obj, grounder, order)
        inv.provider, inv.model, inv.raw = res.provider, res.model, obj
        if res.errors:
            inv.notes.append(Note("AI_FALLBACK", "info", None,
                                  f"answered by {res.provider} after: {'; '.join(res.errors)[:300]}"))
        _merge_gaps(inv, rules)
        return inv

    def extract_document(self, pages, kind: str) -> list[ExtractedInvoice]:
        order = self.settings.Extraction.DateOrder
        results: list[ExtractedInvoice] = []
        text_pages = pages
        if kind in ("xlsx", "xls", "csv"):
            structured, consumed = map_sheets(pages, order)
            results.extend(structured)
            text_pages = [p for p in pages if p.sheet_name not in consumed]
            # an unstructured sheet (e.g. an invoice laid out as a form) becomes its own segment
            segments = [Segment(0, p.page_no, p.page_no, p.text, p.sheet_name) for p in text_pages
                        if re.search(r"invoice|total|bill", p.text, re.I)]
        else:
            segments = segment_pages(text_pages)

        def run(seg: Segment) -> ExtractedInvoice:
            where = f"sheet {seg.sheet_name}" if seg.sheet_name else f"pages {seg.page_from}-{seg.page_to}"
            inv = self.extract_text(seg.text, where)
            inv.page_from, inv.page_to, inv.sheet_name = seg.page_from, seg.page_to, seg.sheet_name
            # long segments: line items from the full text (the LLM only saw head + tail)
            if len(seg.text) > self.settings.Extraction.MaxCharsPerCall:
                full = heuristics.extract(seg.text, order)
                if len(full.line_items) > len(inv.line_items):
                    inv.line_items = full.line_items
            return inv

        workers = max(1, min(len(segments), self.settings.Llm.MaxParallel if self.use_llm else 4))
        if segments:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                extracted = list(pool.map(run, segments))
            base = len(results)
            for i, inv in enumerate(extracted, start=1):
                inv.segment_no = base + i
                results.append(inv)
        return results
