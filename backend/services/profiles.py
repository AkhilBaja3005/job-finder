"""profiles.py - several job setups (for example "AI roles" and "Data roles") in one workspace.

A profile = target role names, an optional preferred headline, a master CV file and its own saved searches.
Stored in <workspace>/data/profiles.json. No file means one virtual "Default" profile: nothing is written until the
user creates a second profile or switches, so single-profile users see no change at all. See
docs/handoff/JOB_PROFILES_DESIGN.md.
"""

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_ID = "default"


def _workspace() -> str:
    try:
        from config import constants as c
    except ImportError:
        from backend.config import constants as c
    return c.resolve_workspace_root()


def _path() -> str:
    return os.path.join(_workspace(), "data", "profiles.json")


def _blank(pid: str, name: str) -> Dict[str, Any]:
    return {"id": pid, "name": name, "roles": [], "headline": "", "resume_path": ""}


def _clean_roles(value: Any) -> List[str]:
    items = value if isinstance(value, (list, tuple)) else re.split(r"[,\n]", str(value or ""))
    out: List[str] = []
    for x in items:
        x = str(x).strip()
        if x and x not in out:
            out.append(x)
    return out


def load() -> Dict[str, Any]:
    """{"active": id, "profiles": [...]}; the virtual Default when no file exists (never writes)."""
    try:
        data = json.load(open(_path(), encoding="utf-8"))
        profiles = [p for p in data.get("profiles", []) if isinstance(p, dict) and p.get("id")]
        if profiles:
            if not any(p["id"] == DEFAULT_ID for p in profiles):
                profiles.insert(0, _blank(DEFAULT_ID, "Default"))
            active = data.get("active")
            return {"active": active if any(p["id"] == active for p in profiles) else DEFAULT_ID, "profiles": profiles}
    except Exception:
        pass
    return {"active": DEFAULT_ID, "profiles": [_blank(DEFAULT_ID, "Default")]}


def _save(data: Dict[str, Any]) -> None:
    p = _path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    json.dump(data, open(tmp, "w", encoding="utf-8"), indent=2)
    os.replace(tmp, p)


def active_id() -> str:
    return load()["active"]


def is_default_active() -> bool:
    return active_id() == DEFAULT_ID


def _find(data: Dict[str, Any], pid: str) -> Optional[Dict[str, Any]]:
    return next((p for p in data["profiles"] if p["id"] == pid), None)


def save(form: Dict[str, Any]) -> Dict[str, Any]:
    """Create a profile (no id) or update one (id). Only the fields present in `form` change."""
    data = load()
    pid = str(form.get("id") or "").strip()
    p = _find(data, pid) if pid else None
    if pid and not p:
        raise KeyError(f"No profile '{pid}'.")
    if not p:
        name = str(form.get("name") or "").strip()
        if not name:
            raise ValueError("Give the profile a name.")
        if any(x["name"].lower() == name.lower() for x in data["profiles"]):
            raise ValueError(f"A profile called '{name}' already exists.")
        base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "profile"
        new_id, n = base, 2
        while _find(data, new_id):
            new_id, n = f"{base}-{n}", n + 1
        p = _blank(new_id, name)
        data["profiles"].append(p)
    elif form.get("name") and p["id"] != DEFAULT_ID:
        p["name"] = str(form["name"]).strip() or p["name"]
    if "roles" in form:
        p["roles"] = _clean_roles(form["roles"])
    if "headline" in form:
        p["headline"] = str(form["headline"] or "").strip()
    if "resume_path" in form:
        p["resume_path"] = str(form["resume_path"] or "").strip()
    _save(data)
    return p


def switch(pid: str, live_resume: str, live_roles: List[str]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Make `pid` active. The outgoing profile keeps the live CV path and roles; returns (outgoing, incoming)."""
    data = load()
    new = _find(data, pid)
    if not new:
        raise KeyError(f"No profile '{pid}'.")
    old = _find(data, data["active"])
    out_copy = dict(old)
    if old["id"] != new["id"]:
        old["resume_path"] = live_resume or old.get("resume_path", "")
        old["roles"] = list(live_roles) or old.get("roles", [])
        data["active"] = pid
        _save(data)
    return out_copy, new


def owns(meta: Dict[str, Any], is_main: bool, pid: Optional[str] = None) -> bool:
    """Does a search (its search.json meta) belong to profile `pid` (default: the active one)? Untagged and main = Default."""
    owner = DEFAULT_ID if is_main else str((meta or {}).get("profile") or DEFAULT_ID)
    return owner == (pid or active_id())
