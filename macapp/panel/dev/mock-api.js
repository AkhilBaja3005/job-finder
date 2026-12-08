/* Stand-in for the Python side, for working on the window in a normal browser. Not shipped with the app.
   Open dev/index.html through a local web server (python3 -m http.server) from the panel folder. */
(function () {
  const q = new URLSearchParams(location.search);
  const empty = q.has("empty");
  let savedAnswers = [{ question: "Earliest start date", answer: "Available to start immediately." }];
  const companies = ["Hudson River Trading", "Capstone Investment Advisors", "G-Research", "Revolut", "Monzo", "Wise", "Deliveroo", "Palantir", "DeepMind", "Arm", "Cohere", "Graphcore", "Quantexa", "Darktrace", "Improbable", "Faculty", "Ocado Technology", "Bloomberg"];
  const roles = ["Data Scientist Intern - 2027", "Summer 2027 Risk Internship", "Machine Learning Engineer Intern", "Software Engineering Intern", "Quantitative Research Placement", "AI Engineer Intern", "Data Engineering Intern"];
  const statuses = ["applied", "applied", "Needs Review (Unsubmitted)", "Tailored & Ready", "applied", "Ready to Apply"];

  const rows = empty ? [] : Array.from({ length: 18 }, (_, i) => ({
    id: String(100 + i),
    company: companies[i % companies.length],
    title: roles[(i * 3) % roles.length],
    status: statuses[i % statuses.length],
    ats: (68 + ((i * 7) % 29)) + "%",
    platform: i % 4 ? "LinkedIn" : "Greenhouse",
    url: "https://example.com/job/" + (100 + i),
    synced: i % 5 !== 0,
    grounding: i % 3 === 0 ? {
      answered_from_profile: 8 + (i % 4),
      no_data: i % 6 === 0 ? ["Security clearance eligibility"] : [],
      stopped: i % 6 === 0 ? ["Account creation required"] : [],
      ungrounded: [],
      verified: i % 6 !== 0,
    } : undefined,
    questions: i % 3 === 0 ? [
      { question: "Are you legally authorized to work in the UK?", answer: "Yes, authorised without restriction." },
      { question: "Earliest start date", answer: "Available to start immediately." },
    ] : [],
  }));

  const searches = empty ? [] : [
    { name: "ai-intern", topic: "applied AI", level: "intern", location: "London", jobs: 12, updated: "2026-11-27" },
    { name: "cyber-grad", topic: "cyber security", level: "graduate", location: "Manchester, UK", jobs: 19, updated: "2026-11-26" },
    { name: "ml-all", topic: "machine learning", level: "all", location: "London", jobs: 31, updated: "2026-11-25" },
  ];
  let mockProfiles = [{ id: "default", name: "Default", roles: ["ML Engineer"], headline: "", resume_path: "" }], mockProfActive = "default";
  let mockWatchlist = ["DeepMind", "Monzo"];
  let mockPay = { min: 35000, max: 45000, currency: "GBP" }, mockReferrals = {};
  /* Dev-page stand-in for backend job_terms.pay_yearly/pay_tag (the real parser is Python and tested there). */
  const mockPayFields = (salary) => {
    const m = /£\s?([\d,]+)(k)?(?:\s?-\s?£?\s?([\d,]+)(k)?)?\s*(a day|an hour|a year|a month)?/i.exec(salary || "");
    if (!m) return { pay_year: null, pay_tag: "" };
    const mult = { "a day": 260, "an hour": 1950, "a month": 12 }[(m[5] || "").toLowerCase()] || 1;
    const v = (x, k) => Number(String(x).replace(/,/g, "")) * (k ? 1000 : 1) * mult;
    const lo = v(m[1], m[2]), hi = m[3] ? v(m[3], m[4] || m[2]) : lo, w = mockPay;
    const tag = w.min == null && w.max == null ? "" : w.min != null && hi < w.min ? "Below" : w.max != null && lo > w.max ? "Above" : "Within";
    return { pay_year: lo, pay_tag: tag };
  };
  const mockSalaries = { 14: "£350 a day", 15: "£28,000 a year", 16: "£60k", 17: "Competitive" };
  let currentSearch = searches.length ? searches[0].name : "";

  const mockJobs = empty ? [] : [
    { id: "12", role: "AI Engineer Intern", company: "Acme AI", salary: "£35,000-£40,000 a year", sponsorship: "No sponsorship", uk_sponsor: "", watch: false, level: "intern", years: "not stated", fit: 91, scored_by: "AI", platform: "LinkedIn", match: "Core", closing: "2026-12-03", url: "https://example.com/jobs/12", approved: true },
    { id: "13", role: "Machine Learning Intern", company: "DeepMind", salary: "", sponsorship: "Sponsorship offered", uk_sponsor: "Yes", watch: true, level: "intern", years: "not stated", fit: 88, scored_by: "Keyword", platform: "Greenhouse", match: "Core", closing: "2026-12-20", url: "https://example.com/jobs/13", approved: true },
    { id: "14", role: "Applied Scientist Intern", company: "Cohere", level: "intern", years: "0-1", fit: 84, scored_by: "AI", platform: "Lever", match: "Core", closing: "2026-12-10", url: "https://example.com/jobs/14", approved: true },
    { id: "15", role: "Data Science Summer Intern", company: "Revolut", level: "intern", years: "not stated", fit: 79, scored_by: "Keyword", platform: "Indeed", match: "Related", closing: "2027-01-05", url: "https://example.com/jobs/15", approved: true },
    { id: "16", role: "AI Safety Research Intern", company: "Faculty", level: "intern", years: "not stated", fit: 82, scored_by: "AI", platform: "Pasted link", match: "Core", closing: "2026-12-18", url: "https://example.com/jobs/16", approved: false },
    { id: "17", role: "Software Engineering Intern", company: "Monzo", level: "intern", years: "not stated", fit: 76, scored_by: "Keyword", platform: "Workday", match: "Related", closing: "2026-12-22", url: "https://example.com/jobs/17", approved: false },
    { id: "18", role: "Quantitative Research Intern", company: "G-Research", level: "intern", years: "not stated", fit: 74, scored_by: "AI", platform: "LinkedIn", match: "Related", closing: "2026-12-30", url: "https://example.com/jobs/18", approved: false },
    { id: "19", role: "NLP Engineering Intern", company: "Quantexa", level: "intern", years: "0-1", fit: 86, scored_by: "Keyword", platform: "Greenhouse", match: "Core", closing: "2026-12-12", url: "https://example.com/jobs/19", approved: false },
    { id: "20", role: "Platform AI Intern", company: "Palantir", level: "intern", years: "not stated", fit: 71, scored_by: "AI", platform: "Lever", match: "Related", closing: "2027-01-10", url: "https://example.com/jobs/20", approved: false },
    { id: "21", role: "Computer Vision Intern", company: "Arm", level: "intern", years: "not stated", fit: 68, scored_by: "Keyword", platform: "Indeed", match: "Related", closing: "2026-12-28", url: "https://example.com/jobs/21", approved: false },
    { id: "22", role: "LLM Evaluation Intern", company: "Graphcore", level: "intern", years: "not stated", fit: 80, scored_by: "AI", platform: "Pasted link", match: "Core", closing: "2026-12-19", url: "https://example.com/jobs/22", approved: false },
    { id: "23", role: "Research Engineer Intern", company: "Improbable", level: "intern", years: "not stated", fit: 65, scored_by: "Keyword", platform: "Workday", match: "Related", closing: "", url: "https://example.com/jobs/23", approved: false },
  ];

  const mockPacks = empty ? {} : {
    "12": { state: "signed_off", error: "" },
    "13": { state: "needs_signoff", error: "" },
    "14": { state: "needs_signoff", error: "" },
    "15": { state: "not_started", error: "" },
  };

  let mockConfirmed = [];
  const mockTex = String.raw`\documentclass[11pt]{resume}
\usepackage{times}
\name{AKHIL BAJA}
\begin{document}
\begin{rSection}{Professional Summary}
Applied AI/ML engineer with 3+ years of experience building production GenAI and ML systems at Qualcomm and Axis Bank. Built LLM and data systems used by 1,000+ engineers and 1,300+ bank employees.
\end{rSection}
\end{document}`;
  const mockDocs = {
    "12": {
      cv_pdf: "/Users/akhil/Documents/Job Finder/applications/ai-intern/0012_acme-ai_ai-engineer-intern/cv.pdf",
      cover_letter: "Dear Acme AI Hiring Team,\n\nI am writing to apply for the AI Engineer Intern role. In my recent projects, I built production RAG pipelines and evaluated LLM tool-calling accuracy across benchmark suites.\n\nI would welcome the opportunity to contribute to your applied AI team this summer.\n\nSincerely,\nAkhil Baja",
      review_md: "# Review Checklist — AI Engineer Intern @ Acme AI\n\n- [x] Tailored CV fits on 1 page (ATS-readable PDF)\n- [x] All metrics match candidate_profile.json\n- [x] Cover letter requested by posting: generated and fact-checked\n\n## Changes made\n- Reordered project bullets to highlight LLM evaluation and Python tooling\n- Kept all dates, titles, and degrees untouched",
      fit: "Overall Fit: 91% (Core)\n\nRequirements:\n- [MET] Python & PyTorch experience — evidenced by ML research project\n- [MET] LLM evaluation / RAG — evidenced by capstone pipeline\n- [PARTIAL] Production cloud deployment — Docker & FastAPI experience",
    },
    "13": {
      cv_pdf: "/Users/akhil/Documents/Job Finder/applications/ai-intern/0013_deepmind_ml-intern/cv.pdf",
      cover_letter: "",
      review_md: "# Review Checklist — Machine Learning Intern @ DeepMind\n\n- [ ] Verify cv.pdf layout and bullet order\n- [x] No cover letter requested by posting\n- [x] Zero unverified claims\n\n## Warnings\n- Posting closes 2026-12-20.",
      fit: "Overall Fit: 88% (Core)\n\nRequirements:\n- [MET] Strong ML fundamentals & Python\n- [MET] Research experimentation & benchmarking\n- [NOT MET] Published NeurIPS/ICML paper (nice-to-have)",
    },
    "14": {
      cv_pdf: "/Users/akhil/Documents/Job Finder/applications/ai-intern/0014_cohere_applied-scientist-intern/cv.pdf",
      cover_letter: "Dear Cohere Team,\n\nI am excited to apply for the Applied Scientist Intern position. My work on retrieval-augmented generation and prompt evaluation aligns closely with Cohere's enterprise AI focus.\n\nThank you for your consideration.\n\nBest regards,\nAkhil Baja",
      review_md: "# Review Checklist — Applied Scientist Intern @ Cohere\n\n- [ ] Check cover letter opening\n- [x] Tailored CV verified against profile\n\n## Keyword Coverage\nBefore: 64% -> After: 84%",
      fit: "Overall Fit: 84% (Core)\n\nRequirements:\n- [MET] NLP / Transformer architectures\n- [MET] Evaluation harnesses in Python",
    },
  };

  let capUsed = empty ? 0 : 3;
  let capLimit = 0;

  const scanScript = [
    "[Scanner] Starting search: applied AI (intern) in London...",
    "Sources: LinkedIn, Greenhouse, Lever, Ashby (board index: 8,412 boards)",
    "[1/12] AI Engineer Intern @ Acme AI — 91% Core",
    "[2/12] Machine Learning Intern @ DeepMind — 88% Core",
    "[3/12] Applied Scientist Intern @ Cohere — 84% Core",
    "[4/12] NLP Engineering Intern @ Quantexa — 86% Core",
    "Saved 12 jobs to applications_tracker/searches/ai-intern/scanned_jobs.xlsx",
  ];
  const practiceScript = [
    "[Dry-run] Searching applied AI (intern) in London (no files written)...",
    "Found per source: LinkedIn (42), Greenhouse (31), Ashby (18), Indeed (24)",
    "Removed per stage: Already in tracker (9), Wrong level / senior (54), Off-topic title (40)",
    "Dropped titles: Senior AI Architect (wrong level), Security Guard (off-topic), Lead ML Engineer (wrong level)",
    "Funnel complete: 115 found -> 12 would be saved.",
  ];
  const prepareScript = [
    "[Prepare] Building application packs for approved jobs...",
    "Tailoring CV for Data Science Summer Intern @ Revolut...",
    "Checking profile evidence and rendering 1-page cv.pdf...",
    "Generating REVIEW.md and fit_analysis.md...",
    "Pack ready: Data Science Summer Intern @ Revolut (needs sign-off).",
  ];
  const applyPreviewScript = [
    "[Apply] Preview mode: reading signed-off jobs from approved_jobs.xlsx...",
    "[1/1] AI Engineer Intern @ Acme AI (Greenhouse)",
    "   Uploading tailored cv.pdf from pack 0012...",
    "   Pasting reviewed cover_letter.txt verbatim...",
    "   Answered 9 fields from profile (0 ungrounded).",
    "   Preview complete: stopped before Submit.",
  ];
  const applySubmitScript = [
    "[Apply] Submit mode: reading signed-off jobs from approved_jobs.xlsx...",
    "[1/1] AI Engineer Intern @ Acme AI (Greenhouse)",
    "   Uploading tailored cv.pdf from pack 0012...",
    "   Pasting reviewed cover_letter.txt verbatim...",
    "   Answered 9 fields from profile (0 ungrounded).",
    "   Application verified & submitted successfully for AI Engineer Intern @ Acme AI",
  ];

  let activeTask = null; // "scan" | "practice" | "prepare" | "apply"
  let activeScript = scanScript;
  let started = 0, lineIndex = 0, running = false;
  let applyTargets = [];

  const state = {
    workspace: "/Users/akhil/Documents/Job Finder", version: "1.9.1", running: false, chrome_found: true,
    watchlist: ["DeepMind", "Monzo"], app_prefs: { primary_ai: "auto", headless: false, dock_browser: false, notify: true, followup_days: 7, tour_done: true },
    cloud: { configured: true, connected: true, email: "me@example.com", kind: "google" },
    browser: { ready: !q.has("browser"), installing: false, error: "" },
    boards: { ready: !q.has("fresh"), updated: q.has("fresh") ? "" : "2026-11-27" },
    keys: q.has("fresh") ? { gemini: { set: false, hint: "" }, anthropic: { set: false, hint: "" }, openai: { set: false, hint: "" } }
                          : { gemini: { set: true, hint: "a3Kd" }, anthropic: { set: true, hint: "Qw9z" }, openai: { set: false, hint: "" } },
    portal_password: { set: !q.has("fresh"), hint: q.has("fresh") ? "" : "x9Kp" },
    prefs: { profile_exists: !q.has("fresh"), candidate_name: "Akhil Baja", roles: ["Machine Learning Engineer Intern", "Data Science Intern", "AI Engineer Intern"],
      location: "London, UK", timeframe: "1m", min_ats: 70, title_keywords: ["intern", "internship", "placement"], skip_portals: ["targetjobs", "workday"] },
  };
  state.window_prefs = {};
  state.onboarding = (() => {
    const fresh = q.has("fresh"), steps = [
      { id: "cv", label: "Resume added", done: !fresh, goto: "settings", act: "build-profile", button: "Add resume" },
      { id: "key", label: "AI key added", done: !fresh, goto: "settings", button: "Add key" },
      { id: "mailbox", label: "Mailbox connected for replies", done: false, goto: "settings", button: "Connect" },
    ], done = steps.filter((x) => x.done).length;
    return { steps, done, total: steps.length, complete: false, dismissed: false, collapsed: false };
  })();
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  function computeNextStep() {
    const scanned = mockJobs.length;
    const approvedJobs = mockJobs.filter((j) => j.approved);
    const approved = approvedJobs.length;
    let packsReady = 0, needsSignoff = 0, readyToApply = 0, notStarted = 0;
    approvedJobs.forEach((j) => {
      const p = mockPacks[j.id] || { state: "not_started" };
      if (p.state === "not_started" || p.state === "preparing") notStarted++;
      else if (p.state === "ready" || p.state === "needs_signoff") { packsReady++; needsSignoff++; }
      else if (p.state === "signed_off") { packsReady++; readyToApply++; }
    });
    const applied = rows.filter((r) => /appl|submitted/i.test(r.status)).length;
    const counts = { scanned, approved, packs_ready: packsReady, needs_signoff: needsSignoff, ready_to_apply: readyToApply, applied, closing_soon: 1 };

    if (!scanned) return { ok: true, stage: "search", title: "No jobs scanned yet", button: "Run a search", goto: "search", counts };
    if (!approved) return { ok: true, stage: "review", title: scanned + " jobs found", button: "Review them", goto: "review", counts };
    if (notStarted > 0 && needsSignoff === 0 && readyToApply === 0) return { ok: true, stage: "documents", title: notStarted + " approved", button: "Prepare packs", goto: "documents", counts };
    if (needsSignoff > 0) return { ok: true, stage: "documents", title: needsSignoff + (needsSignoff === 1 ? " pack needs sign-off" : " packs need sign-off"), button: "Review docs", goto: "documents", counts };
    if (readyToApply > 0) return { ok: true, stage: "apply", title: readyToApply + " ready to apply", button: "Apply", goto: "apply", counts };
    return { ok: true, stage: "done", title: "All caught up (" + applied + " applied)", button: "New search", goto: "search", counts };
  }

  window.pywebview = { api: {
    get_state: async () => {
      await wait(80);
      const waiting = window.__signin === "waiting";
      const out = q.has("signedout") && window.__signin !== "done";
      const session = out ? { signed_in: false, reason: q.has("offline") ? "offline" : q.has("expired") ? "expired" : "none", signing_in: waiting, error: "" } : { signed_in: true, reason: "", email: "me@example.com" };
      return { ...state, demo: sessionStorage.getItem("jf.mockdemo") === "1", running, session, boards: { ready: true, updated: "2026-11-28", indexing: false, done: 0, total: 0 }, update: { available: false, latest: "", url: "https://github.com/AkhilBaja3005/job-finder/releases" }, saved_answers_count: savedAnswers.length };
    },
    next_step: async () => computeNextStep(),
    backup_plan: async () => ({ ok: true, workspace: "~/Library/Application Support/Job Finder", items: [
      { label: "Candidate profile", path: "candidate_profile.json", count: 1 }, { label: "Saved answers", path: "saved_answers.json", count: 1 },
      { label: "Tracker workbooks and searches", path: "applications_tracker", count: 9 }, { label: "Application packs", path: "applications", count: 112 },
      { label: "Uploads and CV files", path: "uploads", count: 2 }, { label: "Scan browser sign-ins", path: "user_data", count: 340 }] }),
    create_backup: async (signins) => ({ ok: true, path: "~/Downloads/job-finder-backup-mock.zip", includes_signins: !!signins }),
    choose_backup: async () => ({ ok: true, name: "job-finder-backup-2026-12-02.zip", created: "2026-12-02T09:00:00", includes_signins: false, rejected: 0,
      contents: [{ label: "Candidate profile", count: 1 }, { label: "Application packs", count: 112 }, { label: "App settings", count: 3 }] }),
    restore_backup: async (confirmed) => confirmed ? { ok: true, restored: 118, skipped: 0, replaced_copy: "~/Library/Application Support/Job Finder/replaced_by_restore/2026-12-02-100000" } : { ok: false, needs_confirm: true },
    start_demo: async () => { sessionStorage.setItem("jf.mockdemo", "1"); return { ok: true, demo: true }; },
    exit_demo: async () => { sessionStorage.removeItem("jf.mockdemo"); return { ok: true, demo: false }; },
    open_scan_browser: async () => ({ ok: true }),
    preflight: async () => {
      await wait(120);
      const g = q.has("deadkey") ? ["bad", "Every Gemini key was rejected (401/403). Jobs are scored by keyword only; replace the key in Settings."] : q.has("nokey") ? ["warn", "No Gemini key is set, so jobs are scored by keyword only."] : ["ok", "1 live key(s)"];
      const wait429 = q.has("cooldown") ? 45 : 0;
      const items = [
        { id: "gemini", label: "Gemini key", level: g[0], detail: g[1] },
        { id: "linkedin", label: "LinkedIn rate limit", level: wait429 ? "warn" : "ok", detail: wait429 ? "LinkedIn asked us to slow down. Searches resume in about " + wait429 + "s." : "No cool-down active." },
        { id: "chrome", label: "Chrome logins", level: "warn", detail: "No saved sign-ins found in the scan browser. Sites that need a login (LinkedIn, Workday) may return fewer jobs." },
        { id: "tabs", label: "Tab limit", level: "ok", detail: "A fresh Chrome window starts after 40 tabs (JOB_FINDER_MAX_TABS)." },
        { id: "disk", label: "Free disk space", level: "ok", detail: "48.2 GB free." },
      ];
      return { ok: true, items, worst: items.some((i) => i.level === "bad") ? "bad" : items.some((i) => i.level === "warn") ? "warn" : "ok" };
    },
    list_dropped: async () => {
      await wait(80);
      const dropped = [
        { title: "Senior ML Engineer", company: "Acme", source: "LinkedIn", stage: "topic/level filter", why: "senior title", reason: "level" },
        { title: "Marketing Intern", company: "Brandly", source: "Indeed", stage: "topic/level filter", why: "off topic", reason: "off_topic" },
        { title: "AI Engineer Intern", company: "Acme AI", source: "Reed", stage: "already tracked", why: "already in your tracker", reason: "duplicate" },
        { title: "Data Intern", company: "OldCo", source: "LinkedIn", stage: "closed", why: "closing date 2026-11-01 has passed", reason: "closed" },
      ];
      return { ok: true, counts: { level: 1, off_topic: 1, duplicate: 1, closed: 1 }, labels: { level: "Wrong level", off_topic: "Off topic", duplicate: "Duplicate", closed: "Closed", other: "Other" }, dropped, saved: "2026-12-01 10:00:00" };
    },
    list_profiles: async () => ({ ok: true, active: mockProfActive, profiles: mockProfiles.slice() }),
    save_profile: async (f) => {
      let p = f.id && mockProfiles.find((x) => x.id === f.id);
      if (f.id && !p) return { ok: false, error: "No profile '" + f.id + "'." };
      if (!p) {
        if (!(f.name || "").trim()) return { ok: false, error: "Give the profile a name." };
        p = { id: f.name.toLowerCase().replace(/[^a-z0-9]+/g, "-"), name: f.name, roles: [], headline: "", resume_path: "" }; mockProfiles.push(p);
      }
      if ("roles" in f) p.roles = String(f.roles).split(",").map((x) => x.trim()).filter(Boolean);
      if ("headline" in f) p.headline = f.headline;
      if (f.resume_path) p.resume_path = f.resume_path;
      return { ok: true, profile: p, active: mockProfActive, profiles: mockProfiles.slice() };
    },
    switch_profile: async (id) => {
      if (!mockProfiles.find((x) => x.id === id)) return { ok: false, error: "No profile '" + id + "'." };
      mockProfActive = id; return { ok: true, active: id, profiles: mockProfiles.slice() };
    },
    list_searches: async () => ({ ok: true, current: currentSearch, searches: searches.slice() }),
    export_jobs: async () => ({ ok: true, path: "~/Downloads/job-finder-review.csv", count: 12 }),
    list_jobs: async (search) => {
      await wait(100);
      if (search && searches.length && search !== currentSearch) {
        currentSearch = search;
      }
      return { ok: true, jobs: mockJobs.map((j) => { const x = { ...j }; if (!x.salary && mockSalaries[x.id]) x.salary = mockSalaries[x.id]; return { ...x, ...mockPayFields(x.salary) }; }) };
    },
    add_job_links: async (text) => {
      const retried = (window.__retried = window.__retried || new Set());
      await wait(900);
      const links = String(text || "").split(/\s+/).filter(Boolean);
      const results = links.map((u, i) => {
        if (!/^https?:\/\//.test(u)) return { url: u, status: "error", reason: "invalid_link", retry: false, error: "Not a usable link: not an http(s) address" };
        if (/blocked/.test(u)) return { url: u, status: "error", reason: "blocked", retry: false, error: "The site blocked the read. Open it in Chrome and add the job by hand." };
        if (/flaky/.test(u) && !retried.has(u)) { retried.add(u); return { url: u, status: "error", reason: "timeout", retry: true, error: "The page took too long to load. Try again." }; }
        if (mockJobs.some((j) => j.url === u)) return { url: u, status: "duplicate", title: "Already in the list", company: "" };
        const id = String(100 + mockJobs.length + i);
        const job = { id, role: "Pasted Role " + id, company: "Example Co", level: "intern", years: "not stated", fit: 80, scored_by: "AI", match: "", closing: "", url: u, approved: false };
        mockJobs.push(job);
        return { url: u, status: "added", title: job.role, company: job.company, fit: job.fit, id };
      });
      return { ok: true, results, added: results.filter((r) => r.status === "added").length, search: currentSearch };
    },
    get_watchlist: async () => ({ ok: true, companies: mockWatchlist.slice() }),
    save_watchlist: async (text) => { mockWatchlist = String(text || "").split(/[,\n]/).map((x) => x.trim()).filter(Boolean); return { ok: true, companies: mockWatchlist.slice() }; },
    approve_jobs: async (payload) => {
      let count = 0;
      if (payload && Array.isArray(payload.ids)) {
        mockJobs.forEach((j) => {
          if (payload.ids.includes(j.id) && !j.approved) {
            j.approved = true; count++;
            if (!mockPacks[j.id]) mockPacks[j.id] = { state: "not_started", error: "" };
          }
        });
      } else if (payload && typeof payload.min_ats === "number") {
        mockJobs.forEach((j) => {
          if (j.fit >= payload.min_ats && !j.approved) {
            j.approved = true; count++;
            if (!mockPacks[j.id]) mockPacks[j.id] = { state: "not_started", error: "" };
          }
        });
      }
      return { ok: true, approved: count };
    },
    revoke_jobs: async (payload) => {
      let count = 0;
      if (payload && Array.isArray(payload.ids)) {
        mockJobs.forEach((j) => {
          if (payload.ids.includes(j.id) && j.approved) { j.approved = false; count++; }
        });
      }
      return { ok: true, revoked: count };
    },
    list_packs: async () => {
      await wait(80);
      const packs = mockJobs.filter((j) => j.approved).map((j, idx) => {
        const p = mockPacks[j.id] || { state: "not_started", error: "" };
        return { id: j.id, role: j.role, company: j.company, state: p.state, cv_edited: Boolean(p.cv_edited || idx === 0), error: p.error || "" };
      });
      return { ok: true, packs };
    },
    prepare_packs: async (payload) => {
      const ids = payload && Array.isArray(payload.ids) && payload.ids.length
        ? payload.ids
        : mockJobs.filter((j) => j.approved && (!mockPacks[j.id] || mockPacks[j.id].state === "not_started")).map((j) => j.id);
      ids.forEach((id) => { mockPacks[id] = { state: "preparing", error: "" }; });
      activeTask = "prepare";
      activeScript = prepareScript;
      running = true; started = Date.now(); lineIndex = 0;
      setTimeout(() => {
        ids.forEach((id) => {
          mockPacks[id] = { state: "needs_signoff", error: "" };
          if (!mockDocs[id]) {
            const job = mockJobs.find((j) => j.id === id) || { role: "Role", company: "Company" };
            mockDocs[id] = {
              cv_pdf: "/Users/akhil/Documents/Job Finder/applications/ai-intern/" + id + "/cv.pdf",
              cover_letter: "",
              review_md: "# Review Checklist — " + job.role + " @ " + job.company + "\n\n- [ ] Check tailored cv.pdf\n- [x] All bullets grounded in candidate_profile.json",
              fit: "Overall Fit: " + (job.fit || 80) + "% (" + (job.match || "Core") + ")\n\nRequirements:\n- [MET] Core technical skills",
            };
          }
        });
      }, 2800);
      return { ok: true };
    },
    check_resume_gaps: async () => ({ ok: true, has_resume: true, numbers: q.has("gaps") ? ["8.04", "100+"] : [], names: q.has("gaps") ? ["PostgreSQL", "PySpark"] : [] }),
    preview_resume_master: async () => ({ ok: true, hash: "mockhash", already_confirmed: true, extracted: {}, diff: { has_changes: false } }),
    confirm_resume_master: async () => ({ ok: true, hash: "mockhash" }),
    list_confirmed_experience: async () => ({ ok: true, items: mockConfirmed.slice() }),
    confirm_experience: async (skill, evidence) => {
      await wait(150);
      if (String(evidence || "").trim().length < 20) return { ok: false, error: "Say in a sentence where you used it (at least 20 characters). It is kept as your own evidence." };
      mockConfirmed = mockConfirmed.filter((i) => i.skill.toLowerCase() !== String(skill).toLowerCase()).concat([{ skill, evidence, group: "" }]);
      return { ok: true, items: mockConfirmed.slice() };
    },
    remove_confirmed_experience: async (skill) => { mockConfirmed = mockConfirmed.filter((i) => i.skill !== skill); return { ok: true, items: mockConfirmed.slice() }; },
    get_pack_latex: async (id) => { await wait(120); return { ok: true, tex: mockTex, source: "generated", available: true, pages: [], in_use: false }; },
    reset_pack_latex: async (id) => { await wait(120); return { ok: true, tex: mockTex, source: "generated", available: true, pages: [], in_use: false }; },
    compile_pack_latex: async (id, tex) => {
      await wait(900);
      if (!/\\begin\{document\}/.test(tex)) return { ok: false, error: "That does not look like a LaTeX CV (\\begin{document} is missing)." };
      if (/oops/.test(tex)) return { ok: false, error: "error: Undefined control sequence | l.42 \\oops" };
      const svg = "<svg xmlns='http://www.w3.org/2000/svg' width='760' height='980'><rect width='760' height='980' fill='#fff'/><text x='380' y='60' font-family='Times' font-size='34' font-weight='bold' text-anchor='middle'>AKHIL BAJA</text><g font-family='Times' font-size='13' fill='#222'><text x='40' y='110'>PROFESSIONAL SUMMARY</text><text x='40' y='134'>Applied AI/ML engineer with 3+ years of experience building production GenAI and ML systems...</text><text x='40' y='190'>EDUCATION</text><text x='40' y='214'>Imperial College London - MSc in Artificial Intelligence Applications and Innovation</text><text x='40' y='234'>Aug 2019 - May 2023 | CPI: 8.04 / 10.0</text><text x='40' y='290'>WORK EXPERIENCE</text><text x='40' y='314'>Qualcomm | Software Engineer (GenAI / Systems) | Dec 2024 - Aug 2026</text></g></svg>";
      const edited = /1,300\+ bank employees/.test(tex) ? [] : ["Not found in your resume or profile: unsupported number '2,500'"];
      return { ok: true, pages: ["data:image/svg+xml;utf8," + encodeURIComponent(svg)], page_count: 1, fill: 0.97, warnings: edited, tightened: false };
    },
    use_pack_latex_pdf: async (id) => { await wait(150); return { ok: true }; },
    use_standard_cv_pdf: async (id) => { await wait(150); return { ok: true }; },
    import_latex_template: async () => ({ ok: true, path: "/tmp/custom_resume_template.tex" }),
    clear_latex_template: async () => ({ ok: true }),
    compare_pack_cv: async (id) => {
      await wait(80);
      return { ok: true, change_count: 3, summary: { changed: true, master: "Applied AI/ML engineer with 3+ years of experience.", tailored: "Applied AI engineer building LLM agent workflows, 3+ years of experience." },
        skills: { changed: true, added: [], removed: ["Swift"] },
        roles: [{ company: "Acme", role: "Engineer", changed: true, bullets: [
          { status: "changed", text: "Built 7 LangGraph agentic workflows in Python.", was: "Built multi-agent validation pipeline in Python." },
          { status: "moved", text: "Wrote Python services for the data team.", was: "" },
          { status: "dropped", text: "Maintained the office wiki.", was: "" }] }] };
    },
    list_letter_variants: async () => ({ ok: true, variants: [] }),
    generate_letter_variants: async () => {
      await wait(300);
      return { ok: true, variants: [
        { key: "direct", label: "Direct", text: "Dear Hiring Team,\n\nI built 7 LangGraph workflows at Acme. That is the work this role needs.", status: "success", warnings: [] },
        { key: "warm", label: "Warm", text: "Dear Hiring Team,\n\nThank you for reading. At Acme I built 7 LangGraph workflows and enjoyed every one.", status: "success", warnings: [] },
        { key: "brief", label: "Brief", text: "Dear Hiring Team,\n\n7 LangGraph workflows at Acme. Happy to talk.", status: "needs_review", warnings: ["Too short (11 words); aim for 250-350."] }] };
    },
    choose_letter_variant: async () => ({ ok: true }),
    interview_prep: async () => {
      await wait(100);
      return { ok: true, questions: [
        { q: "Tell me about your experience with Python.", topic: "Python", tier: "must_have", basis: "cv", note: "Built 7 LangGraph agentic workflows with 4 validation gates in Python." },
        { q: "The role asks for Swift. How would you handle that gap?", topic: "Swift", tier: "nice_to_have", basis: "gap", note: "Not on your CV. Say so plainly and describe how you learn; do not claim it." },
        { q: "Why this company?", topic: "motivation", tier: "general", basis: "gap", note: "Write your own reason. Nothing is pre-filled so nothing can be invented." }] };
    },
    list_interview_slots: async () => ({ ok: true, slots: [] }),
    set_interview_slot: async (id, day, time, note) => ({ ok: true, slots: day ? [{ job_id: id, date: day, time, note }] : [] }),
    export_calendar: async () => ({ ok: true, path: "/Users/you/Downloads/job-finder-calendar.ics", events: 2 }),
    pack_documents: async (id) => {
      await wait(80);
      const d = mockDocs[id];
      if (!d) return { ok: false, error: "Pack documents not prepared yet." };
      return {
        ok: true,
        cover_letter_status: d.cover_letter ? "ready" : "not_asked",
        cover_letter_message: d.cover_letter ? "Cover letter ready." : "Cover letter not requested for this posting.",
        tailoring_status: "tailored",
        tailoring_message: "CV tailored and verified.",
        scores: { master_score: 74, tailored_score: 86, coverage_before: "2/5", coverage_after: "5/5" },
        evidence_panel: {
          keywords_found: ["Python", "LLMs (Large Language Models)", "LangGraph (agentic workflows)"],
          keywords_missing: ["Swift"],
          requirements_gap: ["5+ years (dates show 3 years)"],
          knockouts: [],
          alias_matches: ["LLMs → Large Language Models", "LangGraph → agentic workflows"],
          entailment_results: ["All 2 rewrites entailed"],
        },
        changes: [
          {
            id: "chg_0",
            section: "experience",
            role_index: 0,
            bullet_index: 0,
            original: "Built multi-agent validation pipeline in Python.",
            new_text: "Built 7 LangGraph agentic workflows with 4 validation gates in Python.",
            reason: "Surface LangGraph evidence for agentic workflows",
            reverted: false,
          },
        ],
        unresolved_flags: [],
        signoff_allowed: true,
        signoff_blocked_reason: "",
        ...d,
      };
    },
    revert_pack_change: async () => ({ ok: true }),
    save_pack_cv: async () => ({ ok: true }),
    open_pack_file: async () => ({ ok: true }),
    signoff_pack: async (id) => {
      if (mockPacks[id]) mockPacks[id].state = "signed_off";
      return { ok: true };
    },
    list_ready: async () => {
      await wait(80);
      const ready = mockJobs.filter((j) => j.approved && mockPacks[j.id] && mockPacks[j.id].state === "signed_off").map((j) => ({ ...j }));
      return { ok: true, jobs: ready, cap: { used: capUsed, limit: capLimit } };
    },
    presubmit_summary: async (limit) => {
      await wait(60);
      const ready = mockJobs.filter((j) => j.approved && mockPacks[j.id] && mockPacks[j.id].state === "signed_off").slice(0, (limit && limit.limit) || 5);
      return { ok: true, jobs: ready.map((j, i) => ({
        id: j.id, company: j.company, role: j.role, url: j.url || "", cv: i === 2 ? "master" : "pack", cover_letter: "pack", previewed: true,
        ungrounded: i === 0 ? ["Expected salary"] : [], unanswered: i === 1 ? ["Earliest start date", "Referral name"] : [],
        no_sponsorship: i === 1,
        warnings: [].concat(i === 0 ? ["1 not traced to your profile"] : [], i === 1 ? ["2 unanswered", "Says no visa sponsorship"] : [], i === 2 ? ["Master CV, no pack CV"] : []),
      })) };
    },
    start_apply: async (options) => {
      activeTask = "apply";
      activeScript = options && options.mode === "submit" ? applySubmitScript : applyPreviewScript;
      running = true; started = Date.now(); lineIndex = 0;
      const ready = mockJobs.filter((j) => j.approved && mockPacks[j.id] && mockPacks[j.id].state === "signed_off");
      applyTargets = ready.slice(0, (options && options.limit) || 5);
      if (options && options.mode === "submit") {
        capUsed = capLimit ? Math.min(capLimit, capUsed + applyTargets.length) : capUsed + applyTargets.length;
      }
      return { ok: true };
    },
    save_prefs: async (form) => {
      if (form && form.search) {
        const s = searches.find((x) => x.name === form.search);
        if (s) {
          const t = (form.topics || []).join(", ");
          if (t) s.topic = t;
          if (form.level) s.level = form.level;
          if (form.location != null) s.location = form.location;
        }
      }
      return { ok: true };
    },
    save_search: async (form) => {
      const f = form || {};
      const t = (f.topics || []).join(", ");
      if (!f.search && !t) return { ok: false, error: "Add a topic or role first." };
      let s = searches.find((x) => x.name === f.search);
      if (!s) {
        const slug = (t || "search").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 24) || "search";
        s = { name: slug + "-" + (f.level || "all"), topic: t, level: f.level || "all", location: f.location || "", jobs: 0, updated: "2026-11-28" };
        searches.unshift(s);
      } else {
        if (t) s.topic = t;
        if (f.level) s.level = f.level;
        if (f.location != null) s.location = f.location;
      }
      currentSearch = s.name;
      return { ok: true, search: s.name };
    },
    save_app_prefs: async (vals) => { if (vals && vals.daily_cap) capLimit = Number(vals.daily_cap) || 0; return { ok: true }; }, set_theme: async () => ({ ok: true }),
    check_update: async () => ({ ok: true, current: "1.9.1", latest: q.has("update") ? "1.10.0" : "1.9.1", newer: q.has("update"), url: "https://github.com/AkhilBaja3005/job-finder/releases/tag/desktop-latest" }),
    start_scan: async (options) => {
      activeTask = options && options.mode === "practice" ? "practice" : "scan";
      activeScript = activeTask === "practice" ? practiceScript : scanScript;
      running = true; started = Date.now(); lineIndex = 0;
      return { ok: true };
    },
    stop_scan: async () => { running = false; return { ok: true }; },
    poll: async (offset) => {
      if (running) lineIndex = Math.min(activeScript.length, Math.floor((Date.now() - started) / 700));
      if (running && lineIndex >= activeScript.length) running = false;
      const lines = activeScript.slice(offset, lineIndex);
      const seen = activeScript.slice(0, lineIndex).join("\n");
      const count = (re) => (seen.match(re) || []).length;
      const doneApply = !running && activeTask === "apply";
      return {
        lines, next: lineIndex, running, exit_code: running ? null : 0, title: activeTask || "scan",
        health: { linkedin_wait: running && q.has("cooldown") ? 45 : 0, gemini: q.has("deadkey") ? { status: "dead", reason: "Every Gemini key was rejected (401/403). Jobs are scored by keyword only; replace the key in Settings." } : q.has("nokey") ? { status: "missing", reason: "No Gemini key is set, so jobs are scored by keyword only." } : { status: "ok", reason: "" } },
        counts: {
          found: activeTask === "prepare" ? 1 : activeTask === "apply" ? applyTargets.length || 1 : 12,
          position: Math.min(12, count(/^\[\d+\//gm) + (activeTask === "prepare" && !running ? 1 : 0)),
          submitted: count(/submitted successfully/g),
          needs_review: count(/verification failed/g),
          skipped: count(/Skipping|Removed/g),
        },
        applied_rows: doneApply ? applyTargets.map((j) => ({
          id: j.id, role: j.role, company: j.company, status: "applied",
          grounding: { answered_from_profile: 9, no_data: [], stopped: [], ungrounded: [], verified: true },
          questions: [
            { question: "Work authorization", answer: "Authorised to work in the UK without restriction" },
            { question: "Earliest start date", answer: "Available to start immediately." },
          ],
        })) : undefined,
      };
    },
    live_view: async () => {
      if (!running || activeTask === "prepare") return { ok: false };
      const svg = "<svg xmlns='http://www.w3.org/2000/svg' width='960' height='540'><rect width='960' height='540' fill='#f6f6f4'/><rect x='60' y='50' width='840' height='60' fill='#fff' stroke='#ddd'/><text x='80' y='90' font-family='sans-serif' font-size='22' fill='#333'>Apply for AI Engineer Intern</text><rect x='60' y='140' width='400' height='44' fill='#fff' stroke='#bbb'/><text x='72' y='168' font-family='sans-serif' font-size='16' fill='#555'>Akhil Baja</text><rect x='60' y='204' width='400' height='44' fill='#fff' stroke='#bbb'/><text x='72' y='232' font-family='sans-serif' font-size='16' fill='#555'>me@example.com</text></svg>";
      return { ok: true, url: "https://jobs.example.com/apply/4821", title: "Apply | Acme AI", image: "data:image/svg+xml;utf8," + encodeURIComponent(svg) };
    },
    get_results: async () => { await wait(200); return rows; },
    set_status: async (url, status) => {
      const r = rows.find((x) => x.url === url);
      if (r) r.status = status;
      return { ok: true };
    },
    review_in_chrome: async () => ({ ok: true }),
    review_info: async () => ({ ok: true, reason: "Account creation or CAPTCHA stopped the agent before Submit.", screenshot: false }),
    open_screenshot: async () => ({ ok: true }),
    sync_now: async () => { await wait(600); return { ok: true, pushed: 3, already: rows.length }; },
    sync_cloud_now: async () => { await wait(600); return { ok: true, pushed: 2, already: rows.length }; },
    disconnect_sync: async () => { state.cloud.connected = false; return { ok: true }; },
    delete_account: async (confirmEmail) => {
      if (String(confirmEmail || "").trim().toLowerCase() !== "me@example.com") return { ok: false, error: "The email does not match this account" };
      state.cloud.connected = false; window.__signin = "idle";
      return { ok: true };
    },
    save_mailbox: async (user) => { state.mailbox = { configured: true, user: user || "me@example.com" }; return { ok: true }; },
    gmail_sign_in: async () => { await wait(400); if (window.__noGoogleClient) return { ok: false, needs_setup: true, error: "Google sign-in needs an OAuth client that you create once. Steps are in docs/GMAIL_OAUTH_SETUP.md." }; state.mailbox = { configured: true, user: "me@gmail.com", source: "google" }; return { ok: true, email: "me@gmail.com" }; },
    gmail_sign_out: async () => { state.mailbox = { configured: false }; return { ok: true }; },
    disconnect_mailbox: async () => { state.mailbox = { configured: false }; return { ok: true }; },
    get_dashboard: async () => {
      const wk = (i) => { const d = new Date(); d.setDate(d.getDate() - ((d.getDay() + 6) % 7) - 7 * (7 - i)); return d.toISOString().slice(0, 10); };
      return { ok: true, confirm_first: 3, confirmed_moves: 1, generated: "",
        funnel: { weeks: Array.from({ length: 8 }, (_, i) => ({ week: wk(i), found: 20 - i, approved: 10 - (i >> 1), applied: 6 + (i % 3), replied: i % 3, interview: i % 2 })), totals: { found: 120, approved: 60, applied: 40, replied: 9, interview: 4 } },
        summary: { by_platform: [{ name: "LinkedIn", applied: 20, replies: 6, interviews: 2, rate: 30 }, { name: "Greenhouse", applied: 10, replies: 1, interviews: 0, rate: 10 }], by_level: [{ name: "Junior", applied: 12, replies: 4, interviews: 2, rate: 33 }, { name: "Unknown", applied: 8, replies: 1, interviews: 0, rate: 13 }] },
        referral_nudges: [{ url: rows[0] ? rows[0].url : "", company: rows[0] ? rows[0].company : "Acme", title: "ML Intern", name: "Sam Patel", linkedin: "https://www.linkedin.com/in/sam-patel", days: 9 }],
        reminders: [rows[1], rows[2], rows[3]].map((r, i) => r && ({ url: r.url, company: r.company, title: r.title, days: 9 + 6 * i, due: 7, applied_on: "2026-11-2" + (8 - i), email: i === 0 ? "recruiter@example.com" : "" })).filter(Boolean),
        pending: [{ url: rows[0] ? rows[0].url : "", company: rows[0] ? rows[0].company : "Acme", stage: "interview", subject: "Interview invitation" }],
        duplicates: rows[2] ? { [rows[2].url]: ["Greenhouse"] } : {} };
    },
    get_timeline: async (url) => ({ ok: true, referrals: mockReferrals[url] || [], timeline: [{ kind: "found", label: "Found", date: "2026-11-01", note: "" }, { kind: "approved", label: "Approved", date: "2026-11-02", note: "" }, { kind: "applied", label: "Applied", date: "2026-11-05", note: "" }], contacts: [{ name: "Jo Recruiter", linkedin: "https://www.linkedin.com/in/jo", last_contact: "2026-11-08" }] }),
    confirm_reply_move: async () => ({ ok: true }),
    nudge_draft: async (url) => {
      const r = rows.find((x) => x.url === url) || { company: "Acme AI", title: "AI Engineer Intern" }, to = r === rows[1] ? "recruiter@example.com" : "";
      const subject = "Following up on my " + r.title + " application", body = "Hello " + r.company + " hiring team,\n\nI applied for the " + r.title + " role at " + r.company + " on 28 November 2026 and wanted to check that my application reached the right person. I am still interested in the role and happy to share anything else that would help. If the position has moved on, a short note would be much appreciated. Thank you for your time.\n\nBest regards,\nAlex";
      return { ok: true, company: r.company, to, subject, body, mailto: to ? "mailto:" + to + "?subject=" + encodeURIComponent(subject) + "&body=" + encodeURIComponent(body) : "" };
    },
    dismiss_followup: async () => ({ ok: true }),
    snooze_followup: async () => ({ ok: true, until: "2026-12-05" }),
    mark_replied: async () => ({ ok: true }),
    get_pay_range: async () => ({ ok: true, ...mockPay }),
    save_pay_range: async (lo, hi, cur) => {
      const n = (v) => { const t = String(v == null ? "" : v).replace(/[,£]/g, "").trim(); return t === "" ? null : Number(t); };
      const a = n(lo), b = n(hi);
      if ((a != null && !(a >= 0)) || (b != null && !(b >= 0))) return { ok: false, error: "Pay must be a number, such as 40000." };
      if (a != null && b != null && a > b) return { ok: false, error: "The minimum is above the maximum." };
      mockPay = { min: a, max: b, currency: cur || "GBP" }; return { ok: true, ...mockPay };
    },
    save_referral: async (url, name, link, asked, status, follow) => {
      if (!String(name || "").trim()) return { ok: false, error: "Enter the name of the person you asked." };
      const list = (mockReferrals[url] = mockReferrals[url] || []);
      list.push({ name, linkedin: link || "", asked_on: asked || new Date().toISOString().slice(0, 10), status: status || "asked", last_follow_up: follow || "" });
      return { ok: true, referrals: list };
    },
    delete_referral: async (url, name) => { mockReferrals[url] = (mockReferrals[url] || []).filter((r) => r.name !== name); return { ok: true, referrals: mockReferrals[url] }; },
    save_contact: async () => ({ ok: true, contacts: [] }),
    delete_contact: async () => ({ ok: true, contacts: [] }),
    export_applications: async () => ({ ok: true, path: "~/Downloads/job-finder-applications.csv", count: rows.length }),
    check_replies_now: async () => ({ ok: true, updated: 0, checked: 14 }),
    open_signin: async () => ({ ok: true }),
    save_window_prefs: async (v) => { state.window_prefs = { ...state.window_prefs, ...v }; return { ok: true }; },
    dismiss_onboarding: async () => { state.onboarding.dismissed = true; return { ok: true }; },
    collapse_onboarding: async (c) => { state.onboarding.collapsed = !!c; return { ok: true }; },
    whats_new: async () => (q.has("whatsnew") ? { ok: true, show: true, version: "1.9.11", releases: [{ version: "1.9.11", sections: [{ title: "Added", items: ["Bulk approve with **Undo**", "Shortcuts help on `?`"] }, { title: "Fixed", items: ["Zoom is remembered"] }] }] } : { ok: true, show: false, releases: [] }),
    dismiss_whats_new: async () => ({ ok: true }),
    get_error_summary: async () => ({ ok: true, days: 7, runs: 9, text: "Last 7 days: 19 sites blocking the scraper, 8 gemini keys dead or rate-limited, 11 timeouts.", top: { key: "blocked", label: "Sites blocking the scraper", count: 19, fix: "Open Settings, Job site sign-ins, and sign in again, or skip the blocked site for a few days." },
      items: [{ key: "blocked", label: "Sites blocking the scraper", count: 19, fix: "Sign in again or skip the site for a few days." }, { key: "keys", label: "Gemini keys dead or rate-limited", count: 8, fix: "Check GEMINI_API_KEY in Settings." }, { key: "timeouts", label: "Timeouts", count: 11, fix: "Lower Max jobs." }] }),
    read_logs: async (errorsOnly) => {
      const all = ["2026-12-01 09:00:01 INFO started Job Finder 1.9.10", "2026-12-01 09:00:05 INFO scan: 42 found", "2026-12-01 09:00:09 ERROR gemini key rejected (HTTP 403)", "2026-12-01 09:00:10 INFO fallback to keyword scoring", "Traceback (most recent call last):", "  File \"x.py\", line 1", "RuntimeError: LinkedIn 429 cool-down"];
      const lines = all.filter((t) => !errorsOnly || /ERROR|Traceback|Error:/.test(t)).map((text) => ({ file: "app.log", text }));
      return { ok: true, files: ["app.log"], lines, errors_only: !!errorsOnly, folder: "~/Library/Logs/Job Finder" };
    },
    save_diagnostics: async () => ({ ok: true, path: "~/Downloads/job-finder-diagnostics-mock.txt", text: "Job Finder 1.9.1 mock diagnostics" }),
    problem_report: async () => ({ ok: true, text: "Job Finder 1.9.1 mock report" }),
    choose_profile_and_import: async () => ({ ok: true, name: "Akhil Baja" }),
    save_key: async () => ({ ok: true, keys: state.keys }),
    save_portal_password: async (v) => { state.portal_password = { set: Boolean(v), hint: v && v.length > 8 ? v.slice(-4) : "" }; return { ok: true, portal_password: state.portal_password }; }, open_url: async () => ({ ok: true }), open_path: async () => ({ ok: true }),
    choose_workspace: async () => ({ ok: false }), choose_resume_and_build_profile: async () => ({ ok: false }),
    get_saved_answers: async () => ({ ok: true, items: savedAnswers.slice(), suggestions: ["Why do you want to work here?", "What are your salary expectations?", "What is your notice period or earliest start date?", "Where did you hear about this role?"], max_entries: 40, max_chars: 600 }),
    save_saved_answers: async (items) => { savedAnswers = items.filter((i) => i.question.trim() && i.answer.trim()); return { ok: true, saved: savedAnswers.length }; },
    schedule_status: async () => ({ ok: true, enabled: false }),
    set_schedule: async () => ({ ok: true }),
    drag_start: async () => { (window.__dragLog = window.__dragLog || []).push(["start"]); return { ok: true }; },
    drag_to: async (dx, dy) => { (window.__dragLog = window.__dragLog || []).push(["to", dx, dy]); return { ok: true }; },
    zoom_window: async () => { (window.__dragLog = window.__dragLog || []).push(["zoom"]); return { ok: true }; },
    google_sign_in: async () => { window.__signin = "waiting"; setTimeout(() => { window.__signin = "done"; }, 2500); return { ok: true }; },
    google_sign_in_status: async () => ({ ok: true, state: window.__signin || "idle", error: "", email: "me@example.com" }),
    cancel_google_sign_in: async () => { window.__signin = "idle"; return { ok: true }; },
    session_check: async () => ({ ok: true, signed_in: true }),
    get_about_you: async () => ({ ok: true, exists: true, unanswered: ["work_authorization", "requires_sponsorship", "notice_period", "seniority"], fields: [
      { key: "work_authorization", section: "Work rights", label: "Where can you work?", kind: "choice", required: true, options: ["Authorised to work in the UK without restriction", "I need a visa to work (sponsorship)"], help: "Almost every form asks. Pick one, or type your own.", value: null },
      { key: "requires_sponsorship", section: "Work rights", label: "Will you need visa sponsorship, now or later?", kind: "bool", required: true, help: "Answered Yes or No on forms.", value: null },
      { key: "notice_period", section: "Availability and pay", label: "When can you start?", kind: "choice", required: true, options: ["Immediately", "2 weeks", "1 month"], value: null },
      { key: "salary_expectations", section: "Availability and pay", label: "Salary expectation", kind: "text", required: false, placeholder: "e.g. 35,000 to 40,000 GBP a year", value: null },
      { key: "seniority", section: "What you are looking for", label: "Which levels?", kind: "multi", required: true, options: ["Intern", "Junior", "Mid", "Senior", "Staff", "Lead", "Manager"], value: [] },
      { key: "gender", section: "Optional: equal-opportunity forms", label: "Gender", kind: "choice", required: false, options: ["Prefer not to say", "Female", "Male", "Non-binary"], default: "Prefer not to say", value: null },
      { key: "disability_status", section: "Optional: equal-opportunity forms", label: "Disability", kind: "choice", required: false, options: ["Prefer not to say", "Yes", "No"], default: "Prefer not to say", value: null } ] }),
    save_about_you: async (answers) => { window.__aboutSaved = answers; return { ok: true, unanswered: [] }; },
    ensure_browser: async () => ({ ok: true }),
    save_pack_cv: async () => ({ ok: true }),
    open_pack_folder: async () => ({ ok: true }),
    refresh_boards: async () => { activeTask = "scan"; activeScript = ["[Boards] Refreshing Greenhouse/Lever/Ashby index...", "[Boards] Indexed 8,412 company boards."]; running = true; started = Date.now(); lineIndex = 0; return { ok: true }; },
    signoff_ready_packs: async () => {
      let signedOff = 0;
      Object.keys(mockPacks).forEach((id) => {
        if (mockPacks[id].state === "needs_signoff" || mockPacks[id].state === "ready") {
          mockPacks[id].state = "signed_off";
          signedOff++;
        }
      });
      return { ok: true, signed_off: signedOff, skipped: 0 };
    },
    draft_followup: async (url, jobId) => {
      const r = rows.find((x) => (jobId && x.id === jobId) || (url && x.url === url)) || { company: "Acme AI", title: "AI Engineer Intern" };
      return {
        ok: true,
        company: r.company,
        title: r.title,
        subject: "Following up: " + r.title + " application",
        body: "Hi " + r.company + " Recruiting Team, I recently applied for the " + r.title + " role and wanted to reiterate my strong interest. My recent work building production RAG pipelines and LLM evaluation suites aligns closely with your team's focus. I would welcome the chance to discuss how I can contribute.",
      };
    },
  } };
  window.dispatchEvent(new Event("pywebviewready"));
})();
