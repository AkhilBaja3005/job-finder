# Job profiles (design note)

Goal: one setup for AI roles, another for data roles. Each has target role names, an optional preferred headline,
its own master CV file and its own saved searches. Switching never deletes anything.

## What already exists
- `/user/archetypes` (`backend/routes/resume_routes.py`) is the cloud, per-login-token store of master CV variants
  (LaTeX + JSON per archetype, `archetypes_manifest.json`). It is not used by the desktop app, which works from files in
  the workspace folder, so it is not reused. We copy its shape only: a manifest with an `active` entry.
- Searches (`backend/services/searches.py`) are folders with `search.json`. We tag each with a `profile` key.
- The master CV is `MASTER_RESUME_PATH` in the workspace `.env`; roles are `search_preferences.target_roles` in
  `candidate_profile.json`.

## Model
`<workspace>/data/profiles.json`: `{"active": "default", "profiles": [{id, name, roles[], headline, resume_path}]}`.
New module `backend/services/profiles.py` owns it.

- **File absent = one virtual "Default" profile, active.** Nothing is written until the user creates a second profile
  or switches. Existing users therefore see exactly today's behaviour (tested: no file written, no search filtered, no
  `.env` change).
- **Switch** = snapshot the outgoing profile's live values (`.env` MASTER_RESUME_PATH, `target_roles`) into its entry,
  then apply the incoming profile's non-empty values. Nothing is removed: a profile with an empty `resume_path` or no
  roles leaves the current value alone. Default's own values are captured the first time you switch away from it, so
  switching back restores them.
- **Headline** is the owner's own typed text. It is added to `candidate_profile.json` `approved_headlines` (the existing
  honesty list `cv_tailor` already trusts) and the outgoing profile's headline is removed from that list. It never
  touches CV facts; skills still reach a CV only through `Api.confirm_experience`.
- **Searches**: `search.json` gets `"profile": <id>` when created under a non-default profile (done in
  `searches.get_or_create`, so CLI scans are tagged too). Untagged searches and the original `main` workbook belong to
  Default. `Api.list_searches` shows only the active profile's. Files are never moved or deleted.
- **Packs and tracker stay shared**. A new tracker column `Profile` records which profile created the job (blank =
  Default, so old workbooks need no change; `_ensure_columns` appends the empty column).
- **No profile delete** in this PR (keeps "never deletes" simple).

## Api (macapp/scan_panel.py, new methods only)
`list_profiles`, `save_profile(form)` (create or update by id), `switch_profile(id)`. Mock mirrors them.

## UI
Sidebar: a small profile `<select>` under the nav, shown only when more than one profile exists. Settings: "Job profiles" row with
an add/edit form (name, roles, headline, resume file picker via the existing resume dialog path text).
