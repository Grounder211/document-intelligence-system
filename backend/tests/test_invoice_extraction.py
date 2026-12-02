from datetime import date
from decimal import Decimal as D

import pytest

from app.services.invoice import extract_invoice, parse_amount

# Layouts are my own approximations of common invoice styles. Passing them shows the rules work on these shapes,
# NOT that real-world invoices will extract at the same rate (see "known limits" in the docs).

SYNTHETIC = """Vali Demo Studio (synthetic)
INVOICE  Invoice No: INV-2026-001
Customer: Northwind Traders Ltd
Issue Date: 2026-01-15
Due Date: 2026-02-14
Currency: EUR
Website design   qty 1 x 2,400.00 = 2,400.00
Hosting (12 mo)   qty 1 x 360.00 = 360.00
Subtotal: 2,760.00
VAT (20%): 552.00
Total Amount Due: 3,312.00 EUR"""

EUROPEAN = """RECHNUNG / INVOICE
Invoice Number: 2026/0457
Invoice Date: 15.01.2026
Payment due: 14.02.2026
Bill To: Müller & Söhne GmbH
Net amount 2.760,00 €
VAT 19% 524,40 €
Gross total 3.284,40 €
VAT No: DE123456789"""

US = """Acme Supplies Inc.
Invoice #1042
Date: 01/15/2026
Terms: Net 30
Due: 02/14/2026
Sold To: Wayne Enterprises
Subtotal $1,200.00
Sales Tax (8.25%) $99.00
Total $1,299.00"""

LABEL_ON_OWN_LINE = """Invoice Number
INV-77
Billed To
Acme Corp
Invoice Date
3 March 2026
Due Date
2 April 2026
Subtotal
GBP 100.00
VAT
20.00
Total Due
GBP 120.00"""

TABLE_ROW = """INVOICE INV-900
Customer: Initech
Issue Date: March 3rd, 2026
Total   2,760.00   552.00   3,312.00
Currency: USD"""

NO_VAT = """Invoice No: B-12
Client: Small Shop
Date: 2026-05-01
Subtotal: 500.00
Total: 500.00
Currency: GBP"""

MISSING_TOTAL = """Invoice No: X-1
Customer: Somebody
Date: 2026-05-01
Thank you for your business."""

MISMATCH = """Invoice No: M-1
Customer: Bad Math Ltd
Subtotal: 100.00
VAT (20%): 20.00
Total Amount Due: 150.00 EUR"""

CREDIT = """Credit Note Invoice No: CN-5
Customer: Refund Co
Subtotal: -100.00
VAT (20%): -20.00
Total: -120.00 EUR"""


def test_synthetic_layout_all_fields():
    f = extract_invoice(SYNTHETIC)
    assert (f.invoice_number, f.customer, f.issue_date, f.due_date) == (
        "INV-2026-001", "Northwind Traders Ltd", date(2026, 1, 15), date(2026, 2, 14))
    assert (f.currency, f.subtotal, f.vat_rate, f.vat_amount, f.total_amount) == ("EUR", D("2760.00"), D(20), D("552.00"), D("3312.00"))
    assert f.arithmetic_ok is True and f.needs_review is False and f.warnings == []
    assert f.evidence["total_amount"] == "Total Amount Due: 3,312.00 EUR"


def test_european_layout_decimal_comma_and_dotted_dates():
    f = extract_invoice(EUROPEAN)
    assert f.invoice_number == "2026/0457" and f.customer == "Müller & Söhne GmbH"
    assert (f.issue_date, f.due_date) == (date(2026, 1, 15), date(2026, 2, 14))
    assert (f.subtotal, f.vat_rate, f.vat_amount, f.total_amount, f.currency) == (D("2760.00"), D(19), D("524.40"), D("3284.40"), "EUR")
    assert f.arithmetic_ok is True  # VAT No line must not be read as the VAT amount


def test_us_layout_month_first_dates_and_dollar_assumption():
    f = extract_invoice(US)
    assert f.invoice_number == "1042" and f.customer == "Wayne Enterprises"
    assert (f.issue_date, f.due_date) == (date(2026, 1, 15), date(2026, 2, 14))
    assert (f.subtotal, f.vat_amount, f.total_amount, f.currency) == (D("1200.00"), D("99.00"), D("1299.00"), "USD")
    assert "currency_assumed_usd_from_dollar_sign" in f.warnings


def test_labels_on_their_own_lines():
    f = extract_invoice(LABEL_ON_OWN_LINE)
    assert (f.invoice_number, f.customer, f.issue_date, f.due_date) == ("INV-77", "Acme Corp", date(2026, 3, 3), date(2026, 4, 2))
    assert (f.subtotal, f.vat_amount, f.total_amount, f.currency) == (D("100.00"), D("20.00"), D("120.00"), "GBP")


def test_table_row_takes_right_most_amount_as_gross_total():
    f = extract_invoice(TABLE_ROW)
    assert f.total_amount == D("3312.00") and f.issue_date == date(2026, 3, 3) and f.invoice_number == "INV-900"


def test_no_vat_invoice():
    f = extract_invoice(NO_VAT)
    assert f.vat_amount is None and f.total_amount == D("500.00") and f.arithmetic_ok is True
    assert "vat_not_found_but_totals_match" in f.warnings and f.needs_review is False


def test_missing_total_is_flagged_not_invented():
    f = extract_invoice(MISSING_TOTAL)
    assert f.total_amount is None and f.currency is None and f.needs_review is True
    assert {"missing_total_amount", "missing_currency"} <= set(f.warnings)


def test_arithmetic_mismatch_needs_review():
    f = extract_invoice(MISMATCH)
    assert f.arithmetic_ok is False and f.needs_review is True and "arithmetic_mismatch" in f.warnings


def test_credit_note_negative_amounts():
    f = extract_invoice(CREDIT)
    assert f.total_amount == D("-120.00") and "negative_total_possible_credit_note" in f.warnings and f.arithmetic_ok is True


def test_ambiguous_date_uses_configured_order_and_flags():
    text = "Invoice No: A-1\nDate: 03/04/2026\nTotal: 10.00 EUR"
    dmy, mdy = extract_invoice(text, "DMY"), extract_invoice(text, "MDY")
    assert dmy.issue_date == date(2026, 4, 3) and mdy.issue_date == date(2026, 3, 4)
    assert "ambiguous_issue_date_format" in dmy.warnings and dmy.needs_review


def test_invalid_date_is_rejected():
    f = extract_invoice("Invoice No: A-1\nDate: 2026-02-31\nTotal: 10.00 EUR")
    assert f.issue_date is None and "invalid_issue_date" in f.warnings


def test_due_before_issue_flagged():
    f = extract_invoice("Invoice No: A-1\nIssue Date: 2026-03-01\nDue Date: 2026-02-01\nTotal: 10.00 EUR")
    assert "due_date_before_issue_date" in f.warnings and f.needs_review


def test_vat_rate_vs_amount_inconsistency_flagged():
    f = extract_invoice("Invoice No: A-1\nSubtotal: 100.00\nVAT (20%): 5.00\nTotal: 105.00 EUR")
    assert "vat_rate_does_not_match_vat_amount" in f.warnings and f.needs_review


def test_multiple_currencies_not_guessed():
    f = extract_invoice("Invoice No: A-1\nTotal: 10.00\nPrices in EUR and USD")
    assert f.currency is None and "multiple_currencies_mentioned" in f.warnings


def test_subtotal_line_never_mistaken_for_total():
    f = extract_invoice("Invoice No: A-1\nSubtotal: 100.00\nCurrency: EUR")
    assert f.total_amount is None and f.subtotal == D("100.00")


def test_garbage_text_yields_nothing_and_does_not_crash():
    f = extract_invoice("lorem ipsum dolor sit amet\n\n\n$$$ ??? 12/13/14")
    assert f.fields_found == 0 and f.needs_review is True
    assert extract_invoice("").fields_found == 0


@pytest.mark.parametrize("raw,expected", [
    ("1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("1 234,56", "1234.56"), ("1'234.56", "1234.56"),
    ("1,234", "1234"), ("1.234", "1234"), ("12,50", "12.50"), ("12.5", "12.5"), ("0,75", "0.75"),
    ("1,234,567.89", "1234567.89"), ("€ 99.00", "99.00"), ("-12.00", "-12.00"), ("(12.00)", "-12.00"), ("$-5.10", "-5.10"),
])
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == D(expected)


def test_parse_amount_rejects_non_numbers():
    assert parse_amount("abc") is None and parse_amount("") is None


# ---- layouts seen on real supplier invoices (anonymised, synthetic values) ---------------------------------
ORDER_STYLE = """Acme Wholesale Ltd
INVOICE
ORDER NO
#AB123
ORDER DATE
09-04-2026
BILL TO
Jane Doe
Example Trading AB
Street 1
ITEM BARCODE QTY UNIT PRICE TOTAL
Foundation Matte 05
Beige 3616306003897 18 £ 2.66 £ 47.88
SUB TOTAL : £ 100.00
SHIPPING : £ 75.00
FULFILLMENT DATE : 14-04-2026
VAT (20%) : £ 0.00
TOTAL : £ 175.00"""

TABLE_HEADER_STYLE = """Shop
Customer info:
Billing Details
Jane Doe
Example Trading AB
Invoice No. 111-222
Date: 21/04/2026
Product Qty Sale price Total Total (inc. tax)
Gloss 006 Hot Chilli X 6
20 £15.00 £300.00 £300.00
Subtotal Discount exc. £300.00
Tax total £0.00
Total £300.00"""


def test_order_style_invoice():
    f = extract_invoice(ORDER_STYLE)
    assert (f.invoice_number, f.customer, f.issue_date) == ("AB123", "Example Trading AB", date(2026, 4, 9))
    assert (f.subtotal, f.shipping, f.total_amount, f.currency) == (D("100.00"), D("75.00"), D("175.00"), "GBP")
    assert f.arithmetic_ok and "order_number_used_as_invoice_number" in f.warnings
    assert "zero_vat_despite_rate_label" in f.warnings and not any(x.startswith("ambiguous") for x in f.warnings)


def test_table_header_is_not_read_as_total_and_customer_info_label_ignored():
    f = extract_invoice(TABLE_HEADER_STYLE)
    assert f.customer == "Example Trading AB" and f.total_amount == D("300.00") and f.subtotal == D("300.00")
    assert "multiple_total_candidates" not in f.warnings and not f.needs_review


def test_supplier_legal_entity_preferred_and_not_the_customer():
    f = extract_invoice("shop.example.com\nInvoice\nShop Brand\nAcme Trading Limited\nUnit 1\nEmail: a@b.com\n"
                        "Customer info:\nBilling Details\nJane\nExample Trading AB\nInvoice No. 5-1\nTotal £10.00")
    assert f.supplier == "Acme Trading Limited" and f.customer == "Example Trading AB"


def test_supplier_first_name_line_fallback_and_label():
    assert extract_invoice(ORDER_STYLE).supplier == "Acme Wholesale Ltd"
    assert extract_invoice("Invoice INV-1\nSupplier: Globex GmbH\nBilled To: Acme Corp\nTotal: 5.00 EUR").supplier == "Globex GmbH"
