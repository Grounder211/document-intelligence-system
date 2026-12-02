"""Structured invoice endpoints. Totals and comparisons come from SQL over extracted fields, never from vector search."""
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator

from app.api.deps import current_user
from app.models import InvoiceFilter, InvoiceRecord
from app.services.invoice import CURRENCIES, InvoiceFields, revalidate

router = APIRouter(prefix="/api/v1/invoices", tags=["invoices"])

Money = Decimal | None


class InvoiceOut(BaseModel):
    document_id: str
    filename: str
    invoice_number: str | None
    customer: str | None
    supplier: str | None
    issue_date: date | None
    due_date: date | None
    currency: str | None
    subtotal: Money
    vat_rate: Money
    vat_amount: Money
    total_amount: Money
    evidence: dict
    confidence: dict
    warnings: list[str]
    arithmetic_ok: bool | None
    needs_review: bool
    source: str

    @classmethod
    def of(cls, r: InvoiceRecord) -> "InvoiceOut":
        return cls(document_id=r.document_id, filename=r.filename, invoice_number=r.invoice_number, customer=r.customer, supplier=r.supplier,
                   issue_date=r.issue_date, due_date=r.due_date, currency=r.currency, subtotal=r.subtotal,
                   vat_rate=r.vat_rate, vat_amount=r.vat_amount, total_amount=r.total_amount, evidence=r.evidence,
                   confidence=r.confidence, warnings=r.warnings, arithmetic_ok=r.arithmetic_ok,
                   needs_review=r.needs_review, source=r.source)


class SummaryRowOut(BaseModel):
    group: str
    label: str
    currency: str | None
    invoice_count: int
    missing_total: int
    needs_review_count: int
    subtotal_sum: Decimal
    vat_sum: Decimal
    total_sum: Decimal


class InvoiceUpdate(BaseModel):
    """Human correction. Only fields present in the request are changed; null clears a field."""
    invoice_number: str | None = Field(default=None, max_length=40)
    customer: str | None = Field(default=None, max_length=120)
    supplier: str | None = Field(default=None, max_length=120)
    issue_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    subtotal: Decimal | None = Field(default=None, max_digits=14, decimal_places=2)
    vat_rate: Decimal | None = Field(default=None, ge=0, le=100, max_digits=5, decimal_places=2)
    vat_amount: Decimal | None = Field(default=None, max_digits=14, decimal_places=2)
    total_amount: Decimal | None = Field(default=None, max_digits=14, decimal_places=2)

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.upper()
        if v not in CURRENCIES:
            raise ValueError("unsupported currency code")
        return v


def filters(
    customer: str | None = Query(None, max_length=120), supplier: str | None = Query(None, max_length=120), currency: str | None = Query(None, pattern=r"^[A-Za-z]{3}$"),
    invoice_number: str | None = Query(None, max_length=40), issue_from: date | None = None, issue_to: date | None = None,
    due_before: date | None = None, needs_review: bool | None = None,
) -> InvoiceFilter:
    return InvoiceFilter(customer=customer, supplier=supplier, currency=currency, invoice_number=invoice_number, issue_from=issue_from,
                         issue_to=issue_to, due_before=due_before, needs_review=needs_review)


@router.get("", response_model=list[InvoiceOut])
def list_invoices(request: Request, flt: InvoiceFilter = Depends(filters),
                  sort: Literal["issue_date", "due_date", "total", "customer", "supplier", "invoice_number"] = "issue_date",
                  order: Literal["asc", "desc"] = "desc", limit: int = Query(100, ge=1, le=500),
                  owner_id: str = Depends(current_user)):
    rows = request.app.state.repo.list_invoices(owner_id, flt, sort, order == "desc", limit)
    return [InvoiceOut.of(r) for r in rows]


@router.get("/summary", response_model=list[SummaryRowOut])
def summary(request: Request, flt: InvoiceFilter = Depends(filters),
            group_by: Literal["none", "currency", "customer", "supplier", "month"] = "none", owner_id: str = Depends(current_user)):
    """Exact sums per currency (currencies are never added together)."""
    rows = request.app.state.repo.summarize_invoices(owner_id, flt, group_by)
    return [SummaryRowOut(**r.__dict__) for r in rows]


def _shipping(line: str | None):
    from app.services.invoice import _L_SHIPPING, _amount_in
    m = _L_SHIPPING.search(line or "")
    return _amount_in((line or "")[m.end():]) if m else None


def _get_or_404(request: Request, owner_id: str, doc_id: str) -> InvoiceRecord:
    rec = request.app.state.repo.get_invoice(owner_id, doc_id)
    if rec is None:
        raise HTTPException(404, {"code": "not_found", "message": "Invoice not found."})
    return rec


@router.get("/{doc_id}", response_model=InvoiceOut)
def get_invoice(doc_id: str, request: Request, owner_id: str = Depends(current_user)):
    return InvoiceOut.of(_get_or_404(request, owner_id, doc_id))


@router.patch("/{doc_id}", response_model=InvoiceOut)
def correct_invoice(doc_id: str, body: InvoiceUpdate, request: Request, owner_id: str = Depends(current_user)):
    rec = _get_or_404(request, owner_id, doc_id)
    changes = {k: getattr(body, k) for k in body.model_fields_set}
    if not changes:
        raise HTTPException(422, {"code": "no_changes", "message": "No fields to update."})
    names = {"subtotal": "subtotal", "vat_amount": "vat_amount", "total_amount": "total_amount"}
    for k, v in changes.items():
        setattr(rec, names.get(k, k), v)
        rec.evidence[k] = "(manually corrected)"
        rec.confidence[k] = 1.0
    checked = revalidate(InvoiceFields(
        invoice_number=rec.invoice_number, customer=rec.customer, supplier=rec.supplier, issue_date=rec.issue_date, due_date=rec.due_date,
        currency=rec.currency, subtotal=rec.subtotal, vat_rate=rec.vat_rate, vat_amount=rec.vat_amount,
        total_amount=rec.total_amount, shipping=_shipping(rec.evidence.get("shipping"))))
    rec.warnings, rec.arithmetic_ok, rec.needs_review, rec.source = (
        checked.warnings, checked.arithmetic_ok, checked.needs_review, "manual")
    request.app.state.repo.save_invoice(rec)
    return InvoiceOut.of(_get_or_404(request, owner_id, doc_id))
