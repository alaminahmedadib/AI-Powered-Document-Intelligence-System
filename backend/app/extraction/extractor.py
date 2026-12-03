"""Orchestrates LLM + heuristic extraction, normalises types and enforces 'no invented values'."""
import os
import re
from concurrent.futures import ThreadPoolExecutor

from ..config import settings
from ..parsing import money_tokens, norm_key, parse_currency, parse_date, parse_money, to_float
from .heuristic import extract_table_invoices, extract_text_invoice
from .llm import LLMError, extract_with_llm, llm_available

FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name",
          "subtotal", "tax", "total", "currency"]
STR_FIELDS = ["invoice_number", "supplier_name", "customer_name"]
NUM_FIELDS = ["subtotal", "tax", "total"]


def normalise(raw):
    """Coerce any extractor output to the canonical invoice dict."""
    conf_in = raw.get("confidence") if isinstance(raw.get("confidence"), dict) else {}
    inv, conf = {}, {}
    for f in STR_FIELDS:
        v = raw.get(f)
        v = str(v).strip() if v is not None and str(v).strip() and str(v).lower() not in ("null", "none", "n/a") else None
        inv[f] = v
    iso, amb = parse_date(raw.get("invoice_date"))
    inv["invoice_date"] = iso
    for f in NUM_FIELDS:
        inv[f] = to_float(parse_money(raw.get(f)))
    inv["currency"] = parse_currency(raw.get("currency"))
    items = []
    for it in raw.get("line_items") or []:
        if not isinstance(it, dict):
            continue
        item = {"description": (str(it["description"]).strip() if it.get("description") else None),
                "quantity": to_float(parse_money(it.get("quantity"))),
                "unit_price": to_float(parse_money(it.get("unit_price"))),
                "amount": to_float(parse_money(it.get("amount")))}
        if any(v is not None for v in item.values()):
            items.append(item)
    inv["line_items"] = items
    for f in FIELDS + ["line_items"]:
        try:
            c = float(conf_in.get(f, 0.7 if (inv.get(f) not in (None, [])) else 0.0))
        except (TypeError, ValueError):
            c = 0.5
        c = min(max(c, 0.0), 1.0)
        conf[f] = c if inv.get(f) not in (None, []) else 0.0
    if amb and inv["invoice_date"]:
        conf["invoice_date"] = min(conf["invoice_date"], 0.5)
    inv["confidence"] = conf
    inv["notes"] = raw.get("notes") if isinstance(raw.get("notes"), str) else None
    return inv


def ground(inv, source_text):
    """Reject values that do not literally appear in the source -> prevents hallucinated data.
    Rejected values are removed (set to None) and recorded in `notes` for the reviewer."""
    flat = norm_key(source_text)
    numbers = set()
    for ln in source_text.splitlines():
        numbers.update(money_tokens(ln))
    rejected = []
    for f in STR_FIELDS:
        v = inv.get(f)
        if v and norm_key(v) not in flat:
            rejected.append(f"{f}='{v}'")
            inv[f], inv["confidence"][f] = None, 0.0
    for f in NUM_FIELDS:
        v = inv.get(f)
        if v is not None and parse_money(v) not in numbers:
            rejected.append(f"{f}={v}")
            inv[f], inv["confidence"][f] = None, 0.0
    for it in inv["line_items"]:
        for k in ("quantity", "unit_price", "amount"):
            if it.get(k) is not None and parse_money(it[k]) not in numbers:
                rejected.append(f"line_item.{k}={it[k]}")
                it[k] = None
    if rejected:
        inv["notes"] = ((inv.get("notes") or "") + " Ungrounded values discarded: " + "; ".join(rejected)).strip()
    return inv


def _one(text):
    """Extract invoices from one text segment. Returns (invoices, method, warnings)."""
    warnings = []
    if llm_available():
        try:
            raw = extract_with_llm(text)
            return [ground(normalise(r), text) for r in raw], "llm", warnings
        except LLMError as e:
            warnings.append(f"LLM extraction failed, used rule-based fallback: {e}")
    inv = extract_text_invoice(text)
    if not any(inv.get(f) for f in ("invoice_number", "total", "subtotal")):
        return [], "heuristic", warnings
    return [normalise(inv)], "heuristic", warnings


INVOICE_START = re.compile(r"(?i)\b(?:invoice|inv)[ \t]*(?:no\.?|number|#|id)?[ \t]*[:#]?[ \t]*[A-Z0-9][A-Z0-9\-/_.]{2,}")
CONTINUATION = re.compile(r"(?i)(continued|page\s*[2-9]\d*\s*(of|/)\s*\d+)")


def segment_pages(pages):
    """Split a long PDF (e.g. 1000 pages) into per-invoice text segments."""
    segments, cur = [], []
    for p in pages:
        t = p.text or ""
        starts = bool(INVOICE_START.search(t[:600])) and not CONTINUATION.search(t[:300])
        if starts and cur:
            segments.append("\n".join(cur))
            cur = []
        cur.append(t)
    if cur:
        segments.append("\n".join(cur))
    return [s for s in segments if s.strip()]


def extract_from_processed(processed):
    """Main entry: Processed -> (list of invoice dicts, method, warnings)."""
    warnings = []
    if processed.tables:
        invoices = []
        for t in processed.tables:
            invoices.extend(normalise(i) for i in extract_table_invoices(t))
        if invoices:
            return invoices, "table", warnings
        warnings.append("Spreadsheet has no recognisable invoice columns; falling back to text extraction")
    segments = segment_pages(processed.pages) or [processed.full_text]
    if len(segments) == 1:
        results = [_one(segments[0])]
    else:
        max_workers = max(1, min(int(os.getenv("LLM_WORKERS", getattr(settings, "llm_workers", 2) or 2)), 4))
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            results = list(ex.map(_one, segments))
    invoices, methods = [], set()
    for invs, method, w in results:
        invoices.extend(invs)
        methods.add(method)
        warnings.extend(w)
    return invoices, "+".join(sorted(methods)) or "heuristic", list(dict.fromkeys(warnings))