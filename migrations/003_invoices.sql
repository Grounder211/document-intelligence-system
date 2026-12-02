-- Structured invoice fields, stored separately from vector chunks. Totals/comparisons are answered from THIS
-- table with exact arithmetic, never from similarity search.
-- Money is stored as integer minor units multiplied by 100 (cents): exact sums, no float drift.
CREATE TABLE invoices (
    document_id        TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    owner_id           TEXT NOT NULL,
    invoice_number     TEXT,
    customer           TEXT,
    issue_date         DATE,
    due_date           DATE,
    currency           TEXT CHECK (currency IS NULL OR currency ~ '^[A-Z]{3}$'),
    subtotal_minor     BIGINT,
    vat_rate           NUMERIC(5,2),
    vat_minor          BIGINT,
    total_minor        BIGINT,
    evidence           JSONB NOT NULL DEFAULT '{}',    -- field -> source line it was read from
    confidence         JSONB NOT NULL DEFAULT '{}',
    warnings           JSONB NOT NULL DEFAULT '[]',
    arithmetic_ok      BOOLEAN,
    needs_review       BOOLEAN NOT NULL DEFAULT FALSE,
    source             TEXT NOT NULL DEFAULT 'auto' CHECK (source IN ('auto','manual')),
    extractor_version  TEXT NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_invoices_owner_issue ON invoices (owner_id, issue_date);
CREATE INDEX idx_invoices_owner_customer ON invoices (owner_id, lower(customer));
CREATE INDEX idx_invoices_owner_number ON invoices (owner_id, lower(invoice_number));
