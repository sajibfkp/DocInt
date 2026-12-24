"""End-to-end processing of one document (called by the background worker)."""
from __future__ import annotations

import logging
import time
from pathlib import Path

from . import repository as repo
from .config import get_settings
from .db import connection
from .extraction.extractor import Extractor
from .extraction.normalize import norm_key
from .llm.router import get_router
from .processing.readers import CorruptFile, read_pages
from .validation.rules import Issue, validate

log = logging.getLogger("docint.pipeline")

CHUNK_CHARS = 1200
EMBED_BATCH = 32


class PermanentError(Exception):
    """Retrying will not help (corrupted, encrypted, missing file)."""


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)


def _chunks(pages, invoices_by_page: dict[int, object]) -> list[dict]:
    out, n = [], 0
    for p in pages:
        text = p.text.strip()
        if not text:
            continue
        for start in range(0, len(text), CHUNK_CHARS):
            piece = text[start:start + CHUNK_CHARS]
            if len(piece.strip()) < 20:
                continue
            n += 1
            out.append({"chunk_no": n, "page_no": p.page_no, "content": piece,
                        "invoice_id": invoices_by_page.get(p.page_no)})
    return out


def process_document(doc_id, job_id=None, extractor: Extractor | None = None) -> str:
    settings = get_settings()
    extractor = extractor or Extractor(settings)
    t_all = time.perf_counter()

    with connection() as conn:
        doc = repo.get_document_row(conn, doc_id)
        if not doc:
            raise PermanentError("document row not found")
        repo.set_document_state(conn, doc_id, status="processing", progress=2, stage="reading file")
        repo.add_event(conn, doc_id, "start", f"processing started (job {job_id})", job_id=job_id)

    path = settings.storage_root / doc["stored_path"]
    if not path.is_file():
        raise PermanentError("stored file is missing")

    # ---------------------------------------------------------- 1. read
    last = [0.0]

    def progress(done: int, total: int) -> None:
        now = time.time()
        if now - last[0] < 1.0 and done != total:
            return
        last[0] = now
        with connection() as c:
            repo.set_document_state(c, doc_id, progress=2 + int(58 * done / max(total, 1)),
                                    stage=f"reading page {done}/{total}", page_count=total)

    t0 = time.perf_counter()
    try:
        pages = list(read_pages(path, doc["file_type"], settings.Worker.OcrDpi, progress))
    except CorruptFile as exc:
        raise PermanentError(str(exc)) from exc
    ocr_pages = sum(1 for p in pages if p.source == "ocr")
    failed_pages = [p for p in pages if p.source == "failed"]
    with connection() as conn:
        repo.replace_pages(conn, doc_id, pages)
        repo.set_document_state(conn, doc_id, progress=60, stage="extracting fields", page_count=len(pages))
        msg = f"read {len(pages)} page(s): {ocr_pages} via OCR"
        if failed_pages:
            msg += f", {len(failed_pages)} unreadable"
        low = [p.page_no for p in pages if p.ocr_confidence is not None and p.ocr_confidence < 0.75]
        if low:
            msg += f"; low OCR confidence on page(s) {low[:20]}"
        repo.add_event(conn, doc_id, "read", msg, "warning" if failed_pages or low else "info", _ms(t0), job_id)

    # ---------------------------------------------------------- 2. extract
    t0 = time.perf_counter()
    invoices = extractor.extract_document(pages, doc["file_type"])
    providers = sorted({i.provider for i in invoices})
    with connection() as conn:
        repo.set_document_state(conn, doc_id, progress=85, stage="validating")
        repo.add_event(conn, doc_id, "extract",
                       f"{len(invoices)} invoice(s) extracted via {', '.join(providers) or 'n/a'}",
                       duration_ms=_ms(t0), job_id=job_id)

    # ---------------------------------------------------------- 3. validate + store
    t0 = time.perf_counter()
    low_conf = settings.Extraction.LowConfidenceThreshold
    inv_by_page: dict[int, object] = {}
    review = 0
    with connection() as conn:
        repo.clear_results(conn, doc_id)
        doc_issues: list[Issue] = []
        if doc.get("duplicate_of"):
            doc_issues.append(Issue("DUPLICATE_FILE", "warning", None,
                                    "an identical file was uploaded before", actual=str(doc["duplicate_of"])))
        if failed_pages:
            doc_issues.append(Issue("PAGE_UNREADABLE", "warning", None,
                                    f"{len(failed_pages)} page(s) could not be read: "
                                    f"{[p.page_no for p in failed_pages][:20]}"))
        if not any(p.text.strip() for p in pages):
            doc_issues.append(Issue("NO_TEXT", "error", None, "no readable text found in the document"))
        elif not invoices:
            doc_issues.append(Issue("NO_INVOICE_FOUND", "warning", None, "no invoice data was recognised"))
        repo.insert_issues(conn, doc_id, None, doc_issues)

        seen: dict[str, object] = {}
        for inv in invoices:
            dups, dup_of = [], None
            key = norm_key(inv.invoice_number)
            if inv.source_kind == "document" and key:
                dups = repo.find_duplicate_invoices(conn, inv.invoice_number, inv.supplier_name, doc_id)
                if key in seen:
                    dups.append({"invoice_id": seen[key], "original_filename": f"{doc['original_filename']} (same file)"})
                if dups:
                    dup_of = dups[0]["invoice_id"]
            issues, status = validate(inv, dups, low_conf)
            inv_id = repo.insert_invoice(conn, doc_id, inv, status, dup_of)
            if key and key not in seen:
                seen[key] = inv_id
            repo.insert_issues(conn, doc_id, inv_id, issues)
            review += status == "needs_review"
            for pno in range(inv.page_from or 0, (inv.page_to or 0) + 1):
                inv_by_page.setdefault(pno, inv_id)
        repo.add_event(conn, doc_id, "validate", f"{review} of {len(invoices)} invoice(s) need review",
                       "warning" if review else "info", _ms(t0), job_id)
        repo.set_document_state(conn, doc_id, progress=92, stage="indexing for search")

    # ---------------------------------------------------------- 4. index (semantic search)
    t0 = time.perf_counter()
    chunks = _chunks(pages, inv_by_page if doc["file_type"] not in ("xlsx", "xls", "csv") else {})
    embedded, model = 0, None
    router = get_router()
    for i in range(0, len(chunks), EMBED_BATCH):
        batch = chunks[i:i + EMBED_BATCH]
        res = router.embed([c["content"] for c in batch], prefer_model=model)
        if res is None:
            break
        if model and res.model != model:
            break  # never mix vector spaces inside one document
        model = res.model
        for c, v in zip(batch, res.vectors):
            c["embedding"], c["embedding_model"] = v, res.model
        embedded += len(batch)
    with connection() as conn:
        repo.insert_chunks(conn, doc_id, chunks)
        if chunks and embedded < len(chunks):
            repo.add_event(conn, doc_id, "index",
                           f"{len(chunks)} chunk(s) stored; {embedded} embedded — semantic search limited, "
                           f"keyword search unaffected (no embedding provider available)", "warning", _ms(t0), job_id)
        else:
            repo.add_event(conn, doc_id, "index", f"{len(chunks)} chunk(s) embedded with {model or 'n/a'}",
                           duration_ms=_ms(t0), job_id=job_id)
        repo.set_document_state(conn, doc_id, status="completed", progress=100, stage="done", processed=True)
        final = repo.refresh_document_status(conn, doc_id)
        repo.set_document_state(conn, doc_id, stage="done" if final == "completed" else "done — needs review")
        repo.add_event(conn, doc_id, "finish", f"finished: {final}", duration_ms=_ms(t_all), job_id=job_id)
    return final
