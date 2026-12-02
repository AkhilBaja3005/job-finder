"""Finds replies from employers in the user's mailbox and says how each application should be marked.

Opt-in: it needs a mailbox address and an app password in the .env (REPLY_IMAP_USER, REPLY_IMAP_PASSWORD, and REPLY_IMAP_HOST,
default imap.gmail.com). It reads each message's sender, subject and text (the first 80 KB, HTML turned into text), never marks anything read, never
sends or deletes mail, and only looks at the last few weeks. Automated "we received your application" mails are ignored.
Matching is by company name, so it is a helper: the user can always change a status by hand."""
from __future__ import annotations

import email
import email.header
import imaplib
import re
from datetime import datetime, timedelta
from email.utils import parseaddr
from typing import Any, Dict, Iterable, List, Optional

# Statuses in the order an application moves through them. Only a later stage replaces an earlier one.
RANK = {"applied": 0, "replied": 1, "rejected": 2, "interview": 3, "offer": 4}
ACK = re.compile(r"(thank(?:s| you) for (?:applying|your application|your interest)|we(?:'ve| have)? received your application|application (?:received|confirmation)|your application (?:has been|was) (?:received|submitted)|we will review your application)", re.I)
REJECT = re.compile(r"(unfortunately|regret to inform|not (?:be )?(?:moving|proceeding) forward|will not be proceeding|other candidates|decided not to (?:proceed|move)|not (?:been )?successful|position has been filled)", re.I)
INTERVIEW = re.compile(r"(interview|phone screen|schedule a (?:call|chat|time)|book a (?:call|slot|time)|speak with you|next (?:steps|stage|round)|technical assessment|coding (?:test|challenge)|availability)", re.I)
OFFER = re.compile(r"(pleased to offer|offer of employment|we(?:'d| would) like to offer you|job offer)", re.I)


# Mail that is not a reply to an application: surveys, job alerts, and "your application was sent / successful" receipts.
NOISE = re.compile(r"(how did we do|rate your experience|love your feedback|take (?:a )?(?:short |quick )?survey|\bapply now\b|job alerts?\b|jobs? (?:for you|you may like|recommendations?)|new jobs? (?:matching|for)|"
                   r"application (?:was )?(?:sent|successful|submitted)|your application (?:was|has been) (?:sent|submitted|successful))", re.I)
# An interview that is clearly being arranged. A plain "next steps" or the word "interview" inside a receipt is not enough.
STRONG_INTERVIEW = re.compile(r"(invite you to (?:an? )?(?:interview|call|chat|assessment)|interview (?:invitation|request|slot)|schedule (?:an? )?(?:interview|call|chat|time)|"
                              r"book (?:an? )?(?:interview|call|slot|time)|phone screen|video interview|speak with you|technical assessment|coding (?:test|challenge))", re.I)


def classify(subject: str, body: str) -> Optional[str]:
    """'offer', 'interview', 'rejected', 'replied', or None for automated mail (receipts, surveys, job alerts)."""
    text = f"{subject}\n{body}"
    if OFFER.search(text):
        return "offer"
    if REJECT.search(text):
        return "rejected"
    if NOISE.search(f"{subject}\n{body[:400]}") and not STRONG_INTERVIEW.search(text):
        return None
    if STRONG_INTERVIEW.search(text):
        return "interview"
    if ACK.search(text):
        return None
    if INTERVIEW.search(text):
        return "interview"
    return "replied"


def _words(name: str) -> List[str]:
    stop = {"ltd", "limited", "inc", "llc", "plc", "the", "group", "company", "co", "uk", "labs", "technologies", "technology"}
    return [w for w in re.findall(r"[a-z0-9]+", (name or "").lower()) if w not in stop and len(w) > 1]


def mentions_company(company: str, sender: str, subject: str, body: str) -> bool:
    words = _words(company)
    if not words:
        return False
    domain = (parseaddr(sender)[1].split("@")[-1] if "@" in sender else "").lower()
    haystack = " ".join([sender.lower(), subject.lower(), body.lower()[:1500]])
    phrase = " ".join(words)
    return phrase in haystack or (len(words) == 1 and (words[0] in domain or re.search(rf"\b{re.escape(words[0])}\b", haystack) is not None))


def decode(value: Any) -> str:
    if not value:
        return ""
    parts = []
    for text, charset in email.header.decode_header(str(value)):
        parts.append(text.decode(charset or "utf-8", "replace") if isinstance(text, bytes) else text)
    return "".join(parts)


def _html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", html)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    import html as _h
    text = _h.unescape(text)
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()


def plain_text(msg: email.message.Message, limit: int = 6000) -> str:
    """The readable text of a message: its plain part, or the HTML part with the tags stripped (many employers send HTML only)."""
    plain = html = ""
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html") or part.get_content_disposition() == "attachment":
            continue
        payload = (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "replace")
        if ctype == "text/plain" and not plain:
            plain = payload
        elif ctype == "text/html" and not html:
            html = payload
    return (plain.strip() or _html_to_text(html))[:limit]


def best_stage(current: str, found: Iterable[str]) -> Optional[str]:
    """The furthest stage among the found replies, if it is further than the current one."""
    top = max(found, key=lambda s: RANK[s], default=None)
    return top if top and RANK[top] > RANK.get(current, 0) else None


def stage_of(status: str) -> str:
    s = (status or "").lower()
    for key in ("offer", "interview", "rejected", "replied"):
        if s.startswith(key):
            return key
    return "applied"


def fetch_messages(host: str, user: str, password: str, days: int = 30, limit: int = 600) -> List[Dict[str, str]]:
    since = (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")
    conn = imaplib.IMAP4_SSL(host, timeout=30)
    try:
        conn.login(user, password)
        conn.select("INBOX", readonly=True)
        _, data = conn.search(None, "SINCE", since)
        ids = (data[0] or b"").split()[-limit:]
        out = []
        for mid in ids:
            _, parts = conn.fetch(mid, "(BODY.PEEK[]<0.80000>)")  # the first 80 KB (the whole text of any normal mail), without marking it read
            raw = next((p[1] for p in parts if isinstance(p, tuple)), b"")
            msg = email.message_from_bytes(raw)
            out.append({"from": decode(msg.get("From")), "subject": decode(msg.get("Subject")), "body": plain_text(msg)})
        return out
    finally:
        try:
            conn.logout()
        except Exception:
            pass


def find_updates(applications: List[Dict[str, str]], messages: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """[{url, company, stage, subject}] for every application that has a further-along reply than its current status."""
    updates = []
    seen_updates: set = set()
    for app in applications:
        company, url = app.get("company", ""), app.get("url", "")
        if not company or not url:
            continue
        found, seen_subject = [], ""
        for m in messages:
            if mentions_company(company, m["from"], m["subject"], m["body"]):
                stage = classify(m["subject"], m["body"])
                if stage:
                    found.append(stage)
                    seen_subject = m["subject"] if RANK[stage] >= max((RANK[s] for s in found), default=0) else seen_subject
        new = best_stage(stage_of(app.get("status", "")), found)
        if new:
            key = (company.strip().lower(), new, seen_subject.strip().lower())
            if key in seen_updates:                   # the same mail matched by several rows of one company: list it once
                continue
            seen_updates.add(key)
            updates.append({"url": url, "company": company, "stage": new, "subject": seen_subject[:120]})
    return updates
