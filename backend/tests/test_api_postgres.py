"""End-to-end through the real API against Postgres + pgvector."""
import os
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.embeddings import HashEmbeddingProvider
from tests.conftest import upload

pytestmark = pytest.mark.skipif(not os.environ.get("DOCINT_TEST_DATABASE_URL"), reason="no test database")


@pytest.fixture
def pg_client(tmp_path):
    s = Settings(env="dev", data_dir=tmp_path, embedding_provider="hash", embedding_dimensions=384,
                 database_url=os.environ["DOCINT_TEST_DATABASE_URL"])
    app = create_app(s, embedder=HashEmbeddingProvider(384))
    with TestClient(app) as c:
        yield c
    app.state.repo.close()


def test_upload_embed_search_delete(pg_client, docs):
    me = {"X-User-Id": f"u{uuid.uuid4().hex[:10]}"}
    other = {"X-User-Id": f"u{uuid.uuid4().hex[:10]}"}
    d = upload(pg_client, "INV-2026-001.pdf", docs["INV-2026-001.pdf"], me).json()
    got = pg_client.get(f"/api/v1/documents/{d['id']}", headers=me).json()
    assert got["status"] == "embedded" and got["detected_type"] == "invoice"

    repo, emb = pg_client.app.state.repo, pg_client.app.state.embedder
    hits = repo.search_chunks(me["X-User-Id"], emb.embed_query("Northwind invoice total amount"), k=3)
    assert hits and hits[0].filename == "INV-2026-001.pdf" and hits[0].page_number == 1
    assert repo.search_chunks(other["X-User-Id"], emb.embed_query("Northwind invoice total amount")) == []

    assert pg_client.delete(f"/api/v1/documents/{d['id']}", headers=me).status_code == 204
    assert repo.search_chunks(me["X-User-Id"], emb.embed_query("Northwind invoice total amount")) == []
