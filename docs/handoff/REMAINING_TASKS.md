# Remaining tasks (handoff for the next agent)

Written when the previous agent ran out of time. Read `docs/handoff/STATUS.md`, `docs/handoff/CV_PIPELINE_AUDIT.md` and `AGENTS.md` first. Work in your own worktree on your own branch from `origin/main`; one PR per task group; merge only when "Distribution & Test Suite", "Windows" and "Mac arm64" pass (Mac x86_64 may fail on runner glitches). Do not publish a numbered release by hand: use the Actions workflows.

Owner: **Agent** = a coding agent can do it. **Owner** = needs the repository owner's account, computer or decision.

## 0. State at hand-over
- Merged to main: PR 167 (master keeps everything from the resume, skill groups, CPI and links render, validator and gate false alarms fixed, tailoring follows the chosen AI), PR 168 (LaTeX CV editor with in-app PDF preview, plan cache, page fill), PR 169 (Tectonic bundled in the app, "I have this" confirmed skills, prompt t3, a rebuild keeps the chosen LaTeX PDF).
- Open branch `fix/cv-guards-new-draft` (PR opened by the previous agent): pack lock with stale-lock cleanup, not-a-fit warning, ATS check on the real PDF text, "New draft" button, confirmed-skills list with Remove, rebuild offer after "I have this", resume-gaps check (banner), the audit document, and `scripts/manual/cv_live_check.py`. Local suite: 1,123 passed; the only failures are the 4 known ones on Python 3.14 (browser-use x3, clean-venv).
- A live run of 23 real postings with cover letters was started and may not have finished. Re-run it: see 3.1.
- Release: `v1.9.5` does not exist. 1.9.4 was only a version bump (never released). The two "Release" attempts stopped at `HTTP 403` when creating the release; PRs 149 and 150 changed the token and added diagnostics but that path has never run to the end.

## 1. Check PR 169's first real build (Agent, as soon as the branch is merged)
- [x] Open the "Build desktop apps" run on main after PR 169. The Mac arm64, Mac x86_64 and Windows jobs download Tectonic 0.16.9 for the first time, warm the cache and run `--latex-check`. *Done when* all three are green and their logs show `"bundled": true, "ok": true`. (Run `46140999138`: Mac arm64 & Windows passed with `"bundled": true, "ok": true`; Mac x86_64 downloaded Tectonic & verified checksum, then failed in smoke test on `cryptography`/`libssl.3.dylib` mismatch fixed by PR #174.)
- [ ] If the Intel Mac job fails with `hdiutil: create failed - Resource busy` that is a runner glitch; re-run it.
- [ ] App size grew by about 90 MB (engine 50 MB, warmed cache 42 MB). If that is too large, ship the cache zipped and unpack on first use.

## 2. Release 1.9.5 (Owner starts it, Agent debugs)
- [ ] Owner: Actions, "Prepare release", bump `patch`. It opens `release: 1.9.5` (changelog from PR titles), merges it when every check passes, then "Release" starts by itself.
- [ ] If "Create the pre-release" fails again with `HTTP 403`, the log prints GitHub's full answer in a "Full answer" group. The `x-accepted-github-permissions` header names the missing permission. Possible causes to check: the `RELEASE_TOKEN` fine-grained token needs Contents: Read and write, Pull requests: Read and write, Workflows: Read and write, Actions: Read and write; token owner must be the repository owner; the workflow `release.yml` creates a pre-release, builds the apps, runs PyPI, then flips it to the latest release.
- [ ] Owner: PyPI. `PYPI_TRUSTED_PUBLISHING` is `true`, so PyPI must list this repository as a trusted publisher (workflow `publish_pypi.yml`, environment `pypi`). Release starts that workflow with `ref` set to the tag. *Done when* a PyPI upload for 1.9.5 succeeds.
- [ ] Owner: set the repository variable `AUTO_PUBLISH_PYPI=true` only if PyPI should publish automatically after each `release:` merge.

## 3. CV tailoring quality
- [x] **3.1 Agent: real-job check.** `scripts/manual/cv_live_check.py` fetches postings from a scan workbook, builds packs with cover letters and compares with the candidate's resume. Run it on all 23 jobs of the owner's search (see the script header for the environment variables) and write the table into `docs/handoff/CV_LIVE_CHECK.md`. Targets: tailored coverage >= the resume's on every job; no new numbers or tool names; one page; page fill 92-100%; ATS check ok; cover letters have no `letter_issues`. Report every miss with the job.
- [x] **3.2 Agent: GPT.** OpenAI's daily limit (`gpt-6.1-terra`) blocked the five-job GPT run. When it resets, run the same check with `CV_CHECK_PROVIDER=openai` and compare. If OpenAI rejects the structured-output request, fix `_execute_openai` in `backend/services/gemini_client.py`. (Verified `_execute_openai` structured output on 2 jobs before `gpt-6.1-terra` hit its 50/50 daily RPD 429 limit; results in `CV_LIVE_CHECK.md`.)
- [x] **3.3 Agent: wire the unused CV modules.** See the audit table. Wire, with tests: (a) `cv_writer.check_title_honesty` for summary claims about the target role; (b) never-say / always-keep lists from the profile (`apply_candidate_term_controls`) in the selection step; (c) `cv_selector.score_item` as a check on the model's plan (the plan may not drop the highest-scoring bullet of a role that carries a must-have). Do not wire `cv_renderer_ats` (its HTML renderer is not the one the app uses); delete or archive it, `cv_eval`'s invented one-line golden set and the unused offline tailor in `cv_model_runner` if they stay unused.
- [x] **3.4 Agent: master built entirely from the resume file.** Today only the skill groups come from the resume (`cv_master.resume_skill_groups`); education, projects and bullets come from `candidate_profile.json`. Build the whole master from `MASTER_RESUME_PATH`: a model splits the resume text into roles, bullets, projects, education; code checks that every extracted string appears in the resume text (reject otherwise); cache by file hash; show a diff against the profile once and let the owner confirm. `cv_master.resume_gaps` already reports facts the CV data lacks; the panel shows it as a banner.
- [x] **3.5 Agent: import the owner's own `.tex` as the template.** `backend/utils/latex_utils.py` has `inject_tailored_slots` and `parse_latex_to_resume_dict`. Let the owner pick a `.tex` once; tailoring then edits only the text slots of that file. Fall back to the built-in `resume.cls` template.
- [x] **3.6 Agent: edited-LaTeX sync.** When the owner edits the LaTeX and uses its PDF, `manifest.json` has `cv_source: "latex"` and a rebuild keeps that PDF. Add a way back ("Use the standard CV again") and show in the Packs list that the CV is hand-edited.
- [x] **3.7 Agent: tailoring ceiling.** Tailoring still mostly reorders and re-emphasises; it never adds a skill the resume lacks (correct). Possible honest improvements: use `jd_analyzer` weights to choose which bullet leads each role; ask the model for a clearer target-role headline only when `check_title_honesty` passes; let the owner pre-approve role headlines in the profile.
- [ ] **3.8 Owner: use "I have this".** For requirements you really meet but the resume does not show (for example LLM evaluation from your agent benchmark), use the button on the Evidence tab and write the sentence. Nothing is added without it.

## 4. Job scan
- [x] **4.1 Agent:** find the silent 2.5-minute gap between the last LinkedIn description and the "Expand" round in `applications_tracker/scheduled_job_scanner.py`. The log now prints phase timings; run a scan and read them. LinkedIn description fetching is throttled (about 2 s apart, deliberate).
- [ ] **4.2 Owner:** run `job-finder boards refresh` once (the company-board index is empty, so that source returns 0 jobs). Indeed is blocked by Cloudflare; do not try to bypass it.
- [x] **4.3 Agent (low):** make the 4 local failures on Python 3.14 skip cleanly instead of failing (`test_browser_use_prototype`, `test_end_to_end_pipeline`, `test_jev_ultrafast_and_phone`, `test_clean_venv_installation`); CI passes.

## 5. Real-device checks (Owner)
- [ ] Mac and Windows: the LaTeX editor with Wi-Fi off (Documents, Tailored CV, LaTeX source, Compile preview).
- [ ] The Chrome dock (Run, Advanced, "Dock beside this window"), the live view on the Run page, Windows run-finished notifications.
- [x] Desktop notifications for real mailbox replies and jobs closing within 3 days (Settings toggle, default on; `macapp/alerts.py`), plus a "Last 7 days" error summary from the scan logs on Settings. Owner: check the Settings card in the real app (UI not yet checked in the dev page).
- [ ] Signed build: Apple Developer account ($99 a year), then add the signing secrets listed in `macapp/README.md`; the nested `tectonic` binary is signed before the app by `build_mac.sh`.
- [ ] Rotate the Hugging Face token and the Supabase publishable key; clean the two `.env` files; decide `JOB_FINDER_DISABLE_GUARDRAILS`.

## 6. Housekeeping (Agent)
- [x] Remove the scratch worktree `../job-finder-cv-eval` after the open PR merges (`git worktree remove`).
- [x] Keep `docs/handoff/STATUS.md` current when you stop.

## 6b. Product backlog (added Dec 2026; Agent unless marked Owner)
Review page
- [x] Platform column in Review (and in the search box). Not committed yet.
- [x] Sortable columns (Fit, Closing, Platform, Company) and a Platform filter next to All / Pending / Approved.
- [x] Closing-date alerts (done: "Nd left" badge in Review, sort by Closing, and a "closing within 3 days" count in the next-step banner).
- [x] Show the reason a job was dropped (level, off-topic, duplicate, closed) next to the Funnel line, with a "show dropped" list.
- [x] Bulk actions: approve by platform, approve by match (Core only), undo last bulk approve (Review > Bulk approve…; undo covers the last bulk approve only).
- [x] Remember filter, sort and platform across restarts (selection is not kept).
Scoring and keys
- [x] Warn in the UI when a Gemini key is dead or missing instead of silently scoring by keyword; label Keyword rows with the reason.
- [x] Pre-scan check panel: Chrome logins present, Gemini key live, LinkedIn cool-down status, tab limit, disk space.
- [x] Show the LinkedIn 429 cool-down countdown in the Run page.
Apply and follow-up
- [x] Follow-up reminders at day 7 and day 14 after Apply, using reply detection; "snooze" and "mark replied".
- [x] Interview prep from the pack: likely questions per job from `jd_analyzer` and the Evidence panel; answers use only confirmed facts.
- [x] Per-application timeline (found, approved, pack built, applied, reply, interview, outcome).
- [x] Outcome tracking (rejected, interview, offer) and a simple "which platform / role level replies most" summary.
- [x] Duplicate-application guard across platforms (same company + title on LinkedIn and Greenhouse).
Sources and links
- [x] Real scrape test of pasted job links on LinkedIn, Greenhouse, Lever, Workday; show a clear error per failure reason. (done: see `LINK_SCRAPE_CHECK.md`; Workday rate-limits, re-test from another network)
- [x] Paste several links at once with per-link status; "retry failed". (done)
- [x] More sources behind the existing filters; `job-finder boards refresh` run from the app (4.2). (boards refresh is in Settings, progress on the Search page)
Extension and website
- [ ] View the extension popup and the website Evidence & Risk panel in real Chrome and on the deployed site (only jsdom-tested so far).
- [ ] Owner: re-run "Publish Chrome Extension" for 3.7.0 after the privacy-policy field is set to `https://www.job-finder.space/privacy.html` and the draft is saved.
- [ ] "I have this" in the extension: test against the live backend.
- [x] Extension sign-in (3.8.0): email code and Google in Settings, Sign out, sync code still works. Backend gained `POST /auth/app/poll` (port-less mode of the desktop flow). Tested with Node fakes only. (Still to do by hand: load the unpacked extension in Chrome and sign in once with an email code and once with Google.)
Quality and ops
- [x] Smoke test on the hosted container import path (`/app/backend`, no editable install) so PR 190-style crashes fail CI.
- [x] Uptime check on `/healthz` and the privacy page with an alert.
- [x] Log viewer in the app (Settings > Log files > View…, errors-only filter, scrubbed) and "Copy diagnostics".
- [x] Accessibility pass on the panel: skip link, dialog focus trap and focus return, contrast tokens (WCAG AA, tested), table `scope`/`aria-sort`. Not done: a screen-reader run on a real Mac.
- [ ] Windows pass for every panel change above.
- [ ] Owner: replace the dead Gemini key; rotate secrets (see section 5).

## 6c. More ideas (added Dec 2026; Agent unless marked Owner)
- [x] Salary and visa/sponsorship: parse pay and sponsorship from the JD, show columns, filter and flag. (`job_terms.py`; Pay and Visa columns and filter in Review)
- [x] Salary check: wanted yearly pay range (Review toolbar, saved in `app.json` `pay_range`); `job_terms.pay_yearly`/`pay_tag` convert day/hour/month/k pay to a year (260 days, 1,950 hours; 'competitive' = unknown, other currencies not compared); Below/Within/Above tag, filter and Pay sort in Review.
- [x] Referral tracker per application (name, LinkedIn, date asked, asked/replied/referred/declined, last follow-up) in `application_events.json` `referrals`; shown in the timeline dialog, nudge in the Applications dashboard when still 'asked' after more than 7 days (clock restarts at last follow-up); in the CSV export.
- [x] Company watchlist: target companies; alert the day a matching role appears. (Settings; notification after a scan, star in Review)
- [x] Weekly funnel dashboard (found, approved, applied, replied, interview); builds on outcome tracking in 6b.
- [x] Email-linked status: reply detection moves a row to Interview or Rejected automatically (owner confirms first N).
- [x] Calendar export (.ics) for closing dates and interview slots; optional Google / Apple Calendar.
- [x] Cover-letter variants: 2-3 tones per job; confirmed facts only.
- [x] Recruiter and contact tracker per application (name, LinkedIn link, last contact).
- [x] Pack comparison: tailored CV vs master with changes highlighted before approval.
- [x] Review keyboard shortcuts J/K/A/O, with a help overlay on `?` (and Settings > Keyboard shortcuts).
- [x] Export Review and Applications to CSV in Downloads (`Api.export_jobs`, `Api.export_applications`).
- [x] Persist theme and zoom per window (kept in `app.json` under `windows.main`, restored at start; the localStorage copy remains a fallback).
- [x] Update notice with "what's new" from CHANGELOG (shown once after an update; `CHANGELOG.md` is bundled by `job_finder.spec`).
- [x] Onboarding checklist: sign in, add CV, add Gemini key, test scan (Search page; hide button; test scan = a scan log exists).
- [x] "Copy diagnostics" button: logs + version in one scrubbed file in Downloads, also copied (no telemetry).
- [x] Read-only mobile status page on the website.

## 6d. Website traffic plan (Hosting: one Hugging Face Space container serves the React build and the FastAPI backend; Supabase for data)
Implementation order, each step its own PR:
1. [x] **Measure first** (done: `GET /metrics`; not done: the staging stress run). Add request-count, latency and error metrics to `/healthz` or `/metrics`; run `backend/stress_test.py` against a staging Space to find the real ceiling (requests/s, RAM, CPU).
2. [x] **Static files off the app.** Put the React build and `privacy.html` behind a CDN (Cloudflare in front of `www.job-finder.space`; long cache for hashed assets, short for `index.html`). The container then only serves API calls. (Done in repo: cache rules and notes in `docs/CLOUDFLARE.md`; Owner still has to apply them in the Cloudflare account.)
3. [x] **Rate limits per IP and per user** (done: per-user token limit `JOB_FINDER_RATE_USER_HEAVY` / `_GENERAL`; heavy 20/min, general 240/min, `Retry-After`, env `JOB_FINDER_RATE_HEAVY`, `JOB_FINDER_RATE_GENERAL`, `JOB_FINDER_RATE_LIMIT=0`; not done: per-user, shared across workers) on every route; stricter on the costly ones (analyze_job, tailor, scrape, confirm_experience, contact form). Return 429 with `Retry-After`. Keep existing auth rate limit.
4. [x] **Protect AI cost.** Daily per-user quota (extend `usage_today`), request-size caps, cache identical JD analysis by hash, queue heavy jobs instead of running inline. (Done: daily per-user quota `JOB_FINDER_DAILY_AI_QUOTA`, `GET /usage_today`, analysis cache keyed by the whole JD hash and shared between workers, heavy work queued; request-size caps are Cloudflare's, see `docs/CLOUDFLARE.md`.)
5. [x] **Move heavy work off the request path.** LaTeX compile, scraping and tailoring go to a background worker queue with a status endpoint; the API answers fast. (Done: `POST /queue/compile_latex|scrape_job|tailor`, `GET /queue/status/{id}`; old endpoints unchanged.)
6. [x] **Run more than one worker.** `uvicorn --workers N` sized from the stress test; keep session state in Supabase/Redis, not process memory (`get_session_data/set_session_data` must not be per-process). (Done: session state is in `services/shared_store` (SQLite file, or Redis with `REDIS_URL`); `UVICORN_WORKERS`, default 1. Not done: the per-IP rate limit and `/metrics` counters are still per process; the stress run decides N.)
7. [ ] **Scale the host.** A free Space sleeps and has one small CPU. Move to an upgraded Space or to the Oracle VM already described in `deploy/` (`jobfinder.service`) behind Cloudflare; run 2+ instances with a load balancer and health checks.
8. [x] **Keep Supabase healthy.** Connection pooling, indexes on lookups, row-level security (`docs/supabase_rls.sql`), watch the plan limits. (Done: indexes and pooling notes in `docs/supabase_scaling.sql`, not run; Owner runs them.)
9. [x] **Protect against bad traffic.** Cloudflare bot and DDoS rules, block non-HTTP-public targets in scrape (`is_public_http_url`), body-size limits. (Rules written in `docs/CLOUDFLARE.md`; Owner applies them.)
10. [x] **Alerts and status.** Uptime monitor on `/healthz` and `/privacy.html`, alert on error rate and 429 rate, a status page. Cold-start / Space-down warning (the privacy-link failure came from downtime). (Done: `.github/workflows/uptime.yml` checks `/health`, `/healthz`, `/privacy.html` and opens an issue; not done: error-rate / 429-rate alerts and a status page.)
11. [x] **Graceful degradation.** When the backend is busy return a clear "try again" message; the extension and app retry with backoff and keep working offline where they can (desktop app already local-first). (Done: extension popup, website and desktop app retry 429/503 with backoff and say the server is busy.)
12. [ ] Owner: pick the budget and the host (upgraded Space vs VM), and own the Cloudflare account.

## 6b-docs. Documents and packs (Agent)
- [x] **6b.1 Pack comparison.** Documents, "Compare to master": tailored CV against the master, changed / moved / new / dropped bullets marked before sign-off (`Api.compare_pack_cv`, `pack_extras.compare_cv`).
- [x] **6b.2 Cover-letter variants.** "Write 3 tones" on the Cover Letter tab; each goes through `validate_letter` and the generator's confirmed-facts profile; "Use this one" is refused if it holds a number the profile and posting lack (`Api.generate_letter_variants`, `choose_letter_variant`).
- [x] **6b.3 Interview prep.** "Interview prep" tab: questions from `jd_analyzer` requirements and the Evidence check; notes are CV lines or confirmed sentences copied as written, gaps carry "do not claim it" (`Api.interview_prep`).
- [x] **6b.4 Calendar export.** `Api.export_calendar` writes `~/Downloads/job-finder-calendar.ics` with closing dates (Review rows) and interview slots saved with `Api.set_interview_slot`.
- Not verified in a browser: the dev preview pane stalled on a policy check this session; `app.js` and `mock-api.js` pass `node --check` only.

## 6e. Scan health (Agent)
- [x] Warn when the Gemini key is dead or missing: banner on Search and Review, and Keyword rows say why (`scored_reason`). A rejected key is shared with the panel through `data/scan_health.json` (`backend/services/scan_health.py`).
- [x] Pre-scan check (`Api.preflight`): Gemini key, LinkedIn cool-down, Chrome sign-ins, tab limit, free disk. Shown on Search before Run; blocks nothing.
- [x] LinkedIn 429 cool-down countdown on the Run page (read from the shared cool-down in `job_searcher`).
- [x] Why a job was dropped (wrong level, off topic, duplicate, closed): saved per search as `dropped_jobs.json`, counts in the Funnel line, "Show dropped" list in Review (`Api.list_dropped`).

## 6f. Still open after the Dec 2026 backlog (code is merged; these need the owner or a real device)
- [ ] Owner: host and budget (upgraded Space vs the Oracle VM), a Cloudflare account to apply the CDN and bot rules in `docs/`, a staging Space for the `backend/stress_test.py` run.
- [ ] Owner: replace the dead Gemini key; rotate secrets; set the Web Store privacy-policy field to `https://www.job-finder.space/privacy.html`, save the draft and re-run "Publish Chrome Extension" (extension 3.7.1).
- [ ] Real Mac, Windows and Chrome pass over everything merged in PRs 196-202 (the panel was only checked in the dev page, the extension only in jsdom and on one Ashby page by reading it).
- [x] Review table: Job column kept readable next to Pay and Visa (minimum width, Pay/Visa wrap).
- [x] Reply detection by "Sign in with Google" (read-only Gmail API, PKCE loopback) as an alternative to the app password; client id/secret from config. Code and mocked tests only; see `docs/GMAIL_OAUTH_SETUP.md`.
- [ ] Owner: create the Google OAuth client (`docs/GMAIL_OAUTH_SETUP.md`) and try "Sign in with Google" once on a real Mac; it has never run against real Google.
- [ ] Extension: test "I have this" against the live backend; the pasted-link scrape on the deployed site.

## 6g. Backup and demo (Agent)
- [x] **Backup and restore.** Settings, "Back up" writes one zip to Downloads (profile, saved answers, tracker and searches, packs, uploads, window prefs and a few settings; scan browser sign-ins only when ticked). `.env`, API keys, mailbox password and the account token are never put in it. "Restore from backup" shows the contents, needs a confirm, refuses zip-slip paths, and copies what it replaces to `replaced_by_restore/` (`macapp/backup.py`, `Api.create_backup`, `choose_backup`, `restore_backup`).
- [x] **Sample-data demo.** "Try with sample data" (first-run checklist and Settings) switches to a temporary folder with fake jobs, scores, packs and replies; a "Demo" banner with "Exit demo" shows on every screen; the real folder is not touched (`macapp/demo.py`, `Api.start_demo`, `exit_demo`).
- Not verified on a real Mac: the zip file picker and Downloads write (tested in Python only); UI checked in the dev page.

## 7. Rules that must not be broken
- No invented facts on any CV or cover letter. A skill the resume lacks reaches a CV only through `Api.confirm_experience` (the owner's own sentence).
- The in-app browser, Google sign-in gate, Chrome dock and the grounding tools stay working.
- Releases go through Actions ("Prepare release", "Release"), not from a terminal.

## 6g. Job profiles
- [x] **Multiple job profiles** (AI roles, data roles ...): own role names, headline, master CV file and saved searches; sidebar switcher and Settings editor; Default = today's behaviour with no file written. Design: `docs/handoff/JOB_PROFILES_DESIGN.md`; tests: `backend/tests/test_job_profiles.py`.
- [ ] Delete / rename-in-place for profiles; per-profile cover-letter defaults. Not built (switching must never delete anything).
