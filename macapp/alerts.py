"""Desktop alerts (real mailbox replies, jobs about to close) and the weekly error summary built from the scan logs.

Nothing here touches the network. Logs are only read, and every line that leaves this module is scrubbed by the caller's redact().
"""
from __future__ import annotations

import json
import re
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

REAL_STAGES = ("replied", "interview", "rejected", "offer")
_STAGE_TEXT = {"replied": "replied", "interview": "wants to interview you", "rejected": "sent a rejection", "offer": "made you an offer"}
STATE_FILE = "notified.json"


def _state_path(ws: Path) -> Path:
    return Path(ws) / "data" / STATE_FILE


def _load(ws: Path) -> Dict[str, Any]:
    try:
        data = json.loads(_state_path(ws).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(ws: Path, data: Dict[str, Any]) -> None:
    try:
        path = _state_path(ws)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def notify_replies(ws: Path, changes: Iterable[Dict[str, str]], send: Callable[[str, str], None]) -> int:
    """One notification for the real replies in `changes` (receipts and job alerts never reach here). Each (job, stage) once."""
    state = _load(ws)
    seen = set(state.get("replies") or [])
    fresh = []
    for c in changes:
        key = f"{c.get('url', '')}|{c.get('stage', '')}"
        if c.get("stage") in REAL_STAGES and key not in seen:
            seen.add(key)
            fresh.append(c)
    if not fresh:
        return 0
    first = fresh[0]
    company = str(first.get("company") or "A company")
    if len(fresh) == 1:
        send("Job Finder: new reply", f"{company} {_STAGE_TEXT[first['stage']]}.")
    else:
        send("Job Finder: new replies", f"{company} and {len(fresh) - 1} more replied. Open Applications.")
    state["replies"] = sorted(seen)[-500:]
    _save(ws, state)
    return len(fresh)


def notify_closing(ws: Path, rows: List[Dict[str, Any]], count_closing: Callable[..., int], send: Callable[[str, str], None],
                   today: Optional[date] = None) -> int:
    """One notification for jobs closing within 3 days, each job at most once per day."""
    today = today or date.today()
    day = today.isoformat()
    state = _load(ws)
    done = state.get("closing") if isinstance(state.get("closing"), dict) else {}
    done = {k: v for k, v in done.items() if v == day}      # yesterday's entries are forgotten
    fresh = []
    for r in rows:
        key = str(r.get("URL") or r.get("Job URL") or r.get("Link") or f"{r.get('Company', '')}|{r.get('Title') or r.get('Job Title', '')}")
        if key in done or not count_closing([r], 3, today):
            continue
        done[key] = day
        fresh.append(r)
    if not fresh:
        return 0
    label = str(fresh[0].get("Company") or "A job")
    send("Job Finder: closing soon", f"{label} closes within 3 days." if len(fresh) == 1 else f"{len(fresh)} jobs close within 3 days, including {label}.")
    state["closing"] = done
    _save(ws, state)
    return len(fresh)


def notify_followups(ws: Path, items: List[Dict[str, Any]], send: Callable[[str, str], None], today: Optional[date] = None) -> int:
    """One notification a day for applications with no reply yet (the daily run). Silent when there are none or it already spoke today."""
    if not items:
        return 0
    day = (today or date.today()).isoformat()
    state = _load(ws)
    if state.get("followups") == day:
        return 0
    from applications_tracker.followups import nudge_text
    send("Job Finder: no reply yet", nudge_text(len(items), str(items[0].get("company") or "") or None))
    state["followups"] = day
    _save(ws, state)
    return len(items)


# ── weekly error summary ─────────────────────────────────────────────────────────
CAUSES = [
    ("blocked", "Sites blocking the scraper", re.compile(r"cloudflare|circuit breaker ON|challenge triggered|HTTP Error 403|status=403", re.I),
     "Open Settings, Job site sign-ins, and sign in again, or skip the blocked site for a few days."),
    ("keys", "Gemini keys dead or rate-limited", re.compile(r"was rejected \(401/403|quota limit reached \(429\)|All candidate keys quota", re.I),
     "Check GEMINI_API_KEY in Settings: replace deleted keys and add a spare key."),
    ("linkedin", "LinkedIn cool-downs (429)", re.compile(r"linkedin[^\n]*(429|too many requests|cool)", re.I),
     "Run fewer searches a day, or wait an hour before the next LinkedIn search."),
    ("timeouts", "Timeouts", re.compile(r"timed out|timeout", re.I),
     "Check your connection; lower 'Max jobs' so each run does less."),
]
_SPECIFIC = {"blocked", "keys", "linkedin"}


def error_summary(logs: Path, now: Optional[float] = None, days: int = 7, scrub: Callable[[str], str] = lambda s: s) -> Dict[str, Any]:
    """Counts problem lines in the scan logs written in the last `days` days. Read only."""
    now = now or time.time()
    counts = {c[0]: 0 for c in CAUSES}
    files = 0
    try:
        paths = [p for p in Path(logs).glob("scan-*.log") if now - p.stat().st_mtime <= days * 86400]
    except OSError:
        paths = []
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        files += 1
        for line in text.splitlines():
            for key, _label, rx, _fix in CAUSES:
                if rx.search(line):
                    counts[key] += 1
                    if key in _SPECIFIC:
                        break               # a LinkedIn 429 is a cool-down, not a key problem or a block
    items = [{"key": k, "label": label, "count": counts[k], "fix": scrub(fix)} for k, label, _rx, fix in CAUSES if counts[k]]
    top = max(items, key=lambda i: i["count"]) if items else None
    summary = "Last 7 days: " + (", ".join(f"{i['count']} {i['label'].lower()}" for i in items) if items else "no problems in the logs") + "."
    return {"days": days, "runs": files, "items": items, "top": top, "text": scrub(summary)}
