import io
import zipfile

import pytest

from app.config import Settings
from app.main import create_app
from tests.conftest import alice, bob, upload


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_request_id_header(client):
    assert client.get("/health", headers={"X-Request-ID": "abc123"}).headers["X-Request-ID"] == "abc123"
    assert client.get("/health").headers["X-Request-ID"]


# ---- upload + processing -------------------------------------------------

def test_upload_pdf_extracts(client, docs):
    r = upload(client, "INV-2026-001.pdf", docs["INV-2026-001.pdf"], alice(), "application/pdf")
    assert r.status_code == 202 and r.json()["status"] == "uploaded"
    doc_id = r.json()["id"]
    got = client.get(f"/api/v1/documents/{doc_id}", headers=alice()).json()
    assert got["status"] == "embedded" and got["page_count"] == 1 and got["detected_type"] == "invoice"
    pages = client.get(f"/api/v1/documents/{doc_id}/pages", headers=alice()).json()
    assert "INV-2026-001" in pages[0]["text"] and pages[0]["page_number"] == 1


@pytest.mark.parametrize("name,mime", [
    ("services_agreement.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ("notes.txt", "text/plain"), ("invoices.csv", "text/csv"),
])
def test_upload_other_formats(client, docs, name, mime):
    r = upload(client, name, docs[name], alice(), mime)
    assert r.status_code == 202
    assert client.get(f"/api/v1/documents/{r.json()['id']}", headers=alice()).json()["status"] == "embedded"


def test_scanned_pdf_fails_with_clear_error(client, docs):
    doc_id = upload(client, "scanned.pdf", docs["scanned.pdf"], alice()).json()["id"]
    got = client.get(f"/api/v1/documents/{doc_id}", headers=alice()).json()
    assert got["status"] == "failed" and got["error_code"] == "ocr_required"


def test_duplicate_upload_not_reprocessed(client, docs):
    first = upload(client, "a.pdf", docs["INV-2026-001.pdf"], alice())
    again = upload(client, "renamed.pdf", docs["INV-2026-001.pdf"], alice())
    assert again.status_code == 200 and again.json()["duplicate"] is True and again.json()["id"] == first.json()["id"]
    assert len(client.get("/api/v1/documents", headers=alice()).json()) == 1


def test_same_file_different_owner_is_separate(client, docs):
    a = upload(client, "a.pdf", docs["INV-2026-001.pdf"], alice()).json()
    b = upload(client, "a.pdf", docs["INV-2026-001.pdf"], bob()).json()
    assert a["id"] != b["id"] and b["duplicate"] is False


# ---- validation ----------------------------------------------------------

def test_reject_unsupported_extension(client):
    assert upload(client, "evil.exe", b"MZ....", alice()).status_code == 415


def test_reject_extension_content_mismatch(client):
    r = upload(client, "fake.pdf", b"just text, not a pdf", alice())
    assert r.status_code == 415 and r.json()["detail"]["code"] == "content_mismatch"


def test_reject_wrong_declared_mime(client, docs):
    r = upload(client, "a.pdf", docs["INV-2026-001.pdf"], alice(), "text/html")
    assert r.status_code == 415 and r.json()["detail"]["code"] == "mime_mismatch"


def test_reject_empty_and_oversize(client):
    assert upload(client, "a.txt", b"", alice()).status_code == 400
    r = upload(client, "big.txt", b"x" * (1024 * 1024 + 1), alice())
    assert r.status_code == 413


def test_reject_binary_disguised_as_txt(client):
    assert upload(client, "a.txt", b"abc\x00\x01binary", alice()).status_code == 415


def test_reject_zip_that_is_not_docx(client):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hello.txt", "hi")
    assert upload(client, "a.docx", buf.getvalue(), alice()).status_code == 415


def test_docx_zip_bomb_rejected(tmp_path):
    c = __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(
        create_app(Settings(env="dev", data_dir=tmp_path, max_docx_uncompressed_bytes=10_000, embedding_provider="hash", embedding_dimensions=64)))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<x/>")
        z.writestr("word/document.xml", "a" * 5_000_000)  # compresses tiny, expands huge
    r = upload(c, "bomb.docx", buf.getvalue(), alice())
    assert r.status_code == 413 and r.json()["detail"]["code"] == "decompression_limit"


def test_filename_path_traversal_is_neutralised(client, docs, settings):
    r = upload(client, "../../etc/passwd.txt", docs["notes.txt"], alice())
    assert r.status_code == 202 and r.json()["filename"] == "passwd.txt"
    stored = [p for p in settings.upload_dir.rglob("*") if p.is_file()]
    assert len(stored) == 1 and stored[0].suffix == ".bin"


# ---- authentication & authorization --------------------------------------

def test_requires_auth(client, docs):
    assert client.get("/api/v1/documents").status_code == 401
    assert upload(client, "a.txt", docs["notes.txt"], {}).status_code == 401
    assert client.get("/api/v1/documents", headers={"X-User-Id": "../bad"}).status_code == 401


def test_tenant_isolation(client, docs):
    doc_id = upload(client, "a.pdf", docs["INV-2026-001.pdf"], alice()).json()["id"]
    assert client.get("/api/v1/documents", headers=bob()).json() == []
    for path in (f"/api/v1/documents/{doc_id}", f"/api/v1/documents/{doc_id}/pages"):
        assert client.get(path, headers=bob()).status_code == 404
    assert client.delete(f"/api/v1/documents/{doc_id}", headers=bob()).status_code == 404
    assert client.get(f"/api/v1/documents/{doc_id}", headers=alice()).status_code == 200  # untouched


def test_delete_removes_record_pages_and_file(client, docs, settings):
    doc_id = upload(client, "a.pdf", docs["INV-2026-001.pdf"], alice()).json()["id"]
    assert client.delete(f"/api/v1/documents/{doc_id}", headers=alice()).status_code == 204
    assert client.get(f"/api/v1/documents/{doc_id}", headers=alice()).status_code == 404
    assert not [p for p in settings.upload_dir.rglob("*") if p.is_file()]
    # can re-upload after delete
    assert upload(client, "a.pdf", docs["INV-2026-001.pdf"], alice()).status_code == 202


def test_dev_auth_refused_outside_dev(tmp_path):
    with pytest.raises(RuntimeError):
        create_app(Settings(env="production", data_dir=tmp_path, auth_mode="dev_header", embedding_provider="hash"))
