"""
API key health for an apply run.

A dead key (revoked, deleted service account) makes every LLM call fail with 401/403, and the fallback chain
used to keep retrying it on every step until the run timeout. Two pieces fix that:

* `preflight` makes one tiny request per configured provider key at the start of a run.
* `KeyBreaker` is a per-run circuit breaker. A key that answered 401/403 is dropped for the rest of the run; a
  model that keeps answering 5xx is skipped for a cool-down.

Only provider names are ever logged or returned, never key values.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Iterable, List, Optional, Tuple

AUTH_STATUSES = (401, 403)
SERVER_STATUSES = (500, 502, 503, 504)
SERVER_ERRORS_BEFORE_COOLDOWN = 2
COOLDOWN_SECONDS = 60.0

_AUTH_WORDS = ("unauthenticated", "permission_denied", "invalid api key", "invalid x-api-key", "incorrect api key",
               "authentication_error", "service account is deleted or disabled", "api key not valid", "api_key_invalid")
_STATUS_RE = re.compile(r"(?<![\d.])(401|403|500|502|503|504)(?![\d.])")

PROVIDER_LABEL = {"gemini": "Gemini", "anthropic": "Anthropic", "openai": "OpenAI"}


def classify_error(error: Any) -> Optional[str]:
    """'auth' for a 401/403 style failure, 'server' for a 5xx, else None (429 and the rest are not breaker material)."""
    code = None
    for attr in ("status_code", "code", "status"):
        value = getattr(error, attr, None)
        if isinstance(value, int):
            code = value
            break
    text = str(error)
    if code is None:
        match = _STATUS_RE.search(text)
        code = int(match.group(1)) if match else None
    if code in AUTH_STATUSES:
        return "auth"
    if code in SERVER_STATUSES:
        return "server"
    lowered = text.lower()
    if any(word in lowered for word in _AUTH_WORDS):
        return "auth"
    if "unavailable" in lowered and "503" in lowered:
        return "server"
    return None


def provider_of(llm: Any) -> str:
    name = type(llm).__name__.lower()
    if "anthropic" in name:
        return "anthropic"
    if "openai" in name:
        return "openai"
    return "gemini"


def _key_id(provider: str, llm: Any) -> Tuple[str, str]:
    key = str(getattr(llm, "api_key", "") or "")
    return provider, hashlib.sha256(key.encode()).hexdigest()[:12] if key else ""


class KeyBreaker:
    """Per-run circuit breaker. Create one per apply run; it holds no state beyond that run."""

    def __init__(self, cooldown: float = COOLDOWN_SECONDS, threshold: int = SERVER_ERRORS_BEFORE_COOLDOWN, clock=time.monotonic):
        self.cooldown = cooldown
        self.threshold = threshold
        self._clock = clock
        self._dead: Dict[Tuple[str, str], str] = {}       # (provider, key hash) -> reason
        self._server_hits: Dict[Tuple[str, str], int] = {}
        self._cooling: Dict[Tuple[str, str], float] = {}  # (provider, model) -> resume time
        self._announced: set = set()

    # ── recording ───────────────────────────────────────────────────────────────
    def mark_dead(self, provider: str, llm: Any = None, reason: str = "rejected the key") -> None:
        ident = _key_id(provider, llm) if llm is not None else (provider, "*")
        self._dead[ident] = reason
        if provider not in self._announced:
            self._announced.add(provider)
            print(f"[browser-use] {PROVIDER_LABEL.get(provider, provider)} API key is dead ({reason}). "
                  f"Dropping it from the fallback chain for the rest of this run.")

    def record_error(self, llm: Any, error: Any) -> Optional[str]:
        """Feeds one LLM failure to the breaker. Returns what it was classified as."""
        kind = classify_error(error)
        if llm is None or kind is None:
            return kind
        provider = provider_of(llm)
        if kind == "auth":
            self.mark_dead(provider, llm, "401/403 from the provider")
        else:
            ident = (provider, str(getattr(llm, "model", "")))
            self._server_hits[ident] = self._server_hits.get(ident, 0) + 1
            if self._server_hits[ident] >= self.threshold:
                self._cooling[ident] = self._clock() + self.cooldown
                self._server_hits[ident] = 0
                print(f"[browser-use] {PROVIDER_LABEL.get(provider, provider)} model {ident[1] or '?'} keeps failing with 5xx. "
                      f"Skipping it for {int(self.cooldown)}s.")
        return kind

    def record_success(self, llm: Any) -> None:
        self._server_hits.pop((provider_of(llm), str(getattr(llm, "model", ""))), None)

    # ── queries ─────────────────────────────────────────────────────────────────
    def is_dead(self, llm: Any) -> bool:
        provider = provider_of(llm)
        return (provider, "*") in self._dead or _key_id(provider, llm) in self._dead

    def is_skipped(self, llm: Any) -> bool:
        """True when the llm's key is dead or its model is cooling down after repeated 5xx."""
        if self.is_dead(llm):
            return True
        until = self._cooling.get((provider_of(llm), str(getattr(llm, "model", ""))))
        return until is not None and self._clock() < until

    def healthy(self, llms: Iterable[Any]) -> List[Any]:
        return [llm for llm in llms if not self.is_skipped(llm)]

    def dead_providers(self) -> List[str]:
        return sorted({p for p, _ in self._dead})

    def warning(self) -> str:
        names = [PROVIDER_LABEL.get(p, p) for p in self.dead_providers()]
        if not names:
            return ""
        return f"Dead API key: {', '.join(names)}. It was dropped for this run; replace it in Settings."


# ── one-time check at the start of a run ──────────────────────────────────────────
def _probe(provider: str, key: str, timeout: float) -> Optional[bool]:
    """True: key accepted. False: key rejected (401/403). None: could not tell (network, 5xx, 429)."""
    if provider == "gemini":
        req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", headers={"x-goog-api-key": key})
    elif provider == "anthropic":
        req = urllib.request.Request("https://api.anthropic.com/v1/models?limit=1", headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    elif provider == "openai":
        req = urllib.request.Request("https://api.openai.com/v1/models", headers={"Authorization": f"Bearer {key}"})
    else:
        return None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:      # nosec: fixed https URLs
            return True if 200 <= resp.status < 300 else None
    except urllib.error.HTTPError as e:
        return False if e.code in AUTH_STATUSES else None
    except Exception:
        return None


def check_enabled() -> bool:
    return os.environ.get("JOB_FINDER_SKIP_KEY_CHECK", "").strip().lower() not in ("1", "true", "yes")


def preflight(llms: Iterable[Any], breaker: KeyBreaker, timeout: float = 4.0, probe=_probe) -> Dict[str, str]:
    """
    Checks each distinct (provider, key) among `llms` once, in parallel, and marks rejected ones dead on `breaker`.
    Returns {provider: 'ok'|'dead'|'unknown'} (a provider is 'dead' if any of its keys is). Never raises.
    """
    llms = list(llms)
    if not check_enabled():
        return {}
    seen: Dict[Tuple[str, str], str] = {}
    for llm in llms:
        key = str(getattr(llm, "api_key", "") or "")
        if key:
            seen.setdefault((provider_of(llm), key), "")
    if not seen:
        return {}
    try:
        with ThreadPoolExecutor(max_workers=min(8, len(seen))) as pool:
            results = list(pool.map(lambda pk: probe(pk[0], pk[1], timeout), seen))
    except Exception:
        return {}
    summary: Dict[str, str] = {}
    by_key = dict(zip(seen, results))
    for llm in llms:
        provider = provider_of(llm)
        key = str(getattr(llm, "api_key", "") or "")
        verdict = by_key.get((provider, key))
        if verdict is False:
            breaker.mark_dead(provider, llm, "rejected by a startup check")
            summary[provider] = "dead"
        else:
            summary.setdefault(provider, "ok" if verdict else "unknown")
    return summary
