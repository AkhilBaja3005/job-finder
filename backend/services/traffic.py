"""Traffic control: a per-client sliding-window rate limit and a few request counters for /metrics.

In memory and per process, so it protects one worker from a flood; it is not a shared quota across several workers.
Set JOB_FINDER_RATE_LIMIT=0 to switch the limit off.
"""
import os
import threading
import time
from collections import deque
from typing import Deque, Dict, Optional, Tuple

# Paths that cost money or CPU (AI calls, scraping, LaTeX, e-mail): a much lower allowance.
HEAVY_PREFIXES = (
    "/analyze_job", "/generate_", "/company_brief", "/answer_question", "/user/solve_field", "/user/generate_prompt_query",
    "/scrape_job", "/search_matching_jobs", "/compile_", "/render_html_resume", "/open_in_overleaf", "/open_original_in_overleaf",
    "/portals/scan", "/apply", "/jobs/find_recruiter", "/upload_resume", "/contact", "/send_", "/user/test_email",
    "/queue/compile", "/queue/scrape", "/queue/tailor", "/user/apply_suggestion", "/user/update_master_from_tailored", "/user/confirm_experience", "/confirm_experience",
)
# Never limited: health checks, the web app's own files.
EXEMPT_PREFIXES = ("/healthz", "/health", "/metrics", "/assets", "/backend_assets", "/output", "/favicon")

MAX_TRACKED = 20000


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def enabled() -> bool:
    return os.getenv("JOB_FINDER_RATE_LIMIT", "1").strip().lower() not in ("0", "false", "no", "off")


def classify(method: str, path: str) -> Optional[str]:
    """'heavy', 'general', or None when the request is exempt."""
    if path.startswith(EXEMPT_PREFIXES) or method in ("OPTIONS", "HEAD"):
        return None
    if path.startswith(HEAVY_PREFIXES):
        return "heavy"
    # Plain page and file reads (the web app, privacy page) are the CDN's job; only API-style calls count.
    if method == "GET" and "." in path.rsplit("/", 1)[-1]:
        return None
    return "general"


class RateLimiter:
    def __init__(self, window: float = 60.0):
        self.window = window
        self._hits: Dict[Tuple[str, str], Deque[float]] = {}
        self._lock = threading.Lock()

    def limits(self) -> Dict[str, int]:
        return {"heavy": _env_int("JOB_FINDER_RATE_HEAVY", 20), "general": _env_int("JOB_FINDER_RATE_GENERAL", 240)}

    def user_limits(self) -> Dict[str, int]:
        """Per signed-in user (token), on top of the per-IP limit; shared by every device the user is signed in on."""
        return {"heavy": _env_int("JOB_FINDER_RATE_USER_HEAVY", 40), "general": _env_int("JOB_FINDER_RATE_USER_GENERAL", 480)}

    def check_user(self, user: str, kind: str, now: Optional[float] = None) -> Tuple[bool, int]:
        return self.check("user:" + user, kind, now, limit=self.user_limits()[kind])

    def check(self, client: str, kind: str, now: Optional[float] = None, limit: Optional[int] = None) -> Tuple[bool, int]:
        """(allowed, retry_after_seconds)."""
        now = time.monotonic() if now is None else now
        limit = self.limits()[kind] if limit is None else limit
        key = (client, kind)
        with self._lock:
            if len(self._hits) > MAX_TRACKED:
                self._hits = {k: v for k, v in self._hits.items() if v and now - v[-1] < self.window}
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] >= self.window:
                q.popleft()
            if len(q) >= limit:
                return False, max(1, int(self.window - (now - q[0])) + 1)
            q.append(now)
            return True, 0


class Metrics:
    def __init__(self):
        self._lock = threading.Lock()
        self.started = time.time()
        self.total = 0
        self.by_class: Dict[str, int] = {}
        self.limited = 0
        self.in_flight = 0
        self.latency_sum = 0.0
        self.slowest = 0.0

    def begin(self) -> None:
        with self._lock:
            self.in_flight += 1

    def end(self, status: int, seconds: float) -> None:
        with self._lock:
            self.in_flight = max(0, self.in_flight - 1)
            self.total += 1
            cls = f"{status // 100}xx"
            self.by_class[cls] = self.by_class.get(cls, 0) + 1
            if status == 429:
                self.limited += 1
            self.latency_sum += seconds
            self.slowest = max(self.slowest, seconds)

    def snapshot(self) -> Dict[str, object]:
        with self._lock:
            avg = (self.latency_sum / self.total) if self.total else 0.0
            return {
                "uptime_seconds": int(time.time() - self.started), "requests": self.total, "by_status": dict(self.by_class),
                "rate_limited": self.limited, "in_flight": self.in_flight,
                "avg_ms": round(avg * 1000, 1), "slowest_ms": round(self.slowest * 1000, 1),
            }


limiter = RateLimiter()
metrics = Metrics()
