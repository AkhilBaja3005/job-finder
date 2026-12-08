/* Job Finder window. Plain JavaScript, no build step. Python is reached through window.pywebview.api. */
(function () {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $all = (sel, root) => [...(root || document).querySelectorAll(sel)];
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const plural = (n, one, many) => n + " " + (n === 1 ? one : many || one + "s");

  /* ── State ───────────────────────────────────────────────────────────────── */
  const IS_MAC = /Mac/i.test(navigator.platform), MOD = IS_MAC ? "⌘" : "Ctrl+";
  const isMod = (e) => (IS_MAC ? e.metaKey : e.ctrlKey);
  if (!IS_MAC) document.documentElement.classList.add("no-traffic-lights");

  const S = {
    view: "search",
    info: null,           // from api.get_state()
    next: null,           // from api.next_step()
    searches: [],         // from api.list_searches()
    currentSearch: "",
    addLink: { text: "", busy: false, results: [] },
    form: {
      topic: "", topics: [], level: "all", search: "", into: "",
      roles: [], location: "", timeframe: "1m", min_ats: 65, limit: 0,
      title_keywords: [], skip_portals: ["indeed", "jobserve"], primary_ai: "auto", headless: false, score_all: true, mode: "scan",
    },
    run: {
      kind: "scan",       // "scan" | "prepare" | "apply"
      running: false, offset: 0, lines: [],
      counts: { found: 0, position: 0, submitted: 0, needs_review: 0, skipped: 0 },
      exit: null, started: false, appliedRows: [],
    },
    review: Object.assign({ jobs: null, loading: false, filter: "all", terms: "", query: "", selected: new Set(), minAts: 75, search: "", sort: { key: "", dir: "desc" }, platform: "", cursor: -1, dropped: null, showDropped: false }, loadReviewPrefs()),
    health: { gemini: null, linkedin_wait: 0, at: 0, preflight: null },   // scan health: from preflight() and every poll()
    packs: { list: null, loading: false, selected: new Set() },
    docs: { packs: null, selectedId: null, tab: "review", data: null, loading: false },
    apply: { jobs: null, cap: { used: 0, limit: 20 }, loading: false, mode: "preview", limit: 5, headless: false, results: [] },
    apps: { rows: null, loading: false, filter: "all", query: "", sort: { key: "", dir: 1 }, limit: 100, syncing: false },
    update: null,
    pollTimer: null,
  };
  let saveTimer = null;

  /* ── Python bridge ───────────────────────────────────────────────────────── */
  const ready = new Promise((resolve) => {
    if (window.pywebview && window.pywebview.api) resolve();
    else window.addEventListener("pywebviewready", resolve, { once: true });
  });
  async function call(name, ...args) {
    await ready;
    try {
      const fn = window.pywebview.api[name];
      if (!fn) return { ok: false, error: "Method not available: " + name };
      const result = await fn(...args);
      if (result && result.signed_out && S.info && S.info.session && S.info.session.signed_in) {
        S.info.session = { signed_in: false, reason: "expired" };
        renderShell();
      }
      if (result && result.ok === false && result.error) toast(result.error, "bad");
      return result;
    } catch (err) {
      toast("Something went wrong: " + (err && err.message ? err.message : err), "bad");
      return { ok: false, error: String(err) };
    }
  }

  /* ── Small UI helpers ────────────────────────────────────────────────────── */
  function toast(message, kind) {
    const el = document.createElement("div");
    el.className = "toast" + (kind === "bad" ? " bad" : "");
    el.innerHTML = icon(kind === "bad" ? "alert" : "check") + "<span>" + esc(message) + "</span>";
    $("#toasts").appendChild(el);
    setTimeout(() => el.remove(), kind === "bad" ? 6500 : 3200);
  }
  function dialog({ title, body, confirm, danger, icon: ic, collect, infoOnly }) {
    return new Promise((resolve) => {
      const wrap = document.createElement("div");
      wrap.className = "scrim";
      wrap.innerHTML = '<div class="dialog" role="alertdialog" aria-modal="true" aria-labelledby="dlg-t">' +
        (ic ? '<div class="ic">' + icon(ic) + "</div>" : "") + '<h2 id="dlg-t">' + esc(title) + "</h2>" + body +
        '<div class="btns">' + (infoOnly ? "" : '<button class="btn" data-r="0">Cancel</button>') + '<button class="btn ' + (danger ? "danger" : "primary") + '" data-r="1">' + esc(confirm) + "</button></div></div>";
      const done = (v) => { if (v && collect) v = collect(wrap); document.removeEventListener("keydown", onKey, true); wrap.remove(); resolve(v); };
      const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); done(false); } else if (e.key === "Tab") trapTab(e, wrap); };
      wrap.addEventListener("click", (e) => { const r = e.target.closest("[data-r]"); if (r) done(r.dataset.r === "1"); else if (e.target === wrap) done(false); });
      document.addEventListener("keydown", onKey, true);
      $("#overlay").appendChild(wrap);
      ($('[data-r="0"]', wrap) || $('[data-r="1"]', wrap)).focus();
    });
  }
  function tagsInput(id, values, placeholder) {
    return '<div class="tags" data-tags="' + id + '">' + values.map((v, i) => '<span class="tag">' + esc(v) + '<button type="button" data-rm="' + id + ":" + i + '" aria-label="Remove ' + esc(v) + '">' + icon("x") + "</button></span>").join("") +
      '<input type="text" aria-label="' + esc(placeholder) + '" placeholder="' + (values.length ? "" : esc(placeholder)) + '"></div>';
  }
  function geminiBannerHtml() {
    const g = S.health.gemini;
    if (!g || g.status === "ok") return "";
    return '<div class="banner ' + (g.status === "dead" ? "bad" : "warn") + '" role="alert" id="gemini-banner" style="margin:0 28px 10px"><strong>' +
      (g.status === "dead" ? "Gemini key rejected." : "No Gemini key.") + "</strong> " + esc(g.reason) + ' <button type="button" class="btn quiet" data-goto="settings">Open Settings</button></div>';
  }
  function pfOpen() { try { return localStorage.getItem("jf.preflightHidden") !== "1"; } catch (_) { return true; } }
  function preflightHtml() {
    const p = S.health.preflight, open = pfOpen();
    const toggle = '<button class="btn quiet" data-act="toggle-preflight" aria-expanded="' + open + '" aria-controls="pf-body">' + (open ? "Hide" : "Show") + "</button>";
    if (!p) return '<section class="card" id="preflight" aria-label="Before you run"><div class="card-head"><h2>Before you run</h2></div><div class="card-pad"><div class="skeleton"></div></div></section>';
    const warns = p.items.filter((i) => i.level !== "ok").length;
    const sum = warns ? warns + (warns === 1 ? " thing to look at" : " things to look at") : "All clear";
    return '<section class="card" id="preflight" aria-label="Before you run"><div class="card-head"><h2>Before you run</h2>' +
      (open ? "" : '<span class="pf-sum' + (warns ? " warn" : "") + '">' + esc(sum) + "</span>") +
      '<div class="right">' + (open ? '<button class="btn quiet" data-act="recheck">Check again</button>' : "") + toggle + "</div></div>" +
      (open ? '<div class="card-pad" id="pf-body"><ul class="preflight">' + p.items.map((i) =>
        '<li class="pf ' + esc(i.level) + '"><span class="dot ' + (i.level === "ok" ? "good" : "") + '"></span><strong>' + esc(i.label) + "</strong> " + esc(i.detail) +
          (i.id === "chrome" ? '<span class="pf-signin">Sign in to: ' + [["linkedin", "LinkedIn"], ["google", "Google"], ["indeed", "Indeed"]].map(([k, l]) => '<button type="button" class="btn quiet" data-act="open-scan-browser" data-site="' + k + '">' + l + "</button>").join("") + "</span>" : "") + "</li>").join("") +
      '</ul><div class="help">This only informs. Nothing here stops a run.</div></div>' : "") + "</section>";
  }
  async function loadPreflight() {
    const r = await call("preflight");
    if (!r || !r.ok) return;
    S.health.preflight = r;
    const g = r.items.find((i) => i.id === "gemini");
    S.health.gemini = g ? { status: g.level === "ok" ? "ok" : g.level === "bad" ? "dead" : "missing", reason: g.detail } : S.health.gemini;
    if (S.view === "search" || S.view === "review") refreshHealthUi();
  }
  function refreshHealthUi() {
    const old = $("#gemini-banner"); const html = geminiBannerHtml();
    if (old) old.remove();
    const host = $("#health-slot");
    if (host) host.innerHTML = html;
    const pf = $("#preflight"); if (pf) pf.outerHTML = preflightHtml();
    const ob = $("#onboarding"); if (ob) { const h = onboardingHtml(); if (h) ob.outerHTML = h; else ob.remove(); }
  }
  function fmtWait(sec) { const m = Math.floor(sec / 60), s2 = sec % 60; return m + ":" + String(s2).padStart(2, "0"); }
  function tickCooldown() {
    const el = $("#cooldown"); if (!el) return;
    const w = Math.max(0, Math.round(S.health.linkedin_wait - (Date.now() - S.health.at) / 1000));
    el.innerHTML = w > 0 && S.run.running ? badge("LinkedIn cool-down " + fmtWait(w), "warn") : "";
  }
  function badge(text, kind) { return '<span class="badge ' + (kind || "") + '">' + esc(text) + "</span>"; }

  function renderInlineMd(text) {
    return esc(text)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  }

  function renderMarkdown(md) {
    const lines = String(md || "").split(/\r?\n/);
    let out = "", listTag = "";
    const closeList = () => { if (listTag) { out += "</" + listTag + ">"; listTag = ""; } };
    let i = 0;
    while (i < lines.length) {
      const line = lines[i].trimEnd();
      if (/^\|/.test(line) && i + 1 < lines.length && /^\|[\s:-]+\|/.test(lines[i + 1].trim())) {
        closeList();
        const parseRow = (r) => r.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
        const headers = parseRow(line);
        i += 2;
        out += '<table style="margin:10px 0;font-size:12px"><thead><tr>' + headers.map((h) => "<th>" + renderInlineMd(h) + "</th>").join("") + "</tr></thead><tbody>";
        while (i < lines.length && /^\|/.test(lines[i].trim())) {
          const cells = parseRow(lines[i]);
          out += "<tr>" + cells.map((c) => "<td>" + renderInlineMd(c) + "</td>").join("") + "</tr>";
          i++;
        }
        out += "</tbody></table>";
        continue;
      }
      if (/^###\s+/.test(line)) { closeList(); out += "<h3>" + renderInlineMd(line.replace(/^###\s+/, "")) + "</h3>"; }
      else if (/^##\s+/.test(line)) { closeList(); out += "<h2>" + renderInlineMd(line.replace(/^##\s+/, "")) + "</h2>"; }
      else if (/^#\s+/.test(line)) { closeList(); out += "<h1>" + renderInlineMd(line.replace(/^#\s+/, "")) + "</h1>"; }
      else if (/^[-*]\s+/.test(line)) {
        if (listTag !== "ul") { closeList(); out += "<ul>"; listTag = "ul"; }
        out += "<li>" + renderInlineMd(line.replace(/^[-*]\s+/, "")) + "</li>";
      } else if (/^\d+\.\s+/.test(line)) {
        if (listTag !== "ol") { closeList(); out += "<ol>"; listTag = "ol"; }
        out += "<li>" + renderInlineMd(line.replace(/^\d+\.\s+/, "")) + "</li>";
      } else if (!line.trim()) {
        closeList();
      } else {
        closeList();
        out += "<p>" + renderInlineMd(line) + "</p>";
      }
      i++;
    }
    closeList();
    return out || '<p class="help">Empty.</p>';
  }

  /* ── Shell: sidebar, status, theme, next-step banner ─────────────────────── */
  const NAV = [
    ["search", "Search", "search"],
    ["review", "Review", "check"],
    ["documents", "Documents", "logo"],
    ["apply", "Apply", "play"],
    ["apps", "Applications", "list"],
    ["settings", "Settings", "sliders"],
  ];

  function navCount(id) {
    const c = S.next && S.next.counts;
    if (id === "apps" && S.apps.rows) return S.apps.rows.length;
    if (!c) return 0;
    if (id === "review") return c.scanned || 0;
    if (id === "documents") return c.approved || 0;
    if (id === "apply") return c.ready_to_apply || 0;
    if (id === "apps") return c.applied || 0;
    return 0;
  }

  function renderShell() {
    renderGate();
    $("#brand-logo").innerHTML = icon("logo");
    $("#nav").innerHTML = NAV.map(([id, label, ic]) => {
      const n = navCount(id);
      return '<button data-nav="' + id + '" title="' + esc(label) + '"' + (S.view === id ? ' aria-current="page"' : "") + ">" +
        icon(ic) + "<span>" + label + "</span>" +
        (n > 0 ? '<span class="count num">' + n + "</span>" : "") + "</button>";
    }).join("");
    const i = S.info, c = i && i.cloud;
    const sw = $("#profile-sw"); if (sw) sw.innerHTML = profileSwitcherHtml();
    const cloud = !c ? ["", "Checking…"] : c.connected ? ["good", "Synced with job-finder.space"] : ["warn", "job-finder.space unreachable"];
    $("#conn").innerHTML = '<div class="row"><span class="dot ' + cloud[0] + '"></span>' + esc(cloud[1]) + "</div>" +
      '<div class="row"><span class="dot ' + (S.run.running ? "good pulse" : "") + '"></span>' + (S.run.running ? "Running" : "Idle") + "</div>" +
      (i ? '<div class="row" style="color:var(--text-3)">Version ' + esc(i.version) + "</div>" : "");
    renderDemoBanner();
    const chip = $("#update-chip");
    chip.hidden = !(S.update && S.update.newer);
    if (S.update && S.update.newer) chip.textContent = "Version " + S.update.latest + " is available";
  }

  function updateDismissedFor(v) { try { return localStorage.getItem("jf.updateDismissed") === String(v); } catch (_) { return S.updateDismissed === String(v); } }
  function updateBannerHtml() {
    const u = S.update && S.update.newer ? { available: true, latest: S.update.latest, url: S.update.url } : (S.info && S.info.update);
    if (!u || !u.available || updateDismissedFor(u.latest)) return "";
    return '<div class="next-banner" role="region" aria-label="App update">' +
      '<span class="nb-dot"></span>' +
      '<div class="nb-body"><span class="nb-title">Job Finder ' + esc(u.latest) + ' is available</span></div>' +
      '<button class="btn primary" data-url="' + esc(u.url) + '">Download</button>' +
      '<button class="btn quiet" data-act="dismiss-update" aria-label="Dismiss update banner">Dismiss</button>' +
      "</div>";
  }

  function nextBannerHtml() {
    const up = updateBannerHtml();
    const ns = S.next;
    if (!ns || !ns.ok) return up;
    const c = ns.counts || {};
    const bits = [];
    if (c.scanned) bits.push(c.scanned + " scanned");
    if (c.approved) bits.push(c.approved + " approved");
    if (c.needs_signoff) bits.push(c.needs_signoff + " need sign-off");
    if (c.ready_to_apply) bits.push(c.ready_to_apply + " ready");
    if (c.applied) bits.push(c.applied + " applied");
    if (c.closing_soon) bits.push(c.closing_soon + " closing within 3 days");
    const showBtn = ns.button && ns.goto && ns.goto !== S.view;
    return up + '<div class="next-banner' + (ns.stage === "done" ? " done" : "") + '" role="region" aria-label="Next step">' +
      '<span class="nb-dot"></span>' +
      '<div class="nb-body"><span class="nb-title">' + esc(ns.title) + "</span>" +
      (bits.length ? '<span class="nb-counts num">' + esc(bits.join(" · ")) + "</span>" : "") + "</div>" +
      (showBtn ? '<button class="btn primary" data-goto="' + esc(ns.goto) + '">' + esc(ns.button) + "</button>" : "") +
      "</div>";
  }

  async function refreshNextStep() {
    const r = await call("next_step");
    if (r && r.ok) {
      S.next = r;
      renderShell();
      const existing = $(".next-banner");
      if (existing) existing.outerHTML = nextBannerHtml();
    }
    return r;
  }

  function themePref() { const t = localStorage.getItem("jf.theme"); return t === "light" || t === "dark" ? t : "system"; }
  function applyTheme() {
    const pref = themePref();
    if (pref === "system") document.documentElement.removeAttribute("data-theme"); else document.documentElement.setAttribute("data-theme", pref);
    const dark = pref === "dark" || (pref === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
    call("set_theme", dark);
  }
  function initSidebar() {
    const app = $(".app"), res = $("#side-resizer");
    const setW = (w) => { w = Math.max(168, Math.min(380, Math.round(w))); document.documentElement.style.setProperty("--sidebar-w", w + "px"); return w; };
    const saved = Number(localStorage.getItem("jf.sidebarW")); if (saved) setW(saved);
    const hide = (h) => { app.classList.toggle("side-hidden", h); localStorage.setItem("jf.sidebarHidden", h ? "1" : ""); };
    hide(localStorage.getItem("jf.sidebarHidden") === "1");
    $("#side-toggle").addEventListener("click", () => hide(!app.classList.contains("side-hidden")));
    document.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "b") { e.preventDefault(); hide(!app.classList.contains("side-hidden")); } });
    res.addEventListener("pointerdown", (e) => {
      e.preventDefault(); res.setPointerCapture(e.pointerId); res.classList.add("dragging");
      const z = Number(document.documentElement.style.zoom) || 1;
      const move = (ev) => setW(ev.clientX / z);
      const up = () => { res.classList.remove("dragging"); res.removeEventListener("pointermove", move); res.removeEventListener("pointerup", up); localStorage.setItem("jf.sidebarW", String(parseInt(getComputedStyle(document.documentElement).getPropertyValue("--sidebar-w"), 10))); };
      res.addEventListener("pointermove", move); res.addEventListener("pointerup", up);
    });
    res.addEventListener("dblclick", () => { setW(224); localStorage.removeItem("jf.sidebarW"); });
  }

  function go(view) {
    if (view === "packs") view = "documents";
    S.view = view;
    renderShell();
    renderView();
    if (view === "search") loadSearches();
    if (view === "review") { loadSearches(); loadReview(); loadDropped(); if (!S.health.preflight) loadPreflight(); }
    if (view === "documents") loadDocuments();
    if (view === "apply") loadApply();
    if (view === "apps" && S.apps.rows === null) loadApps();
    if (view === "settings" && S.sched === undefined) loadSchedule();
    if (view === "settings") loadErrorSummary();
    refreshNextStep();
  }

  function renderView() {
    const map = {
      search: renderSearch,
      review: renderReview,
      documents: renderDocuments,
      apply: renderApply,
      apps: renderApps,
      settings: renderSettings,
    };
    (map[S.view] || renderSearch)();
  }

  function head(title, sub, actions) {
    return '<header class="page-head"><div><h1>' + esc(title) + '</h1><div class="sub">' + esc(sub) + '</div></div><div class="actions">' + (actions || "") + "</div></header>";
  }

  /* ── Search screen ───────────────────────────────────────────────────────── */
  function scanButton() {
    const busy = S.run.running && S.run.kind === "scan";
    return busy
      ? '<button class="btn danger lg" data-act="stop">' + icon("stop") + "Stop<kbd>" + MOD + ".</kbd></button>"
      : '<button class="btn primary lg" data-act="start-scan">' + icon("play") + (S.form.mode === "practice" ? "Dry-run" : "Run search") + "<kbd>" + MOD + "↵</kbd></button>";
  }
  function checklist() {
    const i = S.info; if (!i) return "";
    const hasKey = Object.values(i.keys).some((k) => k.set), hasProfile = i.prefs.profile_exists;
    if (hasKey && hasProfile) return "";
    const step = (done, t, d, action, label) => '<div class="check ' + (done ? "done" : "") + '"><span class="tick">' + icon("check") + '</span><div><div class="t">' + t + '</div><div class="d">' + d + "</div></div>" +
      (done ? "" : '<button class="btn" data-act="' + action + '">' + label + "</button>") + "</div>";
    return '<section class="card"><div class="card-head"><h2>Get ready</h2><span class="sub">Two quick steps before your first search</span></div><div class="checklist">' +
      step(hasKey, "Add an AI key", "Gemini, Claude or OpenAI. Gemini has a free tier.", "goto-settings", "Add a key") +
      step(hasProfile, "Create your profile", "Built from your resume. The agent fills forms with it.", "build-profile", "Choose resume…") + "</div></section>";
  }
  function profileCard() {
    const pc = S.info && S.info.profile_check; if (!pc || !pc.exists || !pc.missing.length) return "";
    const needed = pc.missing.filter((m) => m.needed), shown = (needed.length ? needed : pc.missing).slice(0, 6);
    return '<section class="card" id="profile-check"><div class="card-head"><h2>' + (needed.length ? "Finish your profile" : "Optional profile details") + '</h2><span class="sub">' + pc.filled + " of " + pc.total + ' filled</span></div>' +
      '<div class="checklist">' + shown.map((m) => '<div class="check"><span class="tick">' + icon("alert") + '</span><div><div class="t">' + esc(m.label) + '</div><div class="d">' + esc(m.why) + "</div></div></div>").join("") +
      (pc.missing.length > shown.length ? '<div class="d" style="padding:4px 2px">and ' + (pc.missing.length - shown.length) + " more</div>" : "") +
      '<div class="d" style="padding:6px 2px">Open the profile, fill these in, save, then come back. This page updates by itself.</div></div>' +
      '<div style="padding:0 16px 14px;display:flex;gap:8px"><button class="btn primary" data-act="edit-about">Answer the questions</button><button class="btn" data-open="profile">Edit profile</button><button class="btn" data-act="import-profile">Import profile.json…</button></div></section>';
  }

  /* ── Job profiles: switcher in the sidebar, editor in Settings ───────────── */
  async function loadProfiles() {
    const r = await call("list_profiles");
    if (r && r.ok) { S.profiles = r.profiles || []; S.activeProfile = r.active || "default"; renderShell(); if (S.view === "settings") renderSettings(); }
  }
  function profileSwitcherHtml() {
    if (!S.profiles || S.profiles.length < 2) return "";
    return '<div class="row"><select class="input" id="profile-switch" aria-label="Job profile" style="width:100%">' +
      S.profiles.map((p) => '<option value="' + esc(p.id) + '"' + (p.id === S.activeProfile ? " selected" : "") + ">" + esc(p.name) + "</option>").join("") + "</select></div>";
  }
  function profilesRowHtml() {
    const ps = S.profiles || [], cur = ps.find((p) => p.id === S.activeProfile) || { name: "Default" };
    return '<div class="setting"><div class="info"><div class="t">Job profiles</div><div class="d">One setup per kind of role, for example AI or data: its own role names, headline, master CV file and saved searches. Switching hides the other profile\'s searches; nothing is deleted. Active: <strong>' + esc(cur.name) + '</strong>.</div></div>' +
      '<div class="ctl" id="c-profiles"><button class="btn" data-act="edit-profile">Edit this profile…</button><button class="btn" data-act="new-profile">Add profile…</button></div></div>';
  }
  function profileFormHtml(p) {
    const f = (id, label, val, ph) => '<input class="input" id="pf-' + id + '" value="' + esc(val || "") + '" placeholder="' + esc(ph) + '" aria-label="' + label + '" style="min-width:220px">';
    return '<span class="keybox" style="flex-wrap:wrap">' + (p && p.id ? "" : f("name", "Profile name", "", "Name, e.g. Data roles")) +
      f("roles", "Target role names", (p && p.roles || []).join(", "), "Roles, comma separated") +
      f("headline", "Preferred headline", p && p.headline, "Headline (optional, your own words)") +
      f("resume", "Master CV file path", p && p.resume_path, "Master CV path (blank keeps the current one)") +
      '<input type="hidden" id="pf-id" value="' + esc((p && p.id) || "") + '"><button class="btn primary" data-act="save-profile">Save</button><button class="btn" data-act="cancel-profile">Cancel</button></span>';
  }

  async function switchProfile(id) {
    const r = await call("switch_profile", id);
    if (!r || !r.ok) { toast((r && r.error) || "Could not switch.", "bad"); return; }
    S.profiles = r.profiles; S.activeProfile = r.active; S.form.search = ""; S.form.topic = ""; S.form.topics = [];
    toast("Switched to " + ((S.profiles.find((p) => p.id === r.active) || {}).name || "profile") + "."); renderShell();
    await Promise.all([loadSearches(), refreshInfo()]); if (S.view === "settings") renderSettings();
  }

  async function loadSearches() {
    loadProfiles();
    const r = await call("list_searches");
    if (r && r.ok) {
      S.searches = r.searches || [];
      S.currentSearch = r.current || "";
      if (!S.form.topics.length && !S.form.topic && S.searches.length) {
        const cur = S.searches.find((s) => s.name === S.currentSearch) || S.searches[0];
        if (cur) {
          S.form.search = cur.name;
          S.form.topic = cur.topic || "";
          S.form.topics = (cur.topic || "").split(",").map((x) => x.trim()).filter(Boolean);
          S.form.level = cur.level || "all";
          if (!S.form.location && cur.location) S.form.location = cur.location;
        }
      }
      if (S.view === "search") renderSearch();
      if (S.view === "review") renderReview();
    }
  }

  const AL_REASON = { invalid_link: "Bad link", timeout: "Timed out", unreachable: "Unreachable", blocked: "Blocked", rate_limited: "Rate limited", no_description: "No description" };
  function addLinkCard() {
    const a = S.addLink;
    const rows = a.results.map((r) => '<div class="al-row ' + r.status + '"><span class="al-tag">' + (r.status === "added" ? "Added" : r.status === "duplicate" ? "Already there" : (AL_REASON[r.reason] || "Failed")) + '</span><span class="al-main">' +
      (r.status === "error" ? esc(r.error || "Could not add") : esc((r.title || "Job") + (r.company ? " · " + r.company : "")) + (r.fit ? " · fit " + r.fit : "")) + '</span><span class="al-url">' + esc(r.url) + "</span></div>").join("");
    const n = (st) => a.results.filter((r) => r.status === st).length;
    const retryable = a.results.filter((r) => r.status === "error" && r.retry);
    const summary = a.results.length > 1
      ? '<p class="help" role="status">' + n("added") + " added, " + n("duplicate") + " already there, " + n("error") + " failed" +
        (retryable.length ? '. <button type="button" class="btn quiet" data-act="retry-links"' + (a.busy ? " disabled" : "") + ">Retry failed (" + retryable.length + ")</button>" : "") + "</p>"
      : "";
    return '<section class="card card-pad add-link" aria-label="Add a job link"><div class="al-head"><h2>Add a job link</h2><span class="help">Paste one or more posting links (one per line). Each is read, scored and added to this search for you to review.</span></div>' +
      '<div class="al-form"><textarea class="input" id="al-text" rows="2" placeholder="Paste a job posting link" spellcheck="false"' + (a.busy ? " disabled" : "") + ">" + esc(a.text) + "</textarea>" +
      '<button type="button" class="btn primary" data-act="add-links"' + (a.busy ? " disabled" : "") + ">" + (a.busy ? "Reading…" : "Add") + "</button></div>" +
      summary + (rows ? '<div class="al-results">' + rows + "</div>" : "") + "</section>";
  }

  // The part of the LaTeX editor that changes while you type (warnings, size, preview): redrawn on its own so the cursor stays put.
  function latexOutHtml(lt) {
    return (lt.live ? '<p class="help" role="status">Updating preview…</p>' : "") +
      (lt.warnings && lt.warnings.length ? '<div class="banner warn" role="status"><strong>Check these before you apply:</strong><ul>' + lt.warnings.map((w) => "<li>" + esc(w) + "</li>").join("") + "</ul></div>" : "") +
      (lt.meta ? '<p class="help">' + esc(lt.meta) + "</p>" : "") +
      (lt.pages && lt.pages.length ? '<div class="latex-preview">' + lt.pages.map((src, i) => '<img alt="CV page ' + (i + 1) + '" src="' + src + '">').join("") + "</div>" : "");
  }
  let latexTimer = null, latexSeq = 0;
  function scheduleLatexPreview(id) {
    clearTimeout(latexTimer);
    latexTimer = setTimeout(async () => {
      const ta = $("#cv-tex"); const lt = S.docs.latex;
      if (!ta || !lt || lt.id !== id || lt.busy || lt.available === false) return;
      const seq = ++latexSeq, tex = ta.value;
      S.docs.latex = { ...lt, tex, live: true, error: "" };
      const out = $("#latex-out"); if (out) out.innerHTML = latexOutHtml(S.docs.latex);
      const r = await call("compile_pack_latex", id, tex);
      if (seq !== latexSeq || !S.docs.latex || S.docs.latex.id !== id) return;          // a newer edit is already compiling
      const cur = $("#cv-tex"); const now = cur ? cur.value : tex;
      if (r && r.ok) {
        S.docs.latex = { ...S.docs.latex, tex: now, live: false, error: "", pages: r.pages || [], warnings: r.warnings || [],
          meta: r.page_count + (r.page_count === 1 ? " page" : " pages") + (r.fill != null ? ", " + Math.round(r.fill * 100) + "% full" : "") };
      } else {
        S.docs.latex = { ...S.docs.latex, tex: now, live: false, meta: "Could not compile yet: " + ((r && r.error) || "check the LaTeX.") };
      }
      const o2 = $("#latex-out"); if (o2) o2.innerHTML = latexOutHtml(S.docs.latex);
      const use = document.querySelector('[data-act="latex-use"]'); if (use) use.disabled = !(S.docs.latex.pages && S.docs.latex.pages.length);
    }, 1500);
  }

  function renderSearch() {
    const f = S.form;
    const savedChips = S.searches.length
      ? '<div class="field"><span class="label">Saved searches</span><div class="saved-searches">' +
        S.searches.map((s) => '<button type="button" class="chip' + (f.search === s.name ? " active" : "") + '" data-search="' + esc(s.name) + '">' + esc(s.name) + " (" + s.jobs + ")</button>").join("") +
        '<button type="button" class="chip' + (!f.search ? " active" : "") + '" data-search="">+ New search</button>' +
        '<button type="button" class="btn quiet" data-act="save-search" style="margin-left:auto">Save search</button></div></div>'
      : '<div class="field" style="display:flex;justify-content:flex-end"><button type="button" class="btn quiet" data-act="save-search">Save search</button></div>';

    $("#view").innerHTML = head("Search", "Discover and score jobs into your search workbook." + usageNote(), '<span id="run-btn">' + scanButton() + "</span>") +
      nextBannerHtml() + '<div id="health-slot">' + geminiBannerHtml() + "</div>" +
      '<div class="scroll"><div class="stack wide fill-page">' + (onboardingHtml() || checklist()) + preflightHtml() + profileCard() + addLinkCard() + '<div class="cols fill">' +
      '<section class="card card-pad form" aria-label="Search settings">' +
        savedChips +
        '<div class="field"><label>Topics or roles</label>' + tagsInput("topics", f.topics, "Add a topic or role and press Return") + '<div class="help">Add one or more roles/topics. Every search gets its own Excel workbook.</div></div>' +
        '<div class="field"><span class="label">Level</span><div class="seg" role="group" aria-label="Level">' +
          [["all", "All"], ["intern", "Intern"], ["graduate", "Graduate"], ["experienced", "Experienced"]].map(([v, l]) => '<button type="button" data-level="' + v + '" aria-pressed="' + (f.level === v) + '">' + l + "</button>").join("") + "</div></div>" +
        '<div class="two"><div class="field"><label for="f-location">Location</label><input class="input" id="f-location" value="' + esc(f.location) + '" placeholder="London, UK" autocomplete="off"></div>' +
        '<div class="field"><span class="label">Posted within</span><div class="seg" role="group" aria-label="Posted within">' +
          [["24h", "24h"], ["48h", "2d"], ["1w", "1w"], ["1m", "1m"]].map(([v, l]) => '<button type="button" data-time="' + v + '" aria-pressed="' + (f.timeframe === v) + '">' + l + "</button>").join("") + "</div></div></div>" +
        '<div class="field"><span class="label">Mode</span><div class="seg" role="group" aria-label="Scan mode">' +
          '<button type="button" data-scan-mode="scan" aria-pressed="' + (f.mode !== "practice") + '">Run (save to Excel)</button><button type="button" data-scan-mode="practice" aria-pressed="' + (f.mode === "practice") + '">Dry-run (funnel test)</button></div>' +
          '<div class="help" id="mode-help"></div></div>' +
        '<details class="disclosure"' + (S.advOpen ? " open" : "") + '><summary>' + icon("chevron") + 'Advanced</summary><div class="inner">' +
          '<div class="field"><label for="f-into">Add into existing search</label><input class="input" id="f-into" value="' + esc(f.into) + '" placeholder="Optional search name (e.g. ai-intern)" autocomplete="off"></div>' +
          '<div class="field"><label>Extra role titles</label>' + tagsInput("roles", f.roles, "Add a role and press Return") + '</div>' +
          '<div class="two"><div class="field"><label for="f-ats">Minimum ATS score</label><input class="input num" id="f-ats" type="number" min="0" max="100" value="' + esc(f.min_ats) + '"></div>' +
          '<div class="field"><label for="f-limit">Max jobs</label><input class="input num" id="f-limit" type="number" min="0" value="' + esc(f.limit) + '"><div class="help">0 means no limit.</div></div></div>' +
          '<div class="field"><label>Job title must contain</label>' + tagsInput("title_keywords", f.title_keywords, "e.g. intern") + "</div>" +
          '<div class="field"><label>Skip these job sites</label>' + tagsInput("skip_portals", f.skip_portals, "e.g. workday") + "</div>" +
          '<div class="two"><div class="field"><label for="f-ai">AI model</label><select class="select" id="f-ai">' +
            [["auto", "Automatic"], ["gemini", "Gemini"], ["anthropic", "Claude"], ["openai", "OpenAI"]].map(([v, l]) => '<option value="' + v + '"' + (f.primary_ai === v ? " selected" : "") + ">" + l + "</option>").join("") + "</select></div>" +
          '<div class="field"><span class="label">Browser window</span><label class="row-between" style="font-weight:400;color:var(--text)"><span>Hide while running</span><span class="switch"><input type="checkbox" id="f-headless"' + (f.headless ? " checked" : "") + '><i></i></span></label>' +
            '<label class="row-between" style="font-weight:400;color:var(--text)"><span>AI-score all levels</span><span class="switch"><input type="checkbox" id="f-score-all"' + (f.score_all ? " checked" : "") + '><i></i></span></label></div></div>' +
        "</div></details>" +
      "</section>" +
      '<section class="card act-card" aria-label="Activity"><div class="card-head"><h2>Activity</h2><span id="rate-badge"></span><span id="cooldown"></span><div class="right"><button class="btn quiet" data-act="copy-log">Copy</button><button class="btn quiet" data-act="open-logs">Log files</button></div></div>' +
        '<div class="card-pad"><div class="status-line" aria-live="polite"><span class="dot" id="run-dot"></span><span class="state" id="run-state"></span><span class="detail" id="run-detail"></span></div>' +
        '<div class="progress" id="run-bar"><i></i></div>' +
        '<div class="funnel-line" id="funnel-line" aria-live="polite"></div>' +
        '<div class="tiles"><div class="tile"><b class="num" id="t-found">0</b><span>Found</span></div><div class="tile"><b class="num" id="t-checked">0</b><span>Checked</span></div>' +
          '<div class="tile"><b class="num" id="t-skip">0</b><span>Dropped</span></div><div class="tile warn"><b class="num" id="t-rev">0</b><span>Errors</span></div></div>' +
        '<div class="live" id="live" hidden><div class="live-bar"><span class="live-title" id="live-title"></span><span class="live-url" id="live-url"></span></div><img id="live-img" alt="Browser preview"></div>' +
        '<div class="log-wrap"><div class="log" id="log" role="log" aria-label="Run log" tabindex="0"></div></div></div></section>' +
      "</div></div></div>";
    updateModeHelp(); renderRunStatus(); renderLog(true);
    if (!S.health.preflight) loadPreflight();
  }

  function updateModeHelp() {
    const el = $("#mode-help"); if (!el) return;
    el.textContent = S.form.mode === "practice"
      ? "Runs scan --dry-run: writes nothing, prints funnel counts and dropped titles."
      : "Discovers and scores jobs into your Excel workbook. Never auto-applies.";
  }

  function renderRunStatus() {
    const r = S.run, c = r.counts;
    const expectedKind = S.view === "apply" ? "apply" : S.view === "documents" ? "prepare" : "scan";
    const active = r.kind === expectedKind;
    if (!$("#run-state")) return;
    const dot = $("#run-dot"); dot.className = "dot" + (active && r.running ? " good pulse" : "");
    $("#run-state").textContent = !active ? "Ready" : r.running ? "Running" : r.started ? (r.exit === 0 || r.exit === null ? "Finished" : "Ended with an error") : "Ready";
    $("#run-detail").textContent = !active ? "Nothing is running." : r.running
      ? ((c.kept || c.found) ? "Item " + c.position + " of " + (c.kept || c.found) : "Working…")
      : r.started ? (r.kind === "apply" ? (S.apply.mode === "preview" ? "Preview complete (stopped before Submit)" : plural(c.submitted, "application") + " submitted") : "Complete") : "Nothing is running.";
    const bar = $("#run-bar");
    if (bar) {
      const total = c.kept || c.found;
      bar.classList.toggle("indeterminate", active && r.running && !total);
      if (active && !r.running && r.started) $("i", bar).style.width = "100%";
      else if (active && total) $("i", bar).style.width = Math.min(100, Math.round((c.position / total) * 100)) + "%";
      else $("i", bar).style.width = "0";
    }
    if ($("#t-found")) $("#t-found").textContent = active ? c.found : 0;
    if ($("#t-checked")) $("#t-checked").textContent = active ? c.position : 0;
    if ($("#t-skip")) $("#t-skip").textContent = active ? c.skipped : 0;
    if ($("#t-rev")) $("#t-rev").textContent = active ? c.needs_review : 0;
    if ($("#t-sub")) $("#t-sub").textContent = active ? c.submitted : 0;
    const fl = $("#funnel-line");
    if (fl) {
      const fun = active ? r.lines.filter((ln) => /\[Scan\] Funnel:/.test(ln)).pop() : "";
      fl.textContent = fun ? fun.replace(/^.*\[Scan\] /, "") : "";
      fl.hidden = !fun;
    }
    tickCooldown();
    const rb = $("#rate-badge");
    if (rb) {
      const limited = active && r.lines.some((ln) => /quota limit reached|429/i.test(ln));
      rb.innerHTML = limited ? badge("Rate-limited — rotating keys", "warn") : "";
    }
    const btn = $("#run-btn");
    if (btn) btn.innerHTML = S.view === "apply" ? applyButton() : scanButton();
  }

  function lineClass(t) {
    if (/verified & submitted|SUBMISSION_CONFIRMED|Saved \d+ jobs|Pack ready|Preview complete/.test(t)) return "ok";
    if (/Traceback|Error|failed|Failed/.test(t)) return "bad";
    if (/^\s*\[\d+\/\d+\]\s+(Skipping|⏭)/.test(t) || /Skipping|Removed|Dropped/.test(t)) return "skip";
    if (/^\[\d+\/\d+\]|^\[Scanner\]|^\[Dry-run\]|^\[Prepare\]|^\[Apply\]/.test(t)) return "head";
    if (/^—|^Found per source:/.test(t)) return "note";
    return "";
  }
  function renderLog(full) {
    const el = $("#log"); if (!el) return;
    const expectedKind = S.view === "apply" ? "apply" : S.view === "documents" ? "prepare" : "scan";
    if (S.run.kind !== expectedKind) {
      el.innerHTML = '<div class="empty">The activity log appears here.</div>';
      return;
    }
    if (full) el.innerHTML = S.run.lines.length ? S.run.lines.map(lineHtml).join("") : '<div class="empty">The activity log appears here.</div>';
    else if (S._newLines && S._newLines.length) { if ($(".empty", el)) el.innerHTML = ""; el.insertAdjacentHTML("beforeend", S._newLines.map(lineHtml).join("")); }
    S._newLines = [];
    if (S.stick !== false) el.scrollTop = el.scrollHeight;
  }
  const lineHtml = (t) => '<div class="ln ' + lineClass(t) + '">' + esc(t) + "</div>";

  /* ── Running tasks & polling ─────────────────────────────────────────────── */
  async function startScan() {
    const f = S.form;
    if (!f.topics.length && !f.topic.trim() && !f.roles.length && !f.search) {
      toast("Add a topic/role, or pick a saved search.", "bad"); return;
    }
    const res = await call("start_scan", payload());
    if (!res || !res.ok) return;
    Object.assign(S.run, { kind: "scan", running: true, offset: 0, lines: [], exit: null, started: true, counts: { found: 0, position: 0, submitted: 0, needs_review: 0, skipped: 0 } });
    S.stick = true; renderRunStatus(); renderLog(true); renderShell(); watchRun();
  }

  const payload = () => ({
    ...S.form,
    topic: S.form.topics.length ? S.form.topics.join(", ") : S.form.topic,
    roles: S.form.roles.join("\n"),
    title_keywords: S.form.title_keywords.join(","),
    skip_portals: S.form.skip_portals.join(","),
  });

  function watchRun() { if (!S.pollTimer) S.pollTimer = setInterval(pollRun, 750); pollRun(); }

  async function refreshLive(ended) {
    const el = $("#live"); if (!el) return;
    if (ended) { el.hidden = true; return; }
    const now = Date.now(); if (S._liveBusy || now - (S._liveAt || 0) < 2500) return;
    S._liveBusy = true; S._liveAt = now;
    try {
      const v = await call("live_view");
      if (v && v.ok && $("#live")) { $("#live-img").src = v.image; $("#live-title").textContent = v.title || "Browser"; $("#live-url").textContent = v.url; $("#live").hidden = false; }
    } finally { S._liveBusy = false; }
  }

  async function pollRun() {
    const r = await call("poll", S.run.offset);
    if (!r || r.lines === undefined) return;
    if (r.health) {
      S.health.linkedin_wait = r.health.linkedin_wait || 0; S.health.at = Date.now();
      const was = S.health.gemini && S.health.gemini.status;
      S.health.gemini = r.health.gemini;
      if (was !== (r.health.gemini && r.health.gemini.status)) refreshHealthUi();
    }
    S.run.offset = r.next; S._newLines = r.lines; S.run.lines.push(...r.lines); S.run.counts = r.counts || S.run.counts;
    const was = S.run.running; S.run.running = r.running; S.run.exit = r.exit_code;
    if (Array.isArray(r.applied_rows) && r.applied_rows.length) {
      S.apply.results = r.applied_rows;
    }
    if (S.view === "search" || S.view === "documents" || S.view === "apply") { renderLog(false); renderRunStatus(); }
    if (r.running || was) refreshLive(!r.running);
    if (was && !r.running) {
      clearInterval(S.pollTimer); S.pollTimer = null; renderShell();
      const c = S.run.counts;
      if (S.run.kind === "prepare") {
        toast("Packs prepared.");
        await loadDocuments(S.docs.selectedId);
      } else if (S.run.kind === "apply") {
        toast(r.exit_code === 0 || r.exit_code === null ? "Apply finished: " + plural(c.submitted, "application") + " submitted." : "Apply ended with an error.", r.exit_code ? "bad" : "");
        await loadApply();
        S.apps.rows = null;
      } else {
        toast(r.exit_code === 0 || r.exit_code === null ? "Search finished." : "Search ended with an error.", r.exit_code ? "bad" : "");
        loadSearches();
        S.review.jobs = null; S.review.dropped = null;
        loadPreflight();
      }
      await refreshNextStep();
    }
  }

  /* ── Review screen ───────────────────────────────────────────────────────── */
  async function loadReview() {
    S.review.loading = true;
    if (S.view === "review") renderReview();
    const r = await call("list_jobs", S.review.search || null);
    S.review.jobs = r && r.ok && Array.isArray(r.jobs) ? r.jobs : [];
    await loadPayRange();
    S.review.loading = false;
    if (S.view === "review") renderReview();
  }

  /* ── Wanted pay range (Review) ── */
  const CUR_SYM = { GBP: "£", USD: "$", EUR: "€" };
  async function loadPayRange() { const r = await call("get_pay_range"); S.payRange = r && r.ok ? r : { min: null, max: null, currency: "GBP" }; }
  function payRangeLabel() {
    const r = S.payRange || {}, sym = CUR_SYM[r.currency] || "£", k = (n) => sym + (n >= 1000 && n % 1000 === 0 ? n / 1000 + "k" : Number(n).toLocaleString("en-GB"));
    if (r.min == null && r.max == null) return "Set wanted pay";
    return "Wanted pay: " + (r.min != null && r.max != null ? k(r.min) + "–" + k(r.max) : r.min != null ? k(r.min) + "+" : "up to " + k(r.max));
  }
  async function editPayRange() {
    const r = S.payRange || { min: null, max: null, currency: "GBP" };
    const ok = await dialog({
      title: "Wanted yearly pay", confirm: "Save",
      body: '<p class="help">Yearly pay you want. Each posting is tagged Below, Within or Above this range. Day, hour and month rates are converted to a year (260 days, 1,950 hours). Leave a box empty for no limit.</p>' +
        '<div class="grid2"><select class="select" id="pr-cur" aria-label="Currency">' + ["GBP", "USD", "EUR"].map((c) => '<option value="' + c + '"' + (r.currency === c ? " selected" : "") + ">" + c + "</option>").join("") + "</select>" +
        '<span></span><input class="input" id="pr-min" inputmode="numeric" placeholder="Minimum, e.g. 35000" aria-label="Minimum yearly pay" value="' + esc(r.min == null ? "" : r.min) + '">' +
        '<input class="input" id="pr-max" inputmode="numeric" placeholder="Maximum, e.g. 45000" aria-label="Maximum yearly pay" value="' + esc(r.max == null ? "" : r.max) + '"></div>',
      collect: (w) => ({ min: $("#pr-min", w).value, max: $("#pr-max", w).value, cur: $("#pr-cur", w).value }),
    });
    if (!ok) return;
    const res = await call("save_pay_range", ok.min, ok.max, ok.cur);
    if (res && res.ok) { toast("Wanted pay saved."); await loadReview(); } else toast((res && res.error) || "Could not save.", "bad");
  }
  const payTagHtml = (j) => (j.pay_tag ? " " + badge(j.pay_tag, j.pay_tag === "Below" ? "warn" : j.pay_tag === "Within" ? "good" : "accent") : "");

  function loadReviewPrefs() {
    try { const p = JSON.parse(localStorage.getItem("jf.review") || "{}"); return { filter: p.filter || "all", sort: p.sort && p.sort.key ? p.sort : { key: "", dir: "desc" }, platform: p.platform || "" }; }
    catch (_) { return {}; }
  }
  function saveReviewPrefs() { const r = S.review; try { localStorage.setItem("jf.review", JSON.stringify({ filter: r.filter, sort: r.sort, platform: r.platform })); } catch (_) {} }
  /* Days until the closing date (whole days, local); null when there is none. */
  function daysToClose(j) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(j.closing || ""); if (!m) return null;
    const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])), now = new Date(); now.setHours(0, 0, 0, 0);
    return Math.round((d - now) / 86400000);
  }
  const SORTERS = {
    company: (a, b) => a.company.localeCompare(b.company),
    platform: (a, b) => (a.platform || "").localeCompare(b.platform || ""),
    fit: (a, b) => (Number(a.fit) || 0) - (Number(b.fit) || 0),
    pay: (a, b) => (a.pay_year || 0) - (b.pay_year || 0),
    closing: (a, b) => (a.closing || "9999").localeCompare(b.closing || "9999"),
  };
  async function loadDropped() {
    const r = await call("list_dropped", S.review.search || null);
    S.review.dropped = r && r.ok ? r : { counts: {}, labels: {}, dropped: [] };
    if (S.view === "review") renderReview();
  }
  function droppedHtml() {
    const d = S.review.dropped;
    if (!d) return "";
    const total = (d.dropped || []).length;
    const parts = Object.keys(d.counts || {}).map((k) => esc(d.counts[k]) + " " + esc(((d.labels || {})[k] || k)).toLowerCase());
    const summary = total ? "Last scan dropped " + total + " posting" + (total === 1 ? "" : "s") + (parts.length ? ": " + parts.join(", ") : "") + "." : "";
    if (!total) return "";
    let list = "";
    if (S.review.showDropped) {
      list = '<div class="table-wrap"><table><thead><tr><th>Job</th><th>Why</th><th>Source</th></tr></thead><tbody>' +
        d.dropped.slice(0, 500).map((j) => '<tr><td class="job"><div class="co">' + esc(j.company) + '</div><div class="ro">' + esc(j.title) + "</div></td><td>" + badge((d.labels || {})[j.reason] || j.reason, "") + ' <span class="src">' + esc(j.why) + '</span></td><td class="num">' + esc(j.source) + "</td></tr>").join("") +
        "</tbody></table></div>";
    }
    return '<div class="dropped-card" id="dropped-card"><div class="row-between" style="padding:10px 16px"><span id="dropped-summary">' + summary + '</span><button class="btn quiet" data-act="toggle-dropped">' + (S.review.showDropped ? "Hide dropped" : "Show dropped") + "</button></div>" + list + "</div>";
  }

  function filteredReviewJobs() {
    const rv = S.review;
    let jobs = rv.jobs || [];
    if (rv.platform) jobs = jobs.filter((j) => (j.platform || "") === rv.platform);
    if (rv.filter === "pending") jobs = jobs.filter((j) => !j.approved);
    else if (rv.filter === "approved") jobs = jobs.filter((j) => j.approved);
    if (rv.terms === "watch") jobs = jobs.filter((j) => j.watch);
    else if (rv.terms === "nosponsor") jobs = jobs.filter((j) => j.sponsorship !== "No sponsorship");
    else if (rv.terms === "sponsor") jobs = jobs.filter((j) => j.sponsorship === "Sponsorship offered" || j.uk_sponsor === "Yes");
    else if (rv.terms === "salary") jobs = jobs.filter((j) => j.salary);
    else if (rv.terms === "paybelow") jobs = jobs.filter((j) => j.pay_tag === "Below");
    else if (rv.terms === "paywithin") jobs = jobs.filter((j) => j.pay_tag === "Within");
    else if (rv.terms === "payunknown") jobs = jobs.filter((j) => !j.pay_tag);
    const q = rv.query.trim().toLowerCase();
    if (q) jobs = jobs.filter((j) => (j.company + " " + j.role + " " + j.level + " " + (j.platform || "")).toLowerCase().includes(q));
    if (rv.sort.key && SORTERS[rv.sort.key]) { const f = SORTERS[rv.sort.key], dir = rv.sort.dir === "asc" ? 1 : -1; jobs = jobs.slice().sort((a, b) => dir * f(a, b)); }
    if (rv.sort.key === "pay") jobs = jobs.filter((j) => j.pay_year != null).concat(jobs.filter((j) => j.pay_year == null));   // unknown pay always last
    return jobs;
  }

  function platformSelectHtml() {
    const names = [...new Set((S.review.jobs || []).map((j) => j.platform).filter(Boolean))].sort();
    if (!names.length) return "";
    return '<select class="select" id="rev-platform" aria-label="Filter by platform" style="width:auto;min-width:130px"><option value="">All platforms</option>' +
      names.map((n) => '<option value="' + esc(n) + '"' + (S.review.platform === n ? " selected" : "") + ">" + esc(n) + "</option>").join("") + "</select>";
  }
  function sortTh(key, label) {
    const cur = S.review.sort.key === key, arrow = cur ? (S.review.sort.dir === "asc" ? " ▲" : " ▼") : "";
    return '<th scope="col" aria-sort="' + (cur ? (S.review.sort.dir === "asc" ? "ascending" : "descending") : "none") + '"><button type="button" class="th-sort" data-rev-sort="' + key + '" aria-label="Sort by ' + label + '">' + label + arrow + "</button></th>";
  }

  function renderReview() {
    const rv = S.review;
    const total = rv.jobs ? rv.jobs.length : 0;
    const approvedCount = rv.jobs ? rv.jobs.filter((j) => j.approved).length : 0;
    const searchSel = S.searches.length
      ? '<select class="select" id="rev-search" aria-label="Select search" style="width:auto;min-width:150px">' +
        '<option value="">Current search</option>' +
        S.searches.map((s) => '<option value="' + esc(s.name) + '"' + (rv.search === s.name ? " selected" : "") + ">" + esc(s.name) + " (" + s.jobs + ")</option>").join("") +
        "</select>"
      : "";
    const actions = searchSel +
      '<div style="display:flex;align-items:center;gap:6px"><input class="input num inline-num" id="rev-min-ats" type="number" min="0" max="100" value="' + esc(rv.minAts) + '" aria-label="Minimum ATS percent">' +
      '<button class="btn primary" data-act="approve-min">Approve ≥ ' + esc(rv.minAts) + "%</button></div>";

    $("#view").innerHTML = head("Review", rv.jobs ? plural(total, "job") + " · " + approvedCount + " approved" : "Loading…", actions) +
      nextBannerHtml() + '<div id="health-slot">' + geminiBannerHtml() + "</div>" +
      '<div class="scroll"><div class="stack wide"><section class="card">' +
      '<div class="toolbar">' +
        '<div class="search">' + icon("search") + '<input class="input" id="rev-q" type="search" placeholder="Filter company or role" value="' + esc(rv.query) + '" aria-label="Filter jobs"></div>' +
        '<div class="seg" role="group" aria-label="Filter">' +
          [["all", "All"], ["pending", "Pending"], ["approved", "Approved"]].map(([v, l]) => '<button type="button" data-rev-filter="' + v + '" aria-pressed="' + (rv.filter === v) + '">' + l + "</button>").join("") +
        "</div>" +
        platformSelectHtml() +
        '<select class="select" id="rev-terms" aria-label="Pay and sponsorship filter" style="width:auto">' +
          [["", "Any pay or visa"], ["watch", "Watchlist companies"], ["nosponsor", "Hide 'No sponsorship'"], ["sponsor", "Sponsors only"], ["salary", "Pay stated"], ["paybelow", "Pay below my range"], ["paywithin", "Pay within my range"], ["payunknown", "Pay unknown"]].map(([v, l]) => '<option value="' + v + '"' + (rv.terms === v ? " selected" : "") + ">" + l + "</option>").join("") + "</select>" +
        '<div style="margin-left:auto;display:flex;gap:8px">' +
          '<button class="btn quiet" data-act="pay-range" title="Your wanted yearly pay. Postings are tagged Below, Within or Above it.">' + esc(payRangeLabel()) + "</button>" +
          '<button class="btn quiet" data-act="export-jobs" title="Save this list as a CSV in Downloads">Export CSV</button>' +
          '<button class="btn quiet" data-act="bulk-approve" title="Approve every pending job on one platform and/or only Core matches">Bulk approve…</button>' +
          (rv.selected.size ? '<span class="sel-count" role="status">' + rv.selected.size + ' selected</span><button class="btn" data-act="approve-selected">Approve</button><button class="btn" data-act="revoke-selected">Revoke</button>' : "") +
        "</div>" +
      "</div>" +
      bulkUndoHtml() + droppedHtml() +
      '<div id="rev-body"></div></section></div></div>';
    renderReviewBody();
  }

  function renderReviewBody() {
    const body = $("#rev-body"); if (!body) return;
    const rv = S.review;
    if (rv.loading || rv.jobs === null) {
      body.innerHTML = '<div class="card-pad">' + [1, 2, 3, 4].map(() => '<div class="skeleton" style="margin:14px 0"></div>').join("") + "</div>";
      return;
    }
    if (!rv.jobs.length) {
      body.innerHTML = '<div class="empty-state">' + icon("search") + '<h3>Nothing scanned yet</h3><p>Run a search first to discover and score jobs.</p><button class="btn primary" data-goto="search" style="margin-top:8px">Go to Search</button></div>';
      return;
    }
    const jobs = filteredReviewJobs();
    if (!jobs.length) {
      body.innerHTML = '<div class="empty-state">' + icon("search") + "<h3>No matches</h3><p>Try a different search or filter.</p></div>";
      return;
    }
    const allChecked = jobs.length > 0 && jobs.every((j) => rv.selected.has(j.id));
    body.innerHTML = '<div class="table-wrap"><table><thead><tr>' +
      '<th scope="col" class="chk-col"><input type="checkbox" id="rev-all"' + (allChecked ? " checked" : "") + ' aria-label="Select all"></th>' +
      sortTh("company", "Job") + sortTh("platform", "Platform") + '<th scope="col">Match</th>' + sortTh("fit", "Fit") + sortTh("pay", "Pay") + '<th scope="col">Visa</th>' + sortTh("closing", "Closing") + '<th scope="col">Status</th><th scope="col" aria-label="Actions"></th></tr></thead><tbody>' +
      jobs.map((j) => {
        const fit = Number(j.fit) || 0;
        const matchKind = /core/i.test(j.match) ? "accent" : "";
        return '<tr' + (jobs[rv.cursor] === j ? ' class="cursor"' : "") + ">" +
          '<td class="chk-col"><input type="checkbox" data-rev-chk="' + esc(j.id) + '"' + (rv.selected.has(j.id) ? " checked" : "") + ' aria-label="Select ' + esc(j.role) + '"></td>' +
          '<td class="job"><div class="co">' + esc(j.company) + (j.watch ? ' <span title="On your watchlist">★</span>' : "") + '</div><div class="ro">' + esc(j.role) + '<span class="src"> · ' + esc(j.level) + (j.years && j.years !== "not stated" ? " · " + esc(j.years) + " yrs" : "") + "</span></div></td>" +
          '<td class="num">' + (j.platform ? esc(j.platform) : "—") + "</td>" +
          "<td>" + (j.match ? badge(j.match, matchKind) : "—") + "</td>" +
          '<td><span class="score num"><span class="bar"><i style="width:' + Math.min(100, fit) + '%"></i></span>' + fit + "%" + (j.scored_by ? '<span class="src' + (j.scored_by === "AI" ? " ai" : "") + '">' + esc(j.scored_by) + "</span>" : "") + "</span>" +
            (j.scored_reason ? '<div class="why-kw" title="' + esc(j.scored_reason) + '">' + esc(j.scored_by || "Keyword") + ": " + esc(j.scored_reason) + "</div>" : "") + "</td>" +
          '<td class="num pay">' + (j.salary ? esc(j.salary) : "—") + payTagHtml(j) + "</td>" +
          '<td class="visa">' + (j.sponsorship ? badge(j.sponsorship, j.sponsorship === "No sponsorship" ? "warn" : "good") : "") + (j.uk_sponsor === "Yes" ? badge("UK licensed", "good") : "") + (j.sponsorship || j.uk_sponsor === "Yes" ? "" : "—") + "</td>" +
          '<td class="num">' + (j.closing ? esc(j.closing) + (daysToClose(j) !== null && daysToClose(j) >= 0 && daysToClose(j) <= 3 ? " " + badge(daysToClose(j) === 0 ? "Today" : daysToClose(j) + "d left", "warn") : "") : "—") + "</td>" +
          "<td>" + badge(j.approved ? "Approved" : "Pending", j.approved ? "good" : "") + "</td>" +
          '<td class="acts">' +
            (j.url ? '<button class="btn quiet" data-url="' + esc(j.url) + '">Open</button>' : "") +
            (j.approved
              ? '<button class="btn quiet" data-revoke-one="' + esc(j.id) + '">Revoke</button>'
              : '<button class="btn quiet" data-approve-one="' + esc(j.id) + '">Approve</button>') +
          "</td></tr>";
      }).join("") +
      '</tbody></table></div><div class="foot">Showing ' + jobs.length + " of " + rv.jobs.length + "</div>";
  }

  /* ── Packs screen ────────────────────────────────────────────────────────── */
  async function loadPacks() {
    S.packs.loading = true;
    if (S.view === "packs") renderPacks();
    const r = await call("list_packs");
    S.packs.list = r && r.ok && Array.isArray(r.packs) ? r.packs : [];
    S.packs.loading = false;
    if (S.view === "packs") renderPacks();
  }

  function packBadge(state) {
    const map = {
      not_started: ["Not started", ""],
      preparing: ["Preparing…", "accent"],
      ready: ["Ready", "good"],
      needs_signoff: ["Needs sign-off", "warn"],
      signed_off: ["Signed off", "good"],
    };
    const [label, kind] = map[state] || [state || "—", ""];
    return badge(label, kind);
  }

  function renderPacks() {
    const pk = S.packs;
    const list = pk.list || [];
    const prepBusy = S.run.running && S.run.kind === "prepare";
    const prepBtn = '<button class="btn primary" data-act="prepare-packs"' + (!list.length || prepBusy ? " disabled" : "") + ">" +
      icon("play") + (pk.selected.size ? "Prepare selected (" + pk.selected.size + ")" : "Prepare packs") + "</button>";

    const progressCard = (prepBusy || (S.run.started && S.run.kind === "prepare"))
      ? '<section class="card card-pad"><div class="status-line"><span class="dot" id="run-dot"></span><span class="state" id="run-state"></span><span class="detail" id="run-detail"></span></div>' +
        '<div class="progress" id="run-bar"><i></i></div>' +
        '<div class="log-wrap"><div class="log" id="log" style="height:140px" role="log" aria-label="Pack log" tabindex="0"></div></div></section>'
      : "";

    $("#view").innerHTML = head("Packs", pk.list ? plural(list.length, "approved job") : "Loading…", prepBtn) +
      nextBannerHtml() +
      '<div class="scroll"><div class="stack">' + progressCard + '<section class="card"><div id="pk-body"></div></section></div></div>';
    renderPacksBody();
    if (progressCard) { renderRunStatus(); renderLog(true); }
  }

  function renderPacksBody() {
    const body = $("#pk-body"); if (!body) return;
    const pk = S.packs;
    if (pk.loading || pk.list === null) {
      body.innerHTML = '<div class="card-pad">' + [1, 2, 3].map(() => '<div class="skeleton" style="margin:14px 0"></div>').join("") + "</div>";
      return;
    }
    if (!pk.list.length) {
      body.innerHTML = '<div class="empty-state">' + icon("folder") + '<h3>Nothing approved yet</h3><p>Approve jobs on the Review tab first, then prepare their tailored CV and review checklist here.</p><button class="btn primary" data-goto="review" style="margin-top:8px">Review jobs</button></div>';
      return;
    }
    const allChecked = pk.list.every((p) => pk.selected.has(p.id));
    body.innerHTML = '<div class="table-wrap"><table><thead><tr>' +
      '<th class="chk-col"><input type="checkbox" id="pk-all"' + (allChecked ? " checked" : "") + ' aria-label="Select all packs"></th>' +
      '<th>Job</th><th>State</th><th>Error</th><th aria-label="Actions"></th></tr></thead><tbody>' +
      pk.list.map((p) => "<tr>" +
        '<td class="chk-col"><input type="checkbox" data-pk-chk="' + esc(p.id) + '"' + (pk.selected.has(p.id) ? " checked" : "") + ' aria-label="Select ' + esc(p.role) + '"></td>' +
        '<td class="job"><div class="co">' + esc(p.company) + '</div><div class="ro">' + esc(p.role) + '<span class="src"> · #' + esc(p.id) + "</span></div></td>" +
        "<td>" + packBadge(p.state) + (p.cv_edited ? ' <span class="badge warn" title="Uses your hand-edited LaTeX PDF">Hand-edited CV</span>' : "") + "</td>" +
        '<td style="color:var(--bad);font-size:12px">' + (p.error ? esc(p.error) : "—") + "</td>" +
        '<td class="acts">' +
          (p.state === "not_started" || p.error ? '<button class="btn quiet" data-prep-one="' + esc(p.id) + '">Prepare</button>' : "") +
          (p.state !== "not_started" && p.state !== "preparing" ? '<button class="btn quiet" data-view-doc="' + esc(p.id) + '">View documents</button>' : "") +
        "</td></tr>").join("") +
      "</tbody></table></div>";
  }

  /* ── Documents screen (approved jobs: prepare, inspect, edit & sign off) ──── */
  async function loadDocuments(selectId) {
    const r = await call("list_packs");
    const all = r && r.ok && Array.isArray(r.packs) ? r.packs : [];
    S.docs.packs = all;
    if (selectId && all.some((p) => p.id === selectId)) S.docs.selectedId = selectId;
    else if (!S.docs.selectedId || !all.some((p) => p.id === S.docs.selectedId)) {
      const need = all.find((p) => p.state === "needs_signoff" || p.state === "ready");
      const prep = all.find((p) => p.state !== "not_started" && p.state !== "preparing");
      S.docs.selectedId = (need || prep || all[0] || {}).id || null;
    }
    const sel = all.find((p) => p.id === S.docs.selectedId);
    if (sel && sel.state !== "not_started" && sel.state !== "preparing") {
      await loadPackDocs(sel.id);
    } else {
      S.docs.data = null;
      if (S.view === "documents") renderDocuments();
    }
  }

  async function loadPackDocs(id) {
    S.docs.loading = true;
    if (S.view === "documents") renderDocuments();
    const r = await call("pack_documents", id);
    S.docs.extra = null;
    S.docs.data = r && r.ok ? r : null;
    const gp = await call("check_resume_gaps");
    S.docs.gaps = gp && gp.ok && gp.has_resume ? { numbers: gp.numbers || [], names: gp.names || [] } : null;
    const cf = await call("list_confirmed_experience");
    S.docs.confirmed = cf && cf.ok ? cf.items || [] : [];
    S.docs.loading = false;
    if (S.view === "documents") renderDocuments();
  }

  /* per-pack extras: comparison, letter tones, interview prep, interview slot */
  function xtra(id) {
    if (!S.docs.extra || S.docs.extra.id !== id) S.docs.extra = { id: id };
    return S.docs.extra;
  }
  async function loadDocExtra(id, tab) {
    const x = xtra(id);
    if (tab === "compare" && !x.compare) { x.compare = await call("compare_pack_cv", id); }
    else if (tab === "prep" && !x.prep) {
      x.prep = await call("interview_prep", id);
      const sl = await call("list_interview_slots");
      x.slot = sl && sl.ok ? (sl.slots || []).find((z) => String(z.job_id) === String(id)) || null : null;
    } else if (tab === "cover" && !x.variants) {
      const v = await call("list_letter_variants", id);
      x.variants = v && v.ok ? v.variants || [] : [];
    } else return;
    if (S.view === "documents" && S.docs.selectedId === id) renderDocuments();
  }

  function renderDocuments() {
    const d = S.docs;
    const packs = d.packs;
    const prepBusy = S.run.running && S.run.kind === "prepare";
    const unprepped = (packs || []).filter((p) => p.state === "not_started");
    const needsSignoff = (packs || []).filter((p) => p.state === "needs_signoff" || p.state === "ready");
    const signoffAllBtn = needsSignoff.length
      ? '<button class="btn" data-act="signoff-ready"' + (prepBusy ? " disabled" : "") + ">" + icon("check") + "Sign off all ready (" + needsSignoff.length + ")</button>"
      : "";
    const prepBtn = '<div style="display:flex;gap:8px;align-items:center">' + signoffAllBtn +
      '<button class="btn" data-act="export-calendar" title="Closing dates and interview slots, saved to Downloads">Export calendar</button>' +
      '<button class="btn primary" data-act="prepare-packs"' + (!(packs && packs.length) || prepBusy ? " disabled" : "") + ">" +
      icon("play") + (S.packs.selected.size ? "Prepare selected (" + S.packs.selected.size + ")" : unprepped.length ? "Prepare packs (" + unprepped.length + ")" : "Prepare all") + "</button></div>";
    const progressCard = (prepBusy || (S.run.started && S.run.kind === "prepare"))
      ? '<section class="card card-pad"><div class="status-line"><span class="dot" id="run-dot"></span><span class="state" id="run-state"></span><span class="detail" id="run-detail"></span></div>' +
        '<div class="progress" id="run-bar"><i></i></div>' +
        '<div class="log-wrap"><div class="log" id="log" style="height:140px" role="log" aria-label="Pack log" tabindex="0"></div></div></section>'
      : "";

    let bodyHtml = "";
    if (!packs) {
      bodyHtml = '<section class="card card-pad">' + [1, 2, 3].map(() => '<div class="skeleton" style="margin:14px 0"></div>').join("") + "</section>";
    } else if (!packs.length) {
      bodyHtml = '<section class="card"><div class="empty-state">' + icon("logo") + '<h3>No approved jobs yet</h3><p>Approve jobs on the Review tab first, then prepare and inspect their tailored CV and cover letter here.</p><button class="btn primary" data-goto="review" style="margin-top:8px">Go to Review</button></div></section>';
    } else {
      const sel = packs.find((p) => p.id === d.selectedId) || packs[0];
      const isUnprepared = sel && (sel.state === "not_started" || sel.state === "preparing");
      const doc = d.data;
      const isSigned = sel && sel.state === "signed_off";
      const signoffBlocked = doc && doc.signoff_allowed === false;
      const tabs = [["review", "REVIEW.md"], ["evidence", "Evidence & Risk"], ["compare", "Compare to master"], ["diff", "Diff & Revert"], ["cover", "Cover Letter"], ["prep", "Interview prep"], ["fit", "Fit Analysis"], ["cv", "Tailored CV"]];
      let content = "";
      if (isUnprepared) {
        content = '<div style="padding:36px 20px;text-align:center">' +
          '<h3 style="margin:0 0 6px;font-size:15px">Pack not prepared yet</h3>' +
          '<p class="help" style="margin:0 0 14px">Click Prepare this pack to tailor the 1-page CV, fit analysis, and cover letter for this job.</p>' +
          '<div style="display:flex;gap:8px;justify-content:center">' +
          '<button class="btn primary" data-prep-one="' + esc(sel.id) + '"' + (prepBusy ? " disabled" : "") + '>' + icon("play") + "Prepare this pack</button>" +
          '<button class="btn" data-act="revoke-pack" data-id="' + esc(sel.id) + '">Revoke</button></div></div>';
      } else if (d.loading) {
        content = '<div class="skeleton" style="margin:12px 0"></div><div class="skeleton" style="margin:12px 0;width:70%"></div>';
      } else if (!doc) {
        content = '<p class="help">Could not load pack documents.</p>';
      } else if (d.tab === "review") {
        content = '<div class="doc-md">' + renderMarkdown(doc.review_md) + "</div>";
      } else if (d.tab === "evidence") {
        const ev = doc.evidence_panel || {};
        const sc = doc.scores || {};
        const scoreHtml = '<div class="score-strip">' +
          '<span class="score-pill">Master score: <strong>' + esc(sc.master_score ?? "—") + "</strong></span>" +
          '<span class="score-pill">Tailored score: <strong>' + esc(sc.tailored_score ?? "—") + "</strong></span>" +
          '<span class="score-pill">Keywords: <strong>' + esc(sc.coverage_before ?? "—") + " → " + esc(sc.coverage_after ?? "—") + "</strong></span>" +
          (sc.regression_blocked ? '<span class="score-pill">Regression blocked: <strong>' + esc(sc.regression_blocked) + "</strong></span>" : "") +
          "</div>";
        const flagsHtml = (doc.unresolved_flags && doc.unresolved_flags.length)
          ? '<div class="flag-banner"><strong>Sign-off blocked:</strong> ' + esc(doc.unresolved_flags.join(", ")) + "</div>"
          : "";
        const evCards = [
          ["Keywords Found", ev.keywords_found],
          ["Confirmed by you", ev.keywords_confirmed],
          ["No Evidence (Never Added)", ev.keywords_missing],
          ["Requirements Gap", ev.requirements_gap],
          ["Knockouts", ev.knockouts],
          ["Alias Matches", ev.alias_matches],
          ["Entailment Results", ev.entailment_results],
        ].map(([lbl, items]) => lbl === "No Evidence (Never Added)"
          ? '<div class="ev-card"><h4>' + lbl + '</h4><p class="help">These are not on your CV. If you really have one, say where you used it and it can be listed.</p>' +
            (Array.isArray(items) && items.length ? "<ul>" + items.map((x) => '<li>' + esc(x) + ' <button class="btn quiet" data-act="confirm-skill" data-skill="' + esc(x) + '" data-id="' + esc(sel.id) + '">I have this</button></li>').join("") + "</ul>" : '<span class="help">None</span>') + "</div>"
          : '<div class="ev-card"><h4>' + lbl + "</h4>" +
          (Array.isArray(items) && items.length ? "<ul>" + items.map((x) => "<li>" + esc(x) + "</li>").join("") + "</ul>" : '<span class="help">None</span>') +
          "</div>").join("");
        const mine = (S.docs.confirmed || []).length
          ? '<div class="ev-card"><h4>Skills you confirmed (all CVs)</h4><ul>' + S.docs.confirmed.map((c) => "<li><strong>" + esc(c.skill) + "</strong> <span class=\"help\">" + esc(c.evidence) + "</span> " +
              '<button class="btn quiet" data-act="unconfirm-skill" data-skill="' + esc(c.skill) + '" data-id="' + esc(sel.id) + '">Remove</button></li>').join("") + "</ul></div>" : "";
        const g = S.docs.gaps;
        const gapHtml = g && (g.numbers.length || g.names.length)
          ? '<div class="flag-banner"><strong>Your resume file has facts that are missing from your CV data:</strong> ' + esc(g.numbers.concat(g.names).slice(0, 12).join(", ")) +
            '. Add them to your profile (Settings, Build profile from resume) or they will not appear on any CV.</div>' : "";
        content = gapHtml + scoreHtml + flagsHtml + '<div class="evidence-grid">' + evCards + mine + "</div>";
      } else if (d.tab === "diff") {
        const chgs = doc.changes || [];
        content = chgs.length
          ? '<div class="diff-list">' + chgs.map((c) => '<div class="diff-card">' +
              '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px">' +
              '<strong>' + esc(c.section || "change") + " — " + esc(c.reason || "") + "</strong>" +
              (c.reverted
                ? '<span class="badge">Reverted</span>'
                : '<button class="btn" data-act="revert-change" data-id="' + esc(sel.id) + '" data-chg="' + esc(c.id) + '">Revert</button>') +
              '</div><div class="diff-grid"><div class="diff-col"><div class="help">Master</div>' + esc(c.original || "") + '</div>' +
              '<div class="diff-col"><div class="help">Tailored</div>' + esc(c.new_text || "") + "</div></div></div>").join("") + "</div>"
          : '<p class="help">' + esc(doc.tailoring_message || "No rewrites recorded for this pack.") + "</p>";
      } else if (d.tab === "compare") {
        const cp = xtra(sel.id).compare;
        const mark = {same: "", moved: "moved", changed: "changed", new: "new", dropped: "dropped"};
        content = !cp ? '<div class="skeleton" style="margin:12px 0"></div>' : (cp.ok === false ? '<p class="help">' + esc(cp.error || "Could not compare.") + "</p>" :
          '<div class="cmp"><p class="help cmp-note">' + (cp.change_count ? plural(cp.change_count, "change") + " from your master CV. Nothing here is new information: every line comes from your profile or is a rewording of one." : "The tailored CV is the same as your master CV.") + "</p>" +
          '<div class="diff-card"><strong>Summary</strong>' + (cp.summary.changed ? '<div class="diff-grid"><div class="diff-col"><div class="help">Master</div>' + esc(cp.summary.master) + '</div><div class="diff-col cmp-changed"><div class="help">Tailored</div>' + esc(cp.summary.tailored) + "</div></div>" : '<div class="help">Unchanged</div>') + "</div>" +
          '<div class="diff-card"><strong>Skills</strong>' + (cp.skills.changed ? '<div class="help">Added: ' + esc(cp.skills.added.join(", ") || "none") + " · Removed: " + esc(cp.skills.removed.join(", ") || "none") + "</div>" : '<div class="help">Unchanged</div>') + "</div>" +
          cp.roles.map((r) => '<div class="diff-card"><strong>' + esc(r.role) + " @ " + esc(r.company) + "</strong><ul>" + r.bullets.map((b) =>
            '<li class="cmp-row cmp-' + b.status + '"><span class="cmp-tag">' + (mark[b.status] ? esc(mark[b.status]) : "") + '</span><div class="cmp-body"><div class="cmp-text">' + esc(b.text) + "</div>" + (b.was ? '<div class="cmp-was">was: ' + esc(b.was) + "</div>" : "") + "</div></li>").join("") + "</ul></div>").join("") + "</div>");
      } else if (d.tab === "prep") {
        const pr = xtra(sel.id).prep;
        const sl = xtra(sel.id).slot;
        content = '<div class="prep"><form class="slot-form" data-slot-form="' + esc(sel.id) + '">' +
          '<div class="slot-title">Interview slot</div><div class="slot-fields">' +
          '<div class="field"><label for="slot-day">Date</label><input class="input" id="slot-day" type="date" value="' + esc(sl ? sl.date : "") + '"></div>' +
          '<div class="field"><label for="slot-time">Time</label><input class="input" id="slot-time" type="time" value="' + esc(sl ? sl.time : "") + '"></div>' +
          '<div class="field slot-note"><label for="slot-note">Note</label><input class="input" id="slot-note" placeholder="Optional" value="' + esc(sl ? sl.note : "") + '"></div>' +
          '<button class="btn" type="submit">Save slot</button></div></form>' +
          (!pr ? '<div class="skeleton" style="margin:12px 0"></div>' : pr.ok === false ? '<p class="help">' + esc(pr.error || "Could not build prep.") + "</p>" :
            '<p class="help prep-note">Questions come from the posting. Notes are lines from your CV or skills you confirmed, copied as written. Gaps are never turned into claims.</p>' +
            '<ol class="prep-list">' + pr.questions.map((q) => '<li class="prep-q prep-' + esc(q.basis || "cv") + '"><div class="prep-qt">' + esc(q.q) + '</div><div class="prep-n"><span class="prep-tag">' +
              (q.basis === "gap" ? "No evidence" : q.basis === "confirmed" ? "You confirmed" : "From your CV") + "</span>" + esc(q.note) + "</div></li>").join("") + "</ol>") + "</div>";
      } else if (d.tab === "cover") {
        const vs = xtra(sel.id).variants || [];
        const varHtml = '<div class="cl-variants"><div class="tone-bar"><strong>Other tones</strong>' +
          '<button class="btn" data-act="letter-variants" data-id="' + esc(sel.id) + '"' + (xtra(sel.id).busy ? " disabled" : "") + ">" + (xtra(sel.id).busy ? "Writing, about a minute…" : vs.length ? "Write again" : "Write 3 tones") + "</button></div>" +
          vs.map((v) => '<article class="tone-card"><header class="tone-head"><div><strong>' + esc(v.label) + "</strong>" +
            (v.warnings && v.warnings.length ? ' <span class="tone-warn" title="' + esc(v.warnings.join(" ")) + '">' + esc(v.warnings.join(" ")) + "</span>" : "") + "</div>" +
            '<button class="btn primary" data-act="letter-pick" data-id="' + esc(sel.id) + '" data-variant="' + esc(v.key) + '">Use this one</button></header>' +
            '<div class="doc-pre tone-text">' + esc(v.text) + "</div></article>").join("") + "</div>";
        content = (doc.cover_letter
          ? '<div class="doc-pre">' + esc(doc.cover_letter) + "</div>"
          : '<p class="help">' + esc(doc.cover_letter_message || "Cover letter has not been generated yet.") + "</p>") + varHtml;
      } else if (d.tab === "fit") {
        content = '<div class="doc-md">' + renderMarkdown(doc.fit || "No fit analysis recorded.") + "</div>";
      } else if (d.tab === "cv") {
        const cj = doc.cv_json;
        const editorHtml = cj ? '<details class="disclosure" style="margin-bottom:12px"><summary>' + icon("chevron") + 'Edit summary &amp; bullets (cv.json)</summary><div class="inner">' +
          '<div class="field"><label for="cv-sum">Professional Summary</label><textarea class="input" id="cv-sum" rows="3">' + esc(cj.summary || "") + '</textarea></div>' +
          (cj.experience || []).map((ex, idx) => '<div class="field"><label>' + esc((ex.role || "") + " @ " + (ex.company || "")) + ' (one bullet per line)</label><textarea class="input" data-cv-exp="' + idx + '" rows="3">' + esc((ex.description || []).join("\n")) + '</textarea></div>').join("") +
          '<div><button class="btn primary" data-act="save-cv-json" data-id="' + esc(sel.id) + '">Save &amp; Re-render PDF</button></div></div></details>' : "";
        const lt = S.docs.latex && S.docs.latex.id === sel.id ? S.docs.latex : null;
        const latexHtml = '<details class="disclosure" style="margin-bottom:12px"' + (lt ? " open" : "") + '><summary>' + icon("chevron") + 'LaTeX source (advanced): edit, compile, preview</summary><div class="inner">' +
          (!lt ? '<p class="help">Opens the CV as LaTeX in your resume style. You can change any line, compile it and use that PDF for applications.</p><div><button class="btn" data-act="latex-open" data-id="' + esc(sel.id) + '">Open LaTeX</button></div>'
            : (lt.error ? '<div class="banner bad" role="alert">' + esc(lt.error) + "</div>" : "") +
              (lt.available === false ? '<p class="help">LaTeX is not installed on this computer, so it cannot be compiled. The standard CV keeps working.</p>' : "") +
              '<textarea class="input" id="cv-tex" spellcheck="false" rows="16" style="font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px;white-space:pre">' + esc(lt.tex || "") + "</textarea>" +
              '<div style="display:flex;gap:8px;flex-wrap:wrap;margin:8px 0">' +
                '<button class="btn primary" data-act="latex-compile" data-id="' + esc(sel.id) + '"' + (lt.busy ? " disabled" : "") + ">" + (lt.busy ? "Compiling…" : "Compile preview") + "</button>" +
                '<button class="btn" data-act="latex-use" data-id="' + esc(sel.id) + '"' + (lt.pages && lt.pages.length ? "" : " disabled") + ">Use this PDF for applications</button>" +
                (lt.in_use ? '<button class="btn" data-act="latex-use-standard" data-id="' + esc(sel.id) + '">Use the standard CV again</button>' : "") +
                '<button class="btn quiet" data-act="latex-reset" data-id="' + esc(sel.id) + '">Reset to generated</button>' +
                (lt.in_use ? '<span class="badge">Used for applications</span>' : "") + "</div>" +
              '<div id="latex-out">' + latexOutHtml(lt) + "</div>") +
          "</div></details>";
        content = '<div class="doc-path" style="display:flex;align-items:center;justify-content:space-between;gap:10px"><span>' + esc(doc.cv_pdf || "No cv.pdf path") + '</span>' +
          '<button class="btn primary" data-open-pack="' + esc(sel.id) + ':cv" style="flex:none">' + icon("external") + "Open CV PDF</button></div>" +
          editorHtml + latexHtml +
          (doc.cv_html ? '<iframe title="Tailored CV preview" sandbox="" srcdoc="' + esc(doc.cv_html) + '" style="width:100%;height:520px;border:.5px solid var(--line);border-radius:8px;background:#fff"></iframe>' : "");
      }

      const allChecked = packs.length > 0 && packs.every((p) => S.packs.selected.has(p.id));
      bodyHtml = '<div class="docs-layout">' +
        '<section class="card"><div style="display:flex;align-items:center;gap:8px;padding:8px 12px;border-bottom:.5px solid var(--line);font-size:12px;color:var(--text-2)"><input type="checkbox" id="pk-all"' + (allChecked ? " checked" : "") + ' aria-label="Select all packs"><label for="pk-all" style="cursor:pointer">Select all</label></div><div class="doc-list" role="listbox" aria-label="Approved packs">' +
          packs.map((p) => '<div class="doc-item" style="display:flex;flex-direction:row;align-items:flex-start;gap:8px" role="option" data-doc-sel="' + esc(p.id) + '" aria-selected="' + (sel && sel.id === p.id) + '">' +
            '<input type="checkbox" data-pk-chk="' + esc(p.id) + '"' + (S.packs.selected.has(p.id) ? " checked" : "") + ' aria-label="Select ' + esc(p.role) + '" style="width:auto;margin-top:3px;flex:none">' +
            '<div style="min-width:0;flex:1"><div class="di-role">' + esc(p.role) + '</div><div class="di-co">' + esc(p.company) + '</div><div class="di-tags">' + packBadge(p.state) + (p.cv_edited ? '<span class="badge warn" title="Uses your hand-edited LaTeX PDF">Hand-edited CV</span>' : "") + "</div></div></div>").join("") +
        "</div></section>" +
        '<section class="card doc-viewer">' +
          '<div class="doc-head"><div class="dh-info"><div class="dh-title">' + esc(sel.role) + " @ " + esc(sel.company) + '</div><div class="dh-sub">Pack #' + esc(sel.id) + " · " + (isUnprepared ? "Not prepared yet" : isSigned ? "Signed off for Apply" : "Waiting for your sign-off") + "</div></div>" +
          (isUnprepared ? "" : '<div class="dh-acts">' +
            '<button class="btn ' + (isSigned ? "" : "primary") + '" data-act="signoff-pack" data-id="' + esc(sel.id) + '"' + (isSigned || signoffBlocked ? " disabled" : "") + ' title="' + esc((doc && doc.signoff_blocked_reason) || "") + '">' + icon("check") + (isSigned ? "Signed off" : "Docs OK") + "</button>" +
            '<details class="dh-more"><summary class="btn" aria-label="More actions">More &#9662;</summary><div class="dh-menu">' +
              '<button data-act="redo-pack" data-id="' + esc(sel.id) + '" title="Rebuild from the AI\'s saved answer (same result, picks up profile changes)">Regenerate</button>' +
              '<button data-act="new-draft" data-id="' + esc(sel.id) + '" title="Ask the AI again for a different draft">New draft</button>' +
              '<button class="danger" data-act="revoke-pack" data-id="' + esc(sel.id) + '">Revoke sign-off</button>' +
            "</div></details>" +
          "</div>") + "</div>" +
          (isUnprepared ? "" : '<div class="doc-links"><span>Open</span>' +
            '<button data-open-pack="' + esc(sel.id) + ':cv">CV</button>' +
            (doc && doc.cover_letter ? '<button data-open-pack="' + esc(sel.id) + ':cover">Cover</button>' : "") +
            '<button data-open-pack="' + esc(sel.id) + ':jd">JD</button>' +
            '<button data-open-pack="' + esc(sel.id) + ':review">REVIEW</button></div>') +
          (isUnprepared ? "" : '<div class="doc-tabs" role="tablist">' +
            tabs.map(([k, lbl]) => '<button role="tab" data-doc-tab="' + k + '" aria-selected="' + (d.tab === k) + '">' + lbl + "</button>").join("") +
          "</div>") +
          '<div class="doc-content">' + content + "</div>" +
        "</section></div>";
    }

    $("#view").innerHTML = head("Documents", packs ? plural(packs.length, "approved job") : "Prepare & inspect tailored CVs, cover letters, and checklists.", prepBtn) +
      nextBannerHtml() +
      '<div class="scroll"><div class="stack wide">' + progressCard + bodyHtml + "</div></div>";
    if (progressCard) { renderRunStatus(); renderLog(true); }
  }

  /* ── Apply screen ────────────────────────────────────────────────────────── */
  function applyButton() {
    const busy = S.run.running && S.run.kind === "apply";
    if (busy) return '<button class="btn danger lg" data-act="stop">' + icon("stop") + "Stop<kbd>" + MOD + ".</kbd></button>";
    const dis = !(S.apply.jobs && S.apply.jobs.length) ? " disabled" : "";
    return S.apply.mode === "submit"
      ? '<button class="btn danger lg" data-act="start-apply"' + dis + ">" + icon("play") + "Submit applications</button>"
      : '<button class="btn primary lg" data-act="start-apply"' + dis + ">" + icon("play") + "Preview apply</button>";
  }

  async function loadApply() {
    S.apply.loading = true;
    if (S.view === "apply") renderApply();
    const r = await call("list_ready");
    if (r && r.ok) {
      S.apply.jobs = r.jobs || [];
      S.apply.cap = r.cap || { used: 0, limit: 0 };
    } else {
      S.apply.jobs = [];
    }
    S.apply.loading = false;
    if (S.view === "apply") renderApply();
  }

  function auditOpen() { try { return localStorage.getItem("jf.auditHidden") !== "1"; } catch (_) { return true; } }
  function groundingAuditHtml(rows) {
    if (!rows || !rows.length) return "";
    const open = auditOpen();
    const need = rows.filter((r) => !(r.grounding || {}).verified).length;
    const cardHead = '<div class="card-head audit-card-head"><h2>Grounding audit &amp; form questions</h2><div class="audit-actions">' +
      '<button class="btn quiet" data-act="toggle-audit" aria-expanded="' + open + '" aria-controls="audit-body">' + (open ? "Hide" : "Show") + "</button>" +
      '<button class="btn quiet" data-act="clear-audit">Clear</button></div></div>';
    if (!open) {
      return '<section class="card card-pad">' + cardHead + '<div class="audit-summary">' + esc(plural(rows.length, "job")) + ", " + (need ? need + " need a check" : "all verified") + "</div></section>";
    }
    const openSet = S.apply.openAudit || (S.apply.openAudit = new Set());
    return '<section class="card card-pad">' + cardHead + '<div class="audit-list" id="audit-body">' +
      rows.map((r, i) => {
        const g = r.grounding || {};
        const qs = r.questions || [];
        const isOpen = openSet.has(i);
        const rowHead = '<button class="audit-toggle" data-act="toggle-audit-job" data-audit-job="' + i + '" aria-expanded="' + isOpen + '">' +
          '<span class="audit-chev" aria-hidden="true">' + (isOpen ? "▾" : "▸") + "</span><b>" + esc(r.role) + " @ " + esc(r.company) + "</b>" +
          badge(g.verified ? "Verified" : "Needs check", g.verified ? "good" : "warn") +
          '<span class="num" style="font-size:12px;color:var(--text-2)">' + (g.answered_from_profile || 0) + " answered from profile</span></button>";
        const body = isOpen ? '<div class="audit-meta">' +
            (g.no_data && g.no_data.length ? "<span>No data: " + esc(g.no_data.join(", ")) + "</span>" : "") +
            (g.stopped && g.stopped.length ? "<span>Stopped: " + esc(g.stopped.join(", ")) + "</span>" : "") +
            (g.ungrounded && g.ungrounded.length ? '<span style="color:var(--bad)">Ungrounded: ' + esc(g.ungrounded.join(", ")) + "</span>" : "") +
          "</div>" +
          (qs.length ? '<ul class="audit-qs">' + qs.map((q) => { const text = typeof q === "string" ? q : (q && q.question) || ""; return text ? "<li>" + esc(text) + (q && q.answer ? " <b>→</b> " + esc(q.answer) : "") + "</li>" : ""; }).join("") + "</ul>" : "") : "";
        return '<div class="audit-card">' + rowHead + body + "</div>";
      }).join("") + "</div></section>";
  }

  function renderApply() {
    const ap = S.apply;
    const jobs = ap.jobs;
    const cap = ap.cap || { used: 0, limit: 0 };
    const pct = cap.limit ? Math.min(100, Math.round((cap.used / cap.limit) * 100)) : 0;

    let queueHtml = "";
    if (ap.loading || jobs === null) {
      queueHtml = '<div class="card-pad">' + [1, 2, 3].map(() => '<div class="skeleton" style="margin:14px 0"></div>').join("") + "</div>";
    } else if (!jobs.length) {
      queueHtml = '<div class="empty-state">' + icon("play") + '<h3>Nothing signed off yet</h3><p>Only packs marked Docs OK appear here. Review and sign off a pack first.</p><button class="btn primary" data-goto="documents" style="margin-top:8px">Review documents</button></div>';
    } else {
      queueHtml = '<div class="table-wrap"><table><thead><tr><th>Job</th><th>Fit</th><th>Closing</th><th aria-label="Open"></th></tr></thead><tbody>' +
        jobs.map((j) => '<tr><td class="job"><div class="co">' + esc(j.company) + '</div><div class="ro">' + esc(j.role) + "</div></td>" +
          '<td><span class="score num"><span class="bar"><i style="width:' + Math.min(100, Number(j.fit) || 0) + '%"></i></span>' + (Number(j.fit) || 0) + "%</span></td>" +
          '<td class="num">' + (j.closing ? esc(j.closing) : "—") + "</td>" +
          '<td class="acts">' + (j.url ? '<button class="btn quiet" data-url="' + esc(j.url) + '">Open</button>' : "") + "</td></tr>").join("") +
        "</tbody></table></div>";
    }

    const inf = S.info || {};
    const preflightHtml = '<div class="score-strip" style="margin-bottom:4px">' +
      '<span class="score-pill">Ready: <strong>' + esc(jobs ? plural(jobs.length, "pack") : "—") + "</strong></span>" +
      '<span class="score-pill">Google session: <strong>' + (inf.session && inf.session.signed_in ? "Active" : "Sign-in needed") + "</strong></span>" +
      '<span class="score-pill">Chrome dock: <strong>' + (inf.app_prefs && inf.app_prefs.dock_browser ? "On" : "Off") + "</strong></span>" +
      '<span class="score-pill">Daily cap: <strong>' + (cap.limit ? cap.used + "/" + cap.limit : "no limit") + "</strong></span>" +
      "</div>";

    $("#view").innerHTML = head("Apply", (jobs ? plural(jobs.length, "signed-off job") : "Loading…") + (cap.limit ? " · Daily cap " + cap.used + "/" + cap.limit : " · " + cap.used + " applied today"), '<span id="run-btn">' + applyButton() + "</span>") +
      nextBannerHtml() +
      '<div class="scroll"><div class="stack wide fill-page">' +
      '<section class="card card-pad form">' +
        preflightHtml +
        '<div class="cap-bar"><span class="label">Daily cap</span><div class="progress"><i style="width:' + pct + '%"></i></div>' +
          '<span class="cap-used"><strong>' + cap.used + "</strong>" + (cap.limit ? " of " + cap.limit : "") + " applied today" + (cap.limit ? "" : " · no limit") + "</span>" +
          '<label class="cap-limit">Limit <input class="input num inline-num" id="ap-cap" type="number" min="0" max="200" placeholder="None" value="' + (cap.limit ? esc(cap.limit) : "") + '" aria-label="Daily cap limit (blank = no limit)"></label></div>' +
        '<div class="cols" style="align-items:center">' +
          '<div class="field"><span class="label">Mode</span><div class="seg real" role="group" aria-label="Apply mode">' +
            '<button type="button" data-apply-mode="preview" aria-pressed="' + (ap.mode === "preview") + '">Preview (stop before Submit)</button>' +
            '<button type="button" class="is-real" data-apply-mode="submit" aria-pressed="' + (ap.mode === "submit") + '">Submit (for real)</button>' +
          "</div></div>" +
          '<div class="two"><div class="field"><label for="ap-limit">Max this run</label><input class="input num" id="ap-limit" type="number" min="1" max="50" value="' + esc(ap.limit) + '"></div>' +
          '<div class="field"><span class="label">Browser</span><label class="row-between" style="font-weight:400;color:var(--text)"><span>Hide while running</span><span class="switch"><input type="checkbox" id="ap-headless"' + (ap.headless ? " checked" : "") + '><i></i></span></label></div></div>' +
        "</div>" +
      "</section>" +
      '<div class="cols fill">' +
        '<section class="card" aria-label="Signed-off queue"><div class="card-head"><h2>Ready to apply</h2><span class="sub">Signed-off jobs only</span></div>' + queueHtml + "</section>" +
        '<section class="card act-card" aria-label="Apply activity"><div class="card-head"><h2>Activity</h2><div class="right"><button class="btn quiet" data-act="copy-log">Copy</button></div></div>' +
          '<div class="card-pad"><div class="status-line"><span class="dot" id="run-dot"></span><span class="state" id="run-state"></span><span class="detail" id="run-detail"></span></div>' +
          '<div class="progress" id="run-bar"><i></i></div>' +
          '<div class="live" id="live" hidden><div class="live-bar"><span class="live-title" id="live-title"></span><span class="live-url" id="live-url"></span></div><img id="live-img" alt="Browser preview"></div>' +
          '<div class="log-wrap"><div class="log" id="log" role="log" aria-label="Apply log" tabindex="0"></div></div></div></section>' +
      "</div>" +
      groundingAuditHtml(ap.results) +
      "</div></div>";
    renderRunStatus(); renderLog(true);
  }

  /* ── Pre-submit summary (rows inside the real-submit confirmation dialog) ── */
  function presubmitListHtml(rows) {
    return '<div class="ps-list" role="list">' + rows.map((r) =>
      '<div class="ps-row" role="listitem"><div class="ps-job"><b>' + esc(r.company) + '</b><span>' + esc(r.role) + "</span></div>" +
      '<div class="ps-chips">' + (r.warnings && r.warnings.length
        ? r.warnings.map((w) => '<span class="badge warn" title="' + esc([].concat(r.ungrounded || [], r.unanswered || []).join("; ")) + '">' + esc(w) + "</span>").join("")
        : '<span class="badge good">Ready</span>') + "</div></div>").join("") + "</div>";
  }

  async function startApply() {
    const ap = S.apply;
    if (!ap.jobs || !ap.jobs.length) { toast("No signed-off jobs ready.", "bad"); return; }
    if (ap.mode === "submit") {
      const ab = S.info && S.info.about_you;
      if (ab && ab.exists && ab.unanswered.some((k) => k === "work_authorization" || k === "requires_sponsorship" || k === "notice_period")) {
        toast("Before applying for real, answer the questions about work rights and your start date.", "bad");
        await openAboutYou(); await refreshInfo();
        const again = S.info && S.info.about_you;
        if (!again || again.unanswered.some((k) => k === "work_authorization" || k === "requires_sponsorship" || k === "notice_period")) return;
      }
      const count = Math.min(ap.jobs.length, Number(ap.limit) || ap.jobs.length);
      const sum = await call("presubmit_summary", { limit: Number(ap.limit) || 5 });   // extra gate: what will go out, per job
      const rows = sum && sum.ok && sum.jobs && sum.jobs.length ? sum.jobs : null;
      const ok = await dialog({
        title: rows ? "Submit " + plural(rows.length, "application") + "?" : "Submit " + plural(count, "application") + "?", icon: "alert", danger: true,
        confirm: rows ? "Submit " + plural(rows.length, "application") : "Submit now",
        body: "<p>The agent will fill in and submit applications using your signed-off CV and cover letter. This cannot be undone.</p>" +
          (rows ? presubmitListHtml(rows) : "") + "<ul>" +
          (rows ? "" : "<li>Queued: <span>" + plural(count, "signed-off job") + "</span></li>") +
          "<li>Daily cap: <span>" + (ap.cap.limit ? ap.cap.used + " of " + ap.cap.limit + " used today" : ap.cap.used + " today, no limit") + "</span></li></ul>",
      });
      if (!ok) return;
    }
    const res = await call("start_apply", { mode: ap.mode, limit: Number(ap.limit) || 5, headless: !!ap.headless });
    if (!res || !res.ok) return;
    Object.assign(S.run, { kind: "apply", running: true, offset: 0, lines: [], exit: null, started: true, counts: { found: ap.jobs.length, position: 0, submitted: 0, needs_review: 0, skipped: 0 } });
    S.stick = true; renderRunStatus(); renderLog(true); renderShell(); watchRun();
  }

  /* ── Applications screen ─────────────────────────────────────────────────── */
  const FILTERS = [["all", "All"], ["applied", "Applied"], ["review", "Needs review"], ["progress", "Replies"], ["closed", "Closed"], ["other", "Other"]];
  const STAGES = [["applied", "I submitted it"], ["replied", "Got a reply"], ["interview", "Interview"], ["offer", "Offer"], ["rejected", "Rejected"], ["skipped", "Skip"]];
  const statusLabel = (s) => ({ applied: "Applied", review: "Needs review" }[statusKind(s)] || (/^(replied|interview|offer|rejected|skipped)/i.test(s) ? s : null) || (/ready|tailored/i.test(s) ? "Ready" : (s || "—")));
  const statusKind = (s) => (/^(replied|interview|offer)/i.test(s) ? "progress" : /^(rejected|skipped)/i.test(s) ? "closed" : /appl|submitted/i.test(s) ? "applied" : /review|fail|unsub/i.test(s) ? "review" : "other");

  async function loadApps(quiet) {
    if (!quiet) { S.apps.loading = true; if (S.view === "apps") renderApps(); }
    const rows = await call("get_results");
    S.apps.rows = Array.isArray(rows) ? rows : []; S.apps.loading = false;
    const dash = await call("get_dashboard"); S.apps.dash = dash && dash.ok ? dash : null;
    renderShell(); if (S.view === "apps") renderApps();
  }
  function filteredApps() {
    const a = S.apps; let rows = a.rows || [];
    if (a.filter !== "all") rows = rows.filter((r) => statusKind(r.status) === a.filter);
    const q = a.query.trim().toLowerCase();
    if (q) rows = rows.filter((r) => (r.company + " " + r.title + " " + r.platform).toLowerCase().includes(q));
    if (a.sort.key) {
      const k = a.sort.key, num = k === "ats";
      rows = [...rows].sort((x, y) => (num ? parseInt(x[k]) - parseInt(y[k]) || 0 : String(x[k]).localeCompare(String(y[k]))) * a.sort.dir);
    }
    return rows;
  }
  function usageNote() {
    const u = S.info && S.info.usage_today; if (!u || !u.tokens) return "";
    const t = u.tokens >= 1e6 ? (u.tokens / 1e6).toFixed(1) + "M" : u.tokens >= 1e3 ? Math.round(u.tokens / 1e3) + "K" : String(u.tokens);
    return " Today: " + t + " AI tokens" + (u.cost ? " (about $" + u.cost.toFixed(2) + ")" : "") + ".";
  }
  function stageSummary() {
    const st = (S.info && S.info.stages) || {}, bits = [];
    if (st.replied) bits.push(st.replied + " replied"); if (st.interview) bits.push(plural(st.interview, "interview")); if (st.offer) bits.push(plural(st.offer, "offer"));
    return bits.length ? " · " + bits.join(", ") : "";
  }
  const shortWeek = (w) => { const d = new Date(w + "T00:00:00"); return d.toLocaleDateString(undefined, { day: "numeric", month: "short" }); };
  function dashHtml() {
    const x = S.apps.dash; if (!x) return "";
    const t = x.funnel.totals, keys = [["found", "Found"], ["approved", "Approved"], ["applied", "Applied"], ["replied", "Replied"], ["interview", "Interview"]];
    const max = Math.max(1, ...x.funnel.weeks.map((w) => Math.max(...keys.map(([k]) => w[k]))));
    const bars = x.funnel.weeks.map((w) => '<div class="fn-wk" title="' + esc(keys.map(([k, l]) => l + " " + w[k]).join(", ")) + '"><div class="fn-bars">' +
      keys.map(([k, l]) => '<i class="fn-' + k + '" style="height:' + Math.round(100 * w[k] / max) + '%"></i>').join("") + "</div><span>" + esc(shortWeek(w.week)) + "</span></div>").join("");
    const rate = (list) => list.length ? "<ul class=\"plain\">" + list.slice(0, 5).map((p) => "<li><strong>" + esc(p.name) + "</strong>: " + p.replies + " of " + p.applied + " replied (" + p.rate + "%)</li>").join("") + "</ul>" : '<p class="help">No applications yet.</p>';
    const pending = x.pending.length ? '<div class="card-pad"><h3>Replies found in your mailbox</h3><p class="help">Check these before they change a status. After ' + x.confirm_first + " confirmed moves, later ones are applied by themselves (" + x.confirmed_moves + " so far).</p>" +
      x.pending.map((p) => '<div class="row-line"><span>' + esc(p.company) + " → <strong>" + esc(p.stage) + "</strong> <span class=\"help\">" + esc(p.subject) + "</span></span>" +
        '<button class="btn" data-mv-url="' + esc(p.url) + '" data-mv-stage="' + esc(p.stage) + '" data-mv-ok="1">Confirm</button><button class="btn quiet" data-mv-url="' + esc(p.url) + '" data-mv-stage="' + esc(p.stage) + '" data-mv-ok="0">Ignore</button></div>').join("") + "</div>" : "";
    const rem = noReplyHtml(x.reminders);
    const nudge = referralNudgeHtml(x.referral_nudges);
    return '<section class="card" aria-label="Funnel"><div class="card-pad"><h3>Last 8 weeks</h3><p class="help">' + keys.map(([k, l]) => l + " " + t[k]).join(" · ") + '</p><div class="fn">' + bars + '</div><div class="fn-key">' +
      keys.map(([k, l]) => '<span><i class="fn-' + k + '"></i>' + l + "</span>").join("") + '</div></div><div class="card-pad"><h3>Which platform replies most</h3>' + rate(x.summary.by_platform) + "<h3>Which level replies most</h3>" + rate(x.summary.by_level) + "</div>" + pending + rem + nudge + "</section>";
  }
  /* ── No reply yet (follow-up reminders). One row per application; nothing is sent from here. ── */
  function noReplyHtml(list) {
    if (!list || !list.length) return "";
    const btn = (act, url, label) => '<button class="btn quiet" data-act="' + act + '" data-nudge-url="' + esc(url) + '">' + label + "</button>";
    return '<div class="card-pad nr"><h3>No reply yet <span class="help">' + list.length + "</span></h3>" + list.slice(0, 8).map((r) =>
      '<div class="row-line"><span><strong>' + esc(r.company) + "</strong> " + esc(r.title) + ' <span class="help">' + r.days + " days</span></span>" +
      btn("nudge-copy", r.url, "Copy draft") + (r.email ? btn("nudge-mail", r.url, "Email") : "") + btn("nudge-snooze", r.url, "Snooze 7 days") + btn("nudge-dismiss", r.url, "Dismiss") + "</div>").join("") +
      (list.length > 8 ? '<p class="help">and ' + (list.length - 8) + " more</p>" : "") + "</div>";
  }
  async function nudgeAct(act, url) {
    if (act === "nudge-snooze") { const r = await call("snooze_followup", url, 7); toast(r && r.ok ? "Snoozed for 7 days." : "Could not snooze.", r && r.ok ? "" : "bad"); await loadApps(true); return; }
    if (act === "nudge-dismiss") { const r = await call("dismiss_followup", url); toast(r && r.ok ? "Dismissed." : "Could not dismiss.", r && r.ok ? "" : "bad"); await loadApps(true); return; }
    const r = await call("nudge_draft", url);
    if (!r || !r.ok) { toast((r && r.error) || "Could not make the draft.", "bad"); return; }
    if (act === "nudge-mail" && r.mailto) { window.open(r.mailto, "_blank"); return; }       // opens the owner's mail app; they press send
    const text = (r.to ? "To: " + r.to + "\n" : "") + "Subject: " + r.subject + "\n\n" + r.body;
    try { await navigator.clipboard.writeText(text); toast("Draft copied. Nothing was sent."); } catch (_) { await dialog({ title: "Follow-up draft", confirm: "Close", infoOnly: true, body: '<textarea class="input" rows="9" readonly>' + esc(text) + "</textarea>" }); }   // clipboard blocked: show it to copy by hand
  }
  /* ── Referral asks ── */
  const REF_STATUSES = [["asked", "Asked"], ["replied", "Replied"], ["referred", "Referred"], ["declined", "Declined"]];
  function referralNudgeHtml(list) {
    if (!list || !list.length) return "";
    return '<div class="card-pad"><h3>Referral follow-ups</h3>' + list.slice(0, 8).map((n) => '<div class="row-line"><span><strong>' + esc(n.name) + "</strong> for " + esc(n.company || "an application") + " " + esc(n.title) +
      ' <span class="help">asked ' + n.days + " days ago, no reply</span></span>" +
      (n.linkedin ? '<a class="btn quiet" href="' + esc(n.linkedin) + '" target="_blank" rel="noopener">LinkedIn</a>' : "") +
      '<button class="btn quiet" data-timeline="' + esc(n.url) + '">Open</button></div>').join("") + "</div>";
  }
  function referralsHtml(url, refs) {
    const list = (refs || []).length ? '<ul class="plain">' + refs.map((c) => "<li>" + (c.linkedin ? '<a href="' + esc(c.linkedin) + '" target="_blank" rel="noopener">' + esc(c.name) + "</a>" : esc(c.name)) + " " +
      badge((REF_STATUSES.find((x) => x[0] === c.status) || ["", c.status])[1], c.status === "referred" ? "good" : c.status === "declined" ? "warn" : "") +
      ' <span class="help">on ' + esc(c.asked_on) + (c.last_follow_up ? " · last follow-up " + esc(c.last_follow_up) : "") + "</span>" +
      ' <button class="btn quiet" data-rm-referral="' + esc(JSON.stringify([url, c.name])) + '">Remove</button></li>').join("") + "</ul>" : '<p class="help">No referral asks yet.</p>';
    return "<h3>Referrals</h3>" + list +
      '<div class="grid2"><input class="input" id="rf-name" placeholder="Who you asked" aria-label="Referral contact name"><input class="input" id="rf-link" placeholder="LinkedIn profile link" aria-label="Referral LinkedIn link">' +
      '<input class="input" id="rf-asked" placeholder="Date asked (YYYY-MM-DD, empty = today)" aria-label="Date asked"><input class="input" id="rf-follow" placeholder="Last follow-up (YYYY-MM-DD)" aria-label="Last follow-up date">' +
      '<select class="select" id="rf-status" aria-label="Referral status">' + REF_STATUSES.map(([v, l]) => '<option value="' + v + '">' + l + "</option>").join("") + "</select></div>" +
      '<p class="help">Fill the referral boxes and press Save to record an ask; fill the contact boxes above it instead for a recruiter.</p>';
  }
  const dupNote = (r) => (r && r.duplicates && r.duplicates.length ? " Already tracked on " + r.duplicates.map((x) => x.platform + " (" + x.company + ")").join(", ") + "." : "");
  async function openTimeline(url) {
    document.querySelectorAll(".scrim").forEach((n) => n.remove());
    const r = await call("get_timeline", url);
    if (!r || !r.ok) { toast((r && r.error) || "Could not load the timeline.", "bad"); return; }
    const row = (S.apps.rows || []).find((x) => x.url === url) || {};
    const steps = r.timeline.length ? '<ol class="tl">' + r.timeline.map((t) => "<li><strong>" + esc(t.label) + "</strong> <span class=\"help\">" + esc(t.date) + (t.note ? " · " + esc(t.note) : "") + "</span></li>").join("") + "</ol>" : '<p class="help">No dated steps recorded yet.</p>';
    const contacts = r.contacts.length ? "<ul class=\"plain\">" + r.contacts.map((c) => "<li>" + (c.linkedin ? '<a href="' + esc(c.linkedin) + '" target="_blank" rel="noopener">' + esc(c.name) + "</a>" : esc(c.name)) + (c.email ? ' <span class="help">' + esc(c.email) + "</span>" : "") + (c.last_contact ? ' <span class="help">last contact ' + esc(c.last_contact) + "</span>" : "") +
      ' <button class="btn quiet" data-rm-contact="' + esc(JSON.stringify([url, c.name])) + '">Remove</button></li>').join("") + "</ul>" : '<p class="help">No contacts yet.</p>';
    const ok = await dialog({
      title: (row.company || "Application") + ": timeline", confirm: "Save",
      body: steps + "<h3>Recruiter and contacts</h3>" + contacts +
        '<div class="grid2"><input class="input" id="ct-name" placeholder="Name" aria-label="Contact name"><input class="input" id="ct-link" placeholder="LinkedIn profile link" aria-label="LinkedIn link"><input class="input" id="ct-last" placeholder="Last contact (YYYY-MM-DD)" aria-label="Last contact date"><input class="input" id="ct-email" type="email" placeholder="Recruiter email (optional)" aria-label="Recruiter email"></div>' + referralsHtml(url, r.referrals),
      collect: (w) => ({ name: $("#ct-name", w).value, link: $("#ct-link", w).value, last: $("#ct-last", w).value, email: $("#ct-email", w).value,
        rf: { name: $("#rf-name", w).value, link: $("#rf-link", w).value, asked: $("#rf-asked", w).value, follow: $("#rf-follow", w).value, status: $("#rf-status", w).value } }),
    });
    if (ok && ok.rf.name.trim()) {
      const res = await call("save_referral", url, ok.rf.name, ok.rf.link, ok.rf.asked, ok.rf.status, ok.rf.follow);
      if (res && res.ok) toast("Referral saved."); else toast((res && res.error) || "Could not save.", "bad");
      openTimeline(url); return;
    }
    if (ok && ok.name) {
      const res = await call("save_contact", url, ok.name, ok.link, ok.last, ok.email);
      if (res && res.ok) { toast("Contact saved."); openTimeline(url); } else toast((res && res.error) || "Could not save.", "bad");
    }
  }
  function renderApps() {
    const a = S.apps;
    const sync = '<button class="btn" data-act="export-apps">' + icon("download") + "Export CSV</button> " + '<button class="btn" data-act="sync">' + icon("refresh") + (a.syncing ? "Syncing…" : "Sync now") + "</button>";
    $("#view").innerHTML = head("Applications", a.rows ? plural(a.rows.length, "job") + " recorded" + stageSummary() + " · saved to your account" : "Loading…", sync) +
      nextBannerHtml() +
      '<div class="scroll"><div class="stack wide">' + dashHtml() + '<section class="card"><div class="toolbar"><div class="search">' + icon("search") + '<input class="input" id="a-q" type="search" placeholder="Search company or role" value="' + esc(a.query) + '" aria-label="Search applications"></div>' +
      '<div class="seg" role="group" aria-label="Filter">' + FILTERS.map(([v, l]) => '<button type="button" data-filter="' + v + '" aria-pressed="' + (a.filter === v) + '">' + l + "</button>").join("") + '</div></div><div id="a-body"></div></section></div></div>';
    renderAppsBody();
  }
  function renderAppsBody() {
    const body = $("#a-body"); if (!body) return; const a = S.apps;
    if (a.loading || a.rows === null) { body.innerHTML = '<div class="card-pad">' + [1, 2, 3, 4, 5].map(() => '<div class="skeleton" style="margin:14px 0"></div>').join("") + "</div>"; return; }
    if (!a.rows.length) { body.innerHTML = '<div class="empty-state">' + icon("inbox") + "<h3>No applications yet</h3><p>Submit signed-off jobs from Apply and they will appear here.</p></div>"; return; }
    const rows = filteredApps();
    if (!rows.length) { body.innerHTML = '<div class="empty-state">' + icon("search") + "<h3>No matches</h3><p>Try a different search or filter.</p></div>"; return; }
    const arrow = (k) => (a.sort.key === k ? '<span class="arrow">' + (a.sort.dir > 0 ? "↑" : "↓") + "</span>" : "");
    const shown = rows.slice(0, a.limit);
    body.innerHTML = '<div class="table-wrap"><table><thead><tr><th data-sort="company">Job' + arrow("company") + '</th><th data-sort="status">Status' + arrow("status") + '</th><th data-sort="ats">ATS match' + arrow("ats") + '</th><th aria-label="Saved to your account"></th><th aria-label="Open"></th></tr></thead><tbody>' +
      shown.map((r, idx) => {
        const k = statusKind(r.status), ats = parseInt(r.ats) || 0;
        return '<tr><td class="job"><div class="co">' + esc(r.company) + '</div><div class="ro" title="' + esc(r.title) + '">' + esc(r.title) + (r.platform ? '<span class="src"> · ' + esc(r.platform) + "</span>" : "") + "</div></td>" +
          '<td title="' + esc(r.status) + '">' + badge(statusLabel(r.status), k === "applied" ? "good" : k === "review" ? "warn" : "") + "</td>" +
          '<td><span class="score num">' + (r.ats ? '<span class="bar"><i style="width:' + Math.min(100, ats) + '%"></i></span>' + esc(r.ats) : "—") + "</span></td>" +
          '<td title="' + (r.synced ? "Saved to your account" : "Only on this computer") + '">' + icon(r.synced ? "cloud" : "cloudOff", ' class="cloud-ic' + (r.synced ? "" : " off") + '"') + "</td>" +
          '<td class="acts">' + (r.grounding ? '<button class="btn quiet" data-audit-idx="' + idx + '">Audit</button>' : "") +
          (r.pack ? '<button class="btn quiet" data-pack-dir="' + esc(r.pack) + '">Pack</button>' : "") +
          (r.url ? '<button class="btn quiet" data-url="' + esc(r.url) + '" aria-label="Open ' + esc(r.title) + '">Open</button>' : "") +
          (r.url ? '<button class="btn quiet" data-timeline="' + esc(r.url) + '">Timeline</button>' : "") +
          '<button class="btn quiet" data-followup="' + esc(r.url || "") + '" data-followup-id="' + esc(r.id || "") + '">Follow-up</button>' +
          (r.url && k === "review" ? '<button class="btn quiet" data-detail="' + esc(r.url) + '">Why</button><button class="btn quiet" data-review="' + esc(r.url) + '">Review</button>' : "") +
          (r.url ? '<select class="select stage" data-stage="' + esc(r.url) + '" aria-label="Update status of ' + esc(r.title) + '"><option value="">Update…</option>' + STAGES.map(([v, l]) => '<option value="' + v + '">' + l + "</option>").join("") + "</select>" : "") + "</td></tr>";
      }).join("") + "</tbody></table></div>" +
      '<div class="foot">Showing ' + shown.length + " of " + rows.length + (rows.length > shown.length ? '&nbsp;·&nbsp;<button class="btn quiet" data-act="more">Show more</button>' : "") + "</div>";
  }

  /* ── Settings screen ─────────────────────────────────────────────────────── */
  const PROVIDERS = [["gemini", "Gemini", "Free tier available"], ["anthropic", "Claude", "Anthropic"], ["openai", "OpenAI", "GPT models"]];
  function watchSignIn() {
    if (S._sw) return;
    S._sw = setInterval(async () => {
      const r = await call("google_sign_in_status"); if (!r || r.state === "waiting") return;
      clearInterval(S._sw); S._sw = null;
      if (r.state === "error") S.gateError = r.error || "Sign-in failed.";
      await refreshInfo(); renderShell();
      if (r.state === "done" && S.info && S.info.session && S.info.session.signed_in) { toast("Signed in as " + r.email + "."); onSignedIn(); }
    }, 1000);
  }
  async function onSignedIn() {
    hydrateForm(); go(S.view === "settings" ? "settings" : "search");
    call("check_update").then((x) => { if (x && x.ok) { S.update = x; renderShell(); } });
    loadApps(true); showWhatsNew();
    const s = S.info; if (s && !(s.app_prefs || {}).tour_done) setTimeout(() => { if (!document.querySelector(".tour")) startTour(); }, 900);
  }
  function renderGate() {
    const el = $("#gate"), ses = S.info && S.info.session; if (!el) return;
    if (!S.info) { el.hidden = false; el.innerHTML = '<div class="gate-card"><div class="gate-logo">' + icon("logo") + '</div><div class="gate-wait"><span class="spin"></span>Starting…</div></div>'; return; }
    const show = !(ses && ses.signed_in); el.hidden = !show; if (!show) { el.innerHTML = ""; return; }
    const waiting = ses && ses.signing_in, offline = ses && ses.reason === "offline", expired = ses && ses.reason === "expired";
    const err = S.gateError || (ses && ses.error) || "";
    el.innerHTML = '<div class="gate-card" role="dialog" aria-modal="true" aria-labelledby="gate-t"><div class="gate-logo">' + icon("logo") + '</div><h1 id="gate-t">' + (offline ? "Cannot reach job-finder.space" : expired ? "Please sign in again" : "Sign in to Job Finder") + "</h1>" +
      "<p>" + (offline ? "Check your internet connection and try again. You can use the app offline for up to a week after you last signed in." : waiting ? "Finish signing in with Google in your browser. This window continues by itself." : "Job Finder is free. Sign in with your Google account to keep your applications saved to your account and in sync with the website and extension.") + "</p>" +
      (err ? '<div class="gate-error" role="alert">' + esc(err) + "</div>" : "") +
      (waiting ? '<div class="gate-wait"><span class="spin"></span>Waiting for your browser…</div><button class="btn" data-act="cancel-signin">Cancel</button>' :
        offline ? '<button class="btn primary lg" data-act="retry-session">Try again</button>' : '<button class="btn primary lg" data-act="google-signin">Sign in with Google</button>') +
      '<div class="gate-fine">We only receive your name and email from Google. Your API keys and resume file stay on this computer.</div></div>';
  }
  async function loadSchedule() { const r = await call("schedule_status"); if (r && r.ok) { S.sched = r; if (S.view === "settings") renderSettings(); } }
  async function loadErrorSummary() { const r = await call("get_error_summary"); if (r && r.ok) { S.errSum = r; if (S.view === "settings") renderSettings(); } }
  function notifyRowsHtml(i, row) {
    const on = (i.app_prefs || {}).notify !== false, e = S.errSum;
    const sw = '<span class="switch"><input type="checkbox" id="f-notify" aria-label="Desktop notifications"' + (on ? " checked" : "") + "><i></i></span>";
    let body = "Reading the logs…";
    if (e) {
      body = esc(e.text) + (e.top ? " Most common: " + esc(e.top.label) + ". " + esc(e.top.fix) : "");
      if (e.items.length) body += "<ul>" + e.items.map((x) => "<li>" + esc(x.count + " × " + x.label + ". " + x.fix) + "</li>").join("") + "</ul>";
    }
    return '<div class="sect-title">Notifications and problems</div><section class="card">' +
      row("Desktop notifications", "A system notification when a real reply arrives (not receipts) and when a job closes within 3 days.", sw) +
      row("No-reply reminder", "Show an application under No reply yet after this many days without a reply (3 to 60).", '<input class="input" id="f-fu-days" type="number" min="3" max="60" value="' + esc(String((i.app_prefs || {}).followup_days || 7)) + '" aria-label="Days before a no-reply reminder" style="width:76px">') +
      row("Last 7 days", body, "", "error-summary") + "</section>";
  }
  function renderSettings() {
    const i = S.info; if (!i) { $("#view").innerHTML = head("Settings", "") + '<div class="scroll"><div class="skeleton"></div></div>'; return; }
    const br = i.browser, cl = i.cloud || {}, mb = i.mailbox || {}, pp = i.portal_password || {};
    const row = (t, d, ctl, id) => '<div class="setting"><div class="info"><div class="t">' + t + '</div><div class="d">' + d + '</div></div><div class="ctl"' + (id ? ' id="' + id + '"' : "") + ">" + ctl + "</div></div>";
    $("#view").innerHTML = head("Settings", "Your folder, AI providers and connections.") + nextBannerHtml() + '<div class="scroll"><div class="stack wide">' +
      '<div class="sect-title">Appearance</div><section class="card">' +
        row("Theme", "System follows your Mac or Windows setting. Sidebar: Ctrl/Cmd+B to hide, drag its edge to resize.", '<div class="seg theme-seg" role="group" aria-label="Theme">' + [["system", "System"], ["light", "Light"], ["dark", "Dark"]].map(([k, l]) => '<button type="button" data-theme-set="' + k + '" aria-pressed="' + (themePref() === k) + '">' + l + "</button>").join("") + "</div>") +
      "</section>" +
      '<div class="sect-title">General</div><section class="card">' +
        row("Job Finder folder", esc(i.workspace), '<button class="btn" data-act="choose-ws">Change…</button><button class="btn" data-open="workspace">' + icon("folder") + "Show</button>") +
        row("Profile", i.prefs.profile_exists ? esc(i.prefs.candidate_name || "Profile found") : "No profile in this folder yet", i.prefs.profile_exists ? '<button class="btn" data-open="profile">Edit</button><button class="btn" data-act="build-profile">Rebuild from resume…</button><button class="btn" data-act="import-profile">Import…</button>' : '<button class="btn primary" data-act="build-profile">Build from resume…</button><button class="btn" data-act="import-profile">Import profile.json…</button>') +
        row("Google Chrome", i.chrome_found ? "Found. The agent drives it to fill applications." : "Not found. Install Google Chrome to let the agent fill applications.", badge(i.chrome_found ? "Installed" : "Missing", i.chrome_found ? "good" : "bad")) +
      "</section>" +
      '<div class="sect-title">AI providers</div><section class="card">' +
        PROVIDERS.map(([id, name, d]) => row(name, d, (i.keys[id].set ? badge("Saved" + (i.keys[id].hint ? " ···" + i.keys[id].hint : ""), "good") : badge("Not set")) + '<button class="btn" data-key="' + id + '">' + (i.keys[id].set ? "Replace…" : "Add key…") + "</button>", "c-" + id)).join("") +
        '<div class="setting"><div class="info"><div class="t">Keys are stored privately</div><div class="d">In the .env file inside your folder, readable only by you. They never leave this Mac except to call the provider.</div></div><div class="ctl"><button class="btn" data-open="env">Open .env</button></div></div>' +
      "</section>" +
      '<div class="sect-title">Connections</div><section class="card">' +
        row("Your account", cl.connected ? "Signed in with Google as " + esc(cl.email || (i.session || {}).email || "") + ". Your applications are saved to your job-finder.space account and show on the website and in the extension." : esc(cl.error || "Checking your sign-in…"),
          (cl.connected ? badge("Connected", "good") : badge("Unreachable", "warn")) + '<button class="btn" data-act="sync-cloud">' + icon("refresh") + 'Sync now</button><button class="btn" data-act="disconnect-sync">Sign out</button><button class="btn danger" data-act="delete-account">Delete account…</button>', "c-sync") +
        row("Reply detection", mb.configured ? "Reads the last 30 days of " + esc(mb.user) + " for replies from employers and marks them (reply, interview, rejected, offer). Read only: nothing is sent, deleted or marked read." : "Optional. Sign in with Google (read-only access, needs a one-time setup in docs/GMAIL_OAUTH_SETUP.md) or use an app password, and replies from employers are marked for you. Automated 'we got your application' mails are ignored.",
          badge("Beta", "accent") + (mb.configured ? '<button class="btn" data-act="check-replies">' + icon("refresh") + 'Check now</button>' + (mb.source === "google" ? '<button class="btn" data-act="gmail-sign-out">Sign out of Google</button>' : '<button class="btn" data-act="disconnect-mailbox">Disconnect</button>') : '<button class="btn" data-act="gmail-sign-in">Sign in with Google</button><button class="btn" data-act="add-mailbox">Use an app password…</button>'), "c-mailbox") +
        profilesRowHtml() +
        row("Daily run", S.sched && S.sched.enabled ? "Runs every day at " + String(S.sched.hour).padStart(2, "0") + ":" + String(S.sched.minute).padStart(2, "0") + (S.sched.real ? ", applying for real." : " as a practice run (nothing is submitted).") + " If a mailbox is connected it also reads it for replies. The Mac must be awake; the app does not need to be open." : "Runs a search every day at a time you choose, without opening the app, and reads your connected mailbox for replies. Starts as a practice run.",
          '<input class="input" id="sched-time" type="time" value="' + (S.sched && S.sched.enabled ? String(S.sched.hour).padStart(2, "0") + ":" + String(S.sched.minute).padStart(2, "0") : "08:00") + '" style="width:110px" aria-label="Daily run time">' +
          (S.sched && S.sched.enabled ? '<button class="btn" data-act="sched-on">Change time</button><button class="btn" data-act="sched-off">Turn off</button>' : '<button class="btn primary" data-act="sched-on">Turn on</button>')) +
        row("About you", (i.about_you && i.about_you.unanswered && i.about_you.unanswered.length && i.about_you.exists) ? "Still needed: where you can work, visa sponsorship, when you can start and the levels you want. Without them the agent cannot answer those questions." : "Work rights, start date, salary and the levels you want. The agent types your answers instead of guessing.",
          ((i.about_you && i.about_you.exists && i.about_you.unanswered.length) ? badge("Needs answers", "warn") : "") + '<button class="btn" data-act="edit-about">' + ((i.about_you && i.about_you.exists && i.about_you.unanswered.length) ? "Answer…" : "Edit…") + "</button>") +
        row("Saved answers", "Answers to questions your profile does not cover, such as why you want the job. The agent uses them word for word instead of guessing.", (i.saved_answers_count ? badge(i.saved_answers_count + " saved") : "") + '<button class="btn" data-act="edit-answers">Edit…</button>') +
        row("Job site sign-ins", "Opens the agent's Chrome so you can sign in to LinkedIn, Indeed, Reed and MyGreenhouse once. Runs reuse the sign-ins.", '<button class="btn" data-act="open-signin">Open Chrome to sign in</button>') +
        row("Portal sign-up password", "Optional. Used when a job portal (like Workday or Reed) requires creating an account or signing in with email + password. Stored in .env only.",
          (pp.set ? badge("Saved" + (pp.hint ? " ···" + pp.hint : ""), "good") : badge("Not set")) + '<button class="btn" data-act="edit-portal-pw">' + (pp.set ? "Replace…" : "Add password…") + "</button>", "c-portal-pw") +
        row("Page scraper browser", br.ready ? "Installed" : br.installing ? "Downloading, about 150 MB…" : (br.error ? esc(br.error) : "Needed for some job sources. Downloaded once."), br.ready ? badge("Ready", "good") : br.installing ? badge("Installing", "accent") : '<button class="btn" data-act="install-browser">' + icon("download") + "Install</button>") +
        row("Company watchlist", (i.watchlist && i.watchlist.length) ? "Alerts you when a scan finds a role at: " + esc(i.watchlist.join(", ")) + "." : "Name companies you most want to work for. A scan alerts you when one of them has a new role.", '<span id="c-watch">' + ((i.watchlist && i.watchlist.length) ? badge(i.watchlist.length + " watched", "accent") : badge("None")) + '<button class="btn" data-act="edit-watchlist">Edit…</button></span>') +
        row("Company boards index", (i.boards && i.boards.indexing) ? (i.boards.total ? "Indexing company boards: " + i.boards.done + " / " + i.boards.total + "…" : "Indexing company boards in the background…") : (i.boards && i.boards.ready) ? "Indexed local Greenhouse/Lever/Ashby boards (updated " + esc(i.boards.updated) + ")." : "Not built yet. Indexes ~8,500 company boards for fast direct-link searches.", ((i.boards && i.boards.indexing) ? badge("Indexing", "accent") : (i.boards && i.boards.ready) ? badge("Ready", "good") : badge("Not built")) + '<button class="btn" data-act="refresh-boards"' + ((i.boards && i.boards.indexing) ? " disabled" : "") + ">" + icon("refresh") + "Refresh</button>") +
      "</section>" +
      notifyRowsHtml(i, row) +
      '<div class="sect-title">Backup and sample data</div><section class="card">' +
        row("Back up", "Saves one .zip in Downloads: your profile, saved answers, tracker and searches, document packs, uploaded CV files and app settings. API keys, the mailbox password and your sign-in token are left out.", '<button class="btn" data-act="backup">' + icon("download") + "Back up…</button>") +
        row("Restore from backup", "Pick a backup .zip, see what is in it, then restore into your folder. Nothing is overwritten until you confirm, and what is replaced is kept in a copy.", '<button class="btn" data-act="restore-backup">Restore…</button>') +
        row("Try with sample data", "Opens a clearly marked demo with made-up jobs, scores, packs and replies, so you can try Review, Documents and Applications. Your real folder is not touched.", i.demo ? badge("Demo is on", "accent") + '<button class="btn" data-act="exit-demo">Exit demo</button>' : '<button class="btn" data-act="start-demo">Try it</button>') +
      "</section>" +
      '<div class="sect-title">About</div><section class="card">' +
        row("Job Finder " + esc(i.version), S.update && S.update.newer ? "Version " + esc(S.update.latest) + " is available." : S.update ? "You are up to date." : "Check for a newer version.", '<button class="btn" data-act="check-update">Check for updates</button>' + (S.update && S.update.newer ? '<button class="btn primary" data-url="' + esc(S.update.url) + '">Download</button>' : "")) +
        row("Guided tour", "A short walk through the staged workflow.", '<button class="btn" data-act="start-tour">Take the tour</button>') +
        row("Report a problem", "Copies a short report (version, settings, recent log; keys and your folder path are removed) and opens an email to hello@job-finder.space. Nothing is sent until you press send.", '<button class="btn" data-act="report">Report…</button>') +
        row("Log files", "For troubleshooting. Each run is saved separately.", '<button class="btn" data-act="open-logs">Open</button><button class="btn" data-act="view-logs">View…</button>') +
        row("Diagnostics", "Saves one text file in Downloads (version, settings summary, recent logs) and copies it. Keys, tokens and your folder path are removed. Nothing is sent.", '<button class="btn" data-act="copy-diag">Copy diagnostics</button>') +
        row("Keyboard shortcuts", "Press ? anywhere for the list.", '<button class="btn" data-act="show-shortcuts">Show</button>') +
      "</section></div></div>";
  }
  /* Backup, restore and the sample-data demo */
  function renderDemoBanner() {
    const b = $("#demo-banner"); if (!b) return;
    const on = !!(S.info && S.info.demo);
    b.hidden = !on;
    b.className = on ? "demo-banner" : "";
    b.innerHTML = on ? '<span><strong>Demo</strong> · sample data only. Nothing here is real and your own folder is untouched.</span><button type="button" class="btn" data-act="exit-demo">Exit demo</button>' : "";
  }
  async function doBackup() {
    const pl = await call("backup_plan");
    if (!pl || !pl.ok) { toast((pl && pl.error) || "Could not read your folder.", "bad"); return; }
    const si = (pl.items || []).find((x) => x.path === "user_data");
    const list = (pl.items || []).filter((x) => x.path !== "user_data").map((x) => "<li>" + esc(x.label) + ' <span class="help">' + plural(x.count, "file") + "</span></li>").join("");
    const ok = await dialog({
      title: "Back up your data", confirm: "Back up",
      body: "<p>The zip will hold:</p><ul class=\"plain\">" + (list || "<li>Nothing yet</li>") + "</ul><p class=\"help\">API keys, the mailbox password and your sign-in token are never included.</p>" +
        (si ? '<label class="check-inline"><input type="checkbox" id="bk-signins"> Also include job-site sign-ins (' + plural(si.count, "file") + ')</label><p class="help">Off by default. This holds logins to LinkedIn and other sites: anyone with the file could use them. Keep it private.</p>' : ""),
      collect: (w) => ({ signins: !!($("#bk-signins", w) || {}).checked }),
    });
    if (!ok) return;
    const r = await call("create_backup", ok.signins);
    if (r && r.ok) toast("Backup saved to " + r.path); else toast((r && r.error) || "Backup failed.", "bad");
  }
  async function doRestore() {
    const info = await call("choose_backup");
    if (!info || info.cancelled) return;
    if (!info.ok) { toast(info.error || "Could not read that file.", "bad"); return; }
    const list = (info.contents || []).map((x) => "<li>" + esc(x.label) + ' <span class="help">' + esc(String(x.count)) + "</span></li>").join("");
    const ok = await dialog({
      title: "Restore from " + info.name, icon: "alert", danger: true, confirm: "Restore",
      body: "<p>Made " + esc(info.created || "at an unknown time") + ". It holds:</p><ul class=\"plain\">" + list + "</ul>" +
        (info.includes_signins ? "<p><strong>It includes job-site sign-ins.</strong></p>" : "") +
        (info.rejected ? "<p class=\"help\">" + plural(info.rejected, "unsafe or unknown entry") + " will be skipped.</p>" : "") +
        "<p>Files with the same name in your folder are replaced. A copy of what is replaced is kept first.</p>",
    });
    if (!ok) return;
    const r = await call("restore_backup", true);
    if (r && r.ok) { toast("Restored " + plural(r.restored, "file") + (r.replaced_copy ? ". Replaced files kept in " + r.replaced_copy : ".")); setTimeout(() => location.reload(), 900); } else toast((r && r.error) || "Restore failed.", "bad");
  }
  async function startDemo() {
    const r = await call("start_demo");
    if (r && r.ok) { try { sessionStorage.setItem("jf.view", "review"); } catch (_) {} location.reload(); } else toast((r && r.error) || "Could not start the demo.", "bad");
  }
  async function exitDemo() {
    const r = await call("exit_demo");
    if (r && r.ok) location.reload(); else toast((r && r.error) || "Could not exit the demo.", "bad");
  }

  function keyEditor(id) {
    const name = (PROVIDERS.find((p) => p[0] === id) || [])[1];
    const ctl = $("#c-" + id); if (!ctl) return;
    ctl.innerHTML = '<span class="keybox"><input class="input" type="password" id="ki-' + id + '" placeholder="Paste your ' + esc(name) + ' key" autocomplete="off" spellcheck="false" aria-label="' + esc(name) + ' API key"><button class="btn primary" data-savekey="' + id + '">Save</button><button class="btn" data-act="cancel-key">Cancel</button></span>';
    $("#ki-" + id).focus();
  }

  /* ── Events ──────────────────────────────────────────────────────────────── */
  function saveFormSoon() { clearTimeout(saveTimer); saveTimer = setTimeout(() => call("save_prefs", payload()), 600); }
  function addTag(id, raw) {
    const vals = raw.split(/[,\n]/).map((s) => s.trim()).filter(Boolean); if (!vals.length) return;
    for (const v of vals) if (!S.form[id].some((x) => x.toLowerCase() === v.toLowerCase())) S.form[id].push(v);
    renderSearch(); saveFormSoon(); const el = $('[data-tags="' + id + '"] input'); if (el) el.focus();
  }

  document.addEventListener("keydown", (e) => {
    const t = e.target;
    if (t.matches && t.matches('.tags input')) {
      const id = t.closest("[data-tags]").dataset.tags;
      if (e.key === "Enter" || e.key === ",") { e.preventDefault(); addTag(id, t.value); }
      else if (e.key === "Backspace" && !t.value && S.form[id].length) { S.form[id].pop(); renderSearch(); saveFormSoon(); const el = $('[data-tags="' + id + '"] input'); if (el) el.focus(); }
    }
    if (S.view === "review" && !isMod(e) && !e.altKey && !(t.matches && t.matches("input, textarea, select, [contenteditable]")) && !$("#overlay").children.length) {
      const list = filteredReviewJobs(), k = e.key.toLowerCase();
      if (list.length && (k === "j" || k === "k")) {
        e.preventDefault();
        const n = list.length; S.review.cursor = k === "j" ? Math.min(n - 1, S.review.cursor + 1) : Math.max(0, S.review.cursor - 1);
        renderReviewBody(); const row = $("#rev-body tr.cursor"); if (row) row.scrollIntoView({ block: "nearest" });
        return;
      }
      const cur = list[S.review.cursor];
      if (cur && k === "o" && cur.url) { e.preventDefault(); call("open_url", cur.url); return; }
      if (cur && k === "a") {
        e.preventDefault();
        call("approve_jobs", { ids: [cur.id] }).then(async (r) => { if (r && r.ok) { toast("Approved."); await loadReview(); await refreshNextStep(); } });
        return;
      }
    }
    if (isMod(e) && e.key === "Enter") {
      e.preventDefault();
      if (S.run.running) call("stop_scan");
      else if (S.view === "apply") startApply();
      else startScan();
    } else if (isMod(e) && e.key === ".") {
      e.preventDefault(); call("stop_scan");
    } else if (isMod(e) && ["1", "2", "3", "4", "5", "6", "7"].includes(e.key)) {
      e.preventDefault(); go(NAV[Number(e.key) - 1][0]);
    } else if (isMod(e) && e.key === ",") {
      e.preventDefault(); go("settings");
    }
  });

  document.addEventListener("focusout", (e) => {
    const t = e.target;
    if (t.matches && t.matches(".tags input") && t.value.trim()) addTag(t.closest("[data-tags]").dataset.tags, t.value);
  });

  document.addEventListener("input", (e) => {
    const t = e.target, f = S.form;
    if (t.id === "f-topic") { f.topic = t.value; return; }
    if (t.id === "f-into") { f.into = t.value; return; }
    if (t.id === "del-confirm-email") { S._delEmail = t.value; return; }
    if (t.id === "f-location") f.location = t.value;
    else if (t.id === "f-ats") f.min_ats = t.value;
    else if (t.id === "f-limit") f.limit = t.value;
    else if (t.id === "a-q") { S.apps.query = t.value; renderAppsBody(); return; }
    else if (t.id === "rev-q") { S.review.query = t.value; renderReviewBody(); return; }
    else if (t.id === "rev-min-ats") {
      S.review.minAts = Number(t.value) || 0;
      const btn = $('[data-act="approve-min"]');
      if (btn) btn.textContent = "Approve ≥ " + S.review.minAts + "%";
      return;
    } else if (t.id === "ap-limit") { S.apply.limit = Number(t.value) || 5; return; }
    else return;
    saveFormSoon();
  });

  document.addEventListener("change", (e) => {
    const t = e.target;
    if (t.dataset && t.dataset.stage) {
      const url = t.dataset.stage, v = t.value; t.value = ""; if (!v) return;
      call("set_status", url, v).then(async (r) => { if (r && r.ok) { toast("Status updated."); await loadApps(true); await refreshInfo(); } else toast((r && r.error) || "Could not update.", "bad"); });
      return;
    }
    if (t.id === "profile-switch") { switchProfile(t.value); return; }
    if (t.id === "rev-platform") { S.review.platform = t.value; S.review.cursor = -1; saveReviewPrefs(); renderReviewBody(); return; }
    if (t.id === "rev-terms") { S.review.terms = t.value; renderReviewBody(); return; }
    if (t.id === "rev-search") { S.review.search = t.value; S.review.selected.clear(); S.review.dropped = null; loadReview(); loadDropped(); return; }
    if (t.id === "rev-all") {
      const jobs = filteredReviewJobs();
      if (t.checked) jobs.forEach((j) => S.review.selected.add(j.id));
      else S.review.selected.clear();
      renderReview(); return;
    }
    if (t.dataset && t.dataset.revChk) {
      const id = t.dataset.revChk;
      if (t.checked) S.review.selected.add(id); else S.review.selected.delete(id);
      renderReview(); return;
    }
    if (t.id === "pk-all") {
      const list = S.docs.packs || [];
      if (t.checked) list.forEach((p) => S.packs.selected.add(p.id));
      else S.packs.selected.clear();
      renderDocuments(); return;
    }
    if (t.dataset && t.dataset.pkChk) {
      const id = t.dataset.pkChk;
      if (t.checked) S.packs.selected.add(id); else S.packs.selected.delete(id);
      renderDocuments(); return;
    }
    if (t.id === "f-ai") { S.form.primary_ai = t.value; call("save_app_prefs", { primary_ai: t.value }); }
    else if (t.id === "f-notify") { S.info.app_prefs = Object.assign({}, S.info.app_prefs, { notify: t.checked }); call("save_app_prefs", { notify: t.checked }); }
    else if (t.id === "f-fu-days") {
      const val = Math.max(3, Math.min(60, Math.round(Number(t.value)) || 7)); t.value = val;
      S.info.app_prefs = Object.assign({}, S.info.app_prefs, { followup_days: val }); call("save_app_prefs", { followup_days: val }).then(() => loadApps(true));
    }
    else if (t.id === "f-headless") { S.form.headless = t.checked; call("save_app_prefs", { headless: t.checked }); }
    else if (t.id === "f-score-all") { S.form.score_all = t.checked; }
    else if (t.id === "ap-headless") { S.apply.headless = t.checked; }
    else if (t.id === "ap-cap") {
      const val = Math.max(0, Math.min(200, Number(t.value) || 0));
      S.apply.cap.limit = val;
      call("save_app_prefs", { daily_cap: val }).then(() => loadApply());
    }
  });

  document.addEventListener("toggle", (e) => { if (e.target.classList && e.target.classList.contains("disclosure")) S.advOpen = e.target.open; }, true);
  document.addEventListener("scroll", (e) => { if (e.target && e.target.id === "log") { const l = e.target; S.stick = l.scrollTop + l.clientHeight >= l.scrollHeight - 30; } }, true);

  document.addEventListener("click", async (e) => {
    const el = e.target.closest("button, [data-nav], [data-doc-sel], th[data-sort]"); if (!el) return;
    const d = el.dataset;
    if (d.nav) return go(d.nav);
    if (d.goto) return go(d.goto);
    if (d.rm) { const [id, idx] = d.rm.split(":"); S.form[id].splice(Number(idx), 1); renderSearch(); saveFormSoon(); return; }
    if (d.time) { S.form.timeframe = d.time; renderSearch(); saveFormSoon(); return; }
    if (d.level) { S.form.level = d.level; renderSearch(); saveFormSoon(); return; }
    if (d.scanMode) { S.form.mode = d.scanMode; renderSearch(); return; }
    if (d.search !== undefined) {
      if (!d.search) { S.form.search = ""; S.form.topics = []; S.form.topic = ""; }
      else {
        const s = S.searches.find((x) => x.name === d.search);
        if (s) {
          S.form.search = s.name; S.form.topic = s.topic || "";
          S.form.topics = (s.topic || "").split(",").map((x) => x.trim()).filter(Boolean);
          S.form.level = s.level || "all"; S.form.location = s.location || S.form.location;
        }
      }
      renderSearch(); return;
    }
    if (d.revFilter) { S.review.filter = d.revFilter; saveReviewPrefs(); renderReview(); return; }
    if (d.revSort) {
      const rv = S.review;
      rv.sort = rv.sort.key === d.revSort ? (rv.sort.dir === "desc" ? { key: d.revSort, dir: "asc" } : { key: "", dir: "desc" }) : { key: d.revSort, dir: d.revSort === "fit" || d.revSort === "pay" ? "desc" : "asc" };
      saveReviewPrefs(); renderReview(); return;
    }
    if (d.approveOne) {
      const r = await call("approve_jobs", { ids: [d.approveOne] });
      if (r && r.ok) { toast("Approved." + dupNote(r)); await loadReview(); await refreshNextStep(); }
      return;
    }
    if (d.revokeOne) {
      const r = await call("revoke_jobs", { ids: [d.revokeOne] });
      if (r && r.ok) { toast("Revoked."); await loadReview(); await refreshNextStep(); }
      return;
    }
    if (d.prepOne) {
      const r = await call("prepare_packs", { ids: [d.prepOne] });
      if (r && r.ok) {
        Object.assign(S.run, { kind: "prepare", running: true, offset: 0, lines: [], exit: null, started: true, counts: { found: 1, position: 0, submitted: 0, needs_review: 0, skipped: 0 } });
        S.stick = true; renderDocuments(); watchRun();
      }
      return;
    }
    if (d.viewDoc) { S.docs.selectedId = d.viewDoc; go("documents"); return; }
    if (e.target && e.target.matches && e.target.matches('input[type="checkbox"][data-pk-chk]')) return;
    if (d.docSel) {
      S.docs.selectedId = d.docSel;
      const p = (S.docs.packs || []).find((x) => x.id === d.docSel);
      if (p && p.state !== "not_started" && p.state !== "preparing") loadPackDocs(d.docSel);
      else { S.docs.data = null; renderDocuments(); }
      return;
    }
    if (d.docTab) { S.docs.tab = d.docTab; renderDocuments(); if (S.docs.selectedId) loadDocExtra(S.docs.selectedId, d.docTab); return; }
    if (d.openPack) {
      const [id, kind] = d.openPack.split(":");
      await call("open_pack_file", id, kind);
      return;
    }
    if (d.applyMode) { S.apply.mode = d.applyMode; renderApply(); return; }
    if (d.mvUrl) {
      const r = await call("confirm_reply_move", d.mvUrl, d.mvStage, d.mvOk === "1");
      toast(r && r.ok ? (d.mvOk === "1" ? "Status updated." : "Ignored.") : (r && r.error) || "Could not update.", r && r.ok ? "" : "bad");
      await loadApps(true); await refreshInfo(); return;
    }
    if (d.snooze) { const r = await call("snooze_followup", d.snooze, 3); toast(r && r.ok ? "Snoozed for 3 days." : "Could not snooze.", r && r.ok ? "" : "bad"); await loadApps(true); return; }
    if (d.replied) { const r = await call("mark_replied", d.replied); toast(r && r.ok ? "Marked as replied." : "Could not update.", r && r.ok ? "" : "bad"); await loadApps(true); return; }
    if (d.timeline) { await openTimeline(d.timeline); return; }
    if (d.rmReferral) { const [u, n] = JSON.parse(d.rmReferral); await call("delete_referral", u, n); await openTimeline(u); return; }
    if (d.rmContact) { const [u, n] = JSON.parse(d.rmContact); await call("delete_contact", u, n); await openTimeline(u); return; }
    if ("followup" in d) {
      toast("Drafting follow-up…");
      const r = await call("draft_followup", d.followup || "", d.followupId || "");
      if (!r || !r.ok) { toast((r && r.error) || "Could not draft follow-up.", "bad"); return; }
      const ok = await dialog({
        title: "Follow-up: " + (r.company || ""),
        confirm: "Copy message",
        body: '<p class="help"><strong>Subject:</strong> ' + esc(r.subject || "") + '</p><textarea class="input" id="fu-body" rows="6">' + esc(r.body || "") + "</textarea>",
      });
      if (ok && navigator.clipboard) {
        const txt = (($("#fu-body") || {}).value || r.body || "");
        navigator.clipboard.writeText(txt).then(() => toast("Copied follow-up to clipboard.")).catch(() => {});
      }
      return;
    }
    if (d.auditIdx !== undefined) {
      const row = filteredApps()[Number(d.auditIdx)];
      if (row && row.grounding) {
        const g = row.grounding, qs = row.questions || [];
        await dialog({
          title: "Grounding audit — " + row.company,
          confirm: "Close", infoOnly: true,
          body: "<p>" + esc(row.title) + "</p><ul>" +
            "<li>Answered from profile: <span>" + (g.answered_from_profile || 0) + "</span></li>" +
            "<li>Verified: <span>" + (g.verified ? "Yes" : "No") + "</span></li>" +
            (g.no_data && g.no_data.length ? "<li>No data: <span>" + esc(g.no_data.join(", ")) + "</span></li>" : "") +
            (g.stopped && g.stopped.length ? "<li>Stopped: <span>" + esc(g.stopped.join(", ")) + "</span></li>" : "") +
            (g.ungrounded && g.ungrounded.length ? "<li>Ungrounded: <span>" + esc(g.ungrounded.join(", ")) + "</span></li>" : "") +
            qs.map((q) => { const text = typeof q === "string" ? q : (q && q.question) || ""; return text ? "<li>" + esc(text) + (q && q.answer ? ": <span>" + esc(q.answer) + "</span>" : "") + "</li>" : ""; }).join("") +
            "</ul>",
        });
      }
      return;
    }
    if (d.review) { toast("Opening the job in Chrome…"); const r = await call("review_in_chrome", d.review); toast(r && r.ok ? "Opened. Check the form and submit it there." : (r && r.error) || "Could not open Chrome.", r && r.ok ? undefined : "bad"); return; }
    if (d.detail) { const r = await call("review_info", d.detail); const has = r && r.screenshot;
      const ok = await dialog({ title: "Why it stopped", body: "<p>" + esc((r && r.reason) || "No reason was recorded for this job. Open the job and check the form yourself.") + "</p>", confirm: has ? "Open screenshot" : "OK" });
      if (ok && has) call("open_screenshot", d.detail); return; }
    if (d.filter) { S.apps.filter = d.filter; S.apps.limit = 100; renderApps(); return; }
    if (d.sort) { const s = S.apps.sort; s.dir = s.key === d.sort ? -s.dir : 1; s.key = d.sort; renderAppsBody(); return; }
    if (d.url) return void call("open_url", d.url);
    if (d.packDir) return void call("open_pack_folder", d.packDir);
    if (d.open) return void call("open_path", d.open);
    if (d.key) return keyEditor(d.key);
    if (d.savekey) {
      const v = $("#ki-" + d.savekey).value; const r = await call("save_key", d.savekey, v);
      if (r && r.ok) { toast("Key saved."); await refreshInfo(); renderSettings(); } return;
    }
    switch (d.act) {
      case "start-scan": return startScan();
      case "start-apply": return startApply();
      case "approve-selected": {
        const ids = [...S.review.selected];
        if (!ids.length) return;
        const r = await call("approve_jobs", { ids });
        if (r && r.ok) { toast("Approved " + plural(r.approved, "job") + "." + dupNote(r)); S.review.selected.clear(); await loadReview(); await refreshNextStep(); }
        return;
      }
      case "revoke-selected": {
        const ids = [...S.review.selected];
        if (!ids.length) return;
        const r = await call("revoke_jobs", { ids });
        if (r && r.ok) { toast("Revoked " + plural(r.revoked, "job") + "."); S.review.selected.clear(); await loadReview(); await refreshNextStep(); }
        return;
      }
      case "pay-range": await editPayRange(); return;
      case "export-jobs": {
        const r = await call("export_jobs", S.review.search || null);
        if (r && r.ok) toast("Saved " + plural(r.count, "job") + " to " + r.path + ".");
        else toast((r && r.error) || "Could not export.", "bad");
        return;
      }
      case "approve-min": {
        const r = await call("approve_jobs", { min_ats: S.review.minAts });
        if (r && r.ok) { toast("Approved " + plural(r.approved, "job") + " at or above " + S.review.minAts + "%." + dupNote(r)); await loadReview(); await refreshNextStep(); }
        return;
      }
      case "prepare-packs": {
        const picked = [...S.packs.selected];
        const unprepped = (S.docs.packs || []).filter((p) => p.state === "not_started").map((p) => p.id);
        const ids = picked.length ? picked : (unprepped.length ? unprepped : (S.docs.packs || []).map((p) => p.id));
        const r = await call("prepare_packs", { ids });
        if (r && r.ok) {
          S.packs.selected.clear();
          Object.assign(S.run, { kind: "prepare", running: true, offset: 0, lines: [], exit: null, started: true, counts: { found: ids.length || 1, position: 0, submitted: 0, needs_review: 0, skipped: 0 } });
          S.stick = true; renderDocuments(); watchRun();
        }
        return;
      }
      case "signoff-pack": {
        const id = d.id;
        const r = await call("signoff_pack", id);
        if (r && r.ok) {
          toast("Signed off for Apply.");
          const nextNeed = (S.docs.packs || []).find((p) => p.id !== id && (p.state === "needs_signoff" || p.state === "ready"));
          await loadDocuments(nextNeed ? nextNeed.id : id);
          await refreshNextStep();
        }
        return;
      }
      case "signoff-ready": {
        const r = await call("signoff_ready_packs");
        if (r && r.ok) {
          toast(r.signed_off ? "Signed off " + plural(r.signed_off, "pack") + "." : "No ready packs to sign off.");
          await loadDocuments(S.docs.selectedId);
          await refreshNextStep();
        }
        return;
      }
      case "add-links":
      case "retry-links": {
        const ta = $("#al-text");
        if (d.act === "retry-links") S.addLink.text = S.addLink.results.filter((x) => x.status === "error" && x.retry).map((x) => x.url).join("\n");
        else S.addLink.text = ta ? ta.value : S.addLink.text;
        if (!S.addLink.text.trim()) { toast("Paste a job link first.", "bad"); return; }
        const prev = d.act === "retry-links" ? S.addLink.results.filter((x) => !(x.status === "error" && x.retry)) : [];
        S.addLink.busy = true; S.addLink.results = prev; renderSearch();
        const r = await call("add_job_links", S.addLink.text, S.form.search || null);
        S.addLink.busy = false;
        if (r && r.ok) {
          S.addLink.results = prev.concat(r.results || []);
          S.addLink.text = S.addLink.results.filter((x) => x.status === "error" && !x.retry).map((x) => x.url).join("\n");
          await loadSearches(); await refreshNextStep();
          toast(r.added ? plural(r.added, "job") + " added. Find " + (r.added === 1 ? "it" : "them") + " in Review." : "Nothing was added.", r.added ? undefined : "bad");
        } else toast((r && r.error) || "Could not add the link.", "bad");
        renderSearch();
        return;
      }
      case "save-search": {
        const r = await call("save_search", payload());
        if (r && r.ok) {
          S.form.search = r.search || S.form.search;
          await loadSearches();
          renderSearch();
          toast("Search saved.");
        } else toast((r && r.error) || "Could not save search.", "bad");
        return;
      }
      case "dismiss-update": {
        const u = S.update && S.update.newer ? S.update : (S.info && S.info.update) || {};
        S.updateDismissed = String(u.latest || "");
        try { localStorage.setItem("jf.updateDismissed", S.updateDismissed); } catch (_) {}
        renderView();
        return;
      }
      case "redo-pack": case "new-draft": {
        const r = await call("prepare_packs", { ids: [d.id], redo: true, fresh: d.act === "new-draft" });
        if (r && r.ok) {
          Object.assign(S.run, { kind: "prepare", running: true, offset: 0, lines: [], exit: null, started: true, counts: { found: 1, position: 0, submitted: 0, needs_review: 0, skipped: 0 } });
          S.stick = true; go("documents"); watchRun();
        }
        return;
      }
      case "save-cv-json": {
        const summary = ($("#cv-sum") || {}).value || "";
        const experience = $all("[data-cv-exp]").map((el) => el.value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean));
        const r = await call("save_pack_cv", d.id, { summary, experience });
        if (r && r.ok) {
          toast("Saved cv.json — re-rendering PDF…");
          Object.assign(S.run, { kind: "prepare", running: true, offset: 0, lines: [], exit: null, started: true, counts: { found: 1, position: 0, submitted: 0, needs_review: 0, skipped: 0 } });
          S.stick = true; watchRun();
        }
        return;
      }
      case "confirm-skill": {
        const ok = await dialog({
          title: "Do you have " + d.skill + "?",
          icon: "alert", confirm: "Add to my profile",
          body: '<p class="help">Only say yes if it is true. Write one or two sentences about where you used it, in your own words. They are kept in your profile as your evidence, are not printed on the CV, and the skill is then listed on CVs built from now on.</p>' +
                '<div class="field"><label for="cs-ev">Where did you use ' + esc(d.skill) + '?</label><textarea class="input" id="cs-ev" rows="3" maxlength="500" placeholder="e.g. Built an iOS prototype in ' + esc(d.skill) + ' during my MSc coursework."></textarea></div>',
          collect: (wrap) => ({ evidence: ($("#cs-ev", wrap) || {}).value || "" }),
        });
        if (!ok) return;
        const r = await call("confirm_experience", d.skill, ok.evidence, "");
        if (r && r.ok) {
          const again = await dialog({ title: "Rebuild this CV now?", icon: "alert", confirm: "Rebuild",
            body: "<p>" + esc(d.skill) + " is saved. Rebuild this pack to put it on the CV. Your edits to this pack's cv.json are replaced.</p>" });
          if (again) {
            const q = await call("prepare_packs", { ids: [d.id], redo: true });
            if (q && q.ok) { Object.assign(S.run, { kind: "prepare", running: true, offset: 0, lines: [], exit: null, started: true, counts: { found: 1, position: 0, submitted: 0, needs_review: 0, skipped: 0 } }); S.stick = true; go("documents"); watchRun(); }
          } else { await loadDocuments(d.id); }
        }
        else toast((r && r.error) || "Could not save.", "bad");
        return;
      }
      case "unconfirm-skill": {
        const ok = await dialog({ title: "Remove " + d.skill + "?", confirm: "Remove", danger: true,
          body: "<p>It will no longer be listed on CVs built from now on. CVs already built keep it until you rebuild them.</p>" });
        if (!ok) return;
        const r = await call("remove_confirmed_experience", d.skill);
        if (r && r.ok) { toast(d.skill + " removed."); await loadPackDocs(d.id); }
        return;
      }
      case "latex-open": case "latex-reset": {
        S.docs.latex = { id: d.id, busy: true, tex: "", pages: [] }; renderDocuments();
        const r = await call(d.act === "latex-reset" ? "reset_pack_latex" : "get_pack_latex", d.id);
        S.docs.latex = r && r.ok ? { id: d.id, tex: r.tex, pages: r.pages || [], available: r.available, in_use: r.in_use, meta: r.source === "saved" ? "Your saved LaTeX." : "Generated from your CV." }
                                 : { id: d.id, tex: "", pages: [], error: (r && r.error) || "Could not open the LaTeX." };
        renderDocuments();
        return;
      }
      case "latex-compile": {
        const tex = ($("#cv-tex") || {}).value || "";
        const prev = S.docs.latex || { id: d.id };
        S.docs.latex = { ...prev, id: d.id, tex, busy: true, error: "" }; renderDocuments();
        const r = await call("compile_pack_latex", d.id, tex);
        if (r && r.ok) {
          S.docs.latex = { ...prev, id: d.id, tex, busy: false, live: false, error: "", pages: r.pages || [], warnings: r.warnings || [],
            meta: r.page_count + (r.page_count === 1 ? " page" : " pages") + (r.fill != null ? ", " + Math.round(r.fill * 100) + "% full" : "") + (r.tightened ? ", spacing tightened to fit one page" : "") };
        } else {
          S.docs.latex = { ...prev, id: d.id, tex, busy: false, error: (r && r.error) || "Compile failed." };
        }
        renderDocuments();
        return;
      }
      case "latex-use": {
        const r = await call("use_pack_latex_pdf", d.id);
        if (r && r.ok) { toast("This LaTeX PDF will be used for applications."); S.docs.latex = { ...S.docs.latex, in_use: true }; renderDocuments(); }
        return;
      }
      case "latex-use-standard": {
        const r = await call("use_standard_cv_pdf", d.id);
        if (r && r.ok) { toast("Switched back to the standard CV PDF."); S.docs.latex = { ...S.docs.latex, in_use: false }; await loadPackDocs(d.id); }
        else toast((r && r.error) || "Could not switch back to the standard CV.");
        return;
      }
      case "letter-variants": {
        xtra(d.id).busy = true; renderDocuments();
        const r = await call("generate_letter_variants", d.id);
        xtra(d.id).busy = false;
        if (r && r.ok) { xtra(d.id).variants = r.variants || []; if (!(r.variants || []).length) toast("No tones came back. Try again in a minute.", "bad"); }
        else toast((r && r.error) || "Could not write the other tones.", "bad");
        renderDocuments();
        return;
      }
      case "letter-pick": {
        const r = await call("choose_letter_variant", d.id, d.variant);
        if (r && r.ok) { toast("Cover letter replaced."); await loadPackDocs(d.id); }
        return;
      }
      case "export-calendar": {
        const r = await call("export_calendar", {});
        if (r && r.ok) toast("Saved " + plural(r.events, "event") + " to " + r.path);
        return;
      }
      case "revert-change": {
        const r = await call("revert_pack_change", d.id, d.chg);
        if (r && r.ok) {
          toast("Reverted change — rebuilding PDF…");
          await loadDocuments(d.id);
        }
        return;
      }
      case "revoke-pack": {
        const r = await call("revoke_jobs", { ids: [d.id] });
        if (r && r.ok) { toast("Revoked from queue."); S.docs.selectedId = null; await loadDocuments(); await refreshNextStep(); }
        return;
      }
      case "refresh-boards": {
        const r = await call("refresh_boards");
        if (r && r.ok) {
          Object.assign(S.run, { kind: "scan", running: true, offset: 0, lines: [], exit: null, started: true, counts: { found: 0, position: 0, submitted: 0, needs_review: 0, skipped: 0 } });
          S.stick = true; go("search"); watchRun();
        }
        return;
      }
      case "cancel-key": case "cancel-profile": return renderSettings();
      case "edit-profile": case "new-profile": { const ctl = $("#c-profiles"); if (!ctl) return; ctl.innerHTML = profileFormHtml(d.act === "edit-profile" ? (S.profiles || []).find((p) => p.id === S.activeProfile) : null); const first = ctl.querySelector("input"); if (first) first.focus(); return; }
      case "save-profile": {
        const v = (id) => (($("#pf-" + id) || {}).value || "").trim(), form = { id: v("id"), roles: v("roles"), headline: v("headline") };
        if (!form.id) form.name = v("name"); if (v("resume")) form.resume_path = v("resume");
        const r = await call("save_profile", form);
        if (r && r.ok) { toast("Profile saved."); S.profiles = r.profiles; S.activeProfile = r.active; if (!form.id) { await switchProfile(r.profile.id); } else { renderShell(); renderSettings(); } }
        else toast((r && r.error) || "Could not save.", "bad"); return;
      }
      case "edit-watchlist": { const ctl = $("#c-watch"); if (!ctl) return; ctl.innerHTML = '<span class="keybox"><textarea class="input" id="wl-text" rows="3" placeholder="One company per line" spellcheck="false" aria-label="Watched companies">' + esc(((S.info || {}).watchlist || []).join("\n")) + '</textarea><button class="btn primary" data-act="save-watchlist">Save</button><button class="btn" data-act="cancel-key">Cancel</button></span>'; $("#wl-text").focus(); return; }
      case "save-watchlist": { const r = await call("save_watchlist", ($("#wl-text") || {}).value || ""); if (r && r.ok) { toast(r.companies.length ? "Watching " + plural(r.companies.length, "company") + "." : "Watchlist cleared."); await refreshInfo(); renderSettings(); } return; }
      case "edit-portal-pw": { const ctl = $("#c-portal-pw"); if (!ctl) return; ctl.innerHTML = '<span class="keybox"><input class="input" type="password" id="ki-portal-pw" placeholder="Portal sign-up password" autocomplete="off" spellcheck="false" aria-label="Portal sign-up password"><button class="btn primary" data-act="save-portal-pw">Save</button><button class="btn" data-act="cancel-key">Cancel</button></span>'; $("#ki-portal-pw").focus(); return; }
      case "save-portal-pw": { const r = await call("save_portal_password", ($("#ki-portal-pw") || {}).value || ""); if (r && r.ok) { toast("Portal password saved."); await refreshInfo(); renderSettings(); } return; }
      case "google-signin": { S.gateError = ""; const r = await call("google_sign_in"); if (r && r.ok) { await refreshInfo(); renderShell(); watchSignIn(); } return; }
      case "cancel-signin": { await call("cancel_google_sign_in"); await new Promise((res) => setTimeout(res, 600)); await refreshInfo(); renderShell(); return; }
      case "retry-session": { await call("session_check"); await refreshInfo(); renderShell(); if (S.info && S.info.session && S.info.session.signed_in) onSignedIn(); return; }
      case "disconnect-sync": { await call("disconnect_sync"); S.apps.rows = null; toast("Signed out. Your applications stay on this computer."); await refreshInfo(); renderSettings(); return; }
      case "delete-account": {
        const email = (S.info && (S.info.cloud && S.info.cloud.email || S.info.session && S.info.session.email)) || "";
        S._delEmail = "";
        const ok = await dialog({
          title: "Delete your account?", icon: "alert", danger: true, confirm: "Delete account",
          body: "<p>This permanently removes your account, saved resumes, and synced application history from job-finder.space. Local files on this computer stay intact.</p>" +
            '<div class="field" style="margin-top:12px"><label for="del-confirm-email">Type your email (' + esc(email) + ') to confirm</label>' +
            '<input class="input" id="del-confirm-email" type="email" placeholder="' + esc(email) + '" autocomplete="off"></div>',
        });
        if (!ok) return;
        const typed = S._delEmail || "";
        if (!typed.trim()) { toast("Type your email to confirm.", "bad"); return; }
        const r = await call("delete_account", typed.trim());
        if (r && r.ok) { S.apps.rows = null; toast("Account deleted from job-finder.space."); await refreshInfo(); renderShell(); }
        return;
      }
      case "sync-cloud": { const r = await call("sync_cloud_now"); if (r && r.ok) toast(r.pushed ? "Added " + plural(r.pushed, "application") + " to job-finder.space." : "job-finder.space is up to date."); else toast((r && r.error) || "Sync failed.", "bad"); await refreshInfo(); renderSettings(); return; }
      case "stop": return void call("stop_scan");
      case "goto-settings": return go("settings");
      case "toggle-sidebar": $("#side-toggle").click(); break;
      case "choose-ws": { const r = await call("choose_workspace"); if (r && r.ok) { S.info = r.state; S.apps.rows = null; hydrateForm(); toast("Folder changed."); go(S.view); } return; }
      case "build-profile": { const r = await call("choose_resume_and_build_profile"); if (r && r.ok) { go("search"); Object.assign(S.run, { kind: "scan", running: true, started: true, offset: 0, lines: [], exit: null }); renderRunStatus(); renderLog(true); watchRun(); } return; }
      case "import-profile": { const r = await call("choose_profile_and_import"); if (r && r.ok) { toast("Profile imported" + (r.name ? " for " + r.name : "") + "."); await refreshInfo(); hydrateForm(); renderView(); } else if (r && r.error) toast(r.error, "bad"); return; }
      case "open-signin": { toast("Opening Chrome…"); const r = await call("open_signin"); toast(r && r.ok ? "Chrome is open. Sign in, then close it before a run." : (r && r.error) || "Could not open Chrome.", r && r.ok ? undefined : "bad"); return; }
      case "report": { const r = await call("problem_report"); if (r && r.ok) { try { await navigator.clipboard.writeText(r.text); toast("Report copied. Paste it into the email."); } catch (_) { toast("Could not copy the report. Open the log files instead.", "bad"); } call("open_url", "mailto:hello@job-finder.space?subject=Job%20Finder%20problem"); } return; }
      case "sched-on": { const t = ($("#sched-time") || {}).value || "08:00"; const [h, m] = t.split(":").map(Number);
        const r = await call("set_schedule", true, h, m, false); if (r && r.ok) { toast("Daily practice run scheduled for " + t + "."); S.sched = await call("schedule_status"); renderSettings(); } else toast((r && r.error) || "Could not schedule.", "bad"); return; }
      case "sched-off": { await call("set_schedule", false); S.sched = await call("schedule_status"); toast("Daily run turned off."); renderSettings(); return; }
      case "add-mailbox": { const ctl = $("#c-mailbox"); if (!ctl) return; ctl.innerHTML = '<span class="keybox"><input class="input" id="mb-user" type="email" placeholder="you@gmail.com" autocomplete="off" aria-label="Mailbox address"><input class="input" id="mb-pass" type="password" placeholder="App password" autocomplete="off" aria-label="App password"><button class="btn primary" data-act="save-mailbox">Connect</button><button class="btn" data-act="cancel-key">Cancel</button></span>'; $("#mb-user").focus(); return; }
      case "save-mailbox": { const r = await call("save_mailbox", $("#mb-user").value, $("#mb-pass").value, ""); if (r && r.ok) { toast("Mailbox connected."); await refreshInfo(); renderSettings(); } else toast((r && r.error) || "Could not connect.", "bad"); return; }
      case "gmail-sign-in": { toast("Finish signing in in your browser (read-only access to your mail)…"); const r = await call("gmail_sign_in"); if (r && r.ok) { toast("Signed in with Google" + (r.email ? " as " + r.email : "") + "."); await refreshInfo(); renderSettings(); } else toast((r && r.error) || "Could not sign in.", "bad"); return; }
      case "gmail-sign-out": { await call("gmail_sign_out"); toast("Signed out of Google. The saved sign-in was deleted from this Mac."); await refreshInfo(); renderSettings(); return; }
      case "disconnect-mailbox": { await call("disconnect_mailbox"); toast("Mailbox disconnected."); await refreshInfo(); renderSettings(); return; }
      case "check-replies": { toast("Checking your mailbox…"); const r = await call("check_replies_now"); if (r && r.ok) { toast(r.updated ? plural(r.updated, "application") + " moved forward." : "No new replies found (" + r.checked + " messages read)."); await loadApps(true); await refreshInfo(); } else toast((r && r.error) || "Could not check.", "bad"); return; }
      case "edit-answers": return void openAnswersEditor();
      case "edit-about": return void openAboutYou();
      case "start-tour": return void startTour();
      case "install-browser": await call("ensure_browser"); await refreshInfo(); renderSettings(); watchBrowser(); return;
      case "nudge-copy": case "nudge-mail": case "nudge-snooze": case "nudge-dismiss": return nudgeAct(d.act, d.nudgeUrl);
      case "export-apps": { const r = await call("export_applications"); toast(r && r.ok ? "Saved " + plural(r.count, "application") + " to Downloads." : (r && r.error) || "Could not export.", r && r.ok ? "" : "bad"); return; }
      case "sync": { if (S.apps.syncing) return; S.apps.syncing = true; renderView(); const r = await call("sync_cloud_now"); S.apps.syncing = false;
        if (r && r.ok) toast(r.pushed ? "Added " + plural(r.pushed, "application") + " to your account." : "Your account is up to date."); else toast((r && r.error) || "Sync failed.", "bad"); await loadApps(true); await refreshInfo(); renderView(); return; }
      case "more": S.apps.limit += 200; renderAppsBody(); return;
      case "open-scan-browser": {
        const r = await call("open_scan_browser", d.site);
        if (r && r.ok) toast("Opened the scan browser. Sign in there, then press Check again.");
        else toast((r && r.error) || "Could not open the scan browser.", "bad");
        return;
      }
      case "toggle-audit": { try { localStorage.setItem("jf.auditHidden", auditOpen() ? "1" : ""); } catch (_) {} renderApply(); return; }
      case "clear-audit": { S.apply.results = []; S.apply.openAudit = new Set(); renderApply(); return; }
      case "toggle-audit-job": {
        const set = S.apply.openAudit || (S.apply.openAudit = new Set()), i = Number(d.auditJob);
        if (set.has(i)) set.delete(i); else set.add(i);
        renderApply(); return;
      }
      case "toggle-preflight": { try { localStorage.setItem("jf.preflightHidden", pfOpen() ? "1" : ""); } catch (_) {} refreshHealthUi(); return; }
      case "recheck": { S.health.preflight = null; refreshHealthUi(); await loadPreflight(); return; }
      case "toggle-dropped": { S.review.showDropped = !S.review.showDropped; renderReview(); return; }
      case "copy-log": { try { await navigator.clipboard.writeText(S.run.lines.join("\n")); toast("Log copied."); } catch (_) { toast("Could not copy the log.", "bad"); } return; }
      case "open-logs": return void call("open_path", "logs");
      case "backup": return void doBackup();
      case "restore-backup": return void doRestore();
      case "start-demo": return void startDemo();
      case "exit-demo": return void exitDemo();
      case "check-update": { const r = await call("check_update"); S.update = r && r.ok ? r : S.update; renderShell(); if (S.view === "settings") renderSettings(); if (r && r.ok && !r.newer) toast("You are on the latest version."); return; }
    }
  });
  document.addEventListener("submit", async (e) => {
    const f = e.target.closest("[data-slot-form]");
    if (!f) return;
    e.preventDefault();
    const id = f.dataset.slotForm;
    const sel = (S.docs.packs || []).find((p) => p.id === id) || {};
    const r = await call("set_interview_slot", id, $("#slot-day").value, $("#slot-time").value, $("#slot-note").value, sel.role || "", sel.company || "");
    if (r && r.ok) { toast($("#slot-day").value ? "Interview slot saved." : "Interview slot removed."); xtra(id).slot = (r.slots || []).find((z) => String(z.job_id) === String(id)) || null; }
  });
  $("#update-chip").addEventListener("click", () => S.update && call("open_url", S.update.url));

  /* ── Start-up ────────────────────────────────────────────────────────────── */
  let lastFocusRefresh = 0;
  window.addEventListener("focus", () => { if (Date.now() - lastFocusRefresh > 1500) { lastFocusRefresh = Date.now(); refreshInfo().then(() => { if (S.view === "settings") renderSettings(); }); } });
  async function refreshInfo() { const s = await call("get_state"); if (s && s.workspace) { S.info = s; renderShell(); } return s; }
  function hydrateForm() {
    const p = S.info.prefs;
    Object.assign(S.form, {
      topics: p.topics || [], level: ["all", "intern", "graduate", "experienced"].includes(p.level) ? p.level : "all",
      roles: p.roles || [], location: p.location || "",
      timeframe: ["24h", "48h", "1w", "1m"].includes(p.timeframe) ? p.timeframe : "1m",
      min_ats: p.min_ats, title_keywords: p.title_keywords || [], skip_portals: p.skip_portals || [],
      primary_ai: (S.info.app_prefs || {}).primary_ai || "auto",
      headless: !!(S.info.app_prefs || {}).headless,
    });
  }
  function watchBrowser() {
    if (S._bt) return;
    S._bt = setInterval(async () => { const s = await refreshInfo(); if (S.view === "settings") renderSettings(); if (!s || !s.browser.installing) { clearInterval(S._bt); S._bt = null; } }, 3000);
  }

  /* ── Saved answers: a form instead of a JSON file ────────────────────────── */
  async function openAnswersEditor() {
    const data = await call("get_saved_answers");
    if (!data || !data.ok) { toast("Could not open your saved answers.", "bad"); return; }
    const max = data.max_entries, maxChars = data.max_chars;
    const items = data.items.length ? data.items.slice() : [{ question: "", answer: "" }];
    const wrap = document.createElement("div"); wrap.className = "scrim";
    const rowHtml = (it, i) => '<div class="aa-item" data-i="' + i + '"><div class="aa-head"><label for="aa-q-' + i + '">Question</label>' +
      '<button type="button" class="btn quiet" data-aa="delete" data-i="' + i + '" aria-label="Delete this answer">Delete</button></div>' +
      '<input class="input" id="aa-q-' + i + '" data-aa-q="' + i + '" maxlength="200" value="' + esc(it.question) + '" placeholder="e.g. Why do you want to work here?">' +
      '<label for="aa-a-' + i + '">Your answer</label>' +
      '<textarea class="input" id="aa-a-' + i + '" data-aa-a="' + i + '" rows="3" maxlength="' + maxChars + '" placeholder="Write it the way you want it typed">' + esc(it.answer) + "</textarea></div>";
    const draw = () => {
      const unused = data.suggestions.filter((q) => !items.some((it) => it.question.trim().toLowerCase() === q.toLowerCase()));
      wrap.innerHTML = '<div class="dialog wide" role="dialog" aria-modal="true" aria-labelledby="aa-title"><h2 id="aa-title">Saved answers</h2>' +
        "<p>Answers to questions your profile does not cover. When a form asks the same thing, the agent types your answer exactly as written instead of guessing.</p>" +
        '<div class="aa-list">' + items.map(rowHtml).join("") + "</div>" +
        '<div class="aa-add">' + (items.length < max ? '<button type="button" class="btn" data-aa="add">+ Add an answer</button>' : '<span class="d">You have reached the limit of ' + max + ".</span>") +
        unused.slice(0, 4).map((q) => '<button type="button" class="chip" data-aa="suggest" data-q="' + esc(q) + '">' + esc(q) + "</button>").join("") + "</div>" +
        '<div class="btns"><button type="button" class="btn" data-aa="cancel">Cancel</button><button type="button" class="btn primary" data-aa="save">Save</button></div></div>';
    };
    const collect = () => $all(".aa-item", wrap).forEach((el) => { items[Number(el.dataset.i)] = { question: $("[data-aa-q]", el).value, answer: $("[data-aa-a]", el).value }; });
    const close = () => { document.removeEventListener("keydown", onKey, true); wrap.remove(); };
    const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); close(); } };
    wrap.addEventListener("click", async (e) => {
      const b = e.target.closest("[data-aa]");
      if (!b) { if (e.target === wrap) close(); return; }
      collect();
      const act = b.dataset.aa;
      if (act === "cancel") return close();
      if (act === "add") { items.push({ question: "", answer: "" }); draw(); const last = $all(".aa-item", wrap).pop(); if (last) $("[data-aa-q]", last).focus(); return; }
      if (act === "suggest") {
        const entry = { question: b.dataset.q, answer: "" }, blank = items.findIndex((it) => !it.question.trim() && !it.answer.trim());
        if (blank >= 0) items[blank] = entry; else items.push(entry);
        draw(); const el = $('[data-aa-a="' + items.indexOf(entry) + '"]', wrap); if (el) el.focus(); return;
      }
      if (act === "delete") { items.splice(Number(b.dataset.i), 1); if (!items.length) items.push({ question: "", answer: "" }); draw(); return; }
      if (act === "save") {
        if (items.some((it) => Boolean(it.question.trim()) !== Boolean(it.answer.trim()))) { toast("Each answer needs both a question and an answer.", "bad"); return; }
        const r = await call("save_saved_answers", items);
        if (r && r.ok) { close(); toast(r.saved ? plural(r.saved, "answer") + " saved." : "Saved answers cleared."); } else toast("Could not save.", "bad");
      }
    });
    document.addEventListener("keydown", onKey, true); draw(); $("#overlay").appendChild(wrap);
    const first = $("[data-aa-q]", wrap); if (first) first.focus();
  }

  /* ── Moving the window by its top bar ───────────────────────────────────── */
  (function enableWindowDrag() {
    let start = null, pending = null, raf = 0;
    const flush = () => { raf = 0; if (pending && start) { call("drag_to", pending.dx, pending.dy); pending = null; } };
    document.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || !e.target.closest("[data-drag]") || e.target.closest("button, a, input, select, textarea, [data-nav]")) return;
      if (e.detail === 2) { call("zoom_window"); return; }
      start = { x: e.screenX, y: e.screenY }; call("drag_start"); e.preventDefault();
    });
    document.addEventListener("mousemove", (e) => {
      if (!start) return;
      if (e.buttons !== 1) { start = null; return; }
      pending = { dx: e.screenX - start.x, dy: e.screenY - start.y };
      if (!raf) raf = requestAnimationFrame(flush);
    });
    const stop = () => { start = null; pending = null; };
    document.addEventListener("mouseup", stop); window.addEventListener("blur", stop);
  })();

  /* ── About you: the questions a resume cannot answer ─────────────────────── */
  async function openAboutYou() {
    const data = await call("get_about_you");
    if (!data || !data.ok) { toast("Could not open the questions.", "bad"); return false; }
    return new Promise((resolve) => {
      const wrap = document.createElement("div"); wrap.className = "scrim";
      const close = (saved) => { document.removeEventListener("keydown", onKey, true); wrap.remove(); resolve(saved); };
      const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); close(false); } };
      document.addEventListener("keydown", onKey, true);
      if (!data.exists) {
        wrap.innerHTML = '<div class="dialog" role="dialog" aria-modal="true"><h2>Create your profile first</h2><p>These questions are saved into your profile, so build it from your resume first. It takes a minute, and then come back here.</p><div class="btns"><button type="button" class="btn primary" data-ab="close">OK</button></div></div>';
        wrap.addEventListener("click", (e) => { if (e.target.closest('[data-ab="close"]') || e.target === wrap) close(false); });
        $("#overlay").appendChild(wrap); return;
      }
      const values = {}; data.fields.forEach((f) => { values[f.key] = f.value !== null && f.value !== undefined && f.value !== "" ? f.value : (f.kind === "multi" ? [] : (f.default || (f.kind === "bool" ? null : ""))); });
      const control = (f) => {
        const id = "ab-" + f.key;
        if (f.kind === "bool") return '<div class="seg" role="group" aria-label="' + esc(f.label) + '"><button type="button" data-ab-bool="' + f.key + ':yes" aria-pressed="' + (values[f.key] === true) + '">Yes</button><button type="button" data-ab-bool="' + f.key + ':no" aria-pressed="' + (values[f.key] === false) + '">No</button></div>';
        if (f.kind === "multi") return '<div class="chips">' + f.options.map((o) => '<button type="button" class="chip pick" data-ab-multi="' + f.key + ":" + esc(o) + '" aria-pressed="' + values[f.key].includes(o) + '">' + esc(o) + "</button>").join("") + "</div>";
        const list = f.options ? '<datalist id="' + id + '-dl">' + f.options.map((o) => '<option value="' + esc(o) + '">').join("") + "</datalist>" : "";
        return '<input class="input" id="' + id + '" data-ab-text="' + f.key + '" maxlength="200" value="' + esc(values[f.key]) + '"' + (f.options ? ' list="' + id + '-dl"' : "") + ' placeholder="' + esc(f.placeholder || (f.options ? "Pick one or type your own" : "")) + '" autocomplete="off">' + list;
      };
      const draw = () => {
        let last = "";
        const body = data.fields.map((f) => {
          const h = f.section !== last ? '<div class="ab-sec">' + esc(f.section) + "</div>" : ""; last = f.section;
          return h + '<div class="ab-q"><label for="ab-' + f.key + '">' + esc(f.label) + (f.required ? ' <span class="req" aria-label="needed">*</span>' : "") + "</label>" + control(f) + (f.help ? '<div class="d">' + esc(f.help) + "</div>" : "") + "</div>";
        }).join("");
        wrap.innerHTML = '<div class="dialog wide" role="dialog" aria-modal="true" aria-labelledby="ab-title"><h2 id="ab-title">A few things your resume cannot say</h2>' +
          "<p>Application forms ask these. The agent types exactly what you choose here, and never guesses. Stars are needed; the rest are optional.</p>" +
          '<div class="ab-list">' + body + "</div>" +
          '<div class="btns"><button type="button" class="btn" data-ab="close">Not now</button><button type="button" class="btn primary" data-ab="save">Save</button></div></div>';
      };
      const collectText = () => $all("[data-ab-text]", wrap).forEach((el) => { values[el.dataset.abText] = el.value; });
      wrap.addEventListener("click", async (e) => {
        const b = e.target.closest("button"); if (!b) { if (e.target === wrap) close(false); return; }
        collectText();
        if (b.dataset.abBool) { const [k, v] = b.dataset.abBool.split(":"), want = v === "yes"; values[k] = values[k] === want ? null : want; const list = $(".ab-list", wrap), top = list ? list.scrollTop : 0; draw(); const again = $(".ab-list", wrap); if (again) again.scrollTop = top; return; }
        if (b.dataset.abMulti) { const i = b.dataset.abMulti.indexOf(":"), k = b.dataset.abMulti.slice(0, i), o = b.dataset.abMulti.slice(i + 1); values[k] = values[k].includes(o) ? values[k].filter((x) => x !== o) : values[k].concat(o); const list = $(".ab-list", wrap), top = list ? list.scrollTop : 0; draw(); const again = $(".ab-list", wrap); if (again) again.scrollTop = top; return; }
        if (b.dataset.ab === "close") return close(false);
        if (b.dataset.ab === "save") {
          const missing = data.fields.filter((f) => f.required && (f.kind === "multi" ? !values[f.key].length : f.kind === "bool" ? values[f.key] === null : !String(values[f.key]).trim()));
          if (missing.length) { toast("Still needed: " + missing.map((f) => f.label.replace(/\?$/, "")).join(", ") + ".", "bad"); return; }
          const r = await call("save_about_you", values);
          if (r && r.ok) { close(true); toast("Saved to your profile."); await refreshInfo(); renderView(); }
          else toast((r && r.error) || "Could not save.", "bad");
        }
      });
      draw(); $("#overlay").appendChild(wrap);
      const first = $("input", wrap); if (first) first.focus();
    });
  }

  /* ── Guided tour ─────────────────────────────────────────────────────────── */
  const TOUR = [
    { view: "settings", sel: "#c-gemini", title: "Add an AI key", text: "The agent needs one provider to read job pages and tailor CVs. Gemini has a free tier. Keys stay in a file on this Mac." },
    { view: "settings", sel: '[data-act="build-profile"], [data-act="import-profile"]', title: "Create your profile", text: "Build it from your resume, or import a profile.json you already have. Every form and tailored CV is grounded in it." },
    { view: "settings", sel: '[data-act="edit-about"]', title: "Tell us what your resume cannot", text: "Forms ask where you can work, whether you need a visa, when you can start and what you want to earn. Answer once and the agent uses it.", cta: "Answer now" },
    { view: "settings", sel: '[data-act="open-signin"]', title: "Sign in to job sites", text: "LinkedIn, Indeed, Reed and MyGreenhouse work best when you are signed in. Open Chrome once, sign in, and future runs reuse it." },
    { view: "settings", sel: "#c-portal-pw", title: "Portal sign-up password", text: "Optional. Stored privately in .env for portals like Workday or Reed that require creating an account with email and password." },
    { view: "settings", sel: "#c-sync", title: "Saved to your account", text: "Your applications sync to your job-finder.space account automatically. Use Sync now anytime to push or refresh." },
    { view: "settings", sel: "#c-mailbox", title: "See replies automatically", text: "Optional. Connect your mailbox with an app password and employer replies, interviews and rejections are marked for you." },
    { view: "settings", sel: '[data-act="edit-answers"]', title: "Write answers once", text: "For questions your profile cannot answer, such as why you want the job. The agent types your answer word for word instead of guessing." },
    { view: "settings", sel: "#sched-time", title: "Run every morning", text: "Optional. Pick a time and a daily run starts by itself, even when the app is closed." },
    { view: "search", sel: '[data-tags="topics"]', title: "1. Search for jobs", text: "Add one or more topics/roles, pick a level and location. Use Dry-run to inspect the search funnel, or Run to save scored jobs into an Excel workbook." },
    { view: "review", sel: '[data-nav="review"]', title: "2. Review and approve", text: "Tick the jobs you want to apply for, or approve everything above a minimum ATS score." },
    { view: "documents", sel: '[data-nav="documents"]', title: "3. Prepare & review documents", text: "Prepare tailored 1-page CVs, fit analyses, and cover letters for approved jobs, inspect them, and click Docs OK before applying." },
    { view: "apply", sel: '[data-nav="apply"]', title: "4. Preview and Apply", text: "Only signed-off jobs appear here. Start with Preview to watch the agent fill forms, then Submit when ready." },
    { view: "apps", sel: '[data-nav="apps"]', title: "5. Track applications", text: "Every submitted or in-progress application is tracked here and synced to your account." },
  ];

  async function startTour(from) {
    let i = 0;
    const layer = document.createElement("div"); layer.className = "tour"; $("#overlay").appendChild(layer);
    const closeLayer = () => { layer.remove(); document.removeEventListener("keydown", onKey, true); window.removeEventListener("resize", place); };
    const finish = () => { closeLayer(); call("save_app_prefs", { tour_done: true }); go("search"); };
    const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); finish(); } else if (e.key === "ArrowRight" || e.key === "Enter") { e.preventDefault(); next(); } else if (e.key === "ArrowLeft") { e.preventDefault(); back(); } };
    document.addEventListener("keydown", onKey, true);
    let current = null;
    function place() {
      if (!current) return; const r = current.el.getBoundingClientRect(), pad = 6;
      const hole = $(".tour-hole", layer), card = $(".tour-card", layer);
      Object.assign(hole.style, { left: r.left - pad + "px", top: r.top - pad + "px", width: r.width + pad * 2 + "px", height: r.height + pad * 2 + "px" });
      const cw = 370, ch = card.offsetHeight || 170;
      let left = Math.min(Math.max(12, r.left), window.innerWidth - cw - 12), top = r.bottom + 16;
      if (top + ch > window.innerHeight - 12) top = Math.max(12, r.top - ch - 16);
      Object.assign(card.style, { left: left + "px", top: top + "px", width: cw + "px" });
    }
    async function show(n) {
      const step = TOUR[n]; go(step.view); await new Promise((res) => setTimeout(res, 110));
      const el = document.querySelector(step.sel);
      if (!el) return n >= i ? next(n + 1) : back(n - 1);
      el.scrollIntoView({ block: "center" }); current = { el, step, n };
      const total = TOUR.length;
      layer.innerHTML = '<div class="tour-hole"></div><div class="tour-card" role="dialog" aria-label="Guided tour"><div class="tour-n">Step ' + (n + 1) + " of " + total + "</div><h3>" + esc(step.title) + "</h3><p>" + esc(step.text) + '</p><div class="tour-btns"><button class="btn quiet" data-t="skip">Skip tour</button><span class="grow"></span>' +
        (n > 0 ? '<button class="btn" data-t="back">Back</button>' : "") + '<button class="btn primary" data-t="next">' + (n === total - 1 ? "Done" : "Next") + "</button></div></div>";
      if (step.cta) { const nx = $('[data-t="next"]', layer); nx.insertAdjacentHTML("beforebegin", '<button class="btn primary" data-t="cta">' + esc(step.cta) + "</button>"); nx.classList.remove("primary"); }
      i = n; place();
      ($('[data-t="cta"]', layer) || $('[data-t="next"]', layer)).focus();
    }
    function next(n) { const to = typeof n === "number" ? n : i + 1; if (to >= TOUR.length) return finish(); show(to); }
    function back(n) { const to = typeof n === "number" ? n : i - 1; if (to < 0) return; show(to); }
    layer.addEventListener("click", (e) => { const b = e.target.closest("[data-t]"); if (!b) return; if (b.dataset.t === "cta") { const resumeAt = i + 1; closeLayer(); openAboutYou().then(() => startTour(resumeAt)); return; }
      ({ next, back, skip: finish })[b.dataset.t](); });
    window.addEventListener("resize", place);
    show(typeof from === "number" ? from : 0);
  }

  async function init() {
    let first = "search"; try { first = sessionStorage.getItem("jf.view") || "search"; sessionStorage.removeItem("jf.view"); } catch (_) {}
    renderShell(); go(first);
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyTheme); applyTheme(); initSidebar();
    const s = await refreshInfo(); if (!s || !s.workspace) return;
    restoreWindowPrefs(s);
    renderShell();
    if (s.session && s.session.signing_in) watchSignIn();
    if (!(s.session && s.session.signed_in)) return;
    if (s.running) { S.run.running = true; S.run.started = true; watchRun(); }
    if (s.browser && s.browser.installing) watchBrowser();
    onSignedIn();
  }

  /* ── App polish: saved window prefs, what's new, first-run checklist, logs, bulk approve, shortcuts ── */
  let prefsTimer = null;
  function saveWindowPrefs() { clearTimeout(prefsTimer); prefsTimer = setTimeout(() => call("save_window_prefs", { theme: themePref(), zoom: zoomLevel }, "main"), 250); }
  function restoreWindowPrefs(info) {
    const wp = (info && info.window_prefs) || {};
    if (!wp.theme && !wp.zoom) { saveWindowPrefs(); return; }   // nothing saved yet: keep this window's own choice and store it
    if (wp.theme) { try { localStorage.setItem("jf.theme", wp.theme); } catch (_) {} applyTheme(); }
    if (wp.zoom && ZOOM_STEPS.includes(wp.zoom)) applyZoom(wp.zoom, false);
  }
  function trapTab(e, root) {
    const f = $all('button:not([disabled]), input:not([disabled]), select, textarea, a[href], [tabindex]:not([tabindex="-1"])', root).filter((x) => x.offsetParent !== null);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && (document.activeElement === first || !root.contains(document.activeElement))) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }
  function overlayDialog(title, bodyHtml, extraClass) {
    const wrap = document.createElement("div"); wrap.className = "scrim";
    wrap.innerHTML = '<div class="dialog ' + (extraClass || "") + '" role="dialog" aria-modal="true" aria-labelledby="ov-t"><h2 id="ov-t">' + esc(title) + "</h2>" + bodyHtml +
      '<div class="btns"><button class="btn primary" data-ov-close>Close</button></div></div>';
    const opener = document.activeElement;
    const close = () => { document.removeEventListener("keydown", onKey, true); wrap.remove(); if (opener && opener.focus) opener.focus(); };
    const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); close(); } else if (e.key === "Tab") trapTab(e, wrap); };
    wrap.addEventListener("click", (e) => { if (e.target === wrap || e.target.closest("[data-ov-close]")) close(); });
    document.addEventListener("keydown", onKey, true);
    $("#overlay").appendChild(wrap);
    ($("[data-ov-close]", wrap) || wrap).focus();
    return wrap;
  }

  /* What's new (after an update) */
  async function showWhatsNew() {
    const r = await call("whats_new");
    if (!r || !r.ok || !r.show) return;
    const body = '<div class="whats-new">' + r.releases.map((rel) => "<h3>Version " + esc(rel.version) + "</h3>" +
      rel.sections.map((s) => '<div class="wn-sec">' + esc(s.title) + "</div><ul>" + s.items.map((i) => "<li>" + renderInlineMd(i) + "</li>").join("") + "</ul>").join("")).join("") + "</div>";
    await dialog({ title: "What's new in Job Finder " + r.version, body, confirm: "Got it", infoOnly: true });
    call("dismiss_whats_new");
  }

  /* First-run checklist */
  function onboardingSteps() {
    const o = S.info && S.info.onboarding; if (!o) return [];
    const steps = o.steps.map((st) => Object.assign({}, st));
    const keys = Object.values((S.info && S.info.keys) || {}).filter((k) => k.set).length;
    const pf = S.health.preflight, gem = pf && pf.items.find((i) => i.id === "gemini"), chrome = pf && pf.items.find((i) => i.id === "chrome");
    const key = steps.find((st) => st.id === "key");
    if (key && key.done && keys === 1 && S.info.keys.gemini && S.info.keys.gemini.set && gem && gem.level === "bad") { key.done = false; key.label = "AI key rejected"; key.button = "Fix key"; }
    const at = steps.findIndex((st) => st.id === "key") + 1;
    steps.splice(at, 0, { id: "chrome", label: "Chrome signed in to LinkedIn, Google, Indeed", done: !!(chrome && chrome.level === "ok"), pending: !pf, signin: true });
    return steps;
  }
  function onboardingHtml() {
    const o = S.info && S.info.onboarding;
    if (!o || o.dismissed) return "";
    const steps = onboardingSteps(), done = steps.filter((st) => st.done).length;
    if (done === steps.length) return "";
    const open = !o.collapsed;
    const act = (st) => st.done || st.pending ? "" : st.signin
      ? '<span class="onb-acts">' + [["linkedin", "LinkedIn"], ["google", "Google"], ["indeed", "Indeed"]].map(([k, l]) => '<button type="button" class="btn quiet" data-act="open-scan-browser" data-site="' + k + '">' + l + "</button>").join("") + "</span>"
      : '<button class="btn" ' + (st.act ? 'data-act="' + esc(st.act) + '"' : 'data-goto="' + esc(st.goto) + '"') + ">" + esc(st.button || "Go") + "</button>";
    return '<section class="card onb" id="onboarding" aria-label="Getting started"><div class="card-head"><h2>Get started</h2><span class="sub num">' + done + " of " + steps.length + ' done</span><div class="right">' +
      '<button class="btn quiet" data-act="onb-toggle" aria-expanded="' + open + '" aria-controls="onb-body">' + (open ? "Collapse" : "Show") + '</button><button class="btn quiet" data-act="onb-dismiss">Hide</button></div></div>' +
      (open ? '<div class="checklist" id="onb-body">' + steps.map((st) => '<div class="check ' + (st.done ? "done" : "") + '"><span class="tick">' + icon("check") + '</span><div class="t">' + esc(st.label) + (st.done ? ' <span class="sr-only">(done)</span>' : "") + "</div>" + act(st) + "</div>").join("") + "</div>" : "") + "</section>";
  }

  /* Log viewer and diagnostics */
  async function openLogViewer() {
    const wrap = overlayDialog("Logs", '<div class="log-tools"><label class="check-inline"><input type="checkbox" id="lv-err"> Errors only</label><span class="help" id="lv-files"></span><button class="btn quiet" id="lv-copy" type="button">Copy shown</button></div><div class="log log-view" id="lv-log" role="log" aria-label="Log lines" tabindex="0"></div>', "wide-dialog");
    let shown = [];
    const load = async () => {
      const r = await call("read_logs", $("#lv-err", wrap).checked);
      if (!r || !r.ok) return;
      shown = r.lines.map((l) => l.text);
      $("#lv-files", wrap).textContent = r.files.length ? r.files.join(", ") : "No log files yet";
      const box = $("#lv-log", wrap);
      box.innerHTML = r.lines.length ? r.lines.map((l) => '<div class="ln' + (/\b(ERROR|CRITICAL|FATAL|Traceback|Exception)\b/.test(l.text) ? " err" : "") + '">' + esc(l.text) + "</div>").join("") : '<div class="ln dim">' + ($("#lv-err", wrap).checked ? "No errors in the recent logs." : "Nothing logged yet.") + "</div>";
      box.scrollTop = box.scrollHeight;
    };
    $("#lv-err", wrap).addEventListener("change", load);
    $("#lv-copy", wrap).addEventListener("click", async () => { try { await navigator.clipboard.writeText(shown.join("\n")); toast("Copied."); } catch (_) { toast("Could not copy.", "bad"); } });
    load();
  }
  async function copyDiagnostics() {
    const r = await call("save_diagnostics");
    if (!r || !r.ok) return;
    let copied = true;
    try { await navigator.clipboard.writeText(r.text); } catch (_) { copied = false; }
    toast("Diagnostics saved to " + r.path + (copied ? " and copied." : "."));
  }

  /* Bulk approve with undo (Review) */
  function bulkCandidates(platform, coreOnly) {
    return (S.review.jobs || []).filter((j) => !j.approved && (!platform || (j.platform || "") === platform) && (!coreOnly || /core/i.test(j.match || "")));
  }
  function bulkUndoHtml() {
    const b = S.review.lastBulk; if (!b) return "";
    return '<div class="bulk-undo" role="status"><span>Approved ' + plural(b.count, "job") + (b.label ? " (" + esc(b.label) + ")" : "") + '.</span><button class="btn quiet" data-act="bulk-undo">Undo</button></div>';
  }
  async function bulkApprove() {
    const names = [...new Set((S.review.jobs || []).filter((j) => !j.approved).map((j) => j.platform).filter(Boolean))].sort();
    const choice = await dialog({
      title: "Bulk approve", confirm: "Approve",
      body: '<div class="bulk-form"><p class="help">Approves every pending job that matches. You can undo it right after.</p>' +
        '<div class="field"><label class="label" for="bulk-platform">Platform</label><select class="select" id="bulk-platform"><option value="">All platforms</option>' + names.map((n) => '<option value="' + esc(n) + '">' + esc(n) + "</option>").join("") + "</select></div>" +
        '<label class="check-inline"><input type="checkbox" id="bulk-core"> Core matches only</label>' +
        '<p class="bulk-count" id="bulk-count" aria-live="polite">' + plural(bulkCandidates("", false).length, "job") + " will be approved.</p></div>",
      collect: (w) => ({ platform: $("#bulk-platform", w).value, core: $("#bulk-core", w).checked }),
    });
    if (!choice) return;
    const ids = bulkCandidates(choice.platform, choice.core).map((j) => j.id);
    if (!ids.length) { toast("No pending jobs match.", "bad"); return; }
    const search = S.review.search || null;
    const r = await call("approve_jobs", { ids, search });
    if (!(r && r.ok)) return;
    S.review.lastBulk = { ids, search, count: r.approved, label: [choice.platform, choice.core ? "Core only" : ""].filter(Boolean).join(", ") };
    await loadReview(); await refreshNextStep();
  }
  async function bulkUndo() {
    const b = S.review.lastBulk; if (!b) return;
    const r = await call("revoke_jobs", { ids: b.ids, search: b.search });
    S.review.lastBulk = null;
    if (r && r.ok) toast("Undid the bulk approve (" + plural(r.revoked, "job") + " back to pending).");
    await loadReview(); await refreshNextStep();
  }

  /* Shortcuts help ('?') */
  const SHORTCUTS = [
    ["Review", [["J / K", "Next / previous job"], ["A", "Approve the highlighted job"], ["O", "Open the highlighted job"]]],
    ["Anywhere", [[MOD + "1 … 6", "Go to Search, Review, Documents, Apply, Applications, Settings"], [MOD + "↵", "Run the search or apply"], [MOD + ".", "Stop the run"], [MOD + "B", "Hide or show the sidebar"], [MOD + "+ / " + MOD + "−", "Zoom in / out (" + MOD + "0 resets)"], ["?", "This list"], ["Esc", "Close a dialog"]]],
  ];
  function showShortcuts() {
    overlayDialog("Keyboard shortcuts", SHORTCUTS.map(([g, rows]) => '<h3 class="sc-h">' + esc(g) + '</h3><table class="sc-table"><thead><tr class="sr-only"><th scope="col">Keys</th><th scope="col">Action</th></tr></thead><tbody>' +
      rows.map(([k, d]) => "<tr><th scope=\"row\"><kbd>" + esc(k) + "</kbd></th><td>" + esc(d) + "</td></tr>").join("") + "</tbody></table>").join(""));
  }
  document.addEventListener("keydown", (e) => {
    if (e.key !== "?" || isMod(e) || e.altKey) return;
    const t = e.target; if (t.matches && t.matches("input, textarea, select, [contenteditable]")) return;
    if ($("#overlay").children.length) return;
    e.preventDefault(); showShortcuts();
  });
  document.addEventListener("change", (e) => {
    if (e.target.id !== "bulk-platform" && e.target.id !== "bulk-core") return;
    const p = $("#bulk-platform"), c = $("#bulk-core"), out = $("#bulk-count");
    if (p && c && out) out.textContent = plural(bulkCandidates(p.value, c.checked).length, "job") + " will be approved.";
  });
  document.addEventListener("click", (e) => { if (e.target.closest(".skip-link")) { e.preventDefault(); $("#view").focus(); } });
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-act]"); if (!b) return;
    switch (b.dataset.act) {
      case "bulk-approve": return void bulkApprove();
      case "bulk-undo": return void bulkUndo();
      case "view-logs": return void openLogViewer();
      case "copy-diag": return void copyDiagnostics();
      case "show-shortcuts": return void showShortcuts();
      case "onb-toggle": { const o = S.info && S.info.onboarding; if (o) { o.collapsed = !o.collapsed; call("collapse_onboarding", o.collapsed); renderView(); } return; }
      case "onb-dismiss": call("dismiss_onboarding"); if (S.info && S.info.onboarding) S.info.onboarding.dismissed = true; return void renderView();
    }
  });

  window.__jf = {
    hasInfo: () => !!(S.info && S.info.workspace),
    go,
    checkUpdate: () => { go("settings"); const b = document.querySelector('[data-act="check-update"]'); if (b) b.click(); },
  };
  /* ── Zoom: Ctrl or Cmd with + - 0, or Ctrl/Cmd with the mouse wheel. Remembered between runs. ── */
  document.addEventListener("input", (e) => { if (e.target && e.target.id === "cv-tex" && S.docs.latex) scheduleLatexPreview(S.docs.latex.id); });
  document.addEventListener("click", (e) => { const t = e.target.closest("[data-theme-set]"); if (t) { localStorage.setItem("jf.theme", t.dataset.themeSet); applyTheme(); saveWindowPrefs(); document.querySelectorAll("[data-theme-set]").forEach((b) => b.setAttribute("aria-pressed", String(b === t))); } });
document.addEventListener("click", (e) => { document.querySelectorAll(".dh-more[open]").forEach((d) => { if (!d.contains(e.target) || e.target.closest(".dh-menu button")) d.removeAttribute("open"); }); });
const ZOOM_STEPS = [0.6, 0.7, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2];
  let zoomLevel = 1;
  function applyZoom(z, announce) {
    zoomLevel = z;
    const root = document.documentElement;
    root.style.zoom = z === 1 ? "" : String(z);
    root.style.setProperty("--app-h", Math.round(window.innerHeight / z) + "px");   // full-height areas follow the zoom
    try { localStorage.setItem("jf.zoom", String(z)); } catch (e) { /* storage may be unavailable: zoom still works for this run */ }
    if (announce) { toast("Zoom " + Math.round(z * 100) + "%"); saveWindowPrefs(); }
  }
  function stepZoom(dir) {
    const i = ZOOM_STEPS.reduce((best, v, k) => (Math.abs(v - zoomLevel) < Math.abs(ZOOM_STEPS[best] - zoomLevel) ? k : best), 0);
    applyZoom(ZOOM_STEPS[Math.min(ZOOM_STEPS.length - 1, Math.max(0, i + dir))], true);
  }
  function initZoom() {
    let saved = 1;
    try { saved = parseFloat(localStorage.getItem("jf.zoom") || "1"); } catch (e) { saved = 1; }
    applyZoom(ZOOM_STEPS.includes(saved) ? saved : 1, false);
    window.addEventListener("resize", () => applyZoom(zoomLevel, false));
    document.addEventListener("keydown", (e) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
      if (e.key === "+" || e.key === "=" || e.code === "NumpadAdd") { e.preventDefault(); stepZoom(1); }
      else if (e.key === "-" || e.key === "_" || e.code === "NumpadSubtract") { e.preventDefault(); stepZoom(-1); }
      else if (e.key === "0" || e.code === "Numpad0") { e.preventDefault(); applyZoom(1, true); }
    }, true);
    document.addEventListener("wheel", (e) => {
      if (!(e.ctrlKey || e.metaKey)) return;
      e.preventDefault();
      stepZoom(e.deltaY < 0 ? 1 : -1);
    }, { passive: false });
  }
  initZoom();
  init();
})();
