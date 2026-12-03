import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("EMBEDDING_BACKEND", "hash")      # no model download in tests
os.environ.setdefault("ANTHROPIC_API_KEY", "")           # tests never call the real LLM

from eval import synth  # noqa: E402
import random  # noqa: E402


@pytest.fixture
def rng():
    return random.Random(42)


@pytest.fixture
def invoice(rng):
    return synth.make_invoice(rng, 1, None, variant=0)


def tesseract_missing():
    import shutil
    return shutil.which("tesseract") is None


needs_ocr = pytest.mark.skipif(tesseract_missing(), reason="tesseract not installed")
