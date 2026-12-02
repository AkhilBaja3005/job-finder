"""Company watchlist: matching, one alert per job, Api wiring, Review flags."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MACAPP = Path(__file__).resolve().parents[2] / "macapp"
sys.path.insert(0, str(MACAPP))

import watchlist  # noqa: E402


def test_parse_names_dedupes_and_splits():
    assert watchlist.parse_names("DeepMind, Monzo\nmonzo ltd\n\n") == ["DeepMind", "Monzo"]
    assert watchlist.parse_names(["A", " ", "a Inc"]) == ["A"]
    assert watchlist.parse_names(None) == []


def test_is_watched_ignores_case_and_suffix():
    names = ["Monzo", "Google DeepMind"]
    assert watchlist.is_watched("MONZO Ltd.", names)
    assert watchlist.is_watched("google deepmind", names)
    assert not watchlist.is_watched("Monzo Bank Holdings Ltd", names)
    assert not watchlist.is_watched("", names)


def test_new_hits_only_new_unseen_watched():
    rows = [
        {"Company": "Monzo", "Job Role": "SWE", "Job URL": "u1", "Status": "New"},
        {"Company": "Monzo", "Job Role": "SWE2", "Job URL": "u2", "Status": "Applied"},
        {"Company": "Other", "Job Role": "X", "Job URL": "u3", "Status": "New"},
        {"Company": "Monzo", "Job Role": "Seen", "Job URL": "u4", "Status": "New"},
    ]
    hits = watchlist.new_hits(rows, ["Monzo"], ["u4"])
    assert [h["Job URL"] for h in hits] == ["u1"]
    assert watchlist.alert_text(hits) == "Monzo: SWE"
    assert watchlist.alert_text(hits * 3).endswith("and 2 more at companies you watch")


def test_api_watchlist_alerts_once_and_flags_jobs(tmp_path, monkeypatch):
    import scan_panel
    from services import searches
    from services.excel_tracker import ExcelTracker, record_from_payload

    monkeypatch.setattr(scan_panel, "GATE_ENABLED", False)
    monkeypatch.setattr(scan_panel, "workspace_dir", lambda: tmp_path)
    monkeypatch.setattr(scan_panel, "app_support_dir", lambda: tmp_path)
    monkeypatch.setenv("JOB_FINDER_ROOT", str(tmp_path))
    sent = []
    monkeypatch.setattr(scan_panel, "notify", lambda t, m: sent.append((t, m)))
    api = scan_panel.Api([sys.executable])
    s, _ = searches.get_or_create("ai-intern", topic="ai", level="intern", location="London")
    searches.set_current(s.name)
    ExcelTracker(s.scanned).add_jobs([record_from_payload(
        {"company": "Monzo", "job_title": "SWE", "job_url": "https://m.co/1", "salary": "£50,000 a year",
         "sponsorship": "No sponsorship", "status": "New"})])

    assert api.save_watchlist("Monzo\nrevolut")["companies"] == ["Monzo", "revolut"]
    assert api.get_watchlist()["companies"] == ["Monzo", "revolut"]
    job = api.list_jobs("ai-intern")["jobs"][0]
    assert job["watch"] is True and job["salary"] == "£50,000 a year" and job["sponsorship"] == "No sponsorship"

    api._alert_watchlist()
    api._alert_watchlist()
    assert len(sent) == 1 and "Monzo" in sent[0][1]
    api.save_watchlist("")
    assert api.list_jobs("ai-intern")["jobs"][0]["watch"] is False


def test_ui_wired_and_mock_has_methods():
    js = (MACAPP / "panel" / "app.js").read_text(encoding="utf-8")
    mock = (MACAPP / "panel" / "dev" / "mock-api.js").read_text(encoding="utf-8")
    for needle in ('data-act="edit-watchlist"', 'call("save_watchlist"', 'id="rev-terms"', 'data-act="retry-links"'):
        assert needle in js, needle
    assert "save_watchlist" in mock and "get_watchlist" in mock
