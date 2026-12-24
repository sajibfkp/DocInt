# Database schema

PostgreSQL 14+ with pgvector. One script creates everything: [`database/schema.sql`](../database/schema.sql).
It is idempotent, so it is safe to re-run. The API also applies it at startup.

```mermaid
erDiagram
    document ||--o{ document_page : "has pages"
    document ||--o{ invoice : "contains"
    document ||--o{ validation_issue : "document-level issues"
    document ||--o{ processing_job : "queued as"
    document ||--o{ processing_event : "history"
    document ||--o{ document_chunk : "search chunks"
    document |o--o| document : "duplicate_of (same SHA-256)"
    invoice ||--o{ invoice_line_item : "lines"
    invoice ||--o{ validation_issue : "issues"
    invoice ||--o{ manual_correction : "audit trail"
    invoice |o--o| invoice : "duplicate_of"
    processing_job ||--o{ processing_event : "logs"
    cross_check_run ||--o{ cross_check_finding : "findings"
    invoice ||--o{ cross_check_finding : "left / right"

    document {
        uuid id PK
        uuid batch_id
        text original_filename
        text stored_path
        text file_type "pdf|image|xlsx|xls|csv"
        bigint size_bytes
        char64 sha256
        uuid duplicate_of FK
        int page_count
        text status "queued|processing|completed|needs_review|failed"
        int progress
        text stage
        text error_message
    }
    document_page {
        bigint id PK
        uuid document_id FK
        int page_no
        text source "text|ocr|sheet|failed"
        text sheet_name
        text text
        real ocr_confidence
        tsvector tsv "generated, GIN"
    }
    invoice {
        uuid id PK
        uuid document_id FK
        int segment_no
        int page_from
        int page_to
        text source_kind "document|register"
        text invoice_number
        text invoice_number_norm
        date invoice_date
        text supplier_name
        text customer_name
        char3 currency
        numeric subtotal
        numeric tax
        numeric total
        jsonb field_confidence
        jsonb raw_extraction
        text extraction_provider
        text status "ok|needs_review"
        bool is_duplicate
        bool corrected
        tsvector search_tsv "generated, GIN"
    }
    invoice_line_item {
        bigint id PK
        uuid invoice_id FK
        int line_no
        text description
        numeric quantity
        numeric unit_price
        numeric amount
    }
    validation_issue {
        bigint id PK
        uuid document_id FK
        uuid invoice_id FK
        text code
        text severity "error|warning|info"
        text field
        text message
        text expected
        text actual
        bool resolved
    }
    manual_correction {
        bigint id PK
        uuid invoice_id FK
        text field
        text old_value
        text new_value
        text note
        text corrected_by
    }
    processing_job {
        bigint id PK
        uuid document_id FK
        text kind "process|reprocess"
        text status "queued|running|succeeded|failed"
        int attempts
        int max_attempts
        timestamptz run_after
        text locked_by
        text last_error
    }
    processing_event {
        bigint id PK
        uuid document_id FK
        bigint job_id FK
        text stage
        text level
        text message
        int duration_ms
    }
    document_chunk {
        bigint id PK
        uuid document_id FK
        uuid invoice_id FK
        int chunk_no
        text content
        vector768 embedding "HNSW cosine"
        text embedding_model
    }
    cross_check_run {
        uuid id PK
        uuid[] document_ids
        int matched_pairs
        int mismatches
        int unmatched
    }
    cross_check_finding {
        bigint id PK
        uuid run_id FK
        text invoice_number
        text kind "match|mismatch|missing_counterpart"
        uuid left_invoice_id FK
        uuid right_invoice_id FK
        text field
        text left_value
        text right_value
    }
```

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
