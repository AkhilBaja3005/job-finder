"""The summary shown before a real submit. Pure: it reads nothing from disk or the network."""
import re
from typing import Any, Dict, List, Optional

# "we do not sponsor", "unable to offer visa sponsorship", "no sponsorship available", "without sponsorship" ...
_NO_SPONSOR = re.compile(
    r"\b(?:(?:do(?:es)?\s*not|don'?t|doesn'?t|unable\s+to|cannot|can'?t|won'?t|will\s+not|not\s+able\s+to|not\s+(?:able\s+to\s+)?(?:offer|provide))\s+(?:\w+\s+){0,3}?sponsor\w*"
    r"|no\s+(?:visa\s+)?sponsorship"
    r"|sponsorship\s+(?:is\s+)?(?:not\s+(?:available|offered|provided)|unavailable)"
    r"|(?:without|not\s+eligible\s+for)\s+(?:visa\s+)?sponsorship"
    r"|(?:must|need\s+to)\s+(?:already\s+)?have\s+(?:the\s+)?(?:right|permission)\s+to\s+work)",
    re.IGNORECASE,
)


def says_no_sponsorship(*texts: Optional[str]) -> bool:
    return any(t and _NO_SPONSOR.search(str(t)) for t in texts)


def needs_sponsorship(value: Any) -> Optional[bool]:
    """The profile's `requires_sponsorship` as True/False, or None when it is not answered."""
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in ("yes", "true", "y", "1"):
        return True
    if text in ("no", "false", "n", "0"):
        return False
    return None


def _clip(items: List[Any], n: int = 5) -> List[str]:
    out = []
    for it in items:
        text = str(it.get("question") or it.get("field") or it.get("label") or it) if isinstance(it, dict) else str(it)
        text = text.strip()[:120]
        if text and text not in out:
            out.append(text)
    return out[:n]


def build_presubmit_summary(job: Dict[str, Any], *, pack_has_cv: bool, cover_from_pack: bool,
                            audit: Optional[Dict[str, Any]] = None, jd_text: str = "", notes: str = "",
                            profile_needs_sponsorship: Optional[bool] = None) -> Dict[str, Any]:
    """One job's summary. `audit` is its row of the last preview's apply_run_audit.jsonl (None when there was no preview).
    `warnings` holds short chip texts; empty means nothing to flag."""
    g = (audit or {}).get("grounding") or {}
    ungrounded = _clip(g.get("ungrounded") or [])
    unanswered = _clip(list(g.get("no_data") or []) + list(g.get("stopped") or []) +
                       [q for q in ((audit or {}).get("questions") or []) if isinstance(q, dict) and "answer" in q and not str(q.get("answer") or "").strip()])
    sponsor = bool(profile_needs_sponsorship) and says_no_sponsorship(jd_text, notes)
    warnings: List[str] = []
    if audit is None:
        warnings.append("No preview yet")
    if not pack_has_cv:
        warnings.append("Master CV, no pack CV")
    if not cover_from_pack:
        warnings.append("No pack cover letter")
    if ungrounded:
        warnings.append(f"{len(ungrounded)} not traced to your profile")
    if unanswered:
        warnings.append(f"{len(unanswered)} unanswered")
    if sponsor:
        warnings.append("Says no visa sponsorship")
    return {
        "id": str(job.get("id") or ""), "company": str(job.get("company") or ""), "role": str(job.get("role") or ""), "url": str(job.get("url") or ""),
        "cv": "pack" if pack_has_cv else "master", "cover_letter": "pack" if cover_from_pack else "none",
        "previewed": audit is not None, "ungrounded": ungrounded, "unanswered": unanswered, "no_sponsorship": sponsor, "warnings": warnings,
    }
