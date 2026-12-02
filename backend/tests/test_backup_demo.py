"""Backup/restore zip and the sample-data demo workspace."""
import importlib
import json
import os
import sys
import zipfile
from pathlib import Path

import pytest

MACAPP = Path(__file__).resolve().parents[2] / "macapp"
sys.path.insert(0, str(MACAPP))
sys.path.insert(0, str(MACAPP.parent / "backend"))
sys.path.insert(0, str(MACAPP.parent))
backup = importlib.import_module("backup")
demo = importlib.import_module("demo")
panel = importlib.import_module("scan_panel")


@pytest.fixture(autouse=True)
def _no_gate(monkeypatch):
    monkeypatch.setattr(panel, "GATE_ENABLED", False)

SECRET = "AIza-super-secret-key-1234567890"


def make_ws(root: Path) -> Path:
    ws = root / "ws"
    (ws / "applications_tracker" / "searches" / "s1").mkdir(parents=True)
    (ws / "applications_tracker" / "searches" / "s1" / "scanned_jobs.xlsx").write_bytes(b"xlsx")
    (ws / "applications_tracker" / "company_slugs.db").write_bytes(b"cache")
    (ws / "applications" / "s1" / "0001_a_b").mkdir(parents=True)
    (ws / "applications" / "s1" / "0001_a_b" / "cv.json").write_text("{}")
    (ws / "uploads").mkdir()
    (ws / "uploads" / "cv.pdf").write_bytes(b"pdf")
    (ws / "user_data" / "1").mkdir(parents=True)
    (ws / "user_data" / "1" / "Cookies").write_text("login")
    (ws / "candidate_profile.json").write_text('{"candidate": {"name": "A"}}')
    (ws / "saved_answers.json").write_text("[]")
    (ws / ".env").write_text(f'GEMINI_API_KEY="{SECRET}"\nMAILBOX_PASSWORD="{SECRET}"\n')
    (ws / "app.json").write_text(json.dumps({"account": {"token": SECRET}}))
    (ws / "data").mkdir()
    (ws / "data" / "jd_cache.db").write_bytes(b"x")
    return ws


def names(z: Path):
    with zipfile.ZipFile(z) as f:
        return f.namelist()


def test_backup_has_data_and_no_secrets(tmp_path):
    ws = make_ws(tmp_path)
    cfg = {"windows": {"main": {"theme": "dark", "zoom": 1.1}}, "account": {"token": SECRET}, "primary_ai": "gemini"}
    z = backup.create_backup(ws, tmp_path / "dl", cfg)
    n = names(z)
    for want in ("candidate_profile.json", "saved_answers.json", "uploads/cv.pdf", "applications/s1/0001_a_b/cv.json",
                 "applications_tracker/searches/s1/scanned_jobs.xlsx", "app_prefs.json", "backup_manifest.json"):
        assert want in n
    assert not any(x.startswith("user_data") for x in n)            # sign-ins are opt-in
    assert not any(x.endswith(".db") or x in (".env", "app.json") for x in n)
    with zipfile.ZipFile(z) as f:
        for x in n:
            assert SECRET.encode() not in f.read(x), x
        prefs = json.loads(f.read("app_prefs.json"))
    assert prefs["windows"]["main"]["theme"] == "dark" and "account" not in prefs


def test_signins_only_when_ticked(tmp_path):
    ws = make_ws(tmp_path)
    z = backup.create_backup(ws, tmp_path / "dl", {}, include_signins=True)
    assert "user_data/1/Cookies" in names(z)
    assert backup.inspect(z)["includes_signins"] is True


def test_restore_needs_confirm_and_keeps_replaced_copy(tmp_path):
    ws = make_ws(tmp_path)
    z = backup.create_backup(ws, tmp_path / "dl", {"primary_ai": "gemini"})
    (ws / "saved_answers.json").write_text('[{"question": "q", "answer": "new"}]')
    res = backup.restore_backup(z, ws, tmp_path / "replaced")
    assert res["needs_confirm"] and (ws / "saved_answers.json").read_text().startswith('[{"question"')
    res = backup.restore_backup(z, ws, tmp_path / "replaced", confirmed=True)
    assert res["ok"] and (ws / "saved_answers.json").read_text() == "[]"
    assert res["prefs"] == {"primary_ai": "gemini"}
    kept = list(Path(res["replaced_copy"]).rglob("saved_answers.json"))
    assert kept and "new" in kept[0].read_text()
    assert SECRET in (ws / ".env").read_text()                       # restore never touches .env


def test_zip_slip_refused(tmp_path):
    ws = make_ws(tmp_path)
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr(backup.MANIFEST, json.dumps({"format": 1, "contents": []}))
        z.writestr("../outside.txt", "pwn")
        z.writestr("/abs.txt", "pwn")
        z.writestr("uploads/../../outside2.txt", "pwn")
        z.writestr("..\\win.txt", "pwn")
        z.writestr(".env", "GEMINI_API_KEY=evil")
        z.writestr("uploads/ok.txt", "fine")
    assert backup.inspect(evil)["rejected"] == 5
    res = backup.restore_backup(evil, ws, tmp_path / "r", confirmed=True)
    assert res["ok"] and res["restored"] == 1 and res["skipped"] == 5
    assert not (tmp_path / "outside.txt").exists() and not (tmp_path / "outside2.txt").exists()
    assert SECRET in (ws / ".env").read_text()
    assert (ws / "uploads" / "ok.txt").read_text() == "fine"


def test_not_a_backup(tmp_path):
    bad = tmp_path / "x.zip"
    bad.write_text("nope")
    assert backup.inspect(bad)["ok"] is False
    other = tmp_path / "o.zip"
    with zipfile.ZipFile(other, "w") as z:
        z.writestr("a.txt", "a")
    assert backup.restore_backup(other, tmp_path, tmp_path / "r", confirmed=True)["ok"] is False


def test_demo_workspace_is_separate_and_seeded(tmp_path, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    monkeypatch.setenv("JOB_FINDER_APP_HOME", str(real))
    ws = demo.create_demo_workspace()
    try:
        assert demo.is_demo_dir(ws) and ws != real
        assert list(real.iterdir()) == []                              # real folder untouched
        rows = panel.read_tracker(ws)
        assert len(rows) == len(demo.JOBS) and all("demo" in r["company"].lower() for r in rows)
        store = json.loads((ws / "applications_tracker" / "application_events.json").read_text())
        assert any(e["kind"] == "replied" for a in store["apps"].values() for e in a["events"])
        assert list(ws.rglob("manifest.json"))
        assert os.environ.get("JOB_FINDER_ROOT") != str(ws)
    finally:
        assert demo.remove_demo_workspace(ws)
    assert not ws.exists()


def test_remove_refuses_real_folders(tmp_path):
    (tmp_path / "keep").mkdir()
    assert demo.remove_demo_workspace(tmp_path / "keep") is False
    odd = tmp_path / (demo.DEMO_PREFIX + "x")
    odd.mkdir()
    assert demo.remove_demo_workspace(odd) is False                    # right name, wrong parent
    assert odd.exists()


def test_api_demo_switches_workspace_and_exits(tmp_path, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    monkeypatch.setenv("JOB_FINDER_APP_HOME", str(real))
    api = panel.Api(["x"])
    assert panel.workspace_dir() == real
    assert api.start_demo()["demo"] is True
    ws = panel.workspace_dir()
    try:
        assert demo.is_demo_dir(ws) and api.get_state()["demo"] is True
        assert api.create_backup()["ok"] is False and api.restore_backup(True)["ok"] is False
        assert len(api.list_jobs(demo.SEARCH)["jobs"]) == len(demo.JOBS)
    finally:
        api.exit_demo()
    assert panel.workspace_dir() == real and not ws.exists()
    assert panel._DEMO_WS is None


def test_api_backup_restore_roundtrip(tmp_path, monkeypatch):
    home = tmp_path / "home"
    real = tmp_path / "real"
    make = make_ws(tmp_path)
    make.rename(real)
    home.mkdir()
    monkeypatch.setenv("JOB_FINDER_APP_HOME", str(real))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    api = panel.Api(["x"])
    res = api.create_backup(False)
    assert res["ok"] and Path(res["path"]).parent == home / "Downloads"
    (real / "saved_answers.json").write_text("changed")
    api._backup_pick = Path(res["path"])
    assert api.restore_backup(False).get("needs_confirm")
    out = api.restore_backup(True)
    assert out["ok"], out
    assert (real / "saved_answers.json").read_text() == "[]"
