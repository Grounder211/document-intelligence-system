"""Document persistence.

`DocumentRepository` is the seam: SQLite backs local dev and tests, and a Supabase
Postgres implementation replaces it in Phase 4 without touching services or API.
Every read/delete takes owner_id, so tenant isolation is enforced at the data layer.
"""
from __future__ import annotations

import json
import sqlite3
from array import array
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Protocol

from app.models import (ChunkRecord, DocStatus, DocumentRecord, FileKind, InvoiceFilter, InvoiceRecord, InvoiceSummaryRow,
                        PageRecord, SearchHit)
from app.repositories import invoice_sql as isql


class DuplicateDocument(Exception):
    pass


class DocumentRepository(Protocol):
    def create(self, doc: DocumentRecord) -> DocumentRecord: ...
    def get(self, owner_id: str, doc_id: str) -> DocumentRecord | None: ...
    def find_by_hash(self, owner_id: str, sha256: str) -> DocumentRecord | None: ...
    def list(self, owner_id: str) -> list[DocumentRecord]: ...
    def update_status(self, doc_id: str, status: DocStatus, **fields) -> None: ...
    def save_pages(self, doc_id: str, pages: list[PageRecord]) -> None: ...
    def get_pages(self, owner_id: str, doc_id: str) -> list[PageRecord]: ...
    def delete(self, owner_id: str, doc_id: str) -> DocumentRecord | None: ...
    def save_chunks(self, doc_id: str, owner_id: str, chunks: list[ChunkRecord],
                    vectors: list[list[float]], model: str) -> None: ...
    def find_embeddings(self, owner_id: str, model: str, hashes: list[str]) -> dict[str, list[float]]: ...
    def get_chunks(self, owner_id: str, doc_id: str) -> list[tuple[ChunkRecord, list[float]]]: ...
    def search_chunks(self, owner_id: str, query: list[float], k: int = 5, doc_ids: list[str] | None = None,
                      min_score: float = 0.0) -> list[SearchHit]: ...
    def save_invoice(self, rec: InvoiceRecord) -> None: ...
    def get_invoice(self, owner_id: str, doc_id: str) -> InvoiceRecord | None: ...
    def list_aliases(self, owner_id: str) -> dict[str, str]: ...
    def set_alias(self, owner_id: str, alias: str, canonical: str) -> int: ...
    def delete_alias(self, owner_id: str, alias: str) -> bool: ...
    def list_invoices(self, owner_id: str, flt: InvoiceFilter | None = None, sort: str = "issue_date",
                      descending: bool = True, limit: int = 100) -> list[InvoiceRecord]: ...
    def summarize_invoices(self, owner_id: str, flt: InvoiceFilter | None = None,
                           group_by: str = "none") -> list[InvoiceSummaryRow]: ...


def _pack(v: list[float]) -> bytes:
    return array("f", v).tobytes()


def _unpack(b: bytes) -> list[float]:
    a = array("f")
    a.frombytes(b)
    return list(a)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    kind TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    storage_key TEXT NOT NULL,
    status TEXT NOT NULL,
    detected_type TEXT,
    page_count INTEGER,
    error_code TEXT,
    error_message TEXT,
    warnings TEXT NOT NULL DEFAULT '[]',
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (owner_id, sha256)
);
CREATE INDEX IF NOT EXISTS idx_documents_owner ON documents(owner_id, created_at);
CREATE TABLE IF NOT EXISTS document_pages (
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    text TEXT NOT NULL,
    method TEXT NOT NULL,
    PRIMARY KEY (document_id, page_number)
);
-- Phase 3 stores vectors as float32 BLOBs so the pipeline is testable end to end.
-- Phase 4 moves chunks + embeddings to Postgres pgvector behind the same interface.
CREATE TABLE IF NOT EXISTS chunks (
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    owner_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    page_number INTEGER NOT NULL,
    text TEXT NOT NULL,
    char_start INTEGER NOT NULL,
    char_end INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    embedding BLOB NOT NULL,
    embedding_model TEXT NOT NULL,
    PRIMARY KEY (document_id, chunk_index)
);
CREATE INDEX IF NOT EXISTS idx_chunks_reuse ON chunks(owner_id, embedding_model, content_hash);
-- Structured invoice fields. Money = integer minor units x100 (exact sums). Mirrors migrations/003_invoices.sql.
CREATE TABLE IF NOT EXISTS party_aliases (
    owner_id TEXT NOT NULL, alias TEXT NOT NULL, canonical TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY (owner_id, alias)
);
CREATE TABLE IF NOT EXISTS invoices (
    document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    owner_id TEXT NOT NULL,
    invoice_number TEXT, customer TEXT, supplier TEXT, issue_date TEXT, due_date TEXT, currency TEXT,
    subtotal_minor INTEGER, vat_rate TEXT, vat_minor INTEGER, total_minor INTEGER,
    evidence TEXT NOT NULL DEFAULT '{}', confidence TEXT NOT NULL DEFAULT '{}', warnings TEXT NOT NULL DEFAULT '[]',
    arithmetic_ok INTEGER, needs_review INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'auto', extractor_version TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_invoices_owner ON invoices(owner_id, issue_date);
"""

_UPDATABLE = {"detected_type", "page_count", "error_code", "error_message", "warnings", "metadata"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class SqliteDocumentRepository:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(_SCHEMA)
            if "supplier" not in {r[1] for r in c.execute("PRAGMA table_info(invoices)")}:  # pre-existing dev DBs
                c.execute("ALTER TABLE invoices ADD COLUMN supplier TEXT")

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        # One short-lived connection per call: safe across FastAPI's worker threads.
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _row_to_doc(r: sqlite3.Row) -> DocumentRecord:
        return DocumentRecord(
            id=r["id"], owner_id=r["owner_id"], filename=r["filename"],
            kind=FileKind(r["kind"]), mime_type=r["mime_type"], size_bytes=r["size_bytes"],
            sha256=r["sha256"], storage_key=r["storage_key"], status=DocStatus(r["status"]),
            detected_type=r["detected_type"], page_count=r["page_count"],
            error_code=r["error_code"], error_message=r["error_message"],
            warnings=json.loads(r["warnings"]), metadata=json.loads(r["metadata"]),
            created_at=r["created_at"], updated_at=r["updated_at"],
        )

    def create(self, doc: DocumentRecord) -> DocumentRecord:
        doc.created_at = doc.updated_at = _now()
        try:
            with self._conn() as c:
                c.execute(
                    "INSERT INTO documents (id, owner_id, filename, kind, mime_type, size_bytes, sha256,"
                    " storage_key, status, warnings, metadata, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (doc.id, doc.owner_id, doc.filename, doc.kind.value, doc.mime_type, doc.size_bytes,
                     doc.sha256, doc.storage_key, doc.status.value, json.dumps(doc.warnings),
                     json.dumps(doc.metadata), doc.created_at, doc.updated_at),
                )
        except sqlite3.IntegrityError as exc:
            raise DuplicateDocument(doc.sha256) from exc
        return doc

    def get(self, owner_id: str, doc_id: str) -> DocumentRecord | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM documents WHERE id=? AND owner_id=?", (doc_id, owner_id)).fetchone()
        return self._row_to_doc(r) if r else None

    def find_by_hash(self, owner_id: str, sha256: str) -> DocumentRecord | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM documents WHERE owner_id=? AND sha256=?", (owner_id, sha256)).fetchone()
        return self._row_to_doc(r) if r else None

    def list(self, owner_id: str) -> list[DocumentRecord]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM documents WHERE owner_id=? ORDER BY created_at DESC", (owner_id,)
            ).fetchall()
        return [self._row_to_doc(r) for r in rows]

    def update_status(self, doc_id: str, status: DocStatus, **fields) -> None:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"cannot update fields: {sorted(unknown)}")
        sets, params = ["status=?", "updated_at=?"], [status.value, _now()]
        for k, v in fields.items():
            sets.append(f"{k}=?")
            params.append(json.dumps(v) if k in ("warnings", "metadata") else v)
        params.append(doc_id)
        with self._conn() as c:
            c.execute(f"UPDATE documents SET {', '.join(sets)} WHERE id=?", params)

    def save_pages(self, doc_id: str, pages: list[PageRecord]) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM document_pages WHERE document_id=?", (doc_id,))
            c.executemany(
                "INSERT INTO document_pages (document_id, page_number, text, method) VALUES (?,?,?,?)",
                [(doc_id, p.page_number, p.text, p.method) for p in pages],
            )

    def get_pages(self, owner_id: str, doc_id: str) -> list[PageRecord]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT p.page_number, p.text, p.method FROM document_pages p"
                " JOIN documents d ON d.id = p.document_id"
                " WHERE p.document_id=? AND d.owner_id=? ORDER BY p.page_number",
                (doc_id, owner_id),
            ).fetchall()
        return [PageRecord(r["page_number"], r["text"], r["method"]) for r in rows]

    def delete(self, owner_id: str, doc_id: str) -> DocumentRecord | None:
        doc = self.get(owner_id, doc_id)
        if doc is None:
            return None
        with self._conn() as c:
            c.execute("DELETE FROM documents WHERE id=? AND owner_id=?", (doc_id, owner_id))
        return doc

    # ---- chunks & embeddings -------------------------------------------------

    def save_chunks(self, doc_id: str, owner_id: str, chunks: list[ChunkRecord],
                    vectors: list[list[float]], model: str) -> None:
        if len(chunks) != len(vectors):
            raise ValueError("chunks and vectors length mismatch")
        with self._conn() as c:
            c.execute("DELETE FROM chunks WHERE document_id=?", (doc_id,))
            c.executemany(
                "INSERT INTO chunks (document_id, owner_id, chunk_index, page_number, text, char_start,"
                " char_end, content_hash, embedding, embedding_model) VALUES (?,?,?,?,?,?,?,?,?,?)",
                [(doc_id, owner_id, k.chunk_index, k.page_number, k.text, k.char_start, k.char_end,
                  k.content_hash, _pack(v), model) for k, v in zip(chunks, vectors)],
            )

    def find_embeddings(self, owner_id: str, model: str, hashes: list[str]) -> dict[str, list[float]]:
        """Already-computed vectors for identical text, scoped to this owner and model (no cross-tenant reuse)."""
        found: dict[str, list[float]] = {}
        with self._conn() as c:
            for i in range(0, len(hashes), 500):  # stay under SQLite's variable limit
                batch = hashes[i:i + 500]
                rows = c.execute(
                    f"SELECT content_hash, embedding FROM chunks WHERE owner_id=? AND embedding_model=?"
                    f" AND content_hash IN ({','.join('?' * len(batch))})", [owner_id, model, *batch]).fetchall()
                found.update({r["content_hash"]: _unpack(r["embedding"]) for r in rows})
        return found

    def get_chunks(self, owner_id: str, doc_id: str) -> list[tuple[ChunkRecord, list[float]]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM chunks WHERE document_id=? AND owner_id=? ORDER BY chunk_index",
                (doc_id, owner_id)).fetchall()
        return [(ChunkRecord(r["chunk_index"], r["page_number"], r["text"], r["char_start"], r["char_end"],
                             r["content_hash"]), _unpack(r["embedding"])) for r in rows]

    def search_chunks(self, owner_id: str, query: list[float], k: int = 5, doc_ids: list[str] | None = None,
                      min_score: float = 0.0) -> list[SearchHit]:
        """Brute-force cosine search (dev/test parity with Postgres match_chunks). Fine for small corpora only."""
        import math
        qn = math.sqrt(sum(x * x for x in query)) or 1.0
        with self._conn() as c:
            rows = c.execute(
                "SELECT c.document_id, d.filename, c.chunk_index, c.page_number, c.text, c.embedding"
                " FROM chunks c JOIN documents d ON d.id=c.document_id AND d.owner_id=c.owner_id"
                " WHERE c.owner_id=? AND d.status='embedded'", (owner_id,)).fetchall()
        hits = []
        for r in rows:
            if doc_ids is not None and r["document_id"] not in doc_ids:
                continue
            v = _unpack(r["embedding"])
            vn = math.sqrt(sum(x * x for x in v)) or 1.0
            sim = sum(a * b for a, b in zip(query, v)) / (qn * vn)
            if sim >= min_score:
                hits.append(SearchHit(r["document_id"], r["filename"], r["chunk_index"], r["page_number"], r["text"], sim))
        return sorted(hits, key=lambda h: h.similarity, reverse=True)[:k]

    # ---- invoices ------------------------------------------------------------------------------

    def save_invoice(self, rec: InvoiceRecord) -> None:
        now = _now()
        with self._conn() as c:
            c.execute(
                "INSERT INTO invoices (document_id, owner_id, invoice_number, customer, supplier, issue_date, due_date, currency,"
                " subtotal_minor, vat_rate, vat_minor, total_minor, evidence, confidence, warnings, arithmetic_ok,"
                " needs_review, source, extractor_version, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(document_id) DO UPDATE SET invoice_number=excluded.invoice_number,"
                " customer=excluded.customer, supplier=excluded.supplier, issue_date=excluded.issue_date, due_date=excluded.due_date,"
                " currency=excluded.currency, subtotal_minor=excluded.subtotal_minor, vat_rate=excluded.vat_rate,"
                " vat_minor=excluded.vat_minor, total_minor=excluded.total_minor, evidence=excluded.evidence,"
                " confidence=excluded.confidence, warnings=excluded.warnings, arithmetic_ok=excluded.arithmetic_ok,"
                " needs_review=excluded.needs_review, source=excluded.source,"
                " extractor_version=excluded.extractor_version, updated_at=excluded.updated_at",
                (rec.document_id, rec.owner_id, rec.invoice_number, rec.customer, rec.supplier,
                 rec.issue_date.isoformat() if rec.issue_date else None,
                 rec.due_date.isoformat() if rec.due_date else None, rec.currency, isql.to_minor(rec.subtotal),
                 None if rec.vat_rate is None else str(rec.vat_rate), isql.to_minor(rec.vat_amount),
                 isql.to_minor(rec.total_amount), json.dumps(rec.evidence), json.dumps(rec.confidence),
                 json.dumps(rec.warnings), None if rec.arithmetic_ok is None else int(rec.arithmetic_ok),
                 int(rec.needs_review), rec.source, rec.extractor_version, now, now))

    @staticmethod
    def _inv(r) -> InvoiceRecord:
        from decimal import Decimal
        return InvoiceRecord(
            document_id=r["document_id"], owner_id=r["owner_id"], invoice_number=r["invoice_number"],
            customer=r["customer"], supplier=r["supplier"], issue_date=isql.parse_date(r["issue_date"]), due_date=isql.parse_date(r["due_date"]),
            currency=r["currency"], subtotal=isql.from_minor(r["subtotal_minor"]),
            vat_rate=None if r["vat_rate"] is None else Decimal(r["vat_rate"]), vat_amount=isql.from_minor(r["vat_minor"]),
            total_amount=isql.from_minor(r["total_minor"]), evidence=json.loads(r["evidence"]),
            confidence=json.loads(r["confidence"]), warnings=json.loads(r["warnings"]),
            arithmetic_ok=None if r["arithmetic_ok"] is None else bool(r["arithmetic_ok"]),
            needs_review=bool(r["needs_review"]), source=r["source"], extractor_version=r["extractor_version"],
            filename=r["filename"], created_at=r["created_at"], updated_at=r["updated_at"])

    def list_aliases(self, owner_id: str) -> dict[str, str]:
        with self._conn() as c:
            return {r["alias"]: r["canonical"] for r in c.execute(
                "SELECT alias, canonical FROM party_aliases WHERE owner_id=? ORDER BY alias", (owner_id,))}

    def set_alias(self, owner_id: str, alias: str, canonical: str) -> int:
        """Upsert the alias and rewrite this owner's existing invoices that use it. Returns rows rewritten."""
        alias = alias.strip().lower()
        n = 0
        with self._conn() as c:
            c.execute("INSERT INTO party_aliases (owner_id, alias, canonical, created_at) VALUES (?,?,?,?) "
                      "ON CONFLICT(owner_id, alias) DO UPDATE SET canonical=excluded.canonical", (owner_id, alias, canonical, _now()))
            for col in ("supplier", "customer"):
                n += c.execute(f"UPDATE invoices SET {col}=? WHERE owner_id=? AND lower(trim({col}))=? AND {col}<>?",
                               (canonical, owner_id, alias, canonical)).rowcount
        return n

    def delete_alias(self, owner_id: str, alias: str) -> bool:
        with self._conn() as c:
            return c.execute("DELETE FROM party_aliases WHERE owner_id=? AND alias=?", (owner_id, alias.strip().lower())).rowcount > 0

    def get_invoice(self, owner_id: str, doc_id: str) -> InvoiceRecord | None:
        with self._conn() as c:
            r = c.execute("SELECT i.*, d.filename FROM invoices i JOIN documents d ON d.id = i.document_id"
                          " WHERE i.owner_id = ? AND i.document_id = ?", (owner_id, doc_id)).fetchone()
        return self._inv(r) if r else None

    def list_invoices(self, owner_id: str, flt: InvoiceFilter | None = None, sort: str = "issue_date",
                      descending: bool = True, limit: int = 100) -> list[InvoiceRecord]:
        where, params = isql.build_where(owner_id, flt, "?", iso_dates=True)
        order = isql.SORTS.get(sort, isql.SORTS["issue_date"])
        sql = (f"SELECT i.*, d.filename FROM invoices i JOIN documents d ON d.id = i.document_id WHERE {where}"
               f" ORDER BY {order} IS NULL, {order} {'DESC' if descending else 'ASC'}, i.document_id LIMIT ?")
        with self._conn() as c:
            rows = c.execute(sql, [*params, max(1, min(limit, 1000))]).fetchall()
        return [self._inv(r) for r in rows]

    def summarize_invoices(self, owner_id: str, flt: InvoiceFilter | None = None,
                           group_by: str = "none") -> list[InvoiceSummaryRow]:
        if group_by not in isql.GROUP_BYS:
            raise ValueError("invalid group_by")
        key = {"none": "'all'", "currency": "COALESCE(i.currency, 'unknown')",
               "customer": "lower(trim(COALESCE(i.customer, 'unknown')))",
               "supplier": "lower(trim(COALESCE(i.supplier, 'unknown')))",
               "month": "COALESCE(substr(i.issue_date, 1, 7), 'unknown')"}[group_by]
        label = (f"MIN(COALESCE(i.{group_by}, 'unknown'))" if group_by in ("customer", "supplier") else key)
        where, params = isql.build_where(owner_id, flt, "?", iso_dates=True)
        sql = (f"SELECT {key} AS grp, {label} AS label, i.currency AS currency, COUNT(*) AS n,"
               " COUNT(*) - COUNT(i.total_minor) AS missing_total,"
               " SUM(CASE WHEN i.needs_review THEN 1 ELSE 0 END) AS review_n,"
               " SUM(i.subtotal_minor) AS sub, SUM(i.vat_minor) AS vat, SUM(i.total_minor) AS tot"
               f" FROM invoices i WHERE {where} GROUP BY grp, i.currency ORDER BY grp, i.currency")
        with self._conn() as c:
            rows = c.execute(sql, params).fetchall()
        return [InvoiceSummaryRow(r["grp"], r["label"], r["currency"], r["n"], r["missing_total"], r["review_n"] or 0,
                                  isql.money_sum(r["sub"]), isql.money_sum(r["vat"]), isql.money_sum(r["tot"])) for r in rows]
