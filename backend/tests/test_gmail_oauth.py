"""Google sign-in for reply detection: every Google endpoint is mocked. NOT run against real Google (needs the owner's OAuth client)."""
import base64
import importlib
import json
import stat
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

MACAPP = Path(__file__).resolve().parents[2] / "macapp"
sys.path.insert(0, str(MACAPP))
sys.path.insert(0, str(MACAPP.parent / "backend"))
g = importlib.import_module("gmail_oauth")
panel = importlib.import_module("scan_panel")


@pytest.fixture(autouse=True)
def _no_env_client(monkeypatch):
    monkeypatch.delenv(g.ID_VAR, raising=False)
    monkeypatch.delenv(g.SECRET_VAR, raising=False)


def b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def test_client_from_env_dotenv_and_google_json(tmp_path, monkeypatch):
    assert g.client_config(tmp_path) is None
    assert g.client_config(tmp_path, {g.ID_VAR: "a"}) is None                      # a secret is needed too
    assert g.client_config(tmp_path, {g.ID_VAR: "a", g.SECRET_VAR: "b"}) == {"id": "a", "secret": "b"}
    (tmp_path / g.CLIENT_FILE).write_text(json.dumps({"installed": {"client_id": "x", "client_secret": "y"}}))
    assert g.client_config(tmp_path) == {"id": "x", "secret": "y"}
    monkeypatch.setenv(g.ID_VAR, "e"); monkeypatch.setenv(g.SECRET_VAR, "f")
    assert g.client_config(tmp_path) == {"id": "e", "secret": "f"}


def test_no_client_is_explained_and_nothing_opens(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "_open_browser", lambda url: pytest.fail("browser must not open"))
    res = g.sign_in(tmp_path)
    assert res["ok"] is False and res["needs_setup"] and "GMAIL_OAUTH_SETUP.md" in res["error"]
    assert not (tmp_path / g.TOKEN_FILE).exists()


def _fake_google(monkeypatch, posts, deny=False, state_override=None):
    """Replaces the browser with a request to the loopback redirect, and the token endpoint with a recorder."""
    seen = {}

    def open_browser(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        seen.update({k: v[0] for k, v in q.items()})
        redirect = q["redirect_uri"][0]
        params = {"state": state_override or q["state"][0], **({"error": "access_denied"} if deny else {"code": "the-code"})}
        threading.Thread(target=lambda: urllib.request.urlopen(redirect + "/?" + urllib.parse.urlencode(params), timeout=10).read()).start()
        return True

    def post(url, data):
        posts.append((url, data))
        return {"access_token": "AT1", "refresh_token": "RT1", "expires_in": 3600, "scope": g.SCOPE}

    monkeypatch.setattr(g, "_open_browser", open_browser)
    monkeypatch.setattr(g, "_post_form", post)
    monkeypatch.setattr(g, "_get_json", lambda url, tok: {"emailAddress": "me@gmail.com"})
    return seen


def test_sign_in_uses_pkce_readonly_scope_loopback_and_stores_token_privately(tmp_path, monkeypatch):
    posts = []
    seen = _fake_google(monkeypatch, posts)
    res = g.sign_in(tmp_path, {g.ID_VAR: "cid", g.SECRET_VAR: "sec"}, timeout=10)
    assert res == {"ok": True, "email": "me@gmail.com"}
    assert seen["scope"] == "https://www.googleapis.com/auth/gmail.readonly"
    assert seen["redirect_uri"].startswith("http://127.0.0.1:") and seen["code_challenge_method"] == "S256"
    url, data = posts[0]
    assert url == g.TOKEN_URL and data["code"] == "the-code" and data["client_secret"] == "sec"
    digest = base64.urlsafe_b64encode(__import__("hashlib").sha256(data["code_verifier"].encode()).digest()).rstrip(b"=").decode()
    assert digest == seen["code_challenge"]                                         # the verifier matches the challenge
    path = tmp_path / g.TOKEN_FILE
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert g.status(tmp_path, {g.ID_VAR: "cid", g.SECRET_VAR: "sec"}) == {"available": True, "signed_in": True, "email": "me@gmail.com"}
    assert "RT1" not in json.dumps(g.status(tmp_path))                              # the status for the panel never holds a token


def test_denied_or_forged_redirect_stores_nothing(tmp_path, monkeypatch):
    cfg = {g.ID_VAR: "c", g.SECRET_VAR: "s"}
    _fake_google(monkeypatch, [], deny=True)
    assert "cancelled" in g.sign_in(tmp_path, cfg, timeout=10)["error"]
    _fake_google(monkeypatch, [], state_override="wrong")
    assert g.sign_in(tmp_path, cfg, timeout=10)["ok"] is False
    assert not (tmp_path / g.TOKEN_FILE).exists()


def test_sign_in_without_refresh_token_fails(tmp_path, monkeypatch):
    _fake_google(monkeypatch, [])
    monkeypatch.setattr(g, "_post_form", lambda url, data: {"error": "invalid_request"})
    res = g.sign_in(tmp_path, {g.ID_VAR: "c", g.SECRET_VAR: "s"}, timeout=10)
    assert res["ok"] is False and not (tmp_path / g.TOKEN_FILE).exists()


def test_access_token_is_reused_then_refreshed_and_sign_out_deletes(tmp_path, monkeypatch):
    cfg = {g.ID_VAR: "c", g.SECRET_VAR: "s"}
    g._write_token(tmp_path, {"refresh_token": "RT", "access_token": "old", "expires_at": time.time() + 600, "email": "a@b.c"})
    monkeypatch.setattr(g, "_post_form", lambda *a: pytest.fail("no refresh needed"))
    assert g.access_token(tmp_path, cfg) == "old"
    g._write_token(tmp_path, {"refresh_token": "RT", "access_token": "old", "expires_at": 1, "email": "a@b.c"})
    posts = []
    monkeypatch.setattr(g, "_post_form", lambda url, d: posts.append(d) or {"access_token": "new", "expires_in": 3600})
    assert g.access_token(tmp_path, cfg) == "new"
    assert posts[0]["grant_type"] == "refresh_token" and posts[0]["refresh_token"] == "RT"
    saved = g.read_token(tmp_path)
    assert saved["access_token"] == "new" and saved["refresh_token"] == "RT" and stat.S_IMODE((tmp_path / g.TOKEN_FILE).stat().st_mode) == 0o600
    assert g.sign_out(tmp_path) == {"ok": True} and not (tmp_path / g.TOKEN_FILE).exists()
    assert g.sign_out(tmp_path) == {"ok": True}                                     # twice is fine


def test_revoked_grant_removes_token_and_asks_to_sign_in_again(tmp_path, monkeypatch):
    g._write_token(tmp_path, {"refresh_token": "RT", "access_token": "x", "expires_at": 1})
    monkeypatch.setattr(g, "_post_form", lambda *a: {"error": "invalid_grant"})
    with pytest.raises(g.GmailError, match="Sign in with Google again"):
        g.access_token(tmp_path, {g.ID_VAR: "c", g.SECRET_VAR: "s"})
    assert not (tmp_path / g.TOKEN_FILE).exists()


def test_message_text_plain_first_else_html():
    plain = {"payload": {"headers": [{"name": "From", "value": "Jo <jo@acme.com>"}, {"name": "Subject", "value": "Interview"}], "mimeType": "multipart/alternative",
             "parts": [{"mimeType": "text/html", "body": {"data": b64("<p>HTML only</p>")}}, {"mimeType": "text/plain", "body": {"data": b64("Plain wins")}}]}}
    assert g.message_to_dict(plain) == {"from": "Jo <jo@acme.com>", "subject": "Interview", "body": "Plain wins"}
    html = {"payload": {"headers": [], "mimeType": "multipart/mixed", "parts": [
        {"mimeType": "text/html", "body": {"data": b64("<style>x{}</style><p>We would like to <b>schedule a call</b></p><br>Thanks&amp;bye")}},
        {"mimeType": "text/plain", "filename": "a.txt", "body": {"data": b64("attachment")}}]}}
    body = g.message_to_dict(html)["body"]
    assert "schedule a call" in body and "Thanks&bye" in body and "attachment" not in body and "<" not in body


def test_fetch_lists_pages_gets_full_and_feeds_find_updates(tmp_path, monkeypatch):
    g._write_token(tmp_path, {"refresh_token": "RT", "access_token": "AT", "expires_at": time.time() + 600})
    calls = []
    msgs = {"m1": ("jo@acme.com", "Interview with Acme", "Could we schedule a call this week?"), "m2": ("jobs@beta.io", "Beta", "Unfortunately we are not moving forward.")}

    def get(url, tok):
        calls.append((url, tok))
        if "/messages?" in url:
            return {"messages": [{"id": "m1"}], "nextPageToken": "p2"} if "pageToken" not in url else {"messages": [{"id": "m2"}]}
        mid = url.split("/messages/")[1].split("?")[0]
        frm, sub, body = msgs[mid]
        return {"payload": {"headers": [{"name": "From", "value": frm}, {"name": "Subject", "value": sub}], "mimeType": "text/plain", "body": {"data": b64(body)}}}

    monkeypatch.setattr(g, "_get_json", get)
    out = g.fetch_messages(tmp_path, {g.ID_VAR: "c", g.SECRET_VAR: "s"})
    assert len(out) == 2 and all(t == "AT" for _, t in calls)
    assert "newer_than%3A30d" in calls[0][0] and "labelIds=INBOX" in calls[0][0]
    assert all(u.endswith("format=full") or "/messages?" in u for u, _ in calls)
    assert all(not any(w in u for w in ("modify", "send", "trash", "delete")) for u, _ in calls)   # read-only endpoints only
    from applications_tracker import replies
    apps = [{"company": "Acme Ltd", "url": "u1", "status": "Applied"}, {"company": "Beta", "url": "u2", "status": "Applied"}]
    assert {u["company"]: u["stage"] for u in replies.find_updates(apps, out)} == {"Acme Ltd": "interview", "Beta": "rejected"}


def test_fetch_respects_limit(tmp_path, monkeypatch):
    g._write_token(tmp_path, {"refresh_token": "RT", "access_token": "AT", "expires_at": time.time() + 600})
    def get(url, tok):
        if "/messages?" in url:
            return {"messages": [{"id": f"m{i}"} for i in range(5)]}
        return {"payload": {"headers": [], "mimeType": "text/plain", "body": {"data": b64("x")}}}
    monkeypatch.setattr(g, "_get_json", get)
    assert len(g.fetch_messages(tmp_path, {}, limit=3)) == 3


# ── wiring in the app ─────────────────────────────────────────────────────────────
def test_check_replies_uses_google_when_signed_in_and_same_confirm_flow(tmp_path, monkeypatch):
    g._write_token(tmp_path, {"refresh_token": "RT", "access_token": "AT", "expires_at": time.time() + 600, "email": "me@gmail.com"})
    st = panel.mailbox_status(tmp_path)
    assert st["configured"] and st["source"] == "google" and st["user"] == "me@gmail.com"
    monkeypatch.setattr(g, "fetch_messages", lambda ws, env: [{"from": "jo@acme.com", "subject": "Interview", "body": "Could we schedule a call?"}])
    monkeypatch.setattr(panel, "read_tracker", lambda ws, n: [{"company": "Acme", "url": "u1", "status": "Applied"}])
    moved = []
    monkeypatch.setattr(panel, "set_application_stage", lambda ws, url, stage: moved.append((url, stage)) or {"ok": True})
    res = panel.check_replies(tmp_path)
    assert res["ok"] and res["checked"] == 1 and res["updated"] + res["pending"] == 1    # confirm-first-3 logic is the shared one


def test_check_replies_google_failure_is_reported_not_raised(tmp_path, monkeypatch):
    g._write_token(tmp_path, {"refresh_token": "RT", "access_token": "x", "expires_at": 1})
    (tmp_path / g.CLIENT_FILE).write_text(json.dumps({"installed": {"client_id": "c", "client_secret": "s"}}))
    monkeypatch.setattr(g, "_post_form", lambda *a: {"error": "invalid_grant"})
    res = panel.check_replies(tmp_path)
    assert res["ok"] is False and "again" in res["error"]


def test_app_password_path_unchanged_without_google(tmp_path):
    (tmp_path / ".env").write_text('REPLY_IMAP_USER="a@b.com"\nREPLY_IMAP_PASSWORD="abcdefghijkl"\n')
    st = panel.mailbox_status(tmp_path)
    assert st["configured"] and st["source"] == "imap" and st["user"] == "a@b.com" and st["google"]["signed_in"] is False
    assert panel.check_replies(tmp_path / "empty")["ok"] is False


def test_api_sign_out_deletes_token(tmp_path, monkeypatch):
    g._write_token(tmp_path, {"refresh_token": "RT"})
    monkeypatch.setattr(panel, "workspace_dir", lambda: tmp_path)
    monkeypatch.setattr(panel, "GATE_ENABLED", False)          # CI has the Google sign-in gate on
    assert panel.Api([]).gmail_sign_out() == {"ok": True} and not (tmp_path / g.TOKEN_FILE).exists()
