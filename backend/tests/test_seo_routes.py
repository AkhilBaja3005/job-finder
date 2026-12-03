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
