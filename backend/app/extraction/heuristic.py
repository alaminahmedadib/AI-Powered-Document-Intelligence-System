"""Rule-based extractor: offline fallback and baseline for evaluation. Never guesses blindly:
anything it cannot find stays None."""
import re

from ..parsing import DATE_RE, SYMBOLS, CURRENCY_CODES, money_tokens, parse_currency, parse_date, parse_money, to_float

LABEL = r"[ \t]*[:#\-]?[ \t]*"
INV_NO = re.compile(r"(?im)\b(?:invoice|inv)[ \t]*(?:no\.?|number|num\.?|#|id)" + LABEL + r"([A-Z0-9][A-Z0-9\-/_.]{1,30})")
INV_NO2 = re.compile(r"(?im)^[ \t]*invoice[ \t]*[:#][ \t]*([A-Z0-9][A-Z0-9\-/_.]{1,30})")
DATE_LABELS = re.compile(r"(?i)(invoice[ \t]*date|date[ \t]*of[ \t]*issue|issue[ \t]*date|date[ \t]*issued|issued|date)")
SUPPLIER_LABEL = re.compile(r"(?im)^[\W_]*(?:from|supplier|vendor|seller|billed[ \t]*by|sold[ \t]*by|issued[ \t]*by)[ \t]*[:\-][ \t]*(.+)$")
CUSTOMER_LABEL = re.compile(r"(?im)^[\W_]*(?:bill(?:ed)?[ \t]*to|customer|client|sold[ \t]*to|buyer)[ \t]*[:\-]?[ \t]*(.*)$")
SKIP_HEADS = re.compile(r"(?i)^(invoice|tax invoice|receipt|bill|page\b|date|description|qty|item)")
TOTAL_PRIORITY = [r"grand[ \t]*total", r"total[ \t]*due", r"amount[ \t]*due", r"balance[ \t]*due",
                  r"total[ \t]*amount", r"invoice[ \t]*total", r"total"]
LINE_RE = re.compile(
    r"^(?:(?P<sku>[A-Z0-9\-]{3,12})\s+)?(?P<desc>[A-Za-z].*?)\s+(?P<qty>\d+(?:[.,]\d+)?)\s+"
    r"[^\d\s]{0,3}\s?(?P<unit>\d[\d.,]*)\s+[^\d\s]{0,3}\s?(?P<amt>\d[\d.,]*)\s*[A-Z]{0,3}$")


def _labeled_amount(lines, label_re, exclude=None):
    hits = []
    for ln in lines:
        if re.search(label_re, ln, re.I) and not (exclude and re.search(exclude, ln, re.I)):
            nums = money_tokens(ln)
            if nums:
                hits.append(nums[-1])
    return hits


def _find_date(text):
    for ln in text.splitlines():
        m = DATE_LABELS.search(ln)
        if m and not re.search(r"(?i)due", ln[:m.start() + 4]):
            tail = ln[m.end():]
            d = DATE_RE.search(tail)
            if d:
                return d.group(0)
    return None


def clean_party(val):
    """Strip OCR debris around a name (stray symbols / 1-2 letter lowercase tokens at the edges)."""
    toks = re.sub(r"^[^\w(]+", "", val.strip()).split()
    while toks and (not re.search(r"\w", toks[-1]) or re.fullmatch(r"[a-z]{1,2}", toks[-1])):
        toks.pop()
    if toks:
        toks[-1] = re.sub(r"[^\w).]+$", "", toks[-1])
    return " ".join(toks)


def _find_party(text, pattern, allow_next_line=False):
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        m = pattern.match(ln)
        if m:
            val = clean_party(m.group(1).strip(" :-\t"))
            if val:
                return val
            if allow_next_line and i + 1 < len(lines) and lines[i + 1].strip():
                return clean_party(lines[i + 1].strip())
    return None


def extract_text_invoice(text):
    conf = {}
    inv = {"invoice_number": None, "invoice_date": None, "supplier_name": None, "customer_name": None,
           "subtotal": None, "tax": None, "total": None, "currency": None, "line_items": [], "notes": None}
    lines = [l.strip() for l in text.splitlines() if l.strip()]

    m = INV_NO.search(text) or INV_NO2.search(text)
    if m and not re.fullmatch(r"(?i)date|total|no|number", m.group(1)):
        inv["invoice_number"], conf["invoice_number"] = m.group(1).strip(".-"), 0.85

    raw_date = _find_date(text)
    if raw_date:
        iso, ambiguous = parse_date(raw_date)
        if iso:
            inv["invoice_date"], conf["invoice_date"] = iso, 0.5 if ambiguous else 0.85

    sup = _find_party(text, SUPPLIER_LABEL)
    if sup:
        inv["supplier_name"], conf["supplier_name"] = sup, 0.8
    else:  # fallback: first meaningful header line
        for ln in lines[:4]:
            if not SKIP_HEADS.match(ln) and not DATE_RE.search(ln) and len(ln) > 2 and not re.search(r"\d{4,}", ln):
                inv["supplier_name"], conf["supplier_name"] = clean_party(ln), 0.65
                break
    cust = _find_party(text, CUSTOMER_LABEL, allow_next_line=True)
    if cust:
        inv["customer_name"], conf["customer_name"] = cust, 0.75

    sub = _labeled_amount(lines, r"sub[\s\-]*total")
    if sub:
        inv["subtotal"], conf["subtotal"] = to_float(sub[-1]), 0.85
    tax = _labeled_amount(lines, r"\b(tax|vat|gst|sales tax)\b", exclude=r"total|subtotal")
    if tax:
        inv["tax"], conf["tax"] = to_float(tax[-1]), 0.8
    for pat in TOTAL_PRIORITY:
        hits = _labeled_amount(lines, r"^[\W_]*" + pat + r"\b", exclude=r"sub[\s\-]*total")
        if hits:
            inv["total"], conf["total"] = to_float(hits[-1]), 0.85 if pat != "total" else 0.75
            break

    cur = None
    for code in re.findall(r"\b[A-Z]{3}\b", text):
        if code in CURRENCY_CODES:
            cur, conf["currency"] = code, 0.9
            break
    if not cur:
        for sym, code in SYMBOLS.items():
            if sym in text:
                cur, conf["currency"] = code, 0.6
                break
    inv["currency"] = cur

    items = []
    for ln in lines:
        mm = LINE_RE.match(ln)
        if not mm or re.search(r"(?i)\b(total|tax|vat|subtotal|balance|due)\b", ln):
            continue
        q, u, a = parse_money(mm["qty"]), parse_money(mm["unit"]), parse_money(mm["amt"])
        if None in (q, u, a):
            continue
        items.append({"description": mm["desc"].strip(), "quantity": to_float(q),
                      "unit_price": to_float(u), "amount": to_float(a)})
    inv["line_items"] = items
    if items:
        conf["line_items"] = 0.75
    inv["confidence"] = conf
    return inv


# ---------- tabular (XLSX / CSV) ----------
ALIASES = {
    "invoice_number": ["invoice number", "invoice no", "invoice #", "invoice id", "inv no", "inv #", "invoice"],
    "invoice_date": ["invoice date", "date", "issue date", "issued"],
    "supplier_name": ["supplier", "supplier name", "vendor", "vendor name", "seller", "from"],
    "customer_name": ["customer", "customer name", "client", "bill to", "buyer"],
    "subtotal": ["subtotal", "sub total", "net amount", "net"],
    "tax": ["tax", "vat", "gst", "tax amount"],
    "total": ["total", "grand total", "total amount", "invoice total", "amount due", "gross"],
    "currency": ["currency", "curr", "ccy"],
    "description": ["description", "item", "item description", "product", "details"],
    "quantity": ["quantity", "qty", "units"],
    "unit_price": ["unit price", "price", "rate", "unit cost"],
    "amount": ["line total", "line amount", "amount", "ext price", "extended"],
}


def map_columns(columns):
    norm = {c: re.sub(r"[^a-z0-9# ]", " ", str(c).lower()).strip() for c in columns}
    mapping = {}
    for field, names in ALIASES.items():
        for n in names:                       # exact match first
            hit = next((c for c, v in norm.items() if v == n and c not in mapping.values()), None)
            if hit:
                mapping[field] = hit
                break
    return mapping


def extract_table_invoices(table):
    """Group spreadsheet rows into invoices by invoice-number column. Returns [] if table is not invoice-like."""
    mp = map_columns(table.columns)
    if "invoice_number" not in mp or not ({"total", "amount"} & mp.keys()):
        return []
    groups = {}
    for row in table.rows:
        key = row.get(mp["invoice_number"])
        key = None if key is None or str(key).strip() == "" else str(key).strip()
        groups.setdefault(key, []).append(row)
    invoices = []
    for key, rows in groups.items():
        first = rows[0]

        def g(f, r=first):
            return r.get(mp[f]) if f in mp else None

        inv = {"invoice_number": key, "line_items": [], "notes": f"sheet '{table.sheet}'"}
        conf = {"invoice_number": 0.95 if key else 0.0}
        iso, amb = parse_date(g("invoice_date"))
        inv["invoice_date"], conf["invoice_date"] = iso, (0.5 if amb else 0.95) if iso else 0.0
        for f in ("supplier_name", "customer_name"):
            v = g(f)
            inv[f] = str(v).strip() if v is not None and str(v).strip() else None
            conf[f] = 0.95 if inv[f] else 0.0
        for f in ("subtotal", "tax", "total"):
            inv[f] = to_float(parse_money(g(f)))
            conf[f] = 0.95 if inv[f] is not None else 0.0
        inv["currency"] = parse_currency(g("currency"))
        conf["currency"] = 0.95 if inv["currency"] else 0.0
        for r in rows:
            if any(f in mp for f in ("description", "quantity", "unit_price", "amount")):
                item = {"description": (str(r.get(mp["description"])).strip() if "description" in mp and r.get(mp["description"]) is not None else None),
                        "quantity": to_float(parse_money(r.get(mp["quantity"]))) if "quantity" in mp else None,
                        "unit_price": to_float(parse_money(r.get(mp["unit_price"]))) if "unit_price" in mp else None,
                        "amount": to_float(parse_money(r.get(mp["amount"]))) if "amount" in mp else None}
                if any(v is not None for v in item.values()):
                    inv["line_items"].append(item)
        if inv["total"] is None and "total" not in mp and len(rows) == 1 and inv["line_items"]:
            pass  # never derive a total: leave None so validation flags it
        conf["line_items"] = 0.95 if inv["line_items"] else 0.0
        inv["confidence"] = conf
        invoices.append(inv)
    return invoices
