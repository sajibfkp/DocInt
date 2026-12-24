"""All SQL lives here. Parameterised queries only (no string-built user input)."""
from __future__ import annotations

import json
import uuid
from decimal import Decimal

from psycopg.types.json import Jsonb

from .db import connection
from .extraction.normalize import norm_key, norm_party
from .extraction.schema import ExtractedInvoice


# ------------------------------------------------------------- documents
def create_document(conn, *, batch_id, original_filename, stored_path, file_type, mime_type, size_bytes,
                    sha256, uploaded_by, duplicate_of=None) -> dict:
    return conn.execute(
        """INSERT INTO document (batch_id, original_filename, stored_path, file_type, mime_type, size_bytes,
                                 sha256, uploaded_by, duplicate_of, stage)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued') RETURNING *""",
        (batch_id, original_filename, stored_path, file_type, mime_type, size_bytes, sha256, uploaded_by,
         duplicate_of)).fetchone()


def find_document_by_sha(conn, sha: str) -> dict | None:
    return conn.execute("SELECT id, original_filename FROM document WHERE sha256=%s ORDER BY created_at LIMIT 1",
                        (sha,)).fetchone()


def set_document_state(conn, doc_id, *, status=None, progress=None, stage=None, error=None, page_count=None,
                       processed=False) -> None:
    conn.execute(
        """UPDATE document SET
              status        = COALESCE(%(status)s::text, status),
              progress      = COALESCE(%(progress)s::int, progress),
              stage         = COALESCE(%(stage)s::text, stage),
              error_message = CASE WHEN %(error)s::text IS NOT NULL THEN %(error)s::text
                                   WHEN %(status)s::text IS NOT NULL AND %(status)s::text <> 'failed' THEN NULL
                                   ELSE error_message END,
              page_count    = COALESCE(%(pages)s::int, page_count),
              processed_at  = CASE WHEN %(processed)s THEN now() ELSE processed_at END,
              updated_at    = now()
           WHERE id = %(id)s""",
        {"status": status, "progress": progress, "stage": stage, "error": error, "pages": page_count,
         "processed": processed, "id": doc_id})


def add_event(conn, doc_id, stage: str, message: str, level: str = "info", duration_ms: int | None = None,
              job_id=None) -> None:
    conn.execute("""INSERT INTO processing_event (document_id, job_id, stage, level, message, duration_ms)
                    VALUES (%s,%s,%s,%s,%s,%s)""", (doc_id, job_id, stage, level, message[:4000], duration_ms))


def get_document_row(conn, doc_id) -> dict | None:
    return conn.execute("SELECT * FROM document WHERE id=%s", (doc_id,)).fetchone()


def list_documents(conn, *, status=None, q=None, limit=50, offset=0) -> tuple[list[dict], int]:
    where, params = ["1=1"], []
    if status:
        where.append("d.status = %s")
        params.append(status)
    if q:
        where.append("d.original_filename ILIKE %s")
        params.append(f"%{q}%")
    w = " AND ".join(where)
    total = conn.execute(f"SELECT count(*) AS n FROM document d WHERE {w}", params).fetchone()["n"]
    rows = conn.execute(
        f"""SELECT d.id, d.original_filename, d.file_type, d.size_bytes, d.page_count, d.status, d.progress, d.stage,
                   d.error_message, d.duplicate_of, d.created_at, d.processed_at, d.batch_id,
                   (SELECT count(*) FROM invoice i WHERE i.document_id = d.id) AS invoice_count,
                   (SELECT count(*) FROM validation_issue v WHERE v.document_id = d.id AND NOT v.resolved
                       AND v.severity='error') AS open_errors
            FROM document d WHERE {w} ORDER BY d.created_at DESC LIMIT %s OFFSET %s""",
        params + [limit, offset]).fetchall()
    return rows, total


def document_detail(conn, doc_id) -> dict | None:
    doc = get_document_row(conn, doc_id)
    if not doc:
        return None
    doc.pop("stored_path", None)
    invoices = conn.execute("SELECT * FROM invoice WHERE document_id=%s ORDER BY segment_no", (doc_id,)).fetchall()
    for inv in invoices:
        _attach_invoice_children(conn, inv)
    doc["invoices"] = invoices
    doc["document_issues"] = conn.execute(
        "SELECT * FROM validation_issue WHERE document_id=%s AND invoice_id IS NULL ORDER BY id", (doc_id,)).fetchall()
    doc["events"] = conn.execute(
        "SELECT stage, level, message, duration_ms, created_at FROM processing_event WHERE document_id=%s ORDER BY id",
        (doc_id,)).fetchall()
    doc["jobs"] = conn.execute(
        "SELECT id, kind, status, attempts, max_attempts, last_error, created_at, finished_at FROM processing_job "
        "WHERE document_id=%s ORDER BY id", (doc_id,)).fetchall()
    doc["pages"] = conn.execute(
        "SELECT page_no, source, sheet_name, ocr_confidence, length(text) AS chars FROM document_page "
        "WHERE document_id=%s ORDER BY page_no", (doc_id,)).fetchall()
    return doc


def page_text(conn, doc_id, page_no: int) -> dict | None:
    return conn.execute("SELECT page_no, source, sheet_name, ocr_confidence, text FROM document_page "
                        "WHERE document_id=%s AND page_no=%s", (doc_id, page_no)).fetchone()


def replace_pages(conn, doc_id, pages) -> None:
    conn.execute("DELETE FROM document_page WHERE document_id=%s", (doc_id,))
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO document_page (document_id, page_no, source, sheet_name, text, ocr_confidence) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            [(doc_id, p.page_no, p.source, p.sheet_name, p.text.replace("\x00", ""), p.ocr_confidence) for p in pages])


def clear_results(conn, doc_id) -> None:
    conn.execute("DELETE FROM document_chunk WHERE document_id=%s", (doc_id,))
    conn.execute("DELETE FROM validation_issue WHERE document_id=%s", (doc_id,))
    conn.execute("DELETE FROM invoice WHERE document_id=%s", (doc_id,))


# --------------------------------------------------------------- invoices
def find_duplicate_invoices(conn, invoice_number: str | None, supplier: str | None, exclude_doc) -> list[dict]:
    key = norm_key(invoice_number)
    if not key:
        return []
    sup = norm_party(supplier)
    return conn.execute(
        """SELECT i.id AS invoice_id, d.original_filename, i.document_id
           FROM invoice i JOIN document d ON d.id = i.document_id
           WHERE i.invoice_number_norm = %s AND i.document_id <> %s AND i.source_kind = 'document'
             AND NOT i.is_duplicate
             AND (%s::text IS NULL OR i.supplier_norm IS NULL OR i.supplier_norm = %s::text)
           ORDER BY i.created_at LIMIT 5""", (key, exclude_doc, sup, sup)).fetchall()


def insert_invoice(conn, doc_id, inv: ExtractedInvoice, status: str, duplicate_of=None) -> uuid.UUID:
    row = conn.execute(
        """INSERT INTO invoice (document_id, segment_no, page_from, page_to, sheet_name, source_kind,
                invoice_number, invoice_number_norm, invoice_date, supplier_name, supplier_norm, customer_name,
                currency, subtotal, tax, total, field_confidence, raw_extraction, extraction_provider,
                extraction_model, status, is_duplicate, duplicate_of)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (doc_id, inv.segment_no, inv.page_from, inv.page_to, inv.sheet_name, inv.source_kind,
         inv.invoice_number, norm_key(inv.invoice_number), inv.invoice_date, inv.supplier_name,
         norm_party(inv.supplier_name), inv.customer_name, inv.currency, inv.subtotal, inv.tax, inv.total,
         Jsonb(inv.confidence), Jsonb(inv.raw) if inv.raw is not None else None, inv.provider, inv.model,
         status, duplicate_of is not None, duplicate_of)).fetchone()
    inv_id = row["id"]
    replace_line_items(conn, inv_id, inv.line_items)
    return inv_id


def replace_line_items(conn, inv_id, items) -> None:
    conn.execute("DELETE FROM invoice_line_item WHERE invoice_id=%s", (inv_id,))
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO invoice_line_item (invoice_id, line_no, description, quantity, unit_price, amount) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            [(inv_id, i, li.description, li.quantity, li.unit_price, li.amount) for i, li in enumerate(items, 1)])


def insert_issues(conn, doc_id, inv_id, issues) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO validation_issue (document_id, invoice_id, code, severity, field, message, expected, actual) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            [(doc_id, inv_id, i.code, i.severity, i.field, i.message, i.expected, i.actual) for i in issues])


def _attach_invoice_children(conn, inv: dict) -> dict:
    inv["line_items"] = conn.execute(
        "SELECT line_no, description, quantity, unit_price, amount FROM invoice_line_item WHERE invoice_id=%s "
        "ORDER BY line_no", (inv["id"],)).fetchall()
    inv["issues"] = conn.execute(
        "SELECT id, code, severity, field, message, expected, actual, resolved FROM validation_issue "
        "WHERE invoice_id=%s ORDER BY CASE severity WHEN 'error' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, id",
        (inv["id"],)).fetchall()
    inv["corrections"] = conn.execute(
        "SELECT field, old_value, new_value, note, corrected_by, corrected_at FROM manual_correction "
        "WHERE invoice_id=%s ORDER BY id", (inv["id"],)).fetchall()
    inv.pop("search_tsv", None)
    return inv


def get_invoice(conn, inv_id) -> dict | None:
    inv = conn.execute("SELECT i.*, d.original_filename FROM invoice i JOIN document d ON d.id=i.document_id "
                       "WHERE i.id=%s", (inv_id,)).fetchone()
    return _attach_invoice_children(conn, inv) if inv else None


def invoice_to_model(row: dict) -> ExtractedInvoice:
    from .extraction.schema import LineItem

    return ExtractedInvoice(
        invoice_number=row["invoice_number"], invoice_date=row["invoice_date"], supplier_name=row["supplier_name"],
        customer_name=row["customer_name"], currency=row["currency"], subtotal=row["subtotal"], tax=row["tax"],
        total=row["total"], confidence=dict(row["field_confidence"] or {}), provider=row["extraction_provider"] or "",
        model=row["extraction_model"] or "", segment_no=row["segment_no"], page_from=row["page_from"],
        page_to=row["page_to"], sheet_name=row["sheet_name"], source_kind=row["source_kind"],
        line_items=[LineItem(li["description"], li["quantity"], li["unit_price"], li["amount"])
                    for li in row.get("line_items", [])])


def save_correction(conn, inv_id, changes: dict, corrected_fields: list[tuple[str, str | None, str | None]],
                    user: str, note: str | None) -> None:
    sets, params = [], []
    for k, v in changes.items():
        sets.append(f"{k} = %s")   # k is whitelisted by the API layer
        params.append(v)
        if k == "invoice_number":
            sets.append("invoice_number_norm = %s")
            params.append(norm_key(v))
        if k == "supplier_name":
            sets.append("supplier_norm = %s")
            params.append(norm_party(v))
    sets += ["corrected = true", "updated_at = now()"]
    conn.execute(f"UPDATE invoice SET {', '.join(sets)} WHERE id = %s", params + [inv_id])
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO manual_correction (invoice_id, field, old_value, new_value, note, corrected_by) "
                        "VALUES (%s,%s,%s,%s,%s,%s)",
                        [(inv_id, f, o, n, note, user) for f, o, n in corrected_fields])


def replace_invoice_issues(conn, doc_id, inv_id, issues, status: str, keep_codes=("DUPLICATE_INVOICE",)) -> None:
    conn.execute("DELETE FROM validation_issue WHERE invoice_id=%s", (inv_id,))
    insert_issues(conn, doc_id, inv_id, issues)
    conn.execute("UPDATE invoice SET status=%s, updated_at=now() WHERE id=%s", (status, inv_id))


def refresh_document_status(conn, doc_id) -> str:
    row = conn.execute(
        """SELECT d.status,
                  (SELECT count(*) FROM invoice WHERE document_id=d.id) AS n,
                  (SELECT count(*) FROM invoice WHERE document_id=d.id AND status='needs_review') AS review,
                  (SELECT count(*) FROM validation_issue WHERE document_id=d.id AND invoice_id IS NULL
                          AND NOT resolved AND severity IN ('error','warning')) AS doc_issues
           FROM document d WHERE d.id=%s""", (doc_id,)).fetchone()
    if row["status"] in ("failed", "queued", "processing"):
        return row["status"]
    status = "needs_review" if (row["n"] == 0 or row["review"] > 0 or row["doc_issues"] > 0) else "completed"
    conn.execute("UPDATE document SET status=%s, updated_at=now() WHERE id=%s", (status, doc_id))
    return status


def review_queue(conn, limit=100) -> list[dict]:
    return conn.execute("SELECT * FROM v_invoice_overview WHERE status='needs_review' ORDER BY created_at DESC LIMIT %s",
                        (limit,)).fetchall()


# ------------------------------------------------------------------ jobs
def enqueue_job(conn, doc_id, kind="process", max_attempts=3) -> int:
    return conn.execute("INSERT INTO processing_job (document_id, kind, max_attempts) VALUES (%s,%s,%s) RETURNING id",
                        (doc_id, kind, max_attempts)).fetchone()["id"]


def claim_job(conn, worker_id: str) -> dict | None:
    return conn.execute(
        """UPDATE processing_job SET status='running', attempts=attempts+1, locked_by=%s, locked_at=now()
           WHERE id = (SELECT id FROM processing_job WHERE status='queued' AND run_after <= now()
                       ORDER BY run_after, id FOR UPDATE SKIP LOCKED LIMIT 1)
           RETURNING *""", (worker_id,)).fetchone()


def finish_job(conn, job_id, ok: bool, error: str | None = None) -> None:
    conn.execute("UPDATE processing_job SET status=%s, last_error=%s, finished_at=now(), locked_by=NULL "
                 "WHERE id=%s", ("succeeded" if ok else "failed", error, job_id))


def retry_job(conn, job_id, error: str, delay_seconds: int) -> None:
    conn.execute("UPDATE processing_job SET status='queued', last_error=%s, locked_by=NULL, locked_at=NULL, "
                 "run_after = now() + make_interval(secs => %s) WHERE id=%s", (error, delay_seconds, job_id))


def requeue_stale_jobs(conn, minutes: int) -> int:
    rows = conn.execute("UPDATE processing_job SET status='queued', locked_by=NULL, locked_at=NULL "
                        "WHERE status='running' AND locked_at < now() - make_interval(mins => %s) RETURNING id",
                        (minutes,)).fetchall()
    return len(rows)


def list_jobs(conn, status=None, limit=100) -> list[dict]:
    if status:
        return conn.execute("SELECT j.*, d.original_filename FROM processing_job j JOIN document d ON d.id=j.document_id "
                            "WHERE j.status=%s ORDER BY j.id DESC LIMIT %s", (status, limit)).fetchall()
    return conn.execute("SELECT j.*, d.original_filename FROM processing_job j JOIN document d ON d.id=j.document_id "
                        "ORDER BY j.id DESC LIMIT %s", (limit,)).fetchall()


def has_active_job(conn, doc_id) -> bool:
    return conn.execute("SELECT 1 FROM processing_job WHERE document_id=%s AND status IN ('queued','running') LIMIT 1",
                        (doc_id,)).fetchone() is not None


def failed_document_ids(conn) -> list:
    return [r["id"] for r in conn.execute("SELECT id FROM document WHERE status='failed'").fetchall()]


# ---------------------------------------------------------------- search
def insert_chunks(conn, doc_id, chunks: list[dict]) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO document_chunk (document_id, invoice_id, chunk_no, page_no, content, embedding, embedding_model) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            [(doc_id, c.get("invoice_id"), c["chunk_no"], c.get("page_no"), c["content"], c.get("embedding"),
              c.get("embedding_model")) for c in chunks])


def _filters(f: dict, params: list) -> str:
    where = []
    if f.get("supplier"):
        where.append("i.supplier_name ILIKE %s")
        params.append(f"%{f['supplier']}%")
    if f.get("customer"):
        where.append("i.customer_name ILIKE %s")
        params.append(f"%{f['customer']}%")
    if f.get("invoice_number"):
        where.append("i.invoice_number_norm LIKE %s")
        params.append(f"%{norm_key(f['invoice_number']) or ''}%")
    if f.get("currency"):
        where.append("i.currency = %s")
        params.append(f["currency"].upper())
    if f.get("status"):
        where.append("i.status = %s")
        params.append(f["status"])
    if f.get("date_from"):
        where.append("i.invoice_date >= %s")
        params.append(f["date_from"])
    if f.get("date_to"):
        where.append("i.invoice_date <= %s")
        params.append(f["date_to"])
    if f.get("min_total") is not None:
        where.append("i.total >= %s")
        params.append(f["min_total"])
    if f.get("max_total") is not None:
        where.append("i.total <= %s")
        params.append(f["max_total"])
    if f.get("file_type"):
        where.append("d.file_type = %s")
        params.append(f["file_type"])
    return (" AND " + " AND ".join(where)) if where else ""


_SELECT = """i.id AS invoice_id, i.document_id, d.original_filename, d.file_type, i.invoice_number, i.invoice_date,
             i.supplier_name, i.customer_name, i.currency, i.subtotal, i.tax, i.total, i.status, i.source_kind"""


def search_keyword(conn, q: str | None, filters: dict, limit: int = 50) -> list[dict]:
    params: list = []
    if q and q.strip():
        fparams: list = []
        flt = _filters(filters, fparams)
        sql = f"""
            WITH query AS (SELECT websearch_to_tsquery('simple', %s) AS tq),
            page_hits AS (
                SELECT p.document_id, max(ts_rank(p.tsv, query.tq)) AS rank,
                       (array_agg(ts_headline('simple', p.text, query.tq,
                           'MaxFragments=2, MaxWords=18, MinWords=6, StartSel=«, StopSel=»')
                           ORDER BY ts_rank(p.tsv, query.tq) DESC))[1] AS snippet
                FROM document_page p, query WHERE p.tsv @@ query.tq GROUP BY p.document_id),
            inv_hits AS (
                SELECT i.id, ts_rank(i.search_tsv, query.tq) * 2 AS rank
                FROM invoice i, query WHERE i.search_tsv @@ query.tq)
            SELECT {_SELECT}, COALESCE(ih.rank,0) + COALESCE(ph.rank,0) AS score, ph.snippet
            FROM invoice i JOIN document d ON d.id = i.document_id
            LEFT JOIN inv_hits ih ON ih.id = i.id
            LEFT JOIN page_hits ph ON ph.document_id = i.document_id
                 AND (i.page_from IS NULL OR i.source_kind='register' OR EXISTS (
                      SELECT 1 FROM document_page pp, query WHERE pp.document_id = i.document_id
                        AND pp.page_no BETWEEN i.page_from AND i.page_to AND pp.tsv @@ query.tq))
            WHERE (ih.id IS NOT NULL OR ph.document_id IS NOT NULL
                   OR i.invoice_number_norm = upper(regexp_replace(%s, '[^A-Za-z0-9]', '', 'g'))) {flt}
            ORDER BY score DESC, i.created_at DESC LIMIT %s"""
        # parameter order: tsquery, invoice-number exact match, filters..., limit
        return conn.execute(sql, [q, q] + fparams + [limit]).fetchall()
    flt = _filters(filters, params)
    return conn.execute(f"""SELECT {_SELECT}, 0.0 AS score, NULL AS snippet FROM invoice i
                            JOIN document d ON d.id=i.document_id WHERE 1=1 {flt}
                            ORDER BY i.invoice_date DESC NULLS LAST, i.created_at DESC LIMIT %s""",
                        params + [limit]).fetchall()


def search_semantic(conn, vector, model: str, filters: dict, limit: int = 50) -> list[dict]:
    params: list = [vector, model]
    flt = _filters(filters, params)
    sql = f"""
        WITH nearest AS (
            SELECT c.document_id, c.invoice_id, c.page_no, c.content, c.embedding <=> %s::vector AS distance
            FROM document_chunk c WHERE c.embedding_model = %s AND c.embedding IS NOT NULL
            ORDER BY distance LIMIT 200)
        SELECT DISTINCT ON (i.id) {_SELECT}, 1 - n.distance AS score, left(n.content, 280) AS snippet
        FROM nearest n JOIN document d ON d.id = n.document_id
        JOIN invoice i ON i.document_id = n.document_id
             AND (n.invoice_id IS NULL OR n.invoice_id = i.id)
        WHERE 1=1 {flt}
        ORDER BY i.id, n.distance"""
    rows = conn.execute(sql, params).fetchall()
    rows.sort(key=lambda r: r["score"], reverse=True)
    return rows[:limit]


def available_embedding_models(conn) -> list[str]:
    return [r["embedding_model"] for r in conn.execute(
        "SELECT DISTINCT embedding_model FROM document_chunk WHERE embedding_model IS NOT NULL").fetchall()]


# ------------------------------------------------------------ cross check
def invoices_for_crosscheck(conn, document_ids: list | None) -> list[dict]:
    base = """SELECT i.*, d.original_filename, d.file_type,
                     (SELECT count(*) FROM invoice_line_item l WHERE l.invoice_id=i.id) AS line_count,
                     (SELECT sum(amount) FROM invoice_line_item l WHERE l.invoice_id=i.id) AS line_sum
              FROM invoice i JOIN document d ON d.id=i.document_id"""
    if document_ids:
        return conn.execute(base + " WHERE i.document_id = ANY(%s)", (document_ids,)).fetchall()
    return conn.execute(base).fetchall()


def save_crosscheck(conn, document_ids, findings, summary, user) -> uuid.UUID:
    run_id = conn.execute(
        "INSERT INTO cross_check_run (document_ids, matched_pairs, mismatches, unmatched, created_by) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING id",
        (document_ids or [], summary["matched_pairs"], summary["mismatches"], summary["unmatched"], user)).fetchone()["id"]
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO cross_check_finding (run_id, invoice_number, kind, left_invoice_id, right_invoice_id, field, "
            "left_value, right_value, severity) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            [(run_id, f["invoice_number"], f["kind"], f["left_invoice_id"], f["right_invoice_id"], f["field"],
              f["left_value"], f["right_value"], f["severity"]) for f in findings])
    return run_id


def get_crosscheck(conn, run_id) -> dict | None:
    run = conn.execute("SELECT * FROM cross_check_run WHERE id=%s", (run_id,)).fetchone()
    if not run:
        return None
    run["findings"] = conn.execute(
        """SELECT f.*, dl.original_filename AS left_file, dr.original_filename AS right_file
           FROM cross_check_finding f
           LEFT JOIN invoice il ON il.id=f.left_invoice_id LEFT JOIN document dl ON dl.id=il.document_id
           LEFT JOIN invoice ir ON ir.id=f.right_invoice_id LEFT JOIN document dr ON dr.id=ir.document_id
           WHERE f.run_id=%s ORDER BY f.invoice_number, f.kind, f.id""", (run_id,)).fetchall()
    return run


# ----------------------------------------------------------------- stats
def stats(conn) -> dict:
    by_status = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, count(*) AS n FROM document GROUP BY status").fetchall()}
    inv = conn.execute("SELECT count(*) AS n, count(*) FILTER (WHERE status='needs_review') AS review, "
                       "count(*) FILTER (WHERE is_duplicate) AS dup FROM invoice").fetchone()
    providers = {r["p"] or "unknown": r["n"] for r in conn.execute(
        "SELECT extraction_provider AS p, count(*) AS n FROM invoice GROUP BY 1").fetchall()}
    jobs = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, count(*) AS n FROM processing_job GROUP BY status").fetchall()}
    return {"documents": by_status, "invoices": inv["n"], "invoices_needing_review": inv["review"],
            "duplicate_invoices": inv["dup"], "extraction_providers": providers, "jobs": jobs}


def to_jsonable(obj):
    if isinstance(obj, dict):
        return {k: to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, uuid.UUID):
        return str(obj)
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    return obj
