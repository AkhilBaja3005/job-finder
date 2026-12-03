import os
import time
import sys
import shutil
import asyncio
from contextlib import asynccontextmanager
from dotenv import load_dotenv

# Ensure backend root is always on sys.path across all invocation environments
_backend_root = os.path.dirname(os.path.abspath(__file__))
if _backend_root not in sys.path:
    sys.path.insert(0, _backend_root)

# Load environment variables
load_dotenv()

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, FileResponse

from services.session_store import (
    BASE_DIR,
    UPLOAD_DIR,
    OUTPUT_DIR,
    USER_DATA_DIR,
    get_session_data,
    set_session_data,
    LLMClientLogQueue,
    _get_user_storage_dirs,
    _user_output_paths,
    _safe_key
)
from services.cron_scheduler import background_cron_worker
from services.auth import TooManySyncGuesses
from services.seo import apply_seo
from routes.auth_routes import router as auth_router
from routes.resume_routes import router as resume_router
from routes.job_routes import router as job_router, _extract_company_from_jd
from routes.ai_routes import router as ai_router
from routes.admin_routes import router as admin_router
from routes.mcp_routes import router as mcp_router
from routes.oauth_routes import router as oauth_router
from routes.queue_routes import router as queue_router
from utils.latex_utils import compile_and_check_page_metrics, apply_latex_hotfix, generate_latex_from_json
from services.overleaf import upload_zip_to_tmpfiles


def _sync_fallback_resume_cls():
    """Ensure baseline resume.cls is synced to uploads and assets."""
    assets_cls = os.path.join(BASE_DIR, "assets", "resume.cls")
    uploads_cls = os.path.join(UPLOAD_DIR, "resume.cls")
    if os.path.exists(assets_cls) and not os.path.exists(uploads_cls):
        try:
            shutil.copy2(assets_cls, uploads_cls)
            print(f"Synced fallback resume.cls from {assets_cls} to {uploads_cls}")
        except Exception as e:
            print(f"Warning: Failed to sync resume.cls to uploads: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Ensure directory structure and baseline assets
    _sync_fallback_resume_cls()

    try:
        from services.auth import supabase_key_warning
        _sb_warning = supabase_key_warning()
        if _sb_warning:
            print(f"[security] WARNING: {_sb_warning}")
        from services.secret_store import encryption_enabled
        if not encryption_enabled():
            print("[security] WARNING: KEY_ENCRYPTION_SECRET (or ENCRYPTION_KEY) is not set: users' saved LLM keys are stored unencrypted.")
    except Exception as _sec_err:
        print(f"[security] startup checks skipped: {_sec_err}")

    # Automatically audit & migrate existing legacy files on persistent volumes (Hugging Face / local) to AES-256-GCM
    try:
        from services.storage_encryption import migrate_storage_directory_to_encrypted
        # In HF Spaces persistent volume is mounted at STORAGE_ROOT (/data or BASE_DIR)
        for target_dir in [USER_DATA_DIR, os.path.join(BASE_DIR, "user_data"), UPLOAD_DIR, OUTPUT_DIR]:
            if os.path.exists(target_dir):
                await asyncio.to_thread(migrate_storage_directory_to_encrypted, target_dir)
    except Exception as enc_mig_err:
        print(f"Storage encryption auto-migration notice: {enc_mig_err}")

    # Ensure UK sponsor database is initialized/synced in background without blocking startup
    async def _auto_sync_sponsors():
        try:
            from services.uk_sponsor_service import sync_uk_sponsors
            # Run in worker thread to prevent blocking event loop
            await asyncio.to_thread(sync_uk_sponsors, force=False)
        except Exception as e:
            print(f"Background sponsor sync skipped: {e}")

    asyncio.create_task(_auto_sync_sponsors())

    # Launch Playwright browser instance if available
    browser = None
    playwright = None
    if os.getenv("DISABLE_STARTUP_BROWSER") not in ("1", "true", "True"):
        try:
            from playwright.async_api import async_playwright
            playwright = await async_playwright().start()
            launch_args = [
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu"
            ]
            try:
                browser = await playwright.chromium.launch(
                    headless=True,
                    args=launch_args
                )
            except Exception:
                try:
                    browser = await playwright.chromium.launch(
                        channel="chrome",
                        headless=True,
                        args=launch_args
                    )
                except Exception:
                    browser = None

            if browser:
                app.state.browser = browser
                app.state.playwright = playwright
                print("Headless browser pool initialized successfully.")
            else:
                app.state.browser = None
                app.state.playwright = None
                if playwright:
                    try:
                        await playwright.stop()
                    except Exception:
                        pass
                    playwright = None
                print("Playwright browser pool skipped (using high-speed direct API discovery).")
        except Exception as e:
            print(f"Playwright background pool skipped: {e}")
            app.state.browser = None
            app.state.playwright = None

    # Start background cron worker
    cron_task = asyncio.create_task(background_cron_worker())

    yield

    # Shutdown
    cron_task.cancel()
    if browser:
        try:
            await browser.close()
        except Exception:
            pass
    if playwright:
        try:
            await playwright.stop()
        except Exception:
            pass


# ─────────────────────────────────────────────────────────────────────────────
# FastAPI Application & Router Mounts
# ─────────────────────────────────────────────────────────────────────────────
# The interactive API docs list every route and schema, so they are off unless ENABLE_API_DOCS=1.
_docs_enabled = os.getenv("ENABLE_API_DOCS", "0").strip() in ("1", "true", "True", "yes")
app = FastAPI(
    title="Job Finder & ATS Tailor API",
    description="Full-stack automated Job Discovery, ATS Match Scoring, Resume Tailoring, and AI Auto-Apply Backend",
    version="3.1.0",
    lifespan=lifespan,
    docs_url="/docs" if _docs_enabled else None,
    redoc_url="/redoc" if _docs_enabled else None,
    openapi_url="/openapi.json" if _docs_enabled else None,
)


@app.middleware("http")
async def _remember_client_ip(request, call_next):
    """Stores the real client IP (behind the proxy) for rate limits and failed-login counting."""
    from services.request_context import client_ip_var, get_client_ip
    token = client_ip_var.set(get_client_ip(request.client.host if request.client else None, request.headers.get("x-forwarded-for")))
    try:
        return await call_next(request)
    finally:
        client_ip_var.reset(token)


@app.middleware("http")
async def _traffic_control(request, call_next):
    """Per-client rate limit (low for costly routes) and request counters for /metrics."""
    from fastapi.responses import JSONResponse
    from services import traffic
    from services.request_context import client_ip_var
    kind = traffic.classify(request.method, request.url.path) if traffic.enabled() else None
    if kind:
        ok, retry = traffic.limiter.check(client_ip_var.get(), kind)
        auth = request.headers.get("authorization") or ""
        if ok and auth.lower().startswith("bearer ") and len(auth) > 14:
            from services import quota
            ok, retry = traffic.limiter.check_user(quota.user_key(auth[7:].strip()), kind)
        if not ok:
            traffic.metrics.begin(); traffic.metrics.end(429, 0.0)
            return JSONResponse(status_code=429, content={"detail": "Too many requests. Try again shortly."}, headers={"Retry-After": str(retry)})
    started = time.perf_counter()
    traffic.metrics.begin()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        traffic.metrics.end(status, time.perf_counter() - started)


@app.exception_handler(TooManySyncGuesses)
async def _too_many_sync_guesses(request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=429, content={"detail": str(exc)}, headers={"Retry-After": "600"})

# CORS Configuration
app.add_middleware(
    CORSMiddleware,
    # Origins stay open on purpose: the extension's content script calls the API from whatever job site is open.
    # Auth is a bearer token in a header, never a cookie, so credentials are not allowed cross-site.
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register Domain-Specific Routers
app.include_router(auth_router)
app.include_router(resume_router)
app.include_router(job_router)
app.include_router(ai_router)
app.include_router(admin_router)
app.include_router(mcp_router)
app.include_router(oauth_router)
app.include_router(queue_router)

# Mount Static Asset Directories
if os.path.exists(OUTPUT_DIR):
    app.mount("/output", StaticFiles(directory=OUTPUT_DIR), name="output")

if os.path.exists(os.path.join(BASE_DIR, "assets")):
    app.mount("/backend_assets", StaticFiles(directory=os.path.join(BASE_DIR, "assets")), name="backend_assets")

# Mount Frontend Build & SPA Catch-All Route
_this_backend = os.path.dirname(os.path.abspath(__file__))
frontend_candidates = [
    os.path.abspath(os.path.join(BASE_DIR, "frontend/dist")),
    os.path.abspath(os.path.join(BASE_DIR, "../frontend/dist")),
    os.path.join(_this_backend, "static_frontend"),
    "/app/frontend/dist",
]
frontend_dist = next((p for p in frontend_candidates if os.path.exists(os.path.join(p, "index.html"))), None)


if frontend_dist and os.path.exists(frontend_dist):
    assets_dir = os.path.join(frontend_dist, "assets")

    if os.path.exists(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.api_route("/{rest_of_path:path}", methods=["GET", "HEAD"], response_class=HTMLResponse, include_in_schema=False)
    async def serve_spa_frontend(rest_of_path: str):
        # 1. Block directory traversal and sensitive environment / key scanners
        forbidden_substrings = ("..", ".env", ".aws", ".git", ".ssh", "passwd", "environ", "actuator", "graphql", "config.json", "credentials", "phpinfo", "swagger", "meta-data", "secrets.toml")
        if any(bad in rest_of_path.lower() for bad in forbidden_substrings):
            raise HTTPException(status_code=404, detail="Not Found")

        # 2. Block direct access to internal api routes if not handled by routers
        dist_path = frontend_dist or ""
        if rest_of_path and not rest_of_path.startswith("api") and dist_path:
            try:
                # Resolve canonical safe path within frontend_dist
                target = os.path.abspath(os.path.join(dist_path, rest_of_path))
                if target.startswith(dist_path) and os.path.exists(target) and os.path.isfile(target):
                    return FileResponse(target)
            except Exception:
                pass

        index_file = os.path.join(dist_path, "index.html") if dist_path else ""
        if index_file and os.path.exists(index_file):
            with open(index_file, encoding="utf-8") as fh:
                return HTMLResponse(apply_seo(fh.read(), rest_of_path))
        return HTMLResponse("<h1>Job Finder Backend is Running </h1><p>Frontend assets not found.</p>", status_code=200)



def uvicorn_workers() -> int:
    """UVICORN_WORKERS (default 1). More than one needs the shared store (SQLite file or Redis), which is the default."""
    try:
        return max(1, int(os.getenv("UVICORN_WORKERS", "1")))
    except ValueError:
        return 1


def start_server():
    """Entrypoint for job-finder-server console script."""
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    host = os.getenv("HOST", "0.0.0.0")
    uvicorn.run("backend.main:app", host=host, port=port, reload=False, workers=uvicorn_workers())


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    # Disable reload in production to prevent address already in use errors
    reload_enabled = os.getenv("ENVIRONMENT", "").lower() == "development"
    workers = 1 if reload_enabled else uvicorn_workers()
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=reload_enabled, **({"workers": workers} if workers > 1 else {}))
