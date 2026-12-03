"""Background processing: Redis/RQ in production, thread pool for local dev, inline for tests."""
import logging
from concurrent.futures import ThreadPoolExecutor

from .config import settings

log = logging.getLogger("docint.jobs")
_pool = None


def _mode():
    m = settings.queue_mode
    if m == "auto":
        return "redis" if settings.redis_url else "thread"
    return m


def enqueue(doc_id):
    """Queue a document for processing. Returns the mode used."""
    from .pipeline import process_document
    mode = _mode()
    if mode == "redis":
        from redis import Redis
        from rq import Queue, Retry
        q = Queue("docint", connection=Redis.from_url(settings.redis_url), default_timeout=3600)
        q.enqueue("app.pipeline.process_document", doc_id, job_timeout=3600, result_ttl=3600,
                  failure_ttl=86400, retry=Retry(max=2, interval=[15, 60]))
    elif mode == "thread":
        global _pool
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="docint")
        _pool.submit(_safe, process_document, doc_id)
    else:
        process_document(doc_id)
    return mode


def _safe(fn, *a):
    try:
        fn(*a)
    except Exception:
        log.exception("job failed")
