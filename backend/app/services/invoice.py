"""Local, rule-based invoice field extraction (no LLM, no network).

Design principles:
- Only extract what is explicitly labelled. A missing field stays None; we never guess or invent values.
- Keep the evidence line for every field so a human (and the UI) can verify it against the source text.
- Validate arithmetic (subtotal + VAT = total). Anything doubtful sets needs_review instead of passing silently.
- Money is Decimal, never float.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

EXTRACTOR_VERSION = "regex-v3"

CURRENCIES = {"EUR", "USD", "GBP", "CHF", "CAD", "AUD", "NZD", "JPY", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF",
              "INR", "CNY", "SGD", "HKD", "ZAR", "BRL", "MXN", "AED", "TRY"}
_SYMBOLS = {"€": "EUR", "£": "GBP", "$": "USD", "¥": "JPY"}

_AMOUNT = re.compile(r"[-−(]?\s*[€$£¥]?\s*-?(?:\d{1,3}(?:[.,'’\u00a0 ]\d{3})+|\d+)(?:[.,]\d{1,2})?(?!\d)\)?")
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_DATE_PATTERNS = [
    ("iso", re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")),
    ("num", re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})\b")),
    ("dmy_text", re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MON},?\s+(\d{{4}})\b", re.I)),
    ("mdy_text", re.compile(rf"\b{_MON}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I)),
]

# ---- label patterns ------------------------------------------------------------------------------------------
_L_NUMBER = re.compile(r"\binvoice\s*(?:no\.?|number|num\.?|nr\.?|#|id|ref(?:erence)?)\s*[:#.\-]?\s*", re.I)
_L_NUMBER_ALT = re.compile(r"\binvoice\s*[:#]\s*", re.I)
_L_NUMBER_BARE = re.compile(r"\binvoice\s+", re.I)  # "INVOICE INV-900": weakest form
_L_NUMBER_ORDER = re.compile(r"\border\s*(?:no\.?|number|nr\.?|#|id)\s*[:#.\-]?\s*", re.I)  # fallback: order number
_L_CUSTOMER = re.compile(r"\b(?:bill(?:ed)?\s*to|billing\s*(?:details|address)|invoice\s*to|sold\s*to|customer(?:\s*name)?(?!\s*info)|client(?:\s*name)?|buyer)\s*[:\-]?\s*", re.I)
_COMPANY = re.compile(r"\b(?:AB|Ltd\.?|Limited|GmbH|Inc\.?|LLC|S\.?A\.?|B\.?V\.?|Oy|ApS|A/S|AS|AG|PLC|SRL|S\.?L\.?|Corp\.?|Co\.?)$", re.I)
_L_SUPPLIER = re.compile(r"\b(?:supplier|vendor|seller|sold\s*by|issued\s*by|remit(?:tance)?\s*to|from)\s*[:\-]\s*", re.I)
_SUPPLIER_CUTOFF = re.compile(r"^\W*(?:invoice\s*(?:no|number|#|date)|order\s*(?:no|number|date)|bill(?:ed|ing)?\s*(?:to|details|address)|ship(?:ping|ped)?\s*(?:to|details)|sold\s*to|customer|client|date\b)", re.I)
_NOT_A_NAME = re.compile(r"@|https?:|www\.|\.(?:com|co\.uk|net|org|eu|se|de|io)\b|\b(?:tel|phone|vat|eori|reg|company\s*reg|fax|email|e-mail)\b|^\W*invoice\W*$|\d{5,}", re.I)
_L_SHIPPING = re.compile(r"^\W*(?:shipping|delivery|freight|postage|carriage)(?:\s*(?:cost|charges?|fee))?\s*[:\-]\s*", re.I)
_AMOUNT_ONLY = re.compile(r"^[\s€$£¥]*(?:[A-Z]{3}\s*)?[\d.,'’ ]*\d(?:\s*[A-Z]{3})?\s*$")
_L_ISSUE = re.compile(r"(?:\b(?:issue|invoice|order)\s*date|\bdate\s*of\s*issue|\bissued(?:\s*on)?|^\W*date)\s*[:\-]?\s*", re.I)
_L_DUE = re.compile(r"\b(?:due\s*date|payment\s*due(?:\s*date)?|date\s*due|due\s*on|pay(?:ment)?\s*by|due)\s*[:\-]?\s*", re.I)
_L_CURRENCY = re.compile(r"\bcurrency\s*[:\-]?\s*", re.I)
_L_SUBTOTAL = re.compile(r"\b(?:sub[\s-]?total|net\s*(?:amount|total)|total\s*(?:excl\w*\.?\s*(?:vat|tax)|before\s*(?:vat|tax)|net)|amount\s*excl\w*\.?\s*(?:vat|tax))\b\s*[:\-]?", re.I)
_L_VAT = re.compile(r"\b(?:vat|gst|sales\s*tax|tax)\b(?:\s*(?:@|at)?\s*\(?\s*(\d{1,2}(?:[.,]\d{1,2})?)\s*%\s*\)?)?\s*[:\-]?", re.I)
_VAT_ID_LINE = re.compile(r"\b(?:vat|tax|gst)\s*(?:no\b|number|id\b|reg|registration|nr\b|#)", re.I)
# Strongest first. `\btotal\b` alone is the weakest tier.
_TOTAL_TIERS = [
    re.compile(r"\b(?:total\s*amount\s*due|total\s*due|amount\s*due|balance\s*due|amount\s*payable|total\s*payable|grand\s*total|invoice\s*total)\b\s*[:\-]?", re.I),
    re.compile(r"\b(?:gross\s*total|total\s*(?:incl\w*\.?\s*(?:vat|tax)|amount))\b\s*[:\-]?", re.I),
    re.compile(r"(?<![\w-])total\b\s*[:\-]?", re.I),
]
_SKIP_FOR_TOTAL = re.compile(r"^\W*(?:sub[\s-]?total|net\b|(?:tax|vat|discount|shipping|delivery)\s*total)", re.I)


# ---- result type -------------------------------------------------------------------------------------------
@dataclass
class InvoiceFields:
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
    shipping: Decimal | None = None  # used only to validate arithmetic (not stored as a column)
    evidence: dict[str, str] = field(default_factory=dict)  # field -> source line
    confidence: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    arithmetic_ok: bool | None = None
    needs_review: bool = False

    @property
    def fields_found(self) -> int:
        vals = (self.invoice_number, self.customer, self.issue_date, self.due_date, self.currency,
                self.subtotal, self.vat_amount, self.total_amount)
        return sum(v is not None for v in vals)


# ---- parsing helpers ---------------------------------------------------------------------------------------
def parse_amount(raw: str) -> Decimal | None:
    """Parse '1,234.56', '1.234,56', '1 234,56', "1'234.56", '(12.00)', '-12.00' into a Decimal."""
    s = raw.strip()
    neg = bool(re.match(r"^[\s€$£¥]*[-−]", s)) or (s.startswith("(") and s.endswith(")"))
    s = re.sub(r"[^\d.,'’  ]", "", s).replace(" ", " ").strip()
    s = s.replace(" ", "").replace("'", "").replace("’", "")
    if not s or not re.search(r"\d", s):
        return None
    if "," in s and "." in s:  # the last separator is the decimal one
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        thou = "." if dec == "," else ","
        s = s.replace(thou, "").replace(dec, ".")
    elif "," in s or "." in s:
        sep = "," if "," in s else "."
        parts = s.split(sep)
        if len(parts) > 2:  # 1,234,567 -> thousands separators only
            s = "".join(parts)
        elif len(parts[1]) == 3 and len(parts[0]) <= 3 and parts[0] != "0":  # 1,234 -> thousands
            s = "".join(parts)
        else:
            s = parts[0] + "." + parts[1]
    try:
        v = Decimal(s)
    except InvalidOperation:
        return None
    return -v if neg else v


def _parse_date(text: str, order: str, warnings: list[str], label: str) -> date | None:
    confirmed, order = order.endswith("!"), order.rstrip("!")
    best: tuple[int, date, bool] | None = None
    for kind, pat in _DATE_PATTERNS:
        m = pat.search(text)
        if not m or (best and m.start() >= best[0]):
            continue
        try:
            if kind == "iso":
                d, ambiguous = date(int(m[1]), int(m[2]), int(m[3])), False
            elif kind == "num":
                a, b, y = int(m[1]), int(m[2]), int(m[3])
                y = y + 2000 if y < 100 else y
                if a > 12:
                    d, ambiguous = date(y, b, a), False
                elif b > 12:
                    d, ambiguous = date(y, a, b), False  # unambiguously month-first
                else:
                    ambiguous = a != b and not confirmed
                    d = date(y, b, a) if order == "DMY" else date(y, a, b)
            elif kind == "dmy_text":
                d, ambiguous = date(int(m[3]), _MONTHS[m[2].lower()[:3]], int(m[1])), False
            else:
                d, ambiguous = date(int(m[3]), _MONTHS[m[1].lower()[:3]], int(m[2])), False
        except (ValueError, KeyError):
            warnings.append(f"invalid_{label}")
            continue
        best = (m.start(), d, ambiguous)
    if best is None:
        return None
    if best[2]:
        warnings.append(f"ambiguous_{label}_format")
    return best[1]


MAX_LINE_CHARS = 300  # bounds regex work per line (ReDoS guard); real invoice lines are short
MAX_LINES = 3000


def _split_lines(text: str) -> list[str]:
    out = []
    for ln in text.splitlines():
        ln = ln.strip()
        if ln:
            out.append(ln[:MAX_LINE_CHARS])
            if len(out) >= MAX_LINES:
                break
    return out


def _after(lines: list[str], i: int, m: re.Match, amount_only: bool = False) -> tuple[str, str]:
    """Text following a label on the same line; if the label ends the line, use the next line instead.
    With amount_only, the next line is used only if it is just an amount (avoids reading table headers as totals)."""
    rest = lines[i][m.end():].strip()
    if rest:
        return rest, lines[i]
    if i + 1 < len(lines) and (not amount_only or _AMOUNT_ONLY.match(lines[i + 1])):
        return lines[i + 1], f"{lines[i]} / {lines[i + 1]}"
    return "", lines[i]


def _clean_value(v: str) -> str:
    v = re.split(r"\s{3,}|\t|\s\|\s", v)[0]
    return v.strip(" \t:;,-")


def _amount_in(text: str) -> Decimal | None:
    tokens = [t for t in _AMOUNT.findall(text) if re.search(r"\d", t)]
    for tok in reversed(tokens):  # last amount on the line: gross is usually the right-most column
        v = parse_amount(tok)
        if v is not None:
            return v
    return None


def _infer_date_order(text: str, default: str) -> str:
    """If any numeric date in the document has a first part > 12 it must be day-first (and vice versa)."""
    dmy = mdy = False
    for m in re.finditer(r"\b(\d{1,2})[./-](\d{1,2})[./-](?:\d{4}|\d{2})\b", text):
        a, b = int(m[1]), int(m[2])
        dmy |= a > 12 >= b
        mdy |= b > 12 >= a
    # a trailing "!" marks the order as confirmed by the document itself, so it is not reported as ambiguous
    return "DMY!" if dmy and not mdy else "MDY!" if mdy and not dmy else default


# ---- the extractor -----------------------------------------------------------------------------------------
def extract_invoice(text: str, date_order: str = "DMY") -> InvoiceFields:
    lines = _split_lines(text)
    out = InvoiceFields()
    w = out.warnings
    date_order = _infer_date_order(text, date_order)

    def put(name: str, value, line: str, conf: float):
        setattr(out, name, value)
        out.evidence[name] = line[:300]
        out.confidence[name] = conf

    # invoice number
    for pat, conf in ((_L_NUMBER, 0.95), (_L_NUMBER_ALT, 0.9), (_L_NUMBER_BARE, 0.7), (_L_NUMBER_ORDER, 0.55)):
        for i, ln in enumerate(lines):
            m = pat.search(ln)
            if not m:
                continue
            rest, ev = _after(lines, i, m) if pat is not _L_NUMBER_BARE else (ln[m.end():].strip(), ln)
            tok = re.match(r"#?([A-Za-z0-9][A-Za-z0-9\-/_.]{0,38})", rest)
            if tok and re.search(r"\d", tok.group(1)) and not re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", tok.group(1)):
                put("invoice_number", tok.group(1).rstrip(".-/_"), ev, conf)
                if pat is _L_NUMBER_ORDER:
                    w.append("order_number_used_as_invoice_number")
                break
        if out.invoice_number:
            break

    # customer
    for i, ln in enumerate(lines):
        m = _L_CUSTOMER.search(ln)
        if m:
            rest, ev = _after(lines, i, m)
            val = _clean_value(rest)
            if 2 <= len(val) <= 120 and not re.fullmatch(r"[\d\W]+", val):
                same_line = rest == ln[m.end():].strip()
                j = i if same_line else i + 1  # index of the line holding the name
                if j + 1 < len(lines) and _COMPANY.search(_clean_value(lines[j + 1])) and len(lines[j + 1]) <= 80:
                    val, ev = _clean_value(lines[j + 1]), f"{ev} / {lines[j + 1]}"  # prefer the company over a contact person
                put("customer", val, ev, 0.9 if same_line else 0.7)
                break

    # supplier: explicit label, else the legal entity / first name-like line in the letterhead (before billing starts)
    for i, ln in enumerate(lines):
        if (m := _L_SUPPLIER.search(ln)):
            rest, ev = _after(lines, i, m)
            val = _clean_value(rest)
            if 2 <= len(val) <= 120 and not _NOT_A_NAME.search(val):
                put("supplier", val, ev, 0.9)
                break
    if out.supplier is None:
        cut = next((i for i, ln in enumerate(lines) if _SUPPLIER_CUTOFF.search(ln)), min(len(lines), 15))
        head = [_clean_value(ln) for ln in lines[:min(cut, 15)]]
        head = [h for h in head if 2 <= len(h) <= 80 and not _NOT_A_NAME.search(h)]
        legal = next((h for h in head if _COMPANY.search(h)), None)
        pick, conf = (legal, 0.8) if legal else (head[0], 0.5) if head else (None, 0)
        if pick:
            put("supplier", pick, pick, conf)
    if out.supplier and out.customer and out.supplier.lower() == out.customer.lower():
        out.supplier, out.evidence["supplier"], out.confidence["supplier"] = None, "", 0.0
        out.evidence.pop("supplier"), out.confidence.pop("supplier")

    # dates
    for i, ln in enumerate(lines):
        if out.due_date is None and (m := _L_DUE.search(ln)):
            rest, ev = _after(lines, i, m)
            d = _parse_date(rest, date_order, w, "due_date")
            if d:
                put("due_date", d, ev, 0.9)
    for i, ln in enumerate(lines):
        if out.issue_date is None and (m := _L_ISSUE.search(ln)) and not _L_DUE.search(ln):
            rest, ev = _after(lines, i, m)
            d = _parse_date(rest, date_order, w, "issue_date")
            if d:
                put("issue_date", d, ev, 0.9)

    # amounts
    for i, ln in enumerate(lines):
        if out.subtotal is None and (m := _L_SUBTOTAL.search(ln)):
            rest, ev = _after(lines, i, m, amount_only=True)
            if (v := _amount_in(rest)) is not None:
                put("subtotal", v, ev, 0.9)
    for i, ln in enumerate(lines):
        if out.vat_amount is None and not _VAT_ID_LINE.search(ln) and (m := _L_VAT.search(ln)):
            if _L_SUBTOTAL.search(ln) or any(t.search(ln) for t in _TOTAL_TIERS[:2]):
                continue
            rest, ev = _after(lines, i, m, amount_only=True)
            rate = m.group(1)
            if rate:
                put("vat_rate", parse_amount(rate), ev, 0.9)
            # an amount on the VAT line; ignore a bare rate such as "20%"
            body = re.sub(r"\d+(?:[.,]\d+)?\s*%", "", rest)
            if (v := _amount_in(body)) is not None:
                put("vat_amount", v, ev, 0.9)
    for ln in lines:
        if out.shipping is None and (m := _L_SHIPPING.search(ln)) and (v := _amount_in(ln[m.end():])) is not None:
            out.shipping = v
            out.evidence["shipping"], out.confidence["shipping"] = ln[:300], 0.85
    total_line = ""
    for tier, pat in enumerate(_TOTAL_TIERS):
        hits = []
        for i, ln in enumerate(lines):
            if _SKIP_FOR_TOTAL.search(ln) or _L_SUBTOTAL.search(ln):
                continue
            if (m := pat.search(ln)):
                rest, ev = _after(lines, i, m, amount_only=True)
                if (v := _amount_in(rest)) is not None:
                    hits.append((v, ev))
        if hits:
            v, ev = hits[-1]  # the last occurrence is the document's final total
            put("total_amount", v, ev, 0.9 if tier == 0 else 0.75 if tier == 1 else 0.6)
            total_line = ev
            if len({h[0] for h in hits}) > 1 and tier == 2:
                w.append("multiple_total_candidates")
            break

    # currency: explicit label > code/symbol on the total line > a single code in the whole text
    for i, ln in enumerate(lines):
        if (m := _L_CURRENCY.search(ln)):
            rest, ev = _after(lines, i, m)
            code = re.match(r"([A-Za-z]{3})\b", rest.strip())
            if code and code.group(1).upper() in CURRENCIES:
                put("currency", code.group(1).upper(), ev, 0.95)
                break
    if out.currency is None and total_line:
        codes = {c for c in re.findall(r"\b([A-Z]{3})\b", total_line) if c in CURRENCIES}
        syms = {_SYMBOLS[s] for s in re.findall(r"[€$£¥]", total_line)}
        found = codes | syms
        if len(found) == 1:
            put("currency", found.pop(), total_line, 0.85)
            if "$" in total_line and not codes:
                w.append("currency_assumed_usd_from_dollar_sign")
    if out.currency is None:
        codes = {c for c in re.findall(r"\b([A-Z]{3})\b", text) if c in CURRENCIES}
        if len(codes) == 1:
            put("currency", next(iter(codes)), "(single currency code found in document)", 0.5)
        elif len(codes) > 1:
            w.append("multiple_currencies_mentioned")

    _validate(out)
    return out


def _validate(out: InvoiceFields) -> None:
    """Arithmetic and completeness checks. Sets warnings, arithmetic_ok and needs_review."""
    w = out.warnings
    if out.issue_date and out.due_date and out.due_date < out.issue_date:
        w.append("due_date_before_issue_date")
    if out.subtotal is not None and out.total_amount is not None:
        vat = out.vat_amount if out.vat_amount is not None else Decimal(0)
        out.arithmetic_ok = abs(out.subtotal + vat + (out.shipping or Decimal(0)) - out.total_amount) <= Decimal("0.02")
        if not out.arithmetic_ok:
            w.append("arithmetic_mismatch")
        elif out.vat_amount is None:
            w.append("vat_not_found_but_totals_match")
    elif out.total_amount is not None:
        w.append("subtotal_not_found")
    if out.total_amount is not None and out.total_amount < 0:
        w.append("negative_total_possible_credit_note")
    if out.vat_rate is not None and out.subtotal is not None and out.vat_amount is not None:
        expected = (out.subtotal * out.vat_rate / 100).quantize(Decimal("0.01"))
        if out.vat_amount == 0:
            w.append("zero_vat_despite_rate_label")  # e.g. export / reverse charge; informational, no review needed
        elif abs(expected - out.vat_amount) > Decimal("0.02"):
            w.append("vat_rate_does_not_match_vat_amount")

    missing = [n for n in ("invoice_number", "total_amount", "currency") if getattr(out, n) is None]
    for n in missing:
        w.append(f"missing_{n}")
    out.needs_review = bool(
        missing or out.arithmetic_ok is False or any(x.startswith(("ambiguous_", "invalid_", "multiple_", "vat_rate_does_not"))
                                                     or x == "due_date_before_issue_date" for x in w))


def revalidate(f: InvoiceFields) -> InvoiceFields:
    """Re-run validation after a human edit. A person has looked at it, so only hard problems keep it in review."""
    f.warnings, f.arithmetic_ok, f.needs_review = [], None, False
    _validate(f)
    f.needs_review = bool(
        f.arithmetic_ok is False
        or any(x.startswith(("missing_", "vat_rate_does_not", "due_date_before")) for x in f.warnings))
    return f
