"""Speed fixes found from a real 120-job run: ATS fast fails, the gh_jid slug guess, skipped hopeless fetches, remembered Indeed blocks."""
from __future__ import annotations

import asyncio
import os
import sys
import time

import httpx
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "applications_tracker"))

from backend.services import scraper


class _Resp:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


def _client(handler):
    class Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, **k): return handler(url)
    return Client


def _no_cache(monkeypatch):
    monkeypatch.setattr("services.jd_cache.cache_get", lambda u: None, raising=False)
    monkeypatch.setattr("services.jd_cache.cache_set", lambda u, r: None, raising=False)


def test_gh_slug_guess_uses_the_company_domain_not_www():
    assert scraper._gh_slug_guesses("https://www.janestreet.com/join-jane-street/apply/1?gh_jid=1") == ["janestreet"]
    assert scraper._gh_slug_guesses("https://careers.nebius.com/?gh_jid=5") == ["nebius"]
    assert scraper._gh_slug_guesses("https://www.my-firm.co.uk/jobs?gh_jid=5") == ["my-firm", "myfirm"]


def test_ats_urls_get_one_browser_attempt():
    assert scraper._is_ats_url("https://job-boards.eu.greenhouse.io/x/jobs/1")
    assert scraper._is_ats_url("https://www.stripe.com/jobs/search?gh_jid=8")
    assert not scraper._is_ats_url("https://www.linkedin.com/jobs/view/1")


def test_greenhouse_gh_jid_page_is_read_from_the_board_api(monkeypatch):
    _no_cache(monkeypatch)
    seen = []

    def handler(url):
        seen.append(url)
        if "/boards/janestreet/jobs/8964333002" in url and "boards-api.greenhouse.io" in url:
            return _Resp(200, {"title": "Quant", "content": "<p>" + "Trade things. " * 12 + "</p>"})
        return _Resp(404)

    monkeypatch.setattr(httpx, "AsyncClient", _client(handler))
    res = asyncio.run(scraper.scrape_job_description("https://www.janestreet.com/join-jane-street/apply/8964333002?gh_jid=8964333002"))
    assert res["title"] == "Quant" and "Trade things" in res["description"]
    assert any("janestreet" in u for u in seen)


def test_greenhouse_eu_board_tries_the_eu_api_first(monkeypatch):
    _no_cache(monkeypatch)
    seen = []

    def handler(url):
        seen.append(url)
        if url.startswith("https://boards-api.eu.greenhouse.io/v1/boards/physicsx/jobs/5035958101"):
            return _Resp(200, {"title": "ML", "content": "<p>" + "Model things. " * 12 + "</p>"})
        return _Resp(404)

    monkeypatch.setattr(httpx, "AsyncClient", _client(handler))
    res = asyncio.run(scraper.scrape_job_description("https://job-boards.eu.greenhouse.io/physicsx/jobs/5035958101"))
    assert res["title"] == "ML"
    assert seen[0].startswith("https://boards-api.eu.greenhouse.io/")


def test_closed_greenhouse_posting_fails_fast_without_a_browser(monkeypatch):
    _no_cache(monkeypatch)
    monkeypatch.setattr(httpx, "AsyncClient", _client(lambda url: _Resp(404)))

    async def boom(*a, **k):
        raise AssertionError("browser must not be used for a posting the API says is gone")
    monkeypatch.setattr(scraper, "_create_stealth_context", boom, raising=False)
    res = asyncio.run(scraper.scrape_job_description("https://job-boards.greenhouse.io/hrtechx/jobs/8217859003"))
    assert res["description"] == "" and "404" in res["error"]


def test_ashby_posting_no_longer_listed_fails_fast(monkeypatch):
    _no_cache(monkeypatch)
    monkeypatch.setattr(httpx, "AsyncClient", _client(lambda url: _Resp(200, {"jobs": [{"id": "other"}]})))
    res = asyncio.run(scraper.scrape_job_description("https://jobs.ashbyhq.com/acme/1aec9bbb-74d2-4353-9be3-207f15ec6a4b"))
    assert res["description"] == "" and "404" in res["error"]


def test_lever_404_fails_fast(monkeypatch):
    _no_cache(monkeypatch)
    monkeypatch.setattr(httpx, "AsyncClient", _client(lambda url: _Resp(404)))
    res = asyncio.run(scraper.scrape_job_description("https://jobs.lever.co/kpler/05358726-3031-4db6-b78a-a584d4c23830"))
    assert res["description"] == "" and "404" in res["error"]


def test_hopeless_listing_estimates_skip_the_page_fetch(monkeypatch):
    import scheduled_job_scanner as sjs
    monkeypatch.delenv("JOB_FINDER_SCAN_FETCH_MARGIN", raising=False)
    assert sjs._hopeless_estimate({"estimated": True, "ats_score": 30}, 70)          # 30 < 70 - 25
    assert not sjs._hopeless_estimate({"estimated": True, "ats_score": 55}, 70)      # within the margin: still worth reading
    assert not sjs._hopeless_estimate({"estimated": True, "ats_score": 30}, None)    # no minimum set
    assert not sjs._hopeless_estimate({"estimated": False, "ats_score": 30}, 70)     # a real JD is never skipped
    assert not sjs._hopeless_estimate({"estimated": True}, 70)                       # no estimate at all
    monkeypatch.setenv("JOB_FINDER_SCAN_FETCH_MARGIN", "-1")
    assert not sjs._hopeless_estimate({"estimated": True, "ats_score": 30}, 70)      # shortcut switched off


def test_scan_saves_descriptions_for_prepare(monkeypatch):
    import scheduled_job_scanner as sjs
    from services import jd_cache
    store = {}
    monkeypatch.setattr(jd_cache, "cache_get", lambda u: store.get(u))
    monkeypatch.setattr(jd_cache, "cache_set", lambda u, r: store.__setitem__(u, r))
    jobs = [
        {"url": "https://a.test/1", "title": "A", "company": "X", "description": "word " * 60},
        {"url": "https://a.test/2", "title": "B", "company": "Y", "description": "short"},
        {"url": "https://a.test/3", "title": "C", "company": "Z", "description": "word " * 60, "estimated": True},
    ]
    assert sjs._remember_descriptions(jobs) == 1
    assert list(store) == ["https://a.test/1"]


def test_indeed_block_is_remembered_between_runs(monkeypatch, tmp_path):
    from backend.services import job_searcher as js
    monkeypatch.setenv("JOB_FINDER_ROOT", str(tmp_path))
    assert not js._indeed_recently_blocked()
    js._remember_indeed_block()
    assert js._indeed_recently_blocked()
    old = time.time() - js._INDEED_BLOCK_TTL - 60
    os.utime(js._indeed_block_file(), (old, old))
    assert not js._indeed_recently_blocked()


def test_direct_mode_reads_descriptions_up_front_and_skips_closed_postings():
    import inspect
    import scheduled_job_scanner as sjs
    src = inspect.getsource(sjs.run_pipeline)
    assert "descriptions up front" in src and "_gone" in src


def test_tailored_cv_is_reused_and_never_stale(monkeypatch, tmp_path):
    from job_finder_mcp.tools import autofill_tools as at
    calls = {"n": 0}
    monkeypatch.setattr(at, "_get_master_latex_source", lambda: "\\documentclass{x}\\begin{document}A\\end{document}")
    monkeypatch.setattr(at, "compile_and_check_page_metrics", lambda *a, **k: (1, None))
    monkeypatch.setattr(at, "apply_latex_hotfix", lambda raw, *a, **k: raw)
    import utils.latex_utils as lu
    monkeypatch.setattr(lu, "inject_tailored_slots", lambda **k: "\\documentclass{x}\\begin{document}B\\end{document}")
    monkeypatch.setattr("services.session_store._ensure_resume_cls", lambda d: None)

    def fake_run(cmd, **k):
        calls["n"] += 1
        (tmp_path / "tailored_resume_Acme.pdf").write_bytes(b"%PDF")
        return type("P", (), {"returncode": 0, "stderr": ""})()
    monkeypatch.setattr(at.subprocess, "run", fake_run)
    args = dict(jd_text="python " * 30, job_title="ML", company="Acme", candidate_info={"name": "Ada"}, out_dir=str(tmp_path), missing_skills=["python"])
    assert at.build_and_compile_tailored_pdf(**args)
    (tmp_path / "tailored_resume_Acme.pdf").unlink()
    assert at.build_and_compile_tailored_pdf(**args)        # second run: from the cache, no compile
    assert calls["n"] == 1 and (tmp_path / "tailored_resume_Acme.pdf").exists()
    args["candidate_info"] = {"name": "Ada", "skills": ["new"]}   # profile edited: must rebuild
    assert at.build_and_compile_tailored_pdf(**args)
    assert calls["n"] == 2


# ── batched scoring, direct-mode filter, parallel apply ──────────────────────
def _analysis(i):
    return {"index": i, "requirements": [
        {"text": "Python", "importance": "must", "category": "skill", "verdict": "yes", "evidence": "x"},
        {"text": "SQL", "importance": "nice", "category": "skill", "verdict": "no", "evidence": ""}],
        "knockouts": [], "role_fit": 70, "summary": f"job {i}", "closing_date": "", "closing_date_quote": ""}


def test_batch_scores_all_jobs_with_one_call(monkeypatch, tmp_path):
    import json
    from backend.services import fit_scorer as fs
    monkeypatch.setattr(fs, "_cache_path", lambda: str(tmp_path / "fit.db"))
    calls = []

    def llm(prompt):
        calls.append(prompt)
        return json.dumps({"analyses": [_analysis(0), _analysis(1), _analysis(2)]})
    items = [{"title": f"T{i}", "company": "C", "jd": "python sql " * 30} for i in range(3)]
    out = fs.analyze_fit_batch({"name": "Ada"}, items, None, llm)
    assert len(calls) == 1 and all(r is not None and r.overall > 0 for r in out)


def test_batch_falls_back_per_job_when_the_answer_misses_one(monkeypatch, tmp_path):
    import json
    from backend.services import fit_scorer as fs
    monkeypatch.setattr(fs, "_cache_path", lambda: str(tmp_path / "fit.db"))
    n = {"calls": 0}

    def llm(prompt):
        n["calls"] += 1
        if "analyses" in prompt:
            return json.dumps({"analyses": [_analysis(0)]})          # job 1 missing
        a = _analysis(0); a.pop("index")
        return json.dumps(a)                                          # single-job answer
    items = [{"title": f"T{i}", "company": "C", "jd": "python sql " * 30} for i in range(2)]
    out = fs.analyze_fit_batch({"name": "Ada"}, items, None, llm)
    assert all(r is not None for r in out) and n["calls"] == 2


def test_score_job_batches_when_enabled(monkeypatch, tmp_path):
    import json
    from backend.services import fit_scorer as fs
    monkeypatch.setattr(fs, "_cache_path", lambda: str(tmp_path / "fit.db"))
    monkeypatch.setenv("JOB_FINDER_FIT_BATCH", "2")
    calls = []

    def fake_batch(candidate, items, level, llm):
        calls.append(len(items))
        return [fs.score_from_analysis(fs.normalize_analysis(_analysis(i), it["jd"])) for i, it in enumerate(items)]
    monkeypatch.setattr(fs, "analyze_fit_batch", fake_batch)
    jobs = [{"title": "A", "company": "x", "description": "python " * 40}, {"title": "B", "company": "y", "description": "sql " * 40}]

    async def go():
        cand = {"name": "Ada"}
        return await asyncio.gather(*[fs.score_job(j, cand) for j in jobs])
    assert asyncio.run(go()) == [True, True]
    assert calls == [2] and all(j["scoring"] == "AI" for j in jobs)


def test_direct_mode_has_topic_level_and_parallel_options():
    import inspect
    import scheduled_job_scanner as sjs
    params = inspect.signature(sjs.run_pipeline).parameters
    assert {"topic", "level", "parallel"} <= set(params)
    from job_finder import cli_parser
    args = cli_parser.build_parser("test").parse_args(["scan", "--auto-apply", "--topic", "ml", "--level", "experienced", "--parallel", "2"])
    assert args.parallel == 2 and args.topic == "ml"


def test_site_health_flags_failing_sites_and_digest_lists_them():
    from applications_tracker import digest
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    rows = ([{"time": now, "url": "https://boards.greenhouse.io/a/jobs/1", "status": "failed", "outcome": "failed", "title": "T", "company": "C", "submitted_for_real": True}] * 5
            + [{"time": now, "url": "https://jobs.lever.co/a/1", "status": "success", "outcome": "submitted", "title": "L", "company": "D", "submitted_for_real": True}] * 5)
    health = {h["site"]: h for h in digest.site_health(rows)}
    assert health["Greenhouse"]["flagged"] and health["Greenhouse"]["rate"] == 0
    assert not health["Lever"]["flagged"] and health["Lever"]["rate"] == 100
    subject, body = digest.build_weekly_digest(rows)
    assert "5 submitted" in subject and "Greenhouse" in body and "keep failing" in body
    assert "No applications this week" in digest.build_weekly_digest([])[1]


def test_app_api_exposes_site_health_and_digest(tmp_path, monkeypatch):
    import importlib
    from contextlib import nullcontext
    from pathlib import Path
    macapp = Path(__file__).resolve().parents[2] / "macapp"
    sys.path.insert(0, str(macapp))
    sys.path.insert(0, str(macapp.parent / "backend"))
    panel = importlib.import_module("scan_panel")
    monkeypatch.setattr(panel, "workspace_dir", lambda: tmp_path)
    api = panel.Api.__new__(panel.Api)
    api._ws_env = lambda ws: nullcontext()
    monkeypatch.setattr(panel, "GATE_ENABLED", True)
    monkeypatch.setattr(panel, "session_status", lambda *a, **k: {"signed_in": False})
    assert api.site_health().get("signed_out") and api.weekly_digest(7).get("signed_out")      # the sign-in gate covers both
    monkeypatch.setattr(panel, "GATE_ENABLED", False)
    health, digest = api.site_health(), api.weekly_digest(7)
    assert health["ok"], health
    assert digest["ok"], digest
