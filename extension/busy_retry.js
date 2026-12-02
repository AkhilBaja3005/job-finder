/* When the server answers 429 (too many requests) or 503 (busy), wait and try again a few times, then show a plain
 * "busy, try again" message instead of a raw error. Wraps fetch for calls to the Job Finder server only.
 * Same logic as frontend/src/utils/busyRetry.js: keep the two in step. */
(function (root) {
  const BUSY_MESSAGE = "The server is busy right now. Please try again in a minute.";

  function installBusyRetry(apiBase, options) {
    const opts = Object.assign({ delays: [1000, 2500, 6000], maxWaitMs: 10000, jitterMs: 300, sleep: (ms) => new Promise((r) => setTimeout(r, ms)), onBusy: showBanner }, options || {});
    const realFetch = root.fetch.bind(root);
    if (root.fetch.__busyRetry) return root.fetch;

    function targetsServer(input) {
      const url = typeof input === "string" ? input : (input && input.url) || "";
      const base = typeof apiBase === "function" ? apiBase() : apiBase;
      return !!base && url.indexOf(base) === 0;
    }

    async function wrapped(input, init) {
      if (!targetsServer(input) || (init && init.noBusyRetry)) return realFetch(input, init);
      let res = await realFetch(input, init);
      for (let i = 0; (res.status === 429 || res.status === 503) && i < opts.delays.length; i++) {
        const retryAfter = Number(res.headers && res.headers.get && res.headers.get("Retry-After")) * 1000;
        const wait = Math.min(opts.maxWaitMs, Math.max(opts.delays[i], retryAfter || 0)) + Math.random() * opts.jitterMs;
        opts.onBusy("Server busy, retrying (" + (i + 1) + " of " + opts.delays.length + ")...", false);
        await opts.sleep(wait);
        res = await realFetch(input, init);
      }
      if (res.status === 429 || res.status === 503) opts.onBusy(BUSY_MESSAGE, true);
      else opts.onBusy("", false);
      return res;
    }
    wrapped.__busyRetry = true;
    root.fetch = wrapped;
    return wrapped;
  }

  function showBanner(message, final) {
    const doc = root.document;
    if (!doc || !doc.body) return;
    let el = doc.getElementById("busy-banner");
    if (!message) { if (el) el.remove(); return; }
    if (!el) {
      el = doc.createElement("div");
      el.id = "busy-banner";
      el.setAttribute("role", "status");
      el.style.cssText = "position:fixed;left:8px;right:8px;bottom:8px;padding:8px 10px;border-radius:8px;background:#7c2d12;color:#fff;font:12px system-ui;z-index:99999";
      doc.body.appendChild(el);
    }
    el.textContent = message;
    if (final) setTimeout(() => { if (el.parentNode) el.remove(); }, 8000);
  }

  root.installBusyRetry = installBusyRetry;
  root.BUSY_MESSAGE = BUSY_MESSAGE;
  if (typeof module !== "undefined" && module.exports) module.exports = { installBusyRetry, BUSY_MESSAGE };
})(typeof window !== "undefined" ? window : globalThis);
