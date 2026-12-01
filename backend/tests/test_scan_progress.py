"""Live scan counters, the funnel line, dead API keys, and the intern/topic filter rescue."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "macapp"))

import scan_panel as panel  # noqa: E402
from backend.services import job_searcher as js  # noqa: E402
from backend.services.role_spec import resolve_spec  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def test_scan_counters_move_while_the_scan_runs():
    lines = ["[Discovery] Found 40 LinkedIn, 0 Indeed postings for 'x'",
             "[Discovery] Found 418 unique postings. Computing ATS matches..."]
    c = panel.count_progress(lines)
    assert c["found"] == 418 and c["skipped"] == 0 and c["position"] == 0
    lines += ["[Scan] Funnel: 418 discovered, 6 kept, 412 dropped (300 already tracked, 100 topic/level filter)",
              "[Scan] Reading 6 postings: descriptions, level and years required, fit score, closing date...",
              "[Scan]   ... 5/6 postings read"]
    c = panel.count_progress(lines)
    assert (c["found"], c["kept"], c["skipped"], c["position"]) == (418, 6, 412, 5)
    c = panel.count_progress(lines + ["[Scan] Read 6 postings in 12s."])
    assert c["position"] == 6


def test_errors_are_counted_not_always_zero():
    lines = ["[Job Searcher] LinkedIn search error at offset 0: HTTP Error 429: Too Many Requests",
             "[Direct ATS Search] Model gemini warning: 401 UNAUTHENTICATED. {...}",
             "all fine"]
    assert panel.count_progress(lines)["needs_review"] == 2


def test_apply_run_counters_unchanged():
    c = panel.count_progress(["[3/26] EXCELLENT MATCH: X @ Y", "   Application verified & submitted successfully for X @ Y"])
    assert (c["found"], c["position"], c["submitted"], c["kept"]) == (26, 3, 1, 0)


def test_scanner_prints_the_funnel_and_reads_every_five():
    src = (ROOT / "applications_tracker" / "scheduled_job_scanner.py").read_text(encoding="utf-8")
    assert '[Scan] Funnel: {len(jobs)} discovered, {len(fresh)} kept' in src
    assert "done % 5 == 0 or done == len(fresh)" in src


def test_dead_key_errors_are_recognised():
    msg = "401 UNAUTHENTICATED. The bound service account is deleted or disabled. ACCOUNT_STATE_INVALID"
    assert js._is_dead_key_error(msg)
    assert js._is_dead_key_error("403 PERMISSION_DENIED")
    assert not js._is_dead_key_error("429 RESOURCE_EXHAUSTED quota")
    assert not js._is_dead_key_error("timed out")


def test_generic_intern_title_is_rescued_by_a_topical_description():
    spec = resolve_spec(topic="ai engineer", level="intern", request=None, role=None, prefs={}, loose=False, exact=False)
    jd = "Build machine learning and AI engineer tooling. AI engineer projects, AI engineer mentoring. " * 5
    assert spec.matches("Data and Technology Intern", "")[0] is False                   # a stub proves nothing
    ok, why = spec.matches("Data and Technology Intern", jd)
    assert ok and "description" in why
    assert spec.matches("Credit Analyst Intern", "Credit risk and loans. " * 30)[0] is False   # unrelated stays out
    assert spec.matches("Senior AI Engineer", jd)[0] is False                                  # level rules still win


def test_save_search_creates_a_name_that_does_not_exist_yet(tmp_path, monkeypatch):
    """Logged crash: Api.save_search failed: KeyError "No search called 'Intern'" when that name was typed or left over."""
    monkeypatch.setattr(panel, "GATE_ENABLED", False)
    monkeypatch.setattr(panel, "workspace_dir", lambda: tmp_path)
    monkeypatch.setenv("JOB_FINDER_ROOT", str(tmp_path))
    api = panel.Api([sys.executable])
    res = api.save_search({"search": "Intern", "topics": ["ai engineer"], "level": "intern", "location": "London"})
    assert res["ok"] is True and res["search"] == "intern"
    assert any(s["name"] == "intern" for s in api.list_searches()["searches"])
    assert api.save_search({"search": "Ghost"})["ok"] is False          # nothing to create it from: a message, not a crash
