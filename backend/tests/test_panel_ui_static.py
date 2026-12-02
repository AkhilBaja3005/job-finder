"""Static checks on the panel UI source (zoom, theme, sidebar, cap, layout). No browser needed."""
from __future__ import annotations

from pathlib import Path

PANEL = Path(__file__).resolve().parents[2] / "macapp" / "panel"
APP_JS = (PANEL / "app.js").read_text(encoding="utf-8")
CSS = (PANEL / "styles.css").read_text(encoding="utf-8")
INDEX = (PANEL / "index.html").read_text(encoding="utf-8")
DEV_INDEX = (PANEL / "dev" / "index.html").read_text(encoding="utf-8")


def test_zoom_shortcuts_and_persistence():
    assert "ZOOM_STEPS" in APP_JS and "jf.zoom" in APP_JS
    for key in ('"="', '"-"', '"0"', "NumpadAdd", "NumpadSubtract"):
        assert key in APP_JS
    assert "ctrlKey" in APP_JS and "metaKey" in APP_JS and "altKey" in APP_JS
    assert "--app-h" in APP_JS


def test_full_height_layouts_follow_zoom():
    # 100vh layouts must use the zoom-compensated height variable.
    for line in CSS.splitlines():
        if "100vh" in line:
            assert "var(--app-h, 100vh)" in line, line


def test_theme_choice_system_light_dark():
    for token in ('data-theme-set', "jf.theme", "System", "Light", "Dark"):
        assert token in APP_JS
    assert ':root[data-theme="dark"]' in CSS and ':root:not([data-theme="light"])' in CSS


def test_sidebar_toggle_resize_and_rail():
    assert 'id="side-toggle"' in INDEX and 'id="side-resizer"' in INDEX
    assert 'id="side-toggle"' in DEV_INDEX and 'id="side-resizer"' in DEV_INDEX
    assert "jf.sidebarW" in APP_JS and "jf.sidebarHidden" in APP_JS
    assert ".app.side-hidden" in CSS and "grid-template-columns: 56px" in CSS


def test_daily_cap_defaults_to_no_limit():
    assert "no limit" in APP_JS
    assert 'placeholder="None"' in APP_JS


def test_info_dialogs_have_single_close_button():
    assert "infoOnly" in APP_JS
    assert "Grounding audit" in APP_JS


def test_pack_header_has_primary_action_menu_and_links():
    for token in ("dh-more", "dh-menu", "doc-links", "signoff-pack", "redo-pack", "revoke-pack"):
        assert token in APP_JS
    assert "Hide / show" not in APP_JS


def test_table_pages_share_the_full_content_width():
    assert ".stack.wide" in CSS
    assert APP_JS.count('class="stack wide"') + APP_JS.count('class="stack wide fill-page"') >= 6


def test_search_and_apply_panes_run_to_the_bottom():
    assert APP_JS.count('class="stack wide fill-page"') == 2 and APP_JS.count('class="cols fill"') == 2
    assert ".stack.fill-page > .cols.fill" in CSS and ":has(> .stack.fill-page)" in CSS


def test_apply_and_docs_panes_are_even():
    assert "min-height: 52px" in CSS
    assert ".docs-layout" in CSS and "align-items: stretch" in CSS
    assert ".dialog .seg" in CSS


def test_pack_rows_are_clickable_through_the_delegated_handler():
    # The rows are divs (they hold a checkbox), so the click handler must match them explicitly.
    assert '[data-doc-sel]' in APP_JS.split('document.addEventListener("click", async')[1][:200]


def test_latex_preview_recompiles_while_you_type_without_losing_the_cursor():
    assert 'e.target.id === "cv-tex"' in APP_JS and "scheduleLatexPreview" in APP_JS
    assert "setTimeout(async () =>" in APP_JS and "}, 1500)" in APP_JS            # waits for a pause in typing
    assert 'id="latex-out"' in APP_JS and "latexSeq" in APP_JS                    # only the output area is redrawn; stale results dropped

def test_review_has_platform_sort_filter_and_shortcuts():
    assert "<th>Platform</th>" in APP_JS or 'sortTh("platform"' in APP_JS
    assert "data-rev-sort" in APP_JS and 'id="rev-platform"' in APP_JS
    assert "jf.review" in APP_JS and "export_jobs" in APP_JS
    assert 'k === "j"' in APP_JS and "daysToClose" in APP_JS
