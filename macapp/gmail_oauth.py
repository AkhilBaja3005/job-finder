"""Read-only Gmail access through "Sign in with Google" (installed-app OAuth: loopback redirect on 127.0.0.1, PKCE, system browser).

An alternative to the IMAP app password for reply detection. Only the scope gmail.readonly is requested, so the app can read
mail but never send, delete, label or mark anything. The OAuth client id and secret are NOT in the code: they come from the
environment (GMAIL_OAUTH_CLIENT_ID / GMAIL_OAUTH_CLIENT_SECRET), the workspace .env, or the file `gmail_oauth_client.json`
in the data folder (Google's downloaded client file works as is). See docs/GMAIL_OAUTH_SETUP.md.

The token (refresh token included) is kept only in `gmail_token.json` in the data folder, owner-only (0600). It is never logged
or returned to the panel. Signing out deletes the file."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN_FILE = "gmail_token.json"
CLIENT_FILE = "gmail_oauth_client.json"
ID_VAR, SECRET_VAR = "GMAIL_OAUTH_CLIENT_ID", "GMAIL_OAUTH_CLIENT_SECRET"
SETUP_HELP = ("Google sign-in needs an OAuth client that you create once (free, about 10 minutes). Steps are in docs/GMAIL_OAUTH_SETUP.md: "
              "create a Google Cloud project, turn on the Gmail API, set up the consent screen with yourself as a test user, create a Desktop app "
              "OAuth client, then put its id and secret in the .env (GMAIL_OAUTH_CLIENT_ID, GMAIL_OAUTH_CLIENT_SECRET) or save Google's JSON "
              "as gmail_oauth_client.json in the data folder. The app password option keeps working without any of this.")


class GmailError(Exception):
    """A problem to show to the user as plain text. Never carries a token."""


# ── configuration and token file ────────────────────────────────────────────────
def client_config(ws: Path, env: Optional[Mapping[str, str]] = None) -> Optional[Dict[str, str]]:
    """{'id', 'secret'} from the environment, the given .env values, or gmail_oauth_client.json; None when not configured."""
    env = env or {}
    cid = os.environ.get(ID_VAR) or env.get(ID_VAR, "")
    secret = os.environ.get(SECRET_VAR) or env.get(SECRET_VAR, "")
    if not cid:
        try:
            data = json.loads((ws / CLIENT_FILE).read_text(encoding="utf-8"))
            data = data.get("installed") or data.get("web") or data
            cid, secret = str(data.get("client_id") or data.get("id") or ""), str(data.get("client_secret") or data.get("secret") or "")
        except (OSError, ValueError, AttributeError):
            pass
    cid, secret = cid.strip(), secret.strip()
    return {"id": cid, "secret": secret} if cid and secret else None


def _token_path(ws: Path) -> Path:
    return ws / TOKEN_FILE


def read_token(ws: Path) -> Dict[str, Any]:
    try:
        data = json.loads(_token_path(ws).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("refresh_token") else {}
    except (OSError, ValueError):
        return {}


def _write_token(ws: Path, token: Dict[str, Any]) -> None:
    ws.mkdir(parents=True, exist_ok=True)
    path = _token_path(ws)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)     # created owner-only, never world-readable
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(token))
    os.chmod(path, 0o600)


def sign_out(ws: Path) -> Dict[str, Any]:
    """Deletes the token file. (The grant can also be removed at myaccount.google.com/permissions.)"""
    try:
        _token_path(ws).unlink()
    except FileNotFoundError:
        pass
    return {"ok": True}


def status(ws: Path, env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    token = read_token(ws)
    return {"available": client_config(ws, env) is not None, "signed_in": bool(token), "email": str(token.get("email", "")) if token else ""}


# ── HTTP seams (replaced in tests) ───────────────────────────────────────────────
def _post_form(url: str, data: Dict[str, str]) -> Dict[str, Any]:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = {}
        return {"error": str(body.get("error") or f"http_{exc.code}")}


def _get_json(url: str, access_token: str) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + access_token})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise GmailError(f"Gmail answered {exc.code}.") from None


def _open_browser(url: str) -> bool:
    return webbrowser.open(url)


# ── sign in (PKCE + loopback) ────────────────────────────────────────────────────
def _pkce() -> tuple:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _listen(state: str) -> tuple:
    """A one-shot server on 127.0.0.1 (random port). Returns (server, box) where box fills with code/error when Google redirects back."""
    box: Dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if urllib.parse.urlparse(self.path).path != "/":
                self.send_response(404); self.end_headers(); return
            if q.get("state", [""])[0] != state:
                box["error"] = "state"
            elif "error" in q:
                box["error"] = q["error"][0]
            elif "code" in q:
                box["code"] = q["code"][0]
            ok = "code" in box
            page = ("<html><body style='font-family:system-ui;padding:3em'><h2>%s</h2><p>You can close this tab and go back to Job Finder.</p></body></html>"
                    % ("Signed in" if ok else "Sign-in was not completed")).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *args):       # nothing is logged: the request line holds the one-time code
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = 1
    return server, box


def sign_in(ws: Path, env: Optional[Mapping[str, str]] = None, timeout: int = 180) -> Dict[str, Any]:
    """Opens Google's consent page in the system browser, waits for the redirect, stores the token. Blocks until done or timeout."""
    cfg = client_config(ws, env)
    if not cfg:
        return {"ok": False, "error": SETUP_HELP, "needs_setup": True}
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(24)
    server, box = _listen(state)
    redirect = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        url = AUTH_URL + "?" + urllib.parse.urlencode({
            "client_id": cfg["id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPE, "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent"})
        if not _open_browser(url):
            return {"ok": False, "error": "Could not open the browser."}
        deadline = time.time() + timeout
        while not box and time.time() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if "code" not in box:
        why = box.get("error", "")
        return {"ok": False, "error": "Google sign-in was cancelled." if why == "access_denied" else "Google sign-in did not finish." if not why or why == "state" else f"Google said: {why[:60]}"}
    reply = _post_form(TOKEN_URL, {"client_id": cfg["id"], "client_secret": cfg["secret"], "code": box["code"], "code_verifier": verifier,
                                   "grant_type": "authorization_code", "redirect_uri": redirect})
    if not reply.get("refresh_token") or not reply.get("access_token"):
        return {"ok": False, "error": "Google did not accept the sign-in" + (f" ({str(reply['error'])[:40]})." if reply.get("error") else ".")}
    token = {"refresh_token": reply["refresh_token"], "access_token": reply["access_token"],
             "expires_at": time.time() + int(reply.get("expires_in", 3600)) - 60, "scope": reply.get("scope", SCOPE), "email": ""}
    try:
        token["email"] = str(_get_json(API + "/profile", token["access_token"]).get("emailAddress", ""))
    except GmailError:
        pass
    _write_token(ws, token)
    return {"ok": True, "email": token["email"]}


def access_token(ws: Path, env: Optional[Mapping[str, str]] = None) -> str:
    """A valid access token, refreshed when it has expired. If Google revoked the grant, the token file is removed."""
    token = read_token(ws)
    if not token:
        raise GmailError("Sign in with Google first.")
    if token.get("access_token") and float(token.get("expires_at", 0)) > time.time():
        return token["access_token"]
    cfg = client_config(ws, env)
    if not cfg:
        raise GmailError("The Google OAuth client is no longer configured. " + SETUP_HELP)
    reply = _post_form(TOKEN_URL, {"client_id": cfg["id"], "client_secret": cfg["secret"], "refresh_token": token["refresh_token"], "grant_type": "refresh_token"})
    if reply.get("error") == "invalid_grant":
        sign_out(ws)
        raise GmailError("Google sign-in expired or was revoked. Sign in with Google again.")
    if not reply.get("access_token"):
        raise GmailError("Could not refresh the Google sign-in. Try again later.")
    token.update(access_token=reply["access_token"], expires_at=time.time() + int(reply.get("expires_in", 3600)) - 60)
    if reply.get("refresh_token"):
        token["refresh_token"] = reply["refresh_token"]
    _write_token(ws, token)
    return token["access_token"]


# ── reading mail ─────────────────────────────────────────────────────────────────
def _b64(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace") if data else ""


def message_to_dict(msg: Dict[str, Any], limit: int = 6000) -> Dict[str, str]:
    """{'from','subject','body'} from a Gmail users.messages.get (format=full) resource: plain part first, else the HTML as text (as replies.plain_text)."""
    from applications_tracker.replies import _html_to_text
    payload = msg.get("payload") or {}
    headers = {str(h.get("name", "")).lower(): str(h.get("value", "")) for h in payload.get("headers", [])}
    plain, html = [], []

    def walk(part: Dict[str, Any]) -> None:
        if part.get("filename"):                       # attachments are not read
            return
        mime = part.get("mimeType", "")
        data = (part.get("body") or {}).get("data", "")
        if mime == "text/plain" and data:
            plain.append(_b64(data))
        elif mime == "text/html" and data:
            html.append(_b64(data))
        for sub in part.get("parts") or []:
            walk(sub)

    walk(payload)
    text = (plain[0].strip() if plain else "") or (_html_to_text(html[0]) if html else "")
    from applications_tracker.replies import decode
    return {"from": decode(headers.get("from")), "subject": decode(headers.get("subject")), "body": text[:limit]}


def fetch_messages(ws: Path, env: Optional[Mapping[str, str]] = None, days: int = 30, limit: int = 600) -> List[Dict[str, str]]:
    """The inbox of the last `days` days, newest first, as replies.find_updates expects. Reads only: list and get."""
    token = access_token(ws, env)
    ids: List[str] = []
    page = ""
    while len(ids) < limit:
        q = {"q": f"newer_than:{int(days)}d", "labelIds": "INBOX", "maxResults": str(min(100, limit - len(ids)))}
        if page:
            q["pageToken"] = page
        listing = _get_json(API + "/messages?" + urllib.parse.urlencode(q), token)
        ids += [m["id"] for m in listing.get("messages", []) if m.get("id")]
        page = listing.get("nextPageToken", "")
        if not page:
            break
    out = []
    for mid in ids[:limit]:
        out.append(message_to_dict(_get_json(API + "/messages/" + urllib.parse.quote(mid, safe="") + "?format=full", token)))
    return out
