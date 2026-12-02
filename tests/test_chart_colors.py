import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = ROOT / "static" / "css" / "style.css"
DASHBOARD = ROOT / "static" / "js" / "dashboard.js"
REPORT = ROOT / "static" / "js" / "reports.js"

SERIES = {
    "Income": "--bar-income",
    "Expenses": "--bar-expense",
}


def _brace_block(css, start):
    open_at = css.find("{", start)
    depth = 0
    for index in range(open_at, len(css)):
        if css[index] == "{":
            depth += 1
        elif css[index] == "}":
            depth -= 1
            if depth == 0:
                return css[open_at + 1:index]
    raise AssertionError("unclosed CSS block")


def _custom_properties(block):
    return {
        name: value.strip()
        for name, value in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", block)
    }


def theme_variables():
    css = CSS.read_text()
    light = _custom_properties(_brace_block(css, css.find(":root {")))
    dark = _custom_properties(_brace_block(css, css.find(':root[data-theme="dark"] {')))
    return light, dark


def series_token(source, label):
    match = re.search(
        rf'label:\s*"{label}"[^}}]*backgroundColor:\s*cssVar\("(--[^"]+)"\)',
        source,
    )
    assert match, f"{label} bar does not read a shared fill via cssVar"
    return match.group(1)


def dashboard_category_fills(source):
    found = re.findall(r'const fill = cssVar\("(--[^"]+)"\);', source)
    assert found, "dashboard category bars do not read a shared fill"
    return found


def report_category_fills(source):
    found = re.findall(
        r'class="cat-bar-fill[^"]*"[^>]*background:\$\{cssVar\("(--[^"]+)"\)\}',
        source,
    )
    assert found, "report category bars do not read a shared fill"
    return found


def test_report_and_dashboard_chart_bars_resolve_the_same_fills():
    light, dark = theme_variables()
    dashboard = DASHBOARD.read_text()
    report = REPORT.read_text()
    for label, token in SERIES.items():
        assert series_token(dashboard, label) == token
        assert series_token(report, label) == token
        assert light[token] == light[series_token(report, label)]
        assert dark[token] == dark[series_token(report, label)]


def test_report_and_dashboard_category_bars_resolve_the_category_fill():
    light, dark = theme_variables()
    assert dashboard_category_fills(DASHBOARD.read_text()) == ["--bar-category"]
    assert report_category_fills(REPORT.read_text()) == ["--bar-category", "--bar-category"]
    for theme in (light, dark):
        assert theme["--bar-category"]


def test_report_prior_year_expense_line_uses_the_expense_fill():
    match = re.search(
        r'borderColor:\s*rgbaVar\("(--[^"]+)"\s*,\s*([0-9.]+)\)',
        REPORT.read_text(),
    )
    assert match, "prior-year expense line does not read a shared fill"
    assert match.group(1) == "--bar-expense"
    assert float(match.group(2)) < 1


def test_dark_bar_fills_differ_from_the_text_colours():
    _, dark = theme_variables()
    assert dark["--bar-income"] != dark["--accent"]
    assert dark["--bar-expense"] != dark["--red"]
    assert dark["--bar-category"] != dark["--accent"]
