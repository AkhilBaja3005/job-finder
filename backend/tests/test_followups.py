"""Follow-up reminders: who is still waiting for a reply, the template draft, and the daily notification."""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "macapp"))
from applications_tracker import followups, lifecycle as lc  # noqa: E402
import alerts  # noqa: E402

TODAY = date(2026, 12, 8)


def row(url, applied_on, status="Applied", company="Acme", title="Data Analyst"):
    return {"company": company, "title": title, "url": url, "status": status, "applied_on": applied_on}


def test_waiting_after_n_days_skips_replied_snoozed_dismissed(tmp_path):
    rows = [row("a", "2026-11-30"), row("b", "2026-12-05"), row("c", "2026-11-01", status="Interview"),
            row("d", "2026-11-20"), row("e", "2026-11-21"), row("f", "2026-11-22"), row("g", "")]
    store = lc.load_store(tmp_path)
    assert [x["url"] for x in lc.reminders(rows, store, TODAY, after=7)] == ["d", "e", "f", "a"]
    lc.snooze(tmp_path, "d", 7, TODAY)
    lc.dismiss_followup(tmp_path, "e")
    lc.mark_replied(tmp_path, "f", TODAY)
    got = lc.reminders(rows, lc.load_store(tmp_path), TODAY, after=7)
    assert [(x["url"], x["days"]) for x in got] == [("a", 8)]
    assert [x["url"] for x in lc.reminders(rows, lc.load_store(tmp_path), TODAY, after=3)] == ["a", "b"]   # b: 3 days
    assert "d" in [x["url"] for x in lc.reminders(rows, lc.load_store(tmp_path), date(2026, 12, 16), after=7)]   # snooze ran out


def test_recruiter_email_only_when_saved_and_valid(tmp_path):
    rows = [row("a", "2026-11-20")]
    assert lc.reminders(rows, lc.load_store(tmp_path), TODAY, after=7)[0]["email"] == ""
    assert lc.add_contact(tmp_path, "a", "Jo", email="not an email")["ok"] is False
    assert lc.add_contact(tmp_path, "a", "Jo", email="jo@acme.com")["ok"]
    assert lc.reminders(rows, lc.load_store(tmp_path), TODAY, after=7)[0]["email"] == "jo@acme.com"


def test_draft_is_short_honest_and_has_no_to_line_without_email():
    d = followups.draft({"company": "Acme", "title": "Data Analyst", "applied_on": "2026-11-20", "email": ""}, "Sam Lee")
    assert d["to"] == "" and d["mailto"] == ""
    assert "20 November 2026" in d["body"] and "Data Analyst" in d["body"] and "Acme" in d["body"] and d["body"].endswith("Sam Lee")
    assert d["body"].split("\n\n")[1].count(". ") + 1 in (3, 4)          # 3 to 4 sentences
    assert "@" not in d["body"]
    with_mail = followups.draft({"company": "Acme", "title": "Data Analyst", "applied_on": "2026-11-20", "email": "jo@acme.com"})
    assert with_mail["mailto"].startswith("mailto:jo@acme.com?subject=") and with_mail["to"] == "jo@acme.com"
    assert "Best regards" not in with_mail["body"]                       # no name known: no invented sign-off


def test_daily_notification_once_per_day(tmp_path):
    sent = []
    send = lambda t, m: sent.append((t, m))  # noqa: E731
    items = [{"company": "Acme"}, {"company": "Beta"}]
    assert alerts.notify_followups(tmp_path, [], send, TODAY) == 0
    assert alerts.notify_followups(tmp_path, items, send, TODAY) == 2
    assert alerts.notify_followups(tmp_path, items, send, TODAY) == 0
    assert alerts.notify_followups(tmp_path, items, send, date(2026, 12, 9)) == 2
    assert "2 applications" in sent[0][1] and "Acme" in sent[0][1]



def test_mailto_keeps_plus_and_at_in_the_address_and_encodes_the_rest():
    item = {"company": "Acme & Co", "title": "ML Engineer / Research", "applied_on": "2026-11-30", "email": "jo+jobs@example.com"}
    d = followups.draft(item, "Akhil")
    assert d["to"] == "jo+jobs@example.com"
    assert d["mailto"].startswith("mailto:jo+jobs@example.com?subject=")
    assert " " not in d["mailto"] and "&Co" not in d["mailto"]      # spaces and a bare ampersand must be percent-encoded
    assert "Akhil" in d["body"]


def test_no_address_gives_no_mailto_link_and_missing_fields_still_draft():
    d = followups.draft({"company": "", "title": "", "applied_on": ""})
    assert d["mailto"] == "" and d["to"] == ""
    assert d["subject"] and d["body"].startswith("Hello,")
