"""Documents-screen extras: CV comparison, cover-letter variants, interview prep and calendar export.

Nothing here invents facts. The comparison is a plain diff of two CVs; letter variants go through the same generator and
`validate_letter` checks as the main letter; interview notes are copied word for word from the CV or from a skill the owner
confirmed with `Api.confirm_experience`; the calendar holds dates the owner or the posting already gave.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional

LETTER_TONES = (
    ("direct", "Direct", "professional, direct, technical"),
    ("warm", "Warm", "warm and personable, still concise and factual"),
    ("brief", "Brief", "brief and plain, about 250 words, no filler"),
)


# ── 1. CV comparison ─────────────────────────────────────────────────────────
def _lines(v: Any) -> List[str]:
    return [str(x).strip() for x in (v or []) if str(x).strip()]


def _bullet_diff(old: List[str], new: List[str]) -> List[Dict[str, str]]:
    """One row per bullet of the tailored CV (status same/changed/new/moved) plus dropped master bullets."""
    rows: List[Dict[str, str]] = []
    used = set()
    for i, b in enumerate(new):
        if b in old:
            used.add(b)
            rows.append({"status": "same" if (i < len(old) and old[i] == b) else "moved", "text": b, "was": ""})
            continue
        # a rewritten bullet: closest unused master bullet by word overlap
        words = set(re.findall(r"\w+", b.lower()))
        best, score = "", 0.0
        for o in old:
            if o in new or o in used:
                continue
            ow = set(re.findall(r"\w+", o.lower()))
            sim = len(words & ow) / max(1, len(words | ow))
            if sim > score:
                best, score = o, sim
        if score >= 0.3:
            used.add(best)
            rows.append({"status": "changed", "text": b, "was": best})
        else:
            rows.append({"status": "new", "text": b, "was": ""})
    for o in old:
        if o not in new and o not in used:
            rows.append({"status": "dropped", "text": o, "was": ""})
    return rows


def compare_cv(master: Dict[str, Any], tailored: Dict[str, Any]) -> Dict[str, Any]:
    """Tailored CV against the master: what changed, per section. Pure; never raises on odd input."""
    master = master if isinstance(master, dict) else {}
    tailored = tailored if isinstance(tailored, dict) else {}
    m_sum, t_sum = str(master.get("summary") or "").strip(), str(tailored.get("summary") or "").strip()
    m_sk, t_sk = _lines(master.get("skills")), _lines(tailored.get("skills"))
    m_low = {s.lower() for s in m_sk}
    t_low = {s.lower() for s in t_sk}
    roles: List[Dict[str, Any]] = []
    m_exp = [e for e in master.get("experience") or [] if isinstance(e, dict)]
    for e in [e for e in tailored.get("experience") or [] if isinstance(e, dict)]:
        base = next((m for m in m_exp if m.get("company") == e.get("company") and m.get("role") == e.get("role")), {})
        bullets = _bullet_diff(_lines(base.get("description")), _lines(e.get("description")))
        roles.append({"company": e.get("company", ""), "role": e.get("role", ""), "bullets": bullets,
                      "changed": any(b["status"] != "same" for b in bullets)})
    out = {
        "summary": {"master": m_sum, "tailored": t_sum, "changed": m_sum != t_sum},
        "skills": {"added": [s for s in t_sk if s.lower() not in m_low], "removed": [s for s in m_sk if s.lower() not in t_low],
                   "changed": m_low != t_low or m_sk != t_sk},
        "roles": roles,
    }
    n = int(out["summary"]["changed"]) + len(out["skills"]["added"]) + len(out["skills"]["removed"])
    n += sum(1 for r in roles for b in r["bullets"] if b["status"] != "same")
    out["change_count"] = n
    return out


# ── 2. Cover-letter variants ─────────────────────────────────────────────────
def generate_letter_variants(title: str, company: str, jd: str, candidate: Dict[str, Any],
                             generate: Optional[Callable[..., Dict[str, Any]]] = None, timeout: float = 150.0) -> List[Dict[str, Any]]:
    """One letter per tone, written at the same time (they used to run one after another, up to six model calls in a row,
    which looked like a hang). Each goes through the generator's own validation (`validate_letter`: length, cliches, dashes,
    unfilled placeholders, numbers not in the profile or posting). A plain fallback template is not offered as a variant.
    Tones still running after `timeout` seconds are left out, so the window never waits forever."""
    if generate is None:
        try:
            from .cover_letter_generator import generate_structured_cover_letter as generate
        except ImportError:  # pragma: no cover
            from cover_letter_generator import generate_structured_cover_letter as generate  # type: ignore
    from concurrent.futures import ThreadPoolExecutor, wait

    def one(tone: str) -> Dict[str, Any]:
        return generate(title, company, jd, {"candidate": candidate}, tone=tone)

    pool = ThreadPoolExecutor(max_workers=len(LETTER_TONES))
    futures = [(key, label, pool.submit(one, tone)) for key, label, tone in LETTER_TONES]
    wait([f for _k, _l, f in futures], timeout=timeout)
    pool.shutdown(wait=False, cancel_futures=True)
    out: List[Dict[str, Any]] = []
    for key, label, fut in futures:
        if not fut.done():
            continue
        try:
            res = fut.result()
        except Exception:  # noqa: BLE001 - one failed tone must not hide the others
            continue
        text = str(res.get("cover_letter") or "").strip()
        if not text or res.get("status") == "fallback":
            continue
        out.append({"key": key, "label": label, "text": text, "status": res.get("status"),
                    "warnings": list(res.get("warnings") or [])})
    return out


def check_chosen_letter(text: str, candidate: Dict[str, Any], jd: str = "") -> List[str]:
    """Problems that must block saving a variant: any number not in the profile or posting. Style warnings do not block."""
    import json
    try:
        from .cover_letter_generator import build_safe_profile, validate_letter
    except ImportError:  # pragma: no cover
        from cover_letter_generator import build_safe_profile, validate_letter  # type: ignore
    profile_text = json.dumps(build_safe_profile({"candidate": candidate}), default=str)
    return [i for i in validate_letter(text, profile_text, jd) if i.startswith("Numbers not found") or "placeholder" in i]


# ── 3. Interview prep ────────────────────────────────────────────────────────
def interview_prep(candidate: Dict[str, Any], jd_text: str, title: str = "", company: str = "") -> Dict[str, Any]:
    """Likely questions from the posting's requirements. A note is only ever a CV line or the owner's confirmed sentence
    (copied word for word); a requirement with no evidence gets a "do not claim it" note instead."""
    from . import cv_master, jd_analyzer  # noqa: WPS433
    if not (jd_text or "").strip():
        return {"ok": False, "error": "No job description saved for this job, so no questions can be drawn from it.", "questions": []}
    info = jd_analyzer.analyze_jd(jd_text, title=title, company=company)
    master = cv_master.build_structured_master(candidate)
    reqs = info.get("requirements", {}) or {}
    confirmed = {str(c.get("skill", "")).lower(): str(c.get("evidence", "")) for c in cv_master.confirmed_experience(candidate)}
    questions: List[Dict[str, Any]] = []
    seen = set()
    for tier in ("must_have", "strong", "nice_to_have"):
        for term in reqs.get(tier, []) or []:
            key = str(term).strip().lower()
            if not key or key in seen or len(questions) >= 12:
                continue
            seen.add(key)
            ev = cv_master.has_evidence(term, master)
            if key in confirmed:
                questions.append({"q": f"Tell me about your experience with {term}.", "topic": term, "tier": tier,
                                  "basis": "confirmed", "note": confirmed[key]})
            elif ev.get("evidenced"):
                questions.append({"q": f"Tell me about your experience with {term}.", "topic": term, "tier": tier,
                                  "basis": "cv", "note": str(ev.get("snippet") or "")})
            else:
                questions.append({"q": f"The role asks for {term}. How would you handle that gap?", "topic": term, "tier": tier,
                                  "basis": "gap", "note": "Not on your CV. Say so plainly and describe how you learn; do not claim it."})
    for k in info.get("knockouts", []) or []:
        questions.append({"q": f"Can you confirm: {k.get('evidence')}?", "topic": str(k.get("category") or "requirement"), "tier": "knockout",
                          "basis": "gap", "note": "Answer with your real situation."})
    gap = (info.get("seniority") or {}).get("gap_note")
    if gap:
        questions.append({"q": "This role looks more senior than your dates show. Why are you ready for it?", "topic": "seniority",
                          "tier": "seniority", "basis": "gap", "note": str(gap)})
    questions.append({"q": f"Why {company or 'this company'}?", "topic": "motivation", "tier": "general", "basis": "gap",
                      "note": "Write your own reason. Nothing is pre-filled so nothing can be invented."})
    return {"ok": True, "questions": questions}


# ── 4. Calendar export ───────────────────────────────────────────────────────
def _esc(v: Any) -> str:
    return str(v or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def _fold(line: str) -> str:
    raw, out = line.encode("utf-8"), []
    while len(raw) > 75:
        cut = 75
        while cut > 0 and (raw[cut] & 0xC0) == 0x80:
            cut -= 1
        out.append(raw[:cut].decode("utf-8"))
        raw = b" " + raw[cut:]
    out.append(raw.decode("utf-8"))
    return "\r\n".join(out)


def _parse_day(v: Any) -> Optional[date]:
    s = str(v or "").strip()[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def build_ics(events: Iterable[Dict[str, Any]], now: Optional[datetime] = None) -> str:
    """events: {kind: "closing"|"interview", job_id, title, company, date: YYYY-MM-DD, time: HH:MM (interview), minutes, url, note}.
    Entries without a valid date are skipped. Closing dates are all-day; interviews use local (floating) time."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Job Finder//Pack calendar//EN", "CALSCALE:GREGORIAN"]
    count = 0
    for ev in events:
        day = _parse_day(ev.get("date"))
        if not day:
            continue
        kind = "interview" if ev.get("kind") == "interview" else "closing"
        label = f"{ev.get('title') or 'Job'} @ {ev.get('company') or ''}".strip(" @")
        uid = hashlib.sha1(f"{kind}|{ev.get('job_id')}|{day}|{ev.get('time', '')}".encode()).hexdigest()[:20] + "@job-finder"
        lines += ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}"]
        if kind == "interview" and re.fullmatch(r"\d{2}:\d{2}", str(ev.get("time") or "")):
            start = datetime.strptime(f"{day} {ev['time']}", "%Y-%m-%d %H:%M")
            mins = int(ev.get("minutes") or 60)
            lines += [f"DTSTART:{start:%Y%m%dT%H%M%S}", f"DTEND:{start + timedelta(minutes=mins):%Y%m%dT%H%M%S}"]
        else:
            lines += [f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}"]
        lines.append(f"SUMMARY:{_esc(('Interview: ' if kind == 'interview' else 'Applications close: ') + label)}")
        desc = "\n".join(x for x in (str(ev.get("note") or ""), str(ev.get("url") or "")) if x)
        if desc:
            lines.append(f"DESCRIPTION:{_esc(desc)}")
        if ev.get("url"):
            lines.append(f"URL:{_esc(ev['url'])}")
        lines.append("END:VEVENT")
        count += 1
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"
