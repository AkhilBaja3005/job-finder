"""Job profiles: Default is a no-op for existing users; switching swaps CV, roles and searches without deleting anything."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "macapp"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.services import profiles, searches as sr  # noqa: E402
from backend.services.excel_tracker import ExcelTracker  # noqa: E402


@pytest.fixture
def ws(tmp_path, monkeypatch):
    for k in ("JOB_FINDER_TRACKER_XLSX", "JOB_FINDER_APPLICATIONS_DIR", "JOB_FINDER_APPROVED_XLSX"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("JOB_FINDER_ROOT", str(tmp_path))
    monkeypatch.setenv("JOB_FINDER_APP_HOME", str(tmp_path))            # the panel's workspace_dir() = tmp_path
    (tmp_path / "applications_tracker").mkdir()
    import scan_panel
    monkeypatch.setattr(scan_panel, "GATE_ENABLED", False)
    return tmp_path


def _candidate(ws):
    (ws / "candidate_profile.json").write_text(json.dumps({
        "candidate": {"name": "Ada"}, "search_preferences": {"target_roles": ["ML Engineer"]}}))


def test_default_migration_is_a_no_op(ws):
    _candidate(ws)
    (ws / ".env").write_text('MASTER_RESUME_PATH="/cv/main.pdf"\n')
    sr.get_or_create("legacy-search", topics=["x"])
    before = {p: p.read_bytes() for p in ws.rglob("*") if p.is_file()}
    data = profiles.load()
    assert data["active"] == "default" and [p["id"] for p in data["profiles"]] == ["default"]
    assert profiles.is_default_active()
    assert not (ws / "data" / "profiles.json").exists()                     # nothing written
    import scan_panel as panel
    assert panel.profiles_list(ws)["active"] == "default"
    assert profiles.owns(json.loads((ws / "applications_tracker/searches/legacy-search/search.json").read_text()), False)
    assert profiles.owns({}, True)
    assert "profile" not in json.loads((ws / "applications_tracker/searches/legacy-search/search.json").read_text())
    after = {p: p.read_bytes() for p in ws.rglob("*") if p.is_file()}
    assert before == after


def test_default_tracker_rows_have_blank_profile(ws):
    t = ExcelTracker(str(ws / "applications_tracker" / "scanned_jobs.xlsx"))
    t.add_jobs([{"Company": "A", "Job Role": "R", "Job URL": "https://x/1"}])
    assert (t.rows()[0].get("Profile") or "") == ""


def test_create_switch_swaps_cv_roles_and_searches(ws):
    import scan_panel as panel
    _candidate(ws)
    (ws / ".env").write_text('MASTER_RESUME_PATH="/cv/main.pdf"\n')
    cv = ws / "data_cv.pdf"
    cv.write_bytes(b"%PDF")
    sr.get_or_create("old-search", topics=["ml"])
    r = panel.profiles_save(ws, {"name": "Data roles", "roles": "Data Analyst, BI Analyst", "headline": "Data analyst", "resume_path": str(cv)})
    assert r["ok"] and r["profile"]["id"] == "data-roles"
    assert panel.read_env(ws)["MASTER_RESUME_PATH"] == "/cv/main.pdf"       # creating does not switch

    assert panel.profiles_switch(ws, "data-roles")["active"] == "data-roles"
    assert panel.read_env(ws)["MASTER_RESUME_PATH"] == str(cv)
    cand = json.loads((ws / "candidate_profile.json").read_text())
    assert cand["search_preferences"]["target_roles"] == ["Data Analyst", "BI Analyst"]
    assert cand["candidate"]["approved_headlines"] == ["Data analyst"]

    new, _ = sr.get_or_create("data-search", topics=["sql"])               # tagged with the active profile
    assert json.loads((Path(new.folder) / "search.json").read_text())["profile"] == "data-roles"
    api = panel.Api([sys.executable])
    names = [s["name"] for s in api.list_searches()["searches"]]
    assert "data-search" in names and "old-search" not in names              # hidden, not deleted
    assert (ws / "applications_tracker/searches/old-search").is_dir()

    t = ExcelTracker(str(ws / "applications_tracker" / "scanned_jobs.xlsx"))
    t.add_jobs([{"Company": "A", "Job Role": "R", "Job URL": "https://x/2"}])
    assert t.rows()[0]["Profile"] == "data-roles"                           # shared tracker records the creator

    panel.profiles_switch(ws, "default")                                    # back: everything restored
    assert panel.read_env(ws)["MASTER_RESUME_PATH"] == "/cv/main.pdf"
    cand = json.loads((ws / "candidate_profile.json").read_text())
    assert cand["search_preferences"]["target_roles"] == ["ML Engineer"]
    assert cand["candidate"]["approved_headlines"] == []
    names = [s["name"] for s in api.list_searches()["searches"]]
    assert "old-search" in names and "data-search" not in names


def test_validation(ws):
    import scan_panel as panel
    assert not panel.profiles_save(ws, {"name": ""})["ok"]
    assert panel.profiles_save(ws, {"name": "AI"})["ok"]
    assert not panel.profiles_save(ws, {"name": "ai"})["ok"]
    assert not panel.profiles_save(ws, {"name": "X", "resume_path": "/nope.pdf"})["ok"]
    assert not panel.profiles_switch(ws, "ghost")["ok"]
    assert not panel.profiles_save(ws, {"id": "ghost", "roles": "a"})["ok"]


def test_editing_active_profile_applies_and_no_candidate_file_is_fine(ws):
    import scan_panel as panel
    panel.profiles_save(ws, {"name": "AI"})
    panel.profiles_switch(ws, "ai")
    assert panel.profiles_save(ws, {"id": "ai", "roles": "ML Engineer"})["ok"]   # no candidate_profile.json: no crash
