"""Privacy Mode: one keystroke hides monetary amounts for screen-sharing.

These checks are structural — they hold the FOUC script, the CSS blur rules,
the sidebar control, and the ⇧⌘P shortcut in place without needing a browser.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = (ROOT / "templates" / "index.html").read_text()
CSS = (ROOT / "static" / "css" / "style.css").read_text()
CORE = (ROOT / "static" / "js" / "core.js").read_text()
CHAT = (ROOT / "static" / "js" / "chat.js").read_text()
MAIN = (ROOT / "static" / "js" / "main.js").read_text()
DASHBOARD = (ROOT / "static" / "js" / "dashboard.js").read_text()


def test_privacy_is_applied_before_first_paint():
    # Same FOUC pattern as the theme: localStorage → data-privacy on <html>
    # before the stylesheet paints, so a reload never flashes euros.
    assert 'localStorage.getItem("privacyMode")' in INDEX
    assert 'setAttribute("data-privacy", "true")' in INDEX
    # The head script sits above the stylesheet link.
    head = INDEX.split("</head>", 1)[0]
    assert head.index("privacyMode") < head.index('href="/static/css/style.css"')


def test_privacy_css_blurs_money_without_hover_unblur():
    assert 'html[data-privacy="true"] .money' in CSS
    assert 'html[data-privacy="true"] .amount' in CSS
    assert "filter: blur(8px)" in CSS
    assert "user-select: none" in CSS
    # Accidental leaks during screen-sharing: never clear the blur on hover.
    privacy_block = CSS[CSS.index("/* ── Privacy Mode"):CSS.index("/* ── Modal")]
    assert ":hover" not in privacy_block


def test_sidebar_has_a_privacy_toggle_beside_theme():
    assert 'id="privacy-quick-toggle"' in INDEX
    assert 'onclick="togglePrivacy()"' in INDEX
    assert "Privacy mode" in INDEX
    # Hint sits on the control the way the mockup shows ⇧⌘P.
    assert "⇧⌘P" in INDEX
    # Theme toggle comes first; privacy follows it in the footer.
    theme_at = INDEX.index('id="theme-quick-toggle"')
    privacy_at = INDEX.index('id="privacy-quick-toggle"')
    quit_at = INDEX.index("quitApp()")
    assert theme_at < privacy_at < quit_at


def test_privacy_toggle_is_wired_like_theme():
    assert "function togglePrivacy()" in CORE
    assert "function setPrivacy(" in CORE
    assert "function isPrivacyOn()" in CORE
    assert "function initPrivacy()" in CORE
    assert "initPrivacy()" in MAIN
    assert 'localStorage.setItem(PRIVACY_KEY' in CORE
    assert 'setAttribute("data-privacy", "true")' in CORE
    assert 'removeAttribute("data-privacy")' in CORE
    # Active control state so the user always knows amounts are hidden.
    assert "privacy-active" in CORE
    assert "Privacy on" in CORE


def test_shift_mod_p_toggles_privacy_and_does_not_collide():
    # Existing shortcuts refuse Shift; Privacy is the one Shift+Mod exception.
    assert re.search(
        r"e\.shiftKey.*e\.key\.toLowerCase\(\) === \"p\".*togglePrivacy\(\)",
        CHAT,
        re.DOTALL,
    )
    # The no-shift gate that protects ⌘L / ⌘1–9 still follows that check.
    shift_p = CHAT.index('e.key.toLowerCase() === "p"')
    no_shift_gate = CHAT.index("if (!mod || e.altKey || e.shiftKey) return;")
    assert shift_p < no_shift_gate


def test_canvas_euro_labels_respect_privacy():
    # Dashboard paints euros onto the canvas; CSS cannot reach them.
    assert "isPrivacyOn()" in DASHBOARD
    assert "privacyMoney" in CORE
    assert "privacyMoney" in (ROOT / "static" / "js" / "reports.js").read_text()


def test_summary_cards_mark_monetary_values_as_money():
    # Percentages and counts share .value — only euro figures get .money.
    assert 'class="value income money"' in DASHBOARD or 'class="value income money">' in DASHBOARD
    assert "Savings Rate" in DASHBOARD
    # The savings-rate card must NOT carry the money class (it is a %).
    savings = re.search(
        r'Savings Rate</div><div class="value[^"]*"',
        DASHBOARD,
    )
    assert savings, "savings rate card missing"
    assert "money" not in savings.group(0)


def test_reports_net_column_and_trends_forecast_are_marked():
    # Found in live verification: Net cells lacked .amount/.money, and the
    # forecast summary wrote euros into bare <strong>s.
    reports = (ROOT / "static" / "js" / "reports.js").read_text()
    trends = (ROOT / "static" / "js" / "trends.js").read_text()
    assert 'class="money"' in reports
    assert reports.count("fmt(net)") >= 1
    # Both the per-month Net cell and the Total Net cell carry .money.
    assert reports.count('class="money"') >= 2
    assert 'class="money"' in trends
    assert "trends-forecast-summary" in trends
    assert re.search(r'<strong class="money">\$\{fmt\(forecastTotal\)\}', trends)
    assert re.search(r'<strong class="money">\$\{fmt\(forecastTotal / 12\)\}', trends)
