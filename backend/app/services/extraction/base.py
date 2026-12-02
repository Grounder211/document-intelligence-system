from dataclasses import dataclass, field
from typing import Protocol

from app.models import PageRecord


class ExtractionError(Exception):
    """A clear, user-reportable extraction failure. `code` is stable and machine-readable."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class ExtractionResult:
    pages: list[PageRecord]
    metadata: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


class Extractor(Protocol):
    def extract(self, data: bytes) -> ExtractionResult: ...


class OcrEngine(Protocol):
    """OCR seam for scanned PDFs. A Tesseract/cloud implementation plugs in here; none is bundled yet."""

    def ocr_pdf_page(self, pdf_bytes: bytes, page_index: int) -> str: ...


class NullOcrEngine:
    def ocr_pdf_page(self, pdf_bytes: bytes, page_index: int) -> str:
        return ""
