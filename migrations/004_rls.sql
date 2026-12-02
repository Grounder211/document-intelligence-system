-- Defense in depth: row-level security.
-- The FastAPI backend connects as the table owner / service role, which bypasses RLS, and enforces tenancy by
-- passing owner_id into every query. RLS protects the *other* door: on Supabase the `public` schema is also
-- reachable through the auto-generated REST API with the public anon key. With RLS enabled and no policy, that
-- door is closed; with the policies below an authenticated user can only ever see their own rows.
ALTER TABLE documents      ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_pages ENABLE ROW LEVEL SECURITY;
ALTER TABLE chunks         ENABLE ROW LEVEL SECURITY;
ALTER TABLE invoices       ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    -- Only on Supabase (or anything exposing roles `authenticated` and function auth.uid()). Plain Postgres
    -- keeps RLS enabled with no policies, i.e. closed to every non-owner role.
    IF to_regrole('authenticated') IS NOT NULL AND to_regprocedure('auth.uid()') IS NOT NULL THEN
        CREATE POLICY documents_owner ON documents FOR SELECT TO authenticated
            USING (owner_id = (SELECT auth.uid())::text);
        CREATE POLICY chunks_owner ON chunks FOR SELECT TO authenticated
            USING (owner_id = (SELECT auth.uid())::text);
        CREATE POLICY invoices_owner ON invoices FOR SELECT TO authenticated
            USING (owner_id = (SELECT auth.uid())::text);
        CREATE POLICY pages_owner ON document_pages FOR SELECT TO authenticated
            USING (EXISTS (SELECT 1 FROM documents d WHERE d.id = document_pages.document_id
                           AND d.owner_id = (SELECT auth.uid())::text));
        -- Read-only for clients: writes happen only through the backend.
    END IF;
END $$;
