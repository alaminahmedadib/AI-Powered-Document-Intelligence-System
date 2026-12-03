"""Central configuration, read from environment variables (see .env.example)."""
import os
from pathlib import Path


def _int(name, default):
    return int(os.environ.get(name, default))


def _float(name, default):
    return float(os.environ.get(name, default))


class Settings:
    def __init__(self):
        self.database_url = os.environ.get("DATABASE_URL", "sqlite:///./data/docint.db")
        self.upload_dir = Path(os.environ.get("UPLOAD_DIR", "./data/uploads"))
        self.redis_url = os.environ.get("REDIS_URL", "")          # empty -> in-process thread pool
        self.queue_mode = os.environ.get("QUEUE_MODE", "auto")    # auto | redis | thread | inline
        self.api_key = os.environ.get("API_KEY", "")              # empty -> auth disabled (dev only)
        self.cors_origins = [o for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(",") if o]
        self.max_upload_mb = _int("MAX_UPLOAD_MB", 100)
        self.max_files_per_request = _int("MAX_FILES_PER_REQUEST", 50)
        self.max_pdf_pages = _int("MAX_PDF_PAGES", 2000)
        self.ocr_lang = os.environ.get("OCR_LANG", "eng")
        self.ocr_dpi = _int("OCR_DPI", 200)
        self.min_text_chars_per_page = _int("MIN_TEXT_CHARS_PER_PAGE", 25)
        self.ocr_low_confidence = _float("OCR_LOW_CONFIDENCE", 60.0)
        self.anthropic_api_key = os.environ.get("ANTHROPIC_API_KEY", "")
        self.anthropic_model = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
        self.llm_max_chars = _int("LLM_MAX_CHARS", 24000)
        self.llm_workers = _int("LLM_WORKERS", 4)
        self.embedding_backend = os.environ.get("EMBEDDING_BACKEND", "auto")  # auto | st | hash
        self.embedding_model = os.environ.get("EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
        self.low_confidence = _float("LOW_CONFIDENCE", 0.6)
        self.amount_tolerance = _float("AMOUNT_TOLERANCE", 0.02)
        self.date_order = os.environ.get("DATE_ORDER", "DMY")     # how to read ambiguous 03/04/2024
        self.rate_limit_per_min = _int("RATE_LIMIT_PER_MIN", 120)


settings = Settings()
