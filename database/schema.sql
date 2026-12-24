-- =====================================================================
--  DocInt — AI-Powered Document Intelligence System
--  PostgreSQL 14+ with pgvector 0.5+
--
--  Run once against an empty database:
--     psql -U postgres -c "CREATE DATABASE docint;"
--     psql -U postgres -d docint -f database/schema.sql
--  (or: python -m app.cli init-db, which runs this same file)
--
--  The script is idempotent (IF NOT EXISTS everywhere), so re-running it
--  on an existing database is safe and only adds what is missing.
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS vector;      -- pgvector: semantic search

-- ---------------------------------------------------------------------
-- document: one uploaded file
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS document (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id            uuid,                                  -- files uploaded together
    original_filename   text        NOT NULL,
    stored_path         text        NOT NULL,                  -- relative to Storage.Root, server-generated name
    file_type           text        NOT NULL
                        CHECK (file_type IN ('pdf','image','xlsx','xls','csv')),
    mime_type           text,
    size_bytes          bigint      NOT NULL,
    sha256              char(64)    NOT NULL,
    duplicate_of        uuid        REFERENCES document(id) ON DELETE SET NULL,  -- identical file bytes seen before
    page_count          int,
    status              text        NOT NULL DEFAULT 'queued'
                        CHECK (status IN ('queued','processing','completed','needs_review','failed')),
    progress            int         NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    stage               text,                                  -- human readable current stage
    error_message       text,
    uploaded_by         text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    processed_at        timestamptz
);
CREATE INDEX IF NOT EXISTS ix_document_status     ON document (status);
CREATE INDEX IF NOT EXISTS ix_document_created    ON document (created_at DESC);
CREATE INDEX IF NOT EXISTS ix_document_sha256     ON document (sha256);
CREATE INDEX IF NOT EXISTS ix_document_batch      ON document (batch_id);

-- ---------------------------------------------------------------------
-- document_page: extracted text per PDF page / image frame / sheet
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS document_page (
    id                  bigserial PRIMARY KEY,
    document_id         uuid        NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    page_no             int         NOT NULL,                  -- 1-based
    source              text        NOT NULL CHECK (source IN ('text','ocr','sheet','failed')),
    sheet_name          text,
    text                text        NOT NULL DEFAULT '',
    ocr_confidence      real,                                  -- mean OCR confidence 0..1 (OCR pages only)
    tsv                 tsvector GENERATED ALWAYS AS (to_tsvector('simple', coalesce(text,''))) STORED,
    UNIQUE (document_id, page_no)
);
CREATE INDEX IF NOT EXISTS ix_page_tsv ON document_page USING gin (tsv);

-- ---------------------------------------------------------------------
-- invoice: structured extraction result (a document may hold many)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS invoice (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id         uuid        NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    segment_no          int         NOT NULL DEFAULT 1,
    page_from           int,
    page_to             int,
    sheet_name          text,
    source_kind         text        NOT NULL DEFAULT 'document'
                        CHECK (source_kind IN ('document','register')),  -- register = row from a spreadsheet list
    invoice_number      text,
    invoice_number_norm text,                                  -- upper-case, no spaces/punctuation: for matching
    invoice_date        date,
    supplier_name       text,
    supplier_norm       text,
    customer_name       text,
    currency            char(3),
    subtotal            numeric(18,2),
    tax                 numeric(18,2),
    total               numeric(18,2),
    field_confidence    jsonb       NOT NULL DEFAULT '{}'::jsonb,   -- {"total":0.95,...}
    raw_extraction      jsonb,                                  -- model output before grounding/normalising
    extraction_provider text,                                   -- openai | anthropic | ollama | heuristic | structured
    extraction_model    text,
    status              text        NOT NULL DEFAULT 'ok' CHECK (status IN ('ok','needs_review')),
    is_duplicate        boolean     NOT NULL DEFAULT false,
    duplicate_of        uuid        REFERENCES invoice(id) ON DELETE SET NULL,
    corrected           boolean     NOT NULL DEFAULT false,
    search_tsv          tsvector GENERATED ALWAYS AS (
                            to_tsvector('simple',
                                coalesce(invoice_number,'') || ' ' ||
                                coalesce(supplier_name,'')  || ' ' ||
                                coalesce(customer_name,'')  || ' ' ||
                                coalesce(currency,''))
                        ) STORED,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_invoice_document   ON invoice (document_id);
CREATE INDEX IF NOT EXISTS ix_invoice_number     ON invoice (invoice_number_norm);
CREATE INDEX IF NOT EXISTS ix_invoice_supplier   ON invoice (supplier_norm);
CREATE INDEX IF NOT EXISTS ix_invoice_date       ON invoice (invoice_date);
CREATE INDEX IF NOT EXISTS ix_invoice_total      ON invoice (total);
CREATE INDEX IF NOT EXISTS ix_invoice_status     ON invoice (status);
CREATE INDEX IF NOT EXISTS ix_invoice_tsv        ON invoice USING gin (search_tsv);

CREATE TABLE IF NOT EXISTS invoice_line_item (
    id                  bigserial PRIMARY KEY,
    invoice_id          uuid        NOT NULL REFERENCES invoice(id) ON DELETE CASCADE,
    line_no             int         NOT NULL,
    description         text,
    quantity            numeric(18,4),
    unit_price          numeric(18,4),
    amount              numeric(18,2)
);
CREATE INDEX IF NOT EXISTS ix_line_invoice ON invoice_line_item (invoice_id);

-- ---------------------------------------------------------------------
-- validation_issue: rule violations; open errors put an invoice in review
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS validation_issue (
    id                  bigserial PRIMARY KEY,
    document_id         uuid        NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    invoice_id          uuid        REFERENCES invoice(id) ON DELETE CASCADE,  -- null = document-level issue
    code                text        NOT NULL,                  -- MISSING_FIELD, TOTAL_MISMATCH, DUPLICATE_INVOICE, ...
    severity            text        NOT NULL CHECK (severity IN ('error','warning','info')),
    field               text,
    message             text        NOT NULL,
    expected            text,
    actual              text,
    resolved            boolean     NOT NULL DEFAULT false,
    created_at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_issue_document ON validation_issue (document_id);
CREATE INDEX IF NOT EXISTS ix_issue_invoice  ON validation_issue (invoice_id);
CREATE INDEX IF NOT EXISTS ix_issue_code     ON validation_issue (code) WHERE NOT resolved;

-- ---------------------------------------------------------------------
-- manual_correction: audit trail of human edits
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS manual_correction (
    id                  bigserial PRIMARY KEY,
    invoice_id          uuid        NOT NULL REFERENCES invoice(id) ON DELETE CASCADE,
    field               text        NOT NULL,
    old_value           text,
    new_value           text,
    note                text,
    corrected_by        text,
    corrected_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_correction_invoice ON manual_correction (invoice_id);

-- ---------------------------------------------------------------------
-- processing_job: durable background queue (SELECT ... FOR UPDATE SKIP LOCKED)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS processing_job (
    id                  bigserial PRIMARY KEY,
    document_id         uuid        NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    kind                text        NOT NULL DEFAULT 'process' CHECK (kind IN ('process','reprocess')),
    status              text        NOT NULL DEFAULT 'queued'
                        CHECK (status IN ('queued','running','succeeded','failed')),
    attempts            int         NOT NULL DEFAULT 0,
    max_attempts        int         NOT NULL DEFAULT 3,
    run_after           timestamptz NOT NULL DEFAULT now(),
    locked_by           text,
    locked_at           timestamptz,
    last_error          text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    finished_at         timestamptz
);
CREATE INDEX IF NOT EXISTS ix_job_queue    ON processing_job (run_after) WHERE status = 'queued';
CREATE INDEX IF NOT EXISTS ix_job_document ON processing_job (document_id);
CREATE INDEX IF NOT EXISTS ix_job_running  ON processing_job (locked_at) WHERE status = 'running';

-- ---------------------------------------------------------------------
-- processing_event: processing history / timeline per document
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS processing_event (
    id                  bigserial PRIMARY KEY,
    document_id         uuid        NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    job_id              bigint      REFERENCES processing_job(id) ON DELETE SET NULL,
    stage               text        NOT NULL,
    level               text        NOT NULL DEFAULT 'info' CHECK (level IN ('info','warning','error')),
    message             text        NOT NULL,
    duration_ms         int,
    created_at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_event_document ON processing_event (document_id, created_at);

-- ---------------------------------------------------------------------
-- document_chunk: text chunks + embeddings for semantic search
--   768 dims = Ollama nomic-embed-text, and OpenAI text-embedding-3-small
--   requested with dimensions=768. Vectors from different models are never
--   compared: searches filter on embedding_model.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS document_chunk (
    id                  bigserial PRIMARY KEY,
    document_id         uuid        NOT NULL REFERENCES document(id) ON DELETE CASCADE,
    invoice_id          uuid        REFERENCES invoice(id) ON DELETE SET NULL,
    chunk_no            int         NOT NULL,
    page_no             int,
    content             text        NOT NULL,
    embedding           vector(768),
    embedding_model     text
);
CREATE INDEX IF NOT EXISTS ix_chunk_document ON document_chunk (document_id);
CREATE INDEX IF NOT EXISTS ix_chunk_model    ON document_chunk (embedding_model);
CREATE INDEX IF NOT EXISTS ix_chunk_hnsw     ON document_chunk USING hnsw (embedding vector_cosine_ops);

-- ---------------------------------------------------------------------
-- Cross verification (PDF <-> PDF, PDF <-> Excel/CSV register)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cross_check_run (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_ids        uuid[]      NOT NULL,                  -- empty = whole database
    matched_pairs       int         NOT NULL DEFAULT 0,
    mismatches          int         NOT NULL DEFAULT 0,
    unmatched           int         NOT NULL DEFAULT 0,
    created_by          text,
    created_at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS cross_check_finding (
    id                  bigserial PRIMARY KEY,
    run_id              uuid        NOT NULL REFERENCES cross_check_run(id) ON DELETE CASCADE,
    invoice_number      text,
    kind                text        NOT NULL CHECK (kind IN ('match','mismatch','missing_counterpart')),
    left_invoice_id     uuid        REFERENCES invoice(id) ON DELETE CASCADE,
    right_invoice_id    uuid        REFERENCES invoice(id) ON DELETE CASCADE,
    field               text,
    left_value          text,
    right_value         text,
    severity            text        NOT NULL DEFAULT 'info' CHECK (severity IN ('error','warning','info'))
);
CREATE INDEX IF NOT EXISTS ix_finding_run ON cross_check_finding (run_id);

-- ---------------------------------------------------------------------
-- Convenience view: invoices with document info and open issue counts
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_invoice_overview AS
SELECT  i.id, i.document_id, d.original_filename, d.file_type, i.source_kind,
        i.invoice_number, i.invoice_date, i.supplier_name, i.customer_name,
        i.currency, i.subtotal, i.tax, i.total, i.status, i.is_duplicate,
        i.corrected, i.extraction_provider,
        (SELECT count(*) FROM validation_issue v
          WHERE v.invoice_id = i.id AND NOT v.resolved AND v.severity = 'error')   AS open_errors,
        (SELECT count(*) FROM validation_issue v
          WHERE v.invoice_id = i.id AND NOT v.resolved AND v.severity = 'warning') AS open_warnings,
        i.created_at
FROM    invoice i
JOIN    document d ON d.id = i.document_id;
