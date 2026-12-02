/* Sign-in for the extension: email code, Google (through a browser tab and polling), and sign out.
 * The credential lives in chrome.storage.local under `userToken`, the same place the sync code lives, so every other
 * part of the extension keeps working unchanged. `authMode` says which kind it is ("session" or "sync").
 * The token is never logged and never shown. Pure logic with injected dependencies, so tests can run it in Node. */
(function (root) {
  const SYNC_CODE = /^[A-Za-z0-9]{6,12}$/;

  // Sync codes are upper case letters and digits. Session tokens are UUIDs with dashes and must keep their case.
  function normalizeCredential(token) {
    const clean = String(token || "").trim();
    return SYNC_CODE.test(clean) ? clean.toUpperCase() : clean;
  }

  function looksLikeSyncCode(token) {
    return SYNC_CODE.test(String(token || "").trim());
  }

  function validEmail(email) {
    return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(String(email || "").trim());
  }

  function waitText(res) {
    const secs = Number(res && res.headers && res.headers.get && res.headers.get("Retry-After"));
    if (!secs || secs < 0) return "Too many attempts. Wait a minute and try again.";
    return secs >= 90 ? "Too many attempts. Try again in about " + Math.ceil(secs / 60) + " minutes." : "Too many attempts. Try again in " + Math.ceil(secs) + " seconds.";
  }

  // Turns a failed response (or a thrown network error) into one plain sentence.
  async function describeFailure(res, what) {
    if (!res) return "Cannot reach the server. Check your connection and try again.";
    if (res.status === 429) return waitText(res);
    if (res.status === 503 || res.status >= 500) return "The server is busy right now. Please try again in a minute.";
    let detail = "";
    try { const body = await res.json(); detail = body && typeof body.detail === "string" ? body.detail : ""; } catch (e) { /* not JSON */ }
    if (res.status === 400 || res.status === 401 || res.status === 422) return detail || (what === "code" ? "That code is not right. Check it and try again." : "That did not work. Check it and try again.");
    return detail || "Something went wrong (" + res.status + ").";
  }

  function create(deps) {
    const d = Object.assign({ sleep: (ms) => new Promise((r) => setTimeout(r, ms)), pollMs: 2000, pollLimitMs: 600000 }, deps);
    const base = () => String(d.apiBase()).replace(/\/+$/, "");
    const post = (path, body, headers) => d.fetch(base() + path, {
      method: "POST", noBusyRetry: true,
      headers: Object.assign({ "Content-Type": "application/json", "Accept": "application/json" }, headers || {}),
      body: JSON.stringify(body || {}),
    });
    const store = {
      get: (keys) => new Promise((r) => d.storage.get(keys, (v) => r(v || {}))),
      set: (obj) => new Promise((r) => d.storage.set(obj, () => r())),
    };
    let googleRun = 0;

    // Keeps a pasted sync code so Sign out can put it back.
    async function saveSession(token, email) {
      const cur = await store.get(["userToken", "authMode", "syncCodeSaved"]);
      const patch = { userToken: token, authMode: "session", authEmail: email || "" };
      if (cur.authMode !== "session" && looksLikeSyncCode(cur.userToken)) patch.syncCodeSaved = normalizeCredential(cur.userToken);
      await store.set(patch);
      return { ok: true, email: email || "" };
    }

    async function requestCode(email) {
      const clean = String(email || "").trim().toLowerCase();
      if (!validEmail(clean)) return { ok: false, message: "Enter a valid email address." };
      let res;
      try { res = await post("/auth/request-otp", { email: clean }); } catch (e) { return { ok: false, message: await describeFailure(null) }; }
      if (!res.ok) return { ok: false, message: await describeFailure(res, "email"), status: res.status };
      return { ok: true, message: "Code sent. Check your email (it can take a minute)." };
    }

    async function verifyCode(email, code) {
      const clean = String(email || "").trim().toLowerCase();
      const digits = String(code || "").trim();
      if (!/^\d{6}$/.test(digits)) return { ok: false, message: "The code is 6 digits." };
      let res;
      try { res = await post("/auth/verify-otp", { email: clean, code: digits }); } catch (e) { return { ok: false, message: await describeFailure(null) }; }
      if (!res.ok) return { ok: false, message: await describeFailure(res, "code"), status: res.status };
      let data = null;
      try { data = await res.json(); } catch (e) { /* handled below */ }
      if (!data || !data.token) return { ok: false, message: "The server sent an unexpected answer. Try again." };
      return saveSession(String(data.token), (data.user && data.user.email) || clean);
    }

    function randomUrlSafe(bytes) {
      const arr = new Uint8Array(bytes);
      d.crypto.getRandomValues(arr);
      let bin = "";
      arr.forEach((b) => { bin += String.fromCharCode(b); });
      return d.btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    }

    async function challengeFor(verifier) {
      const hash = await d.crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
      let bin = "";
      new Uint8Array(hash).forEach((b) => { bin += String.fromCharCode(b); });
      return d.btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    }

    // Same flow as the desktop app, without a port: begin, open login_url in a tab, poll until the token is ready.
    async function signInWithGoogle(onStatus) {
      const run = ++googleRun;
      const say = (m) => { if (onStatus) onStatus(m); };
      const verifier = randomUrlSafe(32);
      const challenge = await challengeFor(verifier);
      let res;
      try { res = await post("/auth/app/begin", { challenge, state: randomUrlSafe(24) }); } catch (e) { return { ok: false, message: await describeFailure(null) }; }
      if (!res.ok) return { ok: false, message: await describeFailure(res, "google"), status: res.status };
      let begun = null;
      try { begun = await res.json(); } catch (e) { /* below */ }
      if (!begun || !begun.login_url || !begun.login_id) return { ok: false, message: "The server sent an unexpected answer. Try again." };
      d.tabsCreate({ url: begun.login_url });
      say("Finish signing in with Google in the new tab...");
      const deadline = Date.now() + d.pollLimitMs;
      let failures = 0;
      while (Date.now() < deadline) {
        await d.sleep(d.pollMs);
        if (run !== googleRun) return { ok: false, cancelled: true, message: "Google sign-in cancelled." };
        let poll;
        try { poll = await post("/auth/app/poll", { login_id: begun.login_id, verifier }); } catch (e) { if (++failures >= 5) return { ok: false, message: await describeFailure(null) }; continue; }
        if (poll.status === 429) { await d.sleep(d.pollMs * 2); continue; }
        if (poll.status >= 500) { if (++failures >= 5) return { ok: false, message: await describeFailure(poll) }; continue; }
        if (!poll.ok) return { ok: false, message: "The Google sign-in expired or was refused. Try again." };
        let data = null;
        try { data = await poll.json(); } catch (e) { /* treat as pending */ }
        if (data && data.status === "ok" && data.token) return saveSession(String(data.token), data.email || "");
      }
      return { ok: false, message: "Google sign-in timed out. Try again." };
    }

    function cancelGoogle() { googleRun++; }

    // Ends the session on the server (best effort), then goes back to the saved sync code, or to nothing.
    async function signOut() {
      googleRun++;
      const cur = await store.get(["userToken", "authMode", "syncCodeSaved"]);
      if (cur.authMode === "session" && cur.userToken) {
        try { await post("/auth/app/revoke", {}, { Authorization: "Bearer " + cur.userToken }); } catch (e) { /* signed out locally anyway */ }
      }
      await store.set({ userToken: cur.syncCodeSaved || "", authMode: cur.syncCodeSaved ? "sync" : "", authEmail: "", syncCodeSaved: "" });
      return { ok: true, restoredSyncCode: !!cur.syncCodeSaved };
    }

    // The user pasted a sync code: it replaces any session and stops being "signed in".
    async function useSyncCode(code) {
      const clean = normalizeCredential(code);
      await store.set({ userToken: clean, authMode: "sync", authEmail: "" });
      return clean;
    }

    return { requestCode, verifyCode, signInWithGoogle, cancelGoogle, signOut, useSyncCode };
  }

  const api = { create, normalizeCredential, looksLikeSyncCode, validEmail, describeFailure };
  root.ExtAuth = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
