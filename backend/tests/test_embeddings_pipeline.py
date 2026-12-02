import math

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.embeddings import EmbeddingError, FastEmbedProvider, HashEmbeddingProvider, build_embedder
from tests.conftest import alice, bob, upload


def cos(a, b):
    return sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def make_client(tmp_path, embedder, **kw):
    s = Settings(env="dev", data_dir=tmp_path, embedding_provider="hash", embedding_dimensions=embedder.dimensions, **kw)
    return TestClient(create_app(s, embedder=embedder)), s


# ---- provider interface ---------------------------------------------------

def test_hash_provider_is_deterministic_and_normalised():
    p = HashEmbeddingProvider(64)
    a, b = p.embed_documents(["invoice total due"])[0], p.embed_query("invoice total due")
    assert a == b and abs(sum(x * x for x in a) - 1) < 1e-9 and len(a) == 64


def test_factory_refuses_test_provider_outside_dev(tmp_path):
    with pytest.raises(RuntimeError):
        build_embedder(Settings(env="production", data_dir=tmp_path, embedding_provider="hash"))
    with pytest.raises(RuntimeError):
        build_embedder(Settings(data_dir=tmp_path, embedding_provider="nope"))


def test_fastembed_detects_dimension_mismatch():
    p = FastEmbedProvider("x", 384)
    with pytest.raises(EmbeddingError):
        p._check([[0.0] * 10])


# ---- pipeline -------------------------------------------------------------

def test_upload_produces_chunks_with_page_metadata_and_vectors(tmp_path, docs):
    emb = HashEmbeddingProvider(64)
    client, s = make_client(tmp_path, emb)
    doc_id = upload(client, "i.pdf", docs["INV-2026-001.pdf"], alice()).json()["id"]
    chunks = client.app.state.repo.get_chunks("alice", doc_id)
    assert chunks and all(len(v) == 64 for _, v in chunks)
    assert all(c.page_number == 1 and c.content_hash for c, _ in chunks)
    assert "INV-2026-001" in " ".join(c.text for c, _ in chunks)


def test_identical_chunks_not_reembedded_for_same_owner(tmp_path, docs):
    emb = HashEmbeddingProvider(64)
    client, _ = make_client(tmp_path, emb)
    upload(client, "a.txt", b"Payment terms are net 30 days.", alice())
    first = emb.calls
    upload(client, "b.txt", b"Payment terms are net 30 days.\n", alice())  # different bytes, same text after strip
    assert first >= 1 and emb.calls == first  # reused, zero new embeddings


def test_no_embedding_reuse_across_tenants(tmp_path):
    emb = HashEmbeddingProvider(64)
    client, _ = make_client(tmp_path, emb)
    upload(client, "a.txt", b"Confidential payment terms.", alice())
    n = emb.calls
    upload(client, "a.txt", b"Confidential payment terms.", bob())
    assert emb.calls == n + 1  # bob's chunk was embedded again, not borrowed from alice


def test_chunks_isolated_between_tenants_and_deleted_with_document(tmp_path, docs):
    client, _ = make_client(tmp_path, HashEmbeddingProvider(64))
    doc_id = upload(client, "i.pdf", docs["INV-2026-001.pdf"], alice()).json()["id"]
    repo = client.app.state.repo
    assert repo.get_chunks("bob", doc_id) == []
    client.delete(f"/api/v1/documents/{doc_id}", headers=alice())
    assert repo.get_chunks("alice", doc_id) == []


def test_embedding_failure_marks_document_failed_but_keeps_text(tmp_path):
    class Broken(HashEmbeddingProvider):
        def embed_documents(self, texts):
            raise RuntimeError("model unavailable")
    client, _ = make_client(tmp_path, Broken(64))
    doc_id = upload(client, "a.txt", b"Some searchable text here.", alice()).json()["id"]
    got = client.get(f"/api/v1/documents/{doc_id}", headers=alice()).json()
    assert got["status"] == "failed" and got["error_code"] == "embedding_failed"
    assert client.get(f"/api/v1/documents/{doc_id}/pages", headers=alice()).json()[0]["text"]


def test_wrong_dimension_from_provider_fails_loudly(tmp_path):
    class Wrong(HashEmbeddingProvider):
        def embed_documents(self, texts):
            return [[0.1] * 10 for _ in texts]
    s = Settings(env="dev", data_dir=tmp_path, embedding_provider="hash", embedding_dimensions=64)
    client = TestClient(create_app(s, embedder=Wrong(64)))
    doc_id = upload(client, "a.txt", b"Some text to embed.", alice()).json()["id"]
    assert client.get(f"/api/v1/documents/{doc_id}", headers=alice()).json()["error_code"] == "embedding_failed"


def test_large_csv_is_chunked_per_page(tmp_path):
    client, _ = make_client(tmp_path, HashEmbeddingProvider(64), chunk_size=400, chunk_overlap=40)
    csv = "id,name\n" + "".join(f"{i},customer number {i}\n" for i in range(120))
    doc_id = upload(client, "big.csv", csv.encode(), alice(), "text/csv").json()["id"]
    pages = {c.page_number for c, _ in client.app.state.repo.get_chunks("alice", doc_id)}
    assert pages == {1, 2, 3}


# ---- real local model (downloads ~64MB once; run with: pytest -m slow) --------

@pytest.mark.slow
def test_real_local_model_retrieves_semantically():
    s = Settings()
    p = build_embedder(s)
    assert p.dimensions == 384
    docs = ["The invoice total of EUR 3,312.00 is payable within 30 days.",
            "The services agreement is governed by the laws of Ireland.",
            "Our office kitchen has a new coffee machine."]
    dv = p.embed_documents(docs)
    assert all(len(v) == 384 for v in dv)
    q = p.embed_query("How much do I owe and when is it due?")
    scores = [cos(q, v) for v in dv]
    assert scores.index(max(scores)) == 0, scores
    q2 = p.embed_query("which country's law applies to the contract?")
    scores2 = [cos(q2, v) for v in dv]
    assert scores2.index(max(scores2)) == 1, scores2


def test_nul_bytes_in_extracted_text_are_stripped_before_storage(tmp_path, monkeypatch, docs):
    """Regression: a real PDF text layer contained NUL bytes, which Postgres text columns reject."""
    from app.models import PageRecord
    from app.services import pipeline
    from app.services.extraction.base import ExtractionResult

    class Fake:
        def extract(self, data):
            return ExtractionResult(pages=[PageRecord(1, "Total\x00 GBP 1,00\x000.00", "text_layer")])

    monkeypatch.setattr(pipeline, "get_extractor", lambda *a, **k: Fake())
    client, _ = make_client(tmp_path, HashEmbeddingProvider(64))
    doc_id = upload(client, "x.pdf", docs["INV-2026-001.pdf"], alice()).json()["id"]
    pages = client.get(f"/api/v1/documents/{doc_id}/pages", headers=alice()).json()
    assert pages and "\x00" not in pages[0]["text"] and "1,000.00" in pages[0]["text"]
