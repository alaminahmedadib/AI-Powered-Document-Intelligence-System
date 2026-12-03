import hashlib
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from . import db, jobs, search
from .config import settings
from .models import Chunk, Document, ExtractedText, Invoice, ProcessingEvent, ValidationIssue
from .parsing import norm_key, parse_currency, parse_date, parse_money, to_float
from .pipeline import add_event, refresh_status, revalidate_invoice
from .processing.detect import ALLOWED_EXT
from .security import rate_limit, require_api_key, safe_filename
from .serializers import doc_summary, event_out, invoice_out, issue_out

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("docint.api")


@asynccontextmanager
async def lifespan(app):
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    if db.engine is None:
        db.init_db()
    if not settings.api_key:
        log.warning("API_KEY is not set: authentication is DISABLED (development only)")
    yield


app = FastAPI(title="Document Intelligence API", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])
api = [Depends(require_api_key), Depends(rate_limit)]


def _get_doc(s, doc_id):
    d = s.get(Document, doc_id)
    if not d:
        raise HTTPException(404, "Document not found")
    return d


def _detail(s, d):
    return {**doc_summary(d, len(d.invoices), sum(1 for i in d.issues if not i.resolved)),
            "warnings": d.warnings or [], "invoices": [invoice_out(i) for i in d.invoices],
            "issues": [issue_out(i) for i in d.issues], "events": [event_out(e) for e in d.events]}


@app.get("/api/health")
def health():
    with db.session_scope() as s:
        s.execute(select(1))
    return {"status": "ok", "queue": jobs._mode(), "embeddings": search.backend_name()}


# ---------- upload ----------
@app.post("/api/documents", status_code=202, dependencies=api)
async def upload(files: list[UploadFile] = File(...)):
    if len(files) > settings.max_files_per_request:
        raise HTTPException(413, f"Max {settings.max_files_per_request} files per request")
    results = []
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    for f in files:
        name = safe_filename(f.filename)
        ext = Path(name).suffix.lower()
        if ext not in ALLOWED_EXT:
            results.append({"filename": name, "error": f"Unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_EXT)}"})
            continue
        stored = settings.upload_dir / f"{uuid.uuid4().hex}{ext}"
        h, size, limit = hashlib.sha256(), 0, settings.max_upload_mb * 1024 * 1024
        too_big = False
        with open(stored, "wb") as out:                       # stream to disk: constant memory
            while chunk := await f.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    too_big = True
                    break
                h.update(chunk)
                out.write(chunk)
        if too_big or size == 0:
            stored.unlink(missing_ok=True)
            results.append({"filename": name, "error": "File is empty" if size == 0 else
                            f"File exceeds {settings.max_upload_mb} MB limit"})
            continue
        with db.session_scope() as s:
            d = Document(filename=name, stored_path=str(stored), size_bytes=size, sha256=h.hexdigest())
            s.add(d)
            s.flush()
            add_event(s, d.id, "upload", "ok", f"Received {name} ({size} bytes)")
            doc_id = d.id
        jobs.enqueue(doc_id)
        results.append({"id": doc_id, "filename": name, "status": "queued"})
    return {"documents": results}


# ---------- read ----------
@app.get("/api/documents", dependencies=api)
def list_documents(status: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200)):
    with db.session_scope() as s:
        q = select(Document)
        if status:
            q = q.where(Document.status == status)
        total = s.scalar(select(func.count()).select_from(q.subquery()))
        docs = s.scalars(q.order_by(Document.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
        ids = [d.id for d in docs]
        inv_counts = dict(s.execute(select(Invoice.document_id, func.count()).where(Invoice.document_id.in_(ids))
                                    .group_by(Invoice.document_id)).all()) if ids else {}
        iss_counts = dict(s.execute(select(ValidationIssue.document_id, func.count()).where(
            ValidationIssue.document_id.in_(ids), ValidationIssue.resolved.is_(False))
            .group_by(ValidationIssue.document_id)).all()) if ids else {}
        return {"total": total, "page": page, "page_size": page_size,
                "items": [doc_summary(d, inv_counts.get(d.id, 0), iss_counts.get(d.id, 0)) for d in docs]}


@app.get("/api/documents/{doc_id}", dependencies=api)
def get_document(doc_id: str):
    with db.session_scope() as s:
        return _detail(s, _get_doc(s, doc_id))


@app.get("/api/documents/{doc_id}/status", dependencies=api)
def get_status(doc_id: str):
    with db.session_scope() as s:
        d = _get_doc(s, doc_id)
        return {"id": d.id, "status": d.status, "error": d.error, "attempts": d.attempts,
                "events": [event_out(e) for e in d.events][-5:]}


@app.get("/api/documents/{doc_id}/text", dependencies=api)
def get_text(doc_id: str):
    with db.session_scope() as s:
        _get_doc(s, doc_id)
        t = s.get(ExtractedText, doc_id)
        return {"text": t.text if t else "", "pages": t.page_info if t else []}


@app.get("/api/documents/{doc_id}/file", dependencies=api)
def get_file(doc_id: str):
    with db.session_scope() as s:
        d = _get_doc(s, doc_id)
        path, name = d.stored_path, d.filename
    return FileResponse(path, filename=name)


@app.delete("/api/documents/{doc_id}", status_code=204, dependencies=api)
def delete_document(doc_id: str):
    with db.session_scope() as s:
        d = _get_doc(s, doc_id)
        Path(d.stored_path).unlink(missing_ok=True)
        s.delete(d)


# ---------- reprocess ----------
@app.post("/api/documents/{doc_id}/reprocess", status_code=202, dependencies=api)
def reprocess(doc_id: str, force: bool = False):
    with db.session_scope() as s:
        d = _get_doc(s, doc_id)
        if d.status in ("queued", "processing"):
            raise HTTPException(409, "Document is already being processed")
        if d.status != "failed" and not force:
            raise HTTPException(409, "Only failed documents can be reprocessed (use ?force=true to override; "
                                     "manual corrections will be lost)")
        if not Path(d.stored_path).exists():
            raise HTTPException(410, "Original file is no longer available")
        for rel in (d.invoices, d.issues, d.chunks):
            for row in list(rel):
                s.delete(row)
        if d.text:
            s.delete(d.text)
        d.status, d.error, d.attempts = "queued", None, 0
        add_event(s, d.id, "reprocess", "info", "Reprocessing requested")
    jobs.enqueue(doc_id)
    return {"id": doc_id, "status": "queued"}


# ---------- manual corrections ----------
class InvoiceUpdate(BaseModel):
    invoice_number: str | None = None
    invoice_date: str | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    subtotal: float | None = None
    tax: float | None = None
    total: float | None = None
    currency: str | None = None
    line_items: list[dict] | None = None


@app.patch("/api/invoices/{invoice_id}", dependencies=api)
def correct_invoice(invoice_id: int, body: InvoiceUpdate):
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(422, "No fields supplied")
    with db.session_scope() as s:
        inv = s.get(Invoice, invoice_id)
        if not inv:
            raise HTTPException(404, "Invoice not found")
        diff = []
        for k, v in changes.items():
            if k == "invoice_date" and v:
                iso, _ = parse_date(v)
                if not iso:
                    raise HTTPException(422, f"Invalid date '{v}' (use YYYY-MM-DD)")
                v = iso
            if k == "currency" and v:
                v = parse_currency(v)
                if not v:
                    raise HTTPException(422, "Unknown currency code")
            if k == "line_items" and v is not None:
                v = [{kk: (to_float(parse_money(it.get(kk))) if kk != "description" else it.get(kk))
                      for kk in ("description", "quantity", "unit_price", "amount")} for it in v]
            if isinstance(v, str):
                v = v.strip() or None
            old = getattr(inv, k)
            if old != v:
                diff.append(f"{k}: {old!r} -> {v!r}")
                setattr(inv, k, v)
                conf = dict(inv.confidence or {})
                conf[k] = 1.0                                   # human-verified
                inv.confidence = conf
        inv.supplier_key, inv.number_key = norm_key(inv.supplier_name), norm_key(inv.invoice_number) or None
        inv.corrected, inv.reviewed = True, False
        s.flush()
        revalidate_invoice(s, inv)
        s.flush()
        s.refresh(inv)
        d = s.get(Document, inv.document_id)
        s.refresh(d)
        refresh_status(s, d)
        add_event(s, d.id, "correction", "ok", f"Invoice {inv.id} corrected: " + "; ".join(diff)[:1500])
        s.flush()
        return {"invoice": invoice_out(inv), "document_status": d.status,
                "issues": [issue_out(i) for i in inv.issues]}


@app.post("/api/invoices/{invoice_id}/approve", dependencies=api)
def approve_invoice(invoice_id: int):
    """Reviewer accepts the invoice as-is: open issues are marked resolved."""
    with db.session_scope() as s:
        inv = s.get(Invoice, invoice_id)
        if not inv:
            raise HTTPException(404, "Invoice not found")
        for i in inv.issues:
            i.resolved = True
        inv.reviewed = True
        d = s.get(Document, inv.document_id)
        s.flush()
        s.refresh(d)
        refresh_status(s, d)
        add_event(s, d.id, "review", "ok", f"Invoice {inv.id} approved by reviewer")
        return {"document_status": d.status}


# ---------- search ----------
@app.get("/api/search", dependencies=api)
def search_documents(q: str | None = None, mode: str = Query("hybrid", pattern="^(keyword|semantic|hybrid)$"),
                     supplier: str | None = None, customer: str | None = None, invoice_number: str | None = None,
                     status: str | None = None, currency: str | None = None,
                     date_from: str | None = None, date_to: str | None = None,
                     min_total: float | None = None, max_total: float | None = None,
                     limit: int = Query(25, ge=1, le=100)):
    with db.session_scope() as s:
        # 1) structured filters -> candidate document ids
        iq = select(Invoice.document_id).distinct()
        for col, val in ((Invoice.supplier_name, supplier), (Invoice.customer_name, customer),
                         (Invoice.invoice_number, invoice_number)):
            if val:
                iq = iq.where(col.ilike(f"%{val}%"))
        if currency:
            iq = iq.where(Invoice.currency == currency.upper())
        if date_from:
            iq = iq.where(Invoice.invoice_date >= date_from)
        if date_to:
            iq = iq.where(Invoice.invoice_date <= date_to)
        if min_total is not None:
            iq = iq.where(Invoice.total >= min_total)
        if max_total is not None:
            iq = iq.where(Invoice.total <= max_total)
        filtered = any([supplier, customer, invoice_number, currency, date_from, date_to,
                        min_total is not None, max_total is not None])
        allowed = set(s.scalars(iq).all()) if filtered else None

        scores, why = {}, {}
        if q:
            if mode in ("keyword", "hybrid"):
                like = f"%{q}%"
                kq = select(Document.id).outerjoin(ExtractedText, ExtractedText.document_id == Document.id).outerjoin(
                    Invoice, Invoice.document_id == Document.id).where(or_(
                    Document.filename.ilike(like), ExtractedText.text.ilike(like), Invoice.supplier_name.ilike(like),
                    Invoice.customer_name.ilike(like), Invoice.invoice_number.ilike(like))).distinct().limit(500)
                for did in s.scalars(kq):
                    scores[did] = scores.get(did, 0) + 1.0
                    why[did] = "keyword"
            if mode in ("semantic", "hybrid"):
                cq = select(Chunk.id, Chunk.document_id, Chunk.embedding, Chunk.text)
                if allowed is not None:
                    cq = cq.where(Chunk.document_id.in_(allowed or {"-"}))
                rows = s.execute(cq).all()
                ranked = search.rank(q, [((r.document_id, r.text), r.embedding) for r in rows], top_k=200)
                seen = set()
                for (did, text), sc in ranked:
                    if did in seen or sc < search.min_score():
                        continue
                    seen.add(did)
                    scores[did] = scores.get(did, 0) + sc
                    why[did] = (why.get(did, "") + "+semantic").strip("+")
                    why[did + ":snip"] = text[:240]
            ids = [i for i, _ in sorted(scores.items(), key=lambda kv: -kv[1])]
            ids = [i for i in ids if allowed is None or i in allowed][:limit]
        else:
            dq = select(Document.id).order_by(Document.created_at.desc()).limit(limit)
            if allowed is not None:
                dq = dq.where(Document.id.in_(allowed or {"-"}))
            ids = list(s.scalars(dq))
        out = []
        for did in ids:
            d = s.get(Document, did)
            if not d or (status and d.status != status):
                continue
            out.append({**doc_summary(d, len(d.invoices)), "score": round(scores.get(did, 0), 4),
                        "matched_by": why.get(did), "snippet": why.get(did + ":snip"),
                        "invoices": [invoice_out(i) for i in d.invoices][:3]})
        return {"count": len(out), "mode": mode if q else "filter", "items": out}


@app.get("/api/stats", dependencies=api)
def stats():
    with db.session_scope() as s:
        by_status = dict(s.execute(select(Document.status, func.count()).group_by(Document.status)).all())
        avg_ms = s.scalar(select(func.avg(Document.processing_ms)).where(Document.processing_ms.is_not(None)))
        return {"by_status": by_status, "total": sum(by_status.values()), "avg_processing_ms": avg_ms}
