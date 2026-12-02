import os
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "macapp"))
import alerts  # noqa: E402
import scan_panel  # noqa: E402


def test_reply_notified_once_and_only_real_stages(tmp_path):
    sent = []
    send = lambda t, m: sent.append((t, m))
    ch = [{"url": "u1", "company": "Acme", "stage": "interview"}, {"url": "u2", "company": "Zed", "stage": "applied"}]
    assert alerts.notify_replies(tmp_path, ch, send) == 1
    assert "Acme" in sent[0][1]
    assert alerts.notify_replies(tmp_path, ch, send) == 0
    assert len(sent) == 1


def test_closing_once_per_job_per_day(tmp_path):
    sent = []
    send = lambda t, m: sent.append(m)
    rows = [{"URL": "a", "Company": "Acme", "Closing Date": "2026-12-04"}, {"URL": "b", "Company": "Far", "Closing Date": "2026-12-30"},
            {"URL": "c", "Company": "Done", "Closing Date": "2026-12-03", "Applied": "Yes"}]
    d = date(2026, 12, 2)
    assert alerts.notify_closing(tmp_path, rows, scan_panel.count_closing_soon, send, d) == 1
    assert alerts.notify_closing(tmp_path, rows, scan_panel.count_closing_soon, send, d) == 0
    assert alerts.notify_closing(tmp_path, rows, scan_panel.count_closing_soon, send, date(2026, 12, 3)) == 1
    assert len(sent) == 2


def test_error_summary_counts_scrubs_and_skips_old(tmp_path):
    (tmp_path / "scan-1.log").write_text("\n".join([
        "Indeed Cloudflare Challenge triggered (status=403)", "Indeed RSS fetch skipped (HTTP Error 403: Forbidden)",
        "API key ...VQCw was rejected (401/403: deleted)", "Key ...x quota limit reached (429), rotating",
        "LinkedIn search error at offset 0: HTTP Error 429: Too Many Requests",
        "Scoring timed out after 25s", "fine line", "token AIza" + "a" * 30]))
    old = tmp_path / "scan-0.log"
    old.write_text("Cloudflare\n" * 50)
    t = time.time() - 30 * 86400
    os.utime(old, (t, t))
    r = alerts.error_summary(tmp_path, scrub=scan_panel.redact)
    got = {i["key"]: i["count"] for i in r["items"]}
    assert got == {"blocked": 2, "keys": 2, "linkedin": 1, "timeouts": 1}
    assert r["top"]["fix"] and r["text"].startswith("Last 7 days:") and r["runs"] == 1


def test_error_summary_empty(tmp_path):
    r = alerts.error_summary(tmp_path / "nope")
    assert r["items"] == [] and r["top"] is None and "no problems" in r["text"]


def test_notify_pref_default_on_and_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_FINDER_APP_HOME", str(tmp_path))
    monkeypatch.setattr(scan_panel, "GATE_ENABLED", False)
    assert scan_panel.load_app_prefs()["notify"] is True
    scan_panel.Api(["x"]).save_app_prefs({"notify": False})
    assert scan_panel.load_app_prefs()["notify"] is False
