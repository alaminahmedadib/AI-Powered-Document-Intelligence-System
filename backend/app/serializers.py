def iso(dt):
    return dt.isoformat() if dt else None


def doc_summary(d, inv_count=None, open_issues=None):
    return {"id": d.id, "filename": d.filename, "kind": d.kind, "size_bytes": d.size_bytes, "status": d.status,
            "error": d.error, "page_count": d.page_count, "ocr_used": d.ocr_used, "method": d.method,
            "attempts": d.attempts, "processing_ms": d.processing_ms, "created_at": iso(d.created_at),
            "updated_at": iso(d.updated_at), "invoice_count": inv_count, "open_issues": open_issues}


def invoice_out(i):
    return {"id": i.id, "document_id": i.document_id, "invoice_number": i.invoice_number,
            "invoice_date": i.invoice_date, "supplier_name": i.supplier_name, "customer_name": i.customer_name,
            "subtotal": i.subtotal, "tax": i.tax, "total": i.total, "currency": i.currency,
            "line_items": i.line_items or [], "confidence": i.confidence or {}, "notes": i.notes,
            "corrected": i.corrected, "reviewed": i.reviewed}


def issue_out(x):
    return {"id": x.id, "invoice_id": x.invoice_id, "code": x.code, "severity": x.severity,
            "field": x.field, "message": x.message, "resolved": x.resolved}


def event_out(e):
    return {"id": e.id, "stage": e.stage, "status": e.status, "message": e.message,
            "duration_ms": e.duration_ms, "created_at": iso(e.created_at)}
