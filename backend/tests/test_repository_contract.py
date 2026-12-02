"""The same behavioural contract runs against SQLite and Postgres+pgvector.
Postgres runs need DOCINT_TEST_DATABASE_URL (a migrated DB); they are skipped if it is unset or unreachable."""
import os
import random
import uuid

import pytest

from app.models import ChunkRecord, DocStatus, DocumentRecord, FileKind, PageRecord
from app.repositories.documents import DuplicateDocument, SqliteDocumentRepository
from app.services.embeddings import HashEmbeddingProvider

DIM = 384
EMB = HashEmbeddingProvider(DIM)
PG_URL = os.environ.get("DOCINT_TEST_DATABASE_URL")


@pytest.fixture(params=["sqlite", "postgres"])
def repo(request, tmp_path):
    if request.param == "sqlite":
        yield SqliteDocumentRepository(tmp_path / "t.sqlite3")
        return
    if not PG_URL:
        pytest.skip("DOCINT_TEST_DATABASE_URL not set")
    from app.repositories.postgres import PostgresDocumentRepository
    r = PostgresDocumentRepository(PG_URL, DIM)
    yield r
    r.close()


@pytest.fixture
def owners(repo):
    a, b = f"a{uuid.uuid4().hex[:10]}", f"b{uuid.uuid4().hex[:10]}"
    yield a, b
    for o in (a, b):  # tests share one Postgres DB: always clean up
        for d in repo.list(o):
            repo.delete(o, d.id)


def add_doc(repo, owner, filename="f.txt", texts=(), status=DocStatus.EMBEDDED, sha=None):
    doc = repo.create(DocumentRecord(id=uuid.uuid4().hex, owner_id=owner, filename=filename, kind=FileKind.TXT,
                                     mime_type="text/plain", size_bytes=1, sha256=sha or uuid.uuid4().hex,
                                     storage_key="k"))
    chunks = [ChunkRecord(i, i + 1, t, 0, len(t), f"h-{uuid.uuid4().hex}") for i, t in enumerate(texts)]
    repo.save_pages(doc.id, [PageRecord(c.page_number, c.text, "plain") for c in chunks])
    repo.save_chunks(doc.id, owner, chunks, EMB.embed_documents(list(texts)), EMB.name)
    repo.update_status(doc.id, status)
    return doc


def test_create_get_list_and_duplicate(repo, owners):
    a, b = owners
    d = add_doc(repo, a, sha="same")
    assert repo.get(a, d.id).filename == "f.txt" and repo.find_by_hash(a, "same").id == d.id
    with pytest.raises(DuplicateDocument):
        add_doc(repo, a, sha="same")
    add_doc(repo, b, sha="same")  # same bytes, other tenant: allowed
    assert [x.id for x in repo.list(a)] == [d.id]


def test_update_status_roundtrips_json_fields(repo, owners):
    a, _ = owners
    d = add_doc(repo, a)
    repo.update_status(d.id, DocStatus.FAILED, error_code="x", warnings=["w1"], metadata={"k": 1}, page_count=2)
    g = repo.get(a, d.id)
    assert (g.status, g.error_code, g.warnings, g.metadata, g.page_count) == (DocStatus.FAILED, "x", ["w1"], {"k": 1}, 2)
    with pytest.raises(ValueError):
        repo.update_status(d.id, DocStatus.FAILED, owner_id="evil")


def test_chunk_vectors_roundtrip(repo, owners):
    a, _ = owners
    d = add_doc(repo, a, texts=["payment terms net thirty"])
    [(chunk, vec)] = repo.get_chunks(a, d.id)
    assert chunk.page_number == 1 and len(vec) == DIM
    want = EMB.embed_query("payment terms net thirty")
    assert max(abs(x - y) for x, y in zip(vec, want)) < 1e-5


def test_search_ranks_relevant_chunk_first(repo, owners):
    a, _ = owners
    add_doc(repo, a, "inv.pdf", ["invoice total amount due 3312 EUR", "office coffee machine kitchen"])
    add_doc(repo, a, "contract.docx", ["governing law ireland agreement parties"])
    hits = repo.search_chunks(a, EMB.embed_query("what is the invoice total amount due"), k=3)
    assert hits[0].filename == "inv.pdf" and hits[0].page_number == 1 and "3312" in hits[0].text
    assert hits[0].similarity > hits[-1].similarity and 0 < hits[0].similarity <= 1.0001
    assert len(repo.search_chunks(a, EMB.embed_query("anything"), k=2)) == 2


def test_search_never_crosses_tenants(repo, owners):
    a, b = owners
    add_doc(repo, a, "secret.txt", ["alice confidential salary figures"])
    q = EMB.embed_query("alice confidential salary figures")
    assert repo.search_chunks(b, q, k=10) == []
    assert repo.search_chunks(a, q, k=10)[0].filename == "secret.txt"
    assert repo.get_pages(b, repo.list(a)[0].id) == []


def test_search_only_returns_embedded_documents(repo, owners):
    a, _ = owners
    add_doc(repo, a, "done.txt", ["alpha beta gamma"])
    add_doc(repo, a, "half.txt", ["alpha beta gamma"], status=DocStatus.FAILED)
    assert {h.filename for h in repo.search_chunks(a, EMB.embed_query("alpha beta gamma"), k=10)} == {"done.txt"}


def test_search_doc_filter_and_min_score(repo, owners):
    a, _ = owners
    d1 = add_doc(repo, a, "one.txt", ["red apples fruit"])
    add_doc(repo, a, "two.txt", ["red apples fruit"])
    q = EMB.embed_query("red apples fruit")
    assert {h.filename for h in repo.search_chunks(a, q, doc_ids=[d1.id])} == {"one.txt"}
    assert repo.search_chunks(a, EMB.embed_query("completely unrelated zebra"), min_score=0.9) == []


def test_find_embeddings_scoped_to_owner_and_model(repo, owners):
    a, b = owners
    d = add_doc(repo, a, texts=["reusable text"])
    h = repo.get_chunks(a, d.id)[0][0].content_hash
    assert h in repo.find_embeddings(a, EMB.name, [h]) and repo.find_embeddings(b, EMB.name, [h]) == {}
    assert repo.find_embeddings(a, "other-model", [h]) == {} and repo.find_embeddings(a, EMB.name, []) == {}


def test_delete_cascades_and_is_owner_scoped(repo, owners):
    a, b = owners
    d = add_doc(repo, a, texts=["x y z"])
    assert repo.delete(b, d.id) is None and repo.get(a, d.id) is not None
    repo.delete(a, d.id)
    assert repo.get_chunks(a, d.id) == [] and repo.get_pages(a, d.id) == []


def test_filtered_search_still_returns_k_when_other_tenants_dominate(repo, owners):
    """Regression for HNSW post-filtering: a small tenant among a large one must still get k results."""
    a, b = owners
    rnd = random.Random(7)
    big = add_doc(repo, b, "big.txt")
    n = 1500
    chunks = [ChunkRecord(i, 1, f"noise {i}", 0, 5, f"n-{big.id}-{i}") for i in range(n)]
    vecs = [[rnd.gauss(0, 1) for _ in range(DIM)] for _ in range(n)]
    repo.save_chunks(big.id, b, chunks, vecs, "rand")
    add_doc(repo, a, "mine.txt", [f"my chunk number {i} about invoices" for i in range(5)])
    hits = repo.search_chunks(a, EMB.embed_query("my invoices"), k=5)
    assert len(hits) == 5 and all(h.filename == "mine.txt" for h in hits)


def test_postgres_refuses_dimension_mismatch():
    if not PG_URL:
        pytest.skip("DOCINT_TEST_DATABASE_URL not set")
    from app.repositories.postgres import PostgresDocumentRepository
    with pytest.raises(RuntimeError, match="expects 768"):
        PostgresDocumentRepository(PG_URL, 768)


# ---- invoices (structured data, exact SQL arithmetic) ----------------------------------------------------

from datetime import date  # noqa: E402
from decimal import Decimal as D  # noqa: E402

from app.models import InvoiceFilter, InvoiceRecord  # noqa: E402


def add_invoice(repo, owner, number, customer, total, currency="EUR", issued=date(2026, 1, 15), due=None,
                subtotal=None, vat=None, review=False):
    doc = add_doc(repo, owner, f"{number}.pdf")
    repo.save_invoice(InvoiceRecord(
        document_id=doc.id, owner_id=owner, invoice_number=number, customer=customer, issue_date=issued, due_date=due,
        currency=currency, subtotal=subtotal, vat_rate=D("20") if vat is not None else None, vat_amount=vat,
        total_amount=total, evidence={"total_amount": "Total: x"}, confidence={"total_amount": 0.9},
        warnings=["w"] if review else [], arithmetic_ok=True, needs_review=review, extractor_version="t"))
    return doc


def test_invoice_roundtrip_exact(repo, owners):
    a, _ = owners
    d = add_invoice(repo, a, "INV-1", "Northwind Traders Ltd", D("3312.00"), due=date(2026, 2, 14),
                    subtotal=D("2760.00"), vat=D("552.00"))
    g = repo.get_invoice(a, d.id)
    assert (g.invoice_number, g.customer, g.currency) == ("INV-1", "Northwind Traders Ltd", "EUR")
    assert (g.subtotal, g.vat_amount, g.total_amount, g.vat_rate) == (D("2760.00"), D("552.00"), D("3312.00"), D("20"))
    assert (g.issue_date, g.due_date) == (date(2026, 1, 15), date(2026, 2, 14))
    assert g.evidence == {"total_amount": "Total: x"} and g.arithmetic_ok is True and g.filename == "INV-1.pdf"


def test_invoice_upsert_replaces(repo, owners):
    a, _ = owners
    d = add_invoice(repo, a, "INV-1", "A", D("10.00"))
    repo.save_invoice(InvoiceRecord(document_id=d.id, owner_id=a, invoice_number="INV-1", customer="B",
                                    total_amount=D("99.99"), currency="USD", extractor_version="t", source="manual"))
    g = repo.get_invoice(a, d.id)
    assert (g.customer, g.total_amount, g.currency, g.source) == ("B", D("99.99"), "USD", "manual")
    assert len(repo.list_invoices(a)) == 1


def test_invoices_are_tenant_isolated(repo, owners):
    a, b = owners
    d = add_invoice(repo, a, "INV-1", "Secret Co", D("500.00"))
    assert repo.get_invoice(b, d.id) is None and repo.list_invoices(b) == [] and repo.summarize_invoices(b) == []
    assert len(repo.list_invoices(a)) == 1


def test_invoice_filters(repo, owners):
    a, _ = owners
    add_invoice(repo, a, "INV-A", "Northwind Traders Ltd", D("100.00"), issued=date(2026, 1, 10), due=date(2026, 2, 10))
    add_invoice(repo, a, "INV-B", "Contoso GmbH", D("200.00"), "USD", issued=date(2026, 3, 5), due=date(2026, 4, 5), review=True)
    add_invoice(repo, a, "inv-c", "100%_Real Co", D("300.00"), issued=date(2026, 3, 20))
    nums = lambda **kw: sorted(i.invoice_number for i in repo.list_invoices(a, InvoiceFilter(**kw)))  # noqa: E731
    assert nums(customer="northwind") == ["INV-A"] and nums(currency="usd") == ["INV-B"]
    assert nums(invoice_number="INV-C") == ["inv-c"]
    assert nums(issue_from=date(2026, 3, 1)) == ["INV-B", "inv-c"] and nums(issue_to=date(2026, 1, 31)) == ["INV-A"]
    assert nums(due_before=date(2026, 3, 1)) == ["INV-A"] and nums(needs_review=True) == ["INV-B"]
    assert nums(customer="%") == ["inv-c"] and nums(customer="_") == ["inv-c"]  # LIKE wildcards are escaped
    assert nums(document_ids=[]) == []
    assert nums(document_ids=[repo.list_invoices(a, InvoiceFilter(invoice_number="INV-A"))[0].document_id]) == ["INV-A"]


def test_filter_input_cannot_inject_sql(repo, owners):
    a, _ = owners
    add_invoice(repo, a, "INV-1", "Acme", D("1.00"))
    evil = InvoiceFilter(customer="'; DROP TABLE invoices; --", currency="EUR' OR '1'='1")
    assert repo.list_invoices(a, evil) == []
    assert len(repo.list_invoices(a)) == 1


def test_summary_sums_are_exact_and_never_mix_currencies(repo, owners):
    a, _ = owners
    for i in range(10):  # ten x 0.10 must be exactly 1.00 (floats would give 0.9999999...)
        add_invoice(repo, a, f"T-{i}", "Tiny Co", D("0.10"), subtotal=D("0.08"), vat=D("0.02"))
    add_invoice(repo, a, "U-1", "Tiny Co", D("50.00"), "USD")
    rows = {(r.currency): r for r in repo.summarize_invoices(a)}
    assert rows["EUR"].total_sum == D("1.00") and rows["EUR"].invoice_count == 10
    assert rows["EUR"].subtotal_sum == D("0.80") and rows["EUR"].vat_sum == D("0.20")
    assert rows["USD"].total_sum == D("50.00") and len(rows) == 2


def test_summary_groupings_and_missing_totals(repo, owners):
    a, _ = owners
    add_invoice(repo, a, "1", "Northwind Traders Ltd", D("100.00"), issued=date(2026, 1, 5))
    add_invoice(repo, a, "2", "northwind traders ltd ", D("50.50"), issued=date(2026, 1, 25), review=True)
    add_invoice(repo, a, "3", "Contoso", D("70.00"), issued=date(2026, 2, 1))
    add_invoice(repo, a, "4", "Contoso", None, issued=date(2026, 2, 2))
    by_c = {r.group: r for r in repo.summarize_invoices(a, group_by="customer")}
    assert by_c["northwind traders ltd"].total_sum == D("150.50") and by_c["northwind traders ltd"].needs_review_count == 1
    assert by_c["contoso"].total_sum == D("70.00") and by_c["contoso"].missing_total == 1 and by_c["contoso"].invoice_count == 2
    by_m = {r.group: r.total_sum for r in repo.summarize_invoices(a, group_by="month")}
    assert by_m == {"2026-01": D("150.50"), "2026-02": D("70.00")}
    assert repo.summarize_invoices(a)[0].total_sum == D("220.50")
    with pytest.raises(ValueError):
        repo.summarize_invoices(a, group_by="1; DROP TABLE x")


def test_invoice_sorting_puts_missing_values_last(repo, owners):
    a, _ = owners
    add_invoice(repo, a, "1", "A", D("30.00"))
    add_invoice(repo, a, "2", "B", None)
    add_invoice(repo, a, "3", "C", D("10.00"))
    assert [i.invoice_number for i in repo.list_invoices(a, sort="total", descending=True)] == ["1", "3", "2"]
    assert [i.invoice_number for i in repo.list_invoices(a, sort="total", descending=False)] == ["3", "1", "2"]


def test_invoice_deleted_with_document(repo, owners):
    a, _ = owners
    d = add_invoice(repo, a, "1", "A", D("5.00"))
    repo.delete(a, d.id)
    assert repo.get_invoice(a, d.id) is None and repo.list_invoices(a) == []


def test_aliases_contract(repo, owners):
    a, b = owners
    d = add_invoice(repo, a, "AL-1", "Zed AB", D("10.00"))
    rec = repo.get_invoice(a, d.id)
    rec.supplier = "Cherry Cosmetics"
    repo.save_invoice(rec)
    assert repo.set_alias(a, " Cherry Cosmetics ", "Xsquare UK Limited") == 1
    assert repo.get_invoice(a, d.id).supplier == "Xsquare UK Limited"
    assert repo.set_alias(a, "cherry cosmetics", "Xsquare UK Limited") == 0  # idempotent upsert
    assert repo.list_aliases(a) == {"cherry cosmetics": "Xsquare UK Limited"} and repo.list_aliases(b) == {}
    assert repo.delete_alias(b, "cherry cosmetics") is False
    assert repo.delete_alias(a, "CHERRY COSMETICS") is True and repo.list_aliases(a) == {}
