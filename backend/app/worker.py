"""RQ worker entrypoint:  python -m app.worker   (run several for horizontal scaling)."""
import logging

from redis import Redis
from rq import Queue, SimpleWorker

from . import db
from .config import settings

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    db.init_db()
    conn = Redis.from_url(settings.redis_url)
    SimpleWorker([Queue("docint", connection=conn)], connection=conn).work(with_scheduler=False)
