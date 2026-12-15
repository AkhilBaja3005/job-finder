"""`job-finder digest`: the weekly summary, printed or emailed to you."""

import argparse
import os

from applications_tracker.digest import build_weekly_digest
from applications_tracker.outcomes import read_outcomes


def run(args: argparse.Namespace):
    subject, body = build_weekly_digest(read_outcomes(), days=max(1, int(getattr(args, "days", 7) or 7)))
    print(subject + "\n\n" + body)
    if not getattr(args, "send", False):
        return
    from job_finder_mcp.tools.profile_tools import load_profile_data
    to = ((load_profile_data() or {}).get("candidate", {}) or {}).get("email") or os.getenv("NOTIFY_EMAIL", "")
    if not to:
        print("No email address: set NOTIFY_EMAIL or add your email to your profile.")
        return
    from applications_tracker.scheduled_job_scanner import send_notification_email
    ok = send_notification_email(to_email=to, subject=subject, text_body=body, html_body="<pre>" + body + "</pre>")
    print("Sent." if ok else "Could not send the email.")
