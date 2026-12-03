"""Per-route SEO tags for the single-page app.

The built index.html carries one canonical URL (the home page), so Google read
/platform, /docs and /contact as duplicates of it. The server rewrites the
canonical, title and description for each known route, and marks unknown paths
noindex.
"""
import re

SITE = "https://www.job-finder.space"

# path -> (canonical path, title, description)
ROUTES = {
    "": ("/", None, None),
    "platform": (
        "/platform",
        "JobFinder Platform | Tailor your CV, score ATS fit, apply",
        "Open the JobFinder workspace: find jobs, score ATS fit, tailor your CV with LaTeX and prepare applications.",
    ),
    "docs": (
        "/docs",
        "JobFinder Docs | Guide to tailoring, scoring and applying",
        "How JobFinder works: job discovery, ATS scoring, CV tailoring, visa sponsor checks and the desktop app.",
    ),
    "guide": ("/docs", None, None),
    "contact": (
        "/contact",
        "Contact JobFinder | Support and feedback",
        "Get support or send feedback to the JobFinder team.",
    ),
    "support": ("/contact", None, None),
}


def _first(path: str) -> str:
    return path.strip("/").split("/", 1)[0].lower()


def apply_seo(html: str, rest_of_path: str) -> str:
    key = _first(rest_of_path)
    route = ROUTES.get(key)
    if route is None or (key and "/" in rest_of_path.strip("/")):
        # Unknown path or a sub-path of a known one: keep it out of the index.
        return html.replace("</head>", '  <meta name="robots" content="noindex, follow" />\n</head>', 1)
    canonical, title, desc = route
    html = re.sub(
        r'<link rel="canonical" href="[^"]*"\s*/?>',
        f'<link rel="canonical" href="{SITE}{canonical}" />',
        html,
        count=1,
    )
    if title:
        html = re.sub(r"<title>.*?</title>", f"<title>{title}</title>", html, count=1, flags=re.S)
        html = re.sub(r'(<meta name="title" content=")[^"]*(")', rf"\g<1>{title}\2", html, count=1)
    if desc:
        html = re.sub(r'(<meta name="description"\s+content=")[^"]*(")', rf"\g<1>{desc}\2", html, count=1)
    return html
