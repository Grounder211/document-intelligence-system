-- Tenant-scoped similarity search. Returns cosine similarity (1 = identical direction).
-- p_owner is REQUIRED: there is no code path that searches across tenants.
CREATE OR REPLACE FUNCTION match_chunks(
    p_owner      TEXT,
    p_query      vector(384),
    p_k          INTEGER DEFAULT 5,
    p_doc_ids    TEXT[]  DEFAULT NULL,
    p_min_score  REAL    DEFAULT 0.0
)
RETURNS TABLE (
    document_id TEXT, filename TEXT, chunk_index INTEGER, page_number INTEGER,
    text TEXT, similarity REAL
)
LANGUAGE plpgsql STABLE AS $$
BEGIN
    IF p_owner IS NULL OR p_owner = '' THEN
        RAISE EXCEPTION 'owner is required';
    END IF;
    -- With a selective WHERE, plain HNSW can return fewer than k rows (it filters after the index scan).
    -- Iterative scan keeps scanning until k matching rows are found (pgvector >= 0.8).
    PERFORM set_config('hnsw.iterative_scan', 'relaxed_order', true);
    RETURN QUERY
    SELECT * FROM (
        SELECT c.document_id, d.filename, c.chunk_index, c.page_number, c.text,
               (1 - (c.embedding <=> p_query))::REAL AS similarity
        FROM chunks c
        JOIN documents d ON d.id = c.document_id AND d.owner_id = c.owner_id
        WHERE c.owner_id = p_owner
          AND d.status = 'embedded'
          AND (p_doc_ids IS NULL OR c.document_id = ANY (p_doc_ids))
        ORDER BY c.embedding <=> p_query
        LIMIT p_k
    ) s
    WHERE s.similarity >= p_min_score
    ORDER BY s.similarity DESC;
END $$;
