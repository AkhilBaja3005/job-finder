"""What happened to each application after it was found: timeline, outcomes, funnel, reminders, contacts, duplicates.

Everything here is plain functions over the tracker rows plus one small JSON file, applications_tracker/application_events.json,
keyed by job URL. Only real events are recorded (a stage change, a confirmed reply, a note the user typed); nothing is
guessed. Dates the workbook already holds (Date Found, Date Applied) are used as they are.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from applications_tracker.outcomes import site_of
from applications_tracker.replies import RANK, stage_of

CONFIRM_FIRST = 3                     # the first N reply-detected moves wait for the owner's yes
REMINDER_DAYS = (7, 14)
EVENT_KINDS = ("found", "approved", "pack_built", "applied", "replied", "interview", "offer", "rejected", "referral")
TIMELINE_LABELS = {"found": "Found", "approved": "Approved", "pack_built": "Pack built", "applied": "Applied", "replied": "Reply",
                   "interview": "Interview", "offer": "Offer", "rejected": "Rejected", "referral": "Referral asked"}


def store_path(ws: Path) -> Path:
    return Path(ws) / "applications_tracker" / "application_events.json"


def load_store(ws: Path) -> Dict[str, Any]:
    try:
        data = json.loads(store_path(ws).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("apps", {})
            data.setdefault("pending", [])
            data.setdefault("confirmed_moves", 0)
            return data
    except (OSError, ValueError):
        pass
    return {"apps": {}, "pending": [], "confirmed_moves": 0}


def save_store(ws: Path, store: Dict[str, Any]) -> None:
    path = store_path(ws)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _app(store: Dict[str, Any], url: str) -> Dict[str, Any]:
    return store["apps"].setdefault(url.strip(), {"events": [], "contacts": [], "referrals": [], "snoozed_until": "", "replied_on": ""})


def today_str(today: Optional[date] = None) -> str:
    return (today or date.today()).isoformat()


def record_event(ws: Path, url: str, kind: str, note: str = "", when: Optional[str] = None) -> None:
    """Adds one dated event. A repeat of the same kind on the same day is not added twice."""
    if not url or kind not in EVENT_KINDS:
        return
    store = load_store(ws)
    app = _app(store, url)
    day = (when or today_str())[:10]
    if any(e["kind"] == kind and e["date"] == day for e in app["events"]):
        return
    app["events"].append({"kind": kind, "date": day, "note": note[:160]})
    save_store(ws, store)


STAGE_EVENT = {"applied": "applied", "replied": "replied", "interview": "interview", "offer": "offer", "rejected": "rejected"}


def record_stage(ws: Path, url: str, stage: str, note: str = "") -> None:
    kind = STAGE_EVENT.get(stage)
    if kind:
        record_event(ws, url, kind, note)


def _day(value: Any) -> str:
    """'2026-11-02' from a date, a datetime or text; '' when it is not a date."""
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    text = str(value or "").strip()[:10]
    return text if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else ""


# ── timeline ─────────────────────────────────────────────────────────────────────
def timeline(row: Dict[str, Any], store: Dict[str, Any]) -> List[Dict[str, str]]:
    """Found, approved, pack built, applied, reply, interview and outcome, oldest first. Only steps with a known date."""
    steps: List[Dict[str, str]] = []
    if _day(row.get("found")):
        steps.append({"kind": "found", "date": _day(row["found"]), "note": ""})
    if _day(row.get("applied_on")):
        steps.append({"kind": "applied", "date": _day(row["applied_on"]), "note": ""})
    if _day(row.get("pack_built")):
        steps.append({"kind": "pack_built", "date": _day(row["pack_built"]), "note": ""})
    for ref in store["apps"].get((row.get("url") or "").strip(), {}).get("referrals", []):
        if _day(ref.get("asked_on")):
            steps.append({"kind": "referral", "date": _day(ref["asked_on"]), "note": f"{ref['name']} ({ref.get('status', 'asked')})"})
    steps += [dict(e) for e in store["apps"].get((row.get("url") or "").strip(), {}).get("events", [])]
    seen, out = set(), []
    for s in sorted(steps, key=lambda s: (s["date"], EVENT_KINDS.index(s["kind"]))):
        if (s["kind"], s["date"]) in seen:
            continue
        seen.add((s["kind"], s["date"]))
        out.append({**s, "label": TIMELINE_LABELS[s["kind"]]})
    return out


# ── duplicates ───────────────────────────────────────────────────────────────────
_TITLE_NOISE = re.compile(r"\b(m/f/d|f/m/d|w/m/d|remote|hybrid|uk|london|full[- ]time|contract|permanent)\b|\([^)]*\)", re.I)
_LEVEL_WORDS = {"sr": "senior", "jr": "junior"}
_COMPANY_NOISE = {"ltd", "limited", "inc", "llc", "plc", "the", "group", "co", "corp", "corporation", "gmbh"}


def norm_title(title: str) -> str:
    text = _TITLE_NOISE.sub(" ", str(title or "").lower())
    words = [_LEVEL_WORDS.get(w, w) for w in re.findall(r"[a-z0-9+#]+", text)]
    return " ".join(words)


def norm_company(name: str) -> str:
    return " ".join(w for w in re.findall(r"[a-z0-9]+", str(name or "").lower()) if w not in _COMPANY_NOISE)


def dup_key(company: str, title: str) -> str:
    c, t = norm_company(company), norm_title(title)
    return f"{c}|{t}" if c and t else ""


def find_duplicate(company: str, title: str, url: str, rows: Iterable[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """An existing application for the same company and normalised title under a different URL (e.g. LinkedIn vs Greenhouse)."""
    key = dup_key(company, title)
    if not key:
        return None
    for r in rows:
        if (r.get("url") or "").strip() != (url or "").strip() and dup_key(r.get("company", ""), r.get("title", "")) == key:
            return {"company": r.get("company", ""), "title": r.get("title", ""), "platform": r.get("platform") or site_of(r.get("url", "")),
                    "status": r.get("status", ""), "url": r.get("url", "")}
    return None


def duplicate_groups(rows: Iterable[Dict[str, Any]]) -> Dict[str, List[str]]:
    """{url: [platforms of the other copies]} for every row that has a twin on another URL."""
    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        k = dup_key(r.get("company", ""), r.get("title", ""))
        if k and r.get("url"):
            groups[k].append(r)
    out: Dict[str, List[str]] = {}
    for members in groups.values():
        urls = {m["url"] for m in members}
        if len(urls) < 2:
            continue
        for m in members:
            out[m["url"]] = sorted({o.get("platform") or site_of(o["url"]) for o in members if o["url"] != m["url"]})
    return out


# ── funnel and reply summary ─────────────────────────────────────────────────────
def _week_start(day: str) -> str:
    d = datetime.strptime(day, "%Y-%m-%d").date()
    return (d - timedelta(days=d.weekday())).isoformat()


def _first_dates(rows: Iterable[Dict[str, Any]], store: Dict[str, Any]) -> List[Dict[str, str]]:
    """Per row, the first date of each funnel stage (blank when it never happened or has no date)."""
    out = []
    for r in rows:
        tl = timeline(r, store)
        first: Dict[str, str] = {}
        for s in tl:
            first.setdefault(s["kind"], s["date"])
        stage = stage_of(r.get("status", ""))
        # A later stage implies the earlier ones happened, even when no date was recorded for them.
        out.append({"row": r, "stage": stage, **first})
    return out


def funnel(rows: List[Dict[str, Any]], store: Dict[str, Any], weeks: int = 8, today: Optional[date] = None) -> Dict[str, Any]:
    """Per week (Monday start), how many jobs were found, approved, applied, replied to and reached interview, plus totals."""
    today = today or date.today()
    start = (today - timedelta(days=today.weekday())) - timedelta(weeks=max(1, weeks) - 1)
    keys = ["found", "approved", "applied", "replied", "interview"]
    buckets = {(start + timedelta(weeks=i)).isoformat(): {k: 0 for k in keys} for i in range(max(1, weeks))}
    totals = {k: 0 for k in keys}
    for item in _first_dates(rows, store):
        for k in keys:
            when = item.get(k)
            if k == "replied" and not when:                    # an interview or offer is also a reply
                when = item.get("interview") or item.get("offer") or item.get("rejected") or ""
            if not when:
                continue
            totals[k] += 1
            wk = _week_start(when)
            if wk in buckets:
                buckets[wk][k] += 1
    return {"weeks": [{"week": w, **v} for w, v in buckets.items()], "totals": totals}


def _level_of(row: Dict[str, Any]) -> str:
    return (row.get("level") or "").strip() or "Unknown"


def reply_summary(rows: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """Which platform and which level got the most replies. Counts only applications that were actually applied to."""
    def build(keyfn) -> List[Dict[str, Any]]:
        agg: Dict[str, Dict[str, int]] = defaultdict(lambda: {"applied": 0, "replies": 0, "interviews": 0})
        for r in rows:
            rank = RANK[stage_of(r.get("status", ""))]
            if rank == 0 and not re.search(r"appl|submitted", r.get("status", ""), re.I):
                continue
            a = agg[keyfn(r)]
            a["applied"] += 1
            a["replies"] += 1 if rank >= RANK["replied"] else 0
            a["interviews"] += 1 if rank >= RANK["interview"] else 0
        out = [{"name": k, **v, "rate": round(100 * v["replies"] / v["applied"]) if v["applied"] else 0} for k, v in agg.items()]
        return sorted(out, key=lambda x: (-x["rate"], -x["applied"], x["name"]))
    return {"by_platform": build(lambda r: (r.get("platform") or site_of(r.get("url", "")) or "Unknown")), "by_level": build(_level_of)}


# ── follow-up reminders ──────────────────────────────────────────────────────────
EMAIL = re.compile(r"^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$")
DEFAULT_FOLLOWUP_DAYS = 7


def contact_email(app: Dict[str, Any]) -> str:
    """The first recruiter email the owner saved for this application. Never guessed."""
    for c in app.get("contacts") or []:
        mail = str(c.get("email") or "").strip()
        if EMAIL.match(mail):
            return mail
    return ""


def reminders(rows: Iterable[Dict[str, Any]], store: Dict[str, Any], today: Optional[date] = None, after: Optional[int] = None) -> List[Dict[str, Any]]:
    """Applications still at 'applied' with no reply, not snoozed, not dismissed and not marked replied. Longest wait first.

    `after` is the owner's number of quiet days before one shows up. Without it the older rule applies: 7 or 14+ days.
    A reply found in the mailbox moves the status past 'applied' (see replies.py), so those rows never get here.
    Each item carries the recruiter's email only when the owner saved one."""
    today = today or date.today()
    out = []
    for r in rows:
        if stage_of(r.get("status", "")) != "applied" or not re.search(r"appl|submitted", r.get("status", ""), re.I):
            continue
        applied = _day(r.get("applied_on"))
        app = store["apps"].get((r.get("url") or "").strip(), {})
        if not applied or app.get("replied_on") or app.get("followup_dismissed"):
            continue
        if app.get("snoozed_until") and app["snoozed_until"] > today.isoformat():
            continue
        age = (today - datetime.strptime(applied, "%Y-%m-%d").date()).days
        if after is not None:
            due = after if age >= max(1, int(after)) else 0
        else:
            due = max([d for d in REMINDER_DAYS if age >= d], default=0)
        if due:
            out.append({"url": r.get("url", ""), "company": r.get("company", ""), "title": r.get("title", ""), "days": age, "due": due,
                        "applied_on": applied, "email": contact_email(app)})
    return sorted(out, key=lambda x: -x["days"])


def dismiss_followup(ws: Path, url: str) -> None:
    """Stops reminding about this application. The tracker row is not touched."""
    store = load_store(ws)
    _app(store, url)["followup_dismissed"] = True
    save_store(ws, store)


def snooze(ws: Path, url: str, days: int = 3, today: Optional[date] = None) -> str:
    store = load_store(ws)
    until = ((today or date.today()) + timedelta(days=max(1, int(days)))).isoformat()
    _app(store, url)["snoozed_until"] = until
    save_store(ws, store)
    return until


def mark_replied(ws: Path, url: str, today: Optional[date] = None) -> None:
    store = load_store(ws)
    _app(store, url)["replied_on"] = today_str(today)
    save_store(ws, store)
    record_event(ws, url, "replied", "Marked by you")


# ── contacts ─────────────────────────────────────────────────────────────────────
def add_contact(ws: Path, url: str, name: str, linkedin: str = "", last_contact: str = "", email: str = "") -> Dict[str, Any]:
    name, linkedin, email = (name or "").strip()[:80], (linkedin or "").strip()[:300], (email or "").strip()[:120]
    if email and not EMAIL.match(email):
        return {"ok": False, "error": "That email address does not look right."}
    if not (url or "").strip() or not name:
        return {"ok": False, "error": "Enter the contact's name."}
    if linkedin and not re.match(r"^https?://", linkedin):
        return {"ok": False, "error": "The LinkedIn link must be a web address starting with https"}
    last = _day(last_contact) or ""
    if (last_contact or "").strip() and not last:
        return {"ok": False, "error": "Enter the last contact date as YYYY-MM-DD."}
    store = load_store(ws)
    contacts = _app(store, url)["contacts"]
    for c in contacts:
        if c["name"].lower() == name.lower():
            c.update({"linkedin": linkedin or c.get("linkedin", ""), "last_contact": last or c.get("last_contact", ""), "email": email or c.get("email", "")})
            break
    else:
        contacts.append({"name": name, "linkedin": linkedin, "last_contact": last, "email": email})
    save_store(ws, store)
    return {"ok": True, "contacts": contacts}


def remove_contact(ws: Path, url: str, name: str) -> Dict[str, Any]:
    store = load_store(ws)
    app = _app(store, url)
    app["contacts"] = [c for c in app["contacts"] if c["name"].lower() != (name or "").strip().lower()]
    save_store(ws, store)
    return {"ok": True, "contacts": app["contacts"]}


# ── referral asks ────────────────────────────────────────────────────────────────
REFERRAL_STATUSES = ("asked", "replied", "referred", "declined")
REFERRAL_NUDGE_DAYS = 7


def referrals_of(store: Dict[str, Any], url: str) -> List[Dict[str, Any]]:
    return store["apps"].get((url or "").strip(), {}).get("referrals", [])


def add_referral(ws: Path, url: str, name: str, linkedin: str = "", asked_on: str = "", status: str = "asked",
                 last_follow_up: str = "", today: Optional[date] = None) -> Dict[str, Any]:
    """Records who the owner asked for a referral on this application. Same name again updates that entry.
    A new ask with no date is dated today; follow-up stays empty unless the owner gives one."""
    name, linkedin = (name or "").strip()[:80], (linkedin or "").strip()[:300]
    status = (status or "asked").strip().lower()
    if not (url or "").strip() or not name:
        return {"ok": False, "error": "Enter the name of the person you asked."}
    if linkedin and not re.match(r"^https?://", linkedin):
        return {"ok": False, "error": "The LinkedIn link must be a web address starting with https"}
    if status not in REFERRAL_STATUSES:
        return {"ok": False, "error": "Status must be one of: " + ", ".join(REFERRAL_STATUSES) + "."}
    dates = {}
    for key, raw in (("asked_on", asked_on), ("last_follow_up", last_follow_up)):
        dates[key] = _day(raw)
        if (raw or "").strip() and not dates[key]:
            return {"ok": False, "error": "Enter dates as YYYY-MM-DD."}
    store = load_store(ws)
    refs = _app(store, url).setdefault("referrals", [])
    for r in refs:
        if r["name"].lower() == name.lower():
            r.update({"linkedin": linkedin or r.get("linkedin", ""), "asked_on": dates["asked_on"] or r.get("asked_on", ""),
                      "status": status, "last_follow_up": dates["last_follow_up"] or r.get("last_follow_up", "")})
            break
    else:
        refs.append({"name": name, "linkedin": linkedin, "asked_on": dates["asked_on"] or today_str(today), "status": status,
                     "last_follow_up": dates["last_follow_up"]})
    save_store(ws, store)
    return {"ok": True, "referrals": refs}


def remove_referral(ws: Path, url: str, name: str) -> Dict[str, Any]:
    store = load_store(ws)
    app = _app(store, url)
    app["referrals"] = [r for r in app.setdefault("referrals", []) if r["name"].lower() != (name or "").strip().lower()]
    save_store(ws, store)
    return {"ok": True, "referrals": app["referrals"]}


def referral_nudges(rows: Iterable[Dict[str, Any]], store: Dict[str, Any], today: Optional[date] = None) -> List[Dict[str, Any]]:
    """Referral asks still at 'asked' for more than 7 days. The clock runs from the later of the ask and the last follow-up."""
    today = today or date.today()
    names = {(r.get("url") or "").strip(): r for r in rows}
    out = []
    for url, app in store["apps"].items():
        for ref in app.get("referrals", []):
            since = _day(ref.get("last_follow_up")) or _day(ref.get("asked_on"))
            if ref.get("status") != "asked" or not since:
                continue
            since = max(since, _day(ref.get("asked_on")) or since)
            days = (today - datetime.strptime(since, "%Y-%m-%d").date()).days
            if days > REFERRAL_NUDGE_DAYS:
                row = names.get(url, {})
                out.append({"url": url, "company": row.get("company", ""), "title": row.get("title", ""), "name": ref["name"],
                            "linkedin": ref.get("linkedin", ""), "days": days})
    return sorted(out, key=lambda x: -x["days"])


# ── confirmation of reply-detected moves ─────────────────────────────────────────
def queue_or_apply(ws: Path, changes: List[Dict[str, str]], confirm_first: int = CONFIRM_FIRST) -> Dict[str, List[Dict[str, str]]]:
    """Splits detected moves: while fewer than `confirm_first` moves have been confirmed by the owner, they wait in 'pending'."""
    store = load_store(ws)
    if store["confirmed_moves"] >= confirm_first:
        return {"apply": changes, "queued": []}
    known = {(p["url"], p["stage"]) for p in store["pending"]}
    queued = []
    for c in changes:
        if (c["url"], c["stage"]) not in known:
            store["pending"].append({"url": c["url"], "company": c.get("company", ""), "stage": c["stage"], "subject": c.get("subject", "")})
            known.add((c["url"], c["stage"]))
        queued.append(c)
    save_store(ws, store)
    return {"apply": [], "queued": queued}


def pending_moves(ws: Path) -> List[Dict[str, str]]:
    return load_store(ws)["pending"]


def resolve_pending(ws: Path, url: str, stage: str, accept: bool) -> Optional[Dict[str, str]]:
    """Removes one pending move. Accepting it counts toward the first N and returns the move for the caller to apply."""
    store = load_store(ws)
    hit = next((p for p in store["pending"] if p["url"] == url and p["stage"] == stage), None)
    if not hit:
        return None
    store["pending"].remove(hit)
    if accept:
        store["confirmed_moves"] += 1
    save_store(ws, store)
    return hit if accept else {}


# ── CSV export ───────────────────────────────────────────────────────────────────
EXPORT_COLUMNS = ["company", "title", "platform", "level", "status", "ats", "found", "applied_on", "contacts", "referrals", "url"]


def to_csv(rows: Iterable[Dict[str, Any]], store: Dict[str, Any]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(EXPORT_COLUMNS)
    for r in rows:
        contacts = "; ".join(
            c["name"] + (f" ({c['linkedin']})" if c.get("linkedin") else "") + (f" last {c['last_contact']}" if c.get("last_contact") else "")
            for c in store["apps"].get((r.get("url") or "").strip(), {}).get("contacts", []))
        referrals = "; ".join(
            f"{x['name']} [{x.get('status', '')}]" + (f" ({x['linkedin']})" if x.get("linkedin") else "") + (f" asked {x['asked_on']}" if x.get("asked_on") else "")
            + (f" follow-up {x['last_follow_up']}" if x.get("last_follow_up") else "") for x in referrals_of(store, r.get("url") or ""))
        vals = [_day(r.get(c)) if c in ("found", "applied_on") else contacts if c == "contacts" else referrals if c == "referrals" else r.get(c, "") for c in EXPORT_COLUMNS]
        # Cells that start with = + - @ would run as formulas in a spreadsheet; prefix a quote.
        w.writerow(["'" + v if isinstance(v, str) and v[:1] in "=+-@" else v for v in vals])
    return buf.getvalue()


def dashboard(rows: List[Dict[str, Any]], ws: Path, today: Optional[date] = None, followup_days: Optional[int] = None) -> Dict[str, Any]:
    store = load_store(ws)
    return {"funnel": funnel(rows, store, today=today), "summary": reply_summary(rows), "reminders": reminders(rows, store, today, followup_days),
            "referral_nudges": referral_nudges(rows, store, today),
            "pending": store["pending"], "duplicates": duplicate_groups(rows), "confirm_first": CONFIRM_FIRST,
            "confirmed_moves": store["confirmed_moves"], "generated": time.strftime("%Y-%m-%d")}
