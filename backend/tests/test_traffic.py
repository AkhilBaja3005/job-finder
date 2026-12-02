import time

from services import traffic


def test_classify():
    assert traffic.classify("GET", "/healthz") is None
    assert traffic.classify("GET", "/assets/app.js") is None
    assert traffic.classify("GET", "/privacy.html") is None
    assert traffic.classify("POST", "/analyze_job") == "heavy"
    assert traffic.classify("POST", "/user/settings") == "general"
    assert traffic.classify("OPTIONS", "/analyze_job") is None


def test_limiter_blocks_then_recovers(monkeypatch):
    monkeypatch.setenv("JOB_FINDER_RATE_HEAVY", "3")
    lim = traffic.RateLimiter(window=60)
    assert [lim.check("1.1.1.1", "heavy", now=t)[0] for t in (0, 1, 2)] == [True] * 3
    ok, retry = lim.check("1.1.1.1", "heavy", now=3)
    assert not ok and 1 <= retry <= 61
    assert lim.check("2.2.2.2", "heavy", now=3)[0]  # another client is unaffected
    assert lim.check("1.1.1.1", "heavy", now=61)[0]  # window passed


def test_metrics_snapshot():
    m = traffic.Metrics()
    m.begin(); m.end(200, 0.01); m.begin(); m.end(429, 0.0)
    snap = m.snapshot()
    assert snap["requests"] == 2 and snap["rate_limited"] == 1 and snap["in_flight"] == 0
    assert snap["by_status"] == {"2xx": 1, "4xx": 1}


def test_http_429_and_metrics(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("JOB_FINDER_RATE_HEAVY", "2")
    traffic.limiter._hits.clear()
    c = TestClient(main.app)
    codes = [c.post("/analyze_job", json={}).status_code for _ in range(4)]
    assert codes.count(429) >= 2 and codes[0] != 429
    r = c.post("/analyze_job", json={})
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    m = c.get("/metrics").json()
    assert m["rate_limited"] >= 3 and m["rate_limit_on"] is True
    assert c.get("/healthz").status_code == 200
