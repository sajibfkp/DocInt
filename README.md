# DocInt — AI-Powered Document Intelligence System

DocInt takes in invoices, receipts, scanned PDFs, images, Excel workbooks and CSV files. It extracts structured
invoice data with an LLM, checks every value against the source text so no value is invented, validates the
arithmetic, finds duplicates, and cross-checks the same invoice across documents (PDF↔PDF, PDF↔Excel). Results are
searchable by keyword and by meaning, through a REST API and a Next.js web UI.

| | |
|---|---|
| Backend | Python 3.12, FastAPI, PyMuPDF, RapidOCR (ONNX), pandas/openpyxl/xlrd, psycopg 3 |
| AI | OpenAI **or** Anthropic (API key in config) → local **Ollama** fallback → rule-based extractor |
| Database | PostgreSQL + pgvector: one SQL script, [`database/schema.sql`](database/schema.sql) |
| Queue | Durable job queue in PostgreSQL (`FOR UPDATE SKIP LOCKED`), retries with backoff |
| Frontend | Next.js 16 / React 19 (TypeScript), server-side proxy keeps the API key out of the browser |
| Tests | 79 automated tests (pytest), all passing: [`docs/test-results.md`](docs/test-results.md) |
| Evaluation | Measured on a labeled dataset: 99.1% field accuracy rule-based, 98.6% with local Ollama (mean 44 s/doc on CPU); 1000-page PDF in 16.5 s. [`docs/evaluation-report.md`](docs/evaluation-report.md) |

## Documents in this repository

| Deliverable | Where |
|---|---|
| Source code | `backend/`, `frontend/` |
| README and setup | this file |
| **All technical documentation in one PDF** (architecture, diagrams, schema, API, evaluation, tests, AI disclosure) | [`docs/DocInt-Technical-Documentation.pdf`](docs/DocInt-Technical-Documentation.pdf); rebuild with `docs/pdf-build/build_pdf.py` |
| Architecture diagrams (PNG images) | [`docs/architecture.md`](docs/architecture.md), images in [`docs/diagrams/`](docs/diagrams/) |
| Database schema (diagram + tables) | [`docs/database-schema.md`](docs/database-schema.md), SQL script [`database/schema.sql`](database/schema.sql) |
| API reference | [`docs/api.md`](docs/api.md), plus live OpenAPI at `http://127.0.0.1:8000/docs` |
| Processing pipelines (PDF, image, Excel, CSV) | `backend/app/processing/`, described in `docs/architecture.md` |
| Automated tests and results | `backend/tests/`, [`docs/test-results.md`](docs/test-results.md), `docs/test-results.xml` |
| Evaluation report (measured metrics) | [`docs/evaluation-report.md`](docs/evaluation-report.md), raw data in `eval/results-*.json` |
| Labeled sample documents | `samples/data/` (35 files), `samples/labels.json`; generator `samples/generate_samples.py` |
| Word guide with screenshots (setup, process walkthrough, user guide) | [`docs/DocInt-User-Guide.docx`](docs/DocInt-User-Guide.docx) (PDF copy alongside); rebuild with `docs/userguide-build/` |
| Online demo deployment (one Docker container; Render blueprint) | [`deploy/README.md`](deploy/README.md), [`render.yaml`](render.yaml) |
| AI prompts and AI-assistance disclosure | [`docs/ai-prompts-and-disclosure.md`](docs/ai-prompts-and-disclosure.md) |

## Quick start (Windows, no database install needed)

Prerequisites: Python 3.12, Node.js 20+, and optionally [Ollama](https://ollama.com) with the two local models:

```powershell
ollama pull llama3.2:3b
```

```powershell
ollama pull nomic-embed-text
```

Then run setup and start:

```powershell
.\scripts\setup.ps1
```

```powershell
.\scripts\start.ps1
```

Open **http://localhost:3000** (UI) and **http://127.0.0.1:8000/docs** (API). By default the API starts its own
embedded PostgreSQL with pgvector (`pgserver` package, data in `storage/pgdata`) and applies `database/schema.sql`
automatically, so nothing else has to be installed for a demo.

Manual equivalent:

```powershell
cd backend; py -3.12 -m venv .venv; .\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m uvicorn app.main:app --port 8000      # API + background worker
cd ..\frontend; npm install; npm run dev                         # UI on :3000
```

## Configuration — API key and fallback

All settings live in **`config/appsettings.json`** (copy of `appsettings.example.json`; git-ignored). Any value can be
overridden by an environment variable `DOCINT__<Section>__<Key>`, e.g. `DOCINT__Llm__ApiKey`.

```jsonc
"Llm": {
  "Provider": "openai",          // openai | anthropic | none
  "ApiKey":   "",                // empty -> local Ollama is used
  "Model":    "gpt-4o-mini",     // e.g. claude-haiku-5-5 for Anthropic
  "EmbeddingModel": "text-embedding-3-small",
  "TimeoutSeconds": 60,
  "CircuitBreakSeconds": 120
},
"Ollama": { "Enabled": true, "BaseUrl": "http://localhost:11434",
            "Model": "llama3.2:3b", "EmbeddingModel": "nomic-embed-text" }
```

How the fallback works (`backend/app/llm/router.py`):

1. **Cloud LLM** (OpenAI or Anthropic), used only if `ApiKey` is set.
2. If the key is missing, or the call fails, times out or returns an HTTP error → **local Ollama**.
   A failed provider is skipped for `CircuitBreakSeconds`, so a 1000-page batch does not wait on a dead endpoint
   for every invoice.
3. If Ollama is also unavailable, or a model returns invalid JSON → the **rule-based extractor**. Processing never
   stops because an AI service is down.

The extractor used for each invoice is stored (`invoice.extraction_provider`) and shown in the UI. The top bar shows
which provider is active. Embeddings for semantic search follow the same chain (Anthropic has no embeddings API,
so with an Anthropic key the embeddings come from Ollama). If no embedder is reachable, keyword search still works.

To use a real PostgreSQL server instead of the embedded one, create the database, run the script, and point the
config at it:

```powershell
psql -U postgres -c "CREATE DATABASE docint;"
psql -U postgres -d docint -f database/schema.sql
```

```json
"Database": { "UseEmbedded": false, "Url": "postgresql://user:pass@host:5432/docint" }
```

The server needs the pgvector extension (`CREATE EXTENSION vector` is in the script).

## What it does

**1. Document processing** (`backend/app/processing/`)
- File type from magic bytes, not the extension. Unsupported, empty and mismatched files are rejected at upload.
- PDFs: text layer per page. Pages with no usable text are rendered at 220 dpi and OCR'd. Multi-page and
  multi-invoice PDFs are split into invoice segments by invoice-number changes. One broken page does not fail the
  file. Encrypted or corrupted PDFs fail permanently with a clear message.
- Images (JPG, PNG, TIFF incl. multi-frame): RapidOCR with preprocessing (orientation, upscaling, autocontrast).
  If confidence is low, it retries on a denoised, binarised variant.
- Words and OCR boxes are rebuilt into visual lines, so table rows stay together.
- XLSX/XLS/CSV: every sheet is parsed. Invoice registers are mapped column-by-column (no AI, exact values).
  Header and line-item sheets are joined on invoice number. Form-style sheets go through AI extraction. CSV
  delimiter and encoding (UTF-8 or cp1252) are detected automatically.

**2. AI extraction** (`backend/app/extraction/`): invoice number, date, supplier, customer, subtotal, tax,
total, currency and line items, returned as JSON with a confidence score per field. **Grounding check:** every value
the model returns must actually appear in the document text (fuzzy for names, exact for amounts and dates). Values
that don't are discarded and recorded as `UNGROUNDED_VALUE`, so invented values never reach the database. Gaps
are filled from the rule-based extractor and marked as such. Where the AI and the rules read different printed
values, the field is flagged `AI_RULES_DISAGREE`.

**3. Validation** (`backend/app/validation/rules.py`): missing fields, invalid numbers and dates, unknown
currency, qty × price ≠ amount, line sum ≠ subtotal, subtotal + tax ≠ total, unusual tax rate, duplicate invoice
(same number and supplier in another document), duplicate file (same SHA-256), and low confidence. Any error sends
the invoice to the **review queue**.

**4. Cross verification** (`backend/app/validation/crosscheck.py`): matches invoices across documents by
normalised invoice number and compares date, parties, currency, amounts and line totals. Covers PDF↔PDF and
PDF↔Excel/CSV.

**5. API, background processing, search and UI**: see `docs/api.md` and `docs/architecture.md`.

## Running tests and the evaluation

```powershell
cd backend
.\.venv\Scripts\python -m pytest                                   # 79 tests, ~1-2 min (starts a private PostgreSQL)
.\.venv\Scripts\python ..\samples\generate_samples.py --large       # labeled data + 1000-page PDF
.\.venv\Scripts\python ..\eval\evaluate.py --mode rules --large     # no AI
.\.venv\Scripts\python ..\eval\evaluate.py --mode configured        # uses config (cloud key -> Ollama)
```

## Design decisions

| Decision | Why |
|---|---|
| Python/FastAPI instead of NestJS | OCR, PDF and spreadsheet libraries are all Python. One language for pipeline and API means no second service to run. |
| PostgreSQL for data, full-text search, vectors and the job queue | One durable store. `tsvector` + GIN handles keyword search, pgvector HNSW handles semantic search, and `SKIP LOCKED` gives a transactional queue without running Redis. Scale out by starting more `python -m app.worker` processes on any host. |
| Grounding check after the LLM | The brief says not to invent values. Prompt rules reduce invention; the grounding check enforces it in code. |
| Deterministic mapping for registers | Spreadsheet columns are already structured, so an LLM would only add cost and risk. |
| Rule-based extractor as last resort | Documents still process with no network and no model, and it is a second opinion for the AI. |
| RapidOCR (ONNX) instead of Tesseract | Installs with pip (no system binary), handles rotated text, and was accurate on the scanned and degraded samples. |
| Embedded PostgreSQL option | `git clone` → working demo with no database install. Production uses a normal PostgreSQL server. |

## Security

- API key auth on every endpoint except `/api/health`. Keys are compared in constant time, and only a hash
  prefix is logged as the user identity.
- The Next.js proxy injects the key on the server, so the browser never sees it.
- Uploads: size and count limits, magic-byte type check, sanitised names, server-generated storage names (no
  user-controlled paths), and a path check on download. Decompression-bomb guard on images.
- All SQL is parameterised. Correction fields are whitelisted and validated (date, ISO currency, decimals).
- Security headers (nosniff, frame deny, no-referrer). CORS limited to configured origins.
- Secrets live only in git-ignored `config/appsettings.json` / env vars, and provider errors never echo keys.

Before production: put the API behind TLS, replace the static API keys with SSO/OIDC and per-user roles, add rate
limiting, and run antivirus on uploads.

## Limits

- The evaluation dataset is synthetic. Real-world accuracy on varied supplier layouts will be lower than the
  measured figures. Run `eval/evaluate.py` on a labeled sample of your own documents before relying on it.
- On a CPU-only machine, the local `llama3.2:3b` fallback took 26 s per document at the median (44 s mean, 4 min for a 34-line invoice) in the evaluation, timed out on long invoices, and makes more mistakes than
  a cloud model (the grounding check discards its invented values, but it lowers accuracy). Use a cloud key, or a
  GPU and a larger local model, for volume.
- Handwriting and non-Latin scripts were not evaluated.
