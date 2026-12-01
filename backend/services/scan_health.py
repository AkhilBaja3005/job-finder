"""Scan health shared between the scan process and the desktop panel.

The scan runs as a separate process, so what it learns (a dead Gemini key, a LinkedIn 429 cool-down) is written to
`<workspace>/data/scan_health.json` with wall-clock times, and the panel reads it back. Every write is best effort:
health reporting must never break a scan.

Also holds the "why was this job dropped" bookkeeping: each removal gets one of a few plain reasons and the list is saved
next to the search's Excel as `dropped_jobs.json`.
"""

import json
import os
import shutil
import time
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional

DROPPED_FILE = "dropped_jobs.json"
HEALTH_FILE = "scan_health.json"
MAX_DROPPED_SAVED = 2000

# Plain reasons shown to the owner, by the stage that removed the posting.
REASON_LABELS = {
    "level": "Wrong level",
    "off_topic": "Off topic",
    "duplicate": "Duplicate",
    "closed": "Closed",
    "other": "Other",
}


def _workspace() -> str:
    try:
        from config import constants as c
    except ImportError:
        from backend.config import constants as c
    return c.resolve_workspace_root()


def health_path() -> str:
    return os.path.join(_workspace(), "data", HEALTH_FILE)


def read_health() -> Dict[str, Any]:
    try:
        with open(health_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def update_health(**fields: Any) -> None:
    try:
        path = health_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = read_health()
        data.update(fields)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except Exception:
        pass


def _hint(key: str) -> str:
    return key[-4:] if len(key) >= 6 else key


def note_gemini_dead(key: str) -> None:
    """Remember (by its last four characters, never the key) that a Gemini key answered 401/403."""
    dead = list(read_health().get("gemini_dead") or [])
    if _hint(key) not in dead:
        dead.append(_hint(key))
    update_health(gemini_dead=dead, gemini_dead_at=time.time())


def note_linkedin_cool_down(seconds: float, now: Optional[float] = None) -> None:
    now = time.time() if now is None else now
    until = max(float(read_health().get("linkedin_until") or 0), now + float(seconds))
    update_health(linkedin_until=until)


def linkedin_remaining(now: Optional[float] = None) -> int:
    """Whole seconds left of the shared LinkedIn 429 cool-down (0 when none)."""
    now = time.time() if now is None else now
    try:
        return max(0, int(round(float(read_health().get("linkedin_until") or 0) - now)))
    except (TypeError, ValueError):
        return 0


def gemini_state(keys: Iterable[str], dead_now: Iterable[str] = (), saved_dead: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """{status: ok|missing|dead, reason, live, dead}. `keys` are the configured keys, `dead_now` the keys this process
    found dead, `saved_dead` the key hints another process saved (defaults to the health file)."""
    keys = [k for k in keys if k]
    if saved_dead is None:
        saved_dead = read_health().get("gemini_dead") or []
    dead_hints = set(saved_dead) | {_hint(k) for k in dead_now}
    live = [k for k in keys if k not in set(dead_now) and _hint(k) not in dead_hints]
    if not keys:
        return {"status": "missing", "reason": "No Gemini key is set, so jobs are scored by keyword only.", "live": 0, "dead": 0}
    if not live:
        return {"status": "dead", "reason": "Every Gemini key was rejected (401/403). Jobs are scored by keyword only; replace the key in Settings.",
                "live": 0, "dead": len(keys)}
    return {"status": "ok", "reason": "", "live": len(live), "dead": len(keys) - len(live)}


def keyword_reason(state: Dict[str, Any], has_jd: bool, ai_requested: bool) -> str:
    """Why a job was scored by keyword instead of AI, in a few words for the Review table."""
    if not has_jd:
        return "no job description to analyse"
    if not ai_requested:
        return "AI scoring is off for this run"
    if state.get("status") == "missing":
        return "no Gemini key set"
    if state.get("status") == "dead":
        return "Gemini key rejected (401/403)"
    return "AI scoring did not return a result"


def free_disk_mb(path: str) -> Optional[int]:
    try:
        probe = path
        while probe and not os.path.exists(probe):
            probe = os.path.dirname(probe)
        return int(shutil.disk_usage(probe or ".").free / (1024 * 1024))
    except Exception:
        return None


# ── dropped jobs ─────────────────────────────────────────────────────────────
def reason_for(stage: str, why: str = "") -> str:
    """Map a scanner drop stage (and its explanation) to one of REASON_LABELS' keys."""
    s, w = (stage or "").lower(), (why or "").lower()
    if s in ("already tracked", "applied elsewhere", "same job, other site"):
        return "duplicate"
    if s in ("closed", "expired"):
        return "closed"
    if s == "topic/level filter":
        return "level" if (any(t in w for t in ("level", "senior", "intern/graduate", "years", "title has no"))) else "off_topic"
    if s in ("irrelevant title", "community thread"):
        return "off_topic"
    return "other"


def build_dropped(drops: Iterable[tuple]) -> List[Dict[str, str]]:
    """Scanner drops (stage, title, company, source, why) -> saved records, capped so the file stays small."""
    out = []
    for stage, title, company, source, why in drops:
        out.append({"title": title, "company": company, "source": source, "stage": stage, "why": why, "reason": reason_for(stage, why)})
        if len(out) >= MAX_DROPPED_SAVED:
            break
    return out


def count_reasons(records: Iterable[Dict[str, str]]) -> Dict[str, int]:
    c = Counter(r.get("reason") or "other" for r in records)
    return {k: c[k] for k in REASON_LABELS if c.get(k)}


def funnel_suffix(counts: Dict[str, int]) -> str:
    """'2 wrong level, 5 off topic' for the Funnel line."""
    return ", ".join(f"{n} {REASON_LABELS[k].lower()}" for k, n in counts.items())


def save_dropped(folder: str, drops: Iterable[tuple], extra: Optional[Dict[str, Any]] = None) -> Optional[str]:
    try:
        records = build_dropped(drops)
        payload = {"saved": time.strftime("%Y-%m-%d %H:%M:%S"), "counts": count_reasons(records), "dropped": records, **(extra or {})}
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, DROPPED_FILE)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        return path
    except Exception:
        return None


def load_dropped(folder: str) -> Dict[str, Any]:
    try:
        with open(os.path.join(folder, DROPPED_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {"counts": {}, "dropped": []}
    except Exception:
        return {"counts": {}, "dropped": []}
