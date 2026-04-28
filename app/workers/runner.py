"""RQ worker entrypoint."""

from __future__ import annotations

import os

from redis import Redis
from rq import Queue, Worker

from app.config import settings
from app.logging_config import configure_logging, get_logger

QUEUE_NAME = "zoom-trim"


def main() -> None:
    configure_logging()
    log = get_logger("worker.runner")
    conn = Redis.from_url(settings.redis_url.get_secret_value())
    queue = Queue(QUEUE_NAME, connection=conn)
    cpu = max(1, (os.cpu_count() or 2) - 1)
    log.info("worker.start", queue=QUEUE_NAME, concurrency=cpu)
    worker = Worker([queue], connection=conn)
    worker.work(with_scheduler=True)


if __name__ == "__main__":
    main()
