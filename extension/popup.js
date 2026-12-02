const DEFAULT_API_BASE_URL = "https://www.job-finder.space";
const DEFAULT_SYNC_KEY = "";
let API_BASE_URL = DEFAULT_API_BASE_URL;
if (typeof installBusyRetry === "function") installBusyRetry(() => API_BASE_URL);   // retry 429/503 with backoff

document.addEventListener("DOMContentLoaded", () => {
  // Elements - Header & Tabs
  const statusBadge = document.getElementById("backend-status");
  const navTabs = document.querySelectorAll(".nav-tab");
  const tabPanes = document.querySelectorAll(".tab-pane");

  // Tab 1 Elements: ATS & Apply
  const activeRoleTitle = document.getElementById("active-role-title");
  const activeCompanyName = document.getElementById("active-company-name");
  const scoreCircle = document.getElementById("ats-score-circle");
  const scoreSub = document.getElementById("ats-score-sub");
  const alignCard = document.getElementById("alignment-report-card");
  const alignSen = document.getElementById("align-seniority");
  const alignDom = document.getElementById("align-domain");
  const alignVer = document.getElementById("align-verdict");
  const alignFlagsBox = document.getElementById("align-flags-box");
  const alignFlags = document.getElementById("align-flags");
  const missingSkillsSection = document.getElementById("missing-skills-section");
  // Evidence & Risk: what the CV can prove for this job, what it cannot, and what could block the application.
  function renderEvidenceRisk(panel) {
    const sec = document.getElementById("evidence-section");
    const box = document.getElementById("evidence-container");
    const cov = document.getElementById("evidence-coverage");
    if (!sec || !box) return;
    const found = (panel && panel.keywords_found) || [];
    const missing = (panel && panel.keywords_missing) || [];
    const risks = (panel && panel.risks) || [];
    if (!found.length && !missing.length && !risks.length) { sec.style.display = "none"; return; }
    const esc = (t) => String(t).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    const ev = panel.evidence || {};
    const group = (title, color, items, withSnippet) => !items.length ? "" :
      `<div style="margin-top:6px"><div style="font-size:9px;font-weight:700;color:${color};text-transform:uppercase">${title} (${items.length})</div>` +
      items.slice(0, 10).map((t) => `<div style="font-size:10.5px;margin:2px 0">${esc(t)}${withSnippet && ev[t] ? ` <span style="color:#94a3b8">— ${esc(ev[t]).slice(0, 110)}</span>` : ""}</div>`).join("") + "</div>";
    // Skills with no evidence get an "I have this" button: only the person can say it is true, and where they used it.
    const missingGroup = !missing.length ? "" :
      `<div style="margin-top:6px"><div style="font-size:9px;font-weight:700;color:#fbbf24;text-transform:uppercase">No evidence (${missing.length})</div>` +
      missing.slice(0, 10).map((t) => `<div style="font-size:10.5px;margin:2px 0">${esc(t)} <a href="#" class="ev-have" data-skill="${esc(t)}" style="color:#38bdf8;font-size:9.5px">I have this</a><div class="ev-form" data-skill="${esc(t)}" style="display:none;margin-top:3px"><div style="font-size:9px;color:#94a3b8">Only if true. Where did you use it? Kept as your own evidence, not printed on the CV.</div><textarea rows="2" maxlength="500" style="width:100%;font-size:10px"></textarea><div class="ev-err" style="color:#fca5a5;font-size:9px"></div><button type="button" class="ev-ok" style="font-size:10px">Confirm</button> <button type="button" class="ev-cancel" style="font-size:10px">Cancel</button></div></div>`).join("") + "</div>";
    box.innerHTML = group("Risks", "#fca5a5", risks, false) + group("Evidenced in your CV", "#34d399", found, true) + missingGroup;
    box._panel = panel;
    if (cov) cov.textContent = panel.coverage ? `· ${panel.coverage}` : "";
    sec.style.display = "block";
  }

  // "I have this": saved on the profile this extension sends with every analysis (and on the server session, best effort).
  async function confirmSkill(skill, evidence) {
    skill = String(skill || "").trim(); evidence = String(evidence || "").trim();
    if (skill.length < 2 || skill.length > 60) return { ok: false, error: "Write the skill as a short name." };
    if (evidence.length < 20) return { ok: false, error: "Say in a sentence where you used it (at least 20 characters)." };
    if (evidence.length > 500) return { ok: false, error: "Keep it under 500 characters." };
    const st = await new Promise((r) => chrome.storage.local.get(["resumeData", "candidateProfile", "userToken"], r));
    const entry = { skill, evidence, group: "", confirmed_on: new Date().toISOString().slice(0, 10) };
    const patch = {};
    for (const key of ["resumeData", "candidateProfile"]) {
      if (st[key] && typeof st[key] === "object") {
        const rest = (st[key].confirmed_experience || []).filter((i) => String(i.skill || "").toLowerCase() !== skill.toLowerCase());
        patch[key] = { ...st[key], confirmed_experience: [...rest, entry] };
      }
    }
    if (!Object.keys(patch).length) patch.candidateProfile = { confirmed_experience: [entry] };
    await new Promise((r) => chrome.storage.local.set(patch, r));
    try {
      fetch(`${API_BASE_URL}/confirm_experience`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "Authorization": `Bearer ${st.userToken || "guest"}` },
        body: JSON.stringify({ skill, evidence })
      }).catch(() => {});
    } catch (e) { /* the local copy is what the next analysis uses */ }
    return { ok: true };
  }

  (function wireEvidenceBox() {
    const box = document.getElementById("evidence-container");
    if (!box) return;
    box.addEventListener("click", async (e) => {
      const t = e.target;
      if (t.classList && t.classList.contains("ev-have")) {
        e.preventDefault();
        const form = t.parentElement.querySelector(".ev-form"); if (form) form.style.display = "block";
      } else if (t.classList && t.classList.contains("ev-cancel")) {
        t.closest(".ev-form").style.display = "none";
      } else if (t.classList && t.classList.contains("ev-ok")) {
        const form = t.closest(".ev-form"), skill = form.getAttribute("data-skill");
        const res = await confirmSkill(skill, form.querySelector("textarea").value);
        if (!res.ok) { form.querySelector(".ev-err").textContent = res.error; return; }
        const p = box._panel || {};
        const missing = (p.keywords_missing || []).filter((m) => m !== skill);
        const found = (p.keywords_found || []).concat(skill);
        renderEvidenceRisk({ ...p, keywords_missing: missing, keywords_found: found,
          evidence: { ...(p.evidence || {}), [skill]: form.querySelector("textarea").value.trim() }, coverage: `${found.length}/${found.length + missing.length}` });
      }
    });
  })();

  const missingSkillsContainer = document.getElementById("missing-skills-container");

  const previewWrapper = document.getElementById("text-preview-wrapper");
  const previewTitle = document.getElementById("preview-title");
  const previewContent = document.getElementById("text-preview-content");
  const btnCopyPreview = document.getElementById("btn-copy-preview");

  // Custom JD Paste & Edit Elements
  const linkEditJd = document.getElementById("link-edit-jd");
  const btnRefreshTab = document.getElementById("btn-refresh-tab");
  const jdMissingAlert = document.getElementById("jd-missing-alert");
  const btnToggleCustomJd = document.getElementById("btn-toggle-custom-jd");
  const customJdBox = document.getElementById("custom-jd-box");
  const btnCloseCustomJd = document.getElementById("btn-close-custom-jd");
  const customJdTitle = document.getElementById("custom-jd-title");
  const customJdCompany = document.getElementById("custom-jd-company");
  const customJdText = document.getElementById("custom-jd-text");
  const btnSubmitCustomJd = document.getElementById("btn-submit-custom-jd");

  const btnFill = document.getElementById("btn-autofill");
  const btnAutoAttach = document.getElementById("btn-auto-attach");
  const selTailoringIntensity = document.getElementById("sel-tailoring-intensity");
  const selResumeArchetype = document.getElementById("sel-resume-archetype");
  const btnTailorPdf = document.getElementById("btn-tailor-pdf");
  const btnQuickTailor = document.getElementById("btn-quick-tailor");
  const btnQuickOutreach = document.getElementById("btn-quick-outreach");
  const atsVerdictBadge = document.getElementById("ats-verdict-badge");
  const btnEmailTailor = document.getElementById("btn-email-tailor");
  const btnCoverLetter = document.getElementById("btn-cover-letter");
  const btnCompanyBrief = document.getElementById("btn-company-brief");
  const btnOutreach = document.getElementById("btn-outreach");

  // Quick Outreach Drawer Elements
  const outreachTextBox = document.getElementById("outreach-text-box");
  const btnOutreachInmail = document.getElementById("btn-outreach-inmail");
  const btnOutreachEmail = document.getElementById("btn-outreach-email");
  const btnCopyOutreach = document.getElementById("btn-copy-outreach");
  const btnQuickInmail = document.getElementById("btn-quick-inmail");

  // Tab 2 Elements: Profile
  const btnSyncBackendNow = document.getElementById("btn-sync-backend-now");
  const profFirstName = document.getElementById("prof-firstName");
  const profLastName = document.getElementById("prof-lastName");
  const profEmail = document.getElementById("prof-email");
  const profPhone = document.getElementById("prof-phone");
  const profLocation = document.getElementById("prof-location");
  const profLinkedin = document.getElementById("prof-linkedin");
  const profGithub = document.getElementById("prof-github");
  const profPortfolio = document.getElementById("prof-portfolio");
  const profSkills = document.getElementById("prof-skills");
  const profNotice = document.getElementById("prof-notice");
  const profSalary = document.getElementById("prof-salary");
  const eeoWorkAuth = document.getElementById("eeo-work-auth");
  const eeoSponsorship = document.getElementById("eeo-sponsorship");
  const profSummary = document.getElementById("prof-summary");
  const btnSaveProfile = document.getElementById("btn-save-profile");

  // Tab 3 Elements: Settings
  const userTokenInput = document.getElementById("user-token");   // the sync-key box was removed from the page; null-safe everywhere
  let storedUserToken = "";                                        // the credential in storage (session token or a key synced from the website)
  try {
    chrome.storage.local.get(["userToken"], (i) => { storedUserToken = ((i && i.userToken) || "").trim(); });
    chrome.storage.onChanged.addListener((ch, area) => { if (area === "local" && ch.userToken) storedUserToken = String(ch.userToken.newValue || "").trim(); });
  } catch (e) { /* not in an extension page */ }
  const customApiKeyInput = document.getElementById("custom-api-key");
  // Optional own LLM key. Kept in chrome.storage.local only; the field never shows the saved value back.
  if (customApiKeyInput) {
    chrome.storage.local.get(["customApiKey"], (items) => {
      const saved = items && items.customApiKey;
      if (saved) customApiKeyInput.placeholder = "Saved key ending " + saved.slice(-4) + " (paste a new one to replace)";
    });
    customApiKeyInput.addEventListener("change", () => {
      const value = customApiKeyInput.value.trim();
      chrome.storage.local.set({ customApiKey: value }, () => {
        customApiKeyInput.value = "";
        customApiKeyInput.placeholder = value ? "Saved key ending " + value.slice(-4) + " (paste a new one to replace)" : "Gemini, Claude (sk-ant-) or OpenAI (sk-) key";
      });
    });
  }
  const backendUrlInput = document.getElementById("backend-url-input");
  const userInfoCard = document.getElementById("user-info-card");
  const userNameDisplay = document.getElementById("user-name-display");
  const userEmailDisplay = document.getElementById("user-email-display");
  const btnSaveSettings = document.getElementById("btn-save-settings");
  const toast = document.getElementById("popup-toast");

  let currentJobInfo = null;
  let activePreviewText = "";
  let lastScannedTabUrl = "";
  window.selectedUserSkills = new Set();
  window.baseAtsScore = null;

  function showToast(msg) {
    if (!toast) return;
    toast.textContent = msg;
    toast.style.display = "block";
    setTimeout(() => { toast.style.display = "none"; }, 3500);
  }

  // ----------------------------------------------------
  // Helper: Recursive Skill Extractor
  // ----------------------------------------------------
  function extractSkillsList(skills) {
    if (!skills) return [];
    if (typeof skills === "string") {
      return skills.split(",").map((s) => s.trim()).filter(Boolean);
    }
    if (Array.isArray(skills)) {
      const list = [];
      skills.forEach((item) => {
        if (typeof item === "string") {
          list.push(item.trim());
        } else if (item && typeof item === "object") {
          if (item.skill) list.push(String(item.skill).trim());
          else if (item.name) list.push(String(item.name).trim());
          else if (Array.isArray(item.skills)) list.push(...extractSkillsList(item.skills));
          else {
            Object.values(item).forEach((v) => {
              if (typeof v === "string") list.push(v.trim());
              else if (Array.isArray(v)) list.push(...extractSkillsList(v));
            });
          }
        }
      });
      return Array.from(new Set(list)).filter(Boolean);
    }
    if (typeof skills === "object") {
      const list = [];
      Object.values(skills).forEach((val) => {
        if (typeof val === "string") list.push(val.trim());
        else if (Array.isArray(val)) list.push(...extractSkillsList(val));
      });
      return Array.from(new Set(list)).filter(Boolean);
    }
    return [];
  }

  // ----------------------------------------------------
  // Tab Switching
  // ----------------------------------------------------
  navTabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      navTabs.forEach((t) => t.classList.remove("active"));
      tabPanes.forEach((p) => p.classList.remove("active"));

      tab.classList.add("active");
      const targetId = tab.getAttribute("data-target");
      const targetPane = document.getElementById(targetId);
      if (targetPane) targetPane.classList.add("active");
    });
  });

  // ----------------------------------------------------
  // User & Base URL Sync
  // ----------------------------------------------------
  // ----------------------------------------------------
  // Sign in: email code and Google. A sync key still works; the user can switch at any time.
  // ----------------------------------------------------
  let currentAuthMode = "sync";
  let sessionTokenCache = "";
  const auth = ExtAuth.create({
    fetch: (...a) => fetch(...a),
    apiBase: () => API_BASE_URL,
    storage: chrome.storage.local,
    tabsCreate: (o) => chrome.tabs.create(o),
    crypto: window.crypto,
    btoa: (s) => window.btoa(s),
  });
  const $ = (id) => document.getElementById(id);
  function signInMessage(text, bad) {
    const el = $("signin-msg");
    if (!el) return;
    el.textContent = text || "";
    el.style.color = bad ? "#f87171" : "#94a3b8";
  }
  function renderSignIn(email) {
    const signedIn = currentAuthMode === "session";
    if ($("signin-out-view")) $("signin-out-view").style.display = signedIn ? "none" : "block";
    if ($("signin-in-view")) $("signin-in-view").style.display = signedIn ? "block" : "none";
    if ($("signin-as")) $("signin-as").textContent = email ? `Signed in as ${email}` : "Signed in";
    if ($("signout-note")) $("signout-note").textContent = "Signing out ends this session on the server.";
    if (signedIn && userTokenInput) userTokenInput.value = "";
  }
  function afterSignIn(res) {
    if (!res.ok) { signInMessage(res.message, !res.cancelled); return; }
    currentAuthMode = "session";
    chrome.storage.local.get(["userToken"], (items) => {
      sessionTokenCache = (items.userToken || "").trim();
      signInMessage("");
      if ($("signin-code")) $("signin-code").value = "";
      if ($("signin-code-row")) $("signin-code-row").style.display = "none";
      renderSignIn(res.email);
      fetchUserInfo(sessionTokenCache, true);
    });
  }
  async function withBusy(btn, fn) {
    if (!btn || btn.disabled) return;
    btn.disabled = true;
    try { await fn(); } finally { btn.disabled = false; }
  }
  if ($("btn-signin-send")) $("btn-signin-send").addEventListener("click", () => withBusy($("btn-signin-send"), async () => {
    signInMessage("Sending...");
    const r = await auth.requestCode($("signin-email").value);
    signInMessage(r.message, !r.ok);
    if (r.ok && $("signin-code-row")) $("signin-code-row").style.display = "block";
  }));
  if ($("btn-signin-verify")) $("btn-signin-verify").addEventListener("click", () => withBusy($("btn-signin-verify"), async () => {
    signInMessage("Checking...");
    afterSignIn(await auth.verifyCode($("signin-email").value, $("signin-code").value));
  }));
  if ($("btn-signin-google")) $("btn-signin-google").addEventListener("click", () => withBusy($("btn-signin-google"), async () => {
    signInMessage("Opening Google...");
    afterSignIn(await auth.signInWithGoogle((m) => signInMessage(m)));
  }));
  if ($("btn-signout")) $("btn-signout").addEventListener("click", () => withBusy($("btn-signout"), async () => {
    await auth.signOut();
    currentAuthMode = "sync";
    sessionTokenCache = "";
    chrome.storage.local.get(["userToken"], (items) => {
      if (userTokenInput) userTokenInput.value = ExtAuth.normalizeCredential(items.userToken || "");
      renderSignIn("");
      if (userInfoCard) userInfoCard.style.display = "none";
      signInMessage("Signed out.");
      showToast("Signed out");
    });
  }));

  function getBaseUrl() {
    return API_BASE_URL;
  }

  function getAuthToken() {
    // A signed-in session has no text in the sync key box: keep the stored session token.
    const typed = (userTokenInput?.value || "").trim();
    if (!typed && currentAuthMode === "session" && sessionTokenCache) return sessionTokenCache;
    return ExtAuth.normalizeCredential(typed || storedUserToken);
  }

  const extUpdateBanner = document.getElementById("ext-update-banner");
  const extUpdateText = document.getElementById("ext-update-text");
  const extUpdateBtn = document.getElementById("ext-update-btn");

  function compareVersions(v1, v2) {
    const p1 = (v1 || "0").split(".").map(Number);
    const p2 = (v2 || "0").split(".").map(Number);
    const maxLen = Math.max(p1.length, p2.length);
    for (let i = 0; i < maxLen; i++) {
      const num1 = p1[i] || 0;
      const num2 = p2[i] || 0;
      if (num1 > num2) return 1;
      if (num1 < num2) return -1;
    }
    return 0;
  }

  function checkVersionUpdate() {
    try {
      const currentVersion = (chrome.runtime?.getManifest?.()?.version) || "3.1.0";
      fetch(`${API_BASE_URL}/extension_version_hash`, { headers: { "Accept": "application/json" } })
        .then((res) => res.ok ? res.json() : null)
        .then((data) => {
          if (!data) return;
          const serverVersion = data.version;
          if (serverVersion && compareVersions(serverVersion, currentVersion) > 0) {
            if (extUpdateBanner && extUpdateText) {
              extUpdateText.textContent = `v${serverVersion} available (Installed: v${currentVersion})`;
              if (extUpdateBtn) {
                extUpdateBtn.href = `${API_BASE_URL}${data.download_url || '/download_extension_zip'}`;
              }
              extUpdateBanner.style.display = "flex";
            }
          } else if (extUpdateBanner) {
            extUpdateBanner.style.display = "none";
          }
        })
        .catch(() => {});
    } catch (e) {}
  }

  function checkHealth() {
    fetch(`${API_BASE_URL}/healthz`, { headers: { "Accept": "application/json" } })
      .then((res) => {
        if (res.ok) {
          statusBadge.innerHTML = '<span class="status-dot"></span><span>Connected</span>';
          statusBadge.style.color = "#34d399";
          checkVersionUpdate();
        } else {
          statusBadge.innerHTML = '<span>Offline </span>';
          statusBadge.style.color = "#f87171";
          if (extUpdateBanner) extUpdateBanner.style.display = "none";
        }
      })
      .catch(() => {
        statusBadge.innerHTML = '<span>Offline </span>';
        statusBadge.style.color = "#f87171";
        if (extUpdateBanner) extUpdateBanner.style.display = "none";
      });
  }

  async function fetchUserInfo(syncKey, showAlert = false) {
    const key = ExtAuth.normalizeCredential(syncKey || getAuthToken());
    if (!key) {
      if (showAlert) showToast("Set your 6-digit Sync Key in Settings first!");
      return;
    }

    try {
      // 1. Fetch user data from /user/me
      const res = await fetch(`${API_BASE_URL}/user/me`, {
        headers: { "Authorization": `Bearer ${key}`, "Accept": "application/json" }
      });
      const ct = res.headers.get("content-type") || "";

      let resume = null;
      let userEmail = "";
      let userName = "";

      if (res.ok && ct.includes("application/json")) {
        const data = await res.json();
        if (data) {
          userEmail = data.email || "";
          userName = data.resume_name || "";
          if (data.resume_data) {
            resume = data.resume_data;
            if (resume.name) userName = resume.name;
          }
        }
      }

      // 2. Fallback / Enrichment from /get_session_resume
      if (!resume || !resume.name) {
        try {
          const sessRes = await fetch(`${API_BASE_URL}/get_session_resume`, {
            headers: { "Authorization": `Bearer ${key}`, "Accept": "application/json" }
          });
          if (sessRes.ok) {
            const sessData = await sessRes.json();
            if (sessData && sessData.data && sessData.data.name) {
              resume = sessData.data;
              if (resume.name) userName = resume.name;
            }
          }
        } catch (e) {}
      }

      // 3. Fetch Master Resume Archetypes
      try {
        const archRes = await fetch(`${API_BASE_URL}/user/archetypes`, {
          headers: { "Authorization": `Bearer ${key}`, "Accept": "application/json" }
        });
        if (archRes.ok) {
          const archData = await archRes.json();
          if (selResumeArchetype && archData.archetypes && archData.archetypes.length > 0) {
            selResumeArchetype.innerHTML = "";
            archData.archetypes.forEach((arch) => {
              const opt = document.createElement("option");
              opt.value = arch.name;
              opt.textContent = arch.name + (arch.is_active ? " (Active)" : "");
              if (arch.is_active || arch.name === archData.active_archetype) {
                opt.selected = true;
              }
              selResumeArchetype.appendChild(opt);
            });

            selResumeArchetype.onchange = async () => {
              const selectedName = selResumeArchetype.value;
              showToast(`Switching to archetype: ${selectedName}...`);
              try {
                const swRes = await fetch(`${API_BASE_URL}/user/archetypes/switch`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json", "Authorization": `Bearer ${key}` },
                  body: JSON.stringify({ archetype_name: selectedName })
                });
                if (swRes.ok) {
                  showToast(`Switched to ${selectedName}`);
                  fetchUserInfo(key, false);
                }
              } catch (err) {}
            };
          }
        }
      } catch (e) {}

      const displayName = userName || (userEmail ? userEmail.split("@")[0] : "Candidate Profile");
      if (userNameDisplay) userNameDisplay.textContent = `Synced: ${displayName}`;
      if (userEmailDisplay && userEmail) userEmailDisplay.textContent = `${userEmail}`;
      if (userInfoCard) userInfoCard.style.display = "flex";

      if (resume) {
        populateProfileUI(resume, true);
        chrome.storage.local.set({ resumeData: resume, userToken: key });
        if (showAlert) showToast("Synced profile & resume from web app!");
      } else {
        if (showAlert) showToast("Connected! No resume uploaded yet in web app.");
      }
    } catch (e) {
      if (showAlert) showToast("Could not connect to backend server");
    }
  }

  function populateProfileUI(resume, forceOverwrite = false) {
    if (!resume) return;

    const fullName = (resume.name || "").trim().split(/\s+/);
    if (profFirstName && (forceOverwrite || !profFirstName.value)) profFirstName.value = fullName[0] || "";
    if (profLastName && (forceOverwrite || !profLastName.value)) profLastName.value = fullName.slice(1).join(" ") || "";
    if (profEmail && (forceOverwrite || !profEmail.value)) profEmail.value = resume.email || "";
    if (profPhone && (forceOverwrite || !profPhone.value)) profPhone.value = resume.phone || "";
    if (profLocation && (forceOverwrite || !profLocation.value)) profLocation.value = resume.location || "";

    const links = Array.isArray(resume.links) ? resume.links : [];
    const linkedin = links.find((l) => l.toLowerCase().includes("linkedin")) || resume.linkedin || "";
    const github = links.find((l) => l.toLowerCase().includes("github")) || resume.github || "";
    const portfolio = links.find((l) => !l.toLowerCase().includes("linkedin") && !l.toLowerCase().includes("github")) || resume.portfolio || "";

    if (profLinkedin && (forceOverwrite || !profLinkedin.value)) profLinkedin.value = linkedin;
    if (profGithub && (forceOverwrite || !profGithub.value)) profGithub.value = github;
    if (profPortfolio && (forceOverwrite || !profPortfolio.value)) profPortfolio.value = portfolio;

    const skillsList = extractSkillsList(resume.skills);
    const skillsStr = skillsList.join(", ");
    if (profSkills && (forceOverwrite || !profSkills.value)) profSkills.value = skillsStr;

    const notice = resume.notice_period || resume.noticePeriod || "";
    if (profNotice && (forceOverwrite || !profNotice.value)) profNotice.value = notice || "Available immediately";

    const salary = resume.salary_expectations || resume.salary || "";
    if (profSalary && (forceOverwrite || !profSalary.value)) profSalary.value = salary || "Competitive market rate";

    const workAuth = resume.work_auth || resume.workAuth || (resume.eeo && resume.eeo.workAuth) || "";
    if (eeoWorkAuth && (forceOverwrite || !eeoWorkAuth.value)) eeoWorkAuth.value = workAuth || "Yes";

    const sponsorship = resume.sponsorship || (resume.eeo && resume.eeo.sponsorship) || "";
    if (eeoSponsorship && (forceOverwrite || !eeoSponsorship.value)) eeoSponsorship.value = sponsorship || "No";

    if (profSummary && (forceOverwrite || !profSummary.value)) {
      if (typeof resume === "object") {
        profSummary.value = JSON.stringify(resume, null, 2);
      } else {
        profSummary.value = String(resume || "");
      }
    }
  }

  function getCleanUrl(url) {
    if (!url || typeof url !== "string") return "";
    try {
      const u = new URL(url);
      const originPath = `${u.origin}${u.pathname}`.toLowerCase().replace(/\/+$/, "");
      const ID_PARAMS = ["currentjobid", "jobid", "job_id", "jk", "vjk", "gh_jid", "gh_src", "token", "id", "req_id", "requisition_id"];
      const keptParams = [];
      u.searchParams.forEach((val, key) => {
        const kLow = key.toLowerCase();
        if (ID_PARAMS.includes(kLow) && val) {
          keptParams.push(`${kLow}=${encodeURIComponent(val)}`);
        }
      });
      keptParams.sort();
      let hashPart = "";
      if (u.hash && u.hash.length > 2 && !u.hash.startsWith("#/apply")) {
        hashPart = u.hash.toLowerCase().split("?")[0];
      }
      return keptParams.length > 0 ? `${originPath}?${keptParams.join("&")}${hashPart}` : `${originPath}${hashPart}`;
    } catch (e) {
      return url.split("?")[0].split("#")[0].toLowerCase().replace(/\/+$/, "");
    }
  }

  // ----------------------------------------------------
  // Robust Active Tab Query Helper for Side Panel & Popup
  // ----------------------------------------------------
  // Without the "tabs" permission Chrome hides tab.url unless the user just opened the panel on that tab,
  // so a tab with an id but no url is still the right tab: the content script reports the real url itself.
  function getActiveTab(callback) {
    chrome.tabs.query({ active: true, lastFocusedWindow: true }, (tabs) => {
      if (tabs && tabs[0] && tabs[0].id) { callback(tabs[0]); return; }
      chrome.tabs.query({ active: true, currentWindow: true }, (curTabs) => {
        if (curTabs && curTabs[0] && curTabs[0].id) { callback(curTabs[0]); return; }
        chrome.tabs.query({ active: true }, (allTabs) => {
          callback(allTabs && allTabs[0] ? allTabs[0] : null);
        });
      });
    });
  }

  // ----------------------------------------------------
  // Load Storage Initialization
  // ----------------------------------------------------
  getActiveTab((activeTab) => {
    const activeTabUrl = activeTab?.url || "";
    const cleanActiveUrl = getCleanUrl(activeTabUrl);

    chrome.storage.local.get([
      "backendUrl", "userToken", "authMode", "authEmail", "resumeData", "eeoProfile", "noticePeriod",
      "salaryExpectations", "customJdState", "lastPreviewState", "lastAtsAnalysis"
    ], (items) => {
      currentAuthMode = items && items.authMode === "session" ? "session" : "sync";
      if (currentAuthMode === "session") sessionTokenCache = (items.userToken || "").trim();
      renderSignIn(items && items.authEmail);
      const effectiveUrl = (items && items.backendUrl && items.backendUrl.trim()) ? items.backendUrl.trim().replace(/\/+$/, "") : DEFAULT_API_BASE_URL;
      API_BASE_URL = effectiveUrl;
      if (backendUrlInput) backendUrlInput.value = API_BASE_URL;

      const effectiveToken = (items && items.userToken && items.userToken.trim()) ? ExtAuth.normalizeCredential(items.userToken) : (DEFAULT_SYNC_KEY || "");
      if (effectiveToken) {
        if (userTokenInput && currentAuthMode !== "session") userTokenInput.value = effectiveToken;
        if (!items || !items.userToken) {
          chrome.storage.local.set({ userToken: effectiveToken, backendUrl: API_BASE_URL });
        }
        fetchUserInfo(effectiveToken);
      }
      if (items && items.resumeData) populateProfileUI(items.resumeData);

      const eeo = items?.eeoProfile || {};
      if (eeo.workAuth && eeoWorkAuth) eeoWorkAuth.value = eeo.workAuth;
      if (eeo.sponsorship && eeoSponsorship) eeoSponsorship.value = eeo.sponsorship;

      if (items?.noticePeriod && profNotice) profNotice.value = items.noticePeriod;
      if (items?.salaryExpectations && profSalary) profSalary.value = items.salaryExpectations;

      const cachedAnalysis = items?.lastAtsAnalysis;
      const cleanAnalysisUrl = getCleanUrl(cachedAnalysis?.url);

      const cachedJd = items?.customJdState;
      const cleanJdUrl = getCleanUrl(cachedJd?.url);

      // ONLY restore cached ATS score and custom JD if the user is on the exact SAME job page URL!
      if (cleanAnalysisUrl && cleanActiveUrl && cleanAnalysisUrl === cleanActiveUrl) {
        if (scoreCircle && cachedAnalysis.fit_score) scoreCircle.textContent = `${cachedAnalysis.fit_score}%`;
        if (scoreSub) scoreSub.textContent = cachedAnalysis.fit_score >= 70 ? "Strong match profile" : "Missing key keywords";
        if (atsVerdictBadge && cachedAnalysis.fit_score) {
          const s = cachedAnalysis.fit_score;
          atsVerdictBadge.textContent = s >= 70 ? "Strong Match" : s >= 50 ? "Moderate Fit" : "Low Fit";
          atsVerdictBadge.style.color = s >= 70 ? "#34d399" : s >= 50 ? "#38bdf8" : "#fca5a5";
          atsVerdictBadge.style.background = s >= 70 ? "rgba(16, 185, 129, 0.15)" : s >= 50 ? "rgba(56, 189, 248, 0.15)" : "rgba(239, 68, 68, 0.15)";
        }
        if (activeRoleTitle && cachedAnalysis.title) activeRoleTitle.textContent = cachedAnalysis.title;
        if (activeCompanyName && cachedAnalysis.company) activeCompanyName.textContent = cachedAnalysis.company;
        if (alignSen && cachedAnalysis.seniority) alignSen.textContent = cachedAnalysis.seniority;
        if (alignDom && cachedAnalysis.domain) alignDom.textContent = cachedAnalysis.domain;
        if (alignVer && cachedAnalysis.verdict) alignVer.textContent = cachedAnalysis.verdict;
        if (alignCard) alignCard.style.display = "block";
        renderEvidenceRisk(cachedAnalysis.evidencePanel);
        if (cachedAnalysis.flags && cachedAnalysis.flags !== "None detected" && alignFlagsBox && alignFlags) {
          alignFlags.textContent = cachedAnalysis.flags;
          alignFlagsBox.style.display = "block";
        }
      } else {
        // Different page -> reset ATS score card for fresh scan
        if (activeRoleTitle) activeRoleTitle.textContent = "Detecting job page...";
        if (activeCompanyName) activeCompanyName.textContent = "Open LinkedIn, Indeed, Greenhouse, or Lever";
        if (scoreCircle) scoreCircle.textContent = "⏳";
        if (scoreSub) scoreSub.textContent = "Computing ATS match score...";
        if (atsVerdictBadge) {
          atsVerdictBadge.textContent = "Analyzing";
          atsVerdictBadge.style.color = "#38bdf8";
          atsVerdictBadge.style.background = "rgba(56, 189, 248, 0.15)";
        }
        const alignCard = document.getElementById("alignment-report-card");
        if (alignCard) alignCard.style.display = "none";
        if (missingSkillsSection) missingSkillsSection.style.display = "none";
        if (previewWrapper) previewWrapper.style.display = "none";
        if (jdMissingAlert) jdMissingAlert.style.display = "none";
      }

      // Restore custom JD ONLY if on the exact same page
      if (cleanJdUrl && cleanActiveUrl && cleanJdUrl === cleanActiveUrl) {
        if (customJdTitle && cachedJd.title) customJdTitle.value = cachedJd.title;
        if (customJdCompany && cachedJd.company) customJdCompany.value = cachedJd.company;
        if (customJdText && cachedJd.text) customJdText.value = cachedJd.text;
      } else {
        if (customJdTitle) customJdTitle.value = "";
        if (customJdCompany) customJdCompany.value = "";
        if (customJdText) customJdText.value = "";
      }

      // Restore cached preview ONLY if on the same page
      if (items?.lastPreviewState && items.lastPreviewState.text && items.lastPreviewState.url && getCleanUrl(items.lastPreviewState.url) === cleanActiveUrl) {
        activePreviewText = items.lastPreviewState.text;
        if (previewTitle && items.lastPreviewState.title) previewTitle.textContent = items.lastPreviewState.title;
        if (previewContent) previewContent.textContent = items.lastPreviewState.text;
        if (previewWrapper) previewWrapper.style.display = "block";
      }

      checkHealth();
      scanActiveTab();
    });
  });

  // ----------------------------------------------------
  // Active Tab Scraping & ATS Gap Analysis
  // ----------------------------------------------------
  function handleJobDetails(details, hint) {
    if (!details || (!details.title && !details.description)) {
      if (activeRoleTitle) activeRoleTitle.textContent = "No job posting detected";
      if (activeCompanyName) activeCompanyName.textContent = hint === "reload" ? "Reload this tab (F5) so the extension can read it, then press Rescan Tab" : "Open LinkedIn, Indeed, or Greenhouse";
      if (scoreCircle) scoreCircle.textContent = "—";
      if (scoreSub) scoreSub.textContent = "Navigate to a job posting tab";
      if (jdMissingAlert) jdMissingAlert.style.display = "block";
      return;
    }

    currentJobInfo = details;
    if (activeRoleTitle) activeRoleTitle.textContent = details.title || "Detected Job Posting";
    if (activeCompanyName) activeCompanyName.textContent = details.company || "Hiring Company";

    // UK Visa Sponsor verification for the active job's company
    const activeSponsorBadge = document.getElementById("active-sponsor-badge");
    const activeSponsorNotice = document.getElementById("active-sponsor-notice");
    const activeSponsorDesc = document.getElementById("active-sponsor-desc");

    if (details.company && details.company.trim()) {
      chrome.runtime.sendMessage({ action: "CHECK_SPONSOR", company: details.company.trim() }, (res) => {
        if (!chrome.runtime.lastError && res && activeSponsorBadge) {
          activeSponsorBadge.style.display = "inline-flex";
          activeSponsorBadge.className = `jf-sponsor-badge ${res.is_sponsor ? "sponsor-yes" : "sponsor-no"}`;
          activeSponsorBadge.textContent = res.is_sponsor ? "UK Visa Sponsor" : "Not on sponsor";

          if (!res.is_sponsor && activeSponsorNotice) {
            activeSponsorNotice.style.display = "block";
            if (activeSponsorDesc) {
              activeSponsorDesc.textContent = `${details.company} is not currently registered as a visa sponsor with the UK government.`;
            }
          } else if (activeSponsorNotice) {
            activeSponsorNotice.style.display = "none";
          }
        }
      });
    } else {
      if (activeSponsorBadge) activeSponsorBadge.style.display = "none";
      if (activeSponsorNotice) activeSponsorNotice.style.display = "none";
    }

    if (customJdTitle) customJdTitle.value = details.title || "";
    if (customJdCompany) customJdCompany.value = details.company || "";
    if (customJdText) customJdText.value = details.description || "";

    const descLen = (details.description || "").trim().length;
    const titleLower = (details.title || "").toLowerCase();
    const descLower = (details.description || "").toLowerCase();
    const isJdMissing = descLen < 150 || titleLower === "careers" || descLower.includes("job description is missing") || descLower.includes("unspecified job description");

    if (jdMissingAlert) {
      jdMissingAlert.style.display = isJdMissing ? "block" : "none";
    }

    chrome.storage.local.get(["userToken", "resumeData", "candidateProfile"], (items) => {
      const token = items ? items.userToken || "guest" : "guest";
      const candidateProfile = (items && (items.resumeData || items.candidateProfile)) || null;

      fetch(`${API_BASE_URL}/analyze_job`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Authorization": `Bearer ${token}`
        },
        body: JSON.stringify({
          job_url: details.url,
          job_title: details.title,
          company: details.company,
          job_description: details.description,
          candidate_profile: candidateProfile,
          send_email: false,
          skip_tailoring: true,
          source_mode: "extension"
        })
      })
        .then(async (res) => {
          if (!res.ok) {
            let errMsg = "Backend error";
            try {
              const errData = await res.json();
              errMsg = errData.detail || errMsg;
            } catch (e) {}
            throw new Error(errMsg);
          }
          const reader = res.body.getReader();
          const decoder = new TextDecoder();
          let buf = "";
          while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buf += decoder.decode(value, { stream: true });
            const lines = buf.split("\n");
            buf = lines.pop();
            for (const line of lines) {
              try {
                const ev = JSON.parse(line);
                if (ev.type === "result") {
                  const score = ev.fit_score !== undefined ? ev.fit_score : 75;
                  scoreCircle.textContent = `${score}%`;
                  scoreSub.textContent = score >= 70 ? "Strong match profile" : "Missing key keywords";
                  scoreCircle.style.borderColor = score >= 70 ? "#34d399" : score >= 50 ? "#38bdf8" : "#fb7185";
                  scoreCircle.style.color = score >= 70 ? "#34d399" : score >= 50 ? "#38bdf8" : "#fb7185";
                  if (atsVerdictBadge) {
                    if (score >= 70) {
                      atsVerdictBadge.textContent = "Strong Match";
                      atsVerdictBadge.style.color = "#34d399";
                      atsVerdictBadge.style.background = "rgba(16, 185, 129, 0.15)";
                      atsVerdictBadge.style.borderColor = "rgba(16, 185, 129, 0.35)";
                    } else if (score >= 50) {
                      atsVerdictBadge.textContent = "Moderate Fit";
                      atsVerdictBadge.style.color = "#38bdf8";
                      atsVerdictBadge.style.background = "rgba(56, 189, 248, 0.15)";
                      atsVerdictBadge.style.borderColor = "rgba(56, 189, 248, 0.35)";
                    } else {
                      atsVerdictBadge.textContent = "Low Fit";
                      atsVerdictBadge.style.color = "#fca5a5";
                      atsVerdictBadge.style.background = "rgba(239, 68, 68, 0.15)";
                      atsVerdictBadge.style.borderColor = "rgba(239, 68, 68, 0.35)";
                    }
                  }

                  try {
                    chrome.runtime.sendMessage({ action: "SET_BADGE", score });
                  } catch (e) {}

                  const ma = ev.analysis && ev.analysis.match_analysis ? ev.analysis.match_analysis : {};
                  const missing = ma.missing_skills || [];

                  if (ev.company && (!currentJobInfo.company || currentJobInfo.company === "Target Company")) {
                    currentJobInfo.company = ev.company;
                    activeCompanyName.textContent = ev.company;
                  }
                  if (ev.job_title && currentJobInfo.title && currentJobInfo.title.length > 40) {
                    currentJobInfo.title = ev.job_title;
                    activeRoleTitle.textContent = ev.job_title;
                  }

                  if (ma.alignment_report && alignCard && alignSen && alignDom && alignVer) {
                    alignSen.textContent = ma.alignment_report.seniority || "Direct Alignment";
                    alignDom.textContent = ma.alignment_report.domain || "High Alignment";
                    alignVer.textContent = ma.alignment_report.verdict || "Strong Match";
                    const rf = ma.alignment_report.red_flags;
                    if (rf && rf !== "None detected" && alignFlagsBox && alignFlags) {
                      alignFlags.textContent = rf;
                      alignFlagsBox.style.display = "block";
                    } else if (alignFlagsBox) {
                      alignFlagsBox.style.display = "none";
                    }
                    alignCard.style.display = "block";
                  }

                  // Save ATS Analysis state to storage for persistent restoration across popup closures
                  chrome.storage.local.set({
                    lastAtsAnalysis: {
                      fit_score: score,
                      title: details.title,
                      company: details.company,
                      seniority: alignSen ? alignSen.textContent : "",
                      domain: alignDom ? alignDom.textContent : "",
                      verdict: alignVer ? alignVer.textContent : "",
                      flags: alignFlags ? alignFlags.textContent : "",
                      missingSkills: missing || [],
                      evidencePanel: (ev.analysis && ev.analysis.evidence_panel) || null,
                      url: details.url
                    }
                  });

                  renderEvidenceRisk(ev.analysis && ev.analysis.evidence_panel);

                  if (missing.length > 0) {
                    window.selectedUserSkills = window.selectedUserSkills || new Set();
                    missingSkillsContainer.innerHTML = missing.slice(0, 8).map((s) => {
                      const isSelected = window.selectedUserSkills.has(s);
                      return `<span class="skill-chip ${isSelected ? "selected" : ""}" data-skill="${s}">${isSelected ? "" : "+ "}${s}</span>`;
                    }).join("");
                    missingSkillsSection.style.display = "block";

                    window.baseAtsScore = score;
                    missingSkillsContainer.querySelectorAll(".skill-chip").forEach((chip) => {
                      chip.addEventListener("click", () => {
                        const sk = chip.getAttribute("data-skill");
                        if (window.selectedUserSkills.has(sk)) {
                          window.selectedUserSkills.delete(sk);
                          chip.classList.remove("selected");
                          chip.textContent = "+ " + sk;
                        } else {
                          window.selectedUserSkills.add(sk);
                          chip.classList.add("selected");
                          chip.textContent = "" + sk;
                        }
                        const skillWeights = (ev.analysis && ev.analysis.match_analysis && ev.analysis.match_analysis.score_breakdown && ev.analysis.match_analysis.score_breakdown.skill_weights) || {};
                        let totalBoost = 0;
                        window.selectedUserSkills.forEach((s) => {
                          const w = skillWeights[s] || (1 / (missing.length || 5));
                          totalBoost += (0.40 * 85.0 * w);
                        });
                        const addedCount = window.selectedUserSkills.size;
                        const boostedScore = Math.min(99, Math.round((window.baseAtsScore || score) + totalBoost));
                        scoreCircle.textContent = `${boostedScore}%`;
                        scoreSub.textContent = boostedScore >= 70 ? `Strong match profile (${addedCount} boosted)` : "Missing key keywords";
                      });
                    });
                  }
                  break;
                }
              } catch (e) {}
            }
          }
        })
        .catch((err) => {
          const msg = (err && err.message) || "";
          if (msg.toLowerCase().includes("resume") || msg.toLowerCase().includes("upload")) {
            scoreCircle.textContent = "—";
            scoreSub.textContent = "Upload or sync resume to score";
          } else {
            // Check chrome.storage.local for previously saved ATS analysis for this URL
            chrome.storage.local.get(["lastAtsAnalysis"], (st) => {
              const cached = st?.lastAtsAnalysis;
              const cachedClean = getCleanUrl(cached?.url);
              const curClean = getCleanUrl(details.url);
              if (cached && cachedClean && curClean && cachedClean === curClean && cached.fit_score) {
                scoreCircle.textContent = `${cached.fit_score}%`;
                scoreSub.textContent = "Offline Cached Score";
                if (atsVerdictBadge) {
                  atsVerdictBadge.textContent = "Offline Cache";
                  atsVerdictBadge.style.color = "#f59e0b";
                  atsVerdictBadge.style.background = "rgba(245, 158, 11, 0.15)";
                  atsVerdictBadge.style.borderColor = "rgba(245, 158, 11, 0.35)";
                }
              } else {
                scoreCircle.textContent = "";
                scoreSub.textContent = "Offline / Server non-responsive";
              }
            });
          }
        });
    });
  }

  function isRestrictedUrl(url) {
    if (!url) return true;
    const uLow = url.toLowerCase();
    return (
      url.startsWith("chrome://") ||
      url.startsWith("chrome-extension://") ||
      url.startsWith("edge://") ||
      url.startsWith("about:") ||
      url.startsWith("devtools://") ||
      url.startsWith("view-source:") ||
      url.startsWith("chrome-search://") ||
      uLow.includes("gemini.google.com") ||
      uLow.includes("chatgpt.com") ||
      uLow.includes("claude.ai") ||
      uLow.includes("mail.google.com") ||
      uLow.includes("youtube.com")
    );
  }

  function scanActiveTab(forceFresh = false) {
    getActiveTab((activeTab) => {
      if (!activeTab || !activeTab.id) {
        handleJobDetails(null);
        return;
      }
      const tabUrl = activeTab.url || "";
      if (tabUrl && isRestrictedUrl(tabUrl)) {
        handleJobDetails(null);
        return;
      }

      const cleanActive = getCleanUrl(tabUrl);
      const isNewTab = cleanActive && cleanActive !== getCleanUrl(lastScannedTabUrl);
      lastScannedTabUrl = tabUrl;

      if (isNewTab || forceFresh) {
        if (customJdTitle) customJdTitle.value = "";
        if (customJdCompany) customJdCompany.value = "";
        if (customJdText) customJdText.value = "";
      }

      chrome.storage.local.get(["customJdState"], (st) => {
        const cachedJd = st?.customJdState;
        const cleanCached = getCleanUrl(cachedJd?.url);
        const isSamePage = !forceFresh && cachedJd && cachedJd.text && cachedJd.text.length > 30 && cleanActive && cleanCached && cleanCached === cleanActive;

        if (isSamePage) {
          handleJobDetails({
            title: cachedJd.title || "Custom Role",
            company: cachedJd.company || "Target Company",
            description: cachedJd.text,
            pageSource: cachedJd.text,
            url: tabUrl
          });
          return;
        }

        chrome.tabs.sendMessage(activeTab.id, { action: "GET_JOB_DETAILS" }, (response) => {
          const err = chrome.runtime.lastError;
          if (!err && response && response.title) {
            handleJobDetails(response);
          } else {
            try {
              chrome.scripting.executeScript({
                target: { tabId: activeTab.id },
                files: ["content.js"]
              }, () => {
                const scriptErr = chrome.runtime.lastError;
                if (!scriptErr) {
                  setTimeout(() => {
                    chrome.tabs.sendMessage(activeTab.id, { action: "GET_JOB_DETAILS" }, (resp2) => {
                      const msgErr = chrome.runtime.lastError;
                      if (!msgErr && resp2 && resp2.title) {
                        handleJobDetails(resp2);
                      } else {
                        handleJobDetails(null, "reload");
                      }
                    });
                  }, 150);
                } else {
                  handleJobDetails(null, "reload");
                }
              });
            } catch (e) {
              handleJobDetails(null, "reload");
            }
          }
        });
      });
    });
  }

  // ----------------------------------------------------
  // Action Handlers
  // ----------------------------------------------------
  function toggleCustomJd(show) {
    if (!customJdBox) return;
    const isVisible = customJdBox.style.display === "block";
    const nextState = typeof show === "boolean" ? show : !isVisible;
    customJdBox.style.display = nextState ? "block" : "none";
    if (nextState) {
      if (currentJobInfo) {
        if (customJdTitle && (!customJdTitle.value || customJdTitle.value === "Detected Job Posting")) customJdTitle.value = currentJobInfo.title || "";
        if (customJdCompany && (!customJdCompany.value || customJdCompany.value === "Hiring Company")) customJdCompany.value = currentJobInfo.company || "";
        if (customJdText && (!customJdText.value || customJdText.value.length < 50)) customJdText.value = currentJobInfo.description || "";
      }
      customJdText?.focus();
    }
  }

  if (linkEditJd) {
    linkEditJd.addEventListener("click", (e) => {
      e.preventDefault();
      toggleCustomJd();
    });
  }

  if (btnToggleCustomJd) {
    btnToggleCustomJd.addEventListener("click", () => toggleCustomJd(true));
  }

  if (btnCloseCustomJd) {
    btnCloseCustomJd.addEventListener("click", () => toggleCustomJd(false));
  }

  if (btnSubmitCustomJd) {
    btnSubmitCustomJd.addEventListener("click", () => {
      const title = (customJdTitle?.value || "").trim() || (currentJobInfo?.title || "Target Role");
      const company = (customJdCompany?.value || "").trim() || (currentJobInfo?.company || "Hiring Company");
      const desc = (customJdText?.value || "").trim();

      if (!desc || desc.length < 20) {
        showToast("Please paste the job description text!");
        return;
      }

      const updatedDetails = {
        title,
        company,
        description: desc,
        pageSource: desc,
        url: currentJobInfo?.url || window.location.href
      };

      currentJobInfo = updatedDetails;
      if (activeRoleTitle) activeRoleTitle.textContent = title;
      if (activeCompanyName) activeCompanyName.textContent = company;
      if (jdMissingAlert) jdMissingAlert.style.display = "none";
      toggleCustomJd(false);

      chrome.storage.local.set({
        customJdState: {
          title,
          company,
          text: desc,
          url: updatedDetails.url
        }
      });

      showToast("Analyzing & re-scoring with pasted JD...");
      handleJobDetails(updatedDetails);
    });
  }

  // Single-Page Auto-Fill Trigger
  if (btnFill) {
    btnFill.addEventListener("click", () => {
      btnFill.textContent = "Filling Active Form...";
      getActiveTab((activeTab) => {
        if (!activeTab || !activeTab.id) {
          btnFill.textContent = "Fill Active Application";
          return;
        }
        const activeTabId = activeTab.id;
        const url = activeTab.url || "";
        if (url.startsWith("chrome://") || url.startsWith("chrome-extension://") || url.startsWith("about:")) {
          showToast("Open a job application page first!");
          btnFill.textContent = "Fill Active Application";
          return;
        }

        chrome.tabs.sendMessage(activeTabId, { action: "TRIGGER_AUTOFILL" }, (response) => {
          const err = chrome.runtime.lastError; // Access to suppress unchecked runtime error
          if (err) {
            // Content script was not loaded on this tab yet, dynamically inject it and trigger autofill
            try {
              chrome.scripting.executeScript({
                target: { tabId: activeTabId },
                files: ["content.js"]
              }, () => {
                const err2 = chrome.runtime.lastError;
                if (!err2) {
                  setTimeout(() => {
                    chrome.tabs.sendMessage(activeTabId, { action: "TRIGGER_AUTOFILL" }, () => {
                      const err3 = chrome.runtime.lastError;
                      setTimeout(() => { btnFill.textContent = "Fill Active Application"; }, 1400);
                    });
                  }, 200);
                } else {
                  showToast("Please reload the job page and retry.");
                  btnFill.textContent = "Fill Active Application";
                }
              });
            } catch (e) {
              showToast("Please reload the job page and retry.");
              btnFill.textContent = "Fill Active Application";
            }
          } else {
            setTimeout(() => { btnFill.textContent = "Fill Active Application"; }, 1400);
          }
        });
      });
    });
  }

  // ── Native File Upload Injection (DataTransfer PDF Drop) ─────────────
  if (btnAutoAttach) {
    btnAutoAttach.addEventListener("click", () => {
      if (!currentJobInfo) {
        showToast("Open a job page first!");
        return;
      }
      chrome.storage.local.get(["userToken", "resumeData", "candidateProfile"], (items) => {
        const token = items ? items.userToken || "guest" : "guest";
        const candidateProfile = (items && (items.resumeData || items.candidateProfile)) || null;
        const intensity = selTailoringIntensity ? selTailoringIntensity.value : "balanced";

        showToast("⏳ Compiling tailored PDF for auto-attachment...");
        btnAutoAttach.disabled = true;

        fetch(`${API_BASE_URL}/analyze_job`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "Authorization": `Bearer ${token}`
          },
          body: JSON.stringify({
            job_url: currentJobInfo.url,
            job_title: currentJobInfo.title,
            company: currentJobInfo.company,
            job_description: currentJobInfo.description,
            candidate_profile: candidateProfile,
            send_email: false,
            skip_tailoring: false,
            force_tailoring: true,
            tailoring_intensity: intensity,
            source_mode: "extension",
            user_selected_skills: Array.from(window.selectedUserSkills || [])
          })
        })
          .then(async (res) => {
            if (!res.ok) throw new Error(`Server error (${res.status})`);
            const reader = res.body.getReader();
            const decoder = new TextDecoder();
            let buf = "";
            let pdfUrl = null;
            while (true) {
              const { done, value } = await reader.read();
              if (done) break;
              buf += decoder.decode(value, { stream: true });
              const lines = buf.split("\n");
              buf = lines.pop();
              for (const line of lines) {
                try {
                  const ev = JSON.parse(line);
                  if (ev.type === "result" && ev.download_pdf_url) {
                    pdfUrl = ev.download_pdf_url.startsWith("http") ? ev.download_pdf_url : `${API_BASE_URL}${ev.download_pdf_url}`;
                  }
                } catch (e) {}
              }
            }

            if (!pdfUrl) throw new Error("Could not retrieve compiled PDF URL");

            // Fetch PDF binary and convert to Base64
            const pdfRes = await fetch(pdfUrl);
            const arrayBuffer = await pdfRes.arrayBuffer();
            let binary = "";
            const bytes = new Uint8Array(arrayBuffer);
            for (let i = 0; i < bytes.byteLength; i++) {
              binary += String.fromCharCode(bytes[i]);
            }
            const pdfBase64 = btoa(binary);

            const candName = (candidateProfile && candidateProfile.name) ? candidateProfile.name.replace(/\s+/g, "_") : "Candidate";
            const compName = (currentJobInfo.company || "Target_Company").replace(/\s+/g, "_");
            const fileName = `Resume_${candName}_${compName}.pdf`;

            // Send to active tab content.js
            chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
              const activeTab = tabs && tabs[0];
              if (activeTab && activeTab.id) {
                chrome.tabs.sendMessage(activeTab.id, {
                  action: "AUTO_ATTACH_RESUME",
                  pdfBase64,
                  fileName
                }, (resp) => {
                  const err = chrome.runtime.lastError;
                  if (err) {
                    showToast("Please reload the job application page to enable file auto-attach.");
                  }
                });
              }
            });
          })
          .catch((err) => showToast("Auto-attach failed: " + err.message))
          .finally(() => { btnAutoAttach.disabled = false; });
      });
    });
  }

  // 1-Click Tailor & Download PDF Logic
  function triggerTailorResume(triggerBtn) {
    if (!currentJobInfo) {
      showToast("Open a job page first!");
      return;
    }
    chrome.storage.local.get(["userToken"], (items) => {
      const token = items ? items.userToken || "guest" : "guest";
      showToast("⏳ Tailoring LaTeX resume & compiling PDF...");
      if (triggerBtn) triggerBtn.disabled = true;
      fetch(`${API_BASE_URL}/analyze_job`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Authorization": `Bearer ${token}`
        },
        body: JSON.stringify({
          job_url: currentJobInfo.url,
          job_title: currentJobInfo.title,
          company: currentJobInfo.company,
          job_description: currentJobInfo.description,
          send_email: false,
          skip_tailoring: false,
          force_tailoring: true,
          source_mode: "extension",
          user_selected_skills: Array.from(window.selectedUserSkills || [])
        })
      })
        .then(async (res) => {
          if (!res.ok) throw new Error(`Server error (${res.status})`);
          const reader = res.body.getReader();
          const decoder = new TextDecoder();
          let buf = "";
          let openedPdf = false;
          while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buf += decoder.decode(value, { stream: true });
            const lines = buf.split("\n");
            buf = lines.pop();
            for (const line of lines) {
              try {
                const ev = JSON.parse(line);
                if (ev.type === "log" && ev.message) {
                  if (!ev.message.includes("Comparing candidate profile")) showToast(ev.message);
                } else if (ev.type === "result") {
                  if (ev.download_pdf_url && !openedPdf) {
                    openedPdf = true;
                    const pdfUrl = ev.download_pdf_url.startsWith("http") ? ev.download_pdf_url : `${API_BASE_URL}${ev.download_pdf_url}`;
                    chrome.tabs.create({ url: pdfUrl });
                    showToast("Tailored PDF generated & opened!");
                  } else {
                    showToast(`Resume tailored! (Fit score: ${ev.fit_score || 85}%)`);
                  }
                }
              } catch (e) {}
            }
          }
        })
        .catch((err) => showToast("Tailoring failed: " + err.message))
        .finally(() => { if (triggerBtn) triggerBtn.disabled = false; });
    });
  }

  if (btnTailorPdf) {
    btnTailorPdf.addEventListener("click", () => triggerTailorResume(btnTailorPdf));
  }

  if (btnQuickTailor) {
    btnQuickTailor.addEventListener("click", () => triggerTailorResume(btnQuickTailor));
  }

  if (btnQuickOutreach) {
    btnQuickOutreach.addEventListener("click", () => {
      if (btnOutreach) {
        btnOutreach.click();
      }
    });
  }

  // 1-Click Email Tailored Package
  if (btnEmailTailor) {
    btnEmailTailor.addEventListener("click", () => {
      if (!currentJobInfo) {
        showToast("Open a job page first!");
        return;
      }
      chrome.storage.local.get(["userToken", "resumeData", "candidateProfile"], (items) => {
        const token = items ? items.userToken || "guest" : "guest";
        const candidateProfile = (items && (items.resumeData || items.candidateProfile)) || null;

        showToast("⏳ Tailoring resume & compiling PDF package...");
        btnEmailTailor.disabled = true;

        fetch(`${API_BASE_URL}/analyze_job`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "Authorization": `Bearer ${token}`
          },
          body: JSON.stringify({
            job_url: currentJobInfo.url,
            job_title: currentJobInfo.title,
            company: currentJobInfo.company,
            job_description: currentJobInfo.description,
            candidate_profile: candidateProfile,
            send_email: true,
            skip_tailoring: false,
            force_tailoring: true,
            source_mode: "extension",
            user_selected_skills: Array.from(window.selectedUserSkills || [])
          })
        })
          .then(async (res) => {
            if (!res.ok) throw new Error(`Server error (${res.status})`);
            const reader = res.body.getReader();
            const decoder = new TextDecoder();
            let buf = "";
            while (true) {
              const { done, value } = await reader.read();
              if (done) break;
              buf += decoder.decode(value, { stream: true });
              const lines = buf.split("\n");
              buf = lines.pop();
              for (const line of lines) {
                try {
                  const ev = JSON.parse(line);
                  if (ev.type === "result") {
                    showToast("Tailored package emailed seamlessly to your inbox!");
                  }
                } catch (e) {}
              }
            }
          })
          .catch((err) => showToast("Email dispatch failed: " + err.message))
          .finally(() => { btnEmailTailor.disabled = false; });
      });
    });
  }

  // Generate & Preview Cover Letter
  if (btnCoverLetter) {
    btnCoverLetter.addEventListener("click", () => {
      if (!currentJobInfo) return;
      chrome.storage.local.get(["userToken", "resumeData", "candidateProfile"], (items) => {
        const token = items ? items.userToken || "guest" : "guest";
        const candidateProfile = (items && (items.resumeData || items.candidateProfile)) || null;
        showToast("⏳ Generating Cover Letter...");
        fetch(`${API_BASE_URL}/generate_cover_letter_history`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "Authorization": `Bearer ${token}` },
          body: JSON.stringify({
            job_title: currentJobInfo.title || "Target Role",
            company: currentJobInfo.company || "Target Company",
            job_description: currentJobInfo.description || currentJobInfo.title || "",
            job_url: currentJobInfo.url || "",
            candidate_profile: candidateProfile
          })
        })
          .then((res) => res.json())
          .then((data) => {
            if (data.cover_letter) {
              activePreviewText = data.cover_letter;
              previewTitle.textContent = "Generated Cover Letter";
              previewContent.textContent = data.cover_letter;
              previewWrapper.style.display = "block";
              chrome.storage.local.set({
                lastPreviewState: {
                  text: data.cover_letter,
                  title: "Generated Cover Letter",
                  url: currentJobInfo.url || ""
                }
              });
              showToast("Cover letter generated! Preview below.");
            }
          })
          .catch((err) => showToast("Error: " + err.message));
      });
    });
  }

  // Generate Company & Culture Brief (Agent-Reach Integration)
  if (btnCompanyBrief) {
    btnCompanyBrief.addEventListener("click", () => {
      if (!currentJobInfo || !currentJobInfo.company) {
        showToast("Open a job page first!");
        return;
      }
      showToast("⏳ Fetching Agent-Reach community culture brief...");
      fetch(`${API_BASE_URL}/company_brief`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          company: currentJobInfo.company,
          role: currentJobInfo.title || "Software Engineer"
        })
      })
        .then((res) => res.json())
        .then((data) => {
          if (data.brief_markdown) {
            activePreviewText = data.brief_markdown;
            previewTitle.textContent = `${currentJobInfo.company} Culture Brief`;
            previewContent.textContent = data.brief_markdown;
            previewWrapper.style.display = "block";
            chrome.storage.local.set({
              lastPreviewState: {
                text: data.brief_markdown,
                title: `${currentJobInfo.company} Culture Brief`,
                url: currentJobInfo.url || ""
              }
            });
            showToast("Culture brief generated! Preview below.");
          } else {
            showToast("Brief generation failed.");
          }
        })
        .catch((err) => showToast("Error: " + err.message));
    });
  }

  // Generate & Preview Recruiter Outreach
  if (btnOutreach) {
    btnOutreach.addEventListener("click", () => {
      if (!currentJobInfo) return;
      chrome.storage.local.get(["userToken", "resumeData", "candidateProfile"], (items) => {
        const token = items ? items.userToken || "guest" : "guest";
        const candidateProfile = (items && (items.resumeData || items.candidateProfile)) || null;
        showToast("⏳ Generating Recruiter Outreach...");
        fetch(`${API_BASE_URL}/generate_outreach`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "Authorization": `Bearer ${token}` },
          body: JSON.stringify({
            job_title: currentJobInfo.title || "Target Role",
            company_name: currentJobInfo.company || "Target Company",
            job_description: currentJobInfo.description || currentJobInfo.title || "Target Role",
            job_url: currentJobInfo.url || "",
            candidate_profile: candidateProfile
          })
        })
          .then((res) => res.json())
          .then((data) => {
            const inmailMsg = data.message?.linkedin_message || data.message?.email_body || "Outreach generated!";
            const emailMsg = data.message?.email_body || data.message?.linkedin_message || "Outreach generated!";
            window._lastInmailMsg = inmailMsg;
            window._lastEmailMsg = emailMsg;
            window._recruiterProfileUrl = data.recruiter_url || currentJobInfo.url || "https://www.linkedin.com";

            activePreviewText = inmailMsg;
            if (outreachTextBox) outreachTextBox.textContent = inmailMsg;
            previewTitle.textContent = "Generated Outreach Message";
            previewContent.textContent = inmailMsg;
            previewWrapper.style.display = "block";
            chrome.storage.local.set({
              lastPreviewState: {
                text: inmailMsg,
                title: "Generated Outreach Message",
                url: currentJobInfo.url || ""
              }
            });
            showToast("Outreach generated! Available in 1-Click Drawer.");
          })
          .catch((err) => showToast("Error: " + err.message));
      });
    });
  }

  // Outreach Drawer Controls (InMail / Email switcher & Copy)
  if (btnOutreachInmail) {
    btnOutreachInmail.addEventListener("click", () => {
      btnOutreachInmail.style.background = "rgba(56, 189, 248, 0.15)";
      btnOutreachInmail.style.color = "#38bdf8";
      btnOutreachInmail.style.border = "1px solid rgba(56, 189, 248, 0.3)";
      if (btnOutreachEmail) {
        btnOutreachEmail.style.background = "transparent";
        btnOutreachEmail.style.color = "#94a3b8";
        btnOutreachEmail.style.border = "1px solid rgba(255,255,255,0.1)";
      }
      if (outreachTextBox) outreachTextBox.textContent = window._lastInmailMsg || "Click 'Generate & Preview Recruiter Outreach' to create a personalized InMail note.";
    });
  }

  if (btnOutreachEmail) {
    btnOutreachEmail.addEventListener("click", () => {
      btnOutreachEmail.style.background = "rgba(56, 189, 248, 0.15)";
      btnOutreachEmail.style.color = "#38bdf8";
      btnOutreachEmail.style.border = "1px solid rgba(56, 189, 248, 0.3)";
      if (btnOutreachInmail) {
        btnOutreachInmail.style.background = "transparent";
        btnOutreachInmail.style.color = "#94a3b8";
        btnOutreachInmail.style.border = "1px solid rgba(255,255,255,0.1)";
      }
      if (outreachTextBox) outreachTextBox.textContent = window._lastEmailMsg || "Click 'Generate & Preview Recruiter Outreach' to create a personalized cold email.";
    });
  }

  if (btnCopyOutreach) {
    btnCopyOutreach.addEventListener("click", () => {
      const textToCopy = outreachTextBox ? outreachTextBox.textContent : "";
      if (textToCopy && !textToCopy.startsWith("Click")) {
        navigator.clipboard.writeText(textToCopy);
        btnCopyOutreach.textContent = "Copied!";
        setTimeout(() => { btnCopyOutreach.textContent = "Copy Outreach"; }, 2000);
      } else {
        showToast("Generate outreach first!");
      }
    });
  }

  if (btnQuickInmail) {
    btnQuickInmail.addEventListener("click", () => {
      const targetUrl = window._recruiterProfileUrl || (currentJobInfo ? currentJobInfo.url : "https://www.linkedin.com");
      chrome.tabs.create({ url: targetUrl });
    });
  }

  if (btnCopyPreview) {
    btnCopyPreview.addEventListener("click", () => {
      if (previewContent && previewContent.textContent) {
        navigator.clipboard.writeText(previewContent.textContent);
        btnCopyPreview.textContent = "Copied!";
        setTimeout(() => { btnCopyPreview.textContent = "Copy to Clipboard"; }, 2000);
      }
    });
  }

  // ----------------------------------------------------
  // Save & Storage Handlers
  // ----------------------------------------------------
  if (btnSyncBackendNow) {
    btnSyncBackendNow.addEventListener("click", () => {
      chrome.storage.local.get(["userToken"], (items) => {
        const token = (items?.userToken || userTokenInput?.value || "").trim();
        fetchUserInfo(token, true);
      });
    });
  }

  if (btnSaveProfile) {
    btnSaveProfile.addEventListener("click", () => {
      let parsedResumeObj = {};
      try {
        parsedResumeObj = JSON.parse(profSummary.value);
      } catch (e) {
        parsedResumeObj = {};
      }

      const noticePeriod = (profNotice?.value || "").trim() || "Available immediately";
      const salaryExpectations = (profSalary?.value || "").trim() || "Competitive market rate";

      const resumeData = {
        ...parsedResumeObj,
        name: `${profFirstName.value} ${profLastName.value}`.trim() || parsedResumeObj.name || "",
        email: profEmail.value.trim() || parsedResumeObj.email || "",
        phone: profPhone.value.trim() || parsedResumeObj.phone || "",
        location: profLocation.value.trim() || parsedResumeObj.location || "",
        notice_period: noticePeriod,
        salary_expectations: salaryExpectations,
        links: [profLinkedin.value.trim(), profGithub.value.trim(), profPortfolio.value.trim()].filter(Boolean),
        skills: profSkills.value.split(",").map((s) => s.trim()).filter(Boolean),
        summary: parsedResumeObj.summary || profSummary.value.trim()
      };

      const eeoProfile = {
        workAuth: eeoWorkAuth.value,
        sponsorship: eeoSponsorship.value
      };

      chrome.storage.local.set({ resumeData, eeoProfile, noticePeriod, salaryExpectations }, () => {
        if (profSummary) profSummary.value = JSON.stringify(resumeData, null, 2);
        showToast("Saved locally! Syncing to cloud...");

        // Cloud sync to Supabase backend
        chrome.storage.local.get(["userToken"], (items) => {
          const token = (items?.userToken || userTokenInput?.value || "").trim();
          fetch(`${API_BASE_URL}/user/profile`, {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "Authorization": `Bearer ${token || "guest"}`
            },
            body: JSON.stringify({
              name: `${profFirstName.value} ${profLastName.value}`.trim(),
              email: profEmail.value.trim(),
              phone: profPhone.value.trim(),
              location: profLocation.value.trim(),
              portfolio: profPortfolio.value.trim(),
              linkedin: profLinkedin.value.trim(),
              github: profGithub.value.trim(),
              notice_period: noticePeriod,
              salary_expectations: salaryExpectations,
              work_auth: eeoWorkAuth.value,
              sponsorship: eeoSponsorship.value,
              skills: profSkills.value.split(",").map((s) => s.trim()).filter(Boolean),
              summary: profSummary.value.trim(),
              raw_resume_data: resumeData
            })
          })
            .then((res) => {
              if (res.ok) {
                showToast("Profile & Preferences Synced to Cloud!");
              } else {
                showToast("Profile Saved locally!");
              }
            })
            .catch(() => {
              showToast("Profile Saved locally!");
            });
        });
      });
    });
  }

  // AI Q&A Copilot Elements
  const customQaQuestion = document.getElementById("custom-qa-question");
  const btnGenerateQaAns = document.getElementById("btn-generate-qa-ans");
  const qaResultBox = document.getElementById("qa-result-box");
  const qaResultText = document.getElementById("qa-result-text");
  const btnCopyQaAns = document.getElementById("btn-copy-qa-ans");

  if (btnGenerateQaAns) {
    btnGenerateQaAns.addEventListener("click", () => {
      const qText = (customQaQuestion?.value || "").trim();
      if (!qText) {
        showToast("Please enter or paste a question first!");
        return;
      }
      btnGenerateQaAns.textContent = "⌛ Generating Tailored Answer...";
      btnGenerateQaAns.disabled = true;

      chrome.storage.local.get(["candidateProfile", "userToken"], async (items) => {
        const candidateProfile = items?.candidateProfile || {};
        const token = (items?.userToken || userTokenInput?.value || "").trim();
        const company = currentJobInfo?.company || "Hiring Company";
        const title = currentJobInfo?.title || "Target Position";
        const jobDescription = currentJobInfo?.description || "";

        try {
          const res = await fetch(`${API_BASE_URL}/answer_question`, {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "Authorization": `Bearer ${token || "guest"}`
            },
            body: JSON.stringify({
              question: qText,
              company_name: company,
              job_title: title,
              job_description: jobDescription,
              candidate_profile: candidateProfile
            })
          });

          if (res.ok) {
            const data = await res.json();
            if (data.answer) {
              if (qaResultText) qaResultText.textContent = data.answer;
              if (qaResultBox) qaResultBox.style.display = "block";
              showToast("Company-Tailored Answer Ready!");
            } else {
              showToast("Backend returned empty answer.");
            }
          } else {
            showToast("Backend failed to generate answer.");
          }
        } catch (e) {
          showToast("Error connecting to backend server.");
        } finally {
          btnGenerateQaAns.textContent = "Generate Tailored Answer";
          btnGenerateQaAns.disabled = false;
        }
      });
    });
  }

  if (btnCopyQaAns) {
    btnCopyQaAns.addEventListener("click", () => {
      const txt = (qaResultText?.textContent || "").trim();
      if (txt) {
        navigator.clipboard.writeText(txt).then(() => {
          showToast("Answer Copied to Clipboard!");
        });
      }
    });
  }

  if (btnSaveSettings) {
    btnSaveSettings.addEventListener("click", () => {
      const typedKey = (userTokenInput?.value || "").trim();
      const userToken = getAuthToken();
      const backendUrl = (backendUrlInput.value || DEFAULT_API_BASE_URL).trim().replace(/\/+$/, "");
      API_BASE_URL = backendUrl;
      const patch = { userToken, backendUrl };
      if (typedKey) { patch.authMode = "sync"; patch.authEmail = ""; currentAuthMode = "sync"; sessionTokenCache = ""; renderSignIn(""); }
      chrome.storage.local.set(patch, () => {
        checkHealth();
        fetchUserInfo(userToken, true);
      });
    });
  }

  if (btnRefreshTab) {
    btnRefreshTab.addEventListener("click", (e) => {
      e.preventDefault();
      showToast("Rescanning active tab...");
      chrome.storage.local.remove(["customJdState"], () => {
        scanActiveTab(true);
      });
    });
  }

  // ----------------------------------------------------
  // UK Visa Sponsor Register UI & Manual Sync Handler
  // ----------------------------------------------------
  const sponsorCacheCount = document.getElementById("sponsor-cache-count");
  const sponsorCacheDate = document.getElementById("sponsor-cache-date");
  const btnSyncSponsors = document.getElementById("btn-sync-sponsors");

  function refreshSponsorStatsUI() {
    chrome.runtime.sendMessage({ action: "GET_SPONSOR_STATS" }, (res) => {
      if (!chrome.runtime.lastError && res) {
        if (sponsorCacheCount) {
          sponsorCacheCount.textContent = res.total_sponsors
            ? `${res.total_sponsors.toLocaleString()} organisations indexed`
            : "0 sponsors cached";
        }
        if (sponsorCacheDate) {
          sponsorCacheDate.textContent = `Last updated: ${res.last_sync || "Never"}`;
        }
      }
    });
  }

  if (btnSyncSponsors) {
    btnSyncSponsors.addEventListener("click", () => {
      btnSyncSponsors.textContent = "⏳ Syncing...";
      btnSyncSponsors.disabled = true;
      showToast("⏳ Downloading latest Home Office register...");
      chrome.runtime.sendMessage({ action: "REFRESH_SPONSORS" }, (res) => {
        btnSyncSponsors.textContent = "Refresh";
        btnSyncSponsors.disabled = false;
        if (!chrome.runtime.lastError && res && res.status === "success") {
          showToast(`Updated! ${res.count?.toLocaleString()} UK sponsors ready.`);
          refreshSponsorStatsUI();
        } else {
          showToast("Sync completed (reused cached register).");
          refreshSponsorStatsUI();
        }
      });
    });
  }
  refreshSponsorStatsUI();

  // ----------------------------------------------------
  // Live Active Tab Listeners for Persistent Side Panel
  // ----------------------------------------------------
  if (chrome.tabs && chrome.tabs.onActivated) {
    chrome.tabs.onActivated.addListener(() => {
      scanActiveTab();
    });
  }
  if (chrome.tabs && chrome.tabs.onUpdated) {
    chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
      if (changeInfo.status === "complete" || (changeInfo.url && !isRestrictedUrl(changeInfo.url))) {
        scanActiveTab();
      }
    });
  }

  // ----------------------------------------------------
  // Zero-Reload Extension Sync: Update profile UI on live broadcast
  // ----------------------------------------------------
  if (chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener((msg) => {
      if (msg && msg.action === "PROFILE_UPDATED" && msg.resumeData) {
        populateProfileUI(msg.resumeData, true);
        showToast("Master profile live-updated from web dashboard!");
      }
    });
  }
});

