"""Domain types shared across layers."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum


class DocStatus(StrEnum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    EXTRACTED = "extracted"  # text extracted, not yet embedded
    EMBEDDED = "embedded"  # fully processed and searchable
    FAILED = "failed"


class FileKind(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    TXT = "txt"
    CSV = "csv"


@dataclass
class DocumentRecord:
    id: str
    owner_id: str
    filename: str
    kind: FileKind
    mime_type: str
    size_bytes: int
    sha256: str
    storage_key: str
    status: DocStatus = DocStatus.UPLOADED
    detected_type: str | None = None  # invoice | contract | other (heuristic)
    page_count: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    warnings: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True)
class PageRecord:
    page_number: int
    text: str
    method: str  # text_layer | ocr | plain | csv_rows


@dataclass(frozen=True)
class ChunkRecord:
    chunk_index: int
    page_number: int
    text: str
    char_start: int
    char_end: int
    content_hash: str


@dataclass(frozen=True)
class SearchHit:
    document_id: str
    filename: str
    chunk_index: int
    page_number: int
    text: str
    similarity: float  # cosine similarity, higher is closer


@dataclass
class InvoiceRecord:
    document_id: str
    owner_id: str
    invoice_number: str | None = None
    customer: str | None = None
    supplier: str | None = None
    issue_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    subtotal: Decimal | None = None
    vat_rate: Decimal | None = None
    vat_amount: Decimal | None = None
    total_amount: Decimal | None = None
    evidence: dict = field(default_factory=dict)
    confidence: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    arithmetic_ok: bool | None = None
    needs_review: bool = False
    source: str = "auto"  # auto | manual
    extractor_version: str = ""
    filename: str = ""  # joined from documents on reads
    created_at: str = ""
    updated_at: str = ""


@dataclass
class InvoiceFilter:
    customer: str | None = None  # case-insensitive substring
    supplier: str | None = None  # case-insensitive substring
    currency: str | None = None
    invoice_number: str | None = None  # case-insensitive exact
    issue_from: date | None = None
    issue_to: date | None = None
    due_before: date | None = None
    needs_review: bool | None = None
    document_ids: list[str] | None = None


@dataclass
class InvoiceSummaryRow:
    group: str
    label: str
    currency: str | None
    invoice_count: int
    missing_total: int
    needs_review_count: int
    subtotal_sum: Decimal
    vat_sum: Decimal
    total_sum: Decimal
