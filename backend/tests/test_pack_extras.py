"""CV comparison, cover-letter variants, interview prep and calendar export: none of them may add a fact."""
import contextlib
import json
import re
import sys
from pathlib import Path

import pytest

from backend.services import cv_master, cv_tailor, pack_extras

PROFILE = {
    "name": "Ada Lovelace", "email": "ada@example.org", "location": "London, UK",
    "experience_summary": "Applied AI/ML engineer with 3+ years of experience.",
    "work_experience": [{"company": "Acme", "role": "Engineer", "timeline": "Jan 2022 - Dec 2024", "technologies": ["Python"],
                         "highlights": ["Built a RAG assistant for 1,300+ employees, cutting support time by 70%.",
                                        "Wrote Python services for the data team."]}],
    "education": [], "projects": [], "skill_categories": {"Languages": ["Python"], "AI": ["RAG"]},
}
JD = "Software Engineer. Must have Python and RAG experience. Swift is a plus. 3+ years of experience required."


def nums(text):
    return set(re.findall(r"\d[\d,.]*%?", text))


# ── comparison ──
def test_compare_marks_changed_moved_new_and_dropped():
    master = cv_tailor.master_cv_from_profile(PROFILE)
    t = json.loads(json.dumps(master))
    b = t["experience"][0]["description"]
    b.reverse()
    t["experience"][0]["description"][0] = "Built Python services for the data team."
    t["summary"] = "Different summary."
    t["skills"] = t["skills"][:-1] + ["Docker"]
    r = pack_extras.compare_cv(master, t)
    st = {x["text"]: x["status"] for x in r["roles"][0]["bullets"]}
    assert st["Built Python services for the data team."] == "changed"
    assert r["summary"]["changed"] and "Docker" in r["skills"]["added"] and r["skills"]["removed"]
    assert r["change_count"] > 0


def test_compare_identical_is_zero_and_bad_input_is_safe():
    master = cv_tailor.master_cv_from_profile(PROFILE)
    assert pack_extras.compare_cv(master, master)["change_count"] == 0
    assert pack_extras.compare_cv(None, "x")["change_count"] == 0


# ── cover-letter variants ──
GOOD = " ".join(["I built a RAG assistant at Acme for 1,300+ employees using Python."] * 25)


def test_variants_use_each_tone_and_skip_fallbacks():
    seen = []

    def gen(title, company, jd, prof, tone=None):
        seen.append((tone, prof["candidate"]["name"]))
        if "brief" in tone:
            return {"status": "fallback", "cover_letter": "plain"}
        return {"status": "success", "cover_letter": GOOD, "warnings": []}

    out = pack_extras.generate_letter_variants("Eng", "Beta", JD, PROFILE, generate=gen)
    assert [v["key"] for v in out] == ["direct", "warm"] and len(seen) == 3


def test_variant_generation_survives_a_failed_tone():
    def gen(*a, **k):
        raise RuntimeError("429")
    assert pack_extras.generate_letter_variants("Eng", "Beta", JD, PROFILE, generate=gen) == []


def test_generator_prompt_gets_tone_and_confirmed_facts():
    from unittest.mock import patch
    from backend.services import cover_letter_generator as g
    prof = dict(PROFILE, confirmed_experience=[{"skill": "Swift", "evidence": "Built an iOS prototype in Swift.", "group": ""}])
    cap = {}
    with patch.object(g, "generate_content_with_fallback", side_effect=lambda p, **k: cap.setdefault("p", p) and "### Cover Letter\n" + GOOD):
        g.generate_structured_cover_letter("Eng", "Beta", JD, {"candidate": prof}, tone="warm and personable")
    assert "Tone: warm and personable" in cap["p"] and "Built an iOS prototype in Swift." in cap["p"]


def test_chosen_letter_with_invented_number_is_blocked():
    assert pack_extras.check_chosen_letter(GOOD, PROFILE, JD) == []
    bad = GOOD + " I also grew revenue by 93%."
    assert any("93%" in p for p in pack_extras.check_chosen_letter(bad, PROFILE, JD))
    assert pack_extras.check_chosen_letter(GOOD + " Dear [Name]", PROFILE, JD)


# ── interview prep ──
def test_prep_notes_are_only_cv_lines_or_confirmed_sentences():
    prof = dict(PROFILE, confirmed_experience=[{"skill": "Swift", "evidence": "Built an iOS prototype in Swift.", "group": ""}])
    r = pack_extras.interview_prep(prof, JD, "Software Engineer", "Beta")
    assert r["ok"]
    master_text = cv_tailor.cv_text(cv_master.build_structured_master(prof)) + " Built an iOS prototype in Swift."
    by = {q["topic"].lower(): q for q in r["questions"]}
    assert by["python"]["basis"] == "cv" and by["swift"]["basis"] == "confirmed"
    for q in r["questions"]:
        if q["basis"] in ("cv", "confirmed"):
            assert q["note"] in master_text
        assert not (nums(q["note"]) - nums(master_text) - nums(JD))


def test_prep_unconfirmed_skill_is_a_gap_not_a_claim():
    r = pack_extras.interview_prep(PROFILE, JD, "Software Engineer", "Beta")
    sw = [q for q in r["questions"] if q["topic"].lower() == "swift"]
    assert sw and sw[0]["basis"] == "gap" and "do not claim" in sw[0]["note"]
    assert "Swift" not in json.dumps(cv_master.build_structured_master(PROFILE))


def test_prep_without_jd_says_so():
    r = pack_extras.interview_prep(PROFILE, "  ")
    assert r["ok"] is False and r["questions"] == []


# ── calendar ──
def test_ics_closing_is_all_day_interview_is_timed_and_text_escaped():
    ics = pack_extras.build_ics([
        {"kind": "closing", "job_id": "1", "title": "Eng, Data", "company": "A;B", "date": "2026-12-15", "url": "https://x.test/1"},
        {"kind": "interview", "job_id": "2", "title": "Dev", "company": "C", "date": "2026-12-20", "time": "14:30", "minutes": 45, "note": "a\nb"},
        {"kind": "closing", "job_id": "3", "date": "not a date"},
    ])
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 2
    assert "DTSTART;VALUE=DATE:20261215" in ics and "DTEND;VALUE=DATE:20261216" in ics
    assert "DTSTART:20261220T143000" in ics and "DTEND:20261220T151500" in ics
    assert "Eng\\, Data @ A\\;B" in ics and "DESCRIPTION:a\\nb" in ics
    assert all(len(l.encode()) <= 75 for l in ics.split("\r\n"))


def test_ics_uids_are_stable():
    ev = [{"kind": "closing", "job_id": "1", "title": "T", "company": "C", "date": "2026-12-15"}]
    uid = lambda s: re.search(r"UID:(\S+)", s).group(1)
    assert uid(pack_extras.build_ics(ev)) == uid(pack_extras.build_ics(ev))


# ── Api ──
@pytest.fixture
def api(tmp_path, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "macapp"))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    import scan_panel as panel
    monkeypatch.setattr(panel, "GATE_ENABLED", False)
    monkeypatch.setenv("JOB_FINDER_APP_HOME", str(tmp_path / "support"))
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "support").mkdir()
    pack = tmp_path / "pack"
    pack.mkdir()
    master = cv_tailor.master_cv_from_profile(PROFILE)
    tailored = json.loads(json.dumps(master))
    tailored["summary"] = "Changed."
    (pack / "cv.json").write_text(json.dumps(tailored))
    (pack / "job_description.txt").write_text(JD)
    a = panel.Api([sys.executable])
    monkeypatch.setattr(panel.Api, "_ws_env", lambda self, ws: contextlib.nullcontext(), raising=False)
    monkeypatch.setattr(panel, "workspace_dir", lambda: tmp_path)
    monkeypatch.setattr(panel.Api, "_pack_ctx", lambda self, jid: (((None, {"Job Role": "Eng", "Company": "Beta"}, pack, PROFILE), None)
                                                                   if str(jid) == "1" else (None, {"ok": False, "error": "nf"})), raising=False)
    return a, pack, panel


def test_api_compare(api):
    a, pack, _ = api
    r = a.compare_pack_cv("1")
    assert r["ok"] and r["summary"]["changed"] and a.compare_pack_cv("9")["ok"] is False
    (pack / "cv.json").unlink()
    assert a.compare_pack_cv("1")["ok"] is False


def test_api_variants_save_and_choose(api, monkeypatch):
    a, pack, panel = api
    import services.pack_extras as pe
    from services import application_pack
    monkeypatch.setattr(pe, "generate_letter_variants", lambda *x, **k: [{"key": "warm", "label": "Warm", "text": GOOD, "status": "success", "warnings": []},
                                                                           {"key": "direct", "label": "Direct", "text": GOOD + " Up 93%.", "status": "success", "warnings": []}])
    monkeypatch.setattr(application_pack, "_render_pdf", lambda *a, **k: True)
    assert a.generate_letter_variants("1")["ok"] and len(a.list_letter_variants("1")["variants"]) == 2
    assert a.choose_letter_variant("1", "warm")["ok"] and (pack / "cover_letter.txt").read_text().strip() == GOOD
    r = a.choose_letter_variant("1", "direct")
    assert r["ok"] is False and "93%" in r["error"]
    assert (pack / "cover_letter.txt").read_text().strip() == GOOD         # the blocked one did not overwrite
    assert a.choose_letter_variant("1", "zzz")["ok"] is False


def test_api_prep_slots_and_calendar(api, tmp_path):
    a, pack, panel = api
    assert a.interview_prep("1")["ok"]
    assert a.set_interview_slot("5", "2026-12-20", "14:30", "panel", "Dev", "C")["ok"]
    assert a.set_interview_slot("5", "20/12", "")["ok"] is False
    assert a.set_interview_slot("5", "2026-12-20", "2pm")["ok"] is False
    assert len(a.list_interview_slots()["slots"]) == 1
    r = a.export_calendar({})
    assert r["ok"] and r["events"] == 1 and Path(r["path"]).parent == tmp_path / "Downloads"
    assert "Interview: Dev @ C" in Path(r["path"]).read_text()
    a.set_interview_slot("5", "")
    assert a.export_calendar({})["ok"] is False


def test_letter_tones_run_together_and_a_slow_one_is_left_out():
    import time
    from services import pack_extras

    def gen(title, company, jd, profile, tone=""):
        if "brief" in tone:
            time.sleep(3)                      # stuck model call
        else:
            time.sleep(0.4)
        return {"cover_letter": f"Letter in tone: {tone}", "status": "success", "warnings": []}

    started = time.time()
    out = pack_extras.generate_letter_variants("Eng", "Beta", JD, PROFILE, generate=gen, timeout=1.5)
    took = time.time() - started
    assert [v["key"] for v in out] == ["direct", "warm"]       # the stuck "brief" tone is dropped
    assert took < 2.5, took                                    # one after another it would be 0.4 + 0.4 + 3 seconds
