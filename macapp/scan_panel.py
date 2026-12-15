"""
The logic behind the Job Finder Mac app: a control panel for the job scanner and the auto-apply agent.

The app never re-implements scanning. It builds a `job-finder scan ...` command from the form, runs it as a child
process, and shows the output and the tracker. Everything here works without a window, so it can be tested.
"""
from __future__ import annotations

import contextlib
import csv
import functools
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections import deque
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

import platform_support
import polish
import presubmit
import watchlist

APP_NAME = "Job Finder"
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")
PROGRESS_RE = re.compile(r"\[(\d+)/(\d+)\]")
SCAN_FUNNEL_RE = re.compile(r"\[Scan\] Funnel: (\d+) discovered, (\d+) kept")
SCAN_FOUND_RE = re.compile(r"\[Scan\] (\d+) postings discovered|Found (\d+) unique postings|Total unique postings discovered and queued: (\d+)")
SCAN_READ_RE = re.compile(r"\[Scan\]\s+\.\.\. (\d+)/(\d+) postings read|\[Scan\] Read (\d+) postings")
SCAN_ERROR_RE = re.compile(r"search error|HTTP Error [45]\d\d|warning: 4\d\d|UNAUTHENTICATED|Traceback", re.I)

API_KEYS = {"gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
PROVIDER_ORDERS = {
    "auto": None,
    "gemini": "gemini,anthropic,openai",
    "anthropic": "anthropic,gemini,openai",
    "openai": "openai,gemini,anthropic",
}


def honest_cover_letter_message(status: str, reason: str = "") -> str:
    """Return an honest status message for cover letter state."""
    st = (status or "not_generated").strip().lower()
    if st == "ready":
        return "Cover letter ready."
    if st == "not_asked":
        return "Cover letter not requested for this posting."
    if st == "skipped":
        return f"Cover letter skipped{': ' + reason if reason else '.'}"
    if st == "failed":
        return f"Cover letter generation failed{': ' + reason if reason else '.'}"
    return "Cover letter has not been generated yet."


def honest_tailoring_message(status: str, reason: str = "") -> str:
    """Return an honest status message for CV tailoring state."""
    st = (status or "not_generated").strip().lower()
    if st == "tailored":
        return "CV tailored and verified."
    if st == "not_tailored":
        return f"Not tailored (using master CV){': ' + reason if reason else '.'}"
    if st == "fallback_master":
        return f"Reverted to master CV to prevent score/keyword regression{': ' + reason if reason else '.'}"
    if st == "failed":
        return f"Tailoring failed; using master CV{': ' + reason if reason else '.'}"
    return "CV has not been tailored yet."


def revert_cv_change_in_json(cv_path: Path, change_id: str) -> tuple[bool, str]:
    """Revert a single tailored change in cv.json back to its original text."""
    if not cv_path.is_file():
        return False, "cv.json not found."
    data = json.loads(cv_path.read_text(encoding="utf-8"))
    changes = data.get("changes") or []
    target = next((c for c in changes if str(c.get("id")) == str(change_id)), None)
    if not target:
        return False, f"Change {change_id} not found."
    orig = target.get("original", "")
    sec = target.get("section", "")
    if sec == "summary":
        data["summary"] = orig
    elif sec == "experience":
        r_idx = int(target.get("role_index", 0))
        b_idx = int(target.get("bullet_index", 0))
        exp = data.get("experience") or []
        if r_idx < len(exp):
            desc = exp[r_idx].get("description") or []
            if b_idx < len(desc):
                desc[b_idx] = orig
    target["reverted"] = True
    data["edited_by_user"] = True
    cv_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return True, "Reverted change."


def check_signoff_allowed(pack_folder: Path) -> tuple[bool, str]:
    """Block Docs OK sign-off while any flagged claim, fact check, or bad link is unresolved."""
    manifest_path = pack_folder / "manifest.json"
    if not manifest_path.is_file():
        return True, ""
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return True, ""
    flags = manifest.get("unresolved_flags") or []
    if flags:
        return False, "Sign-off blocked by unresolved flags: " + ", ".join(str(f) for f in flags)
    return True, ""


def build_bulk_regen_summary(
    before_scores: Dict[str, float],
    after_scores: Dict[str, float],
) -> List[Dict[str, Any]]:
    """Build per-pack before/after delta table after bulk regeneration."""
    rows: List[Dict[str, Any]] = []
    for pack_id in sorted(set(before_scores) | set(after_scores)):
        b = float(before_scores.get(pack_id, 0.0))
        a = float(after_scores.get(pack_id, 0.0))
        delta = round(a - b, 2)
        status = "improved" if delta > 0 else "worse" if delta < 0 else "unchanged"
        rows.append({"id": pack_id, "before": b, "after": a, "delta": delta, "status": status})
    return rows


# ── folders ──────────────────────────────────────────────────────────────────────
def app_support_dir() -> Path:
    override = os.environ.get("JOB_FINDER_APP_HOME")
    return Path(override) if override else platform_support.app_support_dir(APP_NAME)


def load_app_config() -> Dict[str, Any]:
    try:
        return json.loads((app_support_dir() / "app.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def pay_range() -> Dict[str, Any]:
    """The wanted yearly pay range from app.json: {'min', 'max', 'currency'}; min and max are None when not set."""
    raw = load_app_config().get("pay_range") or {}
    def num(v):
        try:
            return int(float(v)) if v not in (None, "") and float(v) >= 0 else None
        except (TypeError, ValueError):
            return None
    cur = str(raw.get("currency") or "GBP").upper()
    return {"min": num(raw.get("min")), "max": num(raw.get("max")), "currency": cur if cur in ("GBP", "USD", "EUR") else "GBP"}


def pay_fields(salary: str) -> Dict[str, Any]:
    """pay_year (comparable yearly low, or None when unknown) and pay_tag (Below/Within/Above/'') for one job."""
    try:
        from services import job_terms
    except ImportError:
        return {"pay_year": None, "pay_tag": ""}
    want = pay_range()
    got = job_terms.pay_yearly(salary)
    return {"pay_year": got.get("lo") if got and got["currency"] == want["currency"] else None,
            "pay_tag": job_terms.pay_tag(salary, want["min"], want["max"], want["currency"])}


def save_app_config(config: Dict[str, Any]) -> None:
    home = app_support_dir()
    home.mkdir(parents=True, exist_ok=True)
    target = home / "app.json"
    target.write_text(json.dumps(config, indent=2), encoding="utf-8")
    try:
        os.chmod(target, 0o600)  # it holds the sign-in token
    except OSError:
        pass


def logs_dir() -> Path:
    """Where the app and each run write their logs: ~/Library/Logs/Job Finder (inside the app folder when that is overridden)."""
    override = os.environ.get("JOB_FINDER_APP_HOME")
    return Path(override) / "logs" if override else platform_support.logs_base(APP_NAME)


APP_PREF_KEYS = ("primary_ai", "headless", "tour_done", "dock_browser", "daily_cap", "notify", "followup_days")


def followup_days() -> int:
    """Quiet days before an application shows under "No reply yet" (default 7, kept between 3 and 60)."""
    try:
        return max(3, min(60, int(load_app_config().get("followup_days") or 7)))
    except (TypeError, ValueError):
        return 7


def load_app_prefs() -> Dict[str, Any]:
    cfg = load_app_config()
    return {"primary_ai": cfg.get("primary_ai", "auto"), "headless": bool(cfg.get("headless", False)),
            "dock_browser": bool(cfg.get("dock_browser", False)), "notify": bool(cfg.get("notify", True)), "followup_days": followup_days(),
            "tour_done": bool(cfg.get("tour_done")) or os.environ.get("JOB_FINDER_APP_SELFTEST") == "1"}


_DEMO_WS: Optional[Path] = None


def workspace_dir() -> Path:
    """Where the profile, .env, tracker and outputs live. Defaults to the app's own folder; can point at an existing
    Job Finder folder, for example the one the command line tool already uses."""
    if _DEMO_WS is not None:                      # the sample-data demo: a temporary folder, never the real one
        return _DEMO_WS
    chosen = load_app_config().get("workspace")
    if chosen and Path(chosen).is_dir():
        return Path(chosen)
    return app_support_dir()


# ── profile and preferences ─────────────────────────────────────────────────────
def profile_path(ws: Path) -> Path:
    nested = ws / "backend" / "config" / "candidate_profile.json"
    return nested if nested.exists() else ws / "candidate_profile.json"


def _split(text: Any) -> List[str]:
    if isinstance(text, list):
        return [str(t).strip() for t in text if str(t).strip()]
    return [t.strip() for t in re.split(r"[,\n]", str(text or "")) if t.strip()]


def read_preferences(ws: Path) -> Dict[str, Any]:
    path = profile_path(ws)
    data: Dict[str, Any] = {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    prefs = data.get("search_preferences") or {}
    candidate = data.get("candidate") or {}
    locations = _split(prefs.get("target_locations"))
    return {
        "profile_exists": bool(data),
        "profile_path": str(path),
        "candidate_name": candidate.get("name") or "",
        "topics": _split(prefs.get("target_topics")),
        "level": str(prefs.get("level") or "all"),
        "roles": _split(prefs.get("target_roles")),
        "location": locations[0] if locations else "",
        "timeframe": str(prefs.get("timeframe") or "24h"),
        "min_ats": prefs.get("min_ats_score_threshold", 65),
        "title_keywords": _split(prefs.get("required_title_keywords")),
        "skip_portals": _split(prefs.get("skip_portals")),
    }


def write_preferences(ws: Path, form: Dict[str, Any]) -> None:
    """Saves the scan settings into the profile's search_preferences, leaving everything else in the file as it is."""
    path = profile_path(ws)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    prefs = data.setdefault("search_preferences", {})
    topics = _split(form.get("topics"))
    if "topics" in form:
        prefs["target_topics"] = topics
    if form.get("level"):
        prefs["level"] = str(form["level"])
    roles = _split(form.get("roles"))
    if roles:
        prefs["target_roles"] = roles
    location = str(form.get("location") or "").strip()
    if location:
        rest = [loc for loc in _split(prefs.get("target_locations"))[1:]]
        prefs["target_locations"] = [location] + rest
    if form.get("timeframe"):
        prefs["timeframe"] = str(form["timeframe"])
    try:
        prefs["min_ats_score_threshold"] = int(form.get("min_ats"))
    except (TypeError, ValueError):
        pass
    prefs["required_title_keywords"] = _split(form.get("title_keywords"))
    prefs["skip_portals"] = _split(form.get("skip_portals"))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


# ── .env ─────────────────────────────────────────────────────────────────────────
def read_env(ws: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    try:
        for line in (ws / ".env").read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip("\"'")
    except OSError:
        pass
    return values


def write_env_value(ws: Path, key: str, value: str) -> None:
    path = ws / ".env"
    lines: List[str] = []
    if path.exists():
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines(keepends=True) if not re.match(rf"\s*{re.escape(key)}\s*=", ln)]
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    lines.append(f'{key}="{value}"\n')
    ws.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(lines), encoding="utf-8")
    os.chmod(path, 0o600)


# ── job profiles (docs/handoff/JOB_PROFILES_DESIGN.md) ──────────────────────────
def _profile_candidate(ws: Path) -> Dict[str, Any]:
    try:
        return json.loads(profile_path(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def profiles_list(ws: Path) -> Dict[str, Any]:
    try:
        with _workspace_root(ws):
            from services import profiles
            data = profiles.load()
        return {"ok": True, "active": data["active"], "profiles": data["profiles"]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}


def profiles_save(ws: Path, form: Dict[str, Any]) -> Dict[str, Any]:
    try:
        form = dict(form or {})
        path = str(form.get("resume_path") or "").strip()
        if path and not Path(path).expanduser().is_file():
            return {"ok": False, "error": "That resume file does not exist."}
        with _workspace_root(ws):
            from services import profiles
            saved = profiles.save(form)
            if saved["id"] == profiles.active_id():                 # editing the active profile applies at once
                _apply_profile(ws, saved, None)
        return {"ok": True, "profile": saved, **profiles_list(ws)}
    except (ValueError, KeyError) as exc:
        return {"ok": False, "error": str(exc.args[0] if exc.args else exc)}


def profiles_switch(ws: Path, profile_id: str) -> Dict[str, Any]:
    try:
        cand = _profile_candidate(ws)
        prefs = cand.get("search_preferences") or {}
        with _workspace_root(ws):
            from services import profiles
            old, new = profiles.switch(str(profile_id or ""), read_env(ws).get("MASTER_RESUME_PATH", ""), _split(prefs.get("target_roles")))
            _apply_profile(ws, new, old)
        return {"ok": True, **profiles_list(ws)}
    except KeyError as exc:
        return {"ok": False, "error": str(exc.args[0] if exc.args else exc)}


def _apply_profile(ws: Path, new: Dict[str, Any], old: Optional[Dict[str, Any]]) -> None:
    """Point the CV file, target roles and approved headline at `new`. Empty fields leave the current value alone."""
    if new.get("resume_path"):
        write_env_value(ws, "MASTER_RESUME_PATH", new["resume_path"])
    path = profile_path(ws)
    data = _profile_candidate(ws)
    if not data:
        return
    if new.get("roles"):
        data.setdefault("search_preferences", {})["target_roles"] = list(new["roles"])
    cand = data.setdefault("candidate", {})
    heads = [h for h in (cand.get("approved_headlines") or []) if h != (old or {}).get("headline")]
    if new.get("headline") and new["headline"] not in heads:
        heads.append(new["headline"])               # the owner's own typed words, same list cv_tailor already trusts
    if heads or "approved_headlines" in cand:
        cand["approved_headlines"] = heads
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


@contextlib.contextmanager
def _workspace_root(ws: Path):
    prev = os.environ.get("JOB_FINDER_ROOT")
    os.environ["JOB_FINDER_ROOT"] = str(ws)
    try:
        yield
    finally:
        if prev is None:
            os.environ.pop("JOB_FINDER_ROOT", None)
        else:
            os.environ["JOB_FINDER_ROOT"] = prev


def key_status(ws: Path) -> Dict[str, Dict[str, Any]]:
    env = read_env(ws)
    status = {}
    for name, var in API_KEYS.items():
        value = env.get(var, "")
        status[name] = {"set": bool(value), "hint": value[-4:] if len(value) > 8 else ""}
    return status


def _health_env(ws: Path):
    prev = os.environ.get("JOB_FINDER_ROOT")
    os.environ["JOB_FINDER_ROOT"] = str(ws)
    return prev


def live_health(ws: Path, running: bool = False) -> Dict[str, Any]:
    """What the scan process learned: seconds left of the LinkedIn 429 cool-down and the Gemini key state (cheap file read)."""
    prev = _health_env(ws)
    try:
        from services import scan_health
        gem = scan_health.gemini_state(
            [part.strip() for k, val in read_env(ws).items() if k.startswith("GEMINI_API_KEY") for part in val.split(",") if part.strip()],
            saved_dead=scan_health.read_health().get("gemini_dead") or [])
        return {"linkedin_wait": scan_health.linkedin_remaining() if running else 0, "gemini": gem}
    except Exception:
        return {"linkedin_wait": 0, "gemini": {"status": "ok", "reason": "", "live": 0, "dead": 0}}
    finally:
        if prev is None:
            os.environ.pop("JOB_FINDER_ROOT", None)
        else:
            os.environ["JOB_FINDER_ROOT"] = prev


def preflight_report(ws: Path, chrome_running: bool = False) -> Dict[str, Any]:
    """Pre-scan checks: Chrome sign-ins, Gemini key, LinkedIn cool-down, tab limit, free disk. Informs only, blocks nothing.
    Each item is {id, label, level: ok|warn|bad, detail}."""
    items: List[Dict[str, str]] = []

    def add(id_: str, label: str, level: str, detail: str) -> None:
        items.append({"id": id_, "label": label, "level": level, "detail": detail})

    health = live_health(ws, True)
    gem = health["gemini"]
    add("gemini", "Gemini key", "ok" if gem["status"] == "ok" else "bad" if gem["status"] == "dead" else "warn",
        f"{gem['live']} live key(s)" + (f", {gem['dead']} rejected" if gem.get("dead") else "") if gem["status"] == "ok" else gem["reason"])
    wait = health["linkedin_wait"]
    add("linkedin", "LinkedIn rate limit", "warn" if wait else "ok",
        f"LinkedIn asked us to slow down. Searches resume in about {wait}s." if wait else "No cool-down active.")
    logins = chrome_logins(ws)
    add("chrome", "Chrome logins", "ok" if logins["signed_in"] else "warn", logins["detail"])
    try:
        tabs = int(os.getenv("JOB_FINDER_MAX_TABS", "40"))
    except ValueError:
        tabs = 40
    add("tabs", "Tab limit", "ok", f"A fresh Chrome window starts after {tabs} tabs (JOB_FINDER_MAX_TABS).")
    free = free_disk_mb(ws)
    add("disk", "Free disk space", "ok" if free is None or free >= 2048 else "warn" if free >= 500 else "bad",
        "Unknown." if free is None else f"{free / 1024:.1f} GB free." if free >= 1024 else f"{free} MB free.")
    return {"ok": True, "items": items, "worst": "bad" if any(i["level"] == "bad" for i in items) else "warn" if any(i["level"] == "warn" for i in items) else "ok"}


def free_disk_mb(path: Path) -> Optional[int]:
    try:
        from services import scan_health
        return scan_health.free_disk_mb(str(path))
    except Exception:
        return None


# Cookie names that mean "signed in" on the sites a scan needs. Only the names are read, never the values.
LOGIN_COOKIES = {
    "LinkedIn": ("linkedin.com", ("li_at",)),
    "Google": ("google.com", ("SID", "SAPISID", "__Secure-1PSID")),
    "Workday": ("myworkdayjobs.com", ("PLAY_SESSION", "wd-browser-id", "CALYPSOSESSION")),
    "Indeed": ("indeed.com", ("CTK", "PPID", "SOCK")),
}


def _scan_profile_dirs(ws: Path) -> List[Path]:
    """Folders that can hold the scan browser's profile: the one the scan itself uses first, then guesses."""
    session = Path("user_data") / "browser_use_chrome_session"
    dirs: List[Path] = [ws / session]          # where the app keeps it now (browser_use_agent._chrome_profile_dir with JOB_FINDER_ROOT)
    try:
        import services
        dirs.append(Path(list(services.__path__)[0]).resolve().parent / session)   # the backend the app runs: same as browser_use_agent._chrome_profile_dir(0)
    except Exception:
        pass
    try:                                       # the packaged app's own folder, where older versions kept it
        dirs.append(Path(sys.executable).resolve().parent.parent / "Frameworks" / "backend" / session)
    except Exception:
        pass
    dirs += [Path(__file__).resolve().parent.parent / "backend" / session, Path(__file__).resolve().parent / "backend" / session, ws / "backend" / session, ws / session]
    out: List[Path] = []
    for d in dirs:
        if d not in out:
            out.append(d)
    return out


def _cookie_sites(cookies_file: Path) -> List[str]:
    """Sites with a sign-in cookie in this Chrome Cookies database (a copy is read, so a running Chrome does not block it)."""
    import sqlite3
    import tempfile
    sites: List[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "Cookies"
        shutil.copyfile(cookies_file, copy)
        con = sqlite3.connect(f"file:{copy}?mode=ro", uri=True)
        try:
            for label, (domain, names) in LOGIN_COOKIES.items():
                marks = ",".join("?" for _ in names)
                row = con.execute(f"SELECT 1 FROM cookies WHERE host_key LIKE ? AND name IN ({marks}) LIMIT 1", (f"%{domain}", *names)).fetchone()
                if row:
                    sites.append(label)
        finally:
            con.close()
    return sites


SIGN_IN_PAGES = {
    "linkedin": "https://www.linkedin.com/login",
    "google": "https://accounts.google.com/",
    "indeed": "https://secure.indeed.com/auth",
}


def open_in_scan_browser(ws: Path, site: str) -> Dict[str, Any]:
    """Open a sign-in page in the scan's own Chrome (started if it is not running) so the owner can sign in once.
    It is the same Chrome and profile a scan uses, so the sign-in is kept. Never types anything for the owner."""
    url = SIGN_IN_PAGES.get(str(site or "").lower())
    if not url:
        return {"ok": False, "error": "Unknown site."}
    prev = os.environ.get("JOB_FINDER_ROOT")
    os.environ["JOB_FINDER_ROOT"] = str(ws)
    try:
        from services import browser_use_agent as bua
        cdp = bua.ensure_persistent_browser(headless=False)
        try:
            req = urllib.request.Request(f"{cdp}/json/new?{urllib.parse.quote(url, safe=':/?=&')}", method="PUT")
            urllib.request.urlopen(req, timeout=5).read()
        except Exception:
            urllib.request.urlopen(f"{cdp}/json/new?{urllib.parse.quote(url, safe=':/?=&')}", timeout=5).read()   # older Chrome: GET
        return {"ok": True, "url": url}
    except Exception as e:  # noqa: BLE001 - Chrome missing, port busy, ...
        return {"ok": False, "error": f"Could not open the scan browser ({type(e).__name__}). Is Google Chrome installed?"}
    finally:
        if prev is None:
            os.environ.pop("JOB_FINDER_ROOT", None)
        else:
            os.environ["JOB_FINDER_ROOT"] = prev


def chrome_logins(ws: Path) -> Dict[str, Any]:
    """Which sites the scan's Chrome profile is signed in to. Looks at cookie names only; falls back to a size check."""
    found: List[str] = []
    has_cookies = False
    for base in _scan_profile_dirs(ws):
        if not base.is_dir():
            continue
        for profile in [base / "Default", *sorted(base.glob("Profile *"))]:
            for cookies in (profile / "Network" / "Cookies", profile / "Cookies"):
                try:
                    if not cookies.is_file():
                        continue
                    has_cookies = has_cookies or cookies.stat().st_size > 20000
                    found += [x for x in _cookie_sites(cookies) if x not in found]
                except Exception:
                    continue
    if found:
        return {"signed_in": True, "sites": found, "detail": "Signed in to " + ", ".join(found) + " in the scan browser."}
    if has_cookies:
        return {"signed_in": False, "sites": [], "detail": "The scan browser has cookies but no LinkedIn, Google, Workday or Indeed sign-in. Sign in once in the scan browser (it opens on the first run), then check again."}
    return {"signed_in": False, "sites": [], "detail": "No saved sign-ins found in the scan browser. Sites that need a login (LinkedIn, Workday) may return fewer jobs."}


def portal_password_status(ws: Path) -> Dict[str, Any]:
    value = read_env(ws).get("PORTALS_PASSWORD", "")
    return {"set": bool(value), "hint": value[-4:] if len(value) > 8 else ""}


def boards_status(ws: Path) -> Dict[str, Any]:
    data_dir = ws / "data"
    db = data_dir / "board_index.db"
    lock = data_dir / ".boards_refresh.lock"
    prog_file = data_dir / ".boards_progress.json"
    indexing = False
    done, total = 0, 0
    try:
        if lock.is_file() and (time.time() - lock.stat().st_mtime) < 1800:
            indexing = True
    except OSError:
        pass
    try:
        if prog_file.is_file() and (time.time() - prog_file.stat().st_mtime) < 1800:
            pdata = json.loads(prog_file.read_text(encoding="utf-8"))
            done = int(pdata.get("done") or 0)
            total = int(pdata.get("total") or 0)
            if total > 0:
                indexing = True
    except (OSError, ValueError, TypeError):
        pass
    if not db.is_file():
        return {"ready": False, "updated": "", "indexing": indexing, "done": done, "total": total}
    try:
        import datetime as _dt
        ts = _dt.datetime.fromtimestamp(db.stat().st_mtime).strftime("%Y-%m-%d")
        return {"ready": True, "updated": ts, "indexing": indexing, "done": done, "total": total}
    except OSError:
        return {"ready": False, "updated": "", "indexing": indexing, "done": done, "total": total}


def known_search(name: Any) -> str:
    """The saved search of this name if it exists in the current workspace, else "" (call inside the workspace's environment).
    The form can remember a name from another folder or from a search that was deleted; passing it on makes the command fail."""
    name = str(name or "").strip()
    if not name:
        return ""
    try:
        from services import searches
        searches.get(name)
        return name
    except KeyError:
        return ""
    except Exception:
        return ""


# ── the scan command ─────────────────────────────────────────────────────────────
def build_scan_args(options: Dict[str, Any]) -> List[str]:
    """The arguments after `job-finder` for one run. A scan only searches and saves to the Excel: it never applies.
    `mode: "practice"` (or the old name `dry_run`) adds --dry-run (search and filter only, nothing written).
    The old mode `auto_apply` is a normal saving scan, because `scan` no longer applies."""
    args = ["scan"]
    if options.get("mode") in ("practice", "dry_run"):
        args.append("--dry-run")
    topic = str(options.get("topic") or "").strip()
    if topic:
        args += ["--topic", topic]
    level = str(options.get("level") or "").strip().lower()
    if level in ("intern", "graduate", "experienced", "all"):
        args += ["--level", level]
    for flag, key in (("--search", "search"), ("--into", "into")):
        if str(options.get(key) or "").strip():
            args += [flag, str(options[key]).strip()]
    for flag, key in (("--limit", "limit"), ("--min-ats", "min_ats")):
        try:
            value = int(options.get(key))
            if key == "min_ats" or value > 0:
                args += [flag, str(value)]
        except (TypeError, ValueError):
            pass
    for flag, key in (("--timeframe", "timeframe"), ("--location", "location")):
        if str(options.get(key) or "").strip():
            args += [flag, str(options[key]).strip()]
    skip = ",".join(_split(options.get("skip_portals")))
    if skip:
        args += ["--skip-portals", skip]
    if options.get("headless"):
        args.append("--headless")
    if options.get("score_all"):
        args.append("--score-all")
    if options.get("sponsor_only"):
        args.append("--sponsor-only")
    return args


def build_apply_args(options: Dict[str, Any]) -> List[str]:
    """The arguments after `job-finder` for an apply run over the approved, signed-off queue. It is a preview (fills the
    form, never submits) unless `mode` is "submit" or "real", which adds --submit and --yes (the app already asked)."""
    args = ["apply"]
    if str(options.get("search") or "").strip():
        args += ["--search", str(options["search"]).strip()]
    if options.get("mode") in ("submit", "real"):
        args += ["--submit", "--yes"]
    try:
        limit = int(options.get("limit"))
        if limit > 0:
            args += ["--limit", str(limit)]
    except (TypeError, ValueError):
        pass
    if options.get("headless"):
        args.append("--headless")
    if options.get("score_all"):
        args.append("--score-all")
    if options.get("sponsor_only"):
        args.append("--sponsor-only")
    return args


def build_run_env(options: Dict[str, Any], workspace: Path, base: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = dict(base if base is not None else os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["JOB_FINDER_ROOT"] = str(workspace)
    order = PROVIDER_ORDERS.get(str(options.get("primary_ai") or "auto"))
    if order:
        env["BROWSER_USE_PROVIDERS"] = order
    return env


def count_progress(lines: List[str]) -> Dict[str, int]:
    """Totals shown above the log, read from the scanner's own messages.

    Apply and prepare runs use "[3/26]" lines. A scan reports in its own lines, so for a scan:
    found = postings discovered, skipped = dropped by the filters, position = postings read so far,
    kept = what is left to read after the filters, needs_review = errors seen (rate limits, bad keys)."""
    counts = {"found": 0, "position": 0, "submitted": 0, "needs_review": 0, "skipped": 0, "kept": 0}
    errors = 0
    for line in lines:
        m = PROGRESS_RE.search(line)
        if m:
            counts["position"], counts["found"] = int(m.group(1)), int(m.group(2))
        f = SCAN_FUNNEL_RE.search(line)
        if f:
            counts["found"], counts["kept"] = int(f.group(1)), int(f.group(2))
            counts["skipped"] = counts["found"] - counts["kept"]
            continue
        d = SCAN_FOUND_RE.search(line)
        if d:
            counts["found"] = max(counts["found"], int(next(g for g in d.groups() if g)))
            continue
        r = SCAN_READ_RE.search(line)
        if r:
            counts["position"] = int(r.group(1) or r.group(3))
            continue
        if "verified & submitted successfully" in line:
            counts["submitted"] += 1
        elif "Submission verification failed" in line:
            counts["needs_review"] += 1
        elif "Skipping" in line and not counts["kept"]:
            counts["skipped"] += 1
        if SCAN_ERROR_RE.search(line):
            errors += 1
    counts["needs_review"] += errors
    return counts


# ── the page scraper's browser ───────────────────────────────────────────────────
def browsers_dir() -> Path:
    return Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or app_support_dir() / "browsers")


def browser_ready() -> bool:
    """True once Playwright has finished installing its Chromium. It writes INSTALLATION_COMPLETE in each finished folder."""
    root = browsers_dir()
    return any(root.glob("chromium*/INSTALLATION_COMPLETE")) if root.is_dir() else False


# ── running a scan ───────────────────────────────────────────────────────────────
class ScanRunner:
    """One child process at a time, with its output kept in memory for the window to read."""

    def __init__(self, launcher: List[str]):
        self._launcher = launcher
        self._lines: Deque[str] = deque(maxlen=5000)
        self._dropped = 0
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._exit_code: Optional[int] = None
        self._title = ""
        self._logfile: Any = None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self, args: List[str], env: Dict[str, str], cwd: Path, title: str = "scan") -> Dict[str, Any]:
        with self._lock:
            if self.running:
                return {"ok": False, "error": "A run is already in progress."}
            if title in ("scan", "apply", "prepare"):
                other = _other_run_holder(cwd)
                if other:
                    return {"ok": False, "error": "Another Job Finder run is already going (a scheduled run, or a second window). Wait for it to finish, then try again."}
            self._lines.clear()
            self._dropped = 0
            self._exit_code = None
            self._title = title
            try:
                directory = logs_dir()
                directory.mkdir(parents=True, exist_ok=True)
                prune_logs(directory)
                self._logfile = open(directory / f"scan-{time.strftime('%Y%m%d-%H%M%S')}-{title}.log", "w", encoding="utf-8")
            except OSError:
                self._logfile = None
            try:
                group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if platform_support.IS_WINDOWS else {"start_new_session": True}
                self._proc = subprocess.Popen(
                    self._launcher + args, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, bufsize=1, errors="replace", **group,
                )
            except OSError as exc:
                return {"ok": False, "error": f"Could not start: {exc}"}
            threading.Thread(target=self._pump, args=(self._proc,), daemon=True).start()
        return {"ok": True}

    def _pump(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = ANSI_RE.sub("", raw.rstrip("\n")).replace("\r", "")
            if line.strip():
                if self._logfile:
                    try:
                        self._logfile.write(line + "\n")
                        self._logfile.flush()
                    except (OSError, ValueError):
                        pass
                with self._lock:
                    if len(self._lines) == self._lines.maxlen:
                        self._dropped += 1
                    self._lines.append(line)
        self._exit_code = proc.wait()
        if self._logfile:
            try:
                self._logfile.close()
            except OSError:
                pass

    def add_line(self, text: str) -> None:
        with self._lock:
            self._lines.append(text)

    def stop(self) -> Dict[str, Any]:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return {"ok": True, "message": "Nothing is running."}
        try:
            if platform_support.IS_WINDOWS:  # kills the process and everything it started
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], check=False, capture_output=True)
            else:
                os.killpg(proc.pid, signal.SIGTERM)
                for _ in range(50):
                    if proc.poll() is not None:
                        break
                    time.sleep(0.1)
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        with self._lock:
            self._lines.append("— Stopped. The browser window the agent opened stays open; close it when you are done. —")
        return {"ok": True}

    def poll(self, offset: int = 0) -> Dict[str, Any]:
        with self._lock:
            lines = list(self._lines)
            dropped = self._dropped
        start = max(0, offset - dropped)
        return {
            "lines": lines[start:], "next": dropped + len(lines), "running": self.running,
            "exit_code": self._exit_code, "counts": count_progress(lines), "title": self._title,
        }


# ── profile: what is missing, and importing a ready-made file ───────────────────
# (section, field, label, why it matters, needed for a good first run)
PROFILE_FIELDS = (
    ("candidate", "name", "Full name", "Goes on every application.", True),
    ("candidate", "email", "Email", "Used for the application and the confirmation email.", True),
    ("candidate", "phone", "Phone", "Most forms require it.", True),
    ("candidate", "location", "Location", "City and country. Forms ask where you live.", True),
    ("candidate", "work_authorization", "Work authorisation", "Right-to-work questions are on almost every form. The agent will not guess.", True),
    ("candidate", "requires_sponsorship", "Needs visa sponsorship", "Yes or no. Asked on most forms.", True),
    ("candidate", "experience_summary", "Short summary", "Used for cover letters and 'tell us about yourself' boxes.", True),
    ("candidate", "work_experience", "Work experience", "Roles, companies and dates.", True),
    ("candidate", "education", "Education", "Degrees, schools and dates.", True),
    ("candidate", "core_skills", "Skills", "Used to score jobs and fill skill boxes.", True),
    ("candidate", "notice_period", "Notice period", "Asked on most forms. Without it the agent would say you can start immediately.", True),
    ("candidate", "linkedin", "LinkedIn link", "Many forms have a LinkedIn field.", False),
    ("candidate", "github", "GitHub link", "Asked on engineering roles.", False),
    ("search_preferences", "target_roles", "Roles to search", "What the scan looks for. You can also set it on the Run page.", True),
    ("search_preferences", "target_locations", "Locations to search", "Where the scan looks.", True),
)


def scored_reason(row: Dict[str, Any]) -> str:
    """Why a row was scored by keyword (or estimated) instead of AI, read from its Notes; "" for AI-scored rows."""
    if str(row.get("Scored By") or "") == "AI":
        return ""
    m = re.search(r"keyword engine \((.+)\)\s*$", str(row.get("Notes") or ""))
    if m:
        return m.group(1)
    return "listing only, no job description" if str(row.get("Scored By") or "") == "Listing estimate" else ""


def _filled(value: Any) -> bool:
    if isinstance(value, bool):
        return True  # False is a real answer for "needs sponsorship"
    if isinstance(value, (list, dict, str)):
        return bool(value) and not (isinstance(value, str) and not value.strip())
    return value is not None


def profile_check(ws: Path) -> Dict[str, Any]:
    """Which profile fields are still empty. Needed ones first."""
    try:
        data = json.loads(profile_path(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"exists": False, "missing": [], "filled": 0, "total": len(PROFILE_FIELDS)}
    missing = []
    for section, field, label, why, needed in PROFILE_FIELDS:
        if not _filled((data.get(section) or {}).get(field)):
            missing.append({"section": section, "field": field, "label": label, "why": why, "needed": needed})
    missing.sort(key=lambda m: not m["needed"])
    return {"exists": True, "missing": missing, "filled": len(PROFILE_FIELDS) - len(missing), "total": len(PROFILE_FIELDS)}


def import_profile_file(ws: Path, source: Path) -> Dict[str, Any]:
    """Copies a candidate_profile.json into the folder. Checks it first and keeps the old one as a backup."""
    try:
        if source.stat().st_size > 2_000_000:
            return {"ok": False, "error": "That file is too large to be a profile."}
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "error": "That file is not valid JSON."}
    if not isinstance(data, dict) or not isinstance(data.get("candidate"), dict):
        return {"ok": False, "error": "This does not look like a Job Finder profile. It needs a \"candidate\" section."}
    if not isinstance(data.get("search_preferences", {}), dict):
        return {"ok": False, "error": "The \"search_preferences\" section must be an object."}
    target = profile_path(ws)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.copy2(target, target.with_name(target.name + ".bak"))
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return {"ok": True, "name": str((data.get("candidate") or {}).get("name") or ""), "check": profile_check(ws)}


# ── job-finder.space (sync code) ─────────────────────────────────────────────────
DEFAULT_SERVER = "https://abaja-job-finder.hf.space"
LEGACY_SYNC_VARS = ("JOB_FINDER_SYNC_CODE", "JOB_FINDER_SYNC_EMAIL")   # older versions kept a sync code here; signing out clears it
SESSION_GRACE_SECONDS = 7 * 24 * 3600        # how long a past check lets the app open when job-finder.space cannot be reached
SESSION_CHECK_SECONDS = 600
_cloud_cache: Dict[str, Any] = {}


def server_url(ws: Path) -> str:
    url = (read_env(ws).get("JOB_FINDER_SERVER_URL") or DEFAULT_SERVER).rstrip("/")
    parsed = urllib.parse.urlparse(url)
    local = parsed.hostname in ("localhost", "127.0.0.1")
    return url if parsed.scheme == "https" or (parsed.scheme == "http" and local) else DEFAULT_SERVER  # never send the code in clear text


def account_token(ws: Optional[Path] = None) -> str:
    return str((load_app_config().get("account") or {}).get("token") or "").strip()


def account_secret(ws: Optional[Path] = None) -> str:
    """What the app sends to the server: the Google sign-in token. There is no other way in."""
    return account_token(ws)


def account_email(ws: Optional[Path] = None) -> str:
    return str((load_app_config().get("account") or {}).get("email") or "")


def account_kind(ws: Optional[Path] = None) -> str:
    return "google" if account_token(ws) else ""


def _store_account(token: str, email: str) -> None:
    cfg = load_app_config()
    if token:
        cfg["account"] = {"token": token, "email": email}
    else:
        cfg.pop("account", None)
        cfg.pop("session_verified", None)
    save_app_config(cfg)


def _server_request(ws: Path, code: Optional[str], path: str, method: str = "GET", body: Any = None, timeout: float = 20.0, email: Optional[str] = None) -> Any:
    headers = {"Content-Type": "application/json", "User-Agent": "Job-Finder-App"}
    if code:
        headers["Authorization"] = f"Bearer {code}"
        given = email if email is not None else account_email(ws)
        if given:
            headers["X-Account-Email"] = given
    request = urllib.request.Request(
        server_url(ws) + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers=headers,
    )
    for attempt, delay in enumerate(BUSY_RETRY_DELAYS + (None,)):
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=_ssl_context()) as resp:
                raw = resp.read()
            return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 503) or delay is None:
                raise
            try:
                wait = max(delay, float(exc.headers.get("Retry-After") or 0)) if exc.headers else delay
            except (TypeError, ValueError):
                wait = delay
            _busy_sleep(min(wait, 10.0))          # the server is busy: back off and try again before giving up


BUSY_RETRY_DELAYS = (1.0, 2.5, 6.0)


def _busy_sleep(seconds: float) -> None:
    time.sleep(seconds)


def _explain(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 401:
            return "Your sign-in has ended. Sign in with Google again."
        if exc.code == 429:
            return "Too many attempts, and the server is busy. Wait a minute and try again."
        if exc.code == 503:
            return "The server is busy right now (503). Try again in a minute."
        return f"The server answered with an error ({exc.code})."
    return "Could not reach job-finder.space. Check your connection."


def cloud_status(ws: Path, fresh: bool = False) -> Dict[str, Any]:
    """Whether an account (Google sign-in or sync code) is saved and still accepted. The answer is kept for a minute so the window stays quick."""
    code = account_secret(ws)
    if not code:
        return {"configured": False, "connected": False, "signing_in": _signin_state.get("state") == "waiting"}
    cached = _cloud_cache.get("status")
    if cached and not fresh and cached[0] == (code, server_url(ws)) and time.time() - cached[1] < 60:
        return cached[2]
    try:
        me = _server_request(ws, code, "/user/me", timeout=8) or {}
        if me.get("is_guest"):
            raise urllib.error.HTTPError("", 401, "guest", {}, None)
        result = {"configured": True, "connected": True, "email": str(me.get("email") or account_email(ws)), "kind": account_kind(ws)}
    except Exception as exc:
        result = {"configured": True, "connected": False, "error": _explain(exc), "kind": account_kind(ws), "email": account_email(ws)}
    _cloud_cache["status"] = ((code, server_url(ws)), time.time(), result)
    return result


def disconnect_sync(ws: Path) -> Dict[str, Any]:
    """Signs out. A Google sign-in is ended on the server too, so the saved token stops working everywhere."""
    token = account_token(ws)
    if token:
        try:
            _server_request(ws, token, "/auth/app/revoke", "POST", {}, timeout=8)
        except Exception:
            log.debug("could not end the session on the server", exc_info=True)  # signing out here still works
    for var in LEGACY_SYNC_VARS:
        write_env_value(ws, var, "")
    _store_account("", "")
    _cloud_cache.clear()
    _session.update(ok=False, checked=0.0, token="")
    return {"ok": True}


def delete_account_on_server(ws: Path, confirm_email: str) -> Dict[str, Any]:
    """Permanently deletes the user's account and synced data from the server, then signs out locally."""
    token = account_token(ws)
    if not token:
        return {"ok": False, "error": "Sign in to delete your account."}
    email = str(confirm_email or "").strip()
    if not email:
        return {"ok": False, "error": "Type your account email to confirm."}
    try:
        _server_request(ws, token, "/user/account", "DELETE", {"confirm_email": email}, timeout=25)
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8", errors="replace")).get("detail", "")
        except Exception:
            detail = ""
        return {"ok": False, "error": detail or f"Could not delete account (HTTP {exc.code})."}
    except Exception as exc:
        return {"ok": False, "error": _explain(exc)}
    for var in LEGACY_SYNC_VARS:
        write_env_value(ws, var, "")
    _store_account("", "")
    _cloud_cache.clear()
    _session.update(ok=False, checked=0.0, token="")
    return {"ok": True}


def _about_state(ws: Path) -> Dict[str, Any]:
    try:
        from services.about_you import read_about_you
        got = read_about_you(str(profile_path(ws)))
        return {"exists": got["exists"], "unanswered": got["unanswered"]}
    except Exception:
        return {"exists": False, "unanswered": []}


# ── the lock: nothing works without a valid Google sign-in ───────────────────────
_session: Dict[str, Any] = {"ok": False, "checked": 0.0, "token": ""}
GATE_ENABLED = True   # tests turn it off; the app never does


def session_status(ws: Optional[Path] = None, fresh: bool = False) -> Dict[str, Any]:
    """{signed_in, reason, email}. reason is "none" (never signed in), "expired" (the server no longer accepts it) or "offline"
    (the server could not be reached and the last good check is too old). A check made in the last 7 days lets the app open offline."""
    ws = ws or workspace_dir()
    token = account_token(ws)
    email = account_email(ws)
    if not token:
        return {"signed_in": False, "reason": "none", "email": ""}
    now = time.time()
    if not fresh and _session["token"] == token and _session["ok"] and now - _session["checked"] < SESSION_CHECK_SECONDS:
        return {"signed_in": True, "reason": "", "email": email}
    try:
        me = _server_request(ws, token, "/user/me", timeout=8) or {}
        if me.get("is_guest") or not me.get("email"):
            _session.update(ok=False, checked=now, token=token)
            return {"signed_in": False, "reason": "expired", "email": email}
        cfg = load_app_config()
        cfg["session_verified"] = now
        save_app_config(cfg)
        _session.update(ok=True, checked=now, token=token)
        return {"signed_in": True, "reason": "", "email": str(me.get("email") or email)}
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            _session.update(ok=False, checked=now, token=token)
            return {"signed_in": False, "reason": "expired", "email": email}
        err: Exception = exc
    except Exception as exc:  # noqa: BLE001
        err = exc
    log.debug("could not check the sign-in: %s", err)
    if now - float(load_app_config().get("session_verified") or 0) < SESSION_GRACE_SECONDS:
        _session.update(ok=True, checked=now - SESSION_CHECK_SECONDS + 60, token=token)   # look again in a minute
        return {"signed_in": True, "reason": "offline", "email": email}
    return {"signed_in": False, "reason": "offline", "email": email}


# Calls the window may make before signing in: showing the sign-in screen, window handling, and opening links.
OPEN_METHODS = {"get_state", "google_sign_in", "google_sign_in_status", "cancel_google_sign_in", "session_check", "drag_start", "drag_to",
                "zoom_window", "set_theme", "open_url", "check_update", "save_window_prefs"}

# ── Sign in with Google ──────────────────────────────────────────────────────────
_signin_state: Dict[str, Any] = {"state": "idle"}
_signin_cancel = threading.Event()


def google_sign_in_worker(ws: Path, open_browser: Any = None, timeout: float = 180.0) -> None:
    """Runs on its own thread: opens the browser, waits for Google, and keeps the session token in the folder's .env."""
    import account_login
    _signin_cancel.clear()
    _signin_state.update(state="waiting", error="", email="")

    def post_json(path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return _server_request(ws, None, path, "POST", body, timeout=20) or {}
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                raise RuntimeError("Too many attempts. Wait a few minutes and try again.")
            raise RuntimeError("The sign-in was refused by the server. Try again.")
        except Exception:
            raise RuntimeError("Could not reach job-finder.space. Check your connection.")

    try:
        result = account_login.run_google_sign_in(post_json, open_browser or webbrowser.open, timeout=timeout, cancelled=_signin_cancel)
        _store_account(result["token"], result["email"])
        cfg = load_app_config()
        cfg["session_verified"] = time.time()
        save_app_config(cfg)
        _cloud_cache.clear()
        _session.update(ok=True, checked=time.time(), token=result["token"])
        _signin_state.update(state="done", email=result["email"])
    except account_login.SignInCancelled:
        _signin_state.update(state="idle")
    except Exception as exc:
        _signin_state.update(state="error", error=str(exc)[:160])


def sync_to_cloud(ws: Path) -> Dict[str, Any]:
    """Uploads the applications in the local tracker to the account. The server skips URLs it already has."""
    code = account_secret(ws)
    if not code:
        return {"ok": False, "error": "Sign in to job-finder.space in Settings first."}
    rows, seen = [], set()
    for row in _csv_all(ws):
        url = (row.get("Job URL") or "").strip()
        if len(url) < 8 or url in seen:
            continue
        seen.add(url)
        try:
            score = int(re.sub(r"[^0-9]", "", row.get("Overall ATS") or "") or 0)
        except ValueError:
            score = 0
        rows.append({"job_title": (row.get("Job Title") or "Role")[:300], "company": (row.get("Company") or "Company")[:300], "job_url": url[:2000],
                     "score": min(score, 100), "status": (row.get("Status") or "saved")[:60], "source_mode": (row.get("Platform") or "desktop")[:60]})
    added = already = 0
    try:
        for i in range(0, len(rows), 200):
            out = _server_request(ws, code, "/applications/sync", "POST", {"applications": rows[i:i + 200]}, timeout=60) or {}
            added += int(out.get("added", 0))
            already += int(out.get("already", 0))
    except Exception as exc:
        return {"ok": False, "error": _explain(exc), "pushed": added}
    return {"ok": True, "pushed": added, "already": already}


# ── updates, Chrome, notifications ───────────────────────────────────────────────
RELEASES_URL = "https://api.github.com/repos/AkhilBaja3005/job-finder/releases/latest"


def _ssl_context():
    """A built Mac app has no system certificate list of its own, so use the one that ships with certifi."""
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _version_tuple(text: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3])


_UPDATE_CACHE: Dict[str, Any] = {"ts": 0.0, "inflight": False, "data": {"available": False, "latest": "", "url": "https://github.com/AkhilBaja3005/job-finder/releases"}}
_UPDATE_TTL = 6 * 3600


def _cached_update_state(fetch: Any = None) -> Dict[str, Any]:
    """Non-blocking cached update check (at most once per 6 hours). Never fails offline or blocks get_state."""
    now = time.time()
    if (now - _UPDATE_CACHE["ts"]) >= _UPDATE_TTL and not _UPDATE_CACHE["inflight"] and os.environ.get("JOB_FINDER_APP_SELFTEST") != "1":
        if os.environ.get("JOB_FINDER_SKIP_BROWSER_INSTALL") != "1" or fetch is not None:
            _UPDATE_CACHE["inflight"] = True

            def _worker() -> None:
                try:
                    res = check_for_update(_app_version(), fetch=fetch)
                    if res.get("ok"):
                        _UPDATE_CACHE["data"] = {
                            "available": bool(res.get("newer")),
                            "latest": str(res.get("latest") or ""),
                            "url": str(res.get("url") or "https://github.com/AkhilBaja3005/job-finder/releases"),
                        }
                    _UPDATE_CACHE["ts"] = time.time()
                except Exception:
                    _UPDATE_CACHE["ts"] = time.time()
                finally:
                    _UPDATE_CACHE["inflight"] = False

            if fetch is not None:
                _worker()
            else:
                threading.Thread(target=_worker, daemon=True).start()
    return dict(_UPDATE_CACHE["data"])


def check_for_update(current: str, fetch: Any = None) -> Dict[str, Any]:
    """Asks GitHub for the latest release. Sends nothing about you; it is a plain request for a public page."""
    try:
        if fetch is None:
            request = urllib.request.Request(RELEASES_URL, headers={"Accept": "application/vnd.github+json", "User-Agent": "Job-Finder-App"})
            with urllib.request.urlopen(request, timeout=6, context=_ssl_context()) as resp:
                data = json.load(resp)
        else:
            data = fetch()
        latest = str(data.get("tag_name", "")).lstrip("v")
        return {"ok": True, "current": current, "latest": latest, "newer": bool(latest) and _version_tuple(latest) > _version_tuple(current),
                "url": data.get("html_url") or "https://github.com/AkhilBaja3005/job-finder/releases"}
    except Exception as exc:
        return {"ok": False, "error": "Could not check for updates: " + str(exc)[:80]}


def chrome_found() -> bool:
    return platform_support.chrome_found()


def notify(title: str, message: str) -> None:
    """A system notification where the platform makes it easy. Failure is ignored: it is a nicety."""
    platform_support.notify(title, message)


def prune_logs(directory: Path, keep: int = 25) -> None:
    files = sorted(directory.glob("scan-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[keep:]:
        try:
            old.unlink()
        except OSError:
            pass


# ── applications: the folder's tracker and the account ──────────────────────────────
def read_account_applications(ws: Path, limit: int = 20000) -> List[Dict[str, str]]:
    """The applications saved to the job-finder.space account behind the sync code (website, extension and other computers).
    The answer is kept for 30 seconds so switching screens does not ask the server every time."""
    code = account_secret(ws)
    if not code:
        return []
    key = (code, server_url(ws))
    cached = _cloud_cache.get("applications")
    if cached and cached[0] == key and time.time() - cached[1] < 30:
        return cached[2]
    try:
        data = _server_request(ws, code, "/applications", timeout=30) or {}
    except Exception:
        log.debug("could not read the account's applications", exc_info=True)
        return cached[2] if cached and cached[0] == key else []
    rows = []
    for r in (data.get("applications") or [])[:limit]:
        if not isinstance(r, dict) or not r.get("job_url"):
            continue
        score = r.get("score")
        rows.append({
            "company": r.get("company") or "", "title": r.get("job_title") or "", "status": r.get("status") or "",
            "ats": f"{score}%" if score not in (None, "") else "", "platform": r.get("source_mode") or "", "url": r.get("job_url") or "",
        })
    _cloud_cache["applications"] = (key, time.time(), rows)
    return rows


def _csv_path(ws: Path) -> Path:
    return ws / "applications_tracker" / "job_applications_tracker.csv"


SYNC_SKIP = ("New", "Shortlisted", "Approved", "Closed", "Skipped")  # not applied to: the account lists applications only


def _csv_all(ws: Path) -> List[Dict[str, str]]:
    """The tracker rows the account sync uploads, with the old CSV column names. From the Excel workbooks (only jobs
    that were applied to or have moved on); from the CSV when there is no workbook."""
    excel = _excel_rows(ws)
    if excel is not None:
        return [{"Company": str(r.get("Company") or ""), "Job Title": str(r.get("Job Role") or ""), "Job URL": str(r.get("Job URL") or ""),
                 "Overall ATS": str(r.get("ATS %") or ""), "Status": str(r.get("Status") or ""), "Platform": str(r.get("Platform") or "")}
                for r in excel if str(r.get("Status") or "New") not in SYNC_SKIP]
    try:
        with _csv_path(ws).open(newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


@contextlib.contextmanager
def _workspace_env(ws: Path):
    """The tracker code finds its folder through JOB_FINDER_ROOT; point it at this workspace for the call."""
    old = os.environ.get("JOB_FINDER_ROOT")
    os.environ["JOB_FINDER_ROOT"] = str(ws)
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("JOB_FINDER_ROOT", None)
        else:
            os.environ["JOB_FINDER_ROOT"] = old


def excel_workbooks(ws: Path) -> List[str]:
    """Every scanned-jobs workbook in the workspace (the original one plus one per search). Empty when there are none."""
    try:
        from services import searches
        with _workspace_env(ws):
            return [s.scanned for s in searches.list_searches() if s.exists]
    except Exception:
        log.debug("could not list the Excel workbooks", exc_info=True)
        return []


def _excel_rows(ws: Path) -> Optional[List[Dict[str, Any]]]:
    """All rows of all workbooks, oldest first, or None when no workbook exists (the caller falls back to the CSV)."""
    books = excel_workbooks(ws)
    if not books:
        return None
    from services.excel_tracker import ExcelTracker
    rows: List[Dict[str, Any]] = []
    with _workspace_env(ws):
        for path in books:
            try:
                rows += ExcelTracker(path).rows()
            except Exception:
                log.debug("could not read %s", path, exc_info=True)
    return rows


def merge_results(local: List[Dict[str, str]], cloud: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    """One list for the Results table. A job in both shows the cloud status; `synced` says which rows are in the project."""
    cloud_by_url = {r["url"]: r for r in cloud if r.get("url")}
    out: List[Dict[str, Any]] = []
    seen = set()
    for row in local:
        url = row.get("url", "")
        match = cloud_by_url.get(url)
        out.append({**row, "status": (match or row).get("status", ""), "synced": bool(match)})
        seen.add(url)
    for row in cloud:
        if row.get("url") not in seen:
            out.append({**row, "synced": True})
    return out


# ── results ──────────────────────────────────────────────────────────────────────
def _ats_text(value: Any) -> str:
    text = str(value if value is not None else "").strip()
    return f"{text}%" if text and not text.endswith("%") else text


def _date_text(value: Any) -> str:
    return value.strftime("%Y-%m-%d") if hasattr(value, "strftime") else str(value or "")[:10]


def count_closing_soon(rows: List[Dict[str, Any]], days: int = 3, today: Optional[date] = None) -> int:
    """Jobs not yet applied to whose closing date is today or within the next `days` days."""
    today = today or date.today()
    n = 0
    for r in rows:
        if str(r.get("Applied") or "No") == "Yes" or str(r.get("Status") or "") in ("Applied", "Skipped"):
            continue
        m = re.match(r"\s*(\d{4})-(\d{2})-(\d{2})", str(r.get("Closing Date") or ""))
        if not m:
            continue
        try:
            left = (date(int(m.group(1)), int(m.group(2)), int(m.group(3))) - today).days
        except ValueError:
            continue
        if 0 <= left <= days:
            n += 1
    return n


def read_tracker(ws: Path, limit: int = 20000) -> List[Dict[str, str]]:
    """Applications for the Results screen, newest first. Reads the Excel workbooks; uses the old CSV only when there are none."""
    excel = _excel_rows(ws)
    if excel is not None:
        return [{
            "company": str(r.get("Company") or ""), "title": str(r.get("Job Role") or ""), "status": str(r.get("Status") or ""),
            "ats": _ats_text(r.get("ATS %")), "platform": str(r.get("Platform") or ""), "url": str(r.get("Job URL") or ""),
            "pack": str(r.get("Pack Folder") or ""), "level": str(r.get("Role Level") or r.get("Level") or ""),
            "found": _date_text(r.get("Date Found")), "applied_on": _date_text(r.get("Date Applied")),
        } for r in reversed(excel[-limit:])]
    try:
        with _csv_path(ws).open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    except OSError:
        return []
    out = []
    for row in reversed(rows[-limit:]):
        out.append({
            "company": row.get("Company", ""), "title": row.get("Job Title", ""), "status": row.get("Status", ""),
            "ats": row.get("Overall ATS", ""), "platform": row.get("Platform", ""), "url": row.get("Job URL", ""),
        })
    return out


def usage_today_for(ws: Path) -> Dict[str, Any]:
    try:
        from applications_tracker.outcomes import usage_today
        return usage_today(str(ws))
    except Exception:
        return {"tokens": 0, "cost": 0}


# ── moving an application along: submitted by hand, reply, interview ────────────
STAGES = {
    "applied": "Applied (manual)", "replied": "Replied", "interview": "Interview", "offer": "Offer",
    "rejected": "Rejected", "skipped": "Skipped",
}


# What each stage writes into the Excel Status column. The workbook has no "Replied" status, so that one adds a note.
EXCEL_STATUS = {"applied": "Applied", "interview": "Interview", "offer": "Offer", "rejected": "Rejected", "skipped": "Skipped"}


def _set_stage_excel(ws: Path, url: str, stage: str, books: List[str]) -> bool:
    from services.excel_tracker import ExcelTracker
    changed = False
    with _workspace_env(ws):
        for path in books:
            tracker = ExcelTracker(path)
            if stage == "replied":
                changed |= tracker.update(url=url.strip(), append_note="Replied")
            else:
                changed |= tracker.update(url=url.strip(), Status=EXCEL_STATUS[stage])
    return changed


def _set_stage_csv(ws: Path, url: str, label: str) -> Dict[str, Any]:
    path = _csv_path(ws)
    try:
        with path.open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            fields = list(reader.fieldnames or [])
            rows = list(reader)
    except OSError:
        return {"ok": False, "error": "The tracker file was not found."}
    if "Status" not in fields or "Job URL" not in fields:
        return {"ok": False, "error": "The tracker file has no Status column."}
    changed = 0
    for row in rows:
        if (row.get("Job URL") or "").strip() == url.strip():
            row["Status"] = label
            changed += 1
    if not changed:
        return {"ok": False, "error": "That application is not in the tracker."}
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, path)
    return {"ok": True}


def set_application_stage(ws: Path, url: str, stage: str) -> Dict[str, Any]:
    """Moves the application with this job URL to a new stage, in the Excel workbook(s) (CSV only when there are none)."""
    label = STAGES.get(stage)
    if not label:
        return {"ok": False, "error": "Unknown status."}
    books = excel_workbooks(ws)
    if books:
        try:
            changed = _set_stage_excel(ws, url, stage, books)
        except Exception as exc:
            return {"ok": False, "error": f"The Excel tracker could not be updated: {exc}"}
        if not changed:
            return {"ok": False, "error": "That application is not in the tracker."}
    else:
        result = _set_stage_csv(ws, url, label)
        if not result.get("ok"):
            return result
    try:
        from applications_tracker.lifecycle import record_stage
        record_stage(ws, url, stage)
    except Exception:
        log.debug("could not record the stage change", exc_info=True)
    code = account_secret(ws)
    if code:  # best effort: the account on job-finder.space follows along
        try:
            _server_request(ws, code, "/applications/status", "POST", {"job_url": url.strip(), "status": label}, timeout=8)
        except Exception:
            log.debug("could not update the status on job-finder.space", exc_info=True)
    return {"ok": True, "status": label}


def stage_counts(rows: List[Dict[str, str]]) -> Dict[str, int]:
    counts = {k: 0 for k in STAGES}
    for row in rows:
        status = (row.get("status") or row.get("Status") or "").lower()
        for key, label in STAGES.items():
            if status == label.lower() or status == EXCEL_STATUS.get(key, "").lower():
                counts[key] += 1
    return counts


def last_attempt(ws: Path, url: str) -> Dict[str, Any]:
    """The most recent line in the run ledger for this job: why it stopped, and the final screenshot if there is one."""
    try:
        from applications_tracker.outcomes import read_outcomes
    except Exception:
        return {}
    for row in reversed(read_outcomes(str(ws))):
        if (row.get("url") or "").strip() == url.strip():
            shot = str(row.get("screenshot") or "")
            inside = bool(shot) and Path(shot).resolve().is_relative_to(ws.resolve()) and Path(shot).is_file()
            return {"reason": str(row.get("final_result") or row.get("reason") or ""), "outcome": row.get("outcome", ""), "screenshot": shot if inside else ""}
    return {}


# ── replies from employers (opt-in mailbox check) ───────────────────────────────
MAILBOX_VARS = ("REPLY_IMAP_USER", "REPLY_IMAP_PASSWORD", "REPLY_IMAP_HOST")


def mailbox_status(ws: Path) -> Dict[str, Any]:
    env = read_env(ws)
    google = gmail_status(ws)
    imap = bool(env.get("REPLY_IMAP_USER") and env.get("REPLY_IMAP_PASSWORD"))
    return {"configured": imap or google["signed_in"], "user": google["email"] if google["signed_in"] else env.get("REPLY_IMAP_USER", ""),
            "source": "google" if google["signed_in"] else "imap" if imap else "", "google": google}


def gmail_status(ws: Path) -> Dict[str, Any]:
    """{'available': a Google OAuth client is configured, 'signed_in', 'email'}. Never includes a token."""
    import gmail_oauth
    return gmail_oauth.status(ws, read_env(ws))


def gmail_sign_in(ws: Path) -> Dict[str, Any]:
    import gmail_oauth
    try:
        return gmail_oauth.sign_in(ws, read_env(ws))
    except Exception as exc:
        return {"ok": False, "error": f"Google sign-in failed: {type(exc).__name__}"}


def gmail_sign_out(ws: Path) -> Dict[str, Any]:
    import gmail_oauth
    return gmail_oauth.sign_out(ws)


def save_mailbox(ws: Path, user: str, password: str, host: str = "") -> Dict[str, Any]:
    """Checks that the mailbox login works, then keeps it in the .env. The password never leaves this Mac except to log in."""
    import imaplib
    user, password, host = (user or "").strip(), re.sub(r"\s+", "", password or ""), (host or "").strip() or "imap.gmail.com"
    if "@" not in user or len(password) < 8:
        return {"ok": False, "error": "Enter your email address and an app password (not your normal password)."}
    try:
        conn = imaplib.IMAP4_SSL(host, timeout=20)
        conn.login(user, password)
        conn.logout()
    except imaplib.IMAP4.error:
        return {"ok": False, "error": "The mailbox refused the login. For Gmail, create an app password (Google account, Security, 2-Step Verification, App passwords)."}
    except Exception as exc:
        return {"ok": False, "error": f"Could not reach {host}: {str(exc)[:80]}"}
    write_env_value(ws, "REPLY_IMAP_USER", user)
    write_env_value(ws, "REPLY_IMAP_PASSWORD", password)
    write_env_value(ws, "REPLY_IMAP_HOST", host)
    return {"ok": True}


def disconnect_mailbox(ws: Path) -> Dict[str, Any]:
    for var in MAILBOX_VARS:
        write_env_value(ws, var, "")
    return {"ok": True}


def _alert_replies(ws: Path, changes: List[Dict[str, str]]) -> None:
    """A system notification for real replies, unless the owner turned notifications off. Never an error."""
    try:
        if load_app_prefs()["notify"]:
            import alerts
            alerts.notify_replies(ws, changes, notify)
    except Exception:  # noqa: BLE001
        log.debug("reply notification skipped", exc_info=True)


def waiting_followups(ws: Path) -> List[Dict[str, Any]]:
    """Applications with no reply for the owner's number of days (not snoozed or dismissed), longest wait first."""
    from applications_tracker import lifecycle
    return lifecycle.reminders(read_tracker(ws, 20000), lifecycle.load_store(ws), after=followup_days())


def _alert_followups(ws: Path) -> None:
    """Once a day, after the mailbox check: how many applications have had no reply. Never an error."""
    try:
        if load_app_prefs()["notify"]:
            import alerts
            alerts.notify_followups(ws, waiting_followups(ws), notify)
    except Exception:  # noqa: BLE001
        log.debug("follow-up notification skipped", exc_info=True)


def _alert_closing(ws: Path, rows: List[Dict[str, Any]]) -> None:
    try:
        if load_app_prefs()["notify"]:
            import alerts
            alerts.notify_closing(ws, rows, count_closing_soon, notify)
    except Exception:  # noqa: BLE001
        log.debug("closing notification skipped", exc_info=True)


def check_replies(ws: Path) -> Dict[str, Any]:
    """Reads the last 30 days of the inbox, and moves matching applications to Replied, Interview, Rejected or Offer."""
    env = read_env(ws)
    user, password = env.get("REPLY_IMAP_USER", ""), env.get("REPLY_IMAP_PASSWORD", "")
    use_google = gmail_status(ws)["signed_in"]          # Google sign-in wins when both are set up
    if not (use_google or (user and password)):
        return {"ok": False, "error": "Connect a mailbox in Settings first."}
    try:
        from applications_tracker.replies import fetch_messages, find_updates
        if use_google:
            import gmail_oauth
            messages = gmail_oauth.fetch_messages(ws, env)
        else:
            messages = fetch_messages(env.get("REPLY_IMAP_HOST") or "imap.gmail.com", user, password)
        changes = find_updates(read_tracker(ws, 5000), messages)
    except Exception as exc:
        return {"ok": False, "error": f"Could not read the mailbox: {str(exc)[:100]}"}
    _alert_replies(ws, changes)
    from applications_tracker import lifecycle
    split = lifecycle.queue_or_apply(ws, changes)       # the first few moves wait for the owner's yes
    applied = [c for c in split["apply"] if set_application_stage(ws, c["url"], c["stage"]).get("ok")]
    _alert_followups(ws)
    return {"ok": True, "checked": len(messages), "updated": len(applied), "changes": [{"company": c["company"], "stage": c["stage"]} for c in applied],
            "pending": len(lifecycle.pending_moves(ws))}


def _pack_built_day(ws: Path, row: Dict[str, Any]) -> str:
    """The day the pack's CV file was last written, when the pack folder exists."""
    folder = str(row.get("pack") or "").strip()
    if not folder:
        return ""
    p = Path(folder) if Path(folder).is_absolute() else ws / folder
    for name in ("cv.pdf", "REVIEW.md"):
        if (p / name).is_file():
            return time.strftime("%Y-%m-%d", time.localtime((p / name).stat().st_mtime))
    return ""


def confirm_pending_move(ws: Path, url: str, stage: str, accept: bool) -> Dict[str, Any]:
    from applications_tracker import lifecycle
    hit = lifecycle.resolve_pending(ws, url, stage, accept)
    if hit is None:
        return {"ok": False, "error": "That suggestion is no longer waiting."}
    if accept:
        return set_application_stage(ws, url, stage)
    return {"ok": True}


# ── problem report (nothing is sent; the user copies it into an email) ──────────
_SECRET_RE = re.compile(r"(sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z_\-]{20,}|sb_(?:secret|publishable)_[A-Za-z0-9_\-]{8,}|eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,})")


def redact(text: str) -> str:
    """Removes API keys, tokens and the user's home folder from text that is about to be shared."""
    text = _SECRET_RE.sub("[removed]", text)
    return text.replace(str(Path.home()), "~")


def diagnostics_report(ws: Path) -> str:
    import platform
    lines = [f"Job Finder {_app_version()}", f"macOS {platform.mac_ver()[0]} {platform.machine()}",
             f"Chrome found: {chrome_found()}", f"Scraper browser ready: {browser_ready()}",
             "Keys set: " + ", ".join(name for name, v in key_status(ws).items() if v["set"]) ,
             f"Account connected: {account_kind(ws) or 'no'}", "", "--- app.log (last 60 lines) ---"]
    try:
        lines += (logs_dir() / "app.log").read_text(encoding="utf-8", errors="replace").splitlines()[-60:]
    except OSError:
        lines.append("(no log yet)")
    return redact("\n".join(lines))


# ── what the window calls ────────────────────────────────────────────────────────
log = logging.getLogger("job_finder_app")


def _other_run_holder(workspace: Path) -> Optional[int]:
    """The live process (not this one) that is already running a scan or an apply in this workspace, if any."""
    try:
        from services import run_lock
        return run_lock.holder(str(Path(workspace) / "data" / "run.lock"))
    except Exception:  # noqa: BLE001
        return None


def _guarded(method):
    """A failure inside an Api call is logged and returned as {ok: False, error}, never raised into the window."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        if GATE_ENABLED and method.__name__ not in OPEN_METHODS and not session_status()["signed_in"]:
            return {"ok": False, "signed_out": True, "error": "Sign in with Google to use Job Finder."}
        try:
            return method(self, *args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            if type(exc).__name__ == "TrackerLockedError":   # the Excel file is open in Excel
                return {"ok": False, "error": "The Excel file is open in another program. Close it there, then try again."}
            log.exception("Api.%s failed", method.__name__)
            return {"ok": False, "error": f"{method.__name__.replace('_', ' ').capitalize()} failed: {str(exc)[:140]}"}
    return wrapper


class Api:
    """Methods the window's JavaScript can call. Only simple values go in and out."""

    def __init__(self, launcher: List[str]):
        self._runner = ScanRunner(launcher)
        self._window: Any = None
        self._synced_after_run = True  # nothing to sync until a run has been started
        self._notified = True
        self._watch_checked = True
        self._browser: Dict[str, Any] = {"installing": False, "error": ""}
        self._launcher = launcher
        self._dock: Any = None

    def _bind(self, window: Any) -> None:
        self._window = window

    def get_state(self) -> Dict[str, Any]:
        ws = workspace_dir()
        return {
            "workspace": str(ws), "prefs": read_preferences(ws), "keys": key_status(ws), "portal_password": portal_password_status(ws),
            "running": self._runner.running, "version": _app_version(), "platform": platform_support.NAME, "mailbox": mailbox_status(ws), "stages": stage_counts(read_tracker(ws, 5000)), "usage_today": usage_today_for(ws), "cloud": cloud_status(ws), "session": {**session_status(ws), "signing_in": _signin_state.get("state") == "waiting", "error": _signin_state.get("error", "") if _signin_state.get("state") == "error" else ""}, "profile_check": profile_check(ws), "about_you": _about_state(ws),
            "browser": {"ready": browser_ready(), **self._browser}, "boards": boards_status(ws),
            "app_prefs": load_app_prefs(), "watchlist": watchlist.parse_names(load_app_config().get("watchlist") or []), "chrome_found": chrome_found(),
            "update": _cached_update_state(),
            "saved_answers_count": self._saved_answers_count(ws),
            "window_prefs": polish.get_window_prefs(load_app_config()),
            "onboarding": self._onboarding(ws),
            "demo": _DEMO_WS is not None,
        }

    @staticmethod
    def _saved_answers_count(ws: Path) -> int:
        try:
            from services.saved_answers import load_saved_answers
            return len(load_saved_answers(str(ws)))
        except Exception:
            return 0

    def live_view(self) -> Dict[str, Any]:
        """What the agent's browser shows right now, for the Run page. Only while a run is going."""
        if not self._runner.running:
            return {"ok": False}
        import browser_dock
        base = f"http://127.0.0.1:{os.environ.get('JOB_FINDER_CDP_PORT', '9223')}"
        return browser_dock.live_view(browser_dock.port_urls(base))

    def _dock_env(self) -> Dict[str, str]:
        """With "dock browser" on, tells Chrome where to open (beside this window) and starts keeping it there.
        Empty when the setting is off, the run is hidden, or there is no window (tests, command line)."""
        prefs = load_app_prefs()
        if not prefs["dock_browser"] or prefs["headless"] or self._window is None:
            return {}
        try:
            import browser_dock as dock
            try:
                import webview
            except ImportError:
                webview = None
            screen = dock.screen_bounds(webview)
            win = (int(self._window.x), int(self._window.y), int(self._window.width), int(self._window.height))
            bounds = dock.dock_bounds(win, screen)
            if self._dock is None:
                self._dock = dock.Dock(self._window, f"http://127.0.0.1:{os.environ.get('JOB_FINDER_CDP_PORT', '9223')}", screen)
            self._dock.start()
            return {"JOB_FINDER_DOCK_BOUNDS": dock.bounds_env(bounds)}
        except Exception:
            log.exception("could not dock the browser")
            return {}

    def ensure_browser(self) -> Dict[str, Any]:
        """Downloads the page scraper's Chromium if it is missing (about 150 MB, once). Safe to call again."""
        self._maybe_refresh_boards_bg()
        if browser_ready() or self._browser["installing"] or os.environ.get("JOB_FINDER_SKIP_BROWSER_INSTALL") == "1":
            return {"ok": True}
        self._browser.update(installing=True, error="")
        threading.Thread(target=self._install_browser, daemon=True).start()
        return {"ok": True}

    def _maybe_refresh_boards_bg(self) -> None:
        if not getattr(sys, "frozen", False) or getattr(self, "_boards_bg_started", False):
            return
        if os.environ.get("JOB_FINDER_SKIP_BROWSER_INSTALL") == "1" or os.environ.get("JOB_FINDER_APP_SELFTEST") == "1":
            return
        ws = workspace_dir()
        db = ws / "data" / "board_index.db"
        lock = ws / "data" / ".boards_refresh.lock"
        stale = db.is_file() and (time.time() - db.stat().st_mtime) > 7 * 86400
        if db.is_file() and not stale:
            return
        try:
            if lock.is_file() and (time.time() - lock.stat().st_mtime) < 1800:
                return
        except OSError:
            pass
        self._boards_bg_started = True
        threading.Thread(target=self._run_boards_bg, args=(ws, lock), daemon=True).start()

    def _run_boards_bg(self, ws: Path, lock: Path) -> None:
        try:
            lock.parent.mkdir(parents=True, exist_ok=True)
            lock.touch()
            subprocess.run(
                [a for a in self._launcher if a != "--cli"] + ["--cli", "boards", "refresh"],
                env={**os.environ, **build_run_env({}, ws), **self._dock_env(), "JOB_FINDER_ROOT": str(ws)},
                capture_output=True, text=True, timeout=900,
            )
        except Exception:
            log.debug("background boards refresh failed", exc_info=True)
        finally:
            try:
                lock.unlink(missing_ok=True)
            except OSError:
                pass

    def _install_browser(self) -> None:
        tail = ""
        try:
            proc = subprocess.run([a for a in self._launcher if a != "--cli"] + ["--install-browser"], capture_output=True, text=True, timeout=1200,
                                  env={**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(browsers_dir())})
            tail = ANSI_RE.sub("", (proc.stdout + proc.stderr).strip()).splitlines()[-1] if (proc.stdout + proc.stderr).strip() else ""
            if proc.returncode != 0 or not browser_ready():
                self._browser["error"] = tail or f"The browser download ended with code {proc.returncode}."
        except Exception as exc:
            self._browser["error"] = str(exc)[:200]
        finally:
            self._browser["installing"] = False

    def save_app_prefs(self, values: Dict[str, Any]) -> Dict[str, Any]:
        config = load_app_config()
        for key in APP_PREF_KEYS:
            if key in values:
                config[key] = values[key]
        save_app_config(config)
        return {"ok": True}

    def save_portal_password(self, value: str) -> Dict[str, Any]:
        ws = workspace_dir()
        write_env_value(ws, "PORTALS_PASSWORD", str(value or "").strip())
        return {"ok": True, "portal_password": portal_password_status(ws)}

    def set_theme(self, dark: bool) -> Dict[str, Any]:
        """Lets the window's title bar match the page colours."""
        try:
            if not platform_support.IS_MAC:
                return {"ok": True}
            import native
            native.set_titlebar_theme(self._window, bool(dark))
        except Exception:
            log.debug("theme not applied", exc_info=True)
        return {"ok": True}

    def check_update(self) -> Dict[str, Any]:
        return check_for_update(_app_version())

    def save_prefs(self, form: Dict[str, Any]) -> Dict[str, Any]:
        ws = workspace_dir()
        form = dict(form or {})
        write_preferences(ws, form)
        name = str(form.get("search") or "").strip()
        if name:
            self._update_search_meta(ws, name, form, create=False)
        return {"ok": True}

    def save_search(self, form: Dict[str, Any]) -> Dict[str, Any]:
        """Saves topics, level, and location to the active search's search.json (or creates one if new)."""
        ws = workspace_dir()
        form = dict(form or {})
        write_preferences(ws, form)
        name = str(form.get("search") or form.get("into") or "").strip()
        saved_name = self._update_search_meta(ws, name, form, create=True)
        if not saved_name:
            return {"ok": False, "error": "Add a topic or role first."}
        return {"ok": True, "search": saved_name}

    def _update_search_meta(self, ws: Path, name: str, form: Dict[str, Any], create: bool) -> str:
        topics = _split(form.get("topics")) or _split(form.get("roles"))
        level = str(form.get("level") or "all").strip() or "all"
        location = str(form.get("location") or "").strip()
        with self._ws_env(ws):
            from services import searches
            if name:
                try:
                    s = searches.resolve_current(name)
                except KeyError:
                    # A name typed into "Add into existing search" (or left over from a deleted search) that does not exist yet:
                    # Save search creates it, any other caller just has nothing to update.
                    if not (create and topics):
                        return ""
                    s, _ = searches.get_or_create(searches.slug(name, 60), topics=topics, level=level, location=location)
            elif create and topics:
                new_name = searches.slug(f"{topics[0]}-{level}", 60)
                s, _ = searches.get_or_create(new_name, topics=topics, level=level, location=location)
            else:
                return ""
            if s.is_main:
                return ""
            updates: Dict[str, Any] = {"level": level, "location": location}
            if topics:
                updates["topics"] = topics
            searches.save_meta(s, **updates)
            return s.name

    def start_scan(self, form: Dict[str, Any]) -> Dict[str, Any]:
        ws = workspace_dir()
        if not read_preferences(ws)["profile_exists"]:
            return {"ok": False, "error": "No profile yet. Open Settings and build or choose a profile first."}
        form = dict(form or {})
        stale = ""
        with self._ws_env(ws):
            if str(form.get("search") or "").strip() and not known_search(form.get("search")):
                stale = str(form["search"]).strip()
                form["search"] = ""                     # a saved search that is gone (another folder, deleted): run from the topic instead
        if stale and not (str(form.get("topic") or "").strip() or form.get("topics") or form.get("roles")):
            return {"ok": False, "error": f"The saved search '{stale}' is not in this app's folder any more. Type a topic and run a new search."}
        write_preferences(ws, form)
        result = self._runner.start(build_scan_args(form), {**build_run_env(form, ws), **self._dock_env()}, ws, "scan")
        self._synced_after_run = not result.get("ok")
        self._notified = not result.get("ok")
        self._watch_checked = not result.get("ok")
        return result

    def run_command(self, name: str, extra: Optional[List[str]] = None) -> Dict[str, Any]:
        """Runs a short CLI command (doctor, profile sync) and shows its output in the log."""
        if name not in ("doctor", "profile"):
            return {"ok": False, "error": "Unknown command."}
        ws = workspace_dir()
        return self._runner.start([name] + list(extra or []), {**build_run_env({}, ws), **self._dock_env()}, ws, name)

    def stop_scan(self) -> Dict[str, Any]:
        return self._runner.stop()

    def poll(self, offset: int = 0) -> Dict[str, Any]:
        result = self._runner.poll(int(offset))
        result["health"] = live_health(workspace_dir(), result.get("running", False))
        if not result["running"] and result.get("title") == "apply":
            ws = workspace_dir()
            candidates = [ws / "applications_tracker" / "apply_run_audit.jsonl"]
            with self._ws_env(ws):
                try:
                    from services import searches
                    candidates.insert(0, Path(searches.resolve_current().folder) / "apply_run_audit.jsonl")
                except Exception:
                    pass
            for audit_file in candidates:
                if audit_file.is_file():
                    try:
                        result["applied_rows"] = [json.loads(ln) for ln in audit_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
                        break
                    except Exception:
                        pass
        if not result["running"] and not self._notified and result.get("title") == "scan":
            self._notified = True
            counts = result["counts"]
            notify("Job Finder", f"Run finished: {counts['submitted']} submitted, {counts['needs_review']} to review." if result["exit_code"] in (0, None) else "The run ended with an error.")
        if not result["running"] and not self._watch_checked and result.get("title") == "scan":
            self._watch_checked = True
            self._alert_watchlist()
        if not result["running"] and not self._synced_after_run:
            self._synced_after_run = True  # once per run
            if (account_secret(workspace_dir()) or mailbox_status(workspace_dir())["configured"]) and result.get("title") == "scan":
                threading.Thread(target=self._sync_and_report, daemon=True).start()
        return result

    def _alert_watchlist(self) -> None:
        """System notification for new jobs at watched companies; each job alerts once."""
        try:
            cfg = load_app_config()
            names = cfg.get("watchlist") or []
            if not names:
                return
            ws = workspace_dir()
            with self._ws_env(ws):
                from services import searches
                from services.excel_tracker import ExcelTracker
                s = searches.resolve_current()
                rows = ExcelTracker(s.scanned).rows() if s.exists else []
            seen = cfg.get("watch_seen") or []
            hits = watchlist.new_hits(rows, names, seen)
            if hits:
                notify("Job Finder: watched company", watchlist.alert_text(hits))
                cfg["watch_seen"] = (seen + [str(h.get("Job URL")) for h in hits])[-2000:]
                save_app_config(cfg)
        except Exception:
            log.debug("watchlist alert failed", exc_info=True)

    def get_pay_range(self) -> Dict[str, Any]:
        return {"ok": True, **pay_range()}

    def save_pay_range(self, min_pay: Any = None, max_pay: Any = None, currency: str = "GBP") -> Dict[str, Any]:
        """Stores the wanted yearly pay range. Blank = no limit on that side."""
        def num(v):
            text = str(v if v is not None else "").replace(",", "").replace("£", "").strip()
            if not text:
                return None
            try:
                n = float(text)
            except ValueError:
                raise ValueError("Pay must be a number, such as 40000.")
            if n < 0:
                raise ValueError("Pay cannot be negative.")
            return int(n)
        try:
            lo, hi = num(min_pay), num(max_pay)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        if lo is not None and hi is not None and lo > hi:
            return {"ok": False, "error": "The minimum is above the maximum."}
        config = load_app_config()
        config["pay_range"] = {"min": lo, "max": hi, "currency": str(currency or "GBP").upper()}
        save_app_config(config)
        return {"ok": True, **pay_range()}

    def get_watchlist(self) -> Dict[str, Any]:
        return {"ok": True, "companies": watchlist.parse_names(load_app_config().get("watchlist") or [])}

    def save_watchlist(self, text: Any) -> Dict[str, Any]:
        config = load_app_config()
        config["watchlist"] = watchlist.parse_names(text)
        save_app_config(config)
        return {"ok": True, "companies": config["watchlist"]}

    def _sync_and_report(self) -> None:
        ws = workspace_dir()
        if mailbox_status(ws)["configured"]:
            found = check_replies(ws)
            if found.get("ok") and found.get("updated"):
                self._runner.add_line(f"Mailbox: {found['updated']} application(s) moved forward after replies.")
        if account_secret(ws):
            outcome = sync_to_cloud(ws)
            self._runner.add_line(f"Synced with job-finder.space: {outcome['pushed']} new application(s) added." if outcome.get("ok") else outcome.get("error", "Sync failed."))

    def get_results(self) -> List[Dict[str, Any]]:
        ws = workspace_dir()
        local = read_tracker(ws)
        return merge_results(local, read_account_applications(ws))   # offline or signed out: the folder's own list still shows

    @contextmanager
    def _ws_env(self, ws: Path):
        prev = os.environ.get("JOB_FINDER_ROOT")
        os.environ["JOB_FINDER_ROOT"] = str(ws)
        try:
            yield
        finally:
            if prev is None:
                os.environ.pop("JOB_FINDER_ROOT", None)
            else:
                os.environ["JOB_FINDER_ROOT"] = prev

    def _pack_folder(self, s: Any, row: Dict[str, Any]) -> Path:
        folder = str(row.get("Pack Folder") or "").strip()
        if folder:
            p = Path(folder)
            if p.is_absolute() or p.exists():
                return p
            return workspace_dir() / p
        from services.application_pack import pack_folder_for
        return Path(pack_folder_for(row, base=s.packs))

    def _pack_state(self, s: Any, row: Dict[str, Any]) -> str:
        if str(row.get("Docs OK") or "").strip().lower() == "yes":
            return "signed_off"
        folder = self._pack_folder(s, row)
        if folder.is_dir() and ((folder / "REVIEW.md").is_file() or (folder / "cv.pdf").is_file()):
            return "needs_signoff"
        return "not_started"

    def _job_dict(self, r: Dict[str, Any]) -> Dict[str, Any]:
        try:
            fit = int(float(r.get("ATS %") or 0))
        except (TypeError, ValueError):
            fit = 0
        return {
            "id": str(r.get("ID") or ""),
            "role": str(r.get("Job Role") or ""),
            "company": str(r.get("Company") or ""),
            "level": str(r.get("Role Level") or r.get("Level") or ""),
            "years": str(r.get("Years Exp") or "not stated") or "not stated",
            "fit": fit,
            "scored_by": str(r.get("Scored By") or ""),
            "scored_reason": scored_reason(r),
            "platform": str(r.get("Platform") or ""),
            "match": str(r.get("Match") or ""),
            "closing": str(r.get("Closing Date") or "").replace(" 00:00:00", ""),
            "url": str(r.get("Job URL") or ""),
            "salary": str(r.get("Salary") or ""),
            **pay_fields(str(r.get("Salary") or "")),
            "sponsorship": str(r.get("Sponsorship") or ""),
            "uk_sponsor": str(r.get("UK Sponsor") or ""),
            "watch": watchlist.is_watched(str(r.get("Company") or ""), load_app_config().get("watchlist") or []),
            "approved": str(r.get("Approve") or "").strip().lower() == "yes" or str(r.get("Status") or "") == "Approved",
        }

    def next_step(self) -> Dict[str, Any]:
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import searches
            from services.excel_tracker import ExcelTracker
            s = searches.resolve_current()
            scanned_rows = ExcelTracker(s.scanned).rows() if s.exists else []
            approved_rows = ExcelTracker(s.approved).rows() if os.path.isfile(s.approved) else []
            active_approved = [r for r in approved_rows if str(r.get("Status") or "") == "Approved" and str(r.get("Applied") or "No") != "Yes"]
            not_started = packs_ready = needs_signoff = ready_to_apply = 0
            for r in active_approved:
                st = self._pack_state(s, r)
                if st == "not_started":
                    not_started += 1
                elif st == "needs_signoff":
                    packs_ready += 1
                    needs_signoff += 1
                elif st == "signed_off":
                    packs_ready += 1
                    ready_to_apply += 1
            scanned = len(scanned_rows)
            approved = len(active_approved)
            applied = sum(1 for r in scanned_rows if str(r.get("Applied") or "No") == "Yes" or str(r.get("Status") or "") == "Applied")
            closing_soon = count_closing_soon(scanned_rows)
            if closing_soon:
                _alert_closing(ws, scanned_rows)
        counts = {
            "scanned": scanned, "approved": approved, "packs_ready": packs_ready,
            "needs_signoff": needs_signoff, "ready_to_apply": ready_to_apply, "applied": applied, "closing_soon": closing_soon,
        }
        if scanned == 0:
            return {"ok": True, "stage": "search", "title": "No jobs scanned yet", "button": "Run a search", "goto": "search", "counts": counts}
        if approved == 0:
            return {"ok": True, "stage": "review", "title": f"{scanned} jobs found", "button": "Review them", "goto": "review", "counts": counts}
        if not_started > 0 and needs_signoff == 0 and ready_to_apply == 0:
            return {"ok": True, "stage": "documents", "title": f"{approved} approved", "button": "Prepare packs", "goto": "documents", "counts": counts}
        if needs_signoff > 0:
            noun = "pack needs" if needs_signoff == 1 else "packs need"
            return {"ok": True, "stage": "documents", "title": f"{needs_signoff} {noun} sign-off", "button": "Review docs", "goto": "documents", "counts": counts}
        if ready_to_apply > 0:
            return {"ok": True, "stage": "apply", "title": f"{ready_to_apply} ready to apply", "button": "Apply", "goto": "apply", "counts": counts}
        return {"ok": True, "stage": "done", "title": f"All caught up ({applied} applied)", "button": "New search", "goto": "search", "counts": counts}

    def list_searches(self) -> Dict[str, Any]:
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import searches
            cur = searches.current_name() or ""
            items = []
            from services import profiles
            for s in searches.list_searches():
                meta = s.meta or {}
                if not profiles.owns(meta, s.is_main):
                    continue                          # another job profile's search: hidden, never deleted
                c = searches.counts(s)
                topics = meta.get("topics")
                topic = meta.get("topic") or (", ".join(topics) if isinstance(topics, list) else str(topics or ""))
                items.append({
                    "name": s.name,
                    "topic": topic,
                    "level": meta.get("level") or "all",
                    "location": meta.get("location") or "",
                    "jobs": c["jobs"],
                    "updated": str(meta.get("updated") or meta.get("created") or "")[:10],
                })
            return {"ok": True, "current": cur or (items[0]["name"] if items else ""), "searches": items}

    def list_profiles(self) -> Dict[str, Any]:
        return profiles_list(workspace_dir())

    def save_profile(self, form: Dict[str, Any]) -> Dict[str, Any]:
        return profiles_save(workspace_dir(), form)

    def switch_profile(self, profile_id: str) -> Dict[str, Any]:
        return profiles_switch(workspace_dir(), profile_id)

    def open_scan_browser(self, site: str = "linkedin") -> Dict[str, Any]:
        """Open LinkedIn, Google or Indeed's sign-in page in the scan browser, so you can sign in once and keep it."""
        return open_in_scan_browser(workspace_dir(), site)

    def preflight(self) -> Dict[str, Any]:
        """Pre-scan health: informs, never blocks."""
        return preflight_report(workspace_dir(), self._runner.running)

    def list_dropped(self, search: Optional[str] = None) -> Dict[str, Any]:
        """Jobs the last scan of this search dropped, with the reason, plus counts by reason."""
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import searches, scan_health
            s = searches.resolve_current(known_search(search))
            data = scan_health.load_dropped(s.folder)
            return {"ok": True, "counts": data.get("counts") or {}, "labels": scan_health.REASON_LABELS,
                    "dropped": data.get("dropped") or [], "saved": data.get("saved") or ""}

    def list_jobs(self, search: Optional[str] = None) -> Dict[str, Any]:
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import searches
            from services.excel_tracker import ExcelTracker
            s = searches.resolve_current(known_search(search))
            if search:
                searches.set_current(s.name)
            rows = ExcelTracker(s.scanned).rows() if s.exists else []
            return {"ok": True, "jobs": [self._job_dict(r) for r in rows]}

    def add_job_links(self, text: str, search: Optional[str] = None) -> Dict[str, Any]:
        """Add jobs from pasted posting links to the current search. They land in Review as New, not approved."""
        ws = workspace_dir()
        with self._ws_env(ws):
            import asyncio
            from services import job_link, searches
            from services.excel_tracker import ExcelTracker
            from job_finder_mcp.tools.profile_tools import load_profile_data
            links = job_link.split_links(text)
            if not links:
                return {"ok": False, "error": "Paste at least one job link."}
            s = searches.resolve_current(known_search(search))
            candidate = (load_profile_data() or {}).get("candidate", {})
            tracker = ExcelTracker(s.scanned)

            async def _run() -> list:
                return [await job_link.add_job_from_url(u, tracker, candidate) for u in links]

            results = asyncio.run(_run())
            return {"ok": True, "results": results, "added": sum(1 for r in results if r["status"] == "added"),
                    "search": s.name}

    def export_jobs(self, search: Optional[str] = None) -> Dict[str, Any]:
        """Write the Review list to a CSV in Downloads and open the folder."""
        listed = self.list_jobs(search)
        jobs = listed.get("jobs") or []
        if not jobs:
            return {"ok": False, "error": "Nothing to export yet."}
        cols = ["company", "role", "platform", "level", "years", "match", "fit", "scored_by", "closing", "approved", "url"]
        folder = Path.home() / "Downloads"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"job-finder-review-{date.today().isoformat()}.csv"
        with path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for j in jobs:
                w.writerow([("yes" if j.get(c) else "no") if c == "approved" else j.get(c, "") for c in cols])
        return {"ok": True, "path": str(path), "count": len(jobs)}

    def approve_jobs(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        ws = workspace_dir()
        data = payload or {}
        with self._ws_env(ws):
            from services import approval, searches
            from services.excel_tracker import ExcelTracker
            s = searches.resolve_current(known_search(data.get("search")))
            ids = [int(i) for i in data["ids"]] if data.get("ids") else None
            min_ats = int(data["min_ats"]) if data.get("min_ats") is not None else None
            res = approval.approve_jobs(ExcelTracker(s.scanned), ExcelTracker(s.approved), ids=ids, min_ats=min_ats)
        warnings = self._after_approve(ws, res["approved"])
        out: Dict[str, Any] = {"ok": True, "approved": len(res["approved"])}
        if warnings:
            out["duplicates"] = warnings
        return out

    def _after_approve(self, ws: Path, approved: List[Dict[str, Any]]) -> List[Dict[str, str]]:
        """Records the approval date and warns about jobs already tracked on another platform (same company and title)."""
        from applications_tracker import lifecycle
        existing, warnings = read_tracker(ws, 20000), []
        for job in approved:
            url = str(job.get("Job URL") or "")
            lifecycle.record_event(ws, url, "approved")
            twin = lifecycle.find_duplicate(str(job.get("Company") or ""), str(job.get("Job Role") or ""), url, existing)
            if twin:
                warnings.append({"company": twin["company"], "title": twin["title"], "platform": twin["platform"], "status": twin["status"]})
        return warnings

    def revoke_jobs(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        ws = workspace_dir()
        data = payload or {}
        with self._ws_env(ws):
            from services import approval, searches
            from services.excel_tracker import ExcelTracker
            s = searches.resolve_current(known_search(data.get("search")))
            ids = [int(i) for i in (data.get("ids") or [])]
            res = approval.withdraw_jobs(ExcelTracker(s.scanned), ExcelTracker(s.approved), ids=ids)
            return {"ok": True, "revoked": len(res["withdrawn"])}

    def list_packs(self) -> Dict[str, Any]:
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import searches
            from services.excel_tracker import ExcelTracker
            s = searches.resolve_current()
            rows = ExcelTracker(s.approved).rows() if os.path.isfile(s.approved) else []
            packs = []
            for r in rows:
                if str(r.get("Status") or "") != "Approved" or str(r.get("Applied") or "No") == "Yes":
                    continue
                packs.append({
                    "id": str(r.get("ID") or ""),
                    "role": str(r.get("Job Role") or ""),
                    "company": str(r.get("Company") or ""),
                    "state": self._pack_state(s, r),
                    "cv_edited": self._latex_in_use(self._pack_folder(s, r)),
                    "error": "",
                })
            return {"ok": True, "packs": packs}

    def prepare_packs(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        ws = workspace_dir()
        data = payload or {}
        args = ["prepare", "--cover-letter", "always"]
        if data.get("redo"):
            args.append("--redo")
        ids = data.get("ids") or []
        if ids:
            args += ["--ids", ",".join(str(i) for i in ids)]
        with self._ws_env(ws):
            from services import searches
            s = searches.resolve_current()
            if not s.is_main:
                args += ["--search", s.name]
        env = {**build_run_env({}, ws), **self._dock_env()}
        if data.get("fresh"):
            env["JOB_FINDER_NO_TAILOR_CACHE"] = "1"      # a new draft: ask the AI again instead of reusing its saved answer
        return self._runner.start(args, env, ws, "prepare")

    def _find_approved_row(self, s: Any, job_id: str) -> Optional[Dict[str, Any]]:
        from services.excel_tracker import ExcelTracker
        if not os.path.isfile(s.approved):
            return None
        for r in ExcelTracker(s.approved).rows():
            if str(r.get("ID") or "") == str(job_id):
                return r
        return None

    def pack_documents(self, job_id: str) -> Dict[str, Any]:
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import searches
            s = searches.resolve_current()
            row = self._find_approved_row(s, str(job_id))
            if not row:
                return {"ok": False, "error": f"Approved job #{job_id} not found."}
            folder = self._pack_folder(s, row)
            def _read(name: str) -> str:
                p = folder / name
                return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
            cv_pdf = folder / "cv.pdf"
            cv_json_raw = _read("cv.json")
            try:
                cv_json = json.loads(cv_json_raw) if cv_json_raw else None
            except Exception:
                cv_json = None
            manifest_raw = _read("manifest.json")
            try:
                manifest = json.loads(manifest_raw) if manifest_raw else {}
            except Exception:
                manifest = {}
            cover_text = _read("cover_letter.txt")
            cl_status = manifest.get("cover_letter_status") or ("ready" if cover_text else "not_generated")
            cl_reason = manifest.get("cover_letter_reason", "")
            tailor_status = manifest.get("tailoring_status", "tailored" if cv_json else "not_generated")
            tailor_reason = manifest.get("tailoring_reason", "")
            allowed, block_reason = check_signoff_allowed(folder)
            return {
                "ok": True,
                "cv_pdf": str(cv_pdf) if cv_pdf.is_file() else "",
                "cv_html": _read("cv.html"),
                "cv_json": cv_json,
                "cover_letter": cover_text,
                "cover_letter_status": cl_status,
                "cover_letter_message": honest_cover_letter_message(cl_status, cl_reason),
                "tailoring_status": tailor_status,
                "tailoring_message": honest_tailoring_message(tailor_status, tailor_reason),
                "review_md": _read("REVIEW.md"),
                "fit": _read("fit_analysis.md"),
                "manifest": manifest,
                "changes": (cv_json or {}).get("changes") or manifest.get("changes") or [],
                "evidence_panel": manifest.get("evidence_panel") or {},
                "scores": manifest.get("scores") or {},
                "unresolved_flags": manifest.get("unresolved_flags") or [],
                "signoff_allowed": allowed,
                "signoff_blocked_reason": block_reason,
            }

    def save_pack_cv(self, job_id: str, cv_data: Dict[str, Any]) -> Dict[str, Any]:
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import searches
            s = searches.resolve_current()
            row = self._find_approved_row(s, str(job_id))
            if not row:
                return {"ok": False, "error": f"Approved job #{job_id} not found."}
            cv_path = self._pack_folder(s, row) / "cv.json"
            if not cv_path.is_file():
                return {"ok": False, "error": "cv.json has not been generated yet."}
            cur = json.loads(cv_path.read_text(encoding="utf-8"))
            if "summary" in cv_data:
                cur["summary"] = str(cv_data["summary"] or "")
            if isinstance(cv_data.get("experience"), list):
                for idx, bullets in enumerate(cv_data["experience"]):
                    if idx < len(cur.get("experience", [])) and isinstance(bullets, list):
                        cur["experience"][idx]["description"] = [str(b) for b in bullets if str(b).strip()]
            cur["edited_by_user"] = True
            cv_path.write_text(json.dumps(cur, indent=2, ensure_ascii=False), encoding="utf-8")
            args = ["prepare", "--render-only", "--ids", str(job_id)]
            if not s.is_main:
                args += ["--search", s.name]
        return self._runner.start(args, {**build_run_env({}, ws), **self._dock_env()}, ws, "prepare")

    def check_resume_gaps(self) -> Dict[str, Any]:
        """Numbers and tool names in the candidate's resume file that the CV data does not have (they would be missing from every CV)."""
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import cv_master
            text = cv_master.resume_text(None)
            if not text:
                return {"ok": True, "has_resume": False, "numbers": [], "names": []}
            prof = self._read_profile(ws)
            master = cv_master.build_structured_master(prof.get("candidate") or {})
            gaps = cv_master.resume_gaps(text, master)
            return {"ok": True, "has_resume": True, **gaps}

    def preview_resume_master(self) -> Dict[str, Any]:
        """Extract roles, bullets, projects and education from MASTER_RESUME_PATH (cached by hash) and diff against profile."""
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import cv_master
            text = cv_master.resume_text(None)
            if not text:
                return {"ok": False, "error": "No master resume file configured."}
            prof = self._read_profile(ws)
            cand = prof.get("candidate") or {}
            extracted = cv_master.extract_master_from_resume(None)
            diff = cv_master.diff_extracted_master_and_profile(extracted, cand)
            confirmed_hash = str(cand.get("master_resume_hash") or "")
            return {
                "ok": True,
                "hash": extracted.get("resume_hash", ""),
                "already_confirmed": confirmed_hash == extracted.get("resume_hash", ""),
                "extracted": extracted,
                "diff": diff,
            }

    def confirm_resume_master(self) -> Dict[str, Any]:
        """Save the resume-extracted master (verified against resume text) into candidate_profile.json."""
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import cv_master
            extracted = cv_master.extract_master_from_resume(None)
            if not extracted:
                return {"ok": False, "error": "No master resume file configured."}
            prof = self._read_profile(ws)
            cand = prof.setdefault("candidate", {})
            cand["master_from_resume"] = {
                k: extracted[k] for k in ("summary", "work_experience", "projects", "education") if k in extracted
            }
            cand["master_resume_hash"] = extracted.get("resume_hash", "")
            self._write_profile(ws, prof)
            return {"ok": True, "hash": cand["master_resume_hash"]}

    # ── skills the candidate confirms themselves (the only way a skill the resume lacks can reach the CV) ──
    def _read_profile(self, ws: Path) -> Dict[str, Any]:
        try:
            return json.loads(profile_path(ws).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _write_profile(self, ws: Path, prof: Dict[str, Any]) -> None:
        path = profile_path(ws)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(prof, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def list_confirmed_experience(self) -> Dict[str, Any]:
        prof = self._read_profile(workspace_dir())
        return {"ok": True, "items": (prof.get("candidate") or {}).get("confirmed_experience") or []}

    def confirm_experience(self, skill: str, evidence: str, group: str = "") -> Dict[str, Any]:
        """The candidate says: "I do have this skill, and here is where I used it". Saved to the profile; the next CV built for any
        job can list the skill, and the sentence is what claims about it are checked against. Nothing is added without this call."""
        from services import cv_master
        ws = workspace_dir()
        prof = self._read_profile(ws)
        if not prof.get("candidate"):
            return {"ok": False, "error": "Build your profile first."}
        ok, error, items = cv_master.add_confirmed_experience(prof["candidate"], skill, evidence, group)
        if not ok:
            return {"ok": False, "error": error}
        self._write_profile(ws, prof)
        return {"ok": True, "items": items}

    def remove_confirmed_experience(self, skill: str) -> Dict[str, Any]:
        ws = workspace_dir()
        prof = self._read_profile(ws)
        cand = prof.get("candidate") or {}
        cand["confirmed_experience"] = [i for i in cand.get("confirmed_experience") or [] if str(i.get("skill", "")).lower() != str(skill or "").lower()]
        if prof:
            prof["candidate"] = cand
            self._write_profile(ws, prof)
        return {"ok": True, "items": cand["confirmed_experience"]}

    # ── Documents extras: compare with master, letter tones, interview prep, calendar ──
    def _pack_ctx(self, job_id: str):
        """(search, approved row, pack folder, candidate dict) or (None, error dict). Call inside _ws_env."""
        from services import searches
        s = searches.resolve_current()
        row = self._find_approved_row(s, str(job_id))
        if not row:
            return None, {"ok": False, "error": f"Approved job #{job_id} not found."}
        return (s, row, self._pack_folder(s, row), (self._read_profile(workspace_dir()).get("candidate") or {})), None

    @staticmethod
    def _read_json(path: Path) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def compare_pack_cv(self, job_id: str) -> Dict[str, Any]:
        """Tailored CV against the master CV (built from the profile), changes marked, before the owner signs off."""
        with self._ws_env(workspace_dir()):
            ctx, err = self._pack_ctx(job_id)
            if err:
                return err
            _s, _row, folder, cand = ctx
            tailored = self._read_json(folder / "cv.json")
            if not isinstance(tailored, dict):
                return {"ok": False, "error": "The tailored CV has not been generated yet."}
            from services import cv_tailor, pack_extras
            res = pack_extras.compare_cv(cv_tailor.master_cv_from_profile(cand), tailored)
            return {"ok": True, **res}

    def generate_letter_variants(self, job_id: str) -> Dict[str, Any]:
        """2-3 cover letters in different tones from the same confirmed facts. Saved beside the pack; the owner picks one."""
        with self._ws_env(workspace_dir()):
            ctx, err = self._pack_ctx(job_id)
            if err:
                return err
            _s, row, folder, cand = ctx
            jd_file = folder / "job_description.txt"
            jd = jd_file.read_text(encoding="utf-8", errors="replace") if jd_file.is_file() else ""
            if not jd.strip():
                return {"ok": False, "error": "No job description saved for this pack, so letters cannot be written."}
            from services import pack_extras
            variants = pack_extras.generate_letter_variants(str(row.get("Job Role") or ""), str(row.get("Company") or ""), jd, cand)
            if not variants:
                return {"ok": False, "error": "The AI could not write letter variants right now. Your current letter is unchanged."}
            (folder / "cover_letter_variants.json").write_text(json.dumps(variants, indent=2, ensure_ascii=False), encoding="utf-8")
            return {"ok": True, "variants": variants}

    def list_letter_variants(self, job_id: str) -> Dict[str, Any]:
        with self._ws_env(workspace_dir()):
            ctx, err = self._pack_ctx(job_id)
            if err:
                return err
            v = self._read_json(ctx[2] / "cover_letter_variants.json")
            return {"ok": True, "variants": v if isinstance(v, list) else []}

    def choose_letter_variant(self, job_id: str, key: str) -> Dict[str, Any]:
        """Make one saved variant the pack's cover letter (text and PDF). Refused if it holds a number the profile lacks."""
        with self._ws_env(workspace_dir()):
            ctx, err = self._pack_ctx(job_id)
            if err:
                return err
            _s, row, folder, cand = ctx
            variants = self._read_json(folder / "cover_letter_variants.json") or []
            pick = next((v for v in variants if isinstance(v, dict) and v.get("key") == key), None)
            if not pick:
                return {"ok": False, "error": "That letter variant is not saved. Generate variants again."}
            jd_file = folder / "job_description.txt"
            jd = jd_file.read_text(encoding="utf-8", errors="replace") if jd_file.is_file() else ""
            from services import application_pack, pack_extras
            problems = pack_extras.check_chosen_letter(str(pick["text"]), cand, jd)
            if problems:
                return {"ok": False, "error": "This letter was not saved: " + " ".join(problems)}
            (folder / "cover_letter.txt").write_text(str(pick["text"]).strip() + "\n", encoding="utf-8")
            application_pack._render_pdf(application_pack.letter_html(str(cand.get("name") or ""), str(row.get("Company") or ""), str(pick["text"])),
                                         str(folder / "cover_letter.pdf"))
            return {"ok": True, "text": pick["text"]}

    def interview_prep(self, job_id: str) -> Dict[str, Any]:
        with self._ws_env(workspace_dir()):
            ctx, err = self._pack_ctx(job_id)
            if err:
                return err
            _s, row, folder, cand = ctx
            jd_file = folder / "job_description.txt"
            jd = jd_file.read_text(encoding="utf-8", errors="replace") if jd_file.is_file() else ""
            from services import pack_extras
            return pack_extras.interview_prep(cand, jd, str(row.get("Job Role") or ""), str(row.get("Company") or ""))

    def site_health(self) -> Dict[str, Any]:
        """How often applications went through, per job site, with `flagged: true` on sites that keep failing."""
        try:
            from applications_tracker.digest import site_health
            from applications_tracker.outcomes import read_outcomes
            with self._ws_env(workspace_dir()):
                return {"ok": True, "sites": site_health(read_outcomes(str(workspace_dir())))}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def weekly_digest(self, days: int = 7) -> Dict[str, Any]:
        """The weekly summary as text, to show in the app."""
        try:
            from applications_tracker.digest import build_weekly_digest
            from applications_tracker.outcomes import read_outcomes
            subject, body = build_weekly_digest(read_outcomes(str(workspace_dir())), days=max(1, int(days or 7)))
            return {"ok": True, "subject": subject, "text": body}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def _slots_path(self) -> Path:
        return workspace_dir() / "interview_slots.json"

    def list_interview_slots(self) -> Dict[str, Any]:
        v = self._read_json(self._slots_path())
        return {"ok": True, "slots": v if isinstance(v, list) else []}

    def set_interview_slot(self, job_id: str, day: str, time: str = "", note: str = "", title: str = "", company: str = "") -> Dict[str, Any]:
        """Remember an interview date (YYYY-MM-DD) and optional time (HH:MM) for a job. An empty day removes it."""
        import re
        jid = str(job_id or "").strip()
        if not jid:
            return {"ok": False, "error": "Choose a job."}
        slots = [x for x in self.list_interview_slots()["slots"] if str(x.get("job_id")) != jid]
        if str(day or "").strip():
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(day)):
                return {"ok": False, "error": "Date must look like 2026-12-15."}
            if time and not re.fullmatch(r"\d{2}:\d{2}", str(time)):
                return {"ok": False, "error": "Time must look like 14:30."}
            slots.append({"job_id": jid, "date": str(day), "time": str(time or ""), "note": str(note or "")[:300],
                          "title": str(title or ""), "company": str(company or "")})
        self._slots_path().write_text(json.dumps(slots, indent=2), encoding="utf-8")
        return {"ok": True, "slots": slots}

    def export_calendar(self, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Write closing dates (Review) and saved interview slots to Downloads/job-finder-calendar.ics."""
        data = payload or {}
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import pack_extras, searches
            from services.excel_tracker import ExcelTracker
            s = searches.resolve_current(known_search(data.get("search")))
            events: List[Dict[str, Any]] = []
            for r in (ExcelTracker(s.scanned).rows() if s.exists else []):
                j = self._job_dict(r)
                if j["closing"] and str(r.get("Status") or "") not in ("Rejected", "Skipped"):
                    events.append({"kind": "closing", "job_id": j["id"], "title": j["role"], "company": j["company"],
                                   "date": j["closing"], "url": j["url"]})
            for sl in self.list_interview_slots()["slots"]:
                events.append({"kind": "interview", "job_id": sl.get("job_id"), "title": sl.get("title"), "company": sl.get("company"),
                               "date": sl.get("date"), "time": sl.get("time"), "note": sl.get("note")})
            ics = pack_extras.build_ics(events)
            n = ics.count("BEGIN:VEVENT")
            if not n:
                return {"ok": False, "error": "No closing dates or interview slots to export."}
            out_dir = Path.home() / "Downloads"
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / "job-finder-calendar.ics"
            path.write_text(ics, encoding="utf-8", newline="")
            return {"ok": True, "path": str(path), "events": n}

    # ── LaTeX CV: edit the source, compile it, preview it as images, use it for applications ──
    def _pack_dir(self, job_id: str) -> Optional[Path]:
        from services import searches
        s = searches.resolve_current()
        row = self._find_approved_row(s, str(job_id))
        return self._pack_folder(s, row) if row else None

    def get_pack_latex(self, job_id: str) -> Dict[str, Any]:
        """The pack's LaTeX source (the saved, edited one, or generated from cv.json in the candidate's resume style) and the
        last compiled preview. Nothing is compiled here."""
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import cv_latex, pdf_preview
            folder = self._pack_dir(job_id)
            if not folder:
                return {"ok": False, "error": f"Approved job #{job_id} not found."}
            tex_path, pdf_path, cv_path = folder / "cv.tex", folder / "cv_latex.pdf", folder / "cv.json"
            if tex_path.is_file():
                tex, source = tex_path.read_text(encoding="utf-8"), "saved"
            elif cv_path.is_file():
                tex, source = cv_latex.cv_to_latex(json.loads(cv_path.read_text(encoding="utf-8"))), "generated"
            else:
                return {"ok": False, "error": "The CV has not been generated yet. Prepare the pack first."}
            return {"ok": True, "tex": tex, "source": source, "available": cv_latex.tectonic_available(),
                    "pages": pdf_preview.render_pages(str(pdf_path)) if pdf_path.is_file() else [],
                    "in_use": self._latex_in_use(folder)}

    def _latex_in_use(self, folder: Path) -> bool:
        try:
            return json.loads((folder / "manifest.json").read_text(encoding="utf-8")).get("cv_source") == "latex"
        except (OSError, ValueError):
            return False

    def compile_pack_latex(self, job_id: str, tex: str) -> Dict[str, Any]:
        """Save the LaTeX the user edited, compile it (tightening to one page when it is too long) and return the preview pages.
        Claims in the result that are not in the resume are returned as warnings; they never block."""
        if not isinstance(tex, str) or len(tex) > 400_000 or "\\begin{document}" not in tex:
            return {"ok": False, "error": "That does not look like a LaTeX CV (\\begin{document} is missing)."}
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import cv_latex, pdf_preview, cv_master
            folder = self._pack_dir(job_id)
            if not folder:
                return {"ok": False, "error": f"Approved job #{job_id} not found."}
            if not cv_latex.tectonic_available():
                return {"ok": False, "error": "LaTeX is not installed (Tectonic was not found). The standard CV keeps working."}
            (folder / "cv.tex").write_text(tex, encoding="utf-8")
            pdf_path = folder / "cv_latex.pdf"
            ok, err, pages, used = cv_latex.compile_fit_one_page(tex, str(pdf_path))
            if not ok:
                return {"ok": False, "error": err}
            warnings = [err] if err else []
            try:
                from pypdf import PdfReader
                text = "\n".join(p.extract_text() or "" for p in PdfReader(str(pdf_path)).pages)
                source = profile_path(ws).read_text(encoding="utf-8") + "\n" + cv_master.resume_text(None)
                warnings += [f"Not found in your resume or profile: {w}" for w in cv_latex.unsupported_claims(text, source)]
            except Exception:
                log.debug("claim check skipped", exc_info=True)
            return {"ok": True, "pages": pdf_preview.render_pages(str(pdf_path)), "page_count": pages,
                    "fill": pdf_preview.fill_ratio(str(pdf_path)), "warnings": warnings, "tightened": used != tex}

    def use_pack_latex_pdf(self, job_id: str) -> Dict[str, Any]:
        """Make the compiled LaTeX PDF the CV that applications upload (it replaces cv.pdf; cv.json and the HTML CV stay)."""
        ws = workspace_dir()
        with self._ws_env(ws):
            folder = self._pack_dir(job_id)
            if not folder:
                return {"ok": False, "error": f"Approved job #{job_id} not found."}
            src = folder / "cv_latex.pdf"
            if not src.is_file():
                return {"ok": False, "error": "Compile the LaTeX first."}
            shutil.copyfile(src, folder / "cv.pdf")
            man_path = folder / "manifest.json"
            try:
                man = json.loads(man_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                man = {}
            man["cv_source"] = "latex"
            man["cv_edited_by_user"] = True
            man_path.write_text(json.dumps(man, indent=2, ensure_ascii=False), encoding="utf-8")
            return {"ok": True}

    def reset_pack_latex(self, job_id: str) -> Dict[str, Any]:
        """Throw away the user's LaTeX edits; the source is generated again from cv.json. The CV PDF used for applications is not touched."""
        ws = workspace_dir()
        with self._ws_env(ws):
            folder = self._pack_dir(job_id)
            if not folder:
                return {"ok": False, "error": f"Approved job #{job_id} not found."}
            for name in ("cv.tex", "cv_latex.pdf"):
                try:
                    (folder / name).unlink()
                except FileNotFoundError:
                    pass
        return self.get_pack_latex(job_id)

    def use_standard_cv_pdf(self, job_id: str) -> Dict[str, Any]:
        """Switch back from an edited LaTeX PDF to the standard CV rendered from cv.json."""
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import application_pack as ap
            folder = self._pack_dir(job_id)
            if not folder:
                return {"ok": False, "error": f"Approved job #{job_id} not found."}
            cv_path = folder / "cv.json"
            if not cv_path.is_file():
                return {"ok": False, "error": "cv.json not found for this pack."}
            cv = json.loads(cv_path.read_text(encoding="utf-8"))
            html_str = ap.render_cv_html(cv)
            (folder / "cv.html").write_text(html_str, encoding="utf-8")
            ok = ap.render_cv_pdf(html_str, str(folder / "cv.pdf"))
            if not ok:
                return {"ok": False, "error": "Could not render the standard CV PDF."}
            man_path = folder / "manifest.json"
            try:
                man = json.loads(man_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                man = {}
            man["cv_source"] = "standard"
            man["cv_edited_by_user"] = False
            man_path.write_text(json.dumps(man, indent=2, ensure_ascii=False), encoding="utf-8")
            return {"ok": True}

    def import_latex_template(self, tex_or_path: str) -> Dict[str, Any]:
        """Save the user's own .tex file as the template for future LaTeX CV generation."""
        raw = str(tex_or_path or "").strip()
        if not raw:
            return {"ok": False, "error": "Provide a .tex file path or LaTeX source."}
        if "\\begin{document}" not in raw and os.path.isfile(raw):
            raw = Path(raw).read_text(encoding="utf-8", errors="replace")
        if len(raw) > 400_000 or "\\begin{document}" not in raw:
            return {"ok": False, "error": "That does not look like a LaTeX template (\\begin{document} is missing)."}
        ws = workspace_dir()
        dest = ws / "data" / "custom_resume_template.tex"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(raw, encoding="utf-8")
        return {"ok": True, "path": str(dest)}

    def clear_latex_template(self) -> Dict[str, Any]:
        """Remove the custom .tex template and fall back to the built-in resume.cls template."""
        ws = workspace_dir()
        dest = ws / "data" / "custom_resume_template.tex"
        try:
            dest.unlink()
        except FileNotFoundError:
            pass
        return {"ok": True}

    def revert_pack_change(self, job_id: str, change_id: str) -> Dict[str, Any]:
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import searches
            s = searches.resolve_current()
            row = self._find_approved_row(s, str(job_id))
            if not row:
                return {"ok": False, "error": f"Approved job #{job_id} not found."}
            cv_path = self._pack_folder(s, row) / "cv.json"
            ok, msg = revert_cv_change_in_json(cv_path, change_id)
            if not ok:
                return {"ok": False, "error": msg}
            args = ["prepare", "--render-only", "--ids", str(job_id)]
            if not s.is_main:
                args += ["--search", s.name]
        return self._runner.start(args, {**build_run_env({}, ws), **self._dock_env()}, ws, "prepare")

    def open_pack_folder(self, pack_path: str) -> Dict[str, Any]:
        ws = workspace_dir().resolve()
        raw = str(pack_path or "").strip()
        if not raw:
            return {"ok": False, "error": "No pack folder recorded."}
        target = Path(raw)
        if not target.is_absolute():
            target = ws / target
        target = target.resolve()
        try:
            target.relative_to(ws)
        except ValueError:
            return {"ok": False, "error": "Pack folder is outside the workspace."}
        if not target.is_dir():
            return {"ok": False, "error": "Pack folder not found."}
        platform_support.open_path(str(target), False)
        return {"ok": True}

    def open_pack_file(self, job_id: str, kind: str) -> Dict[str, Any]:
        files = {"cv": "cv.pdf", "cover": "cover_letter.txt", "jd": "job_description.txt", "review": "REVIEW.md"}
        fname = files.get(str(kind))
        if not fname:
            return {"ok": False, "error": f"Unknown document type: {kind}"}
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import searches
            s = searches.resolve_current()
            row = self._find_approved_row(s, str(job_id))
            if not row:
                return {"ok": False, "error": f"Approved job #{job_id} not found."}
            target = self._pack_folder(s, row) / fname
            if not target.is_file():
                return {"ok": False, "error": f"{fname} has not been generated yet."}
            platform_support.open_path(str(target), kind != "cv")
            return {"ok": True}

    def signoff_pack(self, job_id: str) -> Dict[str, Any]:
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import searches
            from services.excel_tracker import ExcelTracker
            s = searches.resolve_current()
            if not os.path.isfile(s.approved):
                return {"ok": False, "error": "No approved jobs workbook found."}
            row = self._find_approved_row(s, str(job_id))
            if row:
                allowed, reason = check_signoff_allowed(self._pack_folder(s, row))
                if not allowed:
                    return {"ok": False, "error": reason}
            ok = ExcelTracker(s.approved).update(row_id=int(job_id), docs_ok="Yes")
            if not ok:
                return {"ok": False, "error": f"Approved job #{job_id} not found."}
            return {"ok": True}

    def signoff_ready_packs(self) -> Dict[str, Any]:
        """Signs off all prepared, approved, un-applied packs that pass signoff checks."""
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import searches
            from services.excel_tracker import ExcelTracker
            s = searches.resolve_current()
            if not os.path.isfile(s.approved):
                return {"ok": False, "error": "No approved jobs workbook found."}
            tracker = ExcelTracker(s.approved)
            rows = tracker.rows()
            updates: List[Any] = []
            skipped = 0
            for r in rows:
                if str(r.get("Status") or "") != "Approved" or str(r.get("Applied") or "No") == "Yes":
                    continue
                if str(r.get("Docs OK") or "").strip().lower() == "yes":
                    continue
                folder = self._pack_folder(s, r)
                if not folder.is_dir() or not ((folder / "REVIEW.md").is_file() or (folder / "cv.pdf").is_file()):
                    continue
                allowed, _ = check_signoff_allowed(folder)
                if not allowed:
                    skipped += 1
                    continue
                try:
                    rid = int(r.get("ID"))
                except (TypeError, ValueError):
                    continue
                updates.append(({"row_id": rid}, {"docs_ok": "Yes"}, None))
            signed_off = tracker.update_many(updates) if updates else 0
            return {"ok": True, "signed_off": signed_off, "skipped": skipped}

    def draft_followup(self, url: str = "", job_id: str = "") -> Dict[str, Any]:
        """Drafts a concise 3-sentence recruiter follow-up for an application."""
        ws = workspace_dir()
        target_url = str(url or "").strip()
        target_id = str(job_id or "").strip()
        row = None
        for r in read_tracker(ws):
            if (target_id and str(r.get("id") or "") == target_id) or (target_url and str(r.get("url") or "") == target_url):
                row = r
                break
        if row is None:
            with self._ws_env(ws):
                from services import searches
                from services.excel_tracker import ExcelTracker
                s = searches.resolve_current()
                if os.path.isfile(s.approved):
                    for r in ExcelTracker(s.approved).rows():
                        if (target_id and str(r.get("ID") or "") == target_id) or (target_url and str(r.get("Job URL") or "") == target_url):
                            row = {"company": r.get("Company"), "title": r.get("Job Role"), "pack": str(self._pack_folder(s, r))}
                            break
        company = str((row or {}).get("company") or "the hiring team")
        title = str((row or {}).get("title") or "the role")
        pack_dir = Path(str((row or {}).get("pack") or "")) if (row or {}).get("pack") else None
        cover_snippet = ""
        if pack_dir and pack_dir.is_dir():
            cl = pack_dir / "cover_letter.txt"
            if cl.is_file():
                cover_snippet = cl.read_text(encoding="utf-8", errors="ignore")[:800]
        candidate = read_preferences(ws).get("candidate_name") or ""
        prompt = (
            f"Write a polite, concise 3-sentence follow-up email/InMail to a recruiter at {company} "
            f"about the {title} application.\n"
            f"Keep it specific, confident, and under 80 words. No placeholders like [Your Name].\n"
            + (f"Candidate name: {candidate}\n" if candidate else "")
            + (f"Context from cover letter:\n{cover_snippet}\n" if cover_snippet else "")
            + "Return plain text only (no subject line prefix)."
        )
        body = ""
        with self._ws_env(ws):
            try:
                from services.gemini_client import generate_content_with_fallback
                body = str(generate_content_with_fallback(prompt) or "").strip()
            except Exception:
                body = ""
        if not body:
            sign = f"\n\nBest,\n{candidate}" if candidate else ""
            body = (
                f"Hi {company} Recruiting Team, I recently applied for the {title} position and wanted to express my strong interest. "
                f"My background aligns closely with the role's requirements, and I would welcome the chance to discuss how I can contribute. "
                f"Thank you for your time and consideration.{sign}"
            )
        return {"ok": True, "subject": f"Following up: {title} application", "body": body, "company": company, "title": title}

    def list_ready(self) -> Dict[str, Any]:
        ws = workspace_dir()
        with self._ws_env(ws):
            from services import searches
            from services.excel_tracker import ExcelTracker
            s = searches.resolve_current()
            rows = ExcelTracker(s.approved).rows() if os.path.isfile(s.approved) else []
            ready = [
                self._job_dict(r) for r in rows
                if str(r.get("Status") or "") == "Approved"
                and str(r.get("Docs OK") or "").strip().lower() == "yes"
                and str(r.get("Applied") or "No") != "Yes"
            ]
            ready.sort(key=lambda j: j.get("fit", 0), reverse=True)
            today_str = date.today().isoformat()
            used = sum(
                1 for r in rows
                if str(r.get("Applied") or "No") == "Yes" and str(r.get("Date Applied") or "").startswith(today_str)
            )
            try:
                pref_cap = load_app_config().get("daily_cap")
                raw_cap = pref_cap if pref_cap not in (None, "") else (os.environ.get("JOB_FINDER_DAILY_CAP") or 0)
                cap_limit = max(0, int(raw_cap))  # 0 = no limit
            except (TypeError, ValueError):
                cap_limit = 0
            return {"ok": True, "jobs": ready, "cap": {"used": used, "limit": cap_limit}}

    def presubmit_summary(self, limit: int = 5) -> Dict[str, Any]:
        """What a real submit would send, one summary per job, for the confirmation dialog. Reads only; never starts a run."""
        ws = workspace_dir()
        try:
            n = max(1, int(limit))
        except (TypeError, ValueError):
            n = 5
        audits: Dict[str, Dict[str, Any]] = {}
        with self._ws_env(ws):
            from services import searches
            from services.excel_tracker import ExcelTracker
            from services.application_pack import read_cover_letter
            s = searches.resolve_current()
            files = [Path(s.folder) / "apply_run_audit.jsonl", ws / "applications_tracker" / "apply_run_audit.jsonl"]
            for f in files:
                if f.is_file():
                    for ln in f.read_text(encoding="utf-8", errors="ignore").splitlines():
                        try:
                            row = json.loads(ln)
                        except ValueError:
                            continue
                        if isinstance(row, dict) and row.get("id"):
                            audits.setdefault(str(row["id"]), row)
                    break
            try:
                cand = json.loads(profile_path(ws).read_text(encoding="utf-8")).get("candidate") or {}
            except (OSError, ValueError):
                cand = {}
            needs = presubmit.needs_sponsorship(cand.get("requires_sponsorship"))
            rows = ExcelTracker(s.approved).rows() if os.path.isfile(s.approved) else []
            ready = [r for r in rows if str(r.get("Status") or "") == "Approved" and str(r.get("Docs OK") or "").strip().lower() == "yes" and str(r.get("Applied") or "No") != "Yes"]
            ready.sort(key=lambda r: self._job_dict(r).get("fit", 0), reverse=True)
            out = []
            for r in ready[:n]:
                job = self._job_dict(r)
                folder = self._pack_folder(s, r)
                jd = ""
                try:
                    jd = (folder / "job_description.txt").read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    pass
                cover = read_cover_letter(str(folder)) if str(r.get("Cover Letter") or "").strip().lower() in ("yes", "y") else {"text": None}
                out.append(presubmit.build_presubmit_summary(
                    job, pack_has_cv=(folder / "cv.pdf").is_file(), cover_from_pack=bool(cover.get("text")),
                    audit=audits.get(job["id"]), jd_text=jd, notes=str(r.get("Notes") or ""), profile_needs_sponsorship=needs))
        return {"ok": True, "jobs": out}

    def start_apply(self, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        ws = workspace_dir()
        if not read_preferences(ws)["profile_exists"]:
            return {"ok": False, "error": "No profile yet. Open Settings and build or choose a profile first."}
        opts = dict(options or {})
        with self._ws_env(ws):
            from services import searches
            s = searches.resolve_current(known_search(opts.get("search")))
            opts["search"] = "" if s.is_main else s.name
        return self._runner.start(build_apply_args(opts), {**build_run_env(opts, ws), **self._dock_env()}, ws, "apply")

    def refresh_boards(self) -> Dict[str, Any]:
        ws = workspace_dir()
        return self._runner.start(["boards", "refresh"], {**build_run_env({}, ws), **self._dock_env()}, ws, "boards")

    def session_check(self) -> Dict[str, Any]:
        """Asks the server again whether the sign-in is good (the sign-in screen's Try again button)."""
        return {"ok": True, **session_status(workspace_dir(), fresh=True)}

    def google_sign_in(self) -> Dict[str, Any]:
        """Opens the browser for Google. The window polls google_sign_in_status() until it is done."""
        if _signin_state.get("state") == "waiting":
            return {"ok": True}
        threading.Thread(target=google_sign_in_worker, args=(workspace_dir(),), daemon=True).start()
        return {"ok": True}

    def google_sign_in_status(self) -> Dict[str, Any]:
        return {"ok": True, **{k: _signin_state.get(k, "") for k in ("state", "error", "email")}}

    def cancel_google_sign_in(self) -> Dict[str, Any]:
        _signin_cancel.set()
        return {"ok": True}

    def disconnect_sync(self) -> Dict[str, Any]:
        return disconnect_sync(workspace_dir())

    def delete_account(self, confirm_email: str) -> Dict[str, Any]:
        return delete_account_on_server(workspace_dir(), confirm_email)

    def sync_cloud_now(self) -> Dict[str, Any]:
        outcome = sync_to_cloud(workspace_dir())
        _cloud_cache.clear()
        return outcome

    def save_key(self, provider: str, value: str) -> Dict[str, Any]:
        var = API_KEYS.get(provider)
        if not var or not value.strip():
            return {"ok": False, "error": "Paste a key first."}
        write_env_value(workspace_dir(), var, value.strip())
        return {"ok": True, "keys": key_status(workspace_dir())}

    def choose_workspace(self) -> Dict[str, Any]:
        import webview
        picked = self._window.create_file_dialog(webview.FOLDER_DIALOG) if self._window else None
        if not picked:
            return {"ok": False}
        config = load_app_config()
        config["workspace"] = picked[0]
        save_app_config(config)
        return {"ok": True, "state": self.get_state()}

    def use_default_workspace(self) -> Dict[str, Any]:
        config = load_app_config()
        config.pop("workspace", None)
        save_app_config(config)
        return {"ok": True, "state": self.get_state()}

    def choose_resume_and_build_profile(self) -> Dict[str, Any]:
        import webview
        picked = self._window.create_file_dialog(webview.OPEN_DIALOG, file_types=("Resume (*.pdf;*.docx;*.tex)",)) if self._window else None
        if not picked:
            return {"ok": False}
        write_env_value(workspace_dir(), "MASTER_RESUME_PATH", picked[0])
        return self.run_command("profile", ["--sync", picked[0]])

    def open_signin(self) -> Dict[str, Any]:
        """Opens the agent's Chrome so the user can sign in to LinkedIn, Indeed and Reed once."""
        if self._runner.running:
            return {"ok": False, "error": "A run is in progress. Stop it first, then sign in."}
        if not chrome_found():
            return {"ok": False, "error": "Google Chrome was not found. Install it first."}
        try:
            proc = subprocess.run([a for a in self._launcher if a != "--cli"] + ["--signin"], capture_output=True, text=True, timeout=60, env={**os.environ, **self._dock_env()})
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:160]}
        return {"ok": proc.returncode == 0, "error": "" if proc.returncode == 0 else "Chrome did not start. See the log files."}

    def set_status(self, url: str, stage: str) -> Dict[str, Any]:
        return set_application_stage(workspace_dir(), url, stage)

    def review_info(self, url: str) -> Dict[str, Any]:
        return {"ok": True, **last_attempt(workspace_dir(), url)}

    def open_screenshot(self, url: str) -> Dict[str, Any]:
        shot = last_attempt(workspace_dir(), url).get("screenshot")
        if not shot:
            return {"ok": False, "error": "There is no screenshot for this job."}
        platform_support.open_path(shot)
        return {"ok": True}

    def review_in_chrome(self, url: str) -> Dict[str, Any]:
        """Opens the job in the agent's signed-in Chrome so the user can check the form and submit it by hand."""
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            return {"ok": False, "error": "That is not a web address."}
        if self._runner.running:
            return {"ok": False, "error": "A run is in progress. Stop it first, or open the job from the Open button."}
        try:
            proc = subprocess.run([a for a in self._launcher if a != "--cli"] + ["--open", url], capture_output=True, text=True, timeout=60, env={**os.environ, **self._dock_env()})
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:160]}
        return {"ok": proc.returncode == 0, "error": "" if proc.returncode == 0 else "Chrome did not open the page. See the log files."}

    def save_mailbox(self, user: str, password: str, host: str = "") -> Dict[str, Any]:
        return save_mailbox(workspace_dir(), user, password, host)

    def disconnect_mailbox(self) -> Dict[str, Any]:
        return disconnect_mailbox(workspace_dir())

    def gmail_sign_in(self) -> Dict[str, Any]:
        return gmail_sign_in(workspace_dir())

    def gmail_sign_out(self) -> Dict[str, Any]:
        return gmail_sign_out(workspace_dir())

    def check_replies_now(self) -> Dict[str, Any]:
        return check_replies(workspace_dir())

    def confirm_reply_move(self, url: str, stage: str, accept: bool = True) -> Dict[str, Any]:
        return confirm_pending_move(workspace_dir(), url, stage, bool(accept))

    def get_dashboard(self) -> Dict[str, Any]:
        """Funnel by week, replies by platform and level, follow-up reminders, suggestions waiting for a yes, and twin jobs."""
        from applications_tracker import lifecycle
        ws = workspace_dir()
        return {"ok": True, **lifecycle.dashboard(read_tracker(ws, 20000), ws, followup_days=followup_days())}

    def get_timeline(self, url: str) -> Dict[str, Any]:
        from applications_tracker import lifecycle
        ws = workspace_dir()
        row = next((r for r in read_tracker(ws, 20000) if r.get("url") == url), {"url": url})
        store = lifecycle.load_store(ws)
        return {"ok": True, "timeline": lifecycle.timeline({**row, "pack_built": _pack_built_day(ws, row)}, store),
                "contacts": store["apps"].get(url.strip(), {}).get("contacts", []),
                "referrals": lifecycle.referrals_of(store, url)}

    def snooze_followup(self, url: str, days: int = 3) -> Dict[str, Any]:
        from applications_tracker import lifecycle
        return {"ok": True, "until": lifecycle.snooze(workspace_dir(), url, days)}

    # ── "No reply yet": follow-up drafts for applications nobody answered. Nothing is ever sent from here. ──
    def nudge_draft(self, url: str) -> Dict[str, Any]:
        """The template follow-up for one waiting application: {to, subject, body, mailto}. 'to' is empty unless a recruiter email is saved."""
        from applications_tracker import followups
        ws = workspace_dir()
        item = next((x for x in waiting_followups(ws) if x["url"] == (url or "").strip()), None)
        if item is None:
            return {"ok": False, "error": "That application is no longer waiting for a reply."}
        return {"ok": True, "company": item["company"], **followups.draft(item, read_preferences(ws).get("candidate_name") or "")}

    def dismiss_followup(self, url: str) -> Dict[str, Any]:
        from applications_tracker import lifecycle
        lifecycle.dismiss_followup(workspace_dir(), url)
        return {"ok": True}

    def mark_replied(self, url: str) -> Dict[str, Any]:
        from applications_tracker import lifecycle
        lifecycle.mark_replied(workspace_dir(), url)
        return {"ok": True}

    def save_contact(self, url: str, name: str, linkedin: str = "", last_contact: str = "", email: str = "") -> Dict[str, Any]:
        from applications_tracker import lifecycle
        return lifecycle.add_contact(workspace_dir(), url, name, linkedin, last_contact, email)

    def save_referral(self, url: str, name: str, linkedin: str = "", asked_on: str = "", status: str = "asked", last_follow_up: str = "") -> Dict[str, Any]:
        from applications_tracker import lifecycle
        return lifecycle.add_referral(workspace_dir(), url, name, linkedin, asked_on, status, last_follow_up)

    def delete_referral(self, url: str, name: str) -> Dict[str, Any]:
        from applications_tracker import lifecycle
        return lifecycle.remove_referral(workspace_dir(), url, name)

    def delete_contact(self, url: str, name: str) -> Dict[str, Any]:
        from applications_tracker import lifecycle
        return lifecycle.remove_contact(workspace_dir(), url, name)

    def export_applications(self) -> Dict[str, Any]:
        """Write the Applications list to a CSV in Downloads."""
        from applications_tracker import lifecycle
        ws = workspace_dir()
        rows = read_tracker(ws, 20000)
        if not rows:
            return {"ok": False, "error": "Nothing to export yet."}
        folder = Path.home() / "Downloads"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"job-finder-applications-{date.today().isoformat()}.csv"
        path.write_text(lifecycle.to_csv(rows, lifecycle.load_store(ws)), encoding="utf-8-sig", newline="")
        return {"ok": True, "path": str(path), "count": len(rows)}

    def schedule_status(self) -> Dict[str, Any]:
        import scheduler
        return {"ok": True, **scheduler.status(workspace=workspace_dir())}

    def set_schedule(self, enabled: bool, hour: int = 8, minute: int = 0, real: bool = False) -> Dict[str, Any]:
        """Turns the daily run on or off. Each day it scans, then applies to the approved and signed-off jobs: a preview
        (never submits) unless `real` is True, which adds --submit."""
        import scheduler
        if not enabled:
            return scheduler.remove(workspace=workspace_dir())
        ws = workspace_dir()
        prefs = load_app_prefs()
        options = {"primary_ai": prefs.get("primary_ai"), "headless": True}
        program = list(self._launcher) + build_scan_args(options)
        then = list(self._launcher) + build_apply_args({**options, "mode": "submit" if real else "preview"})
        if mailbox_status(ws)["configured"]:       # the same daily run also reads the mailbox for replies
            then = [then, [a for a in self._launcher if a != "--cli"] + ["--check-replies"]]
        env = build_run_env(options, ws, base={})
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir())
        env["HOME"] = str(Path.home())
        return scheduler.install(int(hour), int(minute), program, ws, logs_dir() / "scheduled.log", env, then=then)

    def get_about_you(self) -> Dict[str, Any]:
        from services.about_you import read_about_you
        return {"ok": True, **read_about_you(str(profile_path(workspace_dir())))}

    def save_about_you(self, answers: Dict[str, Any]) -> Dict[str, Any]:
        from services.about_you import AboutYouError, read_about_you, save_about_you
        try:
            save_about_you(str(profile_path(workspace_dir())), answers)
        except AboutYouError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "unanswered": read_about_you(str(profile_path(workspace_dir())))["unanswered"]}

    def get_saved_answers(self) -> Dict[str, Any]:
        from services.saved_answers import SUGGESTIONS, MAX_ENTRIES, MAX_CHARS, load_saved_answers
        return {"ok": True, "items": load_saved_answers(str(workspace_dir())), "suggestions": SUGGESTIONS, "max_entries": MAX_ENTRIES, "max_chars": MAX_CHARS}

    def save_saved_answers(self, items: List[Dict[str, str]]) -> Dict[str, Any]:
        from services.saved_answers import save_saved_answers
        return {"ok": True, **save_saved_answers(str(workspace_dir()), items)}

    # Moving the window by its top bar. The page reports how far the pointer has moved since the press.
    def drag_start(self) -> Dict[str, Any]:
        w = self._window
        self._drag_origin = (int(w.x), int(w.y)) if w is not None else None
        return {"ok": self._drag_origin is not None}

    def drag_to(self, dx: float, dy: float) -> Dict[str, Any]:
        origin = getattr(self, "_drag_origin", None)
        if origin is None or self._window is None:
            return {"ok": False}
        self._window.move(origin[0] + int(dx), origin[1] + int(dy))
        return {"ok": True}

    def zoom_window(self) -> Dict[str, Any]:
        if platform_support.IS_MAC:
            import native
            native.toggle_zoom(self._window)
        elif self._window is not None:
            self._window.toggle_fullscreen()
        return {"ok": True}

    def problem_report(self) -> Dict[str, Any]:
        return {"ok": True, "text": diagnostics_report(workspace_dir())}

    # ── app polish: window prefs, what's new, first-run checklist, logs ───────────
    def save_window_prefs(self, values: Dict[str, Any], label: str = "main") -> Dict[str, Any]:
        """Theme and zoom for this window, kept in app.json so they survive cleared web storage."""
        save_app_config(polish.set_window_prefs(load_app_config(), values, label))
        return {"ok": True}

    def _onboarding(self, ws: Path) -> Dict[str, Any]:
        cfg = load_app_config()
        keys = key_status(ws)
        return polish.onboarding_steps(
            profile_exists=profile_path(ws).is_file(), key_set=any(k.get("set") for k in keys.values()),
            mailbox_set=bool(mailbox_status(ws).get("configured")),
            dismissed=bool(cfg.get("onboarding_dismissed")), collapsed=bool(cfg.get("onboarding_collapsed")))

    def dismiss_onboarding(self) -> Dict[str, Any]:
        config = load_app_config()
        config["onboarding_dismissed"] = True
        save_app_config(config)
        return {"ok": True}

    def collapse_onboarding(self, collapsed: bool = True) -> Dict[str, Any]:
        config = load_app_config()
        config["onboarding_collapsed"] = bool(collapsed)
        save_app_config(config)
        return {"ok": True}

    def whats_new(self) -> Dict[str, Any]:
        """Release notes since the version last seen. The first run records the version and shows nothing."""
        config = load_app_config()
        current = _app_version()
        res = polish.whats_new(polish.find_changelog(), current, str(config.get("seen_version") or ""))
        if res.get("first_run") and current:
            config["seen_version"] = current
            save_app_config(config)
        return {"ok": True, **res}

    def dismiss_whats_new(self) -> Dict[str, Any]:
        config = load_app_config()
        config["seen_version"] = _app_version()
        save_app_config(config)
        return {"ok": True}

    def get_error_summary(self) -> Dict[str, Any]:
        """Problems counted in the last 7 days of scan logs (read only, scrubbed)."""
        import alerts
        return {"ok": True, **alerts.error_summary(logs_dir(), scrub=redact)}

    def read_logs(self, errors_only: bool = False) -> Dict[str, Any]:
        return {"ok": True, **polish.read_logs(logs_dir(), bool(errors_only))}

    def save_diagnostics(self) -> Dict[str, Any]:
        """Writes one scrubbed text file (version, settings summary, recent logs) to Downloads. Nothing is sent."""
        ws = workspace_dir()
        text = polish.build_diagnostics(diagnostics_report(ws).split("\n--- app.log")[0].splitlines(), logs_dir())
        path = polish.write_diagnostics(text, Path.home() / "Downloads")
        return {"ok": True, "path": str(path), "text": text}

    def choose_profile_and_import(self) -> Dict[str, Any]:
        import webview
        picked = self._window.create_file_dialog(webview.OPEN_DIALOG, file_types=("Profile (*.json)",)) if self._window else None
        if not picked:
            return {"ok": False}
        return import_profile_file(workspace_dir(), Path(picked[0]))

    def open_path(self, what: str) -> Dict[str, Any]:
        ws = workspace_dir()
        targets = {  # name -> (path, open as a text file)
            "workspace": (str(ws), False), "profile": (str(profile_path(ws)), True), "env": (str(ws / ".env"), True),
            "tracker": (str(ws / "applications_tracker"), False), "logs": (str(logs_dir()), False),
        }
        if what == "logs":
            logs_dir().mkdir(parents=True, exist_ok=True)
        if what == "answers":
            from services.saved_answers import ensure_template
            targets["answers"] = (ensure_template(str(ws)), True)
        if what not in targets:
            return {"ok": False}
        path, as_text = targets[what]
        platform_support.open_path(path, as_text)
        return {"ok": True}

    # ── backup, restore and the sample-data demo (macapp/backup.py, macapp/demo.py) ─────────
    def backup_plan(self) -> Dict[str, Any]:
        """What 'Back up' would put in the zip, for the Settings card."""
        import backup
        if _DEMO_WS is not None:
            return {"ok": False, "error": "Exit the demo first: it has sample data only."}
        return {"ok": True, "items": backup.plan(workspace_dir(), True), "workspace": str(workspace_dir())}

    def create_backup(self, include_signins: bool = False) -> Dict[str, Any]:
        """One .zip in Downloads. Keys, the mailbox password and the account token are never put in it."""
        import backup
        if _DEMO_WS is not None:
            return {"ok": False, "error": "Exit the demo first: it has sample data only."}
        path = backup.create_backup(workspace_dir(), Path.home() / "Downloads", load_app_config(), bool(include_signins), _app_version())
        return {"ok": True, "path": str(path), "includes_signins": bool(include_signins)}

    def choose_backup(self) -> Dict[str, Any]:
        """Pick a backup zip and say what it holds. Writes nothing."""
        import backup, webview
        picked = self._window.create_file_dialog(webview.OPEN_DIALOG, file_types=("Backup (*.zip)",)) if self._window else None
        if not picked:
            return {"ok": False, "cancelled": True}
        info = backup.inspect(Path(picked[0]))
        self._backup_pick = Path(picked[0]) if info.get("ok") else None
        return {**info, "name": Path(picked[0]).name}

    def restore_backup(self, confirmed: bool = False) -> Dict[str, Any]:
        """Restores the zip picked with choose_backup into the data folder, only when confirmed. What it replaces is kept first."""
        import backup
        pick = getattr(self, "_backup_pick", None)
        if _DEMO_WS is not None:
            return {"ok": False, "error": "Exit the demo first."}
        if self._runner.running:
            return {"ok": False, "error": "A run is in progress. Stop it first."}
        if not pick:
            return {"ok": False, "error": "Choose a backup first."}
        res = backup.restore_backup(pick, workspace_dir(), app_support_dir() / "replaced_by_restore", bool(confirmed))
        if res.get("ok"):
            config = load_app_config()
            config.update(res.pop("prefs", {}))
            save_app_config(config)
            self._backup_pick = None
        return res

    def start_demo(self) -> Dict[str, Any]:
        """Switch to a temporary sample-data workspace. The real folder is not touched."""
        import demo
        global _DEMO_WS
        if _DEMO_WS is not None:
            return {"ok": True, "demo": True}
        if self._runner.running:
            return {"ok": False, "error": "A run is in progress. Stop it first."}
        _DEMO_WS = demo.create_demo_workspace()
        return {"ok": True, "demo": True}

    def exit_demo(self) -> Dict[str, Any]:
        import demo
        global _DEMO_WS
        if _DEMO_WS is not None:
            demo.remove_demo_workspace(_DEMO_WS)
            _DEMO_WS = None
        return {"ok": True, "demo": False}

    def open_url(self, url: str) -> Dict[str, Any]:
        if url.startswith(("http://", "https://", "mailto:hello@job-finder.space")):
            webbrowser.open(url)
            return {"ok": True}
        return {"ok": False}


for _name in [n for n in vars(Api) if not n.startswith("_") and callable(vars(Api)[n])]:
    setattr(Api, _name, _guarded(vars(Api)[_name]))


def _app_version() -> str:
    # Built app: the version baked in from pyproject.toml at build time.
    try:
        baked = Path(getattr(sys, "_MEIPASS", "")) / "VERSION"
        if getattr(sys, "_MEIPASS", None) and baked.is_file():
            return baked.read_text().strip()
    except Exception:
        pass
    try:
        from job_finder import __version__
        return str(__version__)
    except Exception:
        return ""
