"""`job-finder add`: pasted links become scored New rows in the search workbook."""
from __future__ import annotations

import argparse
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from backend.services import job_link  # noqa: E402
from backend.services.excel_tracker import ExcelTracker, approved_path  # noqa: E402
from job_finder.cli_parser import build_parser  # noqa: E402
from job_finder.commands import add  # noqa: E402

JD = "We are hiring a Machine Learning Intern to build Python and PyTorch models. " * 4


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = str(tmp_path / "scanned_jobs.xlsx")
    monkeypatch.setenv("JOB_FINDER_TRACKER_XLSX", path)
    import job_finder_mcp.tools.profile_tools as pt
    monkeypatch.setattr(pt, "load_profile_data", lambda: {"candidate": {"name": "A", "core_skills": ["Python"]}})

    async def scrape(url):
        return {"title": "ML Intern " + url[-1], "company": "Acme", "description": JD}   # same title twice would be one job
    monkeypatch.setattr(job_link, "_scrape", scrape)
    monkeypatch.setattr(job_link, "is_public_http_url", lambda u: (True, ""))

    from services import fit_scorer

    async def score(job, cand, level=None, **kw):
        job.update({"ats_score": 88, "score": 88, "scoring": "AI", "matched_skills": ["Python"], "missing_skills": []})
        return True
    monkeypatch.setattr(fit_scorer, "score_job", score)
    return path


def _args(**kw):
    base = {"urls": [], "file": None, "search": None, "approve": False}
    base.update(kw)
    return argparse.Namespace(**base)


def test_parser_has_add():
    a = build_parser("0").parse_args(["add", "https://a.com/1", "--approve", "--search", "x"])
    assert a.subcommand == "add" and a.urls == ["https://a.com/1"] and a.approve and a.search == "x"


def test_add_saves_new_rows_and_reports_duplicates(env, capsys):
    add.run(_args(urls=["https://acme.io/1", "https://acme.io/2"]))
    rows = ExcelTracker(env).rows()
    assert len(rows) == 2 and all(r["Status"] == "New" and r["Platform"] == "Pasted link" for r in rows)
    add.run(_args(urls=["https://acme.io/1"]))
    assert len(ExcelTracker(env).rows()) == 2


def test_add_with_approve_skips_review(env):
    add.run(_args(urls=["https://acme.io/9"], approve=True))
    approved = ExcelTracker(approved_path(env)).rows()
    assert len(approved) == 1 and approved[0]["Job URL"] == "https://acme.io/9"


def test_add_reads_a_file_and_needs_a_link(env, tmp_path):
    f = tmp_path / "links.txt"
    f.write_text("https://acme.io/5\nhttps://acme.io/6\n")
    add.run(_args(file=str(f)))
    assert len(ExcelTracker(env).rows()) == 2
    with pytest.raises(SystemExit) as e:
        add.run(_args())
    assert e.value.code == 2
