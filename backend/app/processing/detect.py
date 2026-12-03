"""Detect real file type from magic bytes (never trust the extension alone)."""
from pathlib import Path

from .types import ProcessingError

ALLOWED_EXT = {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".xlsx", ".xls", ".csv"}


def detect_kind(path):
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in ALLOWED_EXT:
        raise ProcessingError(f"Unsupported file type '{ext}'")
    with open(p, "rb") as f:
        head = f.read(16)
    if not head:
        raise ProcessingError("File is empty")
    if head.startswith(b"%PDF"):
        sniff = "pdf"
    elif head.startswith(b"\x89PNG"):
        sniff = "image"
    elif head.startswith(b"\xff\xd8\xff"):
        sniff = "image"
    elif head[:4] in (b"II*\x00", b"MM\x00*"):
        sniff = "image"
    elif head.startswith(b"PK\x03\x04"):
        sniff = "xlsx"
    elif head.startswith(b"\xd0\xcf\x11\xe0"):
        sniff = "xls"
    else:
        sniff = "text"
    expected = {".pdf": "pdf", ".jpg": "image", ".jpeg": "image", ".png": "image", ".tif": "image",
                ".tiff": "image", ".xlsx": "xlsx", ".xls": "xls", ".csv": "text"}[ext]
    if sniff != expected:
        raise ProcessingError(f"File content does not match its '{ext}' extension (looks like {sniff}); "
                              "it may be corrupted or renamed")
    return {"image": "image", "text": "csv"}.get(sniff, sniff)
