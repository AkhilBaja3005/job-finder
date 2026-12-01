# Pasted-link scrape check (2026-12-01)

Ran `services.scraper.scrape_job_description` (what `job_link.add_job_from_url` calls) on live public postings. No block was bypassed. Postings found through each site's public listing API or a web search.

| Platform | Posting | Result |
|---|---|---|
| Greenhouse | monzo/jobs/8143930 | OK: title, company, 5.5k chars; pay `£42,500-£55,000` parsed |
| Greenhouse | monzo/jobs/7343996 | OK. First run read "€1,200 a year" (a learning budget) as pay: **fixed** (perk words are now ignored) |
| Lever | palantir/6ed76ce8… | OK, 4.7k chars, no pay stated |
| Lever | palantir/ac978161… | OK, 4.6k chars |
| LinkedIn (guest API) | 4489005117 | OK but only 645 chars (short posting) |
| LinkedIn | 4476590411 | OK, 3.3k chars, `£60,000` |
| LinkedIn | 4494608299 | OK, 2.3k chars, `£50,000-£65,000` |
| Workday | nasdaq … R0027328 | OK, 5.0k chars (company name empty) |
| Workday | kla … 2638274 | **Broke**: the Workday JSON endpoint answered 429, the fallback read the page shell (title "Careers", 171 chars) and would have been added as a job |
| Workday | autodesk … 26WD100611-1 | Same as KLA |

## Fixes
- Workday 429: the scraper waits 3 s and retries once. If the endpoint still refuses, `job_link` now reports `rate_limited` (retryable) instead of adding a junk "Careers" row.
- Pay parser ignores perk money (budgets, bonuses, equity, funding).
- Every failure now carries `reason` (`invalid_link`, `timeout`, `unreachable`, `blocked`, `rate_limited`, `no_description`) and `retry`; the Search page shows a tag per link and a "Retry failed" button.

## Known gaps
- Workday company name is empty when the JSON endpoint is not used. The Workday listing endpoint also returned 429 from this IP, so only 1 of 3 Workday postings was fully verified; re-test from another network.
- Indeed is blocked by Cloudflare and was not tried.
