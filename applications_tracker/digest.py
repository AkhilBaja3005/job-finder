"""Weekly summary of what the app did, and the job sites that keep failing."""
from __future__ import annotations

import time
from typing import Any, Dict, List, Tuple

MIN_RUNS_TO_FLAG = 5      # a site needs this many real attempts before it can be flagged
FLAG_BELOW_RATE = 40      # percent submitted (of submitted + failed + needs review) under which a site is flagged


def site_health(rows: List[Dict[str, Any]], min_runs: int = MIN_RUNS_TO_FLAG, flag_below: int = FLAG_BELOW_RATE) -> List[Dict[str, Any]]:
    """Per site: real attempts (practice runs left out), submitted, rate, and `flagged` when the rate is low over enough attempts.
    Meant for the app's per-site list: the app only has to show these fields."""
    try:
        from applications_tracker.outcomes import site_stats
    except ImportError:
        from outcomes import site_stats  # type: ignore
    out = []
    for s in site_stats(rows):
        real = s["runs"] - s.get("previewed", 0)
        rate = round(100 * s["submitted"] / real) if real else None
        out.append({"site": s["site"], "attempts": real, "submitted": s["submitted"], "failed": s["failed"],
                    "needs_review": s["needs_review"], "rate": rate,
                    "flagged": bool(real >= min_runs and rate is not None and rate < flag_below),
                    "top_blockers": s["top_blockers"]})
    return out


def build_weekly_digest(rows: List[Dict[str, Any]], days: int = 7, now: float | None = None) -> Tuple[str, str]:
    """(subject, plain-text body) for the last `days` days of the outcomes ledger."""
    cutoff = (now or time.time()) - days * 86400
    recent = []
    for r in rows:
        try:
            if time.mktime(time.strptime(str(r.get("time", ""))[:19], "%Y-%m-%dT%H:%M:%S")) >= cutoff:
                recent.append(r)
        except ValueError:
            continue
    real = [r for r in recent if r.get("submitted_for_real") or r.get("outcome") == "submitted"]
    sent = [r for r in recent if r.get("outcome") == "submitted"]
    blocked = [r for r in recent if r.get("outcome") != "submitted" and r.get("submitted_for_real")]
    lines = [f"Your week with Job Finder (last {days} days)", "",
             f"Applications tried: {len(real)}   submitted: {len(sent)}   needed your attention: {len(blocked)}", ""]
    if sent:
        lines.append("Submitted:")
        lines += [f"  - {r.get('title', 'Role')} @ {r.get('company', 'Company')}" for r in sent[:25]]
        lines.append("")
    if blocked:
        lines.append("Needs you (finish these by hand):")
        lines += [f"  - {r.get('title', 'Role')} @ {r.get('company', 'Company')}: {str(r.get('blocker') or r.get('final_result') or '')[:80]}"
                  for r in blocked[:25]]
        lines.append("")
    bad = [h for h in site_health(rows) if h["flagged"]]
    if bad:
        lines.append("Sites that keep failing (worth applying to by hand):")
        lines += [f"  - {h['site']}: {h['submitted']} of {h['attempts']} submitted ({h['rate']}%)" for h in bad]
        lines.append("")
    if not recent:
        lines.append("No applications this week. Run a scan to find new roles.")
    return f"Job Finder weekly summary: {len(sent)} submitted", "\n".join(lines).rstrip() + "\n"
