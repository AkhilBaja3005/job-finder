"""
test_cover_letter_and_tab_reaper.py — Tests for:
1. 6-step cover letter generator structure and fallback
2. AI route `/generate_cover_letter_history` schema and response parsing
3. Automatic Chrome tab reaper (`cleanup_stale_chrome_tabs`) logic
4. KeyboardInterrupt skip handling behavior in autofill pipeline
"""

import json
import os
import sys
import pytest
from unittest.mock import MagicMock, patch

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from services.cover_letter_generator import generate_structured_cover_letter
from services.browser_use_agent import cleanup_stale_chrome_tabs, build_application_task_prompt


def test_cover_letter_generation_structure():
    mock_profile = {
        "candidate": {
            "name": "Akhil Baja",
            "location": "London, UK",
            "notice_period": "Available immediately",
            "requires_sponsorship": True,
            "skills": ["Python", "FastAPI", "Playwright"]
        }
    }

    mock_llm_response = """### 1. Role Analysis
- Core Skills: Autonomous multi-agent pipelines, Python, Playwright
- Problem to Solve: Automate end-to-end recruitment workflows

### 2. Gaps & Highlights
- Strong match: Python and Playwright browser orchestration
- No gap detected

### 3. Cover Letter
Dear Hiring Team,

I am writing to express my strong interest in the AI Automation Engineer position at Acme Corp. With a solid foundation in building production-grade autonomous agent systems, I have engineered multi-step browser workflows that increased throughput significantly.

My technical background centers on Python, FastAPI, and Playwright automation, enabling me to build resilient distributed scrapers and real-time inference systems. Based in London and available immediately, I focus on delivering observable, fault-tolerant engineering solutions.

I look forward to discussing how my experience can contribute to Acme Corp's automation goals.

Sincerely,
Akhil Baja

### 4. Alternative Opening Lines
1. Acme Corp's commitment to scaling agentic infrastructure directly matches my work building autonomous automation pipelines.
2. Delivering robust browser automation requires deterministic orchestration, which has been the primary focus of my engineering work.
"""

    with patch("services.cover_letter_generator.generate_content_with_fallback", return_value=mock_llm_response):
        result = generate_structured_cover_letter(
            job_title="AI Automation Engineer",
            company="Acme Corp",
            job_description="Looking for an AI engineer to build autonomous Playwright pipelines.",
            candidate_profile=mock_profile
        )

    # This mock letter is deliberately weak (too short, uses a cliche), so validation must flag it
    assert result["status"] == "needs_review"
    assert any("Too short" in w for w in result["warnings"])
    assert any("cliche" in w for w in result["warnings"])
    assert "Dear Hiring Team" in result["cover_letter"]
    assert "Acme Corp" in result["cover_letter"]
    assert len(result["role_analysis"]) > 5
    assert len(result["alternative_openings"]) > 10


def test_cover_letter_fallback_on_llm_failure():
    mock_profile = {
        "candidate": {
            "name": "Akhil Baja",
            "location": "London, UK",
            "notice_period": "Available immediately",
            "requires_sponsorship": True
        }
    }

    with patch("services.cover_letter_generator.generate_content_with_fallback", side_effect=Exception("API limit exceeded")):
        result = generate_structured_cover_letter(
            job_title="Software Engineer",
            company="Beta AI",
            job_description="Build web tools",
            candidate_profile=mock_profile
        )

    assert result["status"] == "fallback"
    assert "Beta AI" in result["cover_letter"]
    assert "Akhil Baja" in result["cover_letter"]
    assert "London, UK" in result["cover_letter"]


def test_cleanup_stale_chrome_tabs_keeps_tabs_and_opens_window():
    """Verify that tabs are kept open and a new window is opened when threshold is reached."""
    fake_tabs = [
        {"id": f"tab-{i}", "type": "page", "title": f"Job {i}"}
        for i in range(1, 32)
    ]

    class FakeResponse:
        def __init__(self, data):
            self._data = data
        def read(self):
            return self._data
        def __enter__(self):
            return self
        def __exit__(self, exc_type, exc_val, exc_tb):
            pass

    def mock_urlopen(req, timeout=None):
        return FakeResponse(json.dumps(fake_tabs).encode("utf-8"))

    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        with patch("services.browser_use_agent.open_new_chrome_window_via_cdp", return_value=True) as mock_win:
            cleanup_stale_chrome_tabs("http://127.0.0.1:9223", max_tabs_to_keep=30)
            mock_win.assert_called_once_with("http://127.0.0.1:9223")


def test_cleanup_stale_chrome_tabs_below_threshold():
    """Verify that tabs are kept open and no new window is opened when below threshold."""
    fake_tabs = [
        {"id": f"tab-{i}", "type": "page", "title": f"Job {i}"}
        for i in range(1, 10)
    ]

    class FakeResponse:
        def __init__(self, data):
            self._data = data
        def read(self):
            return self._data
        def __enter__(self):
            return self
        def __exit__(self, exc_type, exc_val, exc_tb):
            pass

    def mock_urlopen(req, timeout=None):
        return FakeResponse(json.dumps(fake_tabs).encode("utf-8"))

    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        with patch("services.browser_use_agent.open_new_chrome_window_via_cdp") as mock_win:
            cleanup_stale_chrome_tabs("http://127.0.0.1:9223", max_tabs_to_keep=30)
            mock_win.assert_not_called()


def test_greenhouse_cover_letter_instruction_in_task_prompt():
    prompt = build_application_task_prompt(
        job_url="https://boards.greenhouse.io/sample/jobs/1",
        resume_data={"name": "Akhil Baja", "email": "akhil@example.com", "phone": "+447123456789"},
        resume_pdf_path="/path/to/resume.pdf",
        auto_submit=False
    )
    assert "GREENHOUSE \"TYPE COVER LETTER\" MANDATORY ACTION" in prompt
    assert "Type Cover Letter" in prompt
    # The prompt no longer tells the agent to invent a long letter: it uses a saved one, or writes a SHORT plain note from profile facts.
    assert "tailored, compelling 3-paragraph cover letter" not in prompt
    assert "profile_answer" in prompt and "SHORT plain" in prompt


def test_rotate_chrome_instance_reuses_chrome_with_room():
    from services import browser_use_agent as bua
    with patch.object(bua, "_count_page_tabs", return_value=12), \
         patch.object(bua, "ensure_persistent_browser") as mock_launch:
        url = bua.rotate_chrome_instance(max_tabs=30)
    assert url == f"http://127.0.0.1:{bua.CDP_PORT}"
    mock_launch.assert_not_called()


def test_rotate_chrome_instance_starts_new_chrome_when_full():
    from services import browser_use_agent as bua
    # First Chrome has 31 tabs (stays open); the next port is not running yet.
    counts = {bua.CDP_PORT: 31}
    def fake_count(cdp_url):
        return counts.get(int(cdp_url.rsplit(":", 1)[1]))
    with patch.object(bua, "_count_page_tabs", side_effect=fake_count), \
         patch.object(bua, "_seed_chrome_profile") as mock_seed, \
         patch.object(bua, "_copy_cookies_via_cdp", return_value=42) as mock_cookies, \
         patch.object(bua, "ensure_persistent_browser", return_value="http://127.0.0.1:9224") as mock_launch:
        url = bua.rotate_chrome_instance(max_tabs=30)
    assert url == "http://127.0.0.1:9224"
    assert mock_launch.call_args.kwargs["port"] == bua.CDP_PORT + 1
    mock_seed.assert_called_once()
    # Session cookies (Google, LinkedIn) are copied from the running first Chrome, so the new window is signed in too.
    mock_cookies.assert_called_once_with(f"http://127.0.0.1:{bua.CDP_PORT}", "http://127.0.0.1:9224")


def test_copying_logins_never_raises_when_no_chrome_is_listening():
    from services import browser_use_agent as bua
    assert bua._copy_cookies_via_cdp("http://127.0.0.1:1", "http://127.0.0.1:2") == 0


def test_copying_logins_moves_every_cookie_between_the_two_chromes():
    from services import browser_use_agent as bua
    cookies = [{"name": "sid", "value": "x", "domain": ".linkedin.com", "path": "/"}]

    class Ctx:
        def __init__(self, c): self.c, self.added = c, None
        def cookies(self): return self.c
        def add_cookies(self, c): self.added = c

    src, dst = Ctx(cookies), Ctx([])

    class Browser:
        def __init__(self, ctx): self.contexts = [ctx]

    class Chromium:
        def connect_over_cdp(self, url, timeout=0): return Browser(src if url.endswith(":9223") else dst)

    class PW:
        chromium = Chromium()
        def __enter__(self): return self
        def __exit__(self, *a): return False

    import playwright.sync_api as sa
    with patch.object(sa, "sync_playwright", lambda: PW()):
        assert bua._copy_cookies_via_cdp("http://127.0.0.1:9223", "http://127.0.0.1:9224") == 1
    assert dst.added == cookies


def test_open_new_chrome_window_does_not_crash_inside_running_loop():
    import asyncio
    from services import browser_use_agent as bua
    async def inner():
        # No Chrome is listening, so this returns False, but must not raise
        # "asyncio.run() cannot be called from a running event loop".
        return bua.open_new_chrome_window_via_cdp("http://127.0.0.1:1")
    assert asyncio.run(inner()) is False
