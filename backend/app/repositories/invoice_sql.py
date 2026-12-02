"""SQL helpers shared by the SQLite and Postgres invoice repositories."""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.models import InvoiceFilter

GROUP_BYS = ("none", "currency", "customer", "supplier", "month")
SORTS = {"issue_date": "i.issue_date", "due_date": "i.due_date", "total": "i.total_minor", "customer": "lower(i.customer)", "supplier": "lower(i.supplier)",
         "invoice_number": "lower(i.invoice_number)"}


def to_minor(v: Decimal | None) -> int | None:
    return None if v is None else int((v * 100).to_integral_value(ROUND_HALF_UP))


def from_minor(v: int | None) -> Decimal | None:
    return None if v is None else (Decimal(v) / 100).quantize(Decimal("0.01"))


def money_sum(v) -> Decimal:
    return Decimal(0) if v is None else (Decimal(int(v)) / 100).quantize(Decimal("0.01"))


def _like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_where(owner_id: str, f: InvoiceFilter | None, ph: str, iso_dates: bool) -> tuple[str, list]:
    """WHERE clause using ONLY bound parameters. owner_id is always the first predicate."""
    clauses, params = ["i.owner_id = " + ph], [owner_id]
    if f:
        d = (lambda x: x.isoformat()) if iso_dates else (lambda x: x)
        if f.customer:
            clauses.append(f"lower(i.customer) LIKE {ph} ESCAPE '\\'")
            params.append("%" + _like_escape(f.customer.lower()) + "%")
        if f.supplier:
            clauses.append(f"lower(i.supplier) LIKE {ph} ESCAPE '\\'")
            params.append("%" + _like_escape(f.supplier.lower()) + "%")
        if f.currency:
            clauses.append(f"i.currency = {ph}")
            params.append(f.currency.upper())
        if f.invoice_number:
            clauses.append(f"lower(i.invoice_number) = {ph}")
            params.append(f.invoice_number.lower())
        if f.issue_from:
            clauses.append(f"i.issue_date >= {ph}")
            params.append(d(f.issue_from))
        if f.issue_to:
            clauses.append(f"i.issue_date <= {ph}")
            params.append(d(f.issue_to))
        if f.due_before:
            clauses.append(f"i.due_date < {ph}")
            params.append(d(f.due_before))
        if f.needs_review is not None:
            clauses.append("i.needs_review = " + ("TRUE" if f.needs_review else "FALSE") if not iso_dates
                           else "i.needs_review = " + ("1" if f.needs_review else "0"))
        if f.document_ids is not None:
            if not f.document_ids:
                clauses.append("1 = 0")
            else:
                clauses.append(f"i.document_id IN ({','.join([ph] * len(f.document_ids))})")
                params.extend(f.document_ids)
    return " AND ".join(clauses), params


def parse_date(v) -> date | None:
    if v is None or isinstance(v, date):
        return v
    return date.fromisoformat(v)
