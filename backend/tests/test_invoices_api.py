import io
from datetime import date
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from app.config import Settings
from app.main import create_app
from app.services.embeddings import HashEmbeddingProvider
from tests.conftest import alice, bob, upload

BASE = "/api/v1/invoices"


def pdf(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    y = 800
    for ln in lines:
        c.drawString(50, y, ln)
        y -= 16
    c.save()
    return buf.getvalue()


def inv_pdf(number, customer, issued, due, sub, vat, total, cur="EUR"):
    return pdf([f"INVOICE  Invoice No: {number}", f"Customer: {customer}", f"Issue Date: {issued}", f"Due Date: {due}",
                f"Currency: {cur}", f"Subtotal: {sub}", f"VAT (20%): {vat}", f"Total Amount Due: {total} {cur}"])


@pytest.fixture
def c(tmp_path):
    s = Settings(env="dev", data_dir=tmp_path, embedding_provider="hash", embedding_dimensions=64)
    return TestClient(create_app(s, embedder=HashEmbeddingProvider(64)))


@pytest.fixture
def seeded(c, docs):
    upload(c, "a.pdf", docs["INV-2026-001.pdf"], alice())
    upload(c, "b.pdf", docs["INV-2026-002.pdf"], alice())
    upload(c, "c.pdf", docs["INV-2026-003.pdf"], alice())  # USD, 0% VAT
    return c


def test_upload_extracts_structured_fields(seeded):
    rows = {r["invoice_number"]: r for r in seeded.get(BASE, headers=alice()).json()}
    assert set(rows) == {"INV-2026-001", "INV-2026-002", "INV-2026-003"}
    r = rows["INV-2026-001"]
    assert (r["customer"], r["issue_date"], r["due_date"], r["currency"]) == ("Northwind Traders Ltd", "2026-01-15", "2026-02-14", "EUR")
    assert (r["subtotal"], r["vat_amount"], r["total_amount"]) == ("2760.00", "552.00", "3312.00")
    assert r["arithmetic_ok"] is True and r["needs_review"] is False and r["source"] == "auto"
    assert r["evidence"]["total_amount"] == "Total Amount Due: 3,312.00 EUR"
    assert rows["INV-2026-003"]["currency"] == "USD" and rows["INV-2026-003"]["total_amount"] == "2700.00"


def test_non_invoice_documents_get_no_invoice_row(c, docs):
    for n in ("notes.txt", "services_agreement.docx", "invoices.csv"):
        upload(c, n, docs[n], alice())
    assert c.get(BASE, headers=alice()).json() == []


def test_summary_is_exact_and_per_currency(seeded):
    rows = {r["currency"]: r for r in seeded.get(f"{BASE}/summary", headers=alice()).json()}
    assert rows["EUR"]["total_sum"] == "5989.50" and rows["EUR"]["invoice_count"] == 2   # 3312.00 + 2677.50
    assert rows["USD"]["total_sum"] == "2700.00" and len(rows) == 2
    by_cust = seeded.get(f"{BASE}/summary?group_by=customer&currency=EUR", headers=alice()).json()
    assert {r["label"]: r["total_sum"] for r in by_cust} == {"Northwind Traders Ltd": "3312.00", "Contoso Retail GmbH": "2677.50"}


def test_filters_and_sorting(seeded):
    names = lambda q: [r["invoice_number"] for r in seeded.get(f"{BASE}?{q}", headers=alice()).json()]  # noqa: E731
    assert names("customer=northwind&sort=issue_date&order=asc") == ["INV-2026-001", "INV-2026-003"]
    assert names("issue_from=2026-02-01&issue_to=2026-02-28") == ["INV-2026-002"]
    assert names("sort=total&order=desc&currency=EUR") == ["INV-2026-001", "INV-2026-002"]
    assert names("due_before=2026-03-01") == ["INV-2026-001"]


def test_input_validation(seeded):
    assert seeded.get(f"{BASE}?currency=EURO", headers=alice()).status_code == 422
    assert seeded.get(f"{BASE}?sort=password", headers=alice()).status_code == 422
    assert seeded.get(f"{BASE}/summary?group_by=1;DROP", headers=alice()).status_code == 422
    assert seeded.get(f"{BASE}?issue_from=notadate", headers=alice()).status_code == 422


def test_authorization_and_tenant_isolation(seeded):
    doc_id = seeded.get(BASE, headers=alice()).json()[0]["document_id"]
    assert seeded.get(BASE).status_code == 401 and seeded.get(f"{BASE}/summary").status_code == 401
    assert seeded.get(BASE, headers=bob()).json() == [] and seeded.get(f"{BASE}/summary", headers=bob()).json() == []
    assert seeded.get(f"{BASE}/{doc_id}", headers=bob()).status_code == 404
    assert seeded.patch(f"{BASE}/{doc_id}", json={"total_amount": "1.00"}, headers=bob()).status_code == 404
    assert seeded.get(f"{BASE}/{doc_id}", headers=alice()).json()["total_amount"] != "1.00"


def test_manual_correction_recomputes_validation_and_marks_source(c):
    bad = inv_pdf("M-1", "Bad Math Ltd", "2026-01-01", "2026-01-31", "100.00", "20.00", "150.00")
    doc_id = upload(c, "m.pdf", bad, alice()).json()["id"]
    r = c.get(f"{BASE}/{doc_id}", headers=alice()).json()
    assert r["arithmetic_ok"] is False and r["needs_review"] is True and "arithmetic_mismatch" in r["warnings"]
    fixed = c.patch(f"{BASE}/{doc_id}", json={"total_amount": "120.00"}, headers=alice()).json()
    assert fixed["total_amount"] == "120.00" and fixed["arithmetic_ok"] is True and fixed["needs_review"] is False
    assert fixed["source"] == "manual" and fixed["evidence"]["total_amount"] == "(manually corrected)"
    assert fixed["customer"] == "Bad Math Ltd"  # untouched fields survive
    cleared = c.patch(f"{BASE}/{doc_id}", json={"currency": None}, headers=alice()).json()
    assert cleared["currency"] is None and cleared["needs_review"] is True and "missing_currency" in cleared["warnings"]


@pytest.mark.parametrize("body", [{}, {"currency": "XXX"}, {"total_amount": "abc"}, {"total_amount": "1" * 20},
                                  {"vat_rate": "150"}, {"invoice_number": "x" * 41}])
def test_manual_correction_validation(c, body):
    doc_id = upload(c, "m.pdf", inv_pdf("V-1", "Acme", "2026-01-01", "2026-01-31", "100.00", "20.00", "120.00"), alice()).json()["id"]
    assert c.patch(f"{BASE}/{doc_id}", json=body, headers=alice()).status_code == 422


def test_duplicate_invoice_number_across_documents_is_flagged(c):
    a = inv_pdf("DUP-1", "Acme", "2026-01-01", "2026-01-31", "100.00", "20.00", "120.00")
    b = inv_pdf("DUP-1", "Acme", "2026-01-01", "2026-01-31", "200.00", "40.00", "240.00")  # same number, different file
    upload(c, "a.pdf", a, alice())
    upload(c, "b.pdf", b, alice())
    rows = c.get(BASE, headers=alice()).json()
    assert len(rows) == 2 and sum("duplicate_invoice_number" in r["warnings"] for r in rows) == 1
    assert next(r for r in rows if "duplicate_invoice_number" in r["warnings"])["needs_review"] is True


def test_deleting_document_removes_invoice(seeded):
    rows = seeded.get(BASE, headers=alice()).json()
    seeded.delete(f"/api/v1/documents/{rows[0]['document_id']}", headers=alice())
    assert len(seeded.get(BASE, headers=alice()).json()) == len(rows) - 1


def test_dates_are_real_dates(seeded):
    r = seeded.get(f"{BASE}?invoice_number=inv-2026-002", headers=alice()).json()[0]
    assert date.fromisoformat(r["issue_date"]) == date(2026, 2, 3) and D(r["total_amount"]) == D("2677.50")
