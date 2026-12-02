"""Daily AI allowance per signed-in user, counted in the shared store so every worker sees the same total.

JOB_FINDER_DAILY_AI_QUOTA is the number of AI-backed requests a user may make per UTC day (default 200, 0 = unlimited).
Requests from the local machine (the desktop app and the extension talking to 127.0.0.1) are never counted.
"""
import hashlib
import os
import time
from typing import Dict, Optional, Tuple

from services.shared_store import get_store

NS = "quota"


def daily_limit() -> int:
    try:
        return max(0, int(os.getenv("JOB_FINDER_DAILY_AI_QUOTA", "200")))
    except ValueError:
        return 200


def user_key(token: Optional[str], client_ip: str = "") -> str:
    """A stable, non-reversible id for a token (never the token itself); signed-out callers share their IP's allowance."""
    if token and token != "guest":
        return "u" + hashlib.sha256(token.encode("utf-8")).hexdigest()[:20]
    return "ip" + hashlib.sha256((client_ip or "unknown").encode("utf-8")).hexdigest()[:12]


def _day(now: Optional[float] = None) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(now if now is not None else time.time()))


def seconds_until_reset(now: Optional[float] = None) -> int:
    now = now if now is not None else time.time()
    return int(86400 - (now % 86400)) or 1


def consume(user: str, amount: int = 1, now: Optional[float] = None) -> Tuple[bool, int, int]:
    """(allowed, used_today, limit). A refused request is not counted."""
    limit = daily_limit()
    if limit == 0:
        return True, 0, 0
    used = get_store().incr(NS, f"{user}:{_day(now)}", amount, ttl=90000)
    if used > limit:
        get_store().incr(NS, f"{user}:{_day(now)}", -amount)
        return False, used - amount, limit
    return True, used, limit


def usage_today(user: str, now: Optional[float] = None) -> Dict[str, int]:
    limit = daily_limit()
    used = int(get_store().get(NS, f"{user}:{_day(now)}") or 0)
    return {"used": used, "limit": limit, "remaining": max(0, limit - used) if limit else -1}
