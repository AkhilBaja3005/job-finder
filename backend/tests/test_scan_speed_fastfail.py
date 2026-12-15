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
