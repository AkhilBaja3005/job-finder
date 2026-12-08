"""The pre-submit summary: the pure builder and the panel wiring (an extra gate, the real-submit guardrails stay)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "macapp"))
import presubmit  # noqa: E402

APP_JS = (ROOT / "macapp" / "panel" / "app.js").read_text(encoding="utf-8")
MOCK = (ROOT / "macapp" / "panel" / "dev" / "mock-api.js").read_text(encoding="utf-8")
JOB = {"id": "7", "company": "Acme", "role": "ML Intern", "url": "https://x.test/j"}


def build(**kw):
    base = dict(pack_has_cv=True, cover_from_pack=True, audit={"grounding": {"verified": True}, "questions": []})
    base.update(kw)
    return presubmit.build_presubmit_summary(JOB, **base)


def test_clean_job_has_no_warnings():
    s = build()
    assert s["warnings"] == [] and s["cv"] == "pack" and s["cover_letter"] == "pack"
    assert (s["company"], s["role"], s["url"]) == ("Acme", "ML Intern", "https://x.test/j")


def test_master_cv_no_cover_and_no_preview_are_flagged():
    s = build(pack_has_cv=False, cover_from_pack=False, audit=None)
    assert s["cv"] == "master" and s["cover_letter"] == "none" and not s["previewed"]
    assert len(s["warnings"]) == 3


def test_ungrounded_and_unanswered_come_from_the_audit():
    audit = {"grounding": {"ungrounded": [{"question": "Salary"}], "no_data": ["Referral"], "stopped": ["Gender"]},
             "questions": [{"question": "Start date", "answer": ""}, {"question": "Name", "answer": "A"}, "Plain question"]}
    s = build(audit=audit)
    assert s["ungrounded"] == ["Salary"]
    assert s["unanswered"] == ["Referral", "Gender", "Start date"]


def test_sponsorship_warning_needs_both_sides():
    jd = "We are unable to offer visa sponsorship for this role."
    assert build(jd_text=jd, profile_needs_sponsorship=True)["no_sponsorship"] is True
    assert build(jd_text=jd, profile_needs_sponsorship=False)["no_sponsorship"] is False
    assert build(jd_text=jd, profile_needs_sponsorship=None)["no_sponsorship"] is False
    assert build(notes="no sponsorship", profile_needs_sponsorship=True)["no_sponsorship"] is True
    assert build(jd_text="We sponsor skilled worker visas.", profile_needs_sponsorship=True)["no_sponsorship"] is False


def test_needs_sponsorship_parsing():
    assert presubmit.needs_sponsorship(True) and presubmit.needs_sponsorship("Yes")
    assert presubmit.needs_sponsorship("no") is False and presubmit.needs_sponsorship("") is None


def test_dialog_is_an_extra_gate_not_a_replacement():
    start = APP_JS.index("async function startApply()")
    body = APP_JS[start:APP_JS.index("watchRun();\n  }", start)]
    assert 'ap.mode === "submit"' in body and "unanswered.some" in body and "if (!ok) return;" in body
    assert body.index("presubmit_summary") < body.index("await dialog(") < body.index('call("start_apply"')
    assert "data-key" not in APP_JS[APP_JS.index("function presubmitListHtml"):start]


def test_mock_has_summary():
    assert "presubmit_summary" in MOCK
