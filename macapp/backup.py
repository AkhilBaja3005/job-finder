"""Back up and restore the user's data folder as one .zip. Pure functions (no window, no network).

What goes in: the candidate profile, saved answers, tracker workbooks and searches (applications_tracker/), pack
folders (applications/), uploads/, and the app prefs (theme, zoom, window, a few settings) as app_prefs.json.
What stays out unless the owner ticks it: the scan browser's sign-ins (user_data/), which hold logins.
What never goes in: .env, API keys, the mailbox app password, the account token (all live in .env / app.json), and
caches and browser downloads that can be rebuilt.
"""
from __future__ import annotations

import json
import os
import shutil
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional

FORMAT = 1
MANIFEST = "backup_manifest.json"
PREFS_FILE = "app_prefs.json"
# app.json keys that are plain settings. Everything else in app.json (sign-in token, account, workspace path) is left out.
PREF_KEYS = ("primary_ai", "headless", "dock_browser", "daily_cap", "watchlist", "windows", "window", "tour_done")
SECRET_NAMES = {".env", "app.json", "app.lock"}
SKIP_SUFFIXES = (".db", ".db-shm", ".db-wal", ".tmp", ".lock")
SKIP_NAMES = {".DS_Store", "Thumbs.db"}
# top-level folders/files of the data folder, as (path, label)
CONTENT = (
    ("candidate_profile.json", "Candidate profile"),
    ("backend/config/candidate_profile.json", "Candidate profile"),
    ("saved_answers.json", "Saved answers"),
    ("applications_tracker", "Tracker workbooks and searches"),
    ("applications", "Application packs"),
    ("uploads", "Uploads and CV files"),
)
SIGNINS = ("user_data", "Scan browser sign-ins")
MAX_MEMBER_BYTES = 2 * 1024 ** 3
MAX_MEMBERS = 200_000


def _skip(path: Path) -> bool:
    name = path.name
    return name in SKIP_NAMES or name in SECRET_NAMES or name.endswith(SKIP_SUFFIXES)


def _walk(base: Path) -> List[Path]:
    if base.is_file():
        return [] if _skip(base) else [base]
    out: List[Path] = []
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in SKIP_NAMES]
        for f in files:
            p = Path(root) / f
            if not p.is_symlink() and not _skip(p):
                out.append(p)
    return out


def clean_prefs(config: Dict[str, Any]) -> Dict[str, Any]:
    """Only the plain settings from app.json."""
    return {k: config[k] for k in PREF_KEYS if k in config}


def plan(ws: Path, include_signins: bool = False) -> List[Dict[str, Any]]:
    """What a backup of this folder would hold: [{label, count}], for the dialog."""
    items: List[Dict[str, Any]] = []
    for rel, label in CONTENT + ((SIGNINS,) if include_signins else ()):
        base = ws / rel
        if base.exists():
            files = _walk(base)
            if files:
                items.append({"label": label, "path": rel, "count": len(files)})
    return items


def create_backup(ws: Path, dest_dir: Path, config: Optional[Dict[str, Any]] = None, include_signins: bool = False,
                  version: str = "") -> Path:
    """Writes job-finder-backup-<date>.zip into dest_dir and returns its path."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d-%H%M%S")
    path = dest_dir / f"job-finder-backup-{stamp}.zip"
    n = 1
    while path.exists():
        n += 1
        path = dest_dir / f"job-finder-backup-{stamp}-{n}.zip"
    contents = plan(ws, include_signins)
    prefs = clean_prefs(config or {})
    tmp = path.with_suffix(".zip.part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for item in contents:
            for f in _walk(ws / item["path"]):
                z.write(f, f.relative_to(ws).as_posix())
        z.writestr(PREFS_FILE, json.dumps(prefs, indent=2))
        z.writestr(MANIFEST, json.dumps({
            "format": FORMAT, "app_version": version, "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "includes_signins": bool(include_signins),
            "contents": [{"label": i["label"], "count": i["count"]} for i in contents] + [{"label": "App settings", "count": len(prefs)}],
        }, indent=2))
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


# ── restore ──────────────────────────────────────────────────────────────────────
def safe_member(name: str) -> Optional[PurePosixPath]:
    """The member path when it stays inside the folder, None for absolute paths, '..' and drive letters (zip-slip)."""
    if not name or "\\" in name or "\x00" in name:
        return None
    p = PurePosixPath(name)
    if p.is_absolute() or any(part in ("..", "") for part in p.parts) or (p.parts and ":" in p.parts[0]):
        return None
    return p


def _allowed(rel: PurePosixPath) -> bool:
    """A member is restored only when it sits under one of the known content paths (or is the prefs file)."""
    text = rel.as_posix()
    if text == PREFS_FILE:
        return True
    for known, _ in CONTENT + (SIGNINS,):
        if text == known or text.startswith(known + "/"):
            return True
    return False


def inspect(zip_path: Path) -> Dict[str, Any]:
    """What a backup holds, without writing anything. {ok, contents, includes_signins, created, rejected} or {ok False, error}."""
    try:
        with zipfile.ZipFile(zip_path) as z:
            names = z.namelist()
            if MANIFEST not in names:
                return {"ok": False, "error": "This is not a Job Finder backup (backup_manifest.json is missing)."}
            if len(names) > MAX_MEMBERS:
                return {"ok": False, "error": "This backup has too many files."}
            manifest = json.loads(z.read(MANIFEST).decode("utf-8"))
            rejected = [n for n in names if n != MANIFEST and (safe_member(n) is None or not _allowed(safe_member(n)))]
    except (OSError, zipfile.BadZipFile, ValueError, KeyError):
        return {"ok": False, "error": "Could not read this file as a Job Finder backup."}
    if manifest.get("format") != FORMAT:
        return {"ok": False, "error": "This backup was made by a different version of the app."}
    return {"ok": True, "contents": manifest.get("contents") or [], "includes_signins": bool(manifest.get("includes_signins")),
            "created": str(manifest.get("created") or ""), "app_version": str(manifest.get("app_version") or ""),
            "rejected": len(rejected)}


def restore_backup(zip_path: Path, ws: Path, replaced_dir: Path, confirmed: bool = False) -> Dict[str, Any]:
    """Restores into ws. Does nothing unless confirmed. Whatever a backup file replaces is first copied into
    replaced_dir/<timestamp>/ so nothing is lost. Members outside the known folders, and any path that would leave ws, are skipped.
    Returns {ok, restored, replaced_copy, skipped, prefs}; prefs is the settings dict for the caller to merge into app.json."""
    info = inspect(zip_path)
    if not info["ok"]:
        return info
    if not confirmed:
        return {**info, "ok": False, "needs_confirm": True, "error": "Restore needs a confirmation."}
    ws = ws.resolve()
    copy_root = replaced_dir / time.strftime("%Y-%m-%d-%H%M%S")
    restored = skipped = 0
    prefs: Dict[str, Any] = {}
    with zipfile.ZipFile(zip_path) as z:
        for member in z.infolist():
            if member.filename == MANIFEST or member.is_dir():
                continue
            rel = safe_member(member.filename)
            if rel is None or not _allowed(rel) or member.file_size > MAX_MEMBER_BYTES:
                skipped += 1
                continue
            if rel.as_posix() == PREFS_FILE:
                try:
                    prefs = clean_prefs(json.loads(z.read(member).decode("utf-8")))
                except ValueError:
                    pass
                continue
            target = (ws / rel.as_posix()).resolve()
            if ws not in target.parents:              # belt and braces against symlinks and odd names
                skipped += 1
                continue
            if target.exists():
                keep = copy_root / rel.as_posix()
                keep.parent.mkdir(parents=True, exist_ok=True)
                if target.is_file():
                    shutil.copy2(target, keep)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".restoring")
            with z.open(member) as src, open(tmp, "wb") as out:
                shutil.copyfileobj(src, out)
            os.replace(tmp, target)
            restored += 1
    return {"ok": True, "restored": restored, "skipped": skipped, "prefs": prefs,
            "replaced_copy": str(copy_root) if copy_root.exists() else ""}
