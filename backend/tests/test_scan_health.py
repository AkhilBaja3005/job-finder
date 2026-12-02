"""Scan health: dead-key warning, pre-scan check, LinkedIn cool-down countdown, dropped-job reasons."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "macapp"))

import pytest  # noqa: E402

import scan_panel as panel  # noqa: E402
from backend.services import job_searcher as js  # noqa: E402
from backend.services import scan_health as sh  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_FINDER_ROOT", str(tmp_path))
    for k in list(os.environ):
        if k.startswith("GEMINI_API_KEY"):
            monkeypatch.delenv(k)
    js._DEAD_GEMINI_KEYS.clear()
    js._linkedin_block_until = 0.0
    yield tmp_path
    js._DEAD_GEMINI_KEYS.clear()
    js._linkedin_block_until = 0.0


def test_gemini_state_missing_dead_ok():
    assert sh.gemini_state([], saved_dead=[])["status"] == "missing"
    assert sh.gemini_state(["abcdefgh1234"], dead_now=["abcdefgh1234"], saved_dead=[])["status"] == "dead"
    assert sh.gemini_state(["abcdefgh1234"], saved_dead=["1234"])["status"] == "dead"
    s = sh.gemini_state(["aaaaaaaa1111", "bbbbbbbb2222"], saved_dead=["1111"])
    assert (s["status"], s["live"], s["dead"]) == ("ok", 1, 1)


def test_dead_key_is_shared_with_the_panel_process(ws, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaDeadKey000001234")
    assert js.gemini_health()["status"] == "ok"
    js._DEAD_GEMINI_KEYS.add("AIzaDeadKey000001234")
    js._share_health("note_gemini_dead", "AIzaDeadKey000001234")
    assert js.gemini_health()["status"] == "dead"
    (ws / ".env").write_text("GEMINI_API_KEY=AIzaDeadKey000001234\n")
    assert panel.live_health(ws)["gemini"]["status"] == "dead"
    (ws / ".env").write_text("GEMINI_API_KEY=AIzaFreshKey009999\n")      # a replaced key is not flagged
    assert panel.live_health(ws)["gemini"]["status"] == "ok"
    (ws / ".env").write_text("")
    assert panel.live_health(ws)["gemini"]["status"] == "missing"


def test_keyword_reason_names_the_cause():
    dead = {"status": "dead"}
    assert "rejected" in sh.keyword_reason(dead, True, True)
    assert "no Gemini key" in sh.keyword_reason({"status": "missing"}, True, True)
    assert "no job description" in sh.keyword_reason(dead, False, True)
    assert "off" in sh.keyword_reason({"status": "ok"}, True, False)


def test_linkedin_cool_down_is_visible_across_processes(ws):
    assert js.linkedin_cool_down_remaining() == 0
    js._linkedin_cool_down(30)
    assert 28 <= js.linkedin_cool_down_remaining() <= 30
    assert 28 <= sh.linkedin_remaining() <= 30                       # what the panel reads
    assert panel.live_health(ws, running=True)["linkedin_wait"] >= 28
    assert panel.live_health(ws, running=False)["linkedin_wait"] == 0
    assert sh.linkedin_remaining(now=time.time() + 60) == 0


def test_preflight_informs_and_never_blocks(ws, monkeypatch):
    monkeypatch.setenv("JOB_FINDER_MAX_TABS", "12")
    js._linkedin_cool_down(20)
    r = panel.preflight_report(ws)
    by = {i["id"]: i for i in r["items"]}
    assert set(by) == {"gemini", "linkedin", "chrome", "tabs", "disk"}
    assert by["gemini"]["level"] == "warn" and by["linkedin"]["level"] == "warn"
    assert "12 tabs" in by["tabs"]["detail"] and "GB" in by["disk"]["detail"] or "MB" in by["disk"]["detail"]
    assert r["worst"] in ("warn", "bad") and r["ok"] is True


def test_preflight_chrome_logins(ws, monkeypatch):
    monkeypatch.setattr(panel, "__file__", str(ws / "macapp" / "scan_panel.py"))
    cookies = ws / "backend" / "user_data" / "browser_use_chrome_session" / "Default" / "Cookies"
    cookies.parent.mkdir(parents=True)
    assert panel.chrome_logins(ws)["signed_in"] is False
    cookies.write_bytes(b"x" * 30000)                      # a big file is not a sign-in any more
    assert panel.chrome_logins(ws)["signed_in"] is False
    cookies.unlink()
    import sqlite3
    con = sqlite3.connect(cookies)
    con.execute("CREATE TABLE cookies (host_key TEXT, name TEXT, value BLOB)")
    con.execute("INSERT INTO cookies VALUES ('.linkedin.com', 'li_at', x'00')")
    con.commit(); con.close()
    got = panel.chrome_logins(ws)
    assert got["signed_in"] is True and got["sites"] == ["LinkedIn"]


def test_drop_reasons_and_counts():
    assert sh.reason_for("topic/level filter", "senior title") == "level"
    assert sh.reason_for("topic/level filter", "title has no intern keyword") == "level"
    assert sh.reason_for("topic/level filter", "off topic") == "off_topic"
    assert sh.reason_for("already tracked", "x") == "duplicate"
    assert sh.reason_for("same job, other site", "x") == "duplicate"
    assert sh.reason_for("closed", "x") == "closed"
    drops = [("topic/level filter", "A", "c", "LinkedIn", "senior title"), ("closed", "B", "c", "Reed", "closing date 2020-01-01 has passed"),
             ("already tracked", "C", "c", "Reed", "dup"), ("already tracked", "D", "c", "Reed", "dup")]
    counts = sh.count_reasons(sh.build_dropped(drops))
    assert counts == {"level": 1, "duplicate": 2, "closed": 1}
    assert sh.funnel_suffix(counts) == "1 wrong level, 2 duplicate, 1 closed"


def test_dropped_list_saved_and_read_per_search(tmp_path, ws, monkeypatch):
    drops = [("topic/level filter", "Senior X", "Co", "LinkedIn", "senior title"), ("closed", "Old", "Co", "Reed", "closing date 2020-01-01 has passed")]
    assert sh.save_dropped(str(tmp_path / "searches" / "s1"), drops, {"discovered": 5, "kept": 3})
    got = sh.load_dropped(str(tmp_path / "searches" / "s1"))
    assert got["counts"] == {"level": 1, "closed": 1} and got["discovered"] == 5 and len(got["dropped"]) == 2
    assert sh.load_dropped(str(tmp_path / "nothing")) == {"counts": {}, "dropped": []}


def test_api_list_dropped_and_job_reason(ws, monkeypatch):
    from backend.services import searches
    s, _ = searches.get_or_create("health-test", topics=["ml"], level="intern")
    sh.save_dropped(s.folder, [("closed", "Old", "Co", "Reed", "gone")])
    monkeypatch.setattr(panel, "GATE_ENABLED", False)           # CI turns the Google sign-in gate on
    api = panel.Api.__new__(panel.Api)
    monkeypatch.setattr(panel, "workspace_dir", lambda: ws)
    got = api.list_dropped("health-test")
    assert got["ok"] and got["counts"] == {"closed": 1} and got["dropped"][0]["title"] == "Old" and got["labels"]["closed"] == "Closed"
    assert panel.scored_reason({"Scored By": "Keyword", "Notes": "Scored by the keyword engine (Gemini key rejected (401/403))"}) == "Gemini key rejected (401/403)"
    assert panel.scored_reason({"Scored By": "AI", "Notes": ""}) == ""
    assert panel.scored_reason({"Scored By": "Listing estimate", "Notes": ""})


def test_scanner_wiring():
    src = (ROOT / "applications_tracker" / "scheduled_job_scanner.py").read_text(encoding="utf-8")
    assert "scan_health.funnel_suffix" in src and "scan_health.save_dropped" in src and '("closed"' in src
    assert "scan_health.keyword_reason" in src


def test_panel_wires_the_health_ui():
    js_src = (ROOT / "macapp" / "panel" / "app.js").read_text(encoding="utf-8")
    mock = (ROOT / "macapp" / "panel" / "dev" / "mock-api.js").read_text(encoding="utf-8")
    for needle in ('call("preflight")', 'call("list_dropped"', "geminiBannerHtml", 'id="cooldown"', 'id="funnel-line"',
                   'data-act="toggle-dropped"', "j.scored_reason", "r.health"):
        assert needle in js_src, needle
    for needle in ("preflight: async", "list_dropped: async", "health:"):
        assert needle in mock, needle
    assert js_src.count("geminiBannerHtml()") >= 3              # Search and Review both show it
