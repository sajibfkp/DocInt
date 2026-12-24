# REST API

Base URL `http://127.0.0.1:8000`. Every endpoint except `/api/health` needs the header `X-API-Key`.
Interactive OpenAPI docs: `/docs`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | DB status, LLM chain (provider, model, available, last error), Ollama reachability, embedding models |
| POST | `/api/documents` | Upload one or many files (`multipart/form-data`, field `files`). Returns 202 with one result per file: accepted + `document_id`, or rejected + reason |
| GET | `/api/documents?status=&q=&limit=&offset=` | List documents with status, progress, stage, invoice count, open errors |
| GET | `/api/documents/{id}` | Full detail: invoices (with line items, issues, corrections), document issues, pages, processing events, jobs |
| GET | `/api/documents/{id}/status` | Lightweight status / progress for polling |
| GET | `/api/documents/{id}/pages/{n}` | Extracted text of one page or sheet |
| GET | `/api/documents/{id}/file` | Download the original file |
| POST | `/api/documents/{id}/reprocess` | Re-queue one document (409 if already queued or running) |
| POST | `/api/jobs/reprocess-failed` | Re-queue every failed document |
| GET | `/api/jobs?status=` | Job list |
| GET | `/api/invoices/review` | Review queue: invoices with status `needs_review` |
| GET | `/api/invoices/{id}` | One invoice with line items, issues, correction history |
| PATCH | `/api/invoices/{id}` | Manual correction of any header field and/or the full line-item list, with an optional `note`. Re-runs validation and writes `manual_correction` rows |
| POST | `/api/issues/{id}/resolve` | Mark a validation issue resolved (re-evaluates invoice and document status) |
| GET | `/api/search` | `q`, `mode=keyword\|semantic\|hybrid`, filters `supplier, customer, invoice_number, currency, status, file_type, date_from, date_to, min_total, max_total`, `limit` |
| POST | `/api/crosscheck` | `{"document_ids": [...]}` (empty list = whole database). Returns the run with findings |
| GET | `/api/crosscheck/{run_id}` | A stored cross-check run |
| GET | `/api/stats` | Counts by status, invoices, review queue, duplicates, providers used, jobs |

## Examples

```powershell
$h = @{ "X-API-Key" = "dev-key-change-me" }
curl.exe -H "X-API-Key: dev-key-change-me" -F "files=@samples/data/pdf_classic_1.pdf" -F "files=@samples/data/register_2026.xlsx" http://127.0.0.1:8000/api/documents
Invoke-RestMethod -Headers $h "http://127.0.0.1:8000/api/search?q=toner&mode=hybrid&currency=USD"
Invoke-RestMethod -Headers $h -Method Patch -ContentType "application/json" -Body '{"total": 1234.50, "note": "checked with supplier"}' "http://127.0.0.1:8000/api/invoices/<invoice-id>"
```

Upload response:

```json
{"batch_id": "…", "files": [
  {"filename": "pdf_classic_1.pdf", "accepted": true, "document_id": "…", "file_type": "pdf", "status": "queued", "duplicate_of": null},
  {"filename": "notes.png", "accepted": false, "error": "content does not match a supported IMAGE file (corrupted or wrong extension)"}]}
```

Extracted invoice for `samples/data/pdf_classic_1.pdf` (excerpt of `GET /api/invoices/{id}`):

```json
{"invoice_number": "INV-2026-0107", "invoice_date": "2026-04-20", "supplier_name": "Orion Facility Services",
 "customer_name": "Proseware Analytics", "currency": "USD", "subtotal": 175.32, "tax": 8.77, "total": 184.09,
 "field_confidence": {"invoice_number": 0.95, "total": 0.95},
 "extraction_provider": "openai", "status": "ok",
 "line_items": [{"line_no": 1, "description": "Catering lunch package", "quantity": 9, "unit_price": 19.48, "amount": 175.32}],
 "issues": []}
```

Fields that can't be found are `null`, never guessed.

## Validation issue codes

| Code | Severity | Meaning |
|---|---|---|
| `MISSING_FIELD` | error (number, date, supplier, total) / warning (others) | Field not found |
| `INVALID_NUMBER` | error / warning | Negative, zero total, absurd amount, non-positive quantity |
| `INVALID_DATE` | warning | Far future or before 2000 |
| `INVALID_CURRENCY` | warning | Not ISO 4217 |
| `LINE_ITEM_MATH` | error | qty × unit price ≠ amount |
| `SUBTOTAL_MISMATCH` | error | Sum of lines ≠ subtotal |
| `TOTAL_MISMATCH` | error | Subtotal + tax ≠ total |
| `LINES_TOTAL_MISMATCH` | error | No subtotal; lines + tax ≠ total |
| `UNUSUAL_TAX_RATE` | warning | Tax over 35 % of subtotal |
| `DUPLICATE_INVOICE` | error | Same invoice number + supplier already in another document |
| `DUPLICATE_FILE` | warning (document) | Byte-identical file uploaded before |
| `LOW_CONFIDENCE` | warning | Field confidence below `LowConfidenceThreshold` |
| `UNGROUNDED_VALUE` | warning | AI returned a value not present in the text; discarded |
| `AI_RULES_DISAGREE` | warning | AI and rule-based extraction read different printed values |
| `FILLED_BY_RULES` | info | AI returned nothing for the field; rule-based value used |
| `AI_UNAVAILABLE` / `AI_FALLBACK` / `AI_BAD_OUTPUT` | warning / info | Provider down, fallback used, invalid JSON |
| `NO_TEXT` / `NO_INVOICE_FOUND` / `PAGE_UNREADABLE` | document | Nothing readable / no invoice recognised / some pages failed |

Rounding tolerance for arithmetic checks: the larger of 0.02 or 0.1 %.
