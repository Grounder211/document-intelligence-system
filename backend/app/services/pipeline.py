"""Processing pipeline: stored file -> extraction -> chunking -> embeddings.

Logs ids, stages, counts and timings, never document content.
"""
import dataclasses
import hashlib
import logging
import time

from app.config import Settings
from app.models import ChunkRecord, DocStatus, FileKind, InvoiceFilter, InvoiceRecord
from app.repositories.documents import DocumentRepository
from app.services.chunking import chunk_pages
from app.services.classify import classify_document
from app.services.embeddings import EmbeddingProvider
from app.services.extraction.base import ExtractionError, OcrEngine
from app.services.extraction.extractors import get_extractor
from app.services.invoice import EXTRACTOR_VERSION, extract_invoice
from app.services.storage import FileStorage

log = logging.getLogger("docint.pipeline")


def process_document(
    doc_id: str, owner_id: str, *, repo: DocumentRepository, storage: FileStorage, settings: Settings,
    embedder: EmbeddingProvider, ocr: OcrEngine | None = None, request_id: str = "-",
) -> None:
    started = time.perf_counter()
    doc = repo.get(owner_id, doc_id)
    if doc is None:
        log.warning("process_skipped_missing request_id=%s doc_id=%s", request_id, doc_id)
        return
    repo.update_status(doc_id, DocStatus.PROCESSING)
    log.info("stage=extract_start request_id=%s doc_id=%s kind=%s size=%d", request_id, doc_id, doc.kind.value, doc.size_bytes)

    # ---- stage 1: extraction -------------------------------------------------
    try:
        result = get_extractor(doc.kind, settings, ocr).extract(storage.read(doc.storage_key))
        # Postgres text columns reject NUL bytes (some PDF text layers contain them): strip control NULs once, here
        result.pages[:] = [dataclasses.replace(p, text=p.text.replace("\x00", "")) for p in result.pages]
        repo.save_pages(doc_id, result.pages)
        repo.update_status(
            doc_id, DocStatus.EXTRACTED, page_count=len(result.pages), warnings=result.warnings,
            metadata=result.metadata, detected_type=classify_document("\n".join(p.text for p in result.pages)),
            error_code=None, error_message=None,
        )
        log.info("stage=extract_done request_id=%s doc_id=%s pages=%d warnings=%d ms=%.0f", request_id, doc_id,
                 len(result.pages), len(result.warnings), (time.perf_counter() - started) * 1000)
    except ExtractionError as exc:
        repo.update_status(doc_id, DocStatus.FAILED, error_code=exc.code, error_message=exc.message)
        log.warning("stage=extract_failed request_id=%s doc_id=%s code=%s", request_id, doc_id, exc.code)
        return
    except Exception as exc:  # never leave a document stuck in "processing"
        repo.update_status(doc_id, DocStatus.FAILED, error_code="internal_error",
                           error_message="Unexpected error while processing the document.")
        log.exception("stage=extract_crashed request_id=%s doc_id=%s err=%s", request_id, doc_id, type(exc).__name__)
        return

    # ---- stage 1b: structured invoice fields (isolated: a failure here never fails the document) ----------
    if doc.kind is not FileKind.CSV:
        try:
            extract_and_store_invoice(doc_id, owner_id, "\n".join(p.text for p in result.pages), repo=repo,
                                      settings=settings, request_id=request_id)
        except Exception as exc:
            log.exception("stage=invoice_failed request_id=%s doc_id=%s err=%s", request_id, doc_id, type(exc).__name__)

    # ---- stage 2: chunk + embed ----------------------------------------------
    t1 = time.perf_counter()
    try:
        n_chunks, n_embedded = embed_pages(doc_id, owner_id, result.pages, repo=repo, settings=settings, embedder=embedder)
        repo.update_status(doc_id, DocStatus.EMBEDDED)
        log.info("stage=embed_done request_id=%s doc_id=%s model=%s chunks=%d newly_embedded=%d reused=%d ms=%.0f",
                 request_id, doc_id, embedder.name, n_chunks, n_embedded, n_chunks - n_embedded,
                 (time.perf_counter() - t1) * 1000)
    except Exception as exc:
        repo.update_status(doc_id, DocStatus.FAILED, error_code="embedding_failed",
                           error_message="Text was extracted but embedding failed; the document is not searchable.")
        log.exception("stage=embed_failed request_id=%s doc_id=%s err=%s", request_id, doc_id, type(exc).__name__)


def embed_pages(doc_id, owner_id, pages, *, repo: DocumentRepository, settings: Settings,
                embedder: EmbeddingProvider) -> tuple[int, int]:
    """Chunk pages, embed only chunks whose text has not been embedded before (for this owner + model)."""
    chunks = [
        ChunkRecord(c.chunk_index, c.page_number, c.text, c.char_start, c.char_end,
                    hashlib.sha256(c.text.encode()).hexdigest())
        for c in chunk_pages(pages, settings.chunk_size, settings.chunk_overlap)
    ]
    known = repo.find_embeddings(owner_id, embedder.name, list({c.content_hash for c in chunks}))
    todo = list({c.content_hash: c.text for c in chunks if c.content_hash not in known}.items())
    for i in range(0, len(todo), settings.embedding_batch_size):
        batch = todo[i:i + settings.embedding_batch_size]
        for (h, _), vec in zip(batch, embedder.embed_documents([t for _, t in batch])):
            if len(vec) != settings.embedding_dimensions:
                raise ValueError(f"embedding has {len(vec)} dims, expected {settings.embedding_dimensions}")
            known[h] = vec
    repo.save_chunks(doc_id, owner_id, chunks, [known[c.content_hash] for c in chunks], embedder.name)
    return len(chunks), len(todo)


def extract_and_store_invoice(doc_id: str, owner_id: str, text: str, *, repo: DocumentRepository,
                              settings: Settings, request_id: str = "-") -> bool:
    """Run the local rules; persist only if the document really looks like an invoice. Returns True if stored."""
    f = extract_invoice(text, settings.invoice_date_order)
    doc = repo.get(owner_id, doc_id)
    looks_like_invoice = (doc is not None and doc.detected_type == "invoice") or (
        f.invoice_number is not None and f.total_amount is not None)
    if not looks_like_invoice:
        return False
    if f.invoice_number:  # same number already on another document of this owner: likely a duplicate or a correction
        others = [i for i in repo.list_invoices(owner_id, InvoiceFilter(invoice_number=f.invoice_number), limit=5)
                  if i.document_id != doc_id]
        if others:
            f.warnings.append("duplicate_invoice_number")
            f.needs_review = True
    aliases = repo.list_aliases(owner_id)
    for name in ("supplier", "customer"):  # brand/trading names -> canonical legal name
        v = getattr(f, name)
        if v and v.strip().lower() in aliases:
            setattr(f, name, aliases[v.strip().lower()])
    repo.save_invoice(InvoiceRecord(
        document_id=doc_id, owner_id=owner_id, invoice_number=f.invoice_number, customer=f.customer, supplier=f.supplier,
        issue_date=f.issue_date, due_date=f.due_date, currency=f.currency, subtotal=f.subtotal, vat_rate=f.vat_rate,
        vat_amount=f.vat_amount, total_amount=f.total_amount, evidence=f.evidence, confidence=f.confidence,
        warnings=f.warnings, arithmetic_ok=f.arithmetic_ok, needs_review=f.needs_review, extractor_version=EXTRACTOR_VERSION))
    if doc is not None and doc.detected_type != "invoice":
        repo.update_status(doc_id, DocStatus.EXTRACTED, detected_type="invoice")
    log.info("stage=invoice_done request_id=%s doc_id=%s fields=%d needs_review=%s warnings=%s", request_id, doc_id,
             f.fields_found, f.needs_review, f.warnings)
    return True
