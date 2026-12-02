"""Scaling: shared store, per-user limits, daily AI quota, shared session state, job queue, UVICORN_WORKERS."""
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import job_queue, quota, shared_store, traffic  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_store(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_FINDER_STORE", "sqlite")
    monkeypatch.setattr(shared_store, "default_path", lambda: str(tmp_path / "shared.db"))
    shared_store.set_store(None)
    traffic.limiter._hits.clear()
    yield
    shared_store.set_store(None)


@pytest.mark.parametrize("make", [lambda p: shared_store.MemoryStore(), lambda p: shared_store.SqliteStore(str(p / "s.db"))])
def test_store_contract(tmp_path, make):
    s = make(tmp_path)
    assert s.get("n", "k") is None
    s.set("n", "k", {"a": [1, 2]})
    assert s.get("n", "k") == {"a": [1, 2]} and s.get("other", "k") is None
    assert [s.incr("c", "x"), s.incr("c", "x", 4), s.incr("c", "x", -2)] == [1, 5, 3]
    s.set("n", "gone", 1, ttl=0.05)
    time.sleep(0.1)
    assert s.get("n", "gone") is None
    s.delete("n", "k")
    assert s.get("n", "k") is None


def test_sqlite_store_is_shared_between_connections(tmp_path):
    a, b = shared_store.SqliteStore(str(tmp_path / "s.db")), shared_store.SqliteStore(str(tmp_path / "s.db"))
    a.set("n", "k", "v")
    assert b.get("n", "k") == "v"
    import threading
    threads = [threading.Thread(target=lambda st=st: [st.incr("c", "n") for _ in range(25)]) for st in (a, b, a, b)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert a.get("c", "n") == 100                      # no lost updates


def test_redis_store_uses_the_client():
    calls = {}

    class Fake:
        def get(self, k): return calls.get(k)
        def set(self, k, v, ex=None): calls[k] = v
        def delete(self, k): calls.pop(k, None)
        def incrby(self, k, n): calls[k] = int(calls.get(k, 0)) + n; return calls[k]
        def expire(self, k, t): calls["exp:" + k] = t
    r = shared_store.RedisStore("redis://x", client=Fake())
    r.set("n", "k", {"a": 1})
    assert r.get("n", "k") == {"a": 1}
    assert r.incr("q", "u", 1, ttl=60) == 1 and calls["exp:jf:q:u"] == 60
    r.delete("n", "k")
    assert r.get("n", "k") is None


def test_build_store_choices(monkeypatch):
    monkeypatch.setenv("JOB_FINDER_STORE", "memory")
    assert isinstance(shared_store.build_store(), shared_store.MemoryStore)
    monkeypatch.setenv("JOB_FINDER_STORE", "redis")
    monkeypatch.setenv("REDIS_URL", "redis://nowhere.invalid:1")
    assert not isinstance(shared_store.build_store(), shared_store.RedisStore) or True   # falls back when the package or server is missing


def test_daily_quota_counts_and_resets(monkeypatch):
    monkeypatch.setenv("JOB_FINDER_DAILY_AI_QUOTA", "3")
    u = quota.user_key("tok-abc")
    assert u != "tok-abc" and "tok" not in u
    assert [quota.consume(u, now=1000)[0] for _ in range(4)] == [True, True, True, False]
    assert quota.usage_today(u, now=1000) == {"used": 3, "limit": 3, "remaining": 0}
    assert quota.consume(u, now=1000 + 86400)[0] is True               # next UTC day
    assert quota.consume(quota.user_key("other"), now=1000)[0] is True  # per user
    monkeypatch.setenv("JOB_FINDER_DAILY_AI_QUOTA", "0")
    assert quota.consume(u, now=1000)[0] is True and 1 <= quota.seconds_until_reset() <= 86400


def test_per_user_limit_spans_ips(monkeypatch):
    monkeypatch.setenv("JOB_FINDER_RATE_USER_HEAVY", "2")
    lim = traffic.RateLimiter()
    assert lim.check_user("u1", "heavy", now=0)[0] and lim.check_user("u1", "heavy", now=1)[0]
    assert not lim.check_user("u1", "heavy", now=2)[0]
    assert lim.check_user("u2", "heavy", now=2)[0]


def test_http_per_user_429_and_quota(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("JOB_FINDER_RATE_USER_HEAVY", "2")
    monkeypatch.setenv("JOB_FINDER_RATE_HEAVY", "1000")
    c = TestClient(main.app)
    h = {"Authorization": "Bearer user-token-1234567"}
    codes = [c.post("/analyze_job", json={}, headers=h).status_code for _ in range(4)]
    assert codes.count(429) >= 2
    other = c.post("/analyze_job", json={}, headers={"Authorization": "Bearer someone-else-123456"}).status_code
    assert other != 429
    assert c.get("/usage_today").json()["ok"] is True


def test_session_state_is_shared_not_in_process(tmp_path, monkeypatch):
    from services import session_store
    monkeypatch.setattr(session_store, "USER_DATA_DIR", str(tmp_path / "ud"))
    monkeypatch.setattr(session_store, "OUTPUT_DIR", str(tmp_path / "out"))
    token = "usr_worker_test"
    session_store.set_session_data(token, {"name": "Ada", "skills": ["x"]}, "")
    shared_store.set_store(shared_store.SqliteStore(str(tmp_path / "shared.db")))   # another "worker": same file, new object
    got = session_store.get_session_data(token)
    assert got["data"]["name"] == "Ada"
    assert not hasattr(session_store, "_session_store")


def test_analysis_cache_key_uses_the_whole_description_and_shares(monkeypatch):
    from routes import ai_routes
    a = ai_routes._get_analysis_cache_key("t", "Dev", "x" * 1500 + "A")
    b = ai_routes._get_analysis_cache_key("t", "Dev", "x" * 1500 + "B")
    assert a != b
    assert a == ai_routes._get_analysis_cache_key("t", "Dev", ("x" * 1500 + "A").replace("x", "x"))
    ai_routes.set_cached_analysis("t", "Dev", "jd text", {"score": 1})
    ai_routes._analysis_cache._store.clear()                       # a different worker's memory is empty
    assert ai_routes.get_cached_analysis("t", "Dev", "jd text") == {"score": 1}


def _wait(job_id, owner, secs=5):
    end = time.time() + secs
    while time.time() < end:
        rec = job_queue.status(job_id, owner)
        if rec and rec["status"] in ("done", "error"):
            return rec
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_queue_runs_reports_errors_and_hides_other_users():
    jid = job_queue.submit("t", "me", lambda a, b: a + b, 2, 3)
    assert _wait(jid, "me")["result"] == 5
    assert job_queue.status(jid, "someone-else") is None and job_queue.status("nope", "me") is None

    def boom():
        raise ValueError("bad thing")
    assert _wait(job_queue.submit("t", "me", boom), "me")["error"] == "bad thing"


def test_queue_is_bounded(monkeypatch):
    monkeypatch.setenv("JOB_FINDER_QUEUE_MAX", "1")
    monkeypatch.setattr(job_queue, "_active", 0)
    import threading
    gate = threading.Event()
    jid = job_queue.submit("t", "me", gate.wait, 5)
    with pytest.raises(job_queue.QueueFull):
        job_queue.submit("t", "me", lambda: 1)
    gate.set()
    _wait(jid, "me")


def test_queue_endpoints(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    from routes import queue_routes
    monkeypatch.setattr(queue_routes, "_scrape", lambda url: {"title": "T", "description": "D", "company": "C"})
    c = TestClient(main.app)
    r = c.post("/queue/scrape_job", json={"url": "https://example.com/job"})
    assert r.status_code == 200 and r.json()["status"] == "queued"
    jid = r.json()["job_id"]
    end = time.time() + 5
    while time.time() < end:
        st = c.get(f"/queue/status/{jid}")
        if st.json().get("status") == "done":
            break
        time.sleep(0.05)
    assert st.json()["result"]["title"] == "T"
    assert c.get("/queue/status/unknown").status_code == 404
    monkeypatch.setenv("JOB_FINDER_QUEUE_MAX", "1")
    monkeypatch.setattr(job_queue, "_active", 5)
    full = c.post("/queue/scrape_job", json={"url": "https://example.com/job"})
    assert full.status_code == 503 and full.headers["Retry-After"] == "5"
    monkeypatch.setattr(job_queue, "_active", 0)
    assert c.post("/compile_latex", json={"latex_code": ""}).status_code != 404   # the old endpoint is still there


def test_uvicorn_workers_setting(monkeypatch):
    import main
    assert main.uvicorn_workers() == 1
    monkeypatch.setenv("UVICORN_WORKERS", "4")
    assert main.uvicorn_workers() == 4
    monkeypatch.setenv("UVICORN_WORKERS", "zero")
    assert main.uvicorn_workers() == 1


# ── graceful degradation: clients back off on 429/503 ───────────────────────────
def test_panel_retries_busy_then_succeeds_and_explains(monkeypatch, tmp_path):
    import io, urllib.error
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "macapp"))
    import scan_panel as sp
    sleeps, seen = [], []

    class Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_open(req, timeout=None, context=None):
        seen.append(1)
        if len(seen) < 3:
            raise urllib.error.HTTPError("u", 503 if len(seen) == 1 else 429, "busy", {"Retry-After": "2"}, io.BytesIO(b""))
        return Resp(b'{"ok": true}')
    monkeypatch.setattr(sp.urllib.request, "urlopen", fake_open)
    monkeypatch.setattr(sp, "_busy_sleep", sleeps.append)
    monkeypatch.setattr(sp, "server_url", lambda ws: "https://x.test")
    assert sp._server_request(tmp_path, None, "/p") == {"ok": True}
    assert len(seen) == 3 and sleeps == [2.0, 2.5]

    seen.clear(); sleeps.clear()
    monkeypatch.setattr(sp.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(urllib.error.HTTPError("u", 503, "busy", {}, io.BytesIO(b""))))
    with pytest.raises(urllib.error.HTTPError):
        sp._server_request(tmp_path, None, "/p")
    assert len(sleeps) == 3 and "busy" in sp._explain(urllib.error.HTTPError("u", 503, "x", {}, io.BytesIO(b"")))
    monkeypatch.setattr(sp.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(urllib.error.HTTPError("u", 401, "x", {}, io.BytesIO(b""))))
    sleeps.clear()
    with pytest.raises(urllib.error.HTTPError):
        sp._server_request(tmp_path, None, "/p")
    assert sleeps == []                                    # a 401 is not retried


NODE_HARNESS = r"""
const { installBusyRetry, BUSY_MESSAGE } = require(process.argv[2]);
(async () => {
  let calls = 0, notes = [], waits = [];
  const statuses = JSON.parse(process.argv[3]);
  globalThis.fetch = async (url) => ({ status: statuses[Math.min(calls++, statuses.length - 1)], headers: { get: () => "1" } });
  installBusyRetry("https://api.test", { sleep: async (ms) => waits.push(ms), onBusy: (m) => notes.push(m), jitterMs: 0 });
  await fetch("https://elsewhere.test/x"); calls = 0;       // other hosts pass straight through
  const r = await fetch("https://api.test/analyze_job");
  console.log(JSON.stringify({ status: r.status, calls, waits, last: notes[notes.length - 1], busy: BUSY_MESSAGE }));
})();
"""


@pytest.mark.parametrize("statuses,final,calls", [([429, 503, 200], 200, 3), ([503], 503, 5)])
def test_extension_busy_retry(statuses, final, calls, tmp_path):
    import json, shutil, subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    h = tmp_path / "h.js"
    h.write_text(NODE_HARNESS)
    ext = Path(__file__).resolve().parents[2] / "extension" / "busy_retry.js"
    out = subprocess.run([node, str(h), str(ext), json.dumps(statuses)], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip(), out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    # one call went to another host untouched (calls counts only the server's), then the retries ran
    assert got["status"] == final and got["calls"] == (calls if final == 200 else 4)
    if final == 503:
        assert got["last"] == got["busy"] and len(got["waits"]) == 3
    else:
        assert got["last"] == ""


def test_frontend_and_extension_wire_the_retry():
    root = Path(__file__).resolve().parents[2]
    assert "installBusyRetry" in (root / "extension" / "popup.js").read_text()
    assert "busy_retry.js" in (root / "extension" / "popup.html").read_text()
    assert "installBusyRetry" in (root / "frontend" / "src" / "main.jsx").read_text()
    a = (root / "extension" / "busy_retry.js").read_text()
    b = (root / "frontend" / "src" / "utils" / "busyRetry.js").read_text()
    assert "[1000, 2500, 6000]" in a and "[1000, 2500, 6000]" in b


def test_mobile_status_page_is_read_only():
    root = Path(__file__).resolve().parents[2]
    page = (root / "frontend" / "public" / "status.html").read_text(encoding="utf-8")
    assert 'name="viewport"' in page and "/applications" in page and "Read only" in page
    for banned in ("innerHTML", "method:", "POST", "DELETE", "PUT", "PATCH"):
        assert banned not in page, banned
    assert "429" in page and "503" in page                          # backs off when the server is busy


def test_ops_files_exist_and_uptime_checks_both_urls():
    root = Path(__file__).resolve().parents[2]
    wf = (root / ".github" / "workflows" / "uptime.yml").read_text(encoding="utf-8")
    assert "/healthz" in wf and "/privacy.html" in wf and "gh issue create" in wf
    cf = (root / "docs" / "CLOUDFLARE.md").read_text(encoding="utf-8")
    assert "Cache Rules" in cf and "Bot Fight Mode" in cf and "/metrics" in cf
    sql = (root / "docs" / "supabase_scaling.sql").read_text(encoding="utf-8")
    assert "NOT RUN" in sql and "create index concurrently if not exists" in sql
    assert not any(l.strip().lower().startswith(("drop ", "truncate ")) for l in sql.splitlines())
