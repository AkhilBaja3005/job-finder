-- Supabase indexes and connection notes for the traffic plan (docs/handoff/REMAINING_TASKS.md section 6d, step 8).
-- NOT RUN. Read it, then run it yourself in the Supabase SQL editor (Dashboard > SQL Editor), one block at a time.
-- Every statement is idempotent (IF NOT EXISTS) and uses CONCURRENTLY where the table is live, so run each CREATE INDEX
-- on its own (CONCURRENTLY cannot sit inside a transaction block / multi-statement run).

-- ── Lookups the server makes on every request ───────────────────────────────────────────────────
-- Session / sync-code lookup by token.
create index concurrently if not exists sessions_token_idx on public.sessions (token);
-- A user's resume row.
create index concurrently if not exists user_resumes_user_id_idx on public.user_resumes (user_id);
-- Applications list: newest first per user (GET /applications orders by created_at desc).
create index concurrently if not exists applications_user_created_idx on public.applications (user_id, created_at desc);
-- Duplicate-application check and sync upsert by (user, job url).
create index concurrently if not exists applications_user_url_idx on public.applications (user_id, job_url);
-- Login by e-mail.
create index concurrently if not exists users_email_idx on public.users (lower(email));

-- ── Check an index is used (run, read the plan, nothing is changed) ─────────────────────────────
-- explain analyze select * from public.applications where user_id = '<a real id>' order by created_at desc limit 200;

-- ── Housekeeping (decide the retention first; these DELETE rows) ────────────────────────────────
-- delete from public.sessions where created_at < now() - interval '90 days';   -- adjust to the real column name

-- ── Connection pooling (settings, not SQL) ──────────────────────────────────────────────────────
-- The app talks to Supabase over the REST API (PostgREST), which already pools connections on Supabase's side, so there
-- is no per-worker Postgres connection to size. If a direct Postgres client is ever added:
--   * use the Supavisor pooler string (Dashboard > Project Settings > Database > Connection pooling), transaction mode, port 6543;
--   * keep each worker's pool small: pool_size = (pooler limit for the plan) / (UVICORN_WORKERS x instances) with headroom of 20%;
--   * disable prepared statements in transaction mode.
-- Watch: Dashboard > Reports > Database (CPU, connections, disk) and the plan's monthly active users / egress limits.
