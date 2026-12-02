"""Pay and visa-sponsorship terms read from a job description. Only what the text says; nothing is guessed."""
from __future__ import annotations

import re
from typing import Any, Dict

_NUM = r"\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?"
_CUR = r"[£$€]"
# "£45,000 - £55,000", "£45k to £55k", "$120K–150K", "£50,000 a year"
_RANGE = re.compile(
    rf"({_CUR})\s?({_NUM})\s?(k)?\s?(?:-|–|—|to)\s?(?:{_CUR}\s?)?({_NUM})\s?(k)?", re.I)
_SINGLE = re.compile(rf"({_CUR})\s?({_NUM})\s?(k)?\b", re.I)
_PERIOD = re.compile(r"(per\s+(?:year|annum|hour|day|month|week)|a\s+year|/\s?(?:yr|year|hr|hour|day)|p\.?a\.?\b|per\s+an\.?)", re.I)
_PAY_CONTEXT = re.compile(r"salary|compensation|pay\b|per\s+(?:year|annum|hour)|p\.?a\.?\b|ote|base|stipend|rate|a\s+year|/\s?(?:yr|hr)", re.I)

# money that is a perk or a company figure, not pay
_NOT_PAY = re.compile(r"budget|allowance|bonus|equity|stock|funding|raised|revenue|valuation|grant|discount|voucher|fee\b|"
                      r"relocation|referral|reimburse|contribution|pension|learning|wellbeing|insurance|worth|invest", re.I)
_NO_SPONSOR = re.compile(
    r"(?:no|not|cannot|can'?t|unable\s+to|do(?:es)?\s+not|don'?t|will\s+not|won'?t)\s+(?:\w+\s+){0,4}?(?:offer\s+|provide\s+|support\s+)?"
    r"(?:visa\s+)?sponsor(?:ship)?"
    r"|without\s+(?:the\s+need\s+for\s+)?(?:visa\s+)?sponsorship"
    r"|sponsorship\s+(?:is\s+)?(?:not|unavailable)"
    r"|must\s+(?:already\s+)?(?:have|hold)\s+(?:the\s+)?(?:existing\s+)?right\s+to\s+work"
    r"|(?:authori[sz]ed|eligible|entitled)\s+to\s+work\s+(?:in\s+the\s+\w+\s+)?without",
    re.I)
_YES_SPONSOR = re.compile(
    r"(?:visa\s+)?sponsorship\s+(?:is\s+)?(?:available|offered|provided|possible|supported)"
    r"|(?:we|can|will|able\s+to|happy\s+to)\s+(?:\w+\s+){0,2}(?:offer|provide|support|sponsor)\s+(?:\w+\s+){0,2}(?:visa|skilled\s+worker|work\s+permit|sponsorship)"
    r"|(?:licensed|licenced)\s+(?:visa\s+)?sponsor|skilled\s+worker\s+visa\s+sponsorship|visa\s+sponsorship\s+(?:for|to)"
    r"|relocation\s+and\s+visa",
    re.I)


def _amount(num: str, k: str) -> float:
    v = float(num.replace(",", ""))
    return v * 1000 if k else v


def _fmt(sym: str, v: float) -> str:
    return f"{sym}{v:,.0f}"


def parse_salary(text: str) -> str:
    """The pay the posting states, as '£45,000-£55,000 a year'. Empty when it states none."""
    text = text or ""
    for rx in (_RANGE, _SINGLE):
        for m in rx.finditer(text):
            window = text[max(0, m.start() - 60): m.end() + 40]
            before = re.split(r"[.\n;|]", text[max(0, m.start() - 35): m.start()])[-1]
            after = re.split(r"[.\n;|]", text[m.end(): m.end() + 35])[0]
            if _NOT_PAY.search(before + " " + after):
                continue
            if not _PAY_CONTEXT.search(window) and not (rx is _RANGE and m.group(3) and m.group(5)):
                continue
            if rx is _RANGE:
                sym, a, ka, b, kb = m.groups()
                lo, hi = _amount(a, ka or (kb if _amount(a, "") < 1000 else "")), _amount(b, kb)
                if lo > hi:
                    continue
                val = _fmt(sym, lo) + "-" + _fmt(sym, hi) if lo != hi else _fmt(sym, lo)
            else:
                sym, a, ka = m.groups()
                lo = _amount(a, ka)
                if lo < 1000 and not ka and not re.search(r"hour|hr|day", window, re.I):
                    continue
                val = _fmt(sym, lo)
            if (hi if rx is _RANGE else lo) < 5:
                continue
            period = _PERIOD.search(text[m.end(): m.end() + 30])
            if period:
                p = period.group(1).lower()
                suffix = " an hour" if "hour" in p or "hr" in p else " a day" if "day" in p else " a month" if "month" in p \
                    else " a week" if "week" in p else " a year"
                val += suffix
            return val
    return ""


def parse_sponsorship(text: str) -> str:
    """'No sponsorship' when the text rules sponsorship out, 'Sponsorship offered' when it offers it, else ''."""
    text = text or ""
    if _NO_SPONSOR.search(text):
        return "No sponsorship"
    if _YES_SPONSOR.search(text):
        return "Sponsorship offered"
    return ""


def enrich_job(job: Dict[str, Any]) -> Dict[str, Any]:
    """Fill job['salary'] (only when empty) and job['sponsorship'] from its description."""
    jd = job.get("description") or ""
    if not str(job.get("salary") or "").strip():
        sal = parse_salary(jd)
        if sal:
            job["salary"] = sal
    job["sponsorship"] = parse_sponsorship(jd)
    return job
