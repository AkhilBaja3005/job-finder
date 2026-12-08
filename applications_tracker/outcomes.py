"""
A plain-text record of what happened with every application the agent tried.

One JSON line per attempt in applications_tracker/run_outcomes.jsonl: when, which job, how it ended, which model drove
the browser, how many steps it took, why it stopped, and where the final screenshot is. `summarize` turns that into a
success rate per site, so a site that keeps failing is easy to spot.
"""
from __future__ import annotations

import json
import os
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

SITE_FAMILIES = (
    ("linkedin.com", "LinkedIn"), ("greenhouse.io", "Greenhouse"), ("lever.co", "Lever"), ("ashbyhq.com", "Ashby"),
    ("myworkdayjobs.com", "Workday"), ("workday", "Workday"), ("icims.com", "iCIMS"), ("smartrecruiters.com", "SmartRecruiters"),
    ("workable.com", "Workable"), ("oraclecloud.com", "Oracle"), ("taleo.net", "Taleo"), ("bamboohr.com", "BambooHR"),
)
SUBMITTED, REVIEW, FAILED = "submitted", "needs_review", "failed"


def ledger_path(workspace: Optional[str] = None) -> Path:
    root = Path(workspace or os.environ.get("JOB_FINDER_ROOT") or os.getcwd())
    return root / "applications_tracker" / "run_outcomes.jsonl"


def site_of(url: str) -> str:
    host = (urlparse(url or "").hostname or "").lower()
    for needle, name in SITE_FAMILIES:
        if needle in host:
            return name
    return host.removeprefix("www.") or "unknown"


def classify(status: str) -> str:
    """The agent's status as one of three outcomes."""
    status = (status or "").lower()
    if status == "success":
        return SUBMITTED
    if status in ("needs_review", "preview_ready"):
        return REVIEW
    return FAILED


def append_outcome(record: Dict[str, Any], workspace: Optional[str] = None) -> None:
    """Adds one attempt to the ledger. Never raises: keeping the record must not stop a run."""
    try:
        path = ledger_path(workspace)
        path.parent.mkdir(parents=True, exist_ok=True)
        entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "site": site_of(record.get("url", "")), **record}
        entry["outcome"] = classify(record.get("status", ""))
        entry["final_result"] = str(entry.get("final_result", ""))[:400]
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def read_outcomes(workspace: Optional[str] = None) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    try:
        for line in ledger_path(workspace).read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    return rows


def submitted_today(workspace: Optional[str] = None) -> int:
    """How many applications went out today (local date). Used for the daily cap."""
    today = time.strftime("%Y-%m-%d")
    return sum(1 for r in read_outcomes(workspace) if r.get("outcome") == SUBMITTED and str(r.get("time", "")).startswith(today))


def _normalise_question(text: str) -> str:
    text = re.sub(r"[*?:]+", " ", str(text or "").lower())
    text = re.sub(r"\(.*?\)", " ", text)               # "(required)" and similar
    return re.sub(r"\s+", " ", text).strip(" .-")


def question_counts(rows: List[Dict[str, Any]], top: int = 30) -> List[Dict[str, Any]]:
    """The questions the agent met most often, from the ledger. Spelling variants of the same question are counted together."""
    counts: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        seen_here = set()
        for q in row.get("questions") or []:
            key = _normalise_question(q)
            if len(key) < 4 or key in seen_here:
                continue
            seen_here.add(key)                      # a question counts once per application
            entry = counts.setdefault(key, {"question": str(q).strip(), "count": 0, "sites": set()})
            entry["count"] += 1
            entry["sites"].add(row.get("site") or site_of(row.get("url", "")))
    ranked = sorted(counts.values(), key=lambda e: (-e["count"], e["question"].lower()))[:max(0, top)]
    return [{"question": e["question"], "count": e["count"], "sites": sorted(s for s in e["sites"] if s)} for e in ranked]


def usage_today(workspace: Optional[str] = None) -> Dict[str, float]:
    """Tokens (and cost, when the agent library reported one) used by today's attempts."""
    today = time.strftime("%Y-%m-%d")
    tokens = cost = 0.0
    for r in read_outcomes(workspace):
        if str(r.get("time", "")).startswith(today) and isinstance(r.get("usage"), dict):
            tokens += float(r["usage"].get("total_tokens") or 0)
            cost += float(r["usage"].get("total_cost") or 0)
    return {"tokens": int(tokens), "cost": round(cost, 4)}


def daily_cap() -> int:
    """MAX_APPLICATIONS_PER_DAY, default 0 (no cap). 0 means no cap."""
    raw = os.environ.get("MAX_APPLICATIONS_PER_DAY", "0").strip()
    return int(raw) if raw.isdigit() else 0


def summarize(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Per site: attempts, how many were submitted, needed review, or failed, and the most common reason for a miss."""
    sites: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"attempts": 0, SUBMITTED: 0, REVIEW: 0, FAILED: 0, "reasons": defaultdict(int)})
    for row in rows:
        s = sites[row.get("site") or "unknown"]
        s["attempts"] += 1
        s[row.get("outcome") or FAILED] += 1
        if row.get("outcome") != SUBMITTED and row.get("final_result"):
            s["reasons"][row["final_result"][:90]] += 1
    out = []
    for name, s in sites.items():
        top = max(s["reasons"].items(), key=lambda kv: kv[1])[0] if s["reasons"] else ""
        out.append({"site": name, "attempts": s["attempts"], "submitted": s[SUBMITTED], "needs_review": s[REVIEW], "failed": s[FAILED],
                    "rate": round(100 * s[SUBMITTED] / s["attempts"]), "top_reason": top})
    return sorted(out, key=lambda r: (-r["attempts"], r["site"]))


STAT_SITES = ("Greenhouse", "Ashby", "Lever", "Workday", "LinkedIn", "other")
PREVIEWED, NEEDS_REVIEW = "previewed", "needs_review"


def site_stats(rows: List[Dict[str, Any]], top_blockers: int = 3) -> List[Dict[str, Any]]:
    """
    Per ATS site (Greenhouse, Ashby, Lever, Workday, LinkedIn, other): how many runs were previewed, needed review,
    failed or were submitted, plus the most common blockers. Sites without any run are left out; order is fixed.
    A blocker is the run's recorded blocker, or the start of its final message when none was recorded.
    """
    table: Dict[str, Dict[str, Any]] = {
        name: {"site": name, "runs": 0, PREVIEWED: 0, NEEDS_REVIEW: 0, FAILED: 0, SUBMITTED: 0, "blockers": defaultdict(int)}
        for name in STAT_SITES
    }
    for row in rows:
        site = row.get("site") or site_of(row.get("url", ""))
        entry = table[site if site in table else "other"]
        status = str(row.get("status") or "").lower()
        outcome = row.get("outcome") or classify(status)
        entry["runs"] += 1
        if outcome == SUBMITTED:
            entry[SUBMITTED] += 1
            continue
        if outcome == REVIEW and status != "needs_review":
            entry[PREVIEWED] += 1                    # a finished practice run: nothing went wrong
            continue
        entry[NEEDS_REVIEW if outcome == REVIEW else FAILED] += 1
        blocker = str(row.get("blocker") or "").strip() or str(row.get("final_result") or "").strip()[:60]
        if blocker:
            entry["blockers"][blocker] += 1
    out = []
    for name in STAT_SITES:
        e = table[name]
        if not e["runs"]:
            continue
        ranked = sorted(e["blockers"].items(), key=lambda kv: (-kv[1], kv[0]))[:max(0, top_blockers)]
        out.append({**{k: v for k, v in e.items() if k != "blockers"}, "top_blockers": [{"blocker": b, "count": c} for b, c in ranked]})
    return out


def format_site_stats(stats: List[Dict[str, Any]]) -> str:
    """The site_stats table as plain text, for the terminal or a panel."""
    if not stats:
        return "No application runs recorded yet."
    lines = [f"{'Site':<12}{'Runs':>5}{'Previewed':>11}{'Review':>8}{'Failed':>8}{'Submitted':>11}  Top blockers"]
    for s in stats:
        blockers = "; ".join(f"{b['blocker']} ({b['count']})" for b in s["top_blockers"])
        lines.append(f"{s['site']:<12}{s['runs']:>5}{s[PREVIEWED]:>11}{s[NEEDS_REVIEW]:>8}{s[FAILED]:>8}{s[SUBMITTED]:>11}  {blockers}")
    return "\n".join(lines)
