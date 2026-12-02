"""Queued versions of the slow endpoints. The old endpoints (/compile_latex, /scrape_job, ...) keep working unchanged;
these return a job id at once and the result is read from GET /queue/status/{job_id}."""
import asyncio
import base64
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

from services import job_queue, quota
from routes.ai_routes import _charge_ai
from routes.job_routes import _check_rate_limit

router = APIRouter(tags=["Queue"])


def _token(authorization: Optional[str]) -> Optional[str]:
    return authorization.split(" ")[1] if authorization and authorization.startswith("Bearer ") and len(authorization.split(" ")) > 1 else None


def _owner(request: Request, token: Optional[str]) -> str:
    return quota.user_key(token, request.client.host if request.client else "")


def _enqueue(kind: str, request: Request, token: Optional[str], fn, *args) -> Dict[str, Any]:
    try:
        job_id = job_queue.submit(kind, _owner(request, token), fn, *args)
    except job_queue.QueueFull as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "5"})
    return {"ok": True, "job_id": job_id, "status": "queued", "status_url": f"/queue/status/{job_id}"}


class QueueCompile(BaseModel):
    latex_code: str


class QueueScrape(BaseModel):
    url: str


class QueueTailor(BaseModel):
    master_latex: str
    job_title: str = ""
    job_description: str
    suggestions: Dict[str, Any] = {}
    missing_skills: List[str] = []
    user_selected_skills: Optional[List[str]] = None
    tailoring_intensity: str = "balanced"


def _compile(latex_code: str, token: Optional[str]) -> Dict[str, Any]:
    from services.session_store import _get_user_storage_dirs, _safe_key
    from services.storage_encryption import compile_encrypted_latex
    from utils.latex_utils import apply_latex_hotfix
    _, out_dir = _get_user_storage_dirs(token or "guest")
    try:
        pdf, pages = compile_encrypted_latex(apply_latex_hotfix(latex_code), out_dir, f"tailored_resume_{_safe_key(token)}", token)
    except FileNotFoundError:
        raise HTTPException(status_code=503, detail="The LaTeX engine (tectonic) is not installed on this server.")
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"pdf_base64": base64.b64encode(pdf).decode("ascii"), "page_count": pages}


def _scrape(url: str) -> Dict[str, Any]:
    from services.scraper import scrape_job_description
    scraped = asyncio.run(scrape_job_description(url))
    return {"title": scraped.get("title", ""), "description": scraped.get("description", ""), "company": scraped.get("company", "")}


def _tailor(body: Dict[str, Any], api_key: Optional[str]) -> Dict[str, Any]:
    from services.llm_agent import tailor_latex_code
    latex = tailor_latex_code(body["master_latex"], body["job_title"], body["job_description"], body["suggestions"], body["missing_skills"],
                              custom_api_key=api_key, user_selected_skills=body.get("user_selected_skills"),
                              tailoring_intensity=body.get("tailoring_intensity") or "balanced")
    return {"latex_code": latex}


@router.post("/queue/compile_latex")
async def queue_compile(body: QueueCompile, http_request: Request, authorization: Optional[str] = Header(None)):
    token = _token(authorization)
    _check_rate_limit(http_request, "queue_compile", max_requests=30, window_seconds=60, token=token)
    return _enqueue("compile_latex", http_request, token, _compile, body.latex_code, token)


@router.post("/queue/scrape_job")
async def queue_scrape(body: QueueScrape, http_request: Request, authorization: Optional[str] = Header(None)):
    token = _token(authorization)
    _check_rate_limit(http_request, "queue_scrape", max_requests=10, window_seconds=60)
    return _enqueue("scrape_job", http_request, token, _scrape, body.url)


@router.post("/queue/tailor")
async def queue_tailor(body: QueueTailor, http_request: Request, authorization: Optional[str] = Header(None),
                       x_gemini_api_key: Optional[str] = Header(None)):
    token = _token(authorization)
    _charge_ai(http_request, token)
    return _enqueue("tailor", http_request, token, _tailor, body.dict(), x_gemini_api_key)


@router.get("/queue/status/{job_id}")
async def queue_status(job_id: str, http_request: Request, authorization: Optional[str] = Header(None)):
    rec = job_queue.status(job_id, _owner(http_request, _token(authorization)))
    if rec is None:
        raise HTTPException(status_code=404, detail="Unknown or expired job.")
    return {"ok": True, **rec}
