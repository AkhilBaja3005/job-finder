"""Add a job from a pasted link: link parsing, scrape + score + append, duplicates, failures, UI wiring."""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import fit_scorer, job_link  # noqa: E402
from services.excel_tracker import ExcelTracker  # noqa: E402

JD = ("We are hiring a Machine Learning Intern to build Python and PyTorch models. " * 4)
CAND = {"name": "A", "core_skills": ["Python", "PyTorch"], "work_experience": []}
PANEL = Path(__file__).resolve().parents[2] / "macapp" / "panel"


def _run(coro):
    return asyncio.run(coro)


def _patch(monkeypatch, scraped, ai=True):
    async def scrape(url):
        return scraped
    monkeypatch.setattr(job_link, "_scrape", scrape)
    monkeypatch.setattr(job_link, "is_public_http_url", lambda u: (True, ""))

    async def score(job, candidate, level=None, **kw):
        if not ai:
            return False
        job.update({"ats_score": 87, "score": 87, "scoring": "AI", "fit_summary": "Strong.",
                    "matched_skills": ["Python"], "missing_skills": []})
        return True
    monkeypatch.setattr(fit_scorer, "score_job", score)


def test_split_links_dedupes_and_accepts_lines_or_spaces():
    text = "https://a.com/1\nhttps://b.com/2  https://a.com/1,\n\n"
    assert job_link.split_links(text) == ["https://a.com/1", "https://b.com/2"]
    assert job_link.split_links("   ") == []
    assert len(job_link.split_links(" ".join(f"https://x.com/{i}" for i in range(50)))) == job_link.MAX_LINKS


def test_add_scores_and_appends_as_new_not_approved(monkeypatch, tmp_path):
    _patch(monkeypatch, {"title": "ML Intern", "company": "Acme", "description": JD})
    t = ExcelTracker(str(tmp_path / "scanned.xlsx"))
    r = _run(job_link.add_job_from_url("https://acme.io/jobs/1", t, CAND))
    assert r["status"] == "added" and r["fit"] == 87 and r["company"] == "Acme"
    row = t.rows()[0]
    assert row["Job Role"] == "ML Intern" and row["Platform"] == "Pasted link"
    assert row["Status"] == "New" and str(row.get("Approve") or "").lower() != "yes"
    assert row["Job URL"] == "https://acme.io/jobs/1" and row["Scored By"] == "AI"


def test_second_paste_of_same_link_is_duplicate(monkeypatch, tmp_path):
    _patch(monkeypatch, {"title": "ML Intern", "company": "Acme", "description": JD})
    t = ExcelTracker(str(tmp_path / "scanned.xlsx"))
    assert _run(job_link.add_job_from_url("https://acme.io/jobs/1", t, CAND))["status"] == "added"
    assert _run(job_link.add_job_from_url("https://acme.io/jobs/1", t, CAND))["status"] == "duplicate"
    assert len(t.rows()) == 1


def test_keyword_fallback_when_ai_unavailable(monkeypatch, tmp_path):
    _patch(monkeypatch, {"title": "ML Intern", "company": "Acme", "description": JD}, ai=False)
    t = ExcelTracker(str(tmp_path / "scanned.xlsx"))
    r = _run(job_link.add_job_from_url("https://acme.io/jobs/2", t, CAND))
    assert r["status"] == "added"
    assert t.rows()[0]["Scored By"] == "Keyword"


def test_failures_return_errors_and_write_nothing(monkeypatch, tmp_path):
    t = ExcelTracker(str(tmp_path / "scanned.xlsx"))
    monkeypatch.setattr(job_link, "is_public_http_url", lambda u: (False, "private address"))
    assert _run(job_link.add_job_from_url("http://127.0.0.1/x", t, CAND))["status"] == "error"
    _patch(monkeypatch, {"is_bot_blocked": True})
    assert "blocked" in _run(job_link.add_job_from_url("https://a.com/1", t, CAND))["error"]
    _patch(monkeypatch, {"title": "x", "company": "y", "description": "short"})
    assert "No job description" in _run(job_link.add_job_from_url("https://a.com/2", t, CAND))["error"]

    async def boom(url):
        raise RuntimeError("net")
    monkeypatch.setattr(job_link, "_scrape", boom)
    assert _run(job_link.add_job_from_url("https://a.com/3", t, CAND))["status"] == "error"
    assert t.rows() == []


def test_ui_wiring_present():
    js = (PANEL / "app.js").read_text(encoding="utf-8")
    assert 'data-act="add-links"' in js and 'call("add_job_links"' in js and "addLinkCard()" in js
    assert "add_job_links" in (PANEL / "dev" / "mock-api.js").read_text(encoding="utf-8")
    assert ".add-link" in (PANEL / "styles.css").read_text(encoding="utf-8")


def test_panel_api_add_job_links_lands_in_review(tmp_path, monkeypatch):
    sys.path.insert(0, str(PANEL.parent))
    import scan_panel
    from services import searches

    monkeypatch.setattr(scan_panel, "GATE_ENABLED", False)  # the sign-in lock is covered by test_mac_app
    monkeypatch.setattr(scan_panel, "workspace_dir", lambda: tmp_path)
    monkeypatch.setenv("JOB_FINDER_ROOT", str(tmp_path))
    _patch(monkeypatch, {"title": "ML Intern", "company": "Acme", "description": JD})
    api = scan_panel.Api([sys.executable])
    s, _ = searches.get_or_create("ai-intern", topic="ai", level="intern", location="London")
    searches.set_current(s.name)

    assert api.add_job_links("   ")["ok"] is False
    res = api.add_job_links("https://acme.io/jobs/9\nhttps://acme.io/jobs/9")
    assert res["ok"], res
    assert res["added"] == 1 and res["search"] == "ai-intern"
    jobs = api.list_jobs("ai-intern")["jobs"]
    assert len(jobs) == 1 and jobs[0]["role"] == "ML Intern" and jobs[0]["approved"] is False


def test_failure_reasons_and_retry_flags(monkeypatch, tmp_path):
    t = ExcelTracker(str(tmp_path / "s.xlsx"))
    r = _run(job_link.add_job_from_url("ftp://x", t, CAND))
    assert (r["reason"], r["retry"]) == ("invalid_link", False)
    _patch(monkeypatch, {"is_bot_blocked": True})
    r = _run(job_link.add_job_from_url("https://a.com/1", t, CAND))
    assert (r["reason"], r["retry"]) == ("blocked", False)
    _patch(monkeypatch, {"description": "short"})
    assert _run(job_link.add_job_from_url("https://a.com/2", t, CAND))["reason"] == "no_description"

    async def timeout(url):
        raise asyncio.TimeoutError()

    async def boom(url):
        raise ConnectionError("x")
    monkeypatch.setattr(job_link, "_scrape", timeout)
    r = _run(job_link.add_job_from_url("https://a.com/3", t, CAND))
    assert (r["reason"], r["retry"]) == ("timeout", True)
    monkeypatch.setattr(job_link, "_scrape", boom)
    r = _run(job_link.add_job_from_url("https://a.com/4", t, CAND))
    assert (r["reason"], r["retry"]) == ("unreachable", True)


def test_pasted_link_records_salary_and_sponsorship(monkeypatch, tmp_path):
    jd = JD + " Salary: £40,000 - £45,000 per annum. We cannot offer visa sponsorship."
    _patch(monkeypatch, {"title": "ML Intern", "company": "Acme", "description": jd})
    t = ExcelTracker(str(tmp_path / "s.xlsx"))
    assert _run(job_link.add_job_from_url("https://a.com/9", t, CAND))["status"] == "added"
    row = t.rows()[0]
    assert row["Salary"] == "£40,000-£45,000 a year"
    assert row["Sponsorship"] == "No sponsorship"


def test_workday_shell_page_is_a_retryable_failure_not_a_job(monkeypatch, tmp_path):
    t = ExcelTracker(str(tmp_path / "s.xlsx"))
    _patch(monkeypatch, {"title": "Careers", "company": "", "description": "x" * 171})
    r = _run(job_link.add_job_from_url("https://kla.wd1.myworkdayjobs.com/en-US/UR/job/Software-Engineer_2638274", t, CAND))
    assert (r["status"], r["reason"], r["retry"]) == ("error", "rate_limited", True)
    assert t.rows() == []
