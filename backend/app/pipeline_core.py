"""DB-free pipeline: file -> text -> invoices -> validation. Used by the worker AND the evaluation script."""
import time
from dataclasses import dataclass, field

from .extraction.extractor import extract_from_processed
from .processing.detect import detect_kind
from .processing.ocr import process_image
from .processing.pdf import process_pdf
from .processing.spreadsheet import process_spreadsheet
from .processing.types import ProcessingError
from .validation import validate_invoice


@dataclass
class Analysis:
    kind: str
    processed: object
    invoices: list
    method: str
    warnings: list = field(default_factory=list)
    timings: dict = field(default_factory=dict)


def analyze_file(path):
    t0 = time.perf_counter()
    kind = detect_kind(path)
    if kind == "pdf":
        proc = process_pdf(path)
    elif kind == "image":
        proc = process_image(path)
    else:
        proc = process_spreadsheet(path, kind)
    t1 = time.perf_counter()
    invoices, method, warns = extract_from_processed(proc)
    t2 = time.perf_counter()
    for inv in invoices:
        inv["issues"] = validate_invoice(inv)
    t3 = time.perf_counter()
    if not invoices:
        warns.append("No invoice data found in this document")
    return Analysis(kind, proc, invoices, method, proc.warnings + warns,
                    {"read_ms": int((t1 - t0) * 1000), "extract_ms": int((t2 - t1) * 1000),
                     "validate_ms": int((t3 - t2) * 1000), "total_ms": int((t3 - t0) * 1000)})
