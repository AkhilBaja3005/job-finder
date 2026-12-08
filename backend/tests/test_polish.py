"""App-polish helpers: saved window prefs, what's new, first-run checklist, log viewer, diagnostics."""
import importlib
import sys
from pathlib import Path

import pytest

MACAPP = Path(__file__).resolve().parents[2] / "macapp"
sys.path.insert(0, str(MACAPP))
sys.path.insert(0, str(MACAPP.parent / "backend"))
polish = importlib.import_module("polish")
panel = importlib.import_module("scan_panel")

CHANGELOG = """# Changelog

## 1.9.10

### Added
- Add job by pasted link

### Fixed
- Live counters

## 1.9.9

### Fixed
- Clicking a job row selects it

## 1.9.8

### Added
- App zoom
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_FINDER_APP_HOME", str(tmp_path / "support"))
    monkeypatch.setattr(panel, "GATE_ENABLED", False)  # the sign-in gate has its own tests
    return tmp_path


# theme and zoom
def test_window_prefs_keep_only_known_values_per_window():
    cfg = polish.set_window_prefs({"x": 1}, {"theme": "dark", "zoom": 1.25, "evil": "y"})
    assert cfg["windows"]["main"] == {"theme": "dark", "zoom": 1.25} and cfg["x"] == 1
    cfg = polish.set_window_prefs(cfg, {"theme": "neon", "zoom": 3})            # unknown values are ignored
    assert polish.get_window_prefs(cfg) == {"theme": "dark", "zoom": 1.25}
    cfg = polish.set_window_prefs(cfg, {"zoom": 0.8}, "second")
    assert polish.get_window_prefs(cfg, "second") == {"zoom": 0.8} and polish.get_window_prefs(cfg)["zoom"] == 1.25


def test_api_saves_window_prefs_and_state_returns_them(home, monkeypatch):
    api = panel.Api(["x"])
    monkeypatch.setattr(panel, "GATE_ENABLED", True)    # works before sign-in: the window restores its look at start
    assert api.save_window_prefs({"theme": "light", "zoom": 1.5})["ok"]
    assert panel.load_app_config()["windows"]["main"] == {"theme": "light", "zoom": 1.5}
    assert api.get_state()["window_prefs"] == {"theme": "light", "zoom": 1.5}


# what's new
def test_parse_changelog():
    rel = polish.parse_changelog(CHANGELOG)
    assert [r["version"] for r in rel] == ["1.9.10", "1.9.9", "1.9.8"]
    assert rel[0]["sections"][0] == {"title": "Added", "items": ["Add job by pasted link"]}


def test_whats_new_shows_releases_after_the_last_seen_version():
    res = polish.whats_new(CHANGELOG, "1.9.10", "1.9.8")
    assert res["show"] and [r["version"] for r in res["releases"]] == ["1.9.10", "1.9.9"]
    assert not polish.whats_new(CHANGELOG, "1.9.10", "1.9.10")["show"]
    first = polish.whats_new(CHANGELOG, "1.9.10", "")
    assert not first["show"] and first["first_run"]


def test_api_whats_new_records_first_run_then_shows_after_update(home, monkeypatch):
    monkeypatch.setattr(polish, "find_changelog", lambda extra=None: CHANGELOG)
    api = panel.Api(["x"])
    monkeypatch.setattr(panel, "_app_version", lambda: "1.9.9")
    assert not api.whats_new()["show"] and panel.load_app_config()["seen_version"] == "1.9.9"
    monkeypatch.setattr(panel, "_app_version", lambda: "1.9.10")
    res = api.whats_new()
    assert res["show"] and res["releases"][0]["version"] == "1.9.10"
    api.dismiss_whats_new()
    assert not api.whats_new()["show"]


def test_repo_changelog_is_found_and_bundled():
    assert polish.parse_changelog(polish.find_changelog())
    assert "CHANGELOG.md" in (MACAPP / "job_finder.spec").read_text()


# first-run checklist
def test_onboarding_steps():
    o = polish.onboarding_steps(True, False, False)
    assert [s["id"] for s in o["steps"]] == ["cv", "key", "mailbox"]
    assert [s["done"] for s in o["steps"]] == [True, False, False] and o["done"] == 1 and not o["complete"] and not o["collapsed"]
    assert polish.onboarding_steps(True, True, True)["complete"]


def test_api_onboarding_follows_state(home):
    api = panel.Api(["x"])
    o = api.get_state()["onboarding"]
    assert o["done"] == 0 and not o["dismissed"]
    panel.write_env_value(panel.workspace_dir(), "GEMINI_API_KEY", "AIza" + "x" * 30)
    (panel.logs_dir()).mkdir(parents=True)
    (panel.logs_dir() / "scan-20261201-090000-scan.log").write_text("ok\n")
    api.dismiss_onboarding()
    api.collapse_onboarding(True)
    o = api.get_state()["onboarding"]
    assert [s["id"] for s in o["steps"] if s["done"]] == ["key"] and o["dismissed"] and o["collapsed"]
    api.collapse_onboarding(False)
    assert not api.get_state()["onboarding"]["collapsed"]


# scrubbing, logs, diagnostics
def test_scrub_removes_keys_tokens_and_home():
    text = ("key AIza" + "A" * 30 + " Authorization: Bearer abcdefghijklmnop1234 GEMINI_API_KEY=secretvalue123 "
            "password: hunter2xx hf_" + "b" * 25 + " sync_code=ABCD-1234 path " + str(Path.home()) + "/x")
    out = polish.scrub(text)
    for leak in ("AIza", "abcdefghijklmnop1234", "secretvalue123", "hunter2xx", "hf_bbb", "ABCD-1234", str(Path.home())):
        assert leak not in out
    assert "~/x" in out


def test_read_logs_filters_errors_and_scrubs(tmp_path):
    (tmp_path / "app.log").write_text("INFO fine\nERROR boom token=abc12345\nTraceback (most recent call last):\nINFO done\n")
    allv = polish.read_logs(tmp_path)
    assert len(allv["lines"]) == 4
    errs = polish.read_logs(tmp_path, errors_only=True)
    assert [l["text"] for l in errs["lines"]] == ["ERROR boom token=[removed]", "Traceback (most recent call last):"]
    assert polish.read_logs(tmp_path / "missing")["lines"] == []


def test_diagnostics_file_has_version_and_logs_but_no_secrets(home):
    api = panel.Api(["x"])
    panel.logs_dir().mkdir(parents=True)
    (panel.logs_dir() / "app.log").write_text("ERROR bad GEMINI_API_KEY=supersecretvalue\n")
    res = api.save_diagnostics()
    assert res["ok"]
    path = Path(res["path"])
    try:
        text = path.read_text()
        assert text.startswith("Job Finder") and "app.log" in text and "supersecretvalue" not in text
        assert (path.stat().st_mode & 0o777) == 0o600
    finally:
        path.unlink(missing_ok=True)
