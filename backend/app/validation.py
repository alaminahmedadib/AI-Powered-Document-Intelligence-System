"""Pure validation rules (no DB / IO). Returns issues: {code, severity, field, message}."""
from datetime import date
from decimal import Decimal

from .config import settings
from .parsing import norm_key, parse_currency, parse_money

REQUIRED = {"invoice_number": "Invoice number", "invoice_date": "Invoice date",
            "supplier_name": "Supplier name", "total": "Total"}
RECOMMENDED = {"customer_name": "Customer name", "currency": "Currency"}
D = Decimal


def _issue(code, severity, field, message):
    return {"code": code, "severity": severity, "field": field, "message": message}


def _tol(n_items=0):
    return D(str(settings.amount_tolerance)) + D("0.005") * n_items


def validate_invoice(inv, today=None):
    issues = []
    today = today or date.today()
    conf = inv.get("confidence") or {}

    for f, label in REQUIRED.items():
        if inv.get(f) in (None, ""):
            issues.append(_issue("MISSING_FIELD", "error", f, f"{label} is missing"))
    for f, label in RECOMMENDED.items():
        if inv.get(f) in (None, ""):
            issues.append(_issue("MISSING_FIELD", "warning", f, f"{label} is missing"))

    nums = {}
    for f in ("subtotal", "tax", "total"):
        v = inv.get(f)
        if v is None:
            continue
        d = parse_money(v)
        if d is None:
            issues.append(_issue("INVALID_NUMBER", "error", f, f"{f} is not a valid number: {v!r}"))
        elif d < 0:
            issues.append(_issue("NEGATIVE_AMOUNT", "warning", f, f"{f} is negative ({d}); credit note?"))
            nums[f] = d
        else:
            nums[f] = d

    d = inv.get("invoice_date")
    if d:
        try:
            if date.fromisoformat(d) > today:
                issues.append(_issue("FUTURE_DATE", "warning", "invoice_date", f"Invoice date {d} is in the future"))
            elif date.fromisoformat(d).year < 1990:
                issues.append(_issue("INVALID_DATE", "error", "invoice_date", f"Invoice date {d} is implausible"))
        except ValueError:
            issues.append(_issue("INVALID_DATE", "error", "invoice_date", f"Invalid date: {d!r}"))
    if inv.get("currency") and not parse_currency(inv["currency"]):
        issues.append(_issue("INVALID_CURRENCY", "warning", "currency", f"Unknown currency {inv['currency']!r}"))

    items = inv.get("line_items") or []
    if not items:
        issues.append(_issue("LINE_ITEMS_MISSING", "warning", "line_items",
                             "No line items were extracted, so subtotal cannot be cross-checked"))
    line_sum, complete = D(0), True
    for i, it in enumerate(items, 1):
        q, u, a = (parse_money(it.get(k)) for k in ("quantity", "unit_price", "amount"))
        for k, val in (("quantity", q), ("unit_price", u), ("amount", a)):
            if it.get(k) is not None and val is None:
                issues.append(_issue("INVALID_NUMBER", "error", f"line_items[{i}].{k}", f"Line {i}: {k} is not numeric"))
        if q is not None and u is not None and a is not None and abs(q * u - a) > _tol():
            issues.append(_issue("LINE_ITEM_MISMATCH", "error", f"line_items[{i}]",
                                 f"Line {i}: quantity {q} × unit price {u} = {q * u}, but amount is {a}"))
        if a is not None:
            line_sum += a
        else:
            complete = False

    sub, tax, tot = nums.get("subtotal"), nums.get("tax"), nums.get("total")
    if items and complete and sub is not None and abs(line_sum - sub) > _tol(len(items)):
        issues.append(_issue("SUBTOTAL_MISMATCH", "error", "subtotal",
                             f"Sum of line items ({line_sum}) does not match subtotal ({sub})"))
    if sub is not None and tax is not None and tot is not None and abs(sub + tax - tot) > _tol():
        issues.append(_issue("TOTAL_MISMATCH", "error", "total",
                             f"Subtotal ({sub}) + tax ({tax}) = {sub + tax}, but total is {tot}"))
    elif sub is None and items and complete and tax is not None and tot is not None \
            and abs(line_sum + tax - tot) > _tol(len(items)):
        issues.append(_issue("TOTAL_MISMATCH", "error", "total",
                             f"Line items ({line_sum}) + tax ({tax}) = {line_sum + tax}, but total is {tot}"))
    elif sub is not None and tax is None and tot is not None and abs(sub - tot) > _tol():
        issues.append(_issue("TAX_UNCERTAIN", "warning", "tax",
                             f"Tax not found and subtotal ({sub}) differs from total ({tot})"))
    if tot is not None and tot == 0 and items and line_sum != 0:
        issues.append(_issue("TOTAL_MISMATCH", "error", "total", "Total is 0 but line items have value"))

    low = [f for f, c in conf.items() if f in {*REQUIRED, *RECOMMENDED, "subtotal", "tax"}
           and inv.get(f) not in (None, "") and c < settings.low_confidence]
    if low:
        issues.append(_issue("LOW_CONFIDENCE", "warning", ",".join(low),
                             f"Low extraction confidence for: {', '.join(low)}"))
    return issues


def find_duplicate_issues(inv, others):
    """`others`: dicts of {document_id, filename, invoice_number, supplier_name, total} for the same
    (supplier, invoice number) elsewhere. Detects duplicates and conflicting copies (pdf<->pdf, pdf<->excel)."""
    issues = []
    for o in others:
        where = f"document '{o.get('filename')}'"
        a, b = parse_money(inv.get("total")), parse_money(o.get("total"))
        if a is not None and b is not None and abs(a - b) > _tol():
            issues.append(_issue("CONFLICTING_DUPLICATE", "error", "total",
                                 f"Same invoice number also found in {where} with a different total ({b} vs {a})"))
        else:
            issues.append(_issue("DUPLICATE_INVOICE", "error", "invoice_number",
                                 f"Duplicate of invoice {inv.get('invoice_number')} already stored in {where}"))
    return issues


def dup_key(inv):
    if not inv.get("invoice_number"):
        return None
    return norm_key(inv.get("supplier_name")), norm_key(inv["invoice_number"])
