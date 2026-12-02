"""Local-only extraction probe: no network, no LLM. Usage: PYTHONPATH=. python scripts/probe_invoices.py [dir] [--text]"""
import pathlib
import sys

from app.config import Settings
from app.services.extraction.extractors import get_extractor
from app.services.invoice import extract_invoice
from app.services.validation import validate_upload

s = Settings()
d = pathlib.Path(next((a for a in sys.argv[1:] if not a.startswith("--")), "../real_invoices"))
for f in sorted(d.iterdir()):
    if f.name.startswith("."):
        continue
    data = f.read_bytes()
    try:
        v = validate_upload(f.name, None, data, s)
        r = get_extractor(v.kind, s, None).extract(data)
    except Exception as e:
        print(f"== {f.name}: FAIL {type(e).__name__} {getattr(e, 'code', '')} {getattr(e, 'message', e)}")
        continue
    text = "\n".join(p.text for p in r.pages)
    x = extract_invoice(text)
    print(f"== {f.name} pages={len(r.pages)} chars={len(text)} warnings={r.warnings}")
    for k in ("invoice_number", "supplier", "customer", "issue_date", "due_date", "currency", "subtotal", "vat_rate", "vat_amount", "total_amount"):
        print(f"  {k:15} {getattr(x, k)!s:28} conf={x.confidence.get(k)} | {x.evidence.get(k)}")
    print("  warnings:", x.warnings, "arith:", x.arithmetic_ok, "needs_review:", x.needs_review)
    if "--text" in sys.argv:
        print("  --- text ---\n" + text[:2500])
