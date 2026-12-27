# Architecture

## Overview

![How a document moves through DocInt](diagrams/pipeline-overview.png)

## Components

![System components](diagrams/components.png)

<sub>Diagram source: [`diagrams/src/components.html`](diagrams/src/components.html) (HTML).</sub>

## Processing pipeline (one document)

![Processing pipeline for one document](diagrams/pipeline-detail.png)

<sub>Diagram source: [`diagrams/src/pipeline-detail.mmd`](diagrams/src/pipeline-detail.mmd) (Mermaid).</sub>

## AI provider fallback

![AI provider fallback chain](diagrams/llm-fallback.png)

## Key design points

**Durable queue in PostgreSQL.** `processing_job` rows are claimed with
`UPDATE … WHERE id = (SELECT … FOR UPDATE SKIP LOCKED LIMIT 1)`. Any number of worker threads or processes can poll
safely. A crashed worker's job is re-queued after `StaleLockMinutes`. Permanent errors (corrupted or encrypted file)
fail at once. Transient errors (network, model timeout) retry with exponential backoff. `POST /api/jobs/reprocess-failed`
re-queues every failed document. Redis/BullMQ would add another service without adding durability.

**Large documents (≈1000 pages).** Pages are read one at a time (bounded memory), progress is written about once a
second, and one unreadable page is recorded as `PAGE_UNREADABLE` instead of failing the file. A multi-invoice PDF is
cut into segments and the segments are extracted in parallel (`Llm.MaxParallel`). Each provider has its own
concurrency limit, so local Ollama gets one request at a time. Segments longer than `MaxCharsPerCall` send the head
and tail to the LLM; line items then come from the full text. Measured: 1000 pages and 500 invoices in about 17 s on
one worker with the rule-based extractor (`docs/evaluation-report.md`).

**No invented values.** The prompt forbids guessing and computing, and the code enforces it: `Grounder` checks
every returned value against the source text (identifiers by normalised substring, names by fuzzy tokens, amounts
by exact match against every number parsed from the page, dates against every date parsed in both MDY and DMY
order). Values that fail are set to `null` with an `UNGROUNDED_VALUE` issue. The model's raw answer is kept in
`invoice.raw_extraction` for audit.

**Scaling.** The API is stateless. Run more API instances behind a load balancer, and more
`python -m app.worker` processes on other machines against the same PostgreSQL and shared file storage (swap the
local folder for blob storage). Search uses GIN (full-text) and HNSW (vector) indexes.

## Code map

| Path | Responsibility |
|---|---|
| `backend/app/main.py` | REST API, auth, upload handling, corrections, search, cross-check endpoints |
| `backend/app/worker.py` | Job claiming, retry/backoff, worker pool |
| `backend/app/pipeline.py` | Steps of one document: read → extract → validate → index |
| `backend/app/processing/detect.py` | Magic-byte type detection |
| `backend/app/processing/readers.py` | PDF / image / spreadsheet readers, corruption handling |
| `backend/app/processing/ocr.py` | RapidOCR with preprocessing and retry |
| `backend/app/processing/layout.py` | Word / box → line reconstruction |
| `backend/app/extraction/extractor.py` | Segmentation, LLM call, grounding, merge |
| `backend/app/extraction/heuristics.py` | Rule-based extractor |
| `backend/app/extraction/structured.py` | Spreadsheet register column mapping |
| `backend/app/extraction/prompts.py` | The LLM prompt |
| `backend/app/llm/` | OpenAI / Anthropic / Ollama providers, fallback router, circuit breaker |
| `backend/app/validation/` | Validation rules, cross verification |
| `backend/app/repository.py` | All SQL |
| `database/schema.sql` | Database schema (single script) |
| `frontend/app/` | Next.js pages: documents, document detail, review queue, search, cross-check |
