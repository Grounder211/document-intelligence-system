import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.embeddings import HashEmbeddingProvider
from tests.conftest import alice, bob, upload


class BoomLLM:
    name = "boom"
    calls = 0

    def generate(self, *a, **k):
        BoomLLM.calls += 1
        raise AssertionError("LLM must not be called for structured questions")


@pytest.fixture
def client(tmp_path, docs):
    s = Settings(env="dev", data_dir=tmp_path, embedding_provider="hash", embedding_dimensions=64, rag_min_score=0.2)
    c = TestClient(create_app(s, embedder=HashEmbeddingProvider(64), llm=BoomLLM()))
    for n in ("INV-2026-001.pdf", "INV-2026-002.pdf", "INV-2026-003.pdf"):
        upload(c, n, docs[n], alice())
    return c


def ask(c, q, h=None):
    return c.post("/api/v1/ask", json={"question": q}, headers=h or alice()).json()


def test_single_invoice_total_is_exact_and_cited(client):
    b = ask(client, "What is the total amount due on invoice INV-2026-001?")
    assert b["method"] == "structured_sql" and not b["abstained"]
    assert "EUR 3,312.00" in b["answer"] and b["citations"][0]["filename"] == "INV-2026-001.pdf"
    assert b["model"] is None and BoomLLM.calls == 0


def test_single_invoice_due_date(client):
    b = ask(client, "When is invoice INV-2026-001 due?")
    assert "2026-02-14" in b["answer"] and b["method"] == "structured_sql"


def test_total_per_currency_never_mixed(client):
    b = ask(client, "What is the total of all invoices?")
    assert "EUR 5,989.50" in b["answer"] and "USD 2,700.00" in b["answer"]


def test_customer_filter(client):
    b = ask(client, "How much did we invoice Contoso?")
    assert "EUR 2,677.50" in b["answer"] and "5,989.50" not in b["answer"]


def test_count(client):
    assert "3 invoices" in ask(client, "How many invoices do I have?")["answer"]


def test_largest(client):
    b = ask(client, "Which is the largest EUR invoice?")
    assert "INV-2026-001" in b["answer"] and "3,312.00" in b["answer"]


def test_tenant_isolation(client):
    b = ask(client, "What is the total of all invoices?", bob())
    assert b["abstained"] and b["abstain_reason"] == "no_structured_data" and not b["citations"]
    b = ask(client, "total amount on invoice INV-2026-001", bob())
    assert b["abstained"]


def test_non_financial_question_falls_through_to_rag(tmp_path, docs):
    from tests.test_rag import FakeLLM, make
    llm = FakeLLM()
    c = make(tmp_path, llm, structured_qa_enabled=True)
    upload(c, "services_agreement.docx", docs["services_agreement.docx"], alice())
    b = ask(c, "governing law agreement")
    assert b["method"] == "rag" and llm.calls == 1


def test_currency_in_question_filters(client):
    b = ask(client, "Which is the largest EUR invoice?")
    assert "USD" not in b["answer"] and "INV-2026-001" in b["answer"]
    assert "USD 2,700.00" in ask(client, "total invoiced in USD")["answer"]


def test_supplier_questions(tmp_path):
    from app.config import Settings
    c = TestClient(create_app(Settings(env="dev", data_dir=tmp_path, embedding_provider="hash", embedding_dimensions=64),
                              embedder=HashEmbeddingProvider(64), llm=BoomLLM()))
    for n, sup, tot in (("a.txt", "Alpha Cosmetics Ltd", "100.00"), ("b.txt", "Beta Wholesale Ltd", "250.00")):
        body = f"{sup}\nINVOICE\nInvoice No. {n[0].upper()}-1\nBilled To: Zed Corp AB\nSubtotal: £{tot}\nTotal £{tot}\n"
        c.post("/api/v1/documents", files={"file": (n, body.encode(), "text/plain")}, headers=alice())
    b = ask(c, "How much did we buy from Alpha Cosmetics?")
    assert "GBP 100.00" in b["answer"] and "250" not in b["answer"] and b["method"] == "structured_sql"
    assert "Totals per supplier" in ask(c, "total from Alpha Cosmetics and Beta Wholesale")["answer"]
    rows = c.get("/api/v1/invoices/summary?group_by=supplier", headers=alice()).json()
    assert {r["label"]: r["total_sum"] for r in rows} == {"Alpha Cosmetics Ltd": "100.00", "Beta Wholesale Ltd": "250.00"}
    assert len(c.get("/api/v1/invoices?supplier=beta", headers=alice()).json()) == 1


def test_aliases_rewrite_existing_invoices_questions_and_new_uploads(tmp_path):
    from app.config import Settings
    c = TestClient(create_app(Settings(env="dev", data_dir=tmp_path, embedding_provider="hash", embedding_dimensions=64),
                              embedder=HashEmbeddingProvider(64), llm=BoomLLM()))

    def inv(name, sup, total):
        body = f"{sup}\nINVOICE\nInvoice No. {name[0].upper()}-1\nBilled To: Zed Corp AB\nSubtotal: £{total}\nTotal £{total}\n"
        c.post("/api/v1/documents", files={"file": (name, body.encode(), "text/plain")}, headers=alice())
    inv("a.txt", "Xsquare UK Limited", "100.00")
    assert "100.00" not in ask(c, "total from Cherry Cosmetics")["answer"]  # unknown brand name: no match yet
    r = c.put("/api/v1/aliases", json={"alias": "Cherry Cosmetics", "canonical": "Xsquare UK Limited"}, headers=alice())
    assert r.status_code == 200 and r.json()["alias"] == "cherry cosmetics"
    assert "GBP 100.00" in ask(c, "total from Cherry Cosmetics")["answer"]
    inv("b.txt", "Cherry Cosmetics", "50.00")  # new upload under the brand name is normalised at ingest
    rows = c.get("/api/v1/invoices/summary?group_by=supplier", headers=alice()).json()
    assert [(r["label"], r["total_sum"]) for r in rows] == [("Xsquare UK Limited", "150.00")]
    assert c.get("/api/v1/aliases", headers=alice()).json() == [{"alias": "cherry cosmetics", "canonical": "Xsquare UK Limited"}]
    # tenant isolation + validation + delete
    assert c.get("/api/v1/aliases", headers=bob()).json() == []
    assert c.put("/api/v1/aliases", json={"alias": "x y", "canonical": "X Y"}, headers=alice()).status_code == 422
    assert c.delete("/api/v1/aliases/cherry%20cosmetics", headers=bob()).status_code == 404
    assert c.delete("/api/v1/aliases/cherry%20cosmetics", headers=alice()).status_code == 204


def test_party_listing_counts_and_totals_come_from_sql(client):
    BoomLLM.calls = 0
    for q, expect in [("how many suppliers are there", "supplier"), ("list the customers", "customer"),
                      ("total per customer", "Totals per customer")]:
        b = ask(client, q)
        assert b["method"] == "structured_sql" and not b["abstained"] and expect in b["answer"], (q, b["answer"])
        assert b["citations"] and b["model"] is None
    n = ask(client, "how many customers do I have")["answer"]
    assert n.startswith(("2 customers", "3 customers", "1 customer")) and "Northwind" in n
    assert BoomLLM.calls == 0


def test_party_words_in_contract_questions_are_not_hijacked(client):
    from app.services.finance_qa import answer_structured
    assert answer_structured(client.app.state.repo, "alice", "who is the customer in the agreement?") is None


def test_who_issued_invoice_returns_supplier_not_date(tmp_path):
    from app.services.finance_qa import _FIELD_WORDS
    pick = lambda q: next((n for n, p in _FIELD_WORDS if p.search(q)), None)  # noqa: E731
    assert pick("which company issued invoice vc9855?") == "supplier"
    assert pick("who issued invoice 1?") == "supplier"
    assert pick("when was invoice 1 issued?") == "issue_date"
    assert pick("who is invoice 1 billed to?") == "customer"
