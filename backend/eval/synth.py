"""Synthetic labeled invoice generator (PDF, scanned PNG/JPG/TIFF, XLSX, CSV) used by tests and evaluation.
Every generated document comes with ground-truth labels, including deliberately injected errors."""
import csv
import io
import random
from datetime import date, timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

SUPPLIERS = ["Acme Supplies Ltd", "Northwind Traders", "Blue Harbor Logistics", "Summit Office Products",
             "Orion Components GmbH", "Delta Print Works", "Kestrel Industrial", "Pioneer Foods Inc"]
CUSTOMERS = ["Globex Corporation", "Initech LLC", "Umbrella Retail", "Stark Manufacturing", "Wayne Holdings"]
ITEMS = ["Steel bolts M8", "Office chairs", "Printer paper A4", "Freight service", "Copper wire 2mm",
         "Cleaning supplies", "Laptop stand", "Safety gloves", "LED panel", "Packaging tape"]
CURRENCIES = [("USD", "$"), ("EUR", "€"), ("GBP", "£")]
ERRORS = [None, None, None, None, "total_mismatch", "subtotal_mismatch", "line_mismatch", "missing_date"]
EXPECTED_CODE = {"total_mismatch": "TOTAL_MISMATCH", "subtotal_mismatch": "SUBTOTAL_MISMATCH",
                 "line_mismatch": "LINE_ITEM_MISMATCH", "missing_date": "MISSING_FIELD"}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]


def make_invoice(rng, idx, error=None, variant=None):
    cur, sym = rng.choice(CURRENCIES)
    n = rng.randint(2, 5)
    items = []
    for desc in rng.sample(ITEMS, n):
        q, u = rng.randint(1, 20), round(rng.uniform(2, 180), 2)
        items.append({"description": desc, "quantity": float(q), "unit_price": u, "amount": round(q * u, 2)})
    if error == "line_mismatch":
        items[0]["amount"] = round(items[0]["amount"] + 7.0, 2)
    sub = round(sum(i["amount"] for i in items), 2)
    if error == "subtotal_mismatch":
        sub = round(sub + 5.0, 2)
    rate = rng.choice([5, 8, 10, 20])
    tax = round(sub * rate / 100, 2)
    total = round(sub + tax, 2)
    if error == "total_mismatch":
        total = round(total + 10.0, 2)
    d = date(2024, 1, 1) + timedelta(days=rng.randint(0, 330))
    return {"invoice_number": f"INV-{2024}-{idx:04d}", "invoice_date": None if error == "missing_date" else d.isoformat(),
            "supplier_name": rng.choice(SUPPLIERS), "customer_name": rng.choice(CUSTOMERS),
            "subtotal": sub, "tax": tax, "total": total, "currency": cur, "line_items": items,
            "_rate": rate, "_sym": sym, "_variant": variant if variant is not None else rng.randint(0, 2),
            "_error": error}


def public(inv):
    return {k: v for k, v in inv.items() if not k.startswith("_")}


def invoice_lines(inv):
    v, sym, cur, rate = inv["_variant"], inv["_sym"], inv["currency"], inv["_rate"]
    d = inv["invoice_date"]
    dd = date.fromisoformat(d) if d else None
    f = lambda x: f"{x:,.2f}"
    if v == 0:
        L = [inv["supplier_name"], "INVOICE", f"Invoice No: {inv['invoice_number']}"]
        if dd:
            L.append(f"Invoice Date: {dd.isoformat()}")
        L += [f"Bill To: {inv['customer_name']}", "Description Qty Unit Price Amount"]
        L += [f"{i['description']} {i['quantity']:g} {f(i['unit_price'])} {f(i['amount'])}" for i in inv["line_items"]]
        L += [f"Subtotal: {f(inv['subtotal'])}", f"Tax ({rate}%): {f(inv['tax'])}", f"Total Due: {cur} {f(inv['total'])}"]
    elif v == 1:
        L = ["TAX INVOICE", f"From: {inv['supplier_name']}", f"Invoice Number: {inv['invoice_number']}"]
        if dd:
            L.append(f"Date: {dd.day} {MONTHS[dd.month - 1]} {dd.year}")
        L += [f"Customer: {inv['customer_name']}", "Item Qty Price Total"]
        L += [f"{i['description']} {i['quantity']:g} {sym}{f(i['unit_price'])} {sym}{f(i['amount'])}" for i in inv["line_items"]]
        L += [f"Sub-total: {sym}{f(inv['subtotal'])}", f"VAT {rate}%: {sym}{f(inv['tax'])}", f"Grand Total: {sym}{f(inv['total'])}"]
    else:
        L = [f"Vendor: {inv['supplier_name']}", f"Inv #: {inv['invoice_number']}"]
        if dd:
            L.append(f"Issued: {dd.day:02d}/{dd.month:02d}/{dd.year}")
        L += [f"Client: {inv['customer_name']}", f"Currency: {cur}", "Description Qty Unit Price Amount"]
        L += [f"{i['description']} {i['quantity']:g} {f(i['unit_price'])} {f(i['amount'])}" for i in inv["line_items"]]
        L += [f"Subtotal {f(inv['subtotal'])}", f"Tax {rate}% {f(inv['tax'])}", f"Total {f(inv['total'])}"]
    return L


def write_pdf(path, invoices):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=A4)
    for inv in invoices:
        y = 800
        for i, ln in enumerate(invoice_lines(inv)):
            c.setFont("Helvetica-Bold" if i == 0 else "Helvetica", 12)
            c.drawString(50, y, ln)
            y -= 22
        c.showPage()
    c.save()


def _font(size):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf",
              "/Library/Fonts/Arial.ttf", "C:/Windows/Fonts/arial.ttf"):
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size=size)


def render_image(inv, noisy=False, rotate=0.0, size=30):
    img = Image.new("L", (1240, 1000), 255)
    dr = ImageDraw.Draw(img)
    font, y = _font(size), 60
    for ln in invoice_lines(inv):
        dr.text((70, y), ln, fill=0, font=font)
        y += int(size * 1.6)
    if rotate:
        img = img.rotate(rotate, expand=True, fillcolor=255)
    if noisy:
        rng = random.Random(1)
        px = img.load()
        for _ in range(img.width * img.height // 60):
            x, yy = rng.randrange(img.width), rng.randrange(img.height)
            px[x, yy] = rng.choice((0, 255, 128))
        img = img.filter(ImageFilter.GaussianBlur(0.6))
    return img


def write_image(path, inv, **kw):
    img = render_image(inv, **kw)
    ext = Path(path).suffix.lower()
    img.convert("RGB").save(path, "JPEG", quality=70) if ext in (".jpg", ".jpeg") else img.save(path)


SHEET_COLS = ["Invoice Number", "Invoice Date", "Supplier", "Customer", "Currency", "Description", "Qty",
              "Unit Price", "Line Total", "Subtotal", "Tax", "Total"]


def sheet_rows(invoices):
    rows = []
    for inv in invoices:
        for it in inv["line_items"]:
            rows.append([inv["invoice_number"], inv["invoice_date"], inv["supplier_name"], inv["customer_name"],
                         inv["currency"], it["description"], it["quantity"], it["unit_price"], it["amount"],
                         inv["subtotal"], inv["tax"], inv["total"]])
    return rows


def write_xlsx(path, invoices):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoices"
    ws.append(["Monthly invoice export"])            # title row above header (real-world messiness)
    ws.append([])
    ws.append(SHEET_COLS)
    for r in sheet_rows(invoices):
        ws.append(r)
    notes = wb.create_sheet("Notes")
    notes.append(["Note", "Value"])
    notes.append(["Prepared by finance", "ignore this sheet"])
    wb.save(path)


def write_csv(path, invoices, delimiter=";"):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter)
    w.writerow(SHEET_COLS)
    w.writerows(sheet_rows(invoices))
    Path(path).write_text(buf.getvalue(), encoding="utf-8")


def build_dataset(out_dir, seed=7):
    """Creates the labeled dataset. Returns labels dict {filename: {...}}."""
    import json
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    labels, n = {}, [0]

    def nxt(error=None, variant=None):
        n[0] += 1
        return make_invoice(rng, n[0], error, variant)

    def add(name, kind, invs, expect_failure=False):
        labels[name] = {"kind": kind, "expect_failure": expect_failure, "invoices": [public(i) for i in invs],
                        "expected_codes": [EXPECTED_CODE[i["_error"]] for i in invs if i["_error"]]}

    for k in range(14):                                       # digital PDFs
        inv = nxt(ERRORS[k % len(ERRORS)], variant=k % 3)
        write_pdf(out / f"digital_{k:02d}.pdf", [inv]); add(f"digital_{k:02d}.pdf", "pdf_digital", [inv])
    multi = [nxt(None, 0), nxt(None, 1), nxt(None, 2)]       # one PDF, three invoices (segmentation)
    write_pdf(out / "multi_invoice.pdf", multi); add("multi_invoice.pdf", "pdf_digital", multi)
    for k in range(8):                                        # scanned PNG (clean/noisy/rotated)
        inv = nxt(ERRORS[(k + 2) % len(ERRORS)], variant=k % 3)
        write_image(out / f"scan_{k:02d}.png", inv, noisy=k % 2 == 1, rotate=(2.0 if k % 4 == 3 else 0.0))
        add(f"scan_{k:02d}.png", "image", [inv])
    for k in range(4):                                        # JPG photos (compression)
        inv = nxt(None, k % 3)
        write_image(out / f"photo_{k:02d}.jpg", inv, noisy=k % 2 == 1); add(f"photo_{k:02d}.jpg", "image", [inv])
    inv = nxt(None, 0)
    write_image(out / "scan_tiff.tiff", inv); add("scan_tiff.tiff", "image", [inv])
    for k in range(5):                                        # spreadsheets, 3 invoices each
        invs = [nxt(ERRORS[(k + j) % len(ERRORS)]) for j in range(3)]
        write_xlsx(out / f"export_{k:02d}.xlsx", invs); add(f"export_{k:02d}.xlsx", "xlsx", invs)
    for k in range(3):
        invs = [nxt(None) for _ in range(3)]
        write_csv(out / f"export_{k:02d}.csv", invs, ";" if k % 2 == 0 else ","); add(f"export_{k:02d}.csv", "csv", invs)
    # exact duplicate of an earlier invoice in another format (pdf <-> excel cross-check)
    dup = [inv for inv in multi][:1]
    write_xlsx(out / "zz_dup_of_multi.xlsx", dup); add("zz_dup_of_multi.xlsx", "xlsx", dup)
    labels["zz_dup_of_multi.xlsx"]["expected_codes"] = ["DUPLICATE_INVOICE"]
    # corrupted / hostile files -> must fail gracefully
    (out / "corrupt.pdf").write_bytes(b"%PDF-1.4\n1 0 obj\n<<garbage")
    (out / "empty.csv").write_bytes(b"")
    (out / "fake.png").write_bytes(b"this is not a png at all")
    (out / "truncated.png").write_bytes((out / "scan_00.png").read_bytes()[:400])
    for f in ("corrupt.pdf", "empty.csv", "fake.png", "truncated.png"):
        labels[f] = {"kind": "corrupt", "expect_failure": True, "invoices": [], "expected_codes": []}
    (out / "labels.json").write_text(json.dumps(labels, indent=1))
    return labels
