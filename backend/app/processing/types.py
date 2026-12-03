from dataclasses import dataclass, field


class ProcessingError(Exception):
    """Expected, user-explainable failure (corrupted / unsupported / unreadable file)."""


@dataclass
class Page:
    number: int
    text: str
    method: str                 # "text" | "ocr" | "sheet"
    confidence: float | None = None   # OCR mean confidence 0-100


@dataclass
class Table:
    sheet: str
    columns: list
    rows: list                  # list[dict]


@dataclass
class Processed:
    kind: str
    pages: list = field(default_factory=list)
    tables: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def ocr_used(self):
        return any(p.method == "ocr" for p in self.pages)

    @property
    def full_text(self):
        return "\n\n".join(p.text for p in self.pages if p.text)
