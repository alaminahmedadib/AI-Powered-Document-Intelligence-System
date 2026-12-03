import hmac
import re
import time
from collections import defaultdict, deque

from fastapi import Depends, HTTPException, Request
from fastapi.security import APIKeyHeader

from .config import settings

_header = APIKeyHeader(name="X-API-Key", auto_error=False)
_hits = defaultdict(deque)


def require_api_key(key: str | None = Depends(_header)):
    """If API_KEY is configured every request must carry it (constant-time comparison)."""
    if settings.api_key and not (key and hmac.compare_digest(key, settings.api_key)):
        raise HTTPException(401, "Invalid or missing API key")


def rate_limit(request: Request):
    """Simple per-client sliding window. For multi-instance deployments use the API gateway / Redis."""
    ip = request.client.host if request.client else "unknown"
    now, q = time.time(), _hits[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= settings.rate_limit_per_min:
        raise HTTPException(429, "Too many requests")
    q.append(now)


def safe_filename(name):
    name = (name or "file").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[^A-Za-z0-9._ \-()]", "_", name).strip(". ")
    return (name or "file")[:200]
