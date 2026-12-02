"""Extension sign-in: email code, Google through a tab and polling, sign out, and keeping the sync code working.
The logic in extension/ext_auth.js runs in Node with fake fetch and storage; the popup wiring is checked statically."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXT = ROOT / "extension"
NODE = shutil.which("node")

HARNESS = r"""
const { webcrypto } = require("crypto");
const A = require(process.argv[2]);
const scenario = JSON.parse(process.argv[3]);
const mem = Object.assign({}, scenario.storage || {});
const calls = [], tabs = [];
const queue = (scenario.responses || []).slice();
const res = (r) => ({ ok: r.status >= 200 && r.status < 300, status: r.status,
  headers: { get: (k) => (r.headers || {})[k] || null }, json: async () => { if (r.body === undefined) throw new Error("x"); return r.body; } });
const deps = {
  fetch: async (url, init) => { calls.push({ url, body: init.body ? JSON.parse(init.body) : null, auth: (init.headers || {}).Authorization || null, noBusyRetry: !!init.noBusyRetry });
    const r = queue.length > 1 ? queue.shift() : queue[0]; if (r.throw) throw new Error("net"); return res(r); },
  apiBase: () => "https://api.test/",
  storage: { get: (k, cb) => cb(Object.fromEntries(k.map((x) => [x, mem[x]]).filter((p) => p[1] !== undefined))), set: (o, cb) => { Object.assign(mem, o); cb(); } },
  tabsCreate: (o) => tabs.push(o.url), crypto: webcrypto, btoa: (s) => Buffer.from(s, "binary").toString("base64"),
  sleep: () => new Promise((r) => setTimeout(r, 1)), pollMs: 1, pollLimitMs: scenario.limit || 60000,
};
const a = A.create(deps);
(async () => {
  const out = await eval("(async()=>{" + scenario.run + "})()");
  console.log(JSON.stringify({ out, mem, calls, tabs }));
})();
"""


def run(scenario, tmp_path):
    if not NODE:
        pytest.skip("node is not installed")
    h = tmp_path / "h.js"
    h.write_text(HARNESS)
    p = subprocess.run([NODE, str(h), str(EXT / "ext_auth.js"), json.dumps(scenario)], capture_output=True, text=True, timeout=30)
    assert p.stdout.strip(), p.stderr
    return json.loads(p.stdout.strip().splitlines()[-1])


def test_normalize_keeps_session_token_case_and_uppercases_sync_codes(tmp_path):
    r = run({"responses": [{"status": 200}], "run": 'return [A.normalizeCredential(" gaby48 "), A.normalizeCredential("11111111-aaaa-bbbb-cccc-555555555555"), A.normalizeCredential("")]'}, tmp_path)
    assert r["out"] == ["GABY48", "11111111-aaaa-bbbb-cccc-555555555555", ""]


def test_request_code_validates_and_posts_lowercase_email(tmp_path):
    r = run({"responses": [{"status": 200, "body": {}}], "run": 'return [await a.requestCode("nope"), await a.requestCode("  Me@Example.com ")]'}, tmp_path)
    assert r["out"][0]["ok"] is False and "valid email" in r["out"][0]["message"]
    assert r["out"][1]["ok"] is True
    assert len(r["calls"]) == 1 and r["calls"][0]["url"] == "https://api.test/auth/request-otp"
    assert r["calls"][0]["body"] == {"email": "me@example.com"} and r["calls"][0]["noBusyRetry"] is True


def test_verify_code_stores_token_and_remembers_the_sync_code(tmp_path):
    ok = {"status": 200, "body": {"token": "11111111-aaaa-bbbb-cccc-555555555555", "user": {"email": "me@example.com"}}}
    r = run({"storage": {"userToken": "gaby48"}, "responses": [ok], "run": 'return await a.verifyCode("me@example.com", "123456")'}, tmp_path)
    assert r["out"] == {"ok": True, "email": "me@example.com"}
    assert r["mem"]["userToken"] == "11111111-aaaa-bbbb-cccc-555555555555"
    assert (r["mem"]["authMode"], r["mem"]["authEmail"], r["mem"]["syncCodeSaved"]) == ("session", "me@example.com", "GABY48")
    assert "11111111" not in json.dumps(r["out"])                            # the token is never handed to the UI


@pytest.mark.parametrize("response,expect", [
    ({"status": 400, "body": {"detail": "Invalid verification code. Please check and try again."}}, "Invalid verification code"),
    ({"status": 400}, "not right"),
    ({"status": 429, "headers": {"Retry-After": "30"}, "body": {}}, "30 seconds"),
    ({"status": 429, "headers": {"Retry-After": "300"}}, "5 minutes"),
    ({"status": 429}, "Wait a minute"),
    ({"status": 503}, "busy"),
    ({"status": 502}, "busy"),
    ({"throw": True}, "Cannot reach"),
    ({"status": 200, "body": {}}, "unexpected"),
])
def test_verify_failures_have_clear_messages_and_store_nothing(response, expect, tmp_path):
    r = run({"storage": {"userToken": "GABY48"}, "responses": [response], "run": 'return await a.verifyCode("me@example.com", "123456")'}, tmp_path)
    assert r["out"]["ok"] is False and expect in r["out"]["message"]
    assert r["mem"] == {"userToken": "GABY48"}


def test_verify_rejects_a_code_that_is_not_six_digits_without_calling_the_server(tmp_path):
    r = run({"responses": [{"status": 200}], "run": 'return await a.verifyCode("me@example.com", "12ab")'}, tmp_path)
    assert r["out"]["ok"] is False and r["calls"] == []


def test_request_code_rate_limit_and_busy(tmp_path):
    r = run({"responses": [{"status": 429, "headers": {"Retry-After": "45"}}], "run": 'return await a.requestCode("me@example.com")'}, tmp_path)
    assert "45 seconds" in r["out"]["message"] and r["out"]["status"] == 429
    r = run({"responses": [{"status": 503}], "run": 'return await a.requestCode("me@example.com")'}, tmp_path)
    assert "busy" in r["out"]["message"]


GOOGLE_BEGIN = {"status": 200, "body": {"login_url": "https://api.test/auth/url?redirect_to=x", "login_id": "abc"}}


def test_google_opens_a_tab_and_polls_until_the_token_arrives(tmp_path):
    poll_ok = {"status": 200, "body": {"status": "ok", "token": "22222222-aaaa-bbbb-cccc-555555555555", "email": "g@example.com"}}
    r = run({"storage": {"userToken": "gaby48"}, "responses": [GOOGLE_BEGIN, {"status": 200, "body": {"status": "pending"}}, {"status": 429}, poll_ok],
             "run": 'return await a.signInWithGoogle()'}, tmp_path)
    assert r["out"] == {"ok": True, "email": "g@example.com"}
    assert r["tabs"] == ["https://api.test/auth/url?redirect_to=x"]
    begin, first_poll = r["calls"][0], r["calls"][1]
    assert begin["url"].endswith("/auth/app/begin") and "port" not in begin["body"]
    assert len(begin["body"]["challenge"]) == 43 and len(begin["body"]["state"]) >= 16
    assert first_poll["url"].endswith("/auth/app/poll") and first_poll["body"]["login_id"] == "abc"
    assert len(first_poll["body"]["verifier"]) == 43 and first_poll["body"]["verifier"] != begin["body"]["challenge"]
    assert r["mem"]["userToken"] == "22222222-aaaa-bbbb-cccc-555555555555" and r["mem"]["authMode"] == "session"
    assert r["mem"]["syncCodeSaved"] == "GABY48"


def test_google_challenge_is_the_sha256_of_the_verifier(tmp_path):
    poll_ok = {"status": 200, "body": {"status": "ok", "token": "t-1", "email": ""}}
    r = run({"responses": [GOOGLE_BEGIN, poll_ok], "run": 'return await a.signInWithGoogle()'}, tmp_path)
    import base64, hashlib
    verifier = r["calls"][1]["body"]["verifier"]
    want = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert r["calls"][0]["body"]["challenge"] == want


@pytest.mark.parametrize("begin,expect", [
    ({"status": 429, "headers": {"Retry-After": "20"}}, "20 seconds"),
    ({"status": 503}, "busy"),
    ({"status": 200, "body": {"login_url": "u"}}, "unexpected"),
])
def test_google_begin_failures(begin, expect, tmp_path):
    r = run({"responses": [begin], "run": 'return await a.signInWithGoogle()'}, tmp_path)
    assert r["out"]["ok"] is False and expect in r["out"]["message"] and r["tabs"] == [] and r["mem"] == {}


def test_google_expired_refused_or_timed_out(tmp_path):
    r = run({"responses": [GOOGLE_BEGIN, {"status": 401, "body": {}}], "run": 'return await a.signInWithGoogle()'}, tmp_path)
    assert r["out"]["ok"] is False and "expired" in r["out"]["message"] and r["mem"] == {}
    r = run({"responses": [GOOGLE_BEGIN, {"status": 200, "body": {"status": "pending"}}], "limit": 40,
             "run": 'return await a.signInWithGoogle()'}, tmp_path)
    assert "timed out" in r["out"]["message"]
    r = run({"responses": [GOOGLE_BEGIN, {"throw": True}], "run": 'return await a.signInWithGoogle()'}, tmp_path)
    assert "Cannot reach" in r["out"]["message"]


def test_google_can_be_cancelled(tmp_path):
    r = run({"responses": [GOOGLE_BEGIN, {"status": 200, "body": {"status": "pending"}}],
             "run": 'const p = a.signInWithGoogle(); await new Promise(r => setTimeout(r, 5)); a.cancelGoogle(); return await p'}, tmp_path)
    assert r["out"]["ok"] is False and r["out"]["cancelled"] is True and r["mem"] == {}


def test_sign_out_revokes_and_restores_the_sync_code(tmp_path):
    st = {"userToken": "tok-session", "authMode": "session", "authEmail": "me@example.com", "syncCodeSaved": "GABY48"}
    r = run({"storage": st, "responses": [{"status": 200, "body": {}}], "run": 'return await a.signOut()'}, tmp_path)
    assert r["out"] == {"ok": True, "restoredSyncCode": True}
    assert r["calls"][0]["url"].endswith("/auth/app/revoke") and r["calls"][0]["auth"] == "Bearer tok-session"
    assert (r["mem"]["userToken"], r["mem"]["authMode"], r["mem"]["authEmail"]) == ("GABY48", "sync", "")


def test_sign_out_without_a_saved_sync_code_clears_and_survives_a_dead_server(tmp_path):
    st = {"userToken": "tok-session", "authMode": "session", "authEmail": "me@example.com"}
    r = run({"storage": st, "responses": [{"throw": True}], "run": 'return await a.signOut()'}, tmp_path)
    assert r["out"] == {"ok": True, "restoredSyncCode": False}
    assert r["mem"]["userToken"] == "" and r["mem"]["authMode"] == ""


def test_sign_out_in_sync_mode_never_calls_the_server_or_loses_the_code(tmp_path):
    r = run({"storage": {"userToken": "GABY48", "authMode": "sync"}, "responses": [{"status": 200}], "run": 'return await a.signOut()'}, tmp_path)
    assert r["calls"] == []


def test_pasting_a_sync_code_switches_back_from_a_session(tmp_path):
    st = {"userToken": "tok-session", "authMode": "session", "authEmail": "me@example.com"}
    r = run({"storage": st, "responses": [{"status": 200}], "run": 'return await a.useSyncCode(" abc123 ")'}, tmp_path)
    assert r["out"] == "ABC123" and (r["mem"]["userToken"], r["mem"]["authMode"], r["mem"]["authEmail"]) == ("ABC123", "sync", "")


# ── popup wiring and rules ───────────────────────────────────────────────────────
def test_popup_html_has_the_sign_in_controls_and_loads_the_script_first():
    html = (EXT / "popup.html").read_text(encoding="utf-8")
    for el in ("signin-email", "btn-signin-send", "signin-code", "btn-signin-verify", "btn-signin-google", "btn-signout", "signin-as", "signin-msg"):
        assert f'id="{el}"' in html
    assert html.index("ext_auth.js") < html.index("popup.js")
    assert 'id="user-token"' not in html                                   # the sync key box was removed on purpose


def test_popup_uses_one_credential_and_never_uppercases_a_session_token():
    js = (EXT / "popup.js").read_text(encoding="utf-8")
    assert ".trim().toUpperCase()" not in js.split("function getAuthToken")[1][:400]
    assert "ExtAuth.normalizeCredential(items.userToken)" in js
    assert "ExtAuth.normalizeCredential" in js and "signInWithGoogle" in js and "auth.signOut" in js
    assert "authMode" in js
    assert "console." not in js.split("Sign in: email code and Google")[1].split("function getBaseUrl")[0]   # nothing logs a token


def test_website_and_background_sync_key_relays_mark_sync_mode():
    for name in ("background.js", "content.js"):
        assert 'authMode: "sync"' in (EXT / name).read_text(encoding="utf-8")


def test_busy_retry_can_be_skipped_for_sign_in_calls():
    assert "noBusyRetry" in (EXT / "busy_retry.js").read_text(encoding="utf-8")
    assert "noBusyRetry" in (EXT / "ext_auth.js").read_text(encoding="utf-8")


def test_no_new_permissions_and_version_bumped():
    m = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
    assert m["permissions"] == ["activeTab", "storage", "unlimitedStorage", "alarms", "scripting", "sidePanel"]
    assert "identity" not in m["permissions"] and "<all_urls>" not in json.dumps(m["host_permissions"])
    assert m["version"] == "3.8.1"


def test_extension_never_logs_the_token():
    src = (EXT / "ext_auth.js").read_text(encoding="utf-8")
    assert "console." not in src
