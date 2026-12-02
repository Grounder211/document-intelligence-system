-- Per-owner name aliases: brand/trading names -> the canonical legal name stored on invoices.
CREATE TABLE party_aliases (
    owner_id   TEXT NOT NULL,
    alias      TEXT NOT NULL,          -- stored lower-cased and trimmed
    canonical  TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_id, alias)
);
ALTER TABLE party_aliases ENABLE ROW LEVEL SECURITY;  -- closed to non-owner roles (backend uses owner role)
