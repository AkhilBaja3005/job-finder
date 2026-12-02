# Cloudflare in front of www.job-finder.space (notes for the account owner)

Nothing here has been applied. The account, DNS and plan belong to the owner; these are the settings to enter.

## 1. Put the site behind Cloudflare
- DNS: proxy (orange cloud) the `www` record that points at the Hugging Face Space (or the Oracle VM described in `deploy/`).
- SSL/TLS mode: **Full (strict)**. Always Use HTTPS: on. Minimum TLS 1.2.

## 2. Cache rules (static files off the app)
Rules are evaluated top to bottom; create them in Caching > Cache Rules.

| Order | If the request matches | Then |
|---|---|---|
| 1 | Path starts with `/assets/` (Vite hashed files) | Eligible for cache, Edge TTL 1 year, Browser TTL 1 year |
| 2 | Path is `/`, `/index.html`, `/status.html`, or ends with `.html` | Eligible for cache, Edge TTL 5 minutes, Browser TTL 0 (so a new release shows quickly) |
| 3 | Path is `/privacy.html`, `/robots.txt`, `/sitemap.xml`, `/favicon.*`, `/manifest.json` | Eligible for cache, Edge TTL 1 hour |
| 4 | Path starts with any of `/healthz`, `/health`, `/metrics`, `/analyze_job`, `/queue/`, `/user/`, `/applications`, `/compile_`, `/scrape_job` | **Bypass cache** |
| 5 | Method is not GET or HEAD | Bypass cache (default) |

Never cache a response that carries an `Authorization` header. Do not enable "Cache Everything" on `/*`.
`/metrics` should not be public at all: add a WAF rule `http.request.uri.path eq "/metrics" and not ip.src in {your office/VM IPs}` with action Block.

## 3. Bot and rate rules (Security > WAF)
- Turn on **Bot Fight Mode** (free plan) or Super Bot Fight Mode (Pro). Allow verified bots (search engines); the Chrome extension and the desktop app send normal browser/`Job-Finder-App` user agents and must keep working: test after enabling.
- Rate limiting rule 1: path starts with `/analyze_job`, `/generate_`, `/queue/`, `/scrape_job`, `/compile_`: 30 requests per minute per IP, action **Block for 60 seconds** with a 429 response (a Managed Challenge would break the extension and the desktop app, which are not browsers). The app already returns 429 with `Retry-After` and the extension, website and desktop app retry with backoff.
- Rate limiting rule 2: path equals `/contact` or starts with `/auth/`: 10 per minute per IP.
- Security level: Medium. Under Attack mode only during an incident.
- Block requests whose body is larger than 10 MB on API paths (Transform/WAF custom rule on `http.request.body.size`, plan permitting); the app also caps request sizes.

## 4. Origin protection
- Allow only Cloudflare to reach the origin if the host supports it (VM: firewall to Cloudflare IP ranges; a Space cannot, so keep the per-IP limit in the app: it reads the client IP from `CF-Connecting-IP`/`X-Forwarded-For`).
- Enable "Always Online" for the static pages so `/privacy.html` stays reachable while the Space sleeps (the Chrome Web Store checks that link).

## 5. Checks after any change
```
curl -sI https://www.job-finder.space/assets/<a hashed file>   # cf-cache-status: HIT on the second call
curl -sI https://www.job-finder.space/healthz                   # cf-cache-status: DYNAMIC or BYPASS
curl -s  https://www.job-finder.space/privacy.html | head -1
```
The scheduled workflow `.github/workflows/uptime.yml` hits `/healthz` and `/privacy.html` every 30 minutes and opens an issue when either fails.
