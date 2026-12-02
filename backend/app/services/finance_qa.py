"""Deterministic answers to financial questions from structured invoice data (SQL), with no LLM and no embeddings.

Why: vector search finds *similar text*, not the right set of invoices, and an LLM cannot be trusted to add up
numbers. So questions about totals, counts, largest/overdue invoices and single-invoice fields are answered by
exact SQL over the extracted fields, and every number is cited back to the source invoice line.
Returns None when the question is not a financial/structured one, so the caller falls back to RAG.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from app.models import InvoiceFilter, InvoiceRecord
from app.repositories.documents import DocumentRepository
from app.services.invoice import CURRENCIES
from app.services.rag import Citation, RagAnswer

MAX_CITED = 10
_INVOICE_WORDS = re.compile(r"\b(invoices?|invoiced|billed|bills?|owe[ds]?|revenue|receivables?|vat|amount due|amounts due|credit notes?)\b")
_PARTY = re.compile(r"\b(suppliers?|vendors?|sellers?|customers?|clients?|buyers?)\b")
_PARTY_ASK = re.compile(r"\b(how many|list|who|which|what|all|each|every|per|by|name|names|show)\b")
_NOT_INVOICE_TOPIC = re.compile(r"\b(contracts?|agreements?|policy|policies|terms|clauses?|report)\b")
_SUFFIXES = {"ltd", "limited", "gmbh", "inc", "llc", "co", "corp", "corporation", "sa", "ag", "plc", "bv", "srl", "the"}
_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]

_FIELD_WORDS = [
    ("supplier", re.compile(r"\b(supplier|vendor|seller|issued by|(?:which|what) (?:company|firm|business)\b.*\b(?:issued|sent|sold)|who (?:issued|sent|sold)|from whom)\b")),
    ("due_date", re.compile(r"\b(due date|when (?:is|was|are|were)\b.*\bdue|deadline|payment due|due on|due by|due)\b")),
    ("issue_date", re.compile(r"\b(issue date|issued|invoice date|date of (?:the )?invoice|when (?:was|were)\b.*\b(?:issued|created|sent))\b")),
    ("customer", re.compile(r"\b(customer|client|who|billed to|bill to|sold to)\b")),
    ("vat_amount", re.compile(r"\b(vat|tax)\b")),
    ("subtotal", re.compile(r"\b(subtotal|sub-total|net amount|before (?:vat|tax)|excluding (?:vat|tax))\b")),
    ("currency", re.compile(r"\b(currency)\b")),
    ("total_amount", re.compile(r"\b(total|amount due|how much|amount|owe[ds]?|price|cost|worth|value)\b")),
]
_LABELS = {"total_amount": "total amount", "due_date": "due date", "issue_date": "issue date", "customer": "customer", "supplier": "supplier",
           "vat_amount": "VAT amount", "subtotal": "subtotal", "currency": "currency"}


def fmt_money(v: Decimal | None, currency: str | None) -> str:
    if v is None:
        return "unknown amount"
    return f"{currency} {v:,.2f}" if currency else f"{v:,.2f} (currency not found)"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _customer_key(name: str) -> str | None:
    toks = [t for t in re.findall(r"[a-z0-9&]+", name.lower()) if t not in _SUFFIXES]
    return toks[0] if toks and len(toks[0]) >= 4 else None


def _match_names(q: str, invoices: list[InvoiceRecord], attr: str) -> list[str]:
    """Distinct stored names (customer or supplier) the question refers to: full name, first two words, or a
    distinctive long first word. Short generic first words (e.g. "very") never match on their own."""
    found: dict[str, str] = {}
    for inv in invoices:
        name = (getattr(inv, attr) or "").strip()
        if not name:
            continue
        toks = [t for t in re.findall(r"[a-z0-9&]+", name.lower()) if t not in _SUFFIXES]
        first2 = " ".join(toks[:2]) if len(toks) >= 2 else None
        key = toks[0] if toks and len(toks[0]) >= (4 if attr == "customer" else 6) else None
        if name.lower() in q or (first2 and re.search(rf"\b{re.escape(first2)}\b", q)) or (key and re.search(rf"\b{re.escape(key)}\b", q)):
            found.setdefault(name.lower(), name)
    return list(found.values())


def _date_window(q: str) -> tuple[date | None, date | None, str | None]:
    m = re.search(r"\bq([1-4])\s*(20\d{2})\b", q)
    if m:
        qn, y = int(m[1]), int(m[2])
        start, end = date(y, 3 * qn - 2, 1), date(y + (qn == 4), (3 * qn) % 12 + 1, 1)
        return start, date.fromordinal(end.toordinal() - 1), f"Q{qn} {y}"
    m = re.search(r"\b(" + "|".join(_MONTHS) + r")\s+(20\d{2})\b", q)
    if m:
        mo, y = _MONTHS.index(m[1]) + 1, int(m[2])
        nxt = date(y + (mo == 12), mo % 12 + 1, 1)
        return date(y, mo, 1), date.fromordinal(nxt.toordinal() - 1), f"{m[1].capitalize()} {y}"
    m = re.search(r"\b(?:in|during|for|of)\s+(20\d{2})\b", q)
    if m:
        y = int(m[1])
        return date(y, 1, 1), date(y, 12, 31), str(y)
    return None, None, None


def _evidence_page(repo: DocumentRepository, owner_id: str, inv: InvoiceRecord, field: str) -> tuple[int, str]:
    line = (inv.evidence.get(field) or "").split(" / ")[0]
    if line and not line.startswith("("):
        for p in repo.get_pages(owner_id, inv.document_id):
            if line in p.text:
                return p.page_number, line
    return 1, line or f"{inv.invoice_number or inv.filename}"


class _Cites:
    def __init__(self, repo: DocumentRepository, owner_id: str):
        self.repo, self.owner_id, self.items, self.ref_of = repo, owner_id, [], {}

    def ref(self, inv: InvoiceRecord, field: str = "total_amount") -> str:
        if inv.document_id in self.ref_of:
            return f"[{self.ref_of[inv.document_id]}]"
        if len(self.items) >= MAX_CITED:
            return ""
        n = len(self.items) + 1
        page, snippet = _evidence_page(self.repo, self.owner_id, inv, field)
        self.items.append(Citation(n, inv.document_id, inv.filename, page, snippet, 1.0))
        self.ref_of[inv.document_id] = n
        return f"[{n}]"

    def refs(self, invs: list[InvoiceRecord], field: str = "total_amount") -> str:
        return "".join(self.ref(i, field) for i in invs)


def answer_structured(repo: DocumentRepository, owner_id: str, question: str, doc_ids: list[str] | None = None,
                      today: date | None = None) -> RagAnswer | None:
    q = " ".join(question.lower().split())
    today = today or date.today()
    base = InvoiceFilter(document_ids=doc_ids)
    all_inv = repo.list_invoices(owner_id, base, sort="issue_date", limit=1000)
    for alias, canon in repo.list_aliases(owner_id).items():  # "cherry cosmetics" -> "xsquare uk limited"
        q = re.sub(rf"(?<![\w-]){re.escape(alias)}(?![\w-])", canon.lower(), q)

    mentioned = [i for i in all_inv if i.invoice_number and re.search(rf"(?<![\w-]){re.escape(i.invoice_number.lower())}(?![\w-])", q)]
    by = "customer"
    customers = _match_names(q, all_inv, "customer")
    if not customers:
        customers, by = _match_names(q, all_inv, "supplier"), "supplier"
    invoicey = bool(_INVOICE_WORDS.search(q)) or bool(mentioned) or bool(customers)  # a known party name is a strong signal
    asks_count = re.search(r"\bhow many\b", q) and invoicey
    asks_overdue = re.search(r"\b(overdue|past due|late|unpaid|outstanding)\b", q) and invoicey
    asks_extreme = re.search(r"\b(largest|biggest|highest|most expensive|smallest|lowest|cheapest|top)\b", q) and invoicey
    asks_avg = re.search(r"\b(average|mean)\b", q) and invoicey
    asks_list = re.search(r"\b(list|show|each|every|all|which)\b", q) and re.search(r"\binvoices\b", q)
    asks_total = re.search(r"\b(total|sum|how much|owe[ds]?|revenue|billed|invoiced|spend|spent)\b", q) and invoicey
    fq = re.sub(r"\b(total )?amounts? due\b", "total amount", q)  # "amount due" means the total, not the due date
    field = next((name for name, pat in _FIELD_WORDS if pat.search(fq)), None) if mentioned else None

    parties = bool(_PARTY.search(q) and _PARTY_ASK.search(q) and not customers and not mentioned
                   and not _NOT_INVOICE_TOPIC.search(q))
    if not (mentioned or asks_count or asks_overdue or asks_extreme or asks_avg or asks_list or asks_total or parties):
        return None
    if not all_inv:
        return RagAnswer("No invoice data has been extracted yet, so I can't calculate that from your documents.",
                         True, "no_structured_data", method="structured_sql")

    cites = _Cites(repo, owner_id)

    # ---- which / how many suppliers or customers, and totals per party (read from the table, not the text) ----
    pm = _PARTY.search(q)
    if pm and _PARTY_ASK.search(q) and not customers and not mentioned and not _NOT_INVOICE_TOPIC.search(q):
        return _parties(repo, owner_id, q, pm[1], all_inv, doc_ids, cites)

    # ---- one specific invoice -------------------------------------------------------------------------
    if mentioned and not (asks_total and not field and len(mentioned) > 1 and False):
        parts = []
        for inv in mentioned[:5]:
            r = cites.ref(inv, field or "total_amount")
            head = f"Invoice {inv.invoice_number}" + (f" ({inv.customer})" if inv.customer and field != "customer" else "")
            if field is None:
                bits = [f"customer {inv.customer or 'not found'}", f"issued {inv.issue_date or 'not found'}",
                        f"due {inv.due_date or 'not found'}", f"total {fmt_money(inv.total_amount, inv.currency)}"]
                parts.append(f"{head}: " + ", ".join(bits) + f" {r}")
            else:
                val = getattr(inv, field)
                shown = ("not found on the invoice" if val is None else fmt_money(val, inv.currency)
                         if field in ("total_amount", "subtotal", "vat_amount") else str(val))
                parts.append(f"{head}: {_LABELS[field]} is {shown} {r}".replace(" is not found on the invoice", " was not found on the invoice"))
        note = _review_note(mentioned)
        return _done("\n".join(parts) + note, cites)

    # ---- filters for aggregate questions ---------------------------------------------------------------
    start, end, window = _date_window(q)
    flt = InvoiceFilter(issue_from=start, issue_to=end, document_ids=doc_ids,
                        due_before=today if asks_overdue else None)
    scope_bits = [b for b in (window,) if b]
    cur = re.search(r"\b(" + "|".join(c.lower() for c in sorted(CURRENCIES)) + r")\b", q)
    if cur:
        flt.currency = cur[1].upper()
        scope_bits.append(flt.currency)

    if len(customers) > 1:  # comparison between customers
        lines = []
        for name in customers[:4]:
            f = InvoiceFilter(**{**flt.__dict__, by: name})
            rows = repo.summarize_invoices(owner_id, f)
            invs = repo.list_invoices(owner_id, f, limit=1000)
            lines.append(_sum_line(f"{name}", rows, invs, cites))
        return _done(f"Totals per {by}" + (f" ({', '.join(scope_bits)})" if scope_bits else "") + ":\n" + "\n".join(lines)
                     + _review_note(all_inv), cites)

    if customers:
        setattr(flt, by, customers[0])
        scope_bits.insert(0, customers[0])
    scope = f" ({', '.join(scope_bits)})" if scope_bits else ""
    invs = repo.list_invoices(owner_id, flt, sort="issue_date", descending=False, limit=1000)
    if not invs:
        return RagAnswer(f"No invoices match that question{scope}.", True, "no_matching_invoices", method="structured_sql")
    rows = repo.summarize_invoices(owner_id, flt)

    if asks_overdue:
        lines = [f"- {i.invoice_number or i.filename} ({i.customer or 'customer not found'}): due {i.due_date}, "
                 f"{fmt_money(i.total_amount, i.currency)} {cites.ref(i)}" for i in invs[:MAX_CITED]]
        more = f"\n…and {len(invs) - MAX_CITED} more." if len(invs) > MAX_CITED else ""
        return _done(f"{_plural(len(invs), 'invoice')} with a due date before {today}{scope}:\n" + "\n".join(lines) + more
                     + "\nNote: payment status is not tracked, so invoices that were already paid are included."
                     + _review_note(invs), cites)

    if asks_extreme:
        smallest = bool(re.search(r"\b(smallest|lowest|cheapest)\b", q))
        lines = []
        for cur in sorted({i.currency for i in invs}, key=lambda c: c or ""):
            cand = [i for i in invs if i.currency == cur and i.total_amount is not None]
            if not cand:
                continue
            pick = (min if smallest else max)(cand, key=lambda i: i.total_amount)
            lines.append(f"{'Smallest' if smallest else 'Largest'} {cur or 'unknown-currency'} invoice{scope}: "
                         f"{pick.invoice_number or pick.filename} ({pick.customer or 'customer not found'}) at "
                         f"{fmt_money(pick.total_amount, pick.currency)} {cites.ref(pick)}")
        if not lines:
            return RagAnswer("None of the matching invoices has a total amount extracted.", True, "no_totals",
                             method="structured_sql")
        return _done("\n".join(lines) + ("\n(Currencies are compared separately.)" if len(lines) > 1 else "")
                     + _review_note(invs), cites)

    if asks_count and not asks_total:
        by_cur = ", ".join(f"{r.invoice_count} {r.currency or 'unknown currency'}" for r in rows)
        return _done(f"{_plural(len(invs), 'invoice')} found{scope} ({by_cur}). {cites.refs(invs)}".strip(), cites)

    if asks_avg:
        lines = []
        for r in rows:
            n = r.invoice_count - r.missing_total
            if n:
                lines.append(f"{r.currency or 'unknown currency'}: {fmt_money((r.total_sum / n).quantize(Decimal('0.01')), r.currency)} "
                             f"average over {_plural(n, 'invoice')}")
        return _done(f"Average invoice total{scope}:\n" + "\n".join(lines) + _review_note(invs), cites)

    if asks_list and not (asks_total and not re.search(r"\b(each|every|list|show)\b", q)):
        lines = [f"- {i.invoice_number or i.filename} ({i.customer or 'customer not found'}, {i.issue_date or 'no date'}): "
                 f"{fmt_money(i.total_amount, i.currency)} {cites.ref(i)}" for i in invs[:MAX_CITED]]
        more = f"\n…and {len(invs) - MAX_CITED} more." if len(invs) > MAX_CITED else ""
        return _done(f"{_plural(len(invs), 'invoice')}{scope}:\n" + "\n".join(lines) + more + _review_note(invs), cites)

    # default aggregate: totals per currency
    return _done(f"Total invoiced{scope}:\n" + _sum_line(None, rows, invs, cites) + _review_note(invs), cites)


def _sum_line(label: str | None, rows, invs: list[InvoiceRecord], cites: _Cites) -> str:
    out = []
    for r in rows:
        mine = [i for i in invs if i.currency == r.currency]
        # integrity check: SQL SUM must equal the Python sum of the very rows we cite; otherwise say so, don't guess
        py = sum((i.total_amount for i in mine if i.total_amount is not None), Decimal(0))
        if py != r.total_sum:
            out.append(f"{r.currency or 'unknown currency'}: calculation could not be verified")
            continue
        pre = f"{label}: " if label else ""
        extra = f" (+{r.missing_total} without a total)" if r.missing_total else ""
        out.append(f"{pre}{fmt_money(r.total_sum, r.currency)} across {_plural(r.invoice_count - r.missing_total, 'invoice')}"
                   f"{extra} {cites.refs(mine)}".rstrip())
    return "\n".join(out) if label is None else "- " + "; ".join(out)


def _review_note(invs: list[InvoiceRecord]) -> str:
    n = sum(i.needs_review for i in invs)
    return f"\nNote: {_plural(n, 'invoice')} flagged for review (extraction uncertain), so figures may need checking." if n else ""


def _done(text: str, cites: _Cites) -> RagAnswer:
    return RagAnswer(text.strip(), False, None, cites.items, None, {}, {}, len(cites.items), method="structured_sql")


def _parties(repo, owner_id: str, q: str, word: str, all_inv: list[InvoiceRecord], doc_ids, cites: _Cites) -> RagAnswer:
    attr = "supplier" if word.startswith(("supplier", "vendor", "seller")) else "customer"
    names: dict[str, list[InvoiceRecord]] = {}
    for i in all_inv:
        v = getattr(i, attr)
        if v:
            names.setdefault(v.strip().casefold(), []).append(i)
    missing = [i for i in all_inv if not getattr(i, attr)]
    if not names:
        return RagAnswer(f"No {attr} was extracted from your invoices.", True, "no_structured_data", method="structured_sql")
    label = lambda k: getattr(names[k][0], attr).strip()  # noqa: E731
    gap = f"\nNote: {_plural(len(missing), 'invoice')} without a {attr} found." if missing else ""
    if re.search(r"\b(total|sum|per|by|each|spend|spent|invoiced|billed)\b", q) and re.search(r"\b(total|sum|spend|spent|invoiced|billed|per|by)\b", q):
        lines = []
        for k in sorted(names):
            rows = repo.summarize_invoices(owner_id, InvoiceFilter(document_ids=doc_ids, **{attr: label(k)}))
            lines.append(_sum_line(label(k), rows, names[k], cites))
        return _done(f"Totals per {attr} (currencies are never added together):\n" + "\n".join(lines)
                     + gap + _review_note(all_inv), cites)
    lines = [f"- {label(k)}: {_plural(len(names[k]), 'invoice')} {cites.refs(names[k])}" for k in sorted(names)]
    return _done(f"{_plural(len(names), attr)} found across your invoices:\n" + "\n".join(lines) + gap
                 + "\nNote: names are as extracted; use aliases to merge brand and legal names.", cites)
