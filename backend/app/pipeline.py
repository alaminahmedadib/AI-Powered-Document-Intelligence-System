"""DB-aware processing of one document (runs inside the worker)."""
import logging
import time

from sqlalchemy import select

from . import search
from .db import session_scope
from .models import Chunk, Document, ExtractedText, Invoice, ProcessingEvent, ValidationIssue
from .parsing import norm_key
from .pipeline_core import analyze_file
from .processing.types import ProcessingError
from .validation import find_duplicate_issues, validate_invoice

log = logging.getLogger("docint.pipeline")
MAX_ATTEMPTS = 3


def add_event(s, doc_id, stage, status, message=None, ms=None):
    s.add(ProcessingEvent(document_id=doc_id, stage=stage, status=status, message=message, duration_ms=ms))


def refresh_status(s, doc):
    """completed vs needs_review, derived from unresolved issues."""
    s.flush()
    open_issues = s.scalar(select(ValidationIssue.id).where(
        ValidationIssue.document_id == doc.id, ValidationIssue.resolved.is_(False)).limit(1))
    no_invoice = not doc.invoices
    doc.status = "needs_review" if (open_issues or no_invoice) else "completed"


def cross_document_issues(s, inv):
    """Duplicates / conflicts against every OTHER invoice with the same supplier + number."""
    if not inv.number_key:
        return []
    rows = s.execute(select(Invoice, Document.filename).join(Document, Document.id == Invoice.document_id).where(
        Invoice.number_key == inv.number_key, Invoice.supplier_key == inv.supplier_key, Invoice.id != inv.id)).all()
    others = [{"document_id": o.document_id, "filename": fn, "invoice_number": o.invoice_number, "total": o.total}
              for o, fn in rows]
    return find_duplicate_issues({"invoice_number": inv.invoice_number, "total": inv.total}, others)


def revalidate_invoice(s, inv):
    """Replace this invoice's issues with freshly computed ones (used after load and after manual corrections)."""
    for old in list(inv.issues):
        s.delete(old)
    s.flush()
    data = {k: getattr(inv, k) for k in ("invoice_number", "invoice_date", "supplier_name", "customer_name",
                                         "subtotal", "tax", "total", "currency", "line_items", "confidence")}
    issues = validate_invoice(data) + cross_document_issues(s, inv)
    for i in issues:
        s.add(ValidationIssue(document_id=inv.document_id, invoice_id=inv.id, **i))
    return issues


def fail(doc_id, message, ms=None):
    with session_scope() as s:
        doc = s.get(Document, doc_id)
        if doc:
            doc.status, doc.error = "failed", message[:2000]
            add_event(s, doc_id, "read", "error", message[:2000], ms)


def process_document(doc_id):
    t0 = time.perf_counter()
    with session_scope() as s:
        doc = s.get(Document, doc_id)
        if not doc:
            return
        doc.status, doc.error = "processing", None
        doc.attempts += 1
        attempt, path = doc.attempts, doc.stored_path
        add_event(s, doc_id, "read", "info", f"Processing started (attempt {attempt})")
    try:
        result = analyze_file(path)
    except ProcessingError as e:                   # deterministic: retrying will not help
        fail(doc_id, str(e), int((time.perf_counter() - t0) * 1000))
        return
    except Exception as e:                         # unexpected: let RQ retry, but record it
        log.exception("unexpected failure for %s", doc_id)
        fail(doc_id, f"Unexpected error: {type(e).__name__}: {e}", int((time.perf_counter() - t0) * 1000))
        if attempt < MAX_ATTEMPTS:
            raise
        return

    full_text = result.processed.full_text
    chunk_texts = search.chunk_text(full_text)
    try:
        vectors = search.embed(chunk_texts)
    except Exception as e:                         # search index failure must not fail extraction
        log.warning("embedding failed: %s", e)
        result.warnings.append(f"Semantic index unavailable: {e}")
        vectors = []

    with session_scope() as s:
        doc = s.get(Document, doc_id)
        doc.kind, doc.method = result.kind, result.method
        doc.page_count, doc.ocr_used = len(result.processed.pages), result.processed.ocr_used
        doc.warnings = result.warnings
        s.add(ExtractedText(document_id=doc_id, text=full_text, page_info=[
            {"page": p.number, "method": p.method, "confidence": p.confidence} for p in result.processed.pages][:5000]))
        for i, (t, v) in enumerate(zip(chunk_texts, vectors)):
            s.add(Chunk(document_id=doc_id, idx=i, text=t, embedding=v))
        add_event(s, doc_id, "read", "ok",
                  f"{result.kind}: {len(result.processed.pages)} page(s)/sheet(s), OCR={'yes' if doc.ocr_used else 'no'}",
                  result.timings["read_ms"])
        invs = []
        for d in result.invoices:
            inv = Invoice(document_id=doc_id, **{k: d.get(k) for k in (
                "invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total",
                "currency", "line_items", "confidence", "notes")},
                supplier_key=norm_key(d.get("supplier_name")), number_key=norm_key(d.get("invoice_number")) or None)
            s.add(inv)
            invs.append((inv, d))
        s.flush()
        add_event(s, doc_id, "extract", "ok", f"{len(invs)} invoice(s) extracted via {result.method}",
                  result.timings["extract_ms"])
        # file-level duplicate
        same = s.scalar(select(Document.filename).where(Document.sha256 == doc.sha256, Document.id != doc_id).limit(1))
        if same:
            s.add(ValidationIssue(document_id=doc_id, code="DUPLICATE_FILE", severity="warning", field=None,
                                  message=f"Identical file content was already uploaded as '{same}'"))
        for inv, d in invs:
            for i in d.get("issues", []):
                s.add(ValidationIssue(document_id=doc_id, invoice_id=inv.id, **i))
            for i in cross_document_issues(s, inv):
                s.add(ValidationIssue(document_id=doc_id, invoice_id=inv.id, **i))
        if not invs:
            s.add(ValidationIssue(document_id=doc_id, code="NO_INVOICE_FOUND", severity="error", field=None,
                                  message="No invoice could be extracted from this document"))
        s.flush()
        s.refresh(doc)
        refresh_status(s, doc)
        if not invs:
            doc.status = "needs_review"
        doc.processing_ms = int((time.perf_counter() - t0) * 1000)
        add_event(s, doc_id, "validate", "ok", f"Status: {doc.status}", result.timings["validate_ms"])
