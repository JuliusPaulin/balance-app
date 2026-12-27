"""Import review keyboard flow — Julius's exact Enter / Shift+Enter sequence.

Proves against a real Chromium page over a local Flask server:

1. Enter on a categorised row advances.
2. Enter on an uncategorised row opens the picker.
3. Type + Enter applies and stays on that row.
4. Enter again advances.
5. Shift+Enter opens the picker on a categorised row.
6. Esc closes without changing anything.
7. Enter on a Tab-focused category button activates the button.

Skips when Playwright is not installed.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
import requests

playwright = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = Path("/opt/cursor/artifacts")

# Newest-first ledger: K-Market (with Groceries history) lands on top so the
# first Enter advances from categorised → uncategorised.
REVIEW_CSV = (
    "Kirjauspäivä;Määrä;Nimi;Viesti\n"
    "2026/03/03;-12,50;K-Market Test;\n"
    "2026/03/02;-8,00;Mystery Shop;\n"
    "2026/03/01;-4,00;Other Place;\n"
)

STARTUP_DEADLINE = 90


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait(session, url, proc, log):
    deadline = time.monotonic() + STARTUP_DEADLINE
    last = None
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            log.flush()
            log.seek(0)
            raise AssertionError(
                f"server exited with {proc.returncode}:\n"
                f"{log.read().decode('utf-8', 'replace')[-2000:]}"
            )
        try:
            response = session.get(url, timeout=0.5)
            if response.status_code == 200:
                return response
            last = response.status_code
        except requests.RequestException as exc:
            last = exc
        time.sleep(0.1)
    raise AssertionError(f"server did not answer {url}: {last}")


@pytest.fixture(scope="module")
def import_server(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("import-kbd") / "expenses.db"
    port = _free_port()
    log = tempfile.TemporaryFile()
    proc = subprocess.Popen(
        [
            sys.executable, "-c",
            "import socket\n"
            "socket.getfqdn = lambda name='': name or 'localhost'\n"
            "from data import schema as database\n"
            "from data import db\n"
            "import config\n"
            "database.init_db()\n"
            "database.seed_local_user()\n"
            # Seed merchant history so K-Market Test suggests Groceries.
            "uid = config.LOCAL_USER_ID\n"
            "with db.db_conn() as conn:\n"
            "    row = conn.execute(\n"
            "        \"SELECT id FROM categories WHERE user_id=%s AND name='Groceries' "
            "AND type='expense'\", (uid,)).fetchone()\n"
            "    assert row, 'seeded Groceries category missing'\n"
            "    cid = row['id']\n"
            "    for _ in range(9):\n"
            "        conn.execute(\n"
            "            'INSERT INTO transactions "
            "(user_id, date, store, category_id, amount, type) "
            "VALUES (%s, %s, %s, %s, %s, %s)',\n"
            "            (uid, '2026-01-01', 'K-Market Test', cid, 12.5, 'expense'))\n"
            "    conn.commit()\n"
            "import app\n"
            "app.app.run(host='127.0.0.1', port=app.SERVER_PORT, use_reloader=False)",
        ],
        cwd=ROOT,
        env={
            **os.environ,
            "PORT": str(port),
            "SQLITE_PATH": str(db_path),
            "AI_BACKEND": "none",
        },
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    session = requests.Session()
    base = f"http://127.0.0.1:{port}"
    try:
        _wait(session, base + "/healthz", proc, log)
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        log.close()


def _open_review(page, base: str, csv_text: str):
    page.goto(base + "/")
    page.click('.nav-item[data-page="import"]')
    page.wait_for_selector("#page-import.active")
    # The file input is visually hidden behind the drop zone; Playwright can
    # still set files on a hidden input.
    page.wait_for_selector("#csv-input", state="attached")
    page.set_input_files("#csv-input", {
        "name": "etutili.csv",
        "mimeType": "text/csv",
        "buffer": csv_text.encode("utf-8"),
    })
    page.wait_for_selector("#import-review", state="visible")
    page.wait_for_selector(".staging-row.is-focused")
    # Review opens with the first row highlighted and the picker closed.
    page.wait_for_selector(".cat-pop", state="detached")


def test_enter_shift_enter_esc_and_category_button(import_server):
    base = import_server
    ARTIFACTS.mkdir(parents=True, exist_ok=True)

    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        try:
            _open_review(page, base, REVIEW_CSV)
            assert page.locator(".staging-row").count() == 3

            first = page.locator(".staging-row.is-focused")
            # First row should be categorised (Groceries from history).
            assert first.locator(".chip-cat.review").count() == 0
            assert "Groceries" in first.locator(".cat-chip-label").inner_text()
            hint = first.locator(".staging-row-kbd")
            assert "Next row" in hint.inner_text()
            assert "Edit category" in hint.inner_text()
            # Same keycaps as Ask Balance AI (.ask-bar-keys > kbd).
            assert hint.locator(".ask-bar-keys").count() == 2
            assert hint.locator(".ask-bar-keys kbd").count() == 3
            ask_bar_kbd = page.locator(".ask-bar-keys kbd").first
            hint_kbd = hint.locator(".ask-bar-keys kbd").first
            for prop in ("background-color", "border-top-color", "color",
                         "border-radius", "height", "min-width"):
                assert hint_kbd.evaluate(
                    "(el, p) => getComputedStyle(el).getPropertyValue(p)", prop
                ) == ask_bar_kbd.evaluate(
                    "(el, p) => getComputedStyle(el).getPropertyValue(p)", prop
                )
            # Hint sits to the left of the category chip.
            order = first.locator(".chip-cat > *").evaluate_all(
                "els => els.map(e => e.className.split(' ')[0])"
            )
            assert order[0] == "staging-row-kbd"
            assert order[1] == "cat-chip-btn"
            page.screenshot(
                path=str(ARTIFACTS / "import-review-categorized-hint.png"),
                full_page=False,
            )

            first_id = first.get_attribute("data-staging-id")

            # Enter on categorised → advance to uncategorised.
            page.keyboard.press("Enter")
            page.wait_for_function(
                """(prev) => {
                    const row = document.querySelector('.staging-row.is-focused');
                    return row && row.dataset.stagingId !== prev;
                }""",
                arg=first_id,
            )
            second = page.locator(".staging-row.is-focused")
            assert second.locator(".chip-cat.review").count() == 1
            assert "Choose category" in second.locator(".staging-row-kbd").inner_text()
            assert second.locator(".staging-row-kbd .ask-bar-keys").count() == 1
            assert second.locator(".staging-row-kbd .ask-bar-keys kbd").count() == 1
            assert "↵" in second.locator(".staging-row-kbd .ask-bar-keys kbd").inner_text()
            assert page.locator(".cat-pop").count() == 0
            page.screenshot(
                path=str(ARTIFACTS / "import-review-uncategorized-hint.png"),
                full_page=False,
            )
            second_id = second.get_attribute("data-staging-id")

            # Enter opens the picker; search is focused.
            page.keyboard.press("Enter")
            page.wait_for_selector(".cat-pop", state="visible")
            search = page.locator(".cat-pop-search")
            assert search.evaluate("el => document.activeElement === el")
            search.fill("Lunch")
            page.wait_for_selector(".cat-pop-item.on")
            page.screenshot(
                path=str(ARTIFACTS / "import-review-picker-filtered.png"),
                full_page=False,
            )

            # Enter applies and stays on the same row.
            page.keyboard.press("Enter")
            page.wait_for_selector(".cat-pop", state="detached")
            stayed = page.locator(".staging-row.is-focused")
            assert stayed.get_attribute("data-staging-id") == second_id
            assert "Lunch" in stayed.locator(".cat-chip-label").inner_text()
            assert stayed.locator(".chip-cat.review").count() == 0
            assert "Next row" in stayed.locator(".staging-row-kbd").inner_text()
            assert stayed.locator(".staging-row-kbd .ask-bar-keys kbd").count() == 3

            # Enter again advances to the third row.
            page.keyboard.press("Enter")
            page.wait_for_function(
                """(prev) => {
                    const row = document.querySelector('.staging-row.is-focused');
                    return row && row.dataset.stagingId !== prev;
                }""",
                arg=second_id,
            )
            third = page.locator(".staging-row.is-focused")
            assert third.locator(".chip-cat.review").count() == 1

            # Shift+Enter opens the picker on the current (uncategorised) row.
            page.keyboard.press("Shift+Enter")
            page.wait_for_selector(".cat-pop", state="visible")
            page.keyboard.press("Escape")
            page.wait_for_selector(".cat-pop", state="detached")
            assert page.locator(".staging-row.is-focused").get_attribute(
                "data-staging-id"
            ) == third.get_attribute("data-staging-id")
            assert page.locator(".staging-row.is-focused .chip-cat.review").count() == 1

            # Go back to the categorised second row; Shift+Enter edits category.
            page.keyboard.press("ArrowUp")
            page.wait_for_function(
                """(id) => document.querySelector('.staging-row.is-focused')
                    ?.dataset.stagingId === id""",
                arg=second_id,
            )
            page.keyboard.press("Shift+Enter")
            page.wait_for_selector(".cat-pop", state="visible")
            page.locator(".cat-pop-search").fill("Gas")
            page.keyboard.press("Enter")
            page.wait_for_selector(".cat-pop", state="detached")
            assert "Gas" in page.locator(
                ".staging-row.is-focused .cat-chip-label"
            ).inner_text()
            assert page.locator(".staging-row.is-focused").get_attribute(
                "data-staging-id"
            ) == second_id

            # Tab to the category button: Enter activates the button (opens picker),
            # and does not advance the row.
            btn = page.locator(".staging-row.is-focused .cat-chip-btn")
            btn.focus()
            page.keyboard.press("Enter")
            page.wait_for_selector(".cat-pop", state="visible")
            assert page.locator(".staging-row.is-focused").get_attribute(
                "data-staging-id"
            ) == second_id
            page.keyboard.press("Escape")
            page.wait_for_selector(".cat-pop", state="detached")

            # Last-row Enter must not leave the review / submit.
            page.keyboard.press("ArrowDown")  # third
            page.keyboard.press("Enter")      # open picker (uncategorised)
            page.wait_for_selector(".cat-pop", state="visible")
            page.locator(".cat-pop-search").fill("Dog")
            page.keyboard.press("Enter")
            page.wait_for_selector(".cat-pop", state="detached")
            last_id = page.locator(".staging-row.is-focused").get_attribute(
                "data-staging-id"
            )
            page.keyboard.press("Enter")  # already last + categorised → stay
            assert page.locator(".staging-row.is-focused").get_attribute(
                "data-staging-id"
            ) == last_id
            assert page.locator("#import-review").is_visible()
        finally:
            browser.close()


def test_import_js_exposes_focus_helpers_in_page(import_server):
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        try:
            page.goto(import_server + "/")
            names = page.evaluate(
                """() => ({
                    set: typeof setReviewFocus,
                    move: typeof moveReviewFocus,
                    clear: typeof clearReviewFocus,
                    open: typeof openFocusedCatPicker,
                    keys: typeof onImportReviewKeydown,
                })"""
            )
            assert names == {
                "set": "function",
                "move": "function",
                "clear": "function",
                "open": "function",
                "keys": "function",
            }
        finally:
            browser.close()
