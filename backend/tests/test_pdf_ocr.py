import pytest

from app.pipeline_core import analyze_file
from app.processing.detect import detect_kind
from app.processing.ocr import process_image
from app.processing.pdf import process_pdf
from app.processing.types import ProcessingError
from eval import synth
from tests.conftest import needs_ocr


def test_digital_pdf_text_no_ocr(tmp_path, invoice):
    p = tmp_path / "a.pdf"
    synth.write_pdf(p, [invoice])
    proc = process_pdf(p)
    assert not proc.ocr_used and invoice["invoice_number"] in proc.full_text


def test_multi_page_pdf_page_count(tmp_path, rng):
    p = tmp_path / "m.pdf"
    synth.write_pdf(p, [synth.make_invoice(rng, i) for i in range(1, 6)])
    assert len(process_pdf(p).pages) == 5


def test_multi_invoice_pdf_is_segmented(tmp_path, rng):
    invs = [synth.make_invoice(rng, i, variant=i % 3) for i in range(1, 5)]
    p = tmp_path / "m.pdf"
    synth.write_pdf(p, invs)
    res = analyze_file(p)
    assert [i["invoice_number"] for i in res.invoices] == [i["invoice_number"] for i in invs]


def test_corrupted_pdf(tmp_path):
    p = tmp_path / "c.pdf"
    p.write_bytes(b"%PDF-1.4 garbage garbage")
    with pytest.raises(ProcessingError):
        process_pdf(p)


def test_extension_content_mismatch(tmp_path):
    p = tmp_path / "x.pdf"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 50)
    with pytest.raises(ProcessingError, match="does not match"):
        detect_kind(p)


@pytest.mark.parametrize("name", ["empty.pdf", "x.exe"])
def test_empty_and_unsupported(tmp_path, name):
    p = tmp_path / name
    p.write_bytes(b"" if name.endswith("pdf") else b"MZ")
    with pytest.raises(ProcessingError):
        detect_kind(p)


@needs_ocr
def test_ocr_png_and_extraction(tmp_path, invoice):
    p = tmp_path / "s.png"
    synth.write_image(p, invoice)
    proc = process_image(p)
    assert proc.ocr_used and invoice["invoice_number"] in proc.full_text
    res = analyze_file(p)
    assert res.invoices[0]["total"] == invoice["total"]


@needs_ocr
def test_scanned_pdf_uses_ocr_fallback(tmp_path, invoice):
    img = synth.render_image(invoice).convert("RGB")
    p = tmp_path / "scan.pdf"
    img.save(p, "PDF", resolution=150)
    proc = process_pdf(p)
    assert proc.ocr_used and invoice["invoice_number"] in proc.full_text


@needs_ocr
def test_noisy_rotated_image_still_processed_and_flagged_if_unsure(tmp_path, invoice):
    p = tmp_path / "n.png"
    synth.write_image(p, invoice, noisy=True, rotate=2.0)
    res = analyze_file(p)
    assert res.invoices and res.processed.pages[0].confidence is not None


@needs_ocr
def test_blank_image_fails_gracefully(tmp_path):
    from PIL import Image
    p = tmp_path / "b.png"
    Image.new("RGB", (800, 600), "white").save(p)
    with pytest.raises(ProcessingError):
        process_image(p)


def test_truncated_image(tmp_path):
    from PIL import Image
    p = tmp_path / "t.png"
    Image.new("RGB", (800, 600), "white").save(p)
    p.write_bytes(p.read_bytes()[:60])
    with pytest.raises(ProcessingError):
        process_image(p)
