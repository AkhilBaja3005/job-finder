"""Background queue for slow work (LaTeX compile, scraping, tailoring) so the API answers at once.

`submit` returns a job id immediately; a small thread pool runs the work; `status` reads the job's state from the shared
store, so any worker can answer a status request. The queue is bounded: when it is full `submit` raises QueueFull and the
route answers 503 with Retry-After, which the clients already retry with backoff.

JOB_FINDER_QUEUE_WORKERS (default 2) sets how many jobs run at once per process; JOB_FINDER_QUEUE_MAX (default 30) the
number waiting or running per process. Results are kept for an hour.
"""
import os
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, Optional

from services.shared_store import get_store

NS = "jobq"
RESULT_TTL = 3600


class QueueFull(Exception):
    pass


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


_pool: Optional[ThreadPoolExecutor] = None
_lock = threading.Lock()
_active = 0


def _get_pool() -> ThreadPoolExecutor:
    global _pool
    with _lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=_env_int("JOB_FINDER_QUEUE_WORKERS", 2), thread_name_prefix="jf-queue")
        return _pool


def _save(job_id: str, record: Dict[str, Any]) -> None:
    get_store().set(NS, job_id, record, ttl=RESULT_TTL)


def submit(kind: str, owner: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
    """Queue `fn(*args, **kwargs)`. `owner` is the quota.user_key of the caller; only they can read the result."""
    global _active
    with _lock:
        if _active >= _env_int("JOB_FINDER_QUEUE_MAX", 30):
            raise QueueFull("The server is busy. Try again in a moment.")
        _active += 1
    job_id = uuid.uuid4().hex
    record = {"id": job_id, "kind": kind, "owner": owner, "status": "queued", "created": time.time(), "result": None, "error": ""}
    _save(job_id, record)

    def run() -> None:
        global _active
        try:
            _save(job_id, {**record, "status": "running", "started": time.time()})
            result = fn(*args, **kwargs)
            _save(job_id, {**record, "status": "done", "finished": time.time(), "result": result})
        except Exception as exc:
            detail = getattr(exc, "detail", None) or str(exc) or exc.__class__.__name__
            if not getattr(exc, "detail", None):
                traceback.print_exc()
            _save(job_id, {**record, "status": "error", "finished": time.time(), "error": str(detail)[:500]})
        finally:
            with _lock:
                _active = max(0, _active - 1)

    _get_pool().submit(run)
    return job_id


def status(job_id: str, owner: str) -> Optional[Dict[str, Any]]:
    """The job's state for its owner, or None (unknown, expired, or someone else's: indistinguishable on purpose)."""
    rec = get_store().get(NS, job_id)
    if not rec or rec.get("owner") != owner:
        return None
    return {k: rec.get(k) for k in ("id", "kind", "status", "result", "error", "created")}


def pending() -> int:
    with _lock:
        return _active
