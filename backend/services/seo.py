"""Per-route SEO tags for the single-page app.

The built index.html carries one canonical URL (the home page), so Google read
/platform, /docs and /contact as duplicates of it. The server rewrites the
canonical, title and description for each known route, and marks unknown paths
noindex.
"""
import re
from html import escape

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


# Crawlable content per canonical path. It sits inside #root; createRoot() clears
# it when React mounts, so users never see it. Google reads it without running JS.
_NAV = (
    '<nav aria-label="Main"><a href="/">Home</a> <a href="/platform">Platform</a> '
    '<a href="/docs">Docs</a> <a href="/contact">Contact</a> <a href="/privacy.html">Privacy</a></nav>'
)
_BODY = {
    "/": (
        "JobFinder: career operations and ATS infrastructure",
        "<p>JobFinder finds jobs across many boards, scores how well your CV fits each posting, "
        "tailors your CV in LaTeX without inventing experience, and helps you prepare applications.</p>"
        "<h2>Job discovery</h2><p>Search several job boards and company career pages in one place.</p>"
        "<h2>ATS scoring</h2><p>Deterministic keyword and skills overlap between a job description and your master CV.</p>"
        "<h2>CV tailoring</h2><p>One-page, publication-grade PDF built with XeLaTeX from your verified experience only.</p>"
        "<h2>UK visa sponsor check</h2><p>Employers are checked against the official UK Register of Licensed Sponsors.</p>"
        "<h2>Private by design</h2><p>Your CV and generated files are stored per user with AES-256-GCM encryption.</p>"
        '<p><a href="/platform">Open the platform</a> or read the <a href="/docs">docs</a>.</p>',
    ),
    "/platform": (
        "JobFinder platform",
        "<p>The JobFinder workspace: find jobs, score ATS fit, tailor your CV with LaTeX and prepare applications.</p>"
        "<ul><li>Search jobs across boards</li><li>Score ATS fit against your CV</li>"
        "<li>Tailor your CV to each role</li><li>Check UK visa sponsorship</li><li>Track your applications</li></ul>"
        '<p>Learn more in the <a href="/docs">docs</a>. JavaScript is needed to use the workspace.</p>',
    ),
    "/docs": (
        "JobFinder docs",
        "<p>How JobFinder works: job discovery, ATS scoring, CV tailoring, visa sponsor checks and the desktop app.</p>"
        "<h2>Discover jobs</h2><p>Search by role and location, then filter by platform and sponsorship.</p>"
        "<h2>Score and tailor</h2><p>Paste a job description, get an ATS score, then generate a tailored one-page CV.</p>"
        "<h2>Desktop app</h2><p>Mac and Windows apps run the same workspace on your own machine.</p>"
        '<p>Need help? <a href="/contact">Contact us</a>.</p>',
    ),
    "/contact": (
        "Contact JobFinder",
        "<p>Get support or send feedback to the JobFinder team.</p>"
        '<p>Open the <a href="/contact">contact page</a> form, or browse the <a href="/docs">docs</a> first.</p>',
    ),
}


def _static_block(canonical: str) -> str:
    body = _BODY.get(canonical)
    if not body:
        return ""
    h1, rest = body
    return f'<main data-prerender="1"><h1>{escape(h1)}</h1>{rest}{_NAV}</main>'


def _meta(html: str, attr: str, name: str, value: str) -> str:
    pat = rf'(<meta {attr}="{re.escape(name)}"\s+content=")[^"]*(")'
    return re.sub(pat, lambda m: m.group(1) + escape(value, quote=True) + m.group(2), html, count=1)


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
    html = _meta(html, "property", "og:url", f"{SITE}{canonical}")
    html = _meta(html, "property", "twitter:url", f"{SITE}{canonical}")
    if title:
        html = re.sub(r"<title>.*?</title>", lambda m: f"<title>{escape(title)}</title>", html, count=1, flags=re.S)
        for attr, name in (("name", "title"), ("property", "og:title"), ("property", "twitter:title")):
            html = _meta(html, attr, name, title)
    if desc:
        for attr, name in (("name", "description"), ("property", "og:description"), ("property", "twitter:description")):
            html = _meta(html, attr, name, desc)
    block = _static_block(canonical)
    if block:
        html = html.replace('<div id="root"></div>', f'<div id="root">{block}</div>', 1)
    return html
