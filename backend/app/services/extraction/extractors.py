"""Format-specific extractors. Each returns per-page text plus metadata, or raises ExtractionError."""
import csv
import io

from docx import Document as DocxDocument
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.config import Settings
from app.models import FileKind, PageRecord
from app.services.extraction.base import ExtractionError, ExtractionResult, Extractor, NullOcrEngine, OcrEngine
from app.services.validation import decode_text


class PdfExtractor:
    def __init__(self, settings: Settings, ocr: OcrEngine | None = None):
        self.settings = settings
        self.ocr = ocr or NullOcrEngine()

    def extract(self, data: bytes) -> ExtractionResult:
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted and not reader.decrypt(""):
                raise ExtractionError("encrypted_pdf", "The PDF is password-protected.")
            n = len(reader.pages)
        except ExtractionError:
            raise
        except (PdfReadError, ValueError, KeyError, OSError) as exc:
            raise ExtractionError("corrupt_pdf", f"The PDF could not be parsed: {type(exc).__name__}.") from exc
        if n > self.settings.max_pdf_pages:
            raise ExtractionError("too_many_pages", f"PDF has {n} pages; the limit is {self.settings.max_pdf_pages}.")

        pages: list[PageRecord] = []
        no_text: list[int] = []
        for i, page in enumerate(reader.pages):
            try:
                text = (page.extract_text() or "").strip()
            except Exception:  # pypdf can raise many types on malformed pages
                text = ""
            method = "text_layer"
            if len(text) < self.settings.min_chars_per_pdf_page and self.settings.ocr_enabled:
                ocr_text = self.ocr.ocr_pdf_page(data, i).strip()
                if ocr_text:
                    text, method = ocr_text, "ocr"
            if len(text) < self.settings.min_chars_per_pdf_page:
                no_text.append(i + 1)
            pages.append(PageRecord(i + 1, text, method))

        warnings: list[str] = []
        if len(no_text) == n:
            hint = "OCR is disabled" if not self.settings.ocr_enabled else "OCR found no text"
            raise ExtractionError("ocr_required", f"No extractable text (likely a scanned PDF); {hint}.")
        if no_text:
            warnings.append(f"Pages with little or no text (possibly scanned): {no_text}")

        meta = reader.metadata
        metadata = {"paginated": True, "pdf_title": getattr(meta, "title", None), "pdf_author": getattr(meta, "author", None)}
        return ExtractionResult(pages, {k: v for k, v in metadata.items() if v is not None}, warnings)


class DocxExtractor:
    def extract(self, data: bytes) -> ExtractionResult:
        try:
            doc = DocxDocument(io.BytesIO(data))
        except Exception as exc:
            raise ExtractionError("corrupt_docx", f"The DOCX could not be parsed: {type(exc).__name__}.") from exc
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
        text = "\n".join(parts).strip()
        if not text:
            raise ExtractionError("empty_document", "The DOCX contains no text.")
        props = doc.core_properties
        metadata = {"paginated": False, "docx_title": props.title or None, "docx_author": props.author or None}
        # DOCX has no fixed pagination, so the whole document is logical page 1.
        return ExtractionResult([PageRecord(1, text, "plain")], {k: v for k, v in metadata.items() if v is not None})


class TextExtractor:
    def extract(self, data: bytes) -> ExtractionResult:
        text = decode_text(data).strip()
        if not text:
            raise ExtractionError("empty_document", "The text file contains no content.")
        return ExtractionResult([PageRecord(1, text, "plain")], {"paginated": False})


class CsvExtractor:
    """Renders each row as 'col=value; col=value' so rows stay self-describing once chunked."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def extract(self, data: bytes) -> ExtractionResult:
        text = decode_text(data)
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(io.StringIO(text), dialect)
        try:
            header = next(reader)
        except StopIteration:
            raise ExtractionError("empty_document", "The CSV contains no rows.")
        header = [h.strip() or f"col{i + 1}" for i, h in enumerate(header)]

        lines: list[str] = []
        warnings: list[str] = []
        for n, row in enumerate(reader, start=1):
            if n > self.settings.max_csv_rows:
                warnings.append(f"Truncated at {self.settings.max_csv_rows} rows.")
                break
            if not any(c.strip() for c in row):
                continue
            lines.append("; ".join(f"{h}={v.strip()}" for h, v in zip(header, row)))
        if not lines:
            raise ExtractionError("empty_document", "The CSV has a header but no data rows.")

        step = self.settings.csv_rows_per_page
        pages = [PageRecord(i // step + 1, "\n".join(lines[i:i + step]), "csv_rows") for i in range(0, len(lines), step)]
        return ExtractionResult(pages, {"paginated": False, "columns": header, "row_count": len(lines)}, warnings)


def get_extractor(kind: FileKind, settings: Settings, ocr: OcrEngine | None = None) -> Extractor:
    return {
        FileKind.PDF: lambda: PdfExtractor(settings, ocr),
        FileKind.DOCX: DocxExtractor,
        FileKind.TXT: TextExtractor,
        FileKind.CSV: lambda: CsvExtractor(settings),
    }[kind]()
