from services.seo import apply_seo

HTML = (
    '<html><head><title>Home</title><meta name="title" content="Home" />'
    '<meta name="description"\n    content="home desc" />'
    '<link rel="canonical" href="https://www.job-finder.space/" /></head></html>'
)


def test_home_keeps_root_canonical():
    out = apply_seo(HTML, "")
    assert 'href="https://www.job-finder.space/"' in out and "noindex" not in out


def test_platform_docs_contact_get_own_canonical():
    for path, want in [("platform", "/platform"), ("docs", "/docs"), ("contact", "/contact"), ("guide", "/docs"), ("support", "/contact")]:
        out = apply_seo(HTML, path)
        assert f'href="https://www.job-finder.space{want}"' in out
        assert out.count('rel="canonical"') == 1


def test_titles_differ_and_unknown_is_noindex():
    assert "<title>Home</title>" not in apply_seo(HTML, "platform")
    assert 'content="noindex, follow"' in apply_seo(HTML, "nope")
    assert 'content="noindex, follow"' in apply_seo(HTML, "docs/x")


PAGE = HTML.replace(
    "</head>",
    '<meta property="og:url" content="x" /><meta property="og:title" content="Home" />'
    '<meta property="og:description"\n content="d" /><meta property="twitter:title" content="Home" />'
    '<meta property="twitter:description" content="d" /><meta property="twitter:url" content="x" />'
    '</head><body><div id="root"></div></body>',
)


def test_routes_prerender_content_in_root():
    for path in ["", "platform", "docs", "contact", "guide", "support"]:
        out = apply_seo(PAGE, path)
        assert '<div id="root"><main data-prerender="1"><h1>' in out
        assert 'href="/docs"' in out


def test_og_twitter_per_route():
    out = apply_seo(PAGE, "docs")
    assert 'property="og:url" content="https://www.job-finder.space/docs"' in out
    assert 'property="og:title" content="JobFinder Docs' in out
    assert 'property="twitter:title" content="JobFinder Docs' in out
    assert 'property="og:description"\n content="How JobFinder works' in out
    assert 'property="twitter:description" content="How JobFinder works' in out


def test_unknown_path_has_no_prerender():
    assert "data-prerender" not in apply_seo(PAGE, "nope")
