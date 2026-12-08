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


def test_bulk_approve_by_platform_and_core_with_undo():
    for token in ("bulk-approve", "bulk-undo", "bulkCandidates", "lastBulk", "Core matches only", "revoke_jobs"):
        assert token in APP_JS
    assert "data-act=\"bulk-undo\"" in APP_JS


def test_window_prefs_whats_new_onboarding_and_logs_use_existing_api_only():
    for call in ("save_window_prefs", "whats_new", "dismiss_whats_new", "dismiss_onboarding", "collapse_onboarding", "read_logs", "save_diagnostics"):
        assert f'call("{call}"' in APP_JS
    assert "fetch(" not in APP_JS and "XMLHttpRequest" not in APP_JS


def test_accessibility_basics():
    assert 'scope="col"' in APP_JS and "aria-sort" in APP_JS
    assert 'class="skip-link"' in INDEX and 'class="skip-link"' in DEV_INDEX
    assert "trapTab" in APP_JS and 'e.key !== "?"' in APP_JS and "showShortcuts" in APP_JS
    assert ".sr-only" in CSS


def test_text_contrast_tokens_meet_wcag_aa():
    def lum(h):
        h = h.lstrip("#"); c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [x / 12.92 if x <= 0.03928 else ((x + .055) / 1.055) ** 2.4 for x in c]
        return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]

    def ratio(a, b):
        hi, lo = sorted([lum(a), lum(b)], reverse=True)
        return (hi + .05) / (lo + .05)

    import re
    light = dict(re.findall(r"--(text-3|accent|fill|bg|sidebar): (#[0-9a-f]{6})", CSS.split(":root[data-theme=\"dark\"]")[0].split("@media (prefers-color-scheme: dark)")[0]))
    assert ratio(light["text-3"], light["fill"]) >= 4.5 and ratio(light["text-3"], light["bg"]) >= 4.5
    assert ratio("#ffffff", light["accent"]) >= 4.5


def test_review_job_column_keeps_a_readable_width():
    # Pay and Visa used to squeeze the Job column to a few letters; it now has a minimum width and they wrap.
    assert "min-width: 180px" in CSS and "td.pay" in CSS and "td.visa" in CSS
    assert 'class="num pay"' in APP_JS and 'class="visa"' in APP_JS


def test_bulk_approve_dialog_is_spaced():
    assert 'class="bulk-form"' in APP_JS and ".bulk-form" in CSS and ".bulk-count" in CSS


def test_next_banner_shows_closing_soon():
    assert "c.closing_soon" in APP_JS and "closing within 3 days" in APP_JS


def test_preflight_panel_can_be_hidden_and_activity_header_wraps():
    assert 'data-act="toggle-preflight"' in APP_JS and "jf.preflightHidden" in APP_JS
    assert ".act-card .card-head { flex-wrap: wrap" in CSS


def test_grounding_audit_handles_questions_that_are_plain_strings():
    # The agent reports screening questions as plain strings (no answers); they used to render as empty ": " bullets.
    assert 'typeof q === "string"' in APP_JS and "esc(q.question) + \":</b> \"" not in APP_JS


def test_preflight_chrome_row_has_sign_in_buttons():
    assert 'data-act="open-scan-browser"' in APP_JS and 'call("open_scan_browser"' in APP_JS


def test_use_this_one_button_does_not_use_the_data_key_attribute():
    # The click handler sends any element with data-key to the API-key editor first, which swallowed "Use this one".
    assert 'data-act="letter-pick"' in APP_JS
    seg = APP_JS.split('data-act="letter-pick"', 1)[1][:200]
    assert "data-variant" in seg and "data-key" not in seg
    assert "d.variant" in APP_JS.split('case "letter-pick"', 1)[1][:200]


def test_cover_letter_tones_are_laid_out_as_spaced_cards():
    assert 'class="tone-card"' in APP_JS and ".tone-card" in CSS and ".tone-head" in CSS and ".tone-text" in CSS


def test_compare_and_prep_tabs_are_laid_out_as_cards():
    for cls in ('class="cmp"', 'class="cmp-row', 'class="prep"', 'class="prep-q'):
        assert cls in APP_JS
    for sel in (".cmp-row", ".cmp-tag", ".slot-form", ".prep-q", ".prep-tag"):
        assert sel in CSS


def test_watchlist_badge_and_button_are_spaced():
    assert "#c-watch" in CSS and "gap: 10px" in CSS.split("#c-watch", 1)[1][:120]


def test_grounding_audit_card_is_collapsible():
    for token in ("toggle-audit", "clear-audit", "toggle-audit-job", "jf.auditHidden", "openAudit", "data-audit-job"):
        assert token in APP_JS
    fn = APP_JS.split("function groundingAuditHtml(rows) {")[1].split("function renderApply()")[0]
    assert "aria-expanded" in fn and "isOpen ?" in fn
    # questions only render for expanded jobs
    assert fn.index("const body = isOpen") < fn.index("audit-qs")
    assert "data-key" not in fn
    assert ".audit-toggle" in CSS


def test_first_run_checklist_reuses_preflight_and_sign_in_buttons():
    assert "function onboardingSteps" in APP_JS and "S.health.preflight" in APP_JS
    assert 'id: "chrome"' in APP_JS and 'data-act="open-scan-browser" data-site=' in APP_JS
    assert 'case "onb-toggle"' in APP_JS and "onboarding_collapsed" in (PANEL.parent / "scan_panel.py").read_text()
    assert "data-key" not in APP_JS[APP_JS.index("function onboardingHtml"):APP_JS.index("/* Log viewer")]


def test_update_banner_is_dismissed_per_version_and_check_fails_silently():
    assert 'localStorage.setItem("jf.updateDismissed"' in APP_JS and "updateDismissedFor(u.latest)" in APP_JS
    assert 'data-act="dismiss-update"' in APP_JS and 'data-url="' in APP_JS
    assert 'call("check_update").then((x) => { if (x && x.ok)' in APP_JS


def test_no_reply_card_uses_data_act_not_data_key():
    block = APP_JS[APP_JS.index("No reply yet (follow-up reminders)"):APP_JS.index("Referral asks")]
    assert "data-key" not in block
    for act in ("nudge-copy", "nudge-mail", "nudge-snooze", "nudge-dismiss"):
        assert f'case "{act}"' in APP_JS
    assert "navigator.clipboard" in block and "mailto" in block
