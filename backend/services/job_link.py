"""Add one job to a search workbook from a pasted posting link (scrape, score, append as New)."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List

from services import fit_scorer, job_level, job_terms
from services import closing_date as closing_date_utils
from services.excel_tracker import ExcelTracker, record_from_payload
from utils.url_safety import is_public_http_url

MAX_LINKS = 20
_BAD_TITLES = ("indeed job", "job posting", "unavailable", "not found", "just a moment", "target job",
               "cloudflare verification error")


def _fail(url: str, reason: str, error: str, retry: bool) -> Dict[str, Any]:
    """reason: invalid_link | timeout | unreachable | blocked | rate_limited | no_description. retry: worth trying again."""
    return {"url": url, "status": "error", "reason": reason, "error": error, "retry": retry}


def split_links(text: str) -> List[str]:
    """Links from pasted text (one per line or whitespace separated), de-duplicated, order kept."""
    seen, out = set(), []
    for tok in (text or "").replace(",", " ").split():
        tok = tok.strip()
        if tok and tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out[:MAX_LINKS]


def _resume_data(candidate: dict) -> dict:
    return {
        "name": candidate.get("name"), "location": candidate.get("location"),
        "skills": candidate.get("core_skills", []),
        "experience": [{"role": e.get("role", ""), "company": e.get("company", ""),
                        "description": e.get("highlights", [])} for e in candidate.get("work_experience", [])],
        "raw_text": "",
    }


async def _scrape(url: str) -> Dict[str, Any]:
    from services.scraper import scrape_job_description
    return await asyncio.wait_for(scrape_job_description(url), timeout=45)


def _keyword_score(job: dict, candidate: dict) -> None:
    from services.ats_scorer import compute_ats_score, compute_overall_score, estimate_role_fit_score
    resume, jd = _resume_data(candidate), job["description"]
    res = compute_ats_score(resume, jd)
    rf = estimate_role_fit_score(resume, jd)
    score = compute_overall_score(res.skills_score, res.experience_score, rf)
    job.update({"ats_score": score, "score": score, "matched_skills": res.matched_skills,
                "missing_skills": res.missing_skills, "skills_score": res.skills_score,
                "exp_score": res.experience_score, "role_fit_score": rf, "scoring": "Keyword"})


async def add_job_from_url(url: str, tracker: ExcelTracker, candidate: dict) -> Dict[str, Any]:
    """Result: {url, status: added|duplicate|error, error?, title?, company?, fit?}. Never raises."""
    url = (url or "").strip()
    ok, why = is_public_http_url(url)
    if not ok:
        return _fail(url, "invalid_link", f"Not a usable link: {why}", False)
    try:
        live = await _scrape(url)
    except asyncio.TimeoutError:
        return _fail(url, "timeout", "The page took too long to load. Try again.", True)
    except Exception as e:  # noqa: BLE001
        return _fail(url, "unreachable", f"Could not open the page ({type(e).__name__}). Check the link and your connection.", True)
    if not isinstance(live, dict) or live.get("is_bot_blocked"):
        return _fail(url, "blocked", "The site blocked the read. Open it in Chrome and add the job by hand.", False)
    jd = (live.get("description") or "").strip()
    if "myworkdayjobs.com" in url and (len(jd) < 300 or (live.get("title") or "").strip().lower() in ("careers", "job posting")):
        return _fail(url, "rate_limited", "Workday is limiting requests right now, or the posting has closed. Try again in a few minutes.", True)
    if len(jd) < 100:
        return _fail(url, "no_description", "No job description found at that link. It may be closed, or needs a sign-in.", False)
    title = (live.get("title") or "").strip()
    company = (live.get("company") or "").strip()
    job: Dict[str, Any] = {
        "url": url, "description": jd,
        "title": "" if title.lower() in _BAD_TITLES else title,
        "company": "" if company.lower() in ("indeed employer", "company", "not found") else company,
    }
    lv = job_level.classify(job["title"], jd)
    bucket = lv.bucket if lv.bucket in ("intern", "graduate") else None
    if not await fit_scorer.score_job(job, candidate, bucket):
        _keyword_score(job, candidate)
    job_terms.enrich_job(job)
    cd = closing_date_utils.from_job(job)
    if not cd and job.get("llm_closing_date"):
        cd = closing_date_utils.parse_date(job["llm_closing_date"])
    ms, xs = job.get("matched_skills") or [], job.get("missing_skills") or []
    rec = record_from_payload({
        "company": job["company"], "job_title": job["title"] or "(untitled)", "platform": "Pasted link",
        "closing_date": cd.isoformat() if cd else None, "overall_ats": job.get("ats_score") or job.get("score"),
        "skills_match": job.get("skills_score"), "experience_match": job.get("exp_score"),
        "role_fit": job.get("role_fit_score"),
        "matched_skills": ", ".join(ms) if isinstance(ms, list) else ms,
        "missing_skills": ", ".join(xs) if isinstance(xs, list) else xs,
        "salary": job.get("salary"), "sponsorship": job.get("sponsorship"), "role_level": lv.tag, "years_exp": lv.years_label, "job_url": url,
        "status": "Skipped" if job.get("knockout") else "New",
        "scored_by": job.get("scoring") or "Keyword", "fit_summary": job.get("fit_summary") or "",
        "notes": f"Knockout: {job['knockout']}" if job.get("knockout") else "Added from a pasted link",
    })
    added, _dups = tracker.add_jobs([rec])
    if not added:
        return {"url": url, "status": "duplicate", "title": job["title"], "company": job["company"]}
    return {"url": url, "status": "added", "title": job["title"], "company": job["company"],
            "fit": int(job.get("ats_score") or job.get("score") or 0), "id": added[0].get("ID")}
