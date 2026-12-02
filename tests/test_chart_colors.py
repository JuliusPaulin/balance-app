"""Report bars and Dashboard bars read one set of fills.

The fills are the ``--bar-*`` custom properties in ``static/css/style.css``.
Both themes define them. Dark mode is where they split from the text
colours. ``--accent`` is mint there, and ``--bar-income`` stays the solid
green the Dashboard already draws.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = ROOT / "static" / "css" / "style.css"
DASHBOARD = ROOT / "static" / "js" / "dashboard.js"
REPORT = ROOT / "static" / "js" / "reports.js"

# A series name on a chart, and the custom property both pages paint it with.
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
    """The custom property a chart series names as its bar fill."""
    match = re.search(
        rf'label:\s*"{label}"[^}}]*backgroundColor:\s*cssVar\("(--[^"]+)"\)',
        source,
    )
    assert match, f"{label} bar does not read a shared fill via cssVar"
    return match.group(1)


def category_fill_tokens(source):
    """Tokens painted on category bars, in source order.

    The Dashboard stores the token in ``fill`` and writes that into the bar.
    The report writes the ``cssVar`` call straight into the bar.
    """
    assigned = re.findall(r'const fill = cssVar\("(--[^"]+)"\);', source)
    inline = re.findall(
        r'class="cat-bar-fill[^"]*"[^>]*background:\$\{cssVar\("(--[^"]+)"\)\}',
        source,
    )
    return assigned + inline


def test_report_and_dashboard_bars_resolve_the_same_fills():
    light, dark = theme_variables()
    dashboard = DASHBOARD.read_text()
    report = REPORT.read_text()

    for theme in (light, dark):
        for token in (*SERIES.values(), "--bar-category"):
            assert token in theme, token

    for label, token in SERIES.items():
        assert series_token(dashboard, label) == token
        assert series_token(report, label) == token
        assert light[token] == light[series_token(report, label)]
        assert dark[token] == dark[series_token(report, label)]

    # Both category lists, expense and income, use the one category fill.
    assert category_fill_tokens(dashboard) == ["--bar-category"]
    assert category_fill_tokens(report) == ["--bar-category", "--bar-category"]
    assert light["--bar-category"] == light[category_fill_tokens(report)[0]]
    assert dark["--bar-category"] == dark[category_fill_tokens(report)[0]]

    # The prior-year expense line is the expense series, drawn lighter.
    line = re.search(r'borderColor:\s*rgbaVar\("(--[^"]+)"', report)
    assert line and line.group(1) == "--bar-expense"

    # Dark mode is why the text colours are the wrong source.
    assert dark["--bar-income"] != dark["--accent"]
    assert dark["--bar-expense"] != dark["--red"]
    assert dark["--bar-category"] != dark["--accent"]
