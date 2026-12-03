"""Digital-PDF text extraction with per-page OCR fallback (handles mixed / scanned PDFs)."""
import pdfplumber

from ..config import settings
from .ocr import ocr_image
from .types import Page, Processed, ProcessingError


def process_pdf(path):
    out = Processed(kind="pdf")
    try:
        pdf = pdfplumber.open(path)
    except Exception as e:
        raise ProcessingError(f"PDF is corrupted or encrypted: {e}") from e
    with pdf:
        n = len(pdf.pages)
        if n == 0:
            raise ProcessingError("PDF has no pages")
        if n > settings.max_pdf_pages:
            out.warnings.append(f"PDF has {n} pages; only the first {settings.max_pdf_pages} were processed")
            n = settings.max_pdf_pages
        for i in range(n):
            page = pdf.pages[i]                      # pages are loaded lazily -> flat memory use
            try:
                text = (page.extract_text() or "").strip()
            except Exception as e:
                text = ""
                out.warnings.append(f"Page {i + 1}: text extraction failed ({e})")
            if len(text) >= settings.min_text_chars_per_page:
                out.pages.append(Page(i + 1, text, "text"))
            else:                                     # scanned page -> render + OCR
                try:
                    img = page.to_image(resolution=settings.ocr_dpi).original
                    otext, conf = ocr_image(img)
                    out.pages.append(Page(i + 1, otext, "ocr", conf))
                    if conf < settings.ocr_low_confidence:
                        out.warnings.append(f"Page {i + 1}: low OCR confidence ({conf:.0f}/100)")
                except ProcessingError as e:
                    out.pages.append(Page(i + 1, text, "text"))
                    out.warnings.append(f"Page {i + 1}: scanned page could not be OCR'd ({e})")
                except Exception as e:
                    out.pages.append(Page(i + 1, text, "text"))
                    out.warnings.append(f"Page {i + 1}: render/OCR failed ({e})")
            page.flush_cache()
    if not any(p.text.strip() for p in out.pages):
        raise ProcessingError("No text could be extracted from the PDF")
    return out
