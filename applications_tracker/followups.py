"""A short follow-up email for an application that has had no reply. Plain template, no AI, nothing is sent.

It states only what the tracker knows: the role, the company and the day the application went in. The To address is the
recruiter's email only when the owner saved one; it is never guessed from the company name."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional
from urllib.parse import quote


def _nice_day(iso: str) -> str:
    try:
        d = datetime.strptime(iso, "%Y-%m-%d")
    except (TypeError, ValueError):
        return ""
    return f"{d.day} {d.strftime('%B %Y')}"


def draft(item: Dict[str, Any], candidate_name: str = "") -> Dict[str, str]:
    """{'to', 'subject', 'body', 'mailto'} for one item from lifecycle.reminders(). 'to' is empty when no email is known."""
    company = str(item.get("company") or "").strip()
    title = str(item.get("title") or "").strip() or "open"
    day = _nice_day(str(item.get("applied_on") or ""))
    name = (candidate_name or "").strip()
    to = str(item.get("email") or "").strip()
    when = f" on {day}" if day else " recently"
    at = f" at {company}" if company else ""
    greet = f"Hello {company} hiring team," if company else "Hello,"
    body = (
        f"{greet}\n\n"
        f"I applied for the {title} role{at}{when} and wanted to check that my application reached the right person. "
        f"I am still interested in the role and happy to share anything else that would help. "
        f"If the position has moved on, a short note would be much appreciated. "
        f"Thank you for your time."
        + (f"\n\nBest regards,\n{name}" if name else "")
    )
    subject = f"Following up on my {title} application"
    safe_to = quote(to, safe="@+") if to else ""     # computed outside the f-string: nested same quotes are a SyntaxError before Python 3.12
    mailto = f"mailto:{safe_to}?subject={quote(subject)}&body={quote(body)}" if to else ""
    return {"to": to, "subject": subject, "body": body, "mailto": mailto}


def nudge_text(count: int, first_company: Optional[str] = None) -> str:
    """The one-line desktop notification for `count` applications with no reply."""
    if count <= 0:
        return ""
    if count == 1:
        return f"{first_company or 'One application'} has had no reply yet. Open Applications for a follow-up draft."
    return f"{count} applications have had no reply yet, including {first_company or 'one'}. Open Applications."
