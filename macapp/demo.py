"""Sample-data demo workspace. Fills a separate temporary folder with clearly fake jobs, scores, packs and replies so a
new user can try Review, Documents and Applications without connecting anything. It never reads or writes the real data
folder: callers point the app at the folder returned by create_demo_workspace() and drop it again on exit."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List

DEMO_PREFIX = "job-finder-demo-"
SEARCH = "demo-ai-intern"
PROFILE = {
    "candidate": {"name": "Sam Example (demo)", "email": "sam@example.invalid", "location": "London", "phone": "",
                  "summary": "Demo profile. Everything here is made up."},
    "search_preferences": {"target_topics": ["applied AI"], "level": "intern", "target_roles": ["AI Engineer Intern"],
                           "target_locations": ["London"], "timeframe": "24h", "min_ats_score_threshold": 65},
}
ANSWERS = [{"question": "Earliest start date", "answer": "Demo answer: available to start immediately."}]
# (company, role, level, fit, scored_by, platform, match, status, stage events as (kind, days_ago))
JOBS = [
    ("Acme AI (demo)", "AI Engineer Intern", "intern", 91, "AI", "LinkedIn", "Core", "Approved", [("found", 9), ("approved", 8), ("pack_built", 8)]),
    ("Example Labs (demo)", "Machine Learning Intern", "intern", 88, "Keyword", "Greenhouse", "Core", "Applied", [("found", 14), ("applied", 12)]),
    ("Sample Robotics (demo)", "Applied Scientist Intern", "intern", 84, "AI", "Lever", "Core", "Interview", [("found", 20), ("applied", 18), ("replied", 10), ("interview", 6)]),
    ("Fictional Bank (demo)", "Data Science Summer Intern", "intern", 79, "Keyword", "Indeed", "Related", "Rejected", [("found", 25), ("applied", 22), ("rejected", 12)]),
    ("Placeholder Systems (demo)", "Software Engineering Intern", "intern", 76, "Keyword", "Workday", "Related", "New", [("found", 2)]),
    ("Test Quant (demo)", "Quantitative Research Intern", "intern", 74, "AI", "LinkedIn", "Related", "New", [("found", 1)]),
    ("Dummy Vision (demo)", "Computer Vision Intern", "intern", 68, "Keyword", "Indeed", "Related", "New", [("found", 1)]),
    ("Mock Health (demo)", "NLP Engineering Intern", "intern", 86, "Keyword", "Greenhouse", "Core", "Approved", [("found", 5), ("approved", 4), ("pack_built", 4)]),
]


def is_demo_dir(path: Any) -> bool:
    if not path:
        return False
    p = Path(str(path)).resolve()
    return p.name.startswith(DEMO_PREFIX) and p.parent == Path(tempfile.gettempdir()).resolve()


def _write_pack(folder: Path, company: str, role: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "REVIEW.md").write_text(f"# Demo review: {role} at {company}\n\nSample data. Nothing here is real.\n", encoding="utf-8")
    (folder / "manifest.json").write_text(json.dumps({"company": company, "role": role, "status": "Ready for review",
                                                      "cv_tailored": True, "cover_letter": "Yes", "warnings": [], "demo": True}, indent=2), encoding="utf-8")
    (folder / "cover_letter.txt").write_text(f"Dear hiring team at {company},\n\nThis is a sample cover letter for the demo. "
                                             "It claims nothing about a real person.\n\nSam Example (demo)\n", encoding="utf-8")
    (folder / "cv.json").write_text(json.dumps({"name": "Sam Example (demo)", "experience": [{"company": "Demo Co", "title": "Intern",
                                    "description": ["Built a sample model.", "Wrote a sample report."]}]}, indent=2), encoding="utf-8")


def seed_demo_workspace(ws: Path) -> Dict[str, Any]:
    """Writes the sample data into ws (an empty folder you own). Returns counts."""
    from applications_tracker import lifecycle
    from services import application_pack, searches
    from services.excel_tracker import ExcelTracker

    ws.mkdir(parents=True, exist_ok=True)
    (ws / "candidate_profile.json").write_text(json.dumps(PROFILE, indent=2), encoding="utf-8")
    (ws / "saved_answers.json").write_text(json.dumps(ANSWERS, indent=2), encoding="utf-8")
    prev = os.environ.get("JOB_FINDER_ROOT")
    os.environ["JOB_FINDER_ROOT"] = str(ws)
    try:
        s, _ = searches.get_or_create(SEARCH, topics=["applied AI"], level="intern", location="London")
        today = date.today()
        records: List[Dict[str, Any]] = []
        for i, (company, role, level, fit, by, platform, match, status, events) in enumerate(JOBS, start=1):
            url = f"https://example.invalid/demo-jobs/{i}"
            found = (today - timedelta(days=events[0][1])).isoformat()
            rec: Dict[str, Any] = {
                "ID": i, "Company": company, "Job Role": role, "Location": "London (demo)", "Platform": platform, "Status": status,
                "ATS %": fit, "Scored By": by, "Role Level": level, "Match": match, "Job URL": url, "Date Found": found,
                "Approve": "Yes" if status in ("Approved", "Applied", "Interview") else "",
                "Closing Date": (today + timedelta(days=10 + i)).isoformat(), "Salary": "Demo salary",
                "Notes": "Demo data: not a real job.",
            }
            if any(k == "pack_built" for k, _ in events):
                pack = Path(application_pack.pack_folder_for({"ID": i, "Company": company, "Job Role": role}, base=s.packs))
                _write_pack(pack, company, role)
                rec["Pack Folder"] = str(pack)
            records.append(rec)
        ExcelTracker(s.scanned).add_jobs(records)
        for i, (_c, _r, *_rest, events) in enumerate(JOBS, start=1):
            for kind, days_ago in events:
                note = "Demo reply: thanks for applying, we would like to talk." if kind == "replied" else ""
                lifecycle.record_event(ws, f"https://example.invalid/demo-jobs/{i}", kind, note, (today - timedelta(days=days_ago)).isoformat())
    finally:
        if prev is None:
            os.environ.pop("JOB_FINDER_ROOT", None)
        else:
            os.environ["JOB_FINDER_ROOT"] = prev
    return {"jobs": len(JOBS), "packs": sum(1 for j in JOBS if any(k == "pack_built" for k, _ in j[-1])), "search": SEARCH}


def create_demo_workspace() -> Path:
    """A fresh temporary folder, seeded. Raises if seeding fails (and removes the folder)."""
    ws = Path(tempfile.mkdtemp(prefix=DEMO_PREFIX))
    try:
        seed_demo_workspace(ws)
    except Exception:
        shutil.rmtree(ws, ignore_errors=True)
        raise
    return ws


def remove_demo_workspace(ws: Any) -> bool:
    """Deletes a demo folder. Refuses anything that is not a folder this module made."""
    if not is_demo_dir(ws) or not Path(str(ws)).is_dir():
        return False
    shutil.rmtree(str(ws), ignore_errors=True)
    return True
