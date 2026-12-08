import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from applications_tracker import lifecycle as lc  # noqa: E402

TODAY = date(2026, 12, 2)  # a Wednesday; its week starts Monday 2026-11-30


def row(company="Acme", title="Data Analyst", url="https://boards.greenhouse.io/acme/1", status="Applied", **kw):
    return {"company": company, "title": title, "url": url, "status": status, "platform": kw.pop("platform", "Greenhouse"), **kw}


def test_events_are_stored_once_per_day_and_ignore_unknown_kinds(tmp_path):
    lc.record_event(tmp_path, "u1", "approved", when="2026-11-02")
    lc.record_event(tmp_path, "u1", "approved", when="2026-11-02")
    lc.record_event(tmp_path, "u1", "nonsense")
    lc.record_event(tmp_path, "", "approved")
    assert len(lc.load_store(tmp_path)["apps"]["u1"]["events"]) == 1


def test_timeline_merges_workbook_dates_and_events_in_order(tmp_path):
    lc.record_event(tmp_path, "u1", "approved", when="2026-11-02")
    lc.record_stage(tmp_path, "u1", "interview")
    lc.record_stage(tmp_path, "u1", "skipped")  # not a timeline event
    r = row(url="u1", found="2026-11-01", applied_on="2026-11-05", pack_built="2026-11-03")
    kinds = [s["kind"] for s in lc.timeline(r, lc.load_store(tmp_path))]
    assert kinds == ["found", "approved", "pack_built", "applied", "interview"]
    assert lc.timeline({"url": "x"}, lc.load_store(tmp_path)) == []  # nothing invented


def test_duplicate_across_platforms_uses_company_and_normalised_title():
    rows = [row("Acme Ltd", "Sr. Data Analyst (London)", "https://uk.linkedin.com/jobs/1", platform="LinkedIn")]
    twin = lc.find_duplicate("Acme", "Senior Data Analyst", "https://boards.greenhouse.io/acme/9", rows)
    assert twin and twin["platform"] == "LinkedIn"
    assert lc.find_duplicate("Acme", "Senior Data Analyst", "https://uk.linkedin.com/jobs/1", rows) is None  # same URL
    assert lc.find_duplicate("Acme", "Data Engineer", "https://x/1", rows) is None
    assert lc.find_duplicate("", "", "u", rows) is None
    groups = lc.duplicate_groups(rows + [row("Acme", "Senior Data Analyst", "https://boards.greenhouse.io/acme/9")])
    assert groups["https://uk.linkedin.com/jobs/1"] == ["Greenhouse"]


def test_funnel_counts_by_week_and_totals(tmp_path):
    lc.record_event(tmp_path, "a", "approved", when="2026-11-24")
    lc.record_stage(tmp_path, "b", "interview")
    store = lc.load_store(tmp_path)
    store["apps"]["b"]["events"][0]["date"] = "2026-12-01"
    rows = [row(url="a", found="2026-11-23", applied_on="2026-11-25"), row(url="b", status="Interview", found="2026-12-01", applied_on="2026-11-30"),
            row(url="c", status="New", found="2026-10-01")]
    f = lc.funnel(rows, store, weeks=2, today=TODAY)
    assert [w["week"] for w in f["weeks"]] == ["2026-11-23", "2026-11-30"]
    assert f["weeks"][0] == {"week": "2026-11-23", "found": 1, "approved": 1, "applied": 1, "replied": 0, "interview": 0}
    assert f["weeks"][1]["interview"] == 1 and f["weeks"][1]["replied"] == 1 and f["weeks"][1]["found"] == 1
    assert f["totals"]["found"] == 3  # the October job is outside the 2 weeks but counted in totals


def test_reply_summary_ranks_platforms_and_levels():
    rows = [row(platform="LinkedIn", level="Junior", status="Applied"), row(platform="LinkedIn", level="Junior", status="Interview"),
            row(platform="Greenhouse", level="Senior", status="Replied"), row(platform="Greenhouse", level="", status="Applied"),
            row(platform="Lever", status="New")]
    s = lc.reply_summary(rows)
    plat = {p["name"]: p for p in s["by_platform"]}
    assert plat["LinkedIn"] == {"name": "LinkedIn", "applied": 2, "replies": 1, "interviews": 1, "rate": 50}
    assert "Lever" not in plat
    assert {x["name"] for x in s["by_level"]} == {"Junior", "Senior", "Unknown"}


def test_reminders_at_day_7_and_14_snooze_and_mark_replied(tmp_path):
    rows = [row(url="a", applied_on="2026-11-24"), row(url="b", applied_on="2026-11-30"), row(url="c", applied_on="2026-11-10"),
            row(url="d", applied_on="2026-11-10", status="Interview")]
    due = lc.reminders(rows, lc.load_store(tmp_path), TODAY)
    assert [(d["url"], d["due"]) for d in due] == [("c", 14), ("a", 7)]
    assert lc.snooze(tmp_path, "c", 3, TODAY) == "2026-12-05"
    assert [d["url"] for d in lc.reminders(rows, lc.load_store(tmp_path), TODAY)] == ["a"]
    assert [d["url"] for d in lc.reminders(rows, lc.load_store(tmp_path), date(2026, 12, 5))] == ["c", "a"]
    lc.mark_replied(tmp_path, "a", TODAY)
    assert [d["url"] for d in lc.reminders(rows, lc.load_store(tmp_path), date(2026, 12, 5))] == ["c"]
    assert any(e["kind"] == "replied" for e in lc.load_store(tmp_path)["apps"]["a"]["events"])


def test_contacts_validate_update_and_remove(tmp_path):
    assert not lc.add_contact(tmp_path, "u", "")["ok"]
    assert "LinkedIn" in lc.add_contact(tmp_path, "u", "Jo", "linkedin.com/in/jo")["error"]
    assert "YYYY" in lc.add_contact(tmp_path, "u", "Jo", "", "yesterday")["error"]
    assert lc.add_contact(tmp_path, "u", "Jo", "https://linkedin.com/in/jo", "2026-12-01")["ok"]
    out = lc.add_contact(tmp_path, "u", "jo", "", "2026-12-02")
    assert out["contacts"] == [{"name": "Jo", "linkedin": "https://linkedin.com/in/jo", "last_contact": "2026-12-02", "email": ""}]
    assert lc.remove_contact(tmp_path, "u", "JO")["contacts"] == []


def test_first_moves_wait_for_confirmation_then_apply_automatically(tmp_path):
    ch = [{"url": "u1", "company": "Acme", "stage": "interview", "subject": "Hi"}]
    first = lc.queue_or_apply(tmp_path, ch, confirm_first=2)
    assert first["apply"] == [] and len(first["queued"]) == 1
    lc.queue_or_apply(tmp_path, ch, confirm_first=2)  # same suggestion is not queued twice
    assert len(lc.pending_moves(tmp_path)) == 1
    assert lc.resolve_pending(tmp_path, "u1", "interview", True)["url"] == "u1"
    assert lc.resolve_pending(tmp_path, "u1", "interview", True) is None
    lc.queue_or_apply(tmp_path, [{**ch[0], "url": "u2"}], confirm_first=2)
    assert lc.resolve_pending(tmp_path, "u2", "interview", False) == {}   # rejected: does not count
    assert lc.load_store(tmp_path)["confirmed_moves"] == 1
    lc.queue_or_apply(tmp_path, [{**ch[0], "url": "u3"}], confirm_first=2)
    lc.resolve_pending(tmp_path, "u3", "interview", True)
    assert lc.queue_or_apply(tmp_path, ch, confirm_first=2)["apply"] == ch


def test_csv_export_has_contacts_and_blocks_formula_cells(tmp_path):
    lc.add_contact(tmp_path, "u", "Jo", "https://linkedin.com/in/jo", "2026-12-01")
    out = lc.to_csv([row(company="=SUM(A1)", url="u", found="2026-11-01")], lc.load_store(tmp_path))
    lines = out.strip().splitlines()
    assert lines[0].startswith("company,title,platform")
    assert "'=SUM(A1)" in lines[1] and "Jo (https://linkedin.com/in/jo) last 2026-12-01" in lines[1] and "2026-11-01" in lines[1]


def test_dashboard_bundles_everything_and_survives_a_corrupt_store(tmp_path):
    (tmp_path / "applications_tracker").mkdir()
    lc.store_path(tmp_path).write_text("{not json")
    d = lc.dashboard([row(applied_on="2026-11-10")], tmp_path, TODAY)
    assert d["reminders"][0]["due"] == 14 and d["confirm_first"] == lc.CONFIRM_FIRST and d["funnel"]["totals"]["applied"] == 1


# ── wiring in the desktop panel ──────────────────────────────────────────────────
def _panel():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "macapp"))
    import scan_panel as panel
    return panel


def test_check_replies_queues_first_moves_then_confirm_applies(tmp_path, monkeypatch):
    panel = _panel()
    from applications_tracker import replies
    monkeypatch.setattr(panel, "read_env", lambda ws: {"REPLY_IMAP_USER": "me@x.com", "REPLY_IMAP_PASSWORD": "secret-pass"})
    monkeypatch.setattr(panel, "read_tracker", lambda ws, n=0: [row("Acme Ltd", url="u1")])
    monkeypatch.setattr(replies, "fetch_messages", lambda *a, **k: [{"from": "jo@acme.com", "subject": "Interview", "body": "schedule a call"}])
    moved = []
    monkeypatch.setattr(panel, "set_application_stage", lambda ws, url, stage: moved.append((url, stage)) or {"ok": True})
    r = panel.check_replies(tmp_path)
    assert r["ok"] and r["updated"] == 0 and r["pending"] == 1 and moved == []
    assert panel.confirm_pending_move(tmp_path, "u1", "interview", True) == {"ok": True} and moved == [("u1", "interview")]
    assert not panel.confirm_pending_move(tmp_path, "u1", "interview", True)["ok"]
    lc.queue_or_apply(tmp_path, [{"url": "u2", "company": "B", "stage": "rejected"}])
    assert panel.confirm_pending_move(tmp_path, "u2", "rejected", False) == {"ok": True} and len(moved) == 1


def test_stage_change_is_recorded_in_the_timeline(tmp_path, monkeypatch):
    panel = _panel()
    monkeypatch.setattr(panel, "excel_workbooks", lambda ws: [])
    monkeypatch.setattr(panel, "_set_stage_csv", lambda ws, url, label: {"ok": True})
    monkeypatch.setattr(panel, "account_secret", lambda ws: "")
    assert panel.set_application_stage(tmp_path, "u1", "rejected")["ok"]
    assert lc.load_store(tmp_path)["apps"]["u1"]["events"][0]["kind"] == "rejected"


def test_api_dashboard_timeline_contacts_and_export(tmp_path, monkeypatch):
    panel = _panel()
    monkeypatch.setattr(panel, "GATE_ENABLED", False)
    monkeypatch.setattr(panel, "workspace_dir", lambda: tmp_path)
    monkeypatch.setattr(panel, "read_tracker", lambda ws, n=0: [row(url="u1", found="2026-11-01", applied_on="2026-11-10")])
    monkeypatch.setattr(panel.Path, "home", classmethod(lambda cls: tmp_path))
    api = panel.Api.__new__(panel.Api)
    dash = api.get_dashboard()
    assert dash["reminders"][0]["url"] == "u1", dash
    assert api.save_contact("u1", "Jo", "https://linkedin.com/in/jo")["ok"]
    t = api.get_timeline("u1")
    assert [s["kind"] for s in t["timeline"]] == ["found", "applied"] and t["contacts"][0]["name"] == "Jo"
    assert api.snooze_followup("u1", 3)["until"]
    assert api.mark_replied("u1")["ok"]
    assert api.delete_contact("u1", "Jo")["contacts"] == []
    out = api.export_applications()
    assert out["ok"] and out["count"] == 1 and Path(out["path"]).read_text(encoding="utf-8-sig").startswith("company,title")
    monkeypatch.setattr(panel, "read_tracker", lambda ws, n=0: [])
    assert not api.export_applications()["ok"]


def test_pack_built_day_and_after_approve_warns_about_twins(tmp_path, monkeypatch):
    panel = _panel()
    (tmp_path / "pk").mkdir()
    assert panel._pack_built_day(tmp_path, {"pack": "pk"}) == ""
    (tmp_path / "pk" / "cv.pdf").write_bytes(b"x")
    assert len(panel._pack_built_day(tmp_path, {"pack": "pk"})) == 10 and panel._pack_built_day(tmp_path, {}) == ""
    monkeypatch.setattr(panel, "read_tracker", lambda ws, n=0: [row("Acme", "Data Analyst", "https://linkedin.com/1", platform="LinkedIn")])
    api = panel.Api.__new__(panel.Api)
    warn = api._after_approve(tmp_path, [{"Job URL": "https://boards.greenhouse.io/9", "Company": "Acme Ltd", "Job Role": "Data Analyst"}])
    assert warn[0]["platform"] == "LinkedIn"
    assert lc.load_store(tmp_path)["apps"]["https://boards.greenhouse.io/9"]["events"][0]["kind"] == "approved"


def test_approve_reports_duplicates_only_when_there_are_some(tmp_path, monkeypatch):
    panel = _panel()
    monkeypatch.setattr(panel, "GATE_ENABLED", False)
    monkeypatch.setattr(panel, "workspace_dir", lambda: tmp_path)
    monkeypatch.setattr(panel, "read_tracker", lambda ws, n=0: [row("Acme", "Data Analyst", "https://linkedin.com/1", platform="LinkedIn")])
    import services.approval as approval
    job = {"Job URL": "https://boards.greenhouse.io/9", "Company": "Acme", "Job Role": "Data Analyst"}
    monkeypatch.setattr(approval, "approve_jobs", lambda *a, **k: {"approved": [job]})
    api = panel.Api.__new__(panel.Api)
    api._ws_env = lambda ws: __import__("contextlib").nullcontext()
    monkeypatch.setattr(panel, "known_search", lambda x: None, raising=False)
    import services.searches as searches
    monkeypatch.setattr(searches, "resolve_current", lambda *a, **k: type("S", (), {"scanned": "a.xlsx", "approved": "b.xlsx"})())
    import services.excel_tracker as et
    monkeypatch.setattr(et, "ExcelTracker", lambda p: None)
    out = api.approve_jobs({})
    assert out["approved"] == 1 and out["duplicates"][0]["platform"] == "LinkedIn"
    monkeypatch.setattr(panel, "read_tracker", lambda ws, n=0: [])
    assert "duplicates" not in api.approve_jobs({})


# ── referral asks ────────────────────────────────────────────────────────────────
def test_referral_validate_update_and_remove(tmp_path):
    assert not lc.add_referral(tmp_path, "u", "")["ok"]
    assert not lc.add_referral(tmp_path, "u", "Jo", linkedin="javascript:x")["ok"]
    assert not lc.add_referral(tmp_path, "u", "Jo", status="maybe")["ok"]
    assert not lc.add_referral(tmp_path, "u", "Jo", asked_on="yesterday")["ok"]
    out = lc.add_referral(tmp_path, "u", "Jo", "https://linkedin.com/in/jo", today=TODAY)
    assert out["referrals"] == [{"name": "Jo", "linkedin": "https://linkedin.com/in/jo", "asked_on": "2026-12-02", "status": "asked", "last_follow_up": ""}]
    out = lc.add_referral(tmp_path, "u", "JO", status="REPLIED", last_follow_up="2026-12-05")
    assert len(out["referrals"]) == 1 and out["referrals"][0]["status"] == "replied"
    assert out["referrals"][0]["asked_on"] == "2026-12-02" and out["referrals"][0]["linkedin"]
    assert lc.remove_referral(tmp_path, "u", "jo")["referrals"] == []


def test_old_store_without_referrals_still_loads(tmp_path):
    lc.save_store(tmp_path, {"apps": {"u": {"events": [], "contacts": [{"name": "R", "linkedin": "", "last_contact": ""}]}}, "pending": [], "confirmed_moves": 0})
    store = lc.load_store(tmp_path)
    assert lc.referrals_of(store, "u") == []
    assert lc.add_referral(tmp_path, "u", "Jo", today=TODAY)["ok"]
    assert lc.load_store(tmp_path)["apps"]["u"]["contacts"][0]["name"] == "R"


def test_referral_nudge_only_after_more_than_seven_days_with_no_reply(tmp_path):
    for name, asked, status, follow in [("Old", "2026-11-20", "asked", ""), ("Edge", "2026-11-25", "asked", ""), ("Fresh", "2026-11-30", "asked", ""),
                                         ("Replied", "2026-11-01", "replied", ""), ("Referred", "2026-11-01", "referred", ""),
                                         ("Declined", "2026-11-01", "declined", ""), ("Chased", "2026-11-10", "asked", "2026-11-30")]:
        lc.add_referral(tmp_path, "u", name, asked_on=asked, status=status, last_follow_up=follow)
    nudges = lc.referral_nudges([row(url="u")], lc.load_store(tmp_path), TODAY)
    assert [n["name"] for n in nudges] == ["Old"]        # 'Edge' is exactly 7 days: not yet; 'Chased' was followed up 2 days ago
    assert nudges[0]["days"] == 12 and nudges[0]["company"] == "Acme"
    assert lc.dashboard([row(url="u")], tmp_path, TODAY)["referral_nudges"][0]["name"] == "Old"


def test_referrals_show_in_timeline_and_csv(tmp_path):
    lc.add_referral(tmp_path, "u", "Jo", "https://linkedin.com/in/jo", "2026-11-20", "referred", "2026-11-25")
    store = lc.load_store(tmp_path)
    t = lc.timeline(row(url="u", found="2026-11-01"), store)
    assert [s["kind"] for s in t] == ["found", "referral"] and t[1]["label"] == "Referral asked" and "Jo (referred)" in t[1]["note"]
    csv_text = lc.to_csv([row(url="u")], store)
    assert csv_text.splitlines()[0].split(",")[-2] == "referrals"
    assert "Jo [referred] (https://linkedin.com/in/jo) asked 2026-11-20 follow-up 2026-11-25" in csv_text


def test_api_referrals_and_pay_range(tmp_path, monkeypatch):
    panel = _panel()
    monkeypatch.setattr(panel, "GATE_ENABLED", False)
    monkeypatch.setattr(panel, "workspace_dir", lambda: tmp_path)
    monkeypatch.setattr(panel, "read_tracker", lambda ws, n=0: [row(url="u1")])
    monkeypatch.setattr(panel, "app_support_dir", lambda: tmp_path / "home")
    api = panel.Api.__new__(panel.Api)
    assert api.save_referral("u1", "Jo", "", "2026-11-01")["ok"]
    assert api.get_timeline("u1")["referrals"][0]["name"] == "Jo"
    assert api.delete_referral("u1", "Jo")["referrals"] == []
    assert api.get_pay_range() == {"ok": True, "min": None, "max": None, "currency": "GBP"}
    assert not api.save_pay_range("abc", "")["ok"] and not api.save_pay_range("-5", "")["ok"] and not api.save_pay_range("50000", "40000")["ok"]
    assert api.save_pay_range("£35,000", "45000") == {"ok": True, "min": 35000, "max": 45000, "currency": "GBP"}
    assert panel.pay_fields("£350 a day") == {"pay_year": 91000, "pay_tag": "Above"}
    assert panel.pay_fields("competitive") == {"pay_year": None, "pay_tag": ""}
    assert panel.pay_fields("$90,000 a year") == {"pay_year": None, "pay_tag": ""}
    assert api.save_pay_range("", "")["max"] is None and panel.pay_fields("£30,000 a year")["pay_tag"] == ""
