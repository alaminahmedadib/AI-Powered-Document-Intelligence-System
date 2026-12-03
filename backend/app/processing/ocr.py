"""Image OCR with preprocessing and an adaptive retry for poor-quality scans."""
from PIL import Image, ImageFilter, ImageOps, ImageSequence

from ..config import settings
from .types import Page, Processed, ProcessingError

Image.MAX_IMAGE_PIXELS = 200_000_000  # decompression-bomb guard


def _tesseract():
    try:
        import pytesseract
        pytesseract.get_tesseract_version()
        return pytesseract
    except Exception as e:  # not installed
        raise ProcessingError("OCR engine (Tesseract) is not available on this server") from e


def preprocess(img, mode="basic"):
    img = ImageOps.exif_transpose(img)
    img = img.convert("L")
    w, h = img.size
    if max(w, h) < 1600:                       # small / low-res -> upscale
        scale = 1600 / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    img = ImageOps.autocontrast(img, cutoff=1)
    if mode == "aggressive":                   # noisy / faint scans
        img = img.filter(ImageFilter.MedianFilter(3))
        img = img.point(lambda p: 255 if p > 150 else 0)
    return img


def _osd_rotate(pt, img):
    try:
        osd = pt.image_to_osd(img, output_type=pt.Output.DICT)
        angle = int(osd.get("rotate", 0))
        if angle:
            return img.rotate(-angle, expand=True, fillcolor=255)
    except Exception:
        pass
    return img


def ocr_image(img, fix_rotation=True):
    """Returns (text, mean_confidence 0-100). Tries a second preprocessing pass when confidence is low."""
    pt = _tesseract()
    best = ("", -1.0)
    for mode in ("basic", "aggressive"):
        work = preprocess(img, mode)
        if fix_rotation and mode == "basic":
            work = _osd_rotate(pt, work)
        data = pt.image_to_data(work, lang=settings.ocr_lang, config="--psm 6",
                                output_type=pt.Output.DICT)
        words, confs, lines = [], [], {}
        for i, t in enumerate(data["text"]):
            t = t.strip()
            try:
                c = float(data["conf"][i])
            except (TypeError, ValueError):
                c = -1
            if t and c >= 0:
                key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
                lines.setdefault(key, []).append(t)
                confs.append(c)
        text = "\n".join(" ".join(v) for _, v in sorted(lines.items()))
        conf = sum(confs) / len(confs) if confs else 0.0
        if conf > best[1]:
            best = (text, conf)
        if conf >= settings.ocr_low_confidence:
            break
    return best[0], max(best[1], 0.0)


def process_image(path):
    try:
        img = Image.open(path)
        frames = [f.copy() for f in ImageSequence.Iterator(img)]   # multi-page TIFF
    except Exception as e:
        raise ProcessingError(f"Image is corrupted or unreadable: {e}") from e
    out = Processed(kind="image")
    for i, frame in enumerate(frames[:500], 1):
        text, conf = ocr_image(frame)
        out.pages.append(Page(i, text, "ocr", conf))
        if conf < settings.ocr_low_confidence:
            out.warnings.append(f"Page {i}: low OCR confidence ({conf:.0f}/100)")
        if not text.strip():
            out.warnings.append(f"Page {i}: no text recognised")
    if not any(p.text.strip() for p in out.pages):
        raise ProcessingError("No readable text found in image (blank or too poor quality)")
    return out
