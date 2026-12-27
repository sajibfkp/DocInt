# Database schema

PostgreSQL 14+ with pgvector. One script creates everything: [`database/schema.sql`](../database/schema.sql).
It is idempotent, so it is safe to re-run. The API also applies it at startup.

![Database entity-relationship diagram](diagrams/database-er.png)

<sub>Diagram source: [`diagrams/src/database-er.mmd`](diagrams/src/database-er.mmd) (Mermaid).</sub>

## Tables

| Table | Stores | Notes |
|---|---|---|
| `document` | One row per uploaded file: metadata, status, progress, error | `sha256` finds identical re-uploads (`duplicate_of`) |
| `document_page` | Extracted text per PDF page / image frame / sheet, OCR confidence | `tsv` generated column + GIN index for keyword search |
| `invoice` | Structured result per invoice (a document can hold many) | `invoice_number_norm` / `supplier_norm` for duplicate and cross-document matching; `field_confidence` and `raw_extraction` for audit; `search_tsv` for field search |
| `invoice_line_item` | Line items | |
| `validation_issue` | Rule violations per invoice, or per document when `invoice_id` is null | Open errors put the invoice in the review queue |
| `manual_correction` | Every human edit: old value, new value, who, note | Audit trail |
| `processing_job` | Durable work queue | `FOR UPDATE SKIP LOCKED`; partial index on queued jobs |
| `processing_event` | Processing history: stage, message, duration | Shown as the timeline in the UI |
| `document_chunk` | ~1200-character text chunks with 768-dim embeddings | HNSW cosine index; `embedding_model` stops vectors from different models being compared |
| `cross_check_run`, `cross_check_finding` | Cross-verification results | |
| `v_invoice_overview` (view) | Invoices + file + open error/warning counts | Used by the review queue |

## Conventions

- Money is `numeric(18,2)`, quantities `numeric(18,4)`. Floats are never used for amounts.
- Tenancy and ownership are out of scope. `uploaded_by` / `corrected_by` record a hash of the API key used.
- Embeddings are 768-dim: Ollama `nomic-embed-text` natively, and OpenAI `text-embedding-3-small` requested with
  `dimensions=768`.
