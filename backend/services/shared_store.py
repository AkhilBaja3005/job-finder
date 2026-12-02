"""Small key/value store that every worker process can share.

One interface, three backends:
- `MemoryStore`  one process only (tests, a single worker with no persistence needs).
- `SqliteStore`  a WAL-mode SQLite file; safe across several uvicorn workers on one host. The default.
- `RedisStore`   used when REDIS_URL is set and the `redis` package is installed; safe across hosts.

Values are JSON. Every key lives in a namespace and can carry a time-to-live. `incr` is atomic in every backend, which
is what the daily AI quota and the shared rate counters need.

Pick a backend with JOB_FINDER_STORE=memory|sqlite|redis (default: redis when REDIS_URL is set, else sqlite).
"""

import json
import os
import sqlite3
import threading
import time
from typing import Any, Optional


class SharedStore:
    def get(self, ns: str, key: str) -> Any:
        raise NotImplementedError

    def set(self, ns: str, key: str, value: Any, ttl: Optional[float] = None) -> None:
        raise NotImplementedError

    def delete(self, ns: str, key: str) -> None:
        raise NotImplementedError

    def incr(self, ns: str, key: str, amount: int = 1, ttl: Optional[float] = None) -> int:
        """Add `amount` to an integer counter and return the new total. `ttl` only applies when the counter is created."""
        raise NotImplementedError


class MemoryStore(SharedStore):
    def __init__(self):
        self._d: dict = {}
        self._lock = threading.Lock()

    def _live(self, k):
        row = self._d.get(k)
        if row and row[1] is not None and row[1] <= time.time():
            self._d.pop(k, None)
            return None
        return row

    def get(self, ns, key):
        with self._lock:
            row = self._live((ns, key))
            return None if row is None else json.loads(row[0])

    def set(self, ns, key, value, ttl=None):
        with self._lock:
            self._d[(ns, key)] = (json.dumps(value), time.time() + ttl if ttl else None)

    def delete(self, ns, key):
        with self._lock:
            self._d.pop((ns, key), None)

    def incr(self, ns, key, amount=1, ttl=None):
        with self._lock:
            row = self._live((ns, key))
            total = (int(json.loads(row[0])) if row else 0) + amount
            self._d[(ns, key)] = (json.dumps(total), row[1] if row else (time.time() + ttl if ttl else None))
            return total


class SqliteStore(SharedStore):
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._local = threading.local()
        with self._conn() as c:
            c.execute("CREATE TABLE IF NOT EXISTS kv (ns TEXT NOT NULL, k TEXT NOT NULL, v TEXT NOT NULL, exp REAL, PRIMARY KEY (ns, k))")

    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=15, isolation_level=None)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            self._local.c = c
        return c

    def get(self, ns, key):
        row = self._conn().execute("SELECT v, exp FROM kv WHERE ns=? AND k=?", (ns, key)).fetchone()
        if not row:
            return None
        if row[1] is not None and row[1] <= time.time():
            self.delete(ns, key)
            return None
        return json.loads(row[0])

    def set(self, ns, key, value, ttl=None):
        self._conn().execute("INSERT OR REPLACE INTO kv (ns, k, v, exp) VALUES (?,?,?,?)",
                             (ns, key, json.dumps(value), time.time() + ttl if ttl else None))

    def delete(self, ns, key):
        self._conn().execute("DELETE FROM kv WHERE ns=? AND k=?", (ns, key))

    def incr(self, ns, key, amount=1, ttl=None):
        c = self._conn()
        c.execute("BEGIN IMMEDIATE")                       # takes the write lock, so two workers cannot both read the old total
        try:
            row = c.execute("SELECT v, exp FROM kv WHERE ns=? AND k=?", (ns, key)).fetchone()
            if row and row[1] is not None and row[1] <= time.time():
                row = None
            total = (int(json.loads(row[0])) if row else 0) + amount
            exp = row[1] if row else (time.time() + ttl if ttl else None)
            c.execute("INSERT OR REPLACE INTO kv (ns, k, v, exp) VALUES (?,?,?,?)", (ns, key, json.dumps(total), exp))
            c.execute("COMMIT")
            return total
        except Exception:
            c.execute("ROLLBACK")
            raise

    def purge_expired(self) -> int:
        cur = self._conn().execute("DELETE FROM kv WHERE exp IS NOT NULL AND exp <= ?", (time.time(),))
        return cur.rowcount


class RedisStore(SharedStore):
    def __init__(self, url: str, client: Any = None):
        if client is None:
            import redis  # type: ignore
            client = redis.Redis.from_url(url, decode_responses=True)
        self.r = client

    @staticmethod
    def _k(ns, key):
        return f"jf:{ns}:{key}"

    def get(self, ns, key):
        v = self.r.get(self._k(ns, key))
        return None if v is None else json.loads(v)

    def set(self, ns, key, value, ttl=None):
        self.r.set(self._k(ns, key), json.dumps(value), ex=int(ttl) if ttl else None)

    def delete(self, ns, key):
        self.r.delete(self._k(ns, key))

    def incr(self, ns, key, amount=1, ttl=None):
        k = self._k(ns, key)
        total = int(self.r.incrby(k, amount))
        if ttl and total == amount:
            self.r.expire(k, int(ttl))
        return total


_store: Optional[SharedStore] = None
_store_lock = threading.Lock()


def default_path() -> str:
    try:
        from config.constants import resolve_workspace_root
    except ImportError:
        from backend.config.constants import resolve_workspace_root
    root = "/data" if os.path.exists("/data") and os.access("/data", os.W_OK) else resolve_workspace_root()
    return os.path.join(root, "data", "shared_state.db")


def build_store() -> SharedStore:
    kind = os.getenv("JOB_FINDER_STORE", "").strip().lower() or ("redis" if os.getenv("REDIS_URL") else "sqlite")
    if kind == "memory":
        return MemoryStore()
    if kind == "redis" and os.getenv("REDIS_URL"):
        try:
            return RedisStore(os.environ["REDIS_URL"])
        except Exception as exc:                            # package missing or server down: fall back, never crash the app
            print(f"[shared_store] Redis unavailable ({exc}); using the SQLite file instead.")
    try:
        return SqliteStore(default_path())
    except Exception as exc:
        print(f"[shared_store] SQLite unavailable ({exc}); using memory (not shared between workers).")
        return MemoryStore()


def get_store() -> SharedStore:
    global _store
    with _store_lock:
        if _store is None:
            _store = build_store()
        return _store


def set_store(store: Optional[SharedStore]) -> None:
    """For tests: swap the process-wide store (None resets it so the next call rebuilds from the environment)."""
    global _store
    with _store_lock:
        _store = store
