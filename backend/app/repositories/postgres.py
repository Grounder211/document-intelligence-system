"""Postgres + pgvector implementation of DocumentRepository. Schema lives in /migrations (never created here)."""
from __future__ import annotations

from datetime import datetime

from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from app.models import (ChunkRecord, DocStatus, DocumentRecord, FileKind, InvoiceFilter, InvoiceRecord, InvoiceSummaryRow,
                        PageRecord, SearchHit)
from app.repositories import invoice_sql as isql
from app.repositories.documents import DuplicateDocument

_UPDATABLE = {"detected_type", "page_count", "error_code", "error_message", "warnings", "metadata"}


def _iso(v) -> str:
    return v.isoformat() if isinstance(v, datetime) else str(v)


class PostgresDocumentRepository:
    def __init__(self, url: str, embedding_dimensions: int, min_size: int = 1, max_size: int = 10):
        self.pool = ConnectionPool(url, min_size=min_size, max_size=max_size, kwargs={"row_factory": dict_row},
                                   configure=register_vector, open=True)
        self.pool.wait(timeout=15)
        self._verify_schema(embedding_dimensions)

    def close(self) -> None:
        self.pool.close()

    def _verify_schema(self, dims: int) -> None:
        """Fail at startup (not at first upload) if the DB isn't migrated or the vector size disagrees with config."""
        with self.pool.connection() as c:
            row = c.execute(
                "SELECT atttypmod AS dim FROM pg_attribute WHERE attrelid = to_regclass('chunks') "
                "AND attname = 'embedding'").fetchone()
        if row is None:
            raise RuntimeError("database is not migrated: run `python scripts/migrate.py`")
        if row["dim"] != dims:
            raise RuntimeError(f"chunks.embedding is vector({row['dim']}) but config expects {dims} dimensions")

    @staticmethod
    def _doc(r: dict) -> DocumentRecord:
        return DocumentRecord(
            id=r["id"], owner_id=r["owner_id"], filename=r["filename"], kind=FileKind(r["kind"]),
            mime_type=r["mime_type"], size_bytes=r["size_bytes"], sha256=r["sha256"], storage_key=r["storage_key"],
            status=DocStatus(r["status"]), detected_type=r["detected_type"], page_count=r["page_count"],
            error_code=r["error_code"], error_message=r["error_message"], warnings=r["warnings"],
            metadata=r["metadata"], created_at=_iso(r["created_at"]), updated_at=_iso(r["updated_at"]),
        )

    # ---- documents -------------------------------------------------------------

    def create(self, doc: DocumentRecord) -> DocumentRecord:
        with self.pool.connection() as c:
            row = c.execute(
                "INSERT INTO documents (id, owner_id, filename, kind, mime_type, size_bytes, sha256, storage_key,"
                " status, warnings, metadata) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                " ON CONFLICT (owner_id, sha256) DO NOTHING RETURNING created_at, updated_at",
                (doc.id, doc.owner_id, doc.filename, doc.kind.value, doc.mime_type, doc.size_bytes, doc.sha256,
                 doc.storage_key, doc.status.value, Jsonb(doc.warnings), Jsonb(doc.metadata))).fetchone()
        if row is None:
            raise DuplicateDocument(doc.sha256)
        doc.created_at, doc.updated_at = _iso(row["created_at"]), _iso(row["updated_at"])
        return doc

    def get(self, owner_id: str, doc_id: str) -> DocumentRecord | None:
        with self.pool.connection() as c:
            r = c.execute("SELECT * FROM documents WHERE id=%s AND owner_id=%s", (doc_id, owner_id)).fetchone()
        return self._doc(r) if r else None

    def find_by_hash(self, owner_id: str, sha256: str) -> DocumentRecord | None:
        with self.pool.connection() as c:
            r = c.execute("SELECT * FROM documents WHERE owner_id=%s AND sha256=%s", (owner_id, sha256)).fetchone()
        return self._doc(r) if r else None

    def list(self, owner_id: str) -> list[DocumentRecord]:
        with self.pool.connection() as c:
            rows = c.execute("SELECT * FROM documents WHERE owner_id=%s ORDER BY created_at DESC", (owner_id,)).fetchall()
        return [self._doc(r) for r in rows]

    def update_status(self, doc_id: str, status: DocStatus, **fields) -> None:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"cannot update fields: {sorted(unknown)}")
        sets, params = ["status=%s", "updated_at=now()"], [status.value]
        for k, v in fields.items():
            sets.append(f"{k}=%s")
            params.append(Jsonb(v) if k in ("warnings", "metadata") else v)
        params.append(doc_id)
        with self.pool.connection() as c:
            c.execute(f"UPDATE documents SET {', '.join(sets)} WHERE id=%s", params)

    def delete(self, owner_id: str, doc_id: str) -> DocumentRecord | None:
        with self.pool.connection() as c:
            r = c.execute("DELETE FROM documents WHERE id=%s AND owner_id=%s RETURNING *", (doc_id, owner_id)).fetchone()
        return self._doc(r) if r else None  # pages and chunks go with it via ON DELETE CASCADE

    # ---- pages -----------------------------------------------------------------

    def save_pages(self, doc_id: str, pages: list[PageRecord]) -> None:
        with self.pool.connection() as c, c.transaction():
            c.execute("DELETE FROM document_pages WHERE document_id=%s", (doc_id,))
            with c.cursor() as cur:
                cur.executemany("INSERT INTO document_pages (document_id, page_number, text, method) VALUES (%s,%s,%s,%s)",
                                [(doc_id, p.page_number, p.text, p.method) for p in pages])

    def get_pages(self, owner_id: str, doc_id: str) -> list[PageRecord]:
        with self.pool.connection() as c:
            rows = c.execute(
                "SELECT p.page_number, p.text, p.method FROM document_pages p JOIN documents d ON d.id=p.document_id"
                " WHERE p.document_id=%s AND d.owner_id=%s ORDER BY p.page_number", (doc_id, owner_id)).fetchall()
        return [PageRecord(r["page_number"], r["text"], r["method"]) for r in rows]

    # ---- chunks & vectors ------------------------------------------------------

    def save_chunks(self, doc_id: str, owner_id: str, chunks: list[ChunkRecord],
                    vectors: list[list[float]], model: str) -> None:
        if len(chunks) != len(vectors):
            raise ValueError("chunks and vectors length mismatch")
        with self.pool.connection() as c, c.transaction():
            c.execute("DELETE FROM chunks WHERE document_id=%s", (doc_id,))
            with c.cursor() as cur:
                cur.executemany(
                    "INSERT INTO chunks (document_id, owner_id, chunk_index, page_number, text, char_start, char_end,"
                    " content_hash, embedding, embedding_model) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    [(doc_id, owner_id, k.chunk_index, k.page_number, k.text, k.char_start, k.char_end,
                      k.content_hash, Vector(v), model) for k, v in zip(chunks, vectors)])

    def find_embeddings(self, owner_id: str, model: str, hashes: list[str]) -> dict[str, list[float]]:
        if not hashes:
            return {}
        with self.pool.connection() as c:
            rows = c.execute(
                "SELECT DISTINCT ON (content_hash) content_hash, embedding FROM chunks"
                " WHERE owner_id=%s AND embedding_model=%s AND content_hash = ANY(%s)", (owner_id, model, hashes)).fetchall()
        return {r["content_hash"]: r["embedding"].to_list() for r in rows}

    def get_chunks(self, owner_id: str, doc_id: str) -> list[tuple[ChunkRecord, list[float]]]:
        with self.pool.connection() as c:
            rows = c.execute("SELECT * FROM chunks WHERE document_id=%s AND owner_id=%s ORDER BY chunk_index",
                             (doc_id, owner_id)).fetchall()
        return [(ChunkRecord(r["chunk_index"], r["page_number"], r["text"], r["char_start"], r["char_end"],
                             r["content_hash"]), r["embedding"].to_list()) for r in rows]

    def search_chunks(self, owner_id: str, query: list[float], k: int = 5, doc_ids: list[str] | None = None,
                      min_score: float = 0.0) -> list[SearchHit]:
        with self.pool.connection() as c:
            rows = c.execute("SELECT * FROM match_chunks(%s::text, %s::vector, %s::int, %s::text[], %s::real)",
                             (owner_id, Vector(query), k, doc_ids, min_score)).fetchall()
        return [SearchHit(r["document_id"], r["filename"], r["chunk_index"], r["page_number"], r["text"],
                          float(r["similarity"])) for r in rows]

    # ---- invoices ------------------------------------------------------------------------------

    def save_invoice(self, rec: InvoiceRecord) -> None:
        with self.pool.connection() as c:
            c.execute(
                "INSERT INTO invoices (document_id, owner_id, invoice_number, customer, supplier, issue_date, due_date, currency,"
                " subtotal_minor, vat_rate, vat_minor, total_minor, evidence, confidence, warnings, arithmetic_ok,"
                " needs_review, source, extractor_version) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                " ON CONFLICT (document_id) DO UPDATE SET invoice_number=EXCLUDED.invoice_number,"
                " customer=EXCLUDED.customer, supplier=EXCLUDED.supplier, issue_date=EXCLUDED.issue_date, due_date=EXCLUDED.due_date,"
                " currency=EXCLUDED.currency, subtotal_minor=EXCLUDED.subtotal_minor, vat_rate=EXCLUDED.vat_rate,"
                " vat_minor=EXCLUDED.vat_minor, total_minor=EXCLUDED.total_minor, evidence=EXCLUDED.evidence,"
                " confidence=EXCLUDED.confidence, warnings=EXCLUDED.warnings, arithmetic_ok=EXCLUDED.arithmetic_ok,"
                " needs_review=EXCLUDED.needs_review, source=EXCLUDED.source,"
                " extractor_version=EXCLUDED.extractor_version, updated_at=now()",
                (rec.document_id, rec.owner_id, rec.invoice_number, rec.customer, rec.supplier, rec.issue_date, rec.due_date,
                 rec.currency, isql.to_minor(rec.subtotal), rec.vat_rate, isql.to_minor(rec.vat_amount),
                 isql.to_minor(rec.total_amount), Jsonb(rec.evidence), Jsonb(rec.confidence), Jsonb(rec.warnings),
                 rec.arithmetic_ok, rec.needs_review, rec.source, rec.extractor_version))

    def list_aliases(self, owner_id: str) -> dict[str, str]:
        with self.pool.connection() as c:
            return {r["alias"]: r["canonical"] for r in c.execute(
                "SELECT alias, canonical FROM party_aliases WHERE owner_id=%s ORDER BY alias", (owner_id,)).fetchall()}

    def set_alias(self, owner_id: str, alias: str, canonical: str) -> int:
        alias, n = alias.strip().lower(), 0
        with self.pool.connection() as c:
            c.execute("INSERT INTO party_aliases (owner_id, alias, canonical) VALUES (%s,%s,%s) "
                      "ON CONFLICT (owner_id, alias) DO UPDATE SET canonical=EXCLUDED.canonical", (owner_id, alias, canonical))
            for col in ("supplier", "customer"):
                n += c.execute(f"UPDATE invoices SET {col}=%s WHERE owner_id=%s AND lower(trim({col}))=%s AND {col}<>%s",
                               (canonical, owner_id, alias, canonical)).rowcount
        return n

    def delete_alias(self, owner_id: str, alias: str) -> bool:
        with self.pool.connection() as c:
            return c.execute("DELETE FROM party_aliases WHERE owner_id=%s AND alias=%s",
                             (owner_id, alias.strip().lower())).rowcount > 0

    @staticmethod
    def _inv(r: dict) -> InvoiceRecord:
        return InvoiceRecord(
            document_id=r["document_id"], owner_id=r["owner_id"], invoice_number=r["invoice_number"],
            customer=r["customer"], supplier=r["supplier"], issue_date=r["issue_date"], due_date=r["due_date"], currency=r["currency"],
            subtotal=isql.from_minor(r["subtotal_minor"]), vat_rate=r["vat_rate"], vat_amount=isql.from_minor(r["vat_minor"]),
            total_amount=isql.from_minor(r["total_minor"]), evidence=r["evidence"], confidence=r["confidence"],
            warnings=r["warnings"], arithmetic_ok=r["arithmetic_ok"], needs_review=r["needs_review"], source=r["source"],
            extractor_version=r["extractor_version"], filename=r["filename"], created_at=_iso(r["created_at"]),
            updated_at=_iso(r["updated_at"]))

    def get_invoice(self, owner_id: str, doc_id: str) -> InvoiceRecord | None:
        with self.pool.connection() as c:
            r = c.execute("SELECT i.*, d.filename FROM invoices i JOIN documents d ON d.id = i.document_id"
                          " WHERE i.owner_id = %s AND i.document_id = %s", (owner_id, doc_id)).fetchone()
        return self._inv(r) if r else None

    def list_invoices(self, owner_id: str, flt: InvoiceFilter | None = None, sort: str = "issue_date",
                      descending: bool = True, limit: int = 100) -> list[InvoiceRecord]:
        where, params = isql.build_where(owner_id, flt, "%s", iso_dates=False)
        order = isql.SORTS.get(sort, isql.SORTS["issue_date"])
        sql = (f"SELECT i.*, d.filename FROM invoices i JOIN documents d ON d.id = i.document_id WHERE {where}"
               f" ORDER BY {order} {'DESC' if descending else 'ASC'} NULLS LAST, i.document_id LIMIT %s")
        with self.pool.connection() as c:
            rows = c.execute(sql, [*params, max(1, min(limit, 1000))]).fetchall()
        return [self._inv(r) for r in rows]

    def summarize_invoices(self, owner_id: str, flt: InvoiceFilter | None = None,
                           group_by: str = "none") -> list[InvoiceSummaryRow]:
        if group_by not in isql.GROUP_BYS:
            raise ValueError("invalid group_by")
        key = {"none": "'all'", "currency": "COALESCE(i.currency, 'unknown')",
               "customer": "lower(trim(COALESCE(i.customer, 'unknown')))",
               "supplier": "lower(trim(COALESCE(i.supplier, 'unknown')))",
               "month": "COALESCE(to_char(i.issue_date, 'YYYY-MM'), 'unknown')"}[group_by]
        label = (f"MIN(COALESCE(i.{group_by}, 'unknown'))" if group_by in ("customer", "supplier") else key)
        where, params = isql.build_where(owner_id, flt, "%s", iso_dates=False)
        sql = (f"SELECT {key} AS grp, {label} AS label, i.currency AS currency, COUNT(*) AS n,"
               " COUNT(*) - COUNT(i.total_minor) AS missing_total,"
               " SUM(CASE WHEN i.needs_review THEN 1 ELSE 0 END) AS review_n,"
               " SUM(i.subtotal_minor) AS sub, SUM(i.vat_minor) AS vat, SUM(i.total_minor) AS tot"
               f" FROM invoices i WHERE {where} GROUP BY grp, i.currency ORDER BY grp, i.currency")
        with self.pool.connection() as c:
            rows = c.execute(sql, params).fetchall()
        return [InvoiceSummaryRow(r["grp"], r["label"], r["currency"], r["n"], r["missing_total"], int(r["review_n"] or 0),
                                  isql.money_sum(r["sub"]), isql.money_sum(r["vat"]), isql.money_sum(r["tot"])) for r in rows]
