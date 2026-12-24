"""DocInt REST API (FastAPI)."""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import logging
import os
import re
import uuid
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import repository as repo
from .config import get_settings
from .db import close_pool, connection, get_pool
from .extraction.normalize import ISO_CURRENCIES, money, normalize_currency, parse_amount, parse_date
from .extraction.schema import LineItem
from .llm.router import get_router
from .validation import crosscheck
from .validation.rules import REVIEW_WARNINGS, validate
from .processing.detect import UnsupportedFile, sniff

log = logging.getLogger("docint.api")
settings = get_settings()
_worker = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _worker
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    get_pool()  # connects, applies schema
    if settings.Worker.InProcess and os.environ.get("DOCINT_NO_WORKER") != "1":
        from .worker import WorkerPool

        _worker = WorkerPool()
        _worker.start()
    yield
    if _worker:
        _worker.stop()
    close_pool()


app = FastAPI(title="DocInt — Document Intelligence API", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.Security.AllowedOrigins, allow_methods=["*"],
                   allow_headers=["X-API-Key", "Content-Type"], allow_credentials=False)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = resp.headers.get("Cache-Control", "no-store")
    return resp


def require_key(x_api_key: str | None = Header(default=None)) -> str:
    keys = [k for k in settings.Security.ApiKeys if k]
    if not x_api_key or not any(hmac.compare_digest(x_api_key, k) for k in keys):
        raise HTTPException(401, "missing or invalid X-API-Key")
    return "key:" + hashlib.sha256(x_api_key.encode()).hexdigest()[:8]  # identity for audit, never the key itself


def ok(data, status: int = 200):
    return JSONResponse(repo.to_jsonable(data), status_code=status)


def _uuid(v: str) -> uuid.UUID:
    try:
        return uuid.UUID(v)
    except ValueError:
        raise HTTPException(404, "not found")


SAFE_NAME = re.compile(r"[^A-Za-z0-9._ \-()]+")


# ------------------------------------------------------------------- health
@app.get("/api/health")
def health():
    db_ok = True
    try:
        with connection() as conn:
            conn.execute("SELECT 1")
    except Exception:
        db_ok = False
    router = get_router()
    ollama = next((p for p in router.providers if p.name == "ollama"), None)
    return ok({
        "status": "ok" if db_ok else "degraded",
        "database": db_ok,
        "llm_chain": router.chain_description() + [{"provider": "heuristic", "model": "rules-v1", "available": True}],
        "cloud_llm_configured": settings.cloud_llm_configured,
        "ollama_reachable": ollama.ping() if ollama else False,
        "embedding_models": router.embedding_models(),
    })


# ------------------------------------------------------------------ uploads
@app.post("/api/documents", status_code=202)
async def upload(files: list[UploadFile] = File(...), user: str = Depends(require_key)):
    if not files:
        raise HTTPException(400, "no files")
    if len(files) > settings.Security.MaxFilesPerUpload:
        raise HTTPException(413, f"at most {settings.Security.MaxFilesPerUpload} files per upload")
    max_bytes = settings.Security.MaxUploadMb * 1024 * 1024
    batch_id = uuid.uuid4()
    day_dir = Path("uploads") / dt.date.today().isoformat()
    (settings.storage_root / day_dir).mkdir(parents=True, exist_ok=True)
    results = []
    for f in files:
        original = SAFE_NAME.sub("_", Path(f.filename or "upload").name)[:200] or "upload"
        rel = day_dir / f"{uuid.uuid4().hex}{Path(original).suffix.lower()}"
        dest = settings.storage_root / rel
        h, size, head = hashlib.sha256(), 0, b""
        too_big = False
        with open(dest, "wb") as out:
            while chunk := await f.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    too_big = True
                    break
                if len(head) < 8192:
                    head += chunk[: 8192 - len(head)]
                h.update(chunk)
                out.write(chunk)
        if too_big:
            dest.unlink(missing_ok=True)
            results.append({"filename": original, "accepted": False,
                            "error": f"file exceeds {settings.Security.MaxUploadMb} MB"})
            continue
        try:
            kind, mime = sniff(head, original, dest)
        except UnsupportedFile as exc:
            dest.unlink(missing_ok=True)
            results.append({"filename": original, "accepted": False, "error": str(exc)})
            continue
        sha = h.hexdigest()
        with connection() as conn:
            prior = repo.find_document_by_sha(conn, sha)
            doc = repo.create_document(conn, batch_id=batch_id, original_filename=original,
                                       stored_path=str(rel).replace("\\", "/"), file_type=kind, mime_type=mime,
                                       size_bytes=size, sha256=sha, uploaded_by=user,
                                       duplicate_of=prior["id"] if prior else None)
            repo.enqueue_job(conn, doc["id"], "process", settings.Worker.MaxAttempts)
            repo.add_event(conn, doc["id"], "upload", f"uploaded {original} ({size:,} bytes, {kind})")
        results.append({"filename": original, "accepted": True, "document_id": doc["id"], "file_type": kind,
                        "status": "queued", "duplicate_of": prior["id"] if prior else None})
    return ok({"batch_id": batch_id, "files": results}, 202)


# ---------------------------------------------------------------- documents
@app.get("/api/documents")
def list_documents(status: str | None = None, q: str | None = None, limit: int = Query(50, ge=1, le=500),
                   offset: int = Query(0, ge=0), user: str = Depends(require_key)):
    with connection() as conn:
        rows, total = repo.list_documents(conn, status=status, q=q, limit=limit, offset=offset)
    return ok({"total": total, "items": rows})


@app.get("/api/documents/{doc_id}")
def get_document(doc_id: str, user: str = Depends(require_key)):
    with connection() as conn:
        d = repo.document_detail(conn, _uuid(doc_id))
    if not d:
        raise HTTPException(404, "document not found")
    return ok(d)


@app.get("/api/documents/{doc_id}/status")
def document_status(doc_id: str, user: str = Depends(require_key)):
    with connection() as conn:
        d = repo.get_document_row(conn, _uuid(doc_id))
    if not d:
        raise HTTPException(404, "document not found")
    return ok({k: d[k] for k in ("id", "status", "progress", "stage", "error_message", "page_count", "updated_at")})


@app.get("/api/documents/{doc_id}/pages/{page_no}")
def document_page(doc_id: str, page_no: int, user: str = Depends(require_key)):
    with connection() as conn:
        p = repo.page_text(conn, _uuid(doc_id), page_no)
    if not p:
        raise HTTPException(404, "page not found")
    return ok(p)


@app.get("/api/documents/{doc_id}/file")
def document_file(doc_id: str, user: str = Depends(require_key)):
    with connection() as conn:
        d = repo.get_document_row(conn, _uuid(doc_id))
    if not d:
        raise HTTPException(404, "document not found")
    path = (settings.storage_root / d["stored_path"]).resolve()
    if settings.storage_root.resolve() not in path.parents or not path.is_file():
        raise HTTPException(404, "file not found")
    return FileResponse(path, media_type=d["mime_type"] or "application/octet-stream",
                        filename=d["original_filename"])


@app.post("/api/documents/{doc_id}/reprocess", status_code=202)
def reprocess(doc_id: str, user: str = Depends(require_key)):
    did = _uuid(doc_id)
    with connection() as conn:
        d = repo.get_document_row(conn, did)
        if not d:
            raise HTTPException(404, "document not found")
        if repo.has_active_job(conn, did):
            raise HTTPException(409, "document is already queued or processing")
        job = repo.enqueue_job(conn, did, "reprocess", settings.Worker.MaxAttempts)
        repo.set_document_state(conn, did, status="queued", progress=0, stage="queued for reprocessing")
        repo.add_event(conn, did, "reprocess", f"reprocess requested by {user}", job_id=job)
    return ok({"document_id": did, "job_id": job, "status": "queued"}, 202)


@app.post("/api/jobs/reprocess-failed", status_code=202)
def reprocess_failed(user: str = Depends(require_key)):
    queued = []
    with connection() as conn:
        for did in repo.failed_document_ids(conn):
            if repo.has_active_job(conn, did):
                continue
            repo.enqueue_job(conn, did, "reprocess", settings.Worker.MaxAttempts)
            repo.set_document_state(conn, did, status="queued", progress=0, stage="queued for reprocessing")
            repo.add_event(conn, did, "reprocess", f"bulk reprocess of failed jobs by {user}")
            queued.append(did)
    return ok({"queued": len(queued), "document_ids": queued}, 202)


@app.get("/api/jobs")
def jobs(status: str | None = None, user: str = Depends(require_key)):
    with connection() as conn:
        return ok(repo.list_jobs(conn, status))


# ----------------------------------------------------------------- invoices
@app.get("/api/invoices/review")
def review(user: str = Depends(require_key)):
    with connection() as conn:
        return ok(repo.review_queue(conn))


@app.get("/api/invoices/{inv_id}")
def get_invoice(inv_id: str, user: str = Depends(require_key)):
    with connection() as conn:
        inv = repo.get_invoice(conn, _uuid(inv_id))
    if not inv:
        raise HTTPException(404, "invoice not found")
    return ok(inv)


class LineItemIn(BaseModel):
    description: str | None = Field(None, max_length=500)
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class CorrectionIn(BaseModel):
    invoice_number: str | None = Field(None, max_length=100)
    invoice_date: str | None = Field(None, max_length=30)
    supplier_name: str | None = Field(None, max_length=300)
    customer_name: str | None = Field(None, max_length=300)
    currency: str | None = Field(None, max_length=3)
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None
    line_items: list[LineItemIn] | None = None
    note: str | None = Field(None, max_length=1000)


CORRECTABLE = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total"]


@app.patch("/api/invoices/{inv_id}")
def correct_invoice(inv_id: str, body: CorrectionIn, user: str = Depends(require_key)):
    iid = _uuid(inv_id)
    sent = body.model_dump(exclude_unset=True)
    with connection() as conn:
        cur = repo.get_invoice(conn, iid)
        if not cur:
            raise HTTPException(404, "invoice not found")
        changes, audit = {}, []
        for field in CORRECTABLE:
            if field not in sent:
                continue
            v = sent[field]
            if v == "":
                v = None
            if field == "invoice_date" and v is not None:
                d, _ = parse_date(v, settings.Extraction.DateOrder)
                if not d:
                    raise HTTPException(422, "invoice_date must be a date (YYYY-MM-DD)")
                v = d
            if field == "currency" and v is not None:
                v = v.upper()
                if v not in ISO_CURRENCIES:
                    raise HTTPException(422, f"unknown currency {v}")
            if field in ("subtotal", "tax", "total") and v is not None:
                v = money(Decimal(v))
            if (cur[field] if not isinstance(cur[field], Decimal) else money(cur[field])) != v:
                changes[field] = v
                audit.append((field, None if cur[field] is None else str(cur[field]), None if v is None else str(v)))
        if "line_items" in sent and sent["line_items"] is not None:
            items = [LineItem(li.get("description"), li.get("quantity"), li.get("unit_price"),
                              money(li["amount"]) if li.get("amount") is not None else None) for li in sent["line_items"]]
            repo.replace_line_items(conn, iid, items)
            audit.append(("line_items", f"{len(cur['line_items'])} item(s)", f"{len(items)} item(s)"))
        if not audit:
            return ok(cur)
        repo.save_correction(conn, iid, changes, audit, user, body.note)

        # re-validate with corrected values; human-confirmed values count as full confidence
        row = repo.get_invoice(conn, iid)
        model = repo.invoice_to_model(row)
        for f, *_ in audit:
            model.confidence[f] = 1.0
        conn.execute("UPDATE invoice SET field_confidence=%s WHERE id=%s",
                     (repo.Jsonb(model.confidence), iid))
        dups = [] if model.source_kind != "document" else repo.find_duplicate_invoices(
            conn, model.invoice_number, model.supplier_name, row["document_id"])
        issues, status = validate(model, dups, settings.Extraction.LowConfidenceThreshold)
        issues = [i for i in issues if i.code not in ("UNGROUNDED_VALUE", "FILLED_BY_RULES")]
        status = "needs_review" if any(i.severity == "error" for i in issues) else "ok"
        repo.replace_invoice_issues(conn, row["document_id"], iid, issues, status)
        conn.execute("UPDATE invoice SET is_duplicate=%s, duplicate_of=%s WHERE id=%s",
                     (bool(dups), dups[0]["invoice_id"] if dups else None, iid))
        repo.refresh_document_status(conn, row["document_id"])
        return ok(repo.get_invoice(conn, iid))


@app.post("/api/issues/{issue_id}/resolve")
def resolve_issue(issue_id: int, user: str = Depends(require_key)):
    with connection() as conn:
        row = conn.execute("UPDATE validation_issue SET resolved=true WHERE id=%s RETURNING document_id, invoice_id",
                           (issue_id,)).fetchone()
        if not row:
            raise HTTPException(404, "issue not found")
        if row["invoice_id"]:
            open_err = conn.execute("SELECT count(*) AS n FROM validation_issue WHERE invoice_id=%s AND NOT resolved "
                                    "AND (severity = 'error' OR (severity = 'warning' AND code = ANY(%s)))",
                                    (row["invoice_id"], sorted(REVIEW_WARNINGS))).fetchone()["n"]
            conn.execute("UPDATE invoice SET status=%s WHERE id=%s",
                         ("ok" if open_err == 0 else "needs_review", row["invoice_id"]))
        repo.refresh_document_status(conn, row["document_id"])
    return ok({"resolved": issue_id})


# ------------------------------------------------------------------- search
@app.get("/api/search")
def search(q: str | None = Query(None, max_length=500), mode: str = Query("hybrid", pattern="^(keyword|semantic|hybrid)$"),
           supplier: str | None = None, customer: str | None = None, invoice_number: str | None = None,
           currency: str | None = None, status: str | None = None, file_type: str | None = None,
           date_from: dt.date | None = None, date_to: dt.date | None = None,
           min_total: Decimal | None = None, max_total: Decimal | None = None,
           limit: int = Query(50, ge=1, le=200), user: str = Depends(require_key)):
    filters = dict(supplier=supplier, customer=customer, invoice_number=invoice_number, currency=currency,
                   status=status, file_type=file_type, date_from=date_from, date_to=date_to,
                   min_total=min_total, max_total=max_total)
    notes = []
    with connection() as conn:
        kw = repo.search_keyword(conn, q, filters, limit) if mode in ("keyword", "hybrid") or not q else []
        sem = []
        if q and mode in ("semantic", "hybrid"):
            models = repo.available_embedding_models(conn)
            router = get_router()
            res = None
            for m in [m for m in router.embedding_models() if m in models]:
                res = router.embed([q], prefer_model=m)
                if res and res.model in models:
                    break
            if res and res.model in models:
                sem = repo.search_semantic(conn, res.vectors[0], res.model, filters, limit)
            else:
                notes.append("semantic search unavailable (no embedding provider reachable or no embedded documents); "
                             "showing keyword results")
                if mode == "semantic":
                    kw = repo.search_keyword(conn, q, filters, limit)
    if mode == "hybrid" and sem:
        # reciprocal rank fusion
        scores: dict = {}
        rows: dict = {}
        for lst in (kw, sem):
            for rank, r in enumerate(lst):
                scores[r["invoice_id"]] = scores.get(r["invoice_id"], 0) + 1 / (60 + rank)
                rows.setdefault(r["invoice_id"], r)
        merged = sorted(rows.values(), key=lambda r: scores[r["invoice_id"]], reverse=True)[:limit]
        for r in merged:
            r["score"] = round(scores[r["invoice_id"]], 5)
        items = merged
    else:
        items = sem if mode == "semantic" and sem else kw
    return ok({"mode": mode, "count": len(items), "items": items, "notes": notes})


# -------------------------------------------------------------- cross check
class CrossCheckIn(BaseModel):
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)


@app.post("/api/crosscheck")
def run_crosscheck(body: CrossCheckIn, user: str = Depends(require_key)):
    ids = body.document_ids or None
    with connection() as conn:
        invoices = repo.invoices_for_crosscheck(conn, ids)
        findings, summary = crosscheck.run(invoices, len(ids or []))
        run_id = repo.save_crosscheck(conn, ids, findings, summary, user)
        return ok(repo.get_crosscheck(conn, run_id))


@app.get("/api/crosscheck/{run_id}")
def get_crosscheck(run_id: str, user: str = Depends(require_key)):
    with connection() as conn:
        r = repo.get_crosscheck(conn, _uuid(run_id))
    if not r:
        raise HTTPException(404, "run not found")
    return ok(r)


@app.get("/api/stats")
def stats(user: str = Depends(require_key)):
    with connection() as conn:
        return ok(repo.stats(conn))
