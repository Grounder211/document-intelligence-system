import pytest

from app.config import Settings
from app.models import FileKind
from app.services.classify import classify_document
from app.services.extraction.base import ExtractionError
from app.services.extraction.extractors import get_extractor


@pytest.fixture
def s(tmp_path):
    return Settings(data_dir=tmp_path)


def test_pdf_invoice_text_and_page_number(docs, s):
    res = get_extractor(FileKind.PDF, s).extract(docs["INV-2026-001.pdf"])
    assert len(res.pages) == 1 and res.pages[0].page_number == 1
    text = res.pages[0].text
    assert "INV-2026-001" in text and "Northwind Traders Ltd" in text and "3,312.00" in text
    assert res.metadata["paginated"] is True


def test_scanned_pdf_reports_ocr_required(docs, s):
    with pytest.raises(ExtractionError) as e:
        get_extractor(FileKind.PDF, s).extract(docs["scanned.pdf"])
    assert e.value.code == "ocr_required"


def test_ocr_engine_is_used_when_enabled(docs, tmp_path):
    class FakeOcr:
        def ocr_pdf_page(self, pdf_bytes, i):
            return "Recovered by OCR: invoice total 100.00"
    s = Settings(data_dir=tmp_path, ocr_enabled=True)
    res = get_extractor(FileKind.PDF, s, FakeOcr()).extract(docs["scanned.pdf"])
    assert res.pages[0].method == "ocr" and "Recovered by OCR" in res.pages[0].text


def test_corrupt_pdf(s):
    with pytest.raises(ExtractionError) as e:
        get_extractor(FileKind.PDF, s).extract(b"%PDF-1.4 this is not really a pdf")
    assert e.value.code == "corrupt_pdf"


def test_docx_paragraphs_and_tables(docs, s):
    res = get_extractor(FileKind.DOCX, s).extract(docs["services_agreement.docx"])
    t = res.pages[0].text
    assert "Governing law: Ireland" in t and "Termination notice | 60 days" in t
    assert res.metadata["docx_title"] == "Synthetic Services Agreement"


def test_txt(docs, s):
    assert "net 30" in get_extractor(FileKind.TXT, s).extract(docs["notes.txt"]).pages[0].text


def test_csv_rows_are_self_describing(docs, s):
    res = get_extractor(FileKind.CSV, s).extract(docs["invoices.csv"])
    assert res.metadata["row_count"] == 2
    assert "invoice_no=INV-2026-002; customer=Contoso Retail GmbH; total=3033.00; currency=EUR" in res.pages[0].text


def test_csv_pagination(tmp_path):
    s = Settings(data_dir=tmp_path, csv_rows_per_page=2)
    data = b"a,b\n" + b"".join(f"{i},x\n".encode() for i in range(5))
    assert [p.page_number for p in get_extractor(FileKind.CSV, s).extract(data).pages] == [1, 2, 3]


def test_empty_text_rejected(s):
    with pytest.raises(ExtractionError):
        get_extractor(FileKind.TXT, s).extract(b"   \n ")


def test_classification(docs, s):
    inv = get_extractor(FileKind.PDF, s).extract(docs["INV-2026-001.pdf"]).pages[0].text
    con = get_extractor(FileKind.DOCX, s).extract(docs["services_agreement.docx"]).pages[0].text
    assert classify_document(inv) == "invoice"
    assert classify_document(con) == "contract"
    assert classify_document("hello world") == "other"
