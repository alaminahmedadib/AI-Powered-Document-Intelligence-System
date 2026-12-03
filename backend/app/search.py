"""Embeddings + cosine search. Backend: sentence-transformers if installed (semantic),
otherwise a hashed bag-of-words vector (lexical fallback, zero dependencies)."""
import hashlib
import re

import numpy as np

from .config import settings

DIM_HASH = 512
_model = None
_backend = None


def _use_st():
    global _model, _backend
    if _backend:
        return _backend == "st"
    if settings.embedding_backend in ("auto", "st"):
        try:
            from sentence_transformers import SentenceTransformer
            _model = SentenceTransformer(settings.embedding_model)
            _backend = "st"
            return True
        except Exception:
            if settings.embedding_backend == "st":
                raise
    _backend = "hash"
    return False


def backend_name():
    _use_st()
    return _backend


def _hash_vec(text):
    v = np.zeros(DIM_HASH, dtype=np.float32)
    toks = re.findall(r"[a-z0-9]+", text.lower())
    for t in toks + [a + "_" + b for a, b in zip(toks, toks[1:])]:
        h = int(hashlib.md5(t.encode()).hexdigest(), 16)
        v[h % DIM_HASH] += 1.0
    n = np.linalg.norm(v)
    return v / n if n else v


def embed(texts):
    if not texts:
        return []
    if _use_st():
        arr = _model.encode(texts, normalize_embeddings=True, show_progress_bar=False, batch_size=32)
        return [a.astype(np.float32).tolist() for a in arr]
    return [_hash_vec(t).tolist() for t in texts]


def chunk_text(text, size=900, overlap=150):
    text = re.sub(r"[ \t]+", " ", text).strip()
    chunks, i = [], 0
    while i < len(text):
        chunks.append(text[i:i + size])
        i += size - overlap
    return chunks[:2000]


def rank(query, candidates, top_k=50):
    """candidates: list of (key, vector). Returns [(key, score)] best first."""
    if not candidates:
        return []
    q = np.array(embed([query])[0], dtype=np.float32)
    mat = np.array([c[1] for c in candidates], dtype=np.float32)
    scores = mat @ q
    order = np.argsort(-scores)[:top_k]
    return [(candidates[i][0], float(scores[i])) for i in order]


def min_score():
    """Similarity floor below which a chunk is not a match (model-specific)."""
    return 0.25 if _use_st() else 0.05
