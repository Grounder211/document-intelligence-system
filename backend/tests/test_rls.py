"""RLS check on a throwaway database with stub Supabase roles. Needs DOCINT_TEST_DATABASE_URL (a superuser URL)."""
import os
import uuid

import psycopg
import pytest
from psycopg import sql

from scripts.migrate import migrate

URL = os.environ.get("DOCINT_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="DOCINT_TEST_DATABASE_URL not set")


@pytest.fixture
def db():
    name = f"rls_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(URL, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        for role in ("anon", "authenticated"):
            admin.execute(f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='{role}') "
                          f"THEN CREATE ROLE {role} NOLOGIN; END IF; END $$")
    base = psycopg.conninfo.conninfo_to_dict(URL)
    base["dbname"] = name
    url = psycopg.conninfo.make_conninfo(**base)
    with psycopg.connect(url, autocommit=True) as c:  # stub of Supabase's auth.uid()
        c.execute("CREATE SCHEMA auth")
        c.execute("CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE AS "
                  "$$ SELECT nullif(current_setting('request.jwt.sub', true), '')::uuid $$")
        c.execute("CREATE EXTENSION IF NOT EXISTS vector")
    migrate(url)
    with psycopg.connect(url, autocommit=True) as c:
        c.execute("GRANT USAGE ON SCHEMA public, auth TO anon, authenticated")
        c.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO anon, authenticated")
        c.execute("GRANT EXECUTE ON FUNCTION auth.uid() TO anon, authenticated")
    yield url
    with psycopg.connect(URL, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def seed(url, a, b):
    with psycopg.connect(url, autocommit=True) as c:
        for owner, doc in ((a, "d1"), (b, "d2")):
            c.execute("INSERT INTO documents (id, owner_id, filename, kind, mime_type, size_bytes, sha256, storage_key, status) "
                      "VALUES (%s,%s,'f','txt','text/plain',1,%s,'k','embedded')", (doc, owner, doc))
            c.execute("INSERT INTO document_pages (document_id, page_number, text, method) VALUES (%s,1,'t','plain')", (doc,))


def as_role(url, role, sub):
    c = psycopg.connect(url, autocommit=True)
    c.execute(f"SET ROLE {role}")
    if sub:
        c.execute("SELECT set_config('request.jwt.sub', %s, false)", (sub,))
    return c


def test_authenticated_sees_only_own_rows_and_anon_sees_nothing(db):
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    seed(db, a, b)
    with as_role(db, "authenticated", a) as c:
        assert [r[0] for r in c.execute("SELECT owner_id FROM documents").fetchall()] == [a]
        assert c.execute("SELECT count(*) FROM document_pages").fetchone()[0] == 1
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("INSERT INTO documents (id, owner_id, filename, kind, mime_type, size_bytes, sha256, storage_key, status) "
                      "VALUES ('x', %s, 'f','txt','t',1,'z','k','embedded')", (a,))
    with as_role(db, "anon", None) as c:
        assert c.execute("SELECT count(*) FROM documents").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM document_pages").fetchone()[0] == 0
    with as_role(db, "authenticated", None) as c:  # no subject claim -> nothing
        assert c.execute("SELECT count(*) FROM documents").fetchone()[0] == 0
