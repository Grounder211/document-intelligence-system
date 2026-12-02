"""Generate synthetic (fake) test documents. No real customer data is used anywhere.

Usage: python scripts/make_synthetic_docs.py [output_dir]
"""
import io
import sys
from pathlib import Path

from docx import Document
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

INVOICES = [
    dict(no="INV-2026-001", customer="Northwind Traders Ltd", issued="2026-01-15", due="2026-02-14",
         currency="EUR", items=[("Website design", 1, 2400.00), ("Hosting (12 mo)", 1, 360.00)], vat_rate=0.20),
    dict(no="INV-2026-002", customer="Contoso Retail GmbH", issued="2026-02-03", due="2026-03-05",
         currency="EUR", items=[("Brand identity package", 1, 1800.00), ("Print assets", 3, 150.00)], vat_rate=0.19),
    dict(no="INV-2026-003", customer="Northwind Traders Ltd", issued="2026-03-10", due="2026-04-09",
         currency="USD", items=[("Monthly retainer", 3, 900.00)], vat_rate=0.0),
]


def invoice_pdf(inv: dict) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    y = 800
    def line(text, size=11, dy=18):
        nonlocal y
        c.setFont("Helvetica", size); c.drawString(60, y, text); y -= dy
    line("Vali Demo Studio (synthetic)", 16, 28)
    line(f"INVOICE  Invoice No: {inv['no']}", 13, 24)
    line(f"Customer: {inv['customer']}")
    line(f"Issue Date: {inv['issued']}")
    line(f"Due Date: {inv['due']}")
    line(f"Currency: {inv['currency']}", dy=28)
    subtotal = 0.0
    for desc, qty, price in inv["items"]:
        amt = qty * price; subtotal += amt
        line(f"{desc}   qty {qty} x {price:,.2f} = {amt:,.2f}")
    vat = round(subtotal * inv["vat_rate"], 2)
    y -= 10
    line(f"Subtotal: {subtotal:,.2f}")
    line(f"VAT ({inv['vat_rate']:.0%}): {vat:,.2f}")
    line(f"Total Amount Due: {subtotal + vat:,.2f} {inv['currency']}", 12)
    c.showPage(); c.save()
    return buf.getvalue()


def scanned_like_pdf() -> bytes:
    """A PDF page containing only a drawn rectangle (no text layer), simulating a scan."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.rect(100, 100, 300, 400, fill=1)
    c.showPage(); c.save()
    return buf.getvalue()


def contract_docx() -> bytes:
    d = Document()
    d.core_properties.title = "Synthetic Services Agreement"
    d.add_heading("Services Agreement", 1)
    d.add_paragraph("This Agreement is made between the parties: Vali Demo Studio and Northwind Traders Ltd.")
    d.add_paragraph("Payment terms: invoices are payable within 30 days. Governing law: Ireland.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Term", "12 months"
    t.cell(1, 0).text, t.cell(1, 1).text = "Termination notice", "60 days"
    buf = io.BytesIO(); d.save(buf)
    return buf.getvalue()


CSV = b"invoice_no,customer,total,currency\nINV-2026-001,Northwind Traders Ltd,3312.00,EUR\nINV-2026-002,Contoso Retail GmbH,3033.00,EUR\n"
TXT = b"Meeting notes (synthetic). Agreed payment terms of net 30 days for Northwind Traders.\n"


def all_documents() -> dict[str, bytes]:
    docs = {f"{i['no']}.pdf": invoice_pdf(i) for i in INVOICES}
    docs.update({"scanned.pdf": scanned_like_pdf(), "services_agreement.docx": contract_docx(),
                 "invoices.csv": CSV, "notes.txt": TXT})
    return docs


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "../sample_docs")
    out.mkdir(parents=True, exist_ok=True)
    for name, data in all_documents().items():
        (out / name).write_bytes(data)
        print("wrote", out / name)
