import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import key_health as kh  # noqa: E402


class ChatGoogle:
    def __init__(self, key, model="gemini-3.5-flash-lite"):
        self.api_key, self.model = key, model


class ChatAnthropic:
    def __init__(self, key, model="claude-x"):
        self.api_key, self.model = key, model


class Boom(Exception):
    def __init__(self, msg, status_code=None):
        super().__init__(msg)
        self.status_code = status_code


def test_classify_error():
    assert kh.classify_error(Boom("x", 401)) == "auth"
    assert kh.classify_error(Exception("Error code: 401 - UNAUTHENTICATED service account is deleted or disabled")) == "auth"
    assert kh.classify_error(Exception("403 PERMISSION_DENIED")) == "auth"
    assert kh.classify_error(Exception("503 UNAVAILABLE model overloaded")) == "server"
    assert kh.classify_error(Exception("429 RESOURCE_EXHAUSTED")) is None
    assert kh.classify_error(Exception("took 4010 ms")) is None


def test_auth_error_drops_the_key_for_the_rest_of_the_run(capsys):
    b = kh.KeyBreaker()
    dead, ok, other_model = ChatGoogle("k1"), ChatGoogle("k2"), ChatGoogle("k1", "gemini-3.5-flash")
    b.record_error(dead, Exception("401 UNAUTHENTICATED"))
    assert b.is_dead(dead) and b.is_dead(other_model) and not b.is_dead(ok)
    assert b.healthy([dead, ok, other_model]) == [ok]
    assert b.dead_providers() == ["gemini"]
    out = capsys.readouterr().out
    assert "Gemini API key is dead" in out and "k1" not in out
    assert "Gemini" in b.warning() and "k1" not in b.warning()


def test_repeated_5xx_cools_the_model_down_then_recovers():
    now = [0.0]
    b = kh.KeyBreaker(cooldown=60, threshold=2, clock=lambda: now[0])
    llm = ChatGoogle("k1")
    b.record_error(llm, Exception("503 UNAVAILABLE"))
    assert not b.is_skipped(llm)
    b.record_error(llm, Exception("503 UNAVAILABLE"))
    assert b.is_skipped(llm) and not b.is_dead(llm) and b.dead_providers() == []
    assert not b.is_skipped(ChatGoogle("k1", "other-model"))
    now[0] = 61
    assert not b.is_skipped(llm)


def test_success_resets_the_5xx_count():
    b = kh.KeyBreaker(threshold=2)
    llm = ChatGoogle("k1")
    b.record_error(llm, Exception("503"))
    b.record_success(llm)
    b.record_error(llm, Exception("503"))
    assert not b.is_skipped(llm)


def test_preflight_marks_only_rejected_keys_and_checks_each_key_once(monkeypatch):
    monkeypatch.delenv("JOB_FINDER_SKIP_KEY_CHECK", raising=False)
    calls = []

    def probe(provider, key, timeout):
        calls.append((provider, key))
        return {"bad": False, "net": None}.get(key, True)

    llms = [ChatGoogle("bad"), ChatGoogle("bad", "m2"), ChatGoogle("good"), ChatAnthropic("net")]
    b = kh.KeyBreaker()
    summary = kh.preflight(llms, b, probe=probe)
    assert sorted(calls) == [("anthropic", "net"), ("gemini", "bad"), ("gemini", "good")]
    assert b.is_dead(llms[0]) and b.is_dead(llms[1]) and not b.is_dead(llms[2]) and not b.is_dead(llms[3])
    assert summary == {"gemini": "dead", "anthropic": "unknown"}


def test_preflight_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("JOB_FINDER_SKIP_KEY_CHECK", "1")
    assert kh.preflight([ChatGoogle("k")], kh.KeyBreaker(), probe=lambda *a: 1 / 0) == {}


def test_all_healthy_changes_nothing(monkeypatch):
    monkeypatch.delenv("JOB_FINDER_SKIP_KEY_CHECK", raising=False)
    pool = [ChatGoogle("a"), ChatGoogle("b"), ChatAnthropic("c")]
    b = kh.KeyBreaker()
    kh.preflight(pool, b, probe=lambda *a: True)
    assert b.healthy(pool) == pool and b.dead_providers() == [] and b.warning() == ""


def test_agent_cascade_skips_dead_key_and_uses_healthy_fallback():
    import pytest
    from services import browser_use_agent as bua
    if bua.MultiFallbackAgent is None:
        pytest.skip("browser-use not installed")

    class Stub(bua.MultiFallbackAgent):
        # Class attribute, not self.logger: newer browser-use exposes `logger` as a read-only property.
        logger = type("L", (), {"warning": lambda *a, **k: None})()

        def __init__(self, llm, pool, breaker):          # skip the real Agent constructor
            self.llm, self._breaker = llm, breaker
            self._fallback_pool = breaker.healthy(pool)
            self._fallback_llm = self._fallback_pool.pop(0) if self._fallback_pool else None
            self._using_fallback_llm = False

    primary, dead_fb, good_fb = ChatGoogle("p"), ChatGoogle("dead"), ChatAnthropic("good")
    b = kh.KeyBreaker()
    b.mark_dead("gemini", dead_fb)
    agent = Stub(primary, [dead_fb, good_fb], b)
    assert agent._fallback_llm is good_fb and agent._fallback_pool == []
    agent._using_fallback_llm = True
    agent.llm = good_fb
    assert agent._try_switch_to_fallback_llm(Exception("401")) is False      # nothing healthy left to cascade to
