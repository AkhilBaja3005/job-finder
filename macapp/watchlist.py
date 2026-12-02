"""Target-company watchlist: which scanned jobs are at companies the owner named, and which are new since the last alert."""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List

_SUFFIX = re.compile(r"\b(ltd|limited|plc|inc|llc|llp|corp|corporation|gmbh|co|uk|group|holdings)\b\.?", re.I)


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", _SUFFIX.sub(" ", re.sub(r"[^\w\s&]", " ", str(name or "").lower()))).strip()


def parse_names(text: Any) -> List[str]:
    """Company names from a list or from text split on commas/newlines; trimmed, de-duplicated, order kept."""
    parts = text if isinstance(text, list) else re.split(r"[,\n]", str(text or ""))
    seen, out = set(), []
    for p in parts:
        p = str(p).strip()
        if p and _norm(p) and _norm(p) not in seen:
            seen.add(_norm(p))
            out.append(p)
    return out[:200]


def is_watched(company: str, names: Iterable[str]) -> bool:
    """True when the company equals a watched name, ignoring case, punctuation and Ltd/Inc style endings."""
    c = _norm(company)
    return bool(c) and any(c == _norm(n) for n in names)


def new_hits(rows: List[Dict[str, Any]], names: Iterable[str], seen: Iterable[str]) -> List[Dict[str, Any]]:
    """Rows at a watched company, still Status 'New', whose job URL is not in `seen`."""
    names, seen = list(names), set(seen)
    out = []
    for r in rows:
        url = str(r.get("Job URL") or "")
        if str(r.get("Status") or "New") == "New" and url and url not in seen and is_watched(r.get("Company") or "", names):
            out.append(r)
    return out


def alert_text(hits: List[Dict[str, Any]]) -> str:
    first = hits[0]
    head = f"{first.get('Company')}: {first.get('Job Role')}"
    return head if len(hits) == 1 else f"{head} and {len(hits) - 1} more at companies you watch"
