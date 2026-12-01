"""
`job-finder add URL [URL ...]`: add jobs to a search from pasted posting links.

    job-finder add https://company.com/careers/ml-intern
    job-finder add URL1 URL2 --search ai-intern       into a named search
    job-finder add URL --approve                      skip Review: put it straight in the approved queue
    job-finder add --file links.txt                   one link per line

Each link is checked, read, scored against your profile and saved to the search's scanned_jobs.xlsx as New.
Nothing is applied. Review them in the app (or `job-finder approve`) as usual.
"""

import argparse
import asyncio
import sys

from job_finder import ui


def run(args: argparse.Namespace):
    from backend.services import job_link
    from backend.services.excel_tracker import ExcelTracker, approved_path

    text = " ".join(args.urls or [])
    if getattr(args, "file", None):
        try:
            text += "\n" + open(args.file, encoding="utf-8").read()
        except OSError as e:
            ui.error(f"Could not read {args.file}: {e}")
            sys.exit(2)
    links = job_link.split_links(text)
    if not links:
        ui.error("Give at least one job link, or --file links.txt.")
        sys.exit(2)

    try:
        from job_finder_mcp.tools.profile_tools import load_profile_data
    except ImportError:
        from backend.job_finder_mcp.tools.profile_tools import load_profile_data
    candidate = (load_profile_data() or {}).get("candidate", {})
    if not candidate:
        ui.error("No profile found. Run `job-finder setup` first so the jobs can be scored.")
        sys.exit(2)

    tracker = ExcelTracker()

    async def _all():
        return [await job_link.add_job_from_url(u, tracker, candidate) for u in links]

    results = asyncio.run(_all())
    added = [r for r in results if r["status"] == "added"]
    for r in results:
        if r["status"] == "added":
            ui.success(f"Added #{r.get('id')}: {r.get('title') or 'job'} @ {r.get('company') or '?'}  (fit {r.get('fit')}%)")
        elif r["status"] == "duplicate":
            ui.info(f"Already in this search: {r['url']}")
        else:
            ui.error(f"{r['url']}: {r.get('error')}")

    if added and getattr(args, "approve", False):
        from backend.services.approval import approve_jobs
        res = approve_jobs(tracker, ExcelTracker(approved_path(tracker.path)), ids=[int(r["id"]) for r in added if r.get("id")])
        ui.success(f"Approved {len(res['approved'])} job(s). Next: job-finder prepare")
    elif added:
        ui.info("They are in Review as New. Approve them in the app, or `job-finder approve --ids ...`.")
    if not added and not any(r["status"] == "duplicate" for r in results):
        sys.exit(1)
