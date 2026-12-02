-- Document Intelligence: core schema. Embedding dimension (384) matches BAAI/bge-small-en-v1.5.
-- Changing the embedding model to a different dimension requires a NEW migration + re-embedding.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE documents (
    id             TEXT PRIMARY KEY,
    owner_id       TEXT NOT NULL,
    filename       TEXT NOT NULL,
    kind           TEXT NOT NULL CHECK (kind IN ('pdf','docx','txt','csv')),
    mime_type      TEXT NOT NULL,
    size_bytes     BIGINT NOT NULL CHECK (size_bytes >= 0),
    sha256         TEXT NOT NULL,
    storage_key    TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('uploaded','processing','extracted','embedded','failed')),
    detected_type  TEXT,
    page_count     INTEGER,
    error_code     TEXT,
    error_message  TEXT,
    warnings       JSONB NOT NULL DEFAULT '[]',
    metadata       JSONB NOT NULL DEFAULT '{}',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (owner_id, sha256)                       -- same owner + same bytes = one document
);
CREATE INDEX idx_documents_owner_created ON documents (owner_id, created_at DESC);

CREATE TABLE document_pages (
    document_id  TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number  INTEGER NOT NULL,
    text         TEXT NOT NULL,
    method       TEXT NOT NULL,
    PRIMARY KEY (document_id, page_number)
);

CREATE TABLE chunks (
    document_id      TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    owner_id         TEXT NOT NULL,                  -- denormalised so every search filters by tenant directly
    chunk_index      INTEGER NOT NULL,
    page_number      INTEGER NOT NULL,
    text             TEXT NOT NULL,
    char_start       INTEGER NOT NULL,
    char_end         INTEGER NOT NULL,
    content_hash     TEXT NOT NULL,
    embedding        vector(384) NOT NULL,
    embedding_model  TEXT NOT NULL,
    PRIMARY KEY (document_id, chunk_index)
);
CREATE INDEX idx_chunks_owner_doc ON chunks (owner_id, document_id);
CREATE INDEX idx_chunks_reuse ON chunks (owner_id, embedding_model, content_hash);
-- Approximate nearest neighbour index, cosine distance. HNSW needs no training data (unlike IVFFlat).
CREATE INDEX idx_chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
