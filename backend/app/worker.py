"""Background worker: a durable job queue on PostgreSQL (SELECT ... FOR UPDATE SKIP LOCKED).

Run in-process with the API (Worker.InProcess=true) or as separate processes:
    python -m app.worker            # scale out by starting more of these, on any host
"""
from __future__ import annotations

import logging
import os
import socket
import threading
import time
import traceback

from . import repository as repo
from .config import get_settings
from .db import connection
from .pipeline import PermanentError, process_document

log = logging.getLogger("docint.worker")


def run_one(worker_id: str = "inline") -> bool:
    """Claim and process one job. Returns False when the queue is empty."""
    settings = get_settings()
    with connection() as conn:
        job = repo.claim_job(conn, worker_id)
    if not job:
        return False
    doc_id, job_id = job["document_id"], job["id"]
    try:
        process_document(doc_id, job_id)
        with connection() as conn:
            repo.finish_job(conn, job_id, ok=True)
    except PermanentError as exc:
        log.warning("job %s permanent failure: %s", job_id, exc)
        with connection() as conn:
            repo.finish_job(conn, job_id, ok=False, error=str(exc))
            repo.set_document_state(conn, doc_id, status="failed", stage="failed", error=str(exc), progress=100)
            repo.add_event(conn, doc_id, "error", f"failed permanently: {exc}", "error", job_id=job_id)
    except Exception as exc:  # transient: retry with exponential backoff
        err = f"{type(exc).__name__}: {exc}"
        log.error("job %s failed (attempt %s/%s): %s\n%s", job_id, job["attempts"], job["max_attempts"], err,
                  traceback.format_exc())
        with connection() as conn:
            if job["attempts"] < job["max_attempts"]:
                delay = 5 * 2 ** (job["attempts"] - 1)
                repo.retry_job(conn, job_id, err, delay)
                repo.set_document_state(conn, doc_id, status="queued", stage=f"retrying in {delay}s", error=err)
                repo.add_event(conn, doc_id, "error", f"attempt {job['attempts']} failed, retry in {delay}s: {err}",
                               "warning", job_id=job_id)
            else:
                repo.finish_job(conn, job_id, ok=False, error=err)
                repo.set_document_state(conn, doc_id, status="failed", stage="failed", error=err, progress=100)
                repo.add_event(conn, doc_id, "error", f"failed after {job['attempts']} attempts: {err}", "error",
                               job_id=job_id)
    return True


def drain(max_jobs: int = 10_000) -> int:
    """Process until the queue is empty (tests / CLI)."""
    n = 0
    while n < max_jobs and run_one("drain"):
        n += 1
    return n


class WorkerPool:
    def __init__(self, concurrency: int | None = None, poll: float | None = None):
        s = get_settings()
        self.concurrency = concurrency or s.Worker.Concurrency
        self.poll = poll or s.Worker.PollSeconds
        self.stale_minutes = s.Worker.StaleLockMinutes
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def _loop(self, n: int) -> None:
        wid = f"{socket.gethostname()}-{os.getpid()}-{n}"
        while not self._stop.is_set():
            try:
                if not run_one(wid):
                    self._stop.wait(self.poll)
            except Exception:  # DB down etc. — keep the thread alive
                log.exception("worker loop error")
                self._stop.wait(5)

    def start(self) -> None:
        with connection() as conn:
            n = repo.requeue_stale_jobs(conn, self.stale_minutes)
            if n:
                log.warning("re-queued %s stale job(s)", n)
        for i in range(self.concurrency):
            t = threading.Thread(target=self._loop, args=(i,), name=f"docint-worker-{i}", daemon=True)
            t.start()
            self._threads.append(t)
        log.info("worker pool started with %s thread(s)", self.concurrency)

    def stop(self, timeout: float = 10) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    pool = WorkerPool()
    pool.start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pool.stop()


if __name__ == "__main__":
    main()
