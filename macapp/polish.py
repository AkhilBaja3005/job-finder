"""Helpers for the app-polish features of the window: saved window prefs, "what's new", the first-run
checklist, the log viewer and the diagnostics file. Pure functions (no window, no network) so they are easy to test.
scan_panel.Api calls these from thin methods."""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

THEMES = ("system", "light", "dark")
ZOOM_STEPS = (0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0)


# ── theme and zoom, remembered per window ───────────────────────────────────────
def clean_window_prefs(values: Any) -> Dict[str, Any]:
    """Keeps only a known theme and a known zoom step; anything else is dropped."""
    out: Dict[str, Any] = {}
    if not isinstance(values, dict):
        return out
    if values.get("theme") in THEMES:
        out["theme"] = values["theme"]
    try:
        zoom = float(values.get("zoom"))
    except (TypeError, ValueError):
        zoom = 0.0
    if zoom in ZOOM_STEPS:
        out["zoom"] = zoom
    return out


def window_key(label: Any) -> str:
    key = re.sub(r"[^a-z0-9_-]", "", str(label or "main").lower())[:24]
    return key or "main"


def get_window_prefs(config: Dict[str, Any], label: Any = "main") -> Dict[str, Any]:
    windows = config.get("windows")
    return clean_window_prefs((windows or {}).get(window_key(label))) if isinstance(windows, dict) else {}


def set_window_prefs(config: Dict[str, Any], values: Any, label: Any = "main") -> Dict[str, Any]:
    """Returns the config with this window's prefs merged in (other windows are untouched)."""
    windows = dict(config.get("windows") or {}) if isinstance(config.get("windows"), dict) else {}
    key = window_key(label)
    windows[key] = {**clean_window_prefs(windows.get(key)), **clean_window_prefs(values)}
    return {**config, "windows": windows}


# ── what's new ──────────────────────────────────────────────────────────────────
def _vtuple(text: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", str(text))[:3])


def parse_changelog(text: str) -> List[Dict[str, Any]]:
    """[{version, sections: [{title, items}]}] newest first, as written in CHANGELOG.md."""
    releases: List[Dict[str, Any]] = []
    release: Optional[Dict[str, Any]] = None
    section: Optional[Dict[str, Any]] = None
    for raw in str(text or "").splitlines():
        line = raw.rstrip()
        m = re.match(r"^##\s+v?(\d+(?:\.\d+)*)\b", line)
        if m:
            release = {"version": m.group(1), "sections": []}
            releases.append(release)
            section = None
        elif release is not None and re.match(r"^###\s+", line):
            section = {"title": re.sub(r"^###\s+", "", line).strip(), "items": []}
            release["sections"].append(section)
        elif release is not None and re.match(r"^[-*]\s+", line):
            if section is None:
                section = {"title": "Changes", "items": []}
                release["sections"].append(section)
            section["items"].append(re.sub(r"^[-*]\s+", "", line).strip())
    return releases


def whats_new(changelog: str, current: str, seen: str = "", limit: int = 3) -> Dict[str, Any]:
    """Releases after `seen` up to `current`. Nothing is shown on the very first run (seen is empty)."""
    if not current:
        return {"show": False, "version": "", "releases": []}
    if not seen:
        return {"show": False, "version": current, "releases": [], "first_run": True}
    cur, old = _vtuple(current), _vtuple(seen)
    news = [r for r in parse_changelog(changelog) if old < _vtuple(r["version"]) <= cur][:limit]
    return {"show": bool(news), "version": current, "releases": news}


def find_changelog(extra: Optional[List[Path]] = None) -> str:
    """CHANGELOG.md from the app bundle, or from the repository when run from source. Empty when not found."""
    here = Path(__file__).resolve()
    candidates = list(extra or [])
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "CHANGELOG.md")
    candidates += [here.parent.parent / "CHANGELOG.md", here.parent / "CHANGELOG.md"]
    for path in candidates:
        try:
            if path.is_file():
                return path.read_text(encoding="utf-8")
        except OSError:
            continue
    return ""


# ── first-run checklist ─────────────────────────────────────────────────────────
def onboarding_steps(signed_in: bool, profile_exists: bool, gemini_set: bool, test_scan_done: bool, dismissed: bool = False) -> Dict[str, Any]:
    steps = [
        {"id": "signin", "label": "Sign in", "done": bool(signed_in), "hint": "Sign in with Google so your applications sync.", "goto": "settings"},
        {"id": "cv", "label": "Add your CV", "done": bool(profile_exists), "hint": "Build your profile from your resume.", "goto": "settings", "act": "build-profile"},
        {"id": "gemini", "label": "Add a Gemini key", "done": bool(gemini_set), "hint": "A free key scores jobs by meaning, not just keywords.", "goto": "settings"},
        {"id": "scan", "label": "Run a test scan", "done": bool(test_scan_done), "hint": "Use Dry-run on the Search page; nothing is saved.", "goto": "search"},
    ]
    done = sum(1 for s in steps if s["done"])
    return {"steps": steps, "done": done, "total": len(steps), "complete": done == len(steps), "dismissed": bool(dismissed)}


def scan_logged(logs: Path) -> bool:
    try:
        return any(logs.glob("scan-*-scan.log"))
    except OSError:
        return False


# ── scrubbing, log viewer, diagnostics ──────────────────────────────────────────
_SECRETS = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z_\-]{20,}|sb_(?:secret|publishable)_[A-Za-z0-9_\-]{8,}"
    r"|eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|hf_[A-Za-z0-9]{20,}|xox[abprs]-[A-Za-z0-9-]{10,})"
)
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=\-]{8,}")
_ASSIGN = re.compile(r"(?i)\b([A-Za-z0-9_\-]*(?:api[_-]?key|token|secret|password|passwd|authorization|sync[_-]?code|cookie)[A-Za-z0-9_\-]*)(\"?\s*[=:]\s*\"?)([^\s\"',;&]{3,})")
_ERROR = re.compile(r"\b(ERROR|CRITICAL|FATAL|Traceback|Exception|Error:|FAILED|failed)\b")


def scrub(text: str, home: Optional[Path] = None) -> str:
    """Removes keys, tokens, passwords and the home folder path from text that is about to be shown or shared."""
    text = _SECRETS.sub("[removed]", str(text))
    text = _BEARER.sub(lambda m: m.group(1) + " [removed]", text)
    text = _ASSIGN.sub(lambda m: m.group(1) + m.group(2) + "[removed]", text)
    base = str(home if home is not None else Path.home())
    return text.replace(base, "~") if base and base != "/" else text


def is_error_line(line: str) -> bool:
    return bool(_ERROR.search(line))


def _log_files(directory: Path) -> List[Path]:
    try:
        files = [p for p in directory.iterdir() if p.is_file() and p.suffix in (".log", ".txt")]
    except OSError:
        return []
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def _tail(path: Path, lines: int, max_bytes: int = 400_000) -> List[str]:
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
            data = f.read()
    except OSError:
        return []
    return data.decode("utf-8", errors="replace").splitlines()[-lines:]


def read_logs(directory: Path, errors_only: bool = False, limit: int = 400, files: int = 3) -> Dict[str, Any]:
    """Newest log lines (scrubbed) across the latest few log files, optionally only errors. Oldest first."""
    limit = max(10, min(int(limit or 400), 2000))
    out: List[Dict[str, str]] = []
    names: List[str] = []
    for path in reversed(_log_files(directory)[: max(1, files)]):
        names.append(path.name)
        for line in _tail(path, limit):
            if line.strip() and (not errors_only or is_error_line(line)):
                out.append({"file": path.name, "text": scrub(line)})
    return {"files": names, "lines": out[-limit:], "errors_only": bool(errors_only), "folder": str(directory)}


def build_diagnostics(header: List[str], directory: Path, lines_per_file: int = 300, files: int = 5) -> str:
    """One text file: version and settings summary, then the tail of each recent log. Nothing is sent anywhere."""
    parts = [*header, "", f"Generated {time.strftime('%Y-%m-%d %H:%M:%S')} (kept on this computer; secrets and your home folder path are removed)"]
    found = _log_files(directory)[:files]
    if not found:
        parts += ["", "(no log files yet)"]
    for path in found:
        parts += ["", f"--- {path.name} (last {lines_per_file} lines) ---", *_tail(path, lines_per_file)]
    return scrub("\n".join(parts))


def write_diagnostics(text: str, folder: Path) -> Path:
    import os
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"job-finder-diagnostics-{time.strftime('%Y%m%d-%H%M%S')}.txt"
    path.write_text(text, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path
