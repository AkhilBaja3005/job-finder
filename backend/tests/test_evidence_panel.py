"""Evidence & Risk panel for the website and the extension."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.services import evidence_panel as ep  # noqa: E402
from tests.test_cv_tailor import JD, PROFILE  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def test_panel_splits_evidenced_and_missing_with_sources():
    p = ep.build_evidence_panel(PROFILE, JD, "Applied AI Intern", "Acme")
    assert p["keywords_found"] or p["keywords_missing"]
    assert set(p["evidence"]) == set(p["keywords_found"])
    assert all(isinstance(v, str) and v for v in p["evidence"].values())
    assert not set(p["keywords_found"]) & set(p["keywords_missing"])
    found, missing = len(p["keywords_found"]), len(p["keywords_missing"])
    assert p["coverage"] == f"{found}/{found + missing}"


def test_must_have_gap_and_knockout_become_risks():
    jd = ("Requirements: must have 5 years of Rust and Kubernetes experience. "
          "You must have the right to work in the United States without sponsorship. " * 2)
    p = ep.build_evidence_panel({"name": "A", "core_skills": ["Python"]}, jd, "Engineer", "X")
    assert isinstance(p["risks"], list)
    assert all(r.startswith(("Knockout:", "Seniority:", "No evidence for required:")) for r in p["risks"])


def test_empty_or_bad_input_never_raises():
    for cand, jd in ((PROFILE, ""), (None, JD), ("nope", JD), ({}, "   ")):
        p = ep.build_evidence_panel(cand, jd)
        assert p["keywords_found"] == [] and p["coverage"] == "0/0"


def test_attach_adds_key_in_place():
    d = {"match_analysis": {}}
    assert ep.attach(d, PROFILE, JD)["evidence_panel"]["coverage"]
    assert ep.attach("not a dict", PROFILE, JD) == "not a dict"


def test_analysis_stream_attaches_panel_at_every_result():
    src = (ROOT / "backend" / "routes" / "ai_routes.py").read_text(encoding="utf-8")
    assert src.count("_evidence.attach(") == 3


def test_website_and_extension_render_the_panel():
    app = (ROOT / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
    assert "<EvidenceRiskPanel panel={analysisResult.evidence_panel}" in app
    comp = (ROOT / "frontend" / "src" / "components" / "EvidenceRiskPanel.jsx").read_text(encoding="utf-8")
    assert "Evidence &amp; Risk" in comp and "keywords_missing" in comp
    assert 'id="evidence-section"' in (ROOT / "extension" / "popup.html").read_text(encoding="utf-8")
    js = (ROOT / "extension" / "popup.js").read_text(encoding="utf-8")
    assert "renderEvidenceRisk(ev.analysis && ev.analysis.evidence_panel)" in js


def test_server_imports_without_the_repo_root_package():
    """The hosted container puts /app/backend on sys.path, not /app, so `import backend` fails there.
    Tests normally can (editable install, repo root on the path), which hid a crash on start."""
    import subprocess
    code = (
        "import sys\n"
        "class Block:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name == 'backend' or name.startswith('backend.'):\n"
        "            raise ImportError('No module named ' + repr(name))\n"
        "sys.meta_path.insert(0, Block())\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from services import evidence_panel, cv_writer\n"
        "import routes.ai_routes\n"
        "p = evidence_panel.build_evidence_panel({'name': 'A', 'core_skills': ['Python']}, 'Requirements: Python and Kubernetes. ' * 6)\n"
        "assert p['coverage'] != '0/0', p\n"
    )
    r = subprocess.run([sys.executable, "-I", "-c", code, str(ROOT / "backend")], capture_output=True, text=True,
                       cwd=str(ROOT / "backend" / "tests"), timeout=120)
    assert r.returncode == 0, r.stderr[-800:]


def test_add_confirmed_experience_enforces_the_same_rules_everywhere():
    from backend.services import cv_master
    cand = {"confirmed_experience": [{"skill": "swift", "evidence": "old"}]}
    ok, err, items = cv_master.add_confirmed_experience(cand, "Swift", "Built two iOS apps in Swift at my internship.")
    assert ok and err == "" and len(items) == 1 and items[0]["skill"] == "Swift"      # replaced, not duplicated
    assert cand["confirmed_experience"] == items
    for skill, ev in (("x", "Built two iOS apps in Swift"), ("Swift", "short"), ("Swift", "y" * 501), ("a\nb", "Built two iOS apps in Swift")):
        ok, err, _ = cv_master.add_confirmed_experience({}, skill, ev)
        assert not ok and err


def test_confirm_experience_endpoint_saves_to_the_session_profile(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routes import ai_routes
    store = {"data": {"name": "A", "core_skills": ["Python"]}, "path": ""}
    monkeypatch.setattr(ai_routes, "get_session_data", lambda token: store)
    saved = {}
    monkeypatch.setattr(ai_routes, "set_session_data", lambda token, data, path: saved.update(data=data))
    monkeypatch.setattr(ai_routes, "_check_rate_limit", lambda *a, **k: None)
    app = FastAPI()
    app.include_router(ai_routes.router)
    c = TestClient(app)
    r = c.post("/confirm_experience", json={"skill": "Swift", "evidence": "Built two iOS apps in Swift at my internship."},
               headers={"Authorization": "Bearer t"})
    assert r.status_code == 200 and r.json()["ok"] and saved["data"]["confirmed_experience"][0]["skill"] == "Swift"
    assert c.post("/confirm_experience", json={"skill": "Swift", "evidence": "nope"}).status_code == 400
    store["data"] = {}
    assert c.post("/confirm_experience", json={"skill": "Swift", "evidence": "Built two iOS apps in Swift at my internship."}).status_code == 400


def test_website_panel_has_the_i_have_this_flow():
    comp = (ROOT / "frontend" / "src" / "components" / "EvidenceRiskPanel.jsx").read_text(encoding="utf-8")
    assert "I have this" in comp and "onConfirm" in comp and "MIN_EVIDENCE = 20" in comp
    assert "/confirm_experience" in (ROOT / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")


def test_extension_popup_has_the_i_have_this_flow():
    js = (ROOT / "extension" / "popup.js").read_text(encoding="utf-8")
    assert "confirmSkill" in js and "ev-have" in js and "/confirm_experience" in js
    assert "confirmed_experience" in js and "at least 20 characters" in js


def test_popup_still_scans_a_tab_whose_url_is_hidden():
    """Without the tabs permission Chrome hides tab.url; the popup must still ask the tab's content script (regression: 'No job posting detected')."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "extension" / "popup.js").read_text(encoding="utf-8")
    start = src.index("function getActiveTab")
    body = src[start:start + 900]
    assert "tabs[0].url" not in body and "tabs[0].id" in body
    assert "tabUrl && isRestrictedUrl(tabUrl)" in src


def test_popup_has_no_sync_key_box_and_signout_button_is_readable():
    from pathlib import Path
    ext = Path(__file__).resolve().parents[2] / "extension"
    html = (ext / "popup.html").read_text(encoding="utf-8")
    css = (ext / "popup.css").read_text(encoding="utf-8")
    js = (ext / "popup.js").read_text(encoding="utf-8")
    assert 'id="user-token"' not in html and "Extension Sync Key" not in html and "sync key below" not in html
    assert "storedUserToken" in js            # the credential still reaches the API without the box
    plain_btn = css.split(".btn {", 1)[1].split("}", 1)[0]
    assert "background:" in plain_btn         # a plain .btn (Sign out, Google) is no longer white text on a light default
