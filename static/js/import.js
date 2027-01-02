// Balance — import.js
//
// CSV and bank import: upload, the review ledger, the category picker,
// bulk select, split, and the import history card.
//
// One of the ordered classic scripts index.html loads. They share one global
// scope on purpose: index.html wires ~95 inline handlers straight to these
// names, so these are plain scripts and not modules.

// ── CSV Import ──────────────────────────────────────────────────────
const dropZone = document.getElementById("drop-zone");
const csvInput = document.getElementById("csv-input");

dropZone.addEventListener("click", () => csvInput.click());
dropZone.addEventListener("dragover", e => { e.preventDefault(); dropZone.classList.add("drag-over"); });
dropZone.addEventListener("dragleave", () => dropZone.classList.remove("drag-over"));
dropZone.addEventListener("drop", e => {
    e.preventDefault();
    dropZone.classList.remove("drag-over");
    if (e.dataTransfer.files.length) uploadCSV(e.dataTransfer.files[0]);
});
csvInput.addEventListener("change", () => {
    if (csvInput.files.length) uploadCSV(csvInput.files[0]);
});

async function uploadCSV(file) {
    stagingMeta.filename = file.name;
    const formData = new FormData();
    formData.append("file", file);
    formData.append("default_currency", document.getElementById("import-currency").value.trim().toUpperCase());

    const res = await fetch("/api/import/upload", { method: "POST", body: formData });
    const data = await res.json();

    if (!res.ok) {
        toast(data.error || "Import failed");
        return;
    }

    // Unrecognized layout → let the user map the columns (and optionally
    // remember the format for next time).
    if (data.needs_mapping) {
        openColumnMappingModal(file, data);
        return;
    }

    showStagingFromResponse(data);
}

// Feed an upload/upload-mapped/bank-fetch response into the review table.
// The single entry point for the review pipeline, shared by the CSV upload,
// the column-mapping path, and the bank-import fetch.
function enterReview(data) {
    stagingBatchId = data.batch_id;
    stagingItems = data.items;
    const summary = data.summary || {};
    const notes = [];
    if (summary.revolut) notes.push("Revolut: completed rows, dated by Started Date.");
    if (summary.skipped_states) notes.push(`${summary.skipped_states} pending, reverted or other incomplete rows skipped.`);
    if (summary.skipped_exchanges) notes.push(`${summary.skipped_exchanges} currency exchange${summary.skipped_exchanges === 1 ? '' : 's'} skipped.`);
    if (summary.converted) notes.push(`${summary.converted} amounts converted to EUR using ECB rates. Each row shows its original conversion; edits and split costs change the EUR amount only.`);
    const note = document.getElementById("import-conversion-summary");
    note.textContent = notes.join(" ");
    note.hidden = !notes.length;
    stagingHalved = false;
    syncHalveButton();
    const history = document.getElementById("import-history");
    if (history) history.style.display = "none";
    renderStaging();
    document.getElementById("import-upload").style.display = "none";
    const bankCard = document.getElementById("import-bank");
    if (bankCard) bankCard.style.display = "none";
    document.getElementById("import-review").style.display = "block";
    syncBulkBar();
    populateBulkCategorySelect();
    // Highlight the first on-screen row so Enter / Shift+Enter work immediately.
    // Do not open the picker — Enter on an uncategorised row does that.
    const firstId = reviewRowIds()[0];
    if (firstId) setReviewFocus(firstId);
    else clearReviewFocus();
    toast(`${data.count} items ready for review`);
}

// Back-compat alias for the existing CSV callers.
function showStagingFromResponse(data) {
    enterReview(data);
}

// ── Import from bank (Enable Banking) ───────────────────────────────
// Reflect the server's bank-connection state into the Import page card.
async function loadBankStatus() {
    let status;
    try {
        status = await api("/api/import/bank/status");
    } catch (e) {
        return;  // leave the card hidden on transient errors
    }
    const card = document.getElementById("import-bank");
    if (!card) return;

    // Hide the whole card when the server has no Enable Banking credentials.
    if (status.configured === false) {
        card.style.display = "none";
        return;
    }
    card.style.display = "block";

    const disc = document.getElementById("bank-disconnected");
    const exp = document.getElementById("bank-expired");
    const conn = document.getElementById("bank-connected");
    disc.style.display = "none";
    exp.style.display = "none";
    conn.style.display = "none";

    if (status.connected) {
        conn.style.display = "block";
        const sel = document.getElementById("bank-account-select");
        sel.innerHTML = (status.accounts || []).map(a => {
            const label = [a.name, a.iban].filter(Boolean).join(" · ") || a.uid;
            return `<option value="${escapeHtml(a.uid)}">${escapeHtml(label)}</option>`;
        }).join("");
        // Default range: today-90d .. today.
        const today = new Date();
        const past = new Date(today.getTime() - 90 * 24 * 60 * 60 * 1000);
        document.getElementById("bank-date-from").value = isoToFi(isoDate(past));
        document.getElementById("bank-date-to").value = isoToFi(isoDate(today));
        const meta = document.getElementById("bank-conn-meta");
        const vu = status.valid_until ? new Date(status.valid_until) : null;
        meta.textContent = (status.aspsp_name || "Bank")
            + (vu && !isNaN(vu) ? ` · consent valid until ${vu.toLocaleDateString()}` : "");
    } else if (status.expired) {
        exp.style.display = "block";
    } else {
        disc.style.display = "block";
    }
}

function isoDate(d) {
    return d.toISOString().slice(0, 10);
}

// Full-page navigation to the consent flow; the server 302s to the bank and
// the callback returns to /#import?bank=connected.
function connectBank() {
    window.location = "/api/import/bank/connect";
}

async function disconnectBank() {
    if (!await confirmDialog({
        title: "Disconnect your bank?",
        body: "You'll have to connect again before the next bank import. Transactions you already imported stay.",
        confirmLabel: "Disconnect",
        danger: true,
    })) return;
    await api("/api/import/bank/disconnect", { method: "POST" });
    toast("Bank disconnected");
    loadBankStatus();
}

async function fetchBankTransactions() {
    const account_uid = document.getElementById("bank-account-select").value;
    const date_from = fiToIso(document.getElementById("bank-date-from").value);
    const date_to = fiToIso(document.getElementById("bank-date-to").value);
    if (!account_uid) { toast("Pick an account"); return; }
    if (!date_from || !date_to) { toast("Pick a date range"); return; }

    const res = await fetch("/api/import/bank/fetch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_uid, date_from, date_to }),
    });
    const data = await res.json();
    if (!res.ok) {
        if (data.error === "session_expired" || data.error === "not_connected") {
            toast("Bank connection expired — reconnect");
            loadBankStatus();
        } else if (data.error === "bank_auth") {
            toast(BANK_RETURN_MESSAGES.auth_error);
        } else {
            toast(data.error || "Fetch failed");
        }
        return;
    }
    if (!data.count) {
        toast("No new transactions in that range");
        return;
    }
    stagingMeta.filename = "Bank import (Nordea)";
    enterReview(data);
}

// Column-mapping modal shown when a CSV's columns weren't auto-detected.
// Lets the user pick Date / Merchant / Amount over a preview of the file, choose
// the amount-sign convention, and remember the format. Re-posts the same file to
// /api/import/upload-mapped (CSRF header auto-added by the global fetch wrapper).
function openColumnMappingModal(file, resp) {
    const headers = resp.headers || [];
    const guess = resp.guess || {};

    const colOptions = (selected, allowNone) => {
        let html = allowNone ? `<option value="">— none —</option>` : "";
        html += headers.map((h, i) =>
            `<option value="${i}" ${selected === i ? "selected" : ""}>${escapeHtml(h || ("Column " + (i + 1)))}</option>`
        ).join("");
        return html;
    };

    const previewHead = headers.map(h => `<th>${escapeHtml(h)}</th>`).join("");
    const previewBody = (resp.sample_rows || []).map(row =>
        `<tr>${headers.map((_, i) => `<td>${escapeHtml(String(row[i] == null ? "" : row[i]))}</td>`).join("")}</tr>`
    ).join("");

    const overlay = document.createElement("div");
    overlay.className = "modal-overlay";
    overlay.innerHTML = `
        <div class="modal" style="max-width:620px">
            <div class="modal-title">Map your CSV columns</div>
            <p style="color:var(--text-secondary);font-size:13px;margin-bottom:14px">
                We didn't recognize this format. Tell us which columns to use — we'll
                remember it for next time.
            </p>
            <div style="overflow-x:auto;border:0.5px solid var(--separator);border-radius:var(--radius-sm);margin-bottom:16px">
                <table class="map-preview"><thead><tr>${previewHead}</tr></thead><tbody>${previewBody}</tbody></table>
            </div>
            <div class="map-fields">
                <label>Date column
                    <select id="map-date">${colOptions(guess.date, false)}</select>
                </label>
                <label>Merchant column <span style="color:var(--text-tertiary)">(optional)</span>
                    <select id="map-store">${colOptions(guess.store, true)}</select>
                </label>
                <label>Amount column
                    <select id="map-amount">${colOptions(guess.amount, false)}</select>
                </label>
                <label>Amount sign
                    <select id="map-sign">
                        <option value="neg_expense">Negative = expense (default)</option>
                        <option value="pos_expense">Positive = expense</option>
                    </select>
                </label>
                <label>Currency when no column names it
                    <input id="map-currency" class="form-input" maxlength="3" value="${escapeHtml(resp.default_currency || 'EUR')}">
                </label>
            </div>
            <label style="display:flex;align-items:center;gap:8px;margin-top:14px;font-size:13px;cursor:pointer">
                <input type="checkbox" id="map-remember" checked> Remember this format
            </label>
            <div class="modal-actions">
                <button class="btn btn-secondary" id="map-cancel">Cancel</button>
                <button class="btn" id="map-import">Import</button>
            </div>
        </div>`;
    document.body.appendChild(overlay);

    const close = () => { overlay.remove(); if (csvInput) csvInput.value = ""; };
    overlay.addEventListener("click", e => { if (e.target === overlay) close(); });
    overlay.querySelector("#map-cancel").addEventListener("click", close);

    overlay.querySelector("#map-import").addEventListener("click", async () => {
        const dateCol = overlay.querySelector("#map-date").value;
        const amountCol = overlay.querySelector("#map-amount").value;
        if (dateCol === "" || amountCol === "") {
            toast("Pick the Date and Amount columns");
            return;
        }
        const fd = new FormData();
        fd.append("file", file);
        fd.append("date_col", dateCol);
        fd.append("amount_col", amountCol);
        fd.append("store_col", overlay.querySelector("#map-store").value);
        fd.append("amount_sign", overlay.querySelector("#map-sign").value);
        fd.append("remember", overlay.querySelector("#map-remember").checked ? "1" : "0");
        fd.append("default_currency", overlay.querySelector("#map-currency").value.trim().toUpperCase());
        const r = await fetch("/api/import/upload-mapped", { method: "POST", body: fd });
        const d = await r.json();
        if (!r.ok) { toast(d.error || "Import failed"); return; }
        overlay.remove();
        stagingMeta.filename = file.name;
        showStagingFromResponse(d);
    });
}

// ── Import: day-first date helpers ──────────────────────────────────
// The review table shows dates as D.M.YYYY (Finnish, day-first) because the
// native <input type="date"> renders month-first under the en_FI WebKit
// locale, which reads as swapped day/month. Storage stays ISO YYYY-MM-DD.
function isoToFi(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
    if (!m) return iso || "";
    return `${+m[3]}.${+m[2]}.${m[1]}`;
}

function fiToIso(s) {
    s = (s || "").trim();
    if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;             // already ISO
    const m = /^(\d{1,2})\.(\d{1,2})\.(\d{4})$/.exec(s);      // D.M.YYYY
    if (m) {
        const d = +m[1], mo = +m[2];
        if (d >= 1 && d <= 31 && mo >= 1 && mo <= 12) {
            return `${m[3]}-${String(mo).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
        }
    }
    return null;                                              // unparseable
}

// The row's amount box, read the way fiToIso reads its date box. A comma is a
// decimal separator here: the app prints amounts as "16,05" and the CSVs it
// imports are written "-25,00", so a comma is what a Finnish hand types. The
// old type="number" input threw one away before any of our code saw it.
// Returns null when the value cannot stand as an amount.
//
// It also takes the thousands separator the app itself prints. fmt() formats in
// fi-FI, which groups with a non-breaking space — so "2 500,55" is what the
// screen says and what a copy-paste or a retype gives back, and Number() reads
// that as NaN. Refusing the app's own output was a small trap with no upside.
// Same set the server's parse_amount() strips, so both ends read one string the
// same way.
function parseAmountInput(raw) {
    let s = String(raw ?? "")
        .replace(/[\s\u00a0\u2007\u202f€]/g, "");   // spaces (incl. NBSP/narrow), currency
    if (s === "") return null;
    // Both separators present is unambiguous: the right-most one is the decimal
    // mark, so "1.234,56" and "1,234.56" both read as 1234.56. A lone dot is
    // left alone — "1.234" is far more likely someone's 1.234 than their 1234.
    if (s.includes(",") && s.includes(".")) {
        s = s.lastIndexOf(",") > s.lastIndexOf(".")
            ? s.replace(/\./g, "").replace(",", ".")
            : s.replace(/,/g, "");
    } else {
        s = s.replace(",", ".");
    }
    const n = Number(s);
    return Number.isFinite(n) && n > 0 ? Math.round(n * 100) / 100 : null;
}

function syncStagingFromDom() {
    stagingItems.forEach(item => {
        const typeSel   = document.querySelector(`[data-staging-type="${item.id}"]`);
        const storeInp  = document.querySelector(`[data-staging-store="${item.id}"]`);
        const dateInp   = document.querySelector(`[data-staging-date="${item.id}"]`);
        const amountInp = document.querySelector(`[data-staging-amount="${item.id}"]`);
        if (typeSel)   item._selectedType  = typeSel.value;
        if (storeInp)  item._editedStore   = storeInp.value;
        if (dateInp)   item._editedDate    = fiToIso(dateInp.value) || item._editedDate || item.date;
        if (amountInp) item._editedAmount  = parseAmountInput(amountInp.value)
                                             ?? item._editedAmount ?? item.amount;
    });
}

// ── Import review: ledger renderer ──────────────────────────────────
// Effective (edited-else-original) accessors for a staging item. One category
// control per row: picking a category from the income optgroup makes the row
// income, and vice versa — there is no separate Type select.
function catById(id) { return categories.find(c => c.id === id) || null; }

function effDate(item)   { return item._editedDate   ?? item.date; }
function effStore(item)  { return item._editedStore  ?? item.store ?? ""; }
function effAmount(item) { return item._editedAmount ?? item.amount; }

// The type the row was read as — the sign on the statement, or the type of a
// category the user has since picked by hand. Nothing else gets to move it.
function stagedType(item) {
    return item._selectedType || item.type || "expense";
}

// The category a row will import under.
//
// `suggested_category` arrives as a bare NAME, and two names exist on both
// sides of the ledger: "Other" — which is what an unrecognised store is
// suggested — and "Investments". Matching that name against `categories`
// without the type took whichever came first, and /api/categories sorts
// `c.type, c.name`, so the expense one always won. effType() then read the type
// back off that category, so an income row suggested "Other" imported as an
// expense, and an expense row whose store carried a rule pointing at an income
// category imported as income. That is the "some transactions go to income that
// are expenses and vice versa" bug, and it never touched the amount or the
// sign — only which side of the ledger the row landed on.
//
// Now the name is resolved within the row's own type. A suggestion that has no
// category on this side resolves to nothing and the row says "needs review",
// which is the truth: it is a category we cannot honestly apply, not a reason
// to overturn what the statement said. (The server no longer suggests across
// types either — see suggest_category — so this is the second of two locks.)
function effCatId(item) {
    if (item._selectedCatId) return item._selectedCatId;
    if (item._isSplit && item._splitCategoryId) return item._splitCategoryId;
    const type = stagedType(item);
    return categories.find(c => c.name === item.suggested_category
                             && c.type === type)?.id ?? null;
}

// Picking a category by hand still adopts its type — that is how you correct a
// row the bank signed wrong, and it is the only way to do it from this table.
// A *suggested* category no longer can.
function effType(item) {
    const picked = item._selectedCatId
        || (item._isSplit ? item._splitCategoryId : null);
    return (picked && catById(picked)?.type) || stagedType(item);
}

// One category = one color, everywhere. A color stored on the category wins;
// otherwise fall back to a stable id-keyed pick from the active palette.
function catDotColor(catId) {
    if (!catId) return "transparent";
    const stored = catById(catId)?.color;
    return stored || CHART_COLORS[catId % CHART_COLORS.length];
}

// Colors for several categories drawn together (multi-series charts). There are
// more categories than palette entries, so two ids can land on the same slot
// (any id-modulo scheme collides for ids differing by the palette length).
// Identity colors are kept where possible; a series that would repeat a color
// already used in this chart takes the nearest unused palette entry instead.
function distinctCatColors(catIds) {
    const used = new Set();
    return catIds.map(id => {
        let color = catDotColor(id);
        if (used.has(color)) {
            const free = CHART_COLORS.find(c => !used.has(c));
            if (free) color = free;
        }
        used.add(color);
        return color;
    });
}

// Category <select> with Expense/Income optgroups; empty selection allowed.
// ── Category picker ─────────────────────────────────────────────────
// Replaces the per-row <select>. Shows every category at once in a colour-dotted
// grid and filters as you type: with 34 categories, scrolling a native dropdown
// was the slowest part of reviewing an import.
let _catPop = null;

function closeCatPicker() {
    if (!_catPop) return;
    document.removeEventListener("mousedown", _catPop.onDocDown, true);
    window.removeEventListener("scroll", _catPop.onScroll, true);
    _catPop.el.remove();
    _catPop = null;
}

function positionCatPop(el, anchor) {
    return placeBelowOrAbove(el, anchor);
}

function openCatPicker(anchor, currentId, onPick, opts = {}) {
    const sameChip = _catPop && _catPop.anchor === anchor && !opts.seed;
    closeCatPicker();
    if (sameChip) return;   // clicking the open chip again closes it

    const el = document.createElement("div");
    el.className = "cat-pop";
    el.innerHTML = `<input class="cat-pop-search" placeholder="Search categories…" autocomplete="off">
        <div class="cat-pop-body"></div>
        <div class="cat-pop-foot"><span><kbd>↑</kbd><kbd>↓</kbd> move</span>
            <span><kbd>⏎</kbd> pick</span><span><kbd>esc</kbd> close</span></div>`;
    document.body.appendChild(el);

    const input = el.querySelector(".cat-pop-search");
    const body  = el.querySelector(".cat-pop-body");
    let hits = [], cursor = 0;
    if (opts.seed) input.value = opts.seed;

    function pick(id) {
        const cat = catById(id);
        closeCatPicker();
        if (cat) onPick(cat);
    }

    function draw() {
        const q = input.value.trim().toLowerCase();
        hits = categories.filter(c => c.name.toLowerCase().includes(q));
        if (cursor >= hits.length) cursor = Math.max(0, hits.length - 1);
        if (!hits.length) {
            body.innerHTML = `<div class="cat-pop-empty">Nothing matches “${escapeHtml(input.value)}”</div>`;
            return;
        }
        const section = (type, label) => {
            const cells = hits.map((c, i) => c.type !== type ? "" :
                `<button type="button" class="cat-pop-item ${i === cursor ? "on" : ""}" data-i="${i}">
                    ${categoryIcon(c)}
                    <span class="n">${escapeHtml(c.name)}</span>
                    ${c.id === currentId ? `<span class="tick">✓</span>` : ""}
                </button>`).join("");
            return cells ? `<div class="cat-pop-group">${label}</div>
                            <div class="cat-pop-grid">${cells}</div>` : "";
        };
        body.innerHTML = section("expense", "Expense") + section("income", "Income");
        body.querySelectorAll(".cat-pop-item").forEach(b => {
            b.onmousedown = ev => { ev.preventDefault(); pick(hits[parseInt(b.dataset.i)].id); };
        });
        // Scroll the panel's own list, not the page: scrollIntoView() walks up to
        // the window and would jump the import list out from under the cursor.
        const on = body.querySelector(".cat-pop-item.on");
        if (on) {
            const top = on.offsetTop, bottom = top + on.offsetHeight;
            if (top < body.scrollTop) body.scrollTop = top;
            else if (bottom > body.scrollTop + body.clientHeight) body.scrollTop = bottom - body.clientHeight;
        }
    }

    input.oninput = () => { cursor = 0; draw(); };
    input.onkeydown = e => {
        // stopPropagation so the review-row Enter handler cannot see a pick's
        // Enter after closeCatPicker() has cleared _catPop mid-bubble.
        if (e.key === "ArrowDown") {
            e.preventDefault(); e.stopPropagation();
            cursor = Math.min(cursor + 1, hits.length - 1); draw();
        } else if (e.key === "ArrowUp") {
            e.preventDefault(); e.stopPropagation();
            cursor = Math.max(cursor - 1, 0); draw();
        } else if (e.key === "Enter") {
            e.preventDefault(); e.stopPropagation();
            if (hits[cursor]) pick(hits[cursor].id);
        } else if (e.key === "Escape") {
            e.preventDefault(); e.stopPropagation();
            closeCatPicker();
            // Prefer the focused review row so Enter can advance after Esc.
            const row = reviewFocusId
                && document.querySelector(`.staging-row[data-staging-id="${reviewFocusId}"]`);
            (row || anchor).focus({ preventScroll: true });
        }
    };

    el.style.visibility = "hidden";
    draw();
    positionCatPop(el, anchor);
    el.style.visibility = "";
    popIn(el, anchor);
    input.focus({ preventScroll: true });
    if (opts.seed) {
        const n = input.value.length;
        input.setSelectionRange(n, n);
    }

    const onDocDown = ev => {
        if (!el.contains(ev.target) && ev.target !== anchor && !anchor.contains(ev.target)) closeCatPicker();
    };
    // Follow the chip when the page scrolls rather than closing: a stray trackpad
    // nudge should not throw away a half-typed search.
    const onScroll = () => positionCatPop(el, anchor);
    document.addEventListener("mousedown", onDocDown, true);
    window.addEventListener("scroll", onScroll, true);
    _catPop = { el, anchor, onDocDown, onScroll };
}

function catChipInner(catId, placeholder) {
    const cat = catById(catId);
    return `${categoryIcon(cat || { name: placeholder })}
        <span class="cat-chip-label">${cat ? escapeHtml(cat.name) : placeholder}</span>
        <span class="cat-chip-caret">⌄</span>`;
}

function openStagingCatPicker(btn, itemId, opts = {}) {
    const item = stagingItems.find(i => String(i.id) === String(itemId));
    if (!item) return;
    reviewFocusId = String(itemId);
    paintReviewFocus();
    openCatPicker(btn, effCatId(item), cat => {
        item._selectedCatId = cat.id;
        item._selectedType  = cat.type;
        renderStaging();
        // Applying must not advance — the next Enter does that.
        setReviewFocus(itemId);
        document.querySelector(`.staging-row[data-staging-id="${itemId}"]`)
            ?.focus({ preventScroll: true });
    }, opts);
}

// ── Import review: keyboard focus ───────────────────────────────────
// One highlighted row. Enter advances when it has a category; Enter opens
// the picker when it does not; Shift+Enter always opens the picker. After a
// pick the highlight stays on that row. Tab-focus on the category button
// keeps Enter as the button's own activation.
let reviewFocusId = null;

function reviewRowIds() {
    // DOM order matches the on-screen ledger (newest day first), not the
    // upload order in stagingItems — ArrowDown / Enter must walk what you see.
    const fromDom = [...document.querySelectorAll(".staging-row[data-staging-id]")]
        .map(el => el.dataset.stagingId);
    if (fromDom.length) return fromDom;
    return stagingItems.map(i => String(i.id));
}

function clearReviewFocus() {
    reviewFocusId = null;
    paintReviewFocus();
}

// Same keycaps as Ask Balance AI: <span class="ask-bar-keys"><kbd>…</kbd></span>.
function stagingAskKeys(...labels) {
    return `<span class="ask-bar-keys">${
        labels.map(l => `<kbd>${l}</kbd>`).join("")
    }</span>`;
}

function stagingRowKbdHtml(needsCat) {
    if (needsCat) {
        return `<span class="staging-row-kbd" aria-hidden="true">`
            + `${stagingAskKeys("↵")}<span class="staging-kbd-label">Choose category</span></span>`;
    }
    return `<span class="staging-row-kbd" aria-hidden="true">`
        + `${stagingAskKeys("↵")}<span class="staging-kbd-label">Next row</span>`
        + `<span class="staging-kbd-sep">·</span>`
        + `${stagingAskKeys("⇧", "↵")}`
        + `<span class="staging-kbd-label">Edit category</span></span>`;
}

function paintReviewFocus() {
    document.querySelectorAll(".staging-row.is-focused").forEach(el => {
        el.classList.remove("is-focused");
        el.querySelector(".staging-row-kbd")?.remove();
        el.setAttribute("aria-selected", "false");
    });
    if (!reviewFocusId) return;
    const row = document.querySelector(`.staging-row[data-staging-id="${reviewFocusId}"]`);
    if (!row) {
        reviewFocusId = null;
        return;
    }
    row.classList.add("is-focused");
    row.setAttribute("aria-selected", "true");
    const item = stagingItems.find(i => String(i.id) === String(reviewFocusId));
    const chip = row.querySelector(".chip-cat");
    const btn = chip?.querySelector(".cat-chip-btn");
    if (chip && btn && !chip.querySelector(".staging-row-kbd")) {
        const needsCat = !(item && effCatId(item) != null);
        btn.insertAdjacentHTML("beforebegin", stagingRowKbdHtml(needsCat));
    }
    // Keep the newly highlighted row in view when advancing.
    const root = document.querySelector(".main") || document.documentElement;
    const rowBox = row.getBoundingClientRect();
    const rootBox = root.getBoundingClientRect
        ? root.getBoundingClientRect()
        : { top: 0, bottom: window.innerHeight };
    if (rowBox.top < rootBox.top + 8 || rowBox.bottom > rootBox.bottom - 8) {
        row.scrollIntoView({ block: "nearest" });
    }
}

function setReviewFocus(itemId) {
    if (itemId == null) {
        clearReviewFocus();
        return;
    }
    const id = String(itemId);
    if (!stagingItems.some(i => String(i.id) === id)) {
        clearReviewFocus();
        return;
    }
    reviewFocusId = id;
    paintReviewFocus();
}

function moveReviewFocus(delta) {
    const ids = reviewRowIds();
    if (!ids.length) return;
    const at = ids.indexOf(String(reviewFocusId));
    const next = at < 0
        ? (delta >= 0 ? ids[0] : ids[ids.length - 1])
        : ids[Math.max(0, Math.min(ids.length - 1, at + delta))];
    // On the last row, Enter stays put and must not submit the import.
    if (next === String(reviewFocusId) && delta > 0) return;
    setReviewFocus(next);
    document.querySelector(`.staging-row[data-staging-id="${next}"]`)
        ?.focus({ preventScroll: true });
}

function openFocusedCatPicker(opts = {}) {
    if (!reviewFocusId) return;
    const btn = document.querySelector(`[data-staging-cat="${reviewFocusId}"]`);
    if (!btn) return;
    if (_catPop && _catPop.anchor === btn && !opts.seed) return;
    openStagingCatPicker(btn, reviewFocusId, opts);
}

function importReviewKeysActive() {
    const review = document.getElementById("import-review");
    if (!review || review.style.display === "none") return false;
    if (_catPop) return false;
    if (typeof modalOpen === "function" && modalOpen()) return false;
    const ae = document.activeElement;
    if (!ae) return true;
    if (ae.isContentEditable) return false;
    if (ae.tagName === "TEXTAREA") return false;
    if (ae.tagName === "INPUT"
        && ae.type !== "checkbox"
        && !ae.classList.contains("staging-checkbox")) return false;
    if (ae.closest?.("#chat-panel.open")) return false;
    if (ae.closest?.(".import-footer")) return false;
    if (ae.closest?.(".ask-bar, #chat-input")) return false;
    if (ae.closest?.(".import-toolbar")
        && ae.id !== "select-all-check"
        && !ae.classList.contains("staging-checkbox")) return false;
    return true;
}

function onImportReviewKeydown(e) {
    if (e.defaultPrevented) return;
    if (!importReviewKeysActive()) return;
    if (!stagingItems.length) return;

    const ae = document.activeElement;
    // Tab onto the category button: Enter activates the button (opens the
    // picker). Do not steal that — only Shift+Enter is still ours there.
    const onCatBtn = ae?.classList?.contains("cat-chip-btn");

    if (e.key === "ArrowDown" && !onCatBtn) {
        e.preventDefault();
        moveReviewFocus(1);
        return;
    }
    if (e.key === "ArrowUp" && !onCatBtn) {
        e.preventDefault();
        moveReviewFocus(-1);
        return;
    }
    if (e.key === "Enter" && e.shiftKey) {
        e.preventDefault();
        if (onCatBtn && ae.dataset.stagingCat) setReviewFocus(ae.dataset.stagingCat);
        else if (!reviewFocusId && stagingItems[0]) setReviewFocus(stagingItems[0].id);
        openFocusedCatPicker();
        return;
    }
    if (e.key === "Enter") {
        if (onCatBtn) {
            // Native button activation opens the picker via onclick.
            if (ae.dataset.stagingCat) setReviewFocus(ae.dataset.stagingCat);
            return;
        }
        e.preventDefault();
        if (!reviewFocusId) {
            if (stagingItems[0]) setReviewFocus(stagingItems[0].id);
            return;
        }
        const item = stagingItems.find(i => String(i.id) === String(reviewFocusId));
        if (!item) return;
        if (effCatId(item) == null) openFocusedCatPicker();
        else moveReviewFocus(1);
    }
}

document.addEventListener("keydown", onImportReviewKeydown);

// Clicking a review row adopts keyboard focus (chip click still opens itself).
document.getElementById("staging-groups")?.addEventListener("mousedown", e => {
    const row = e.target.closest?.(".staging-row");
    if (!row || !document.getElementById("staging-groups")?.contains(row)) return;
    const id = row.dataset.stagingId;
    if (!id) return;
    if (String(reviewFocusId) !== String(id)) setReviewFocus(id);
});

function weekdayLabel(iso) {
    const d = new Date(iso + "T00:00:00");
    return isNaN(d) ? "" : d.toLocaleDateString("en-US", { weekday: "long" });
}

function onStagingDateChange(inp, itemId) {
    const item = stagingItems.find(i => String(i.id) === String(itemId));
    if (!item) return;
    const iso = fiToIso(inp.value);
    if (!iso) { toast("Use day.month.year, e.g. 31.7.2026"); inp.value = isoToFi(effDate(item)); return; }
    item._editedDate = iso;
    renderStaging();
}

function onStagingStoreChange(inp, itemId) {
    const item = stagingItems.find(i => String(i.id) === String(itemId));
    if (item) item._editedStore = inp.value;
}

function onStagingAmountChange(inp, itemId) {
    const item = stagingItems.find(i => String(i.id) === String(itemId));
    if (!item) return;
    const v = parseAmountInput(inp.value);
    // Snapping the box back with nothing said is how an edit disappears. The
    // date box beside this one has always explained itself; so does this now.
    if (v === null) {
        toast("Amount must be more than 0 — e.g. 12,50");
        inp.value = effAmount(item);
        return;
    }
    item._editedAmount = v;
    renderStaging();
}

function importConversionNote(item) {
    const fx = item.import_fx;
    if (!fx) return "";
    const fee = Number(fx.fee) ? ` (includes ${fx.fee} ${fx.currency} fee)` : "";
    const text = `Original conversion: ${fx.amount} ${fx.currency}${fee} → ${fx.amount_eur} EUR · 1 ${fx.currency} = ${fx.rate} EUR · rate ${fx.rate_date}`;
    return `<small class="import-fx-note">${escapeHtml(text)}</small>`;
}

function renderStagingRow(item) {
    const catId  = effCatId(item);
    const type   = effType(item);
    const isPart = item._isSplit;
    const needsCat = catId == null;

    const partBadge = isPart
        ? `<span class="split-part-badge">SPLIT</span>` : "";
    const splitBtn = isPart ? "" :
        `<button class="btn-icon" onclick="openSplitModal('${item.id}')" data-tip-delay="fast" title="Split transaction">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M16 3h5v5M8 3H3v5M3 16v5h5m13-5v5h-5"/><path d="M21 3L3 21"/></svg>
        </button>`;

    const focused = reviewFocusId != null && String(reviewFocusId) === String(item.id);
    const kbdHint = focused ? stagingRowKbdHtml(needsCat) : "";
    return `<div class="staging-row ${isPart ? "split-child" : ""} ${focused ? "is-focused" : ""}"
                 data-staging-id="${item.id}" tabindex="-1" role="row"
                 aria-selected="${focused ? "true" : "false"}">
        <input type="checkbox" class="staging-checkbox" data-id="${item.id}" onchange="syncBulkBar()">
        <input type="text" inputmode="numeric" class="cell-input cell-date" data-staging-date="${item.id}"
               value="${isoToFi(effDate(item))}" placeholder="31.7.2026" title="Day.Month.Year"
               onchange="onStagingDateChange(this, '${item.id}')">
        <span class="cell-store-wrap">
            <input type="text" class="cell-input" data-staging-store="${item.id}"
                   value="${escapeHtml(effStore(item))}" placeholder="Store"
                   onchange="onStagingStoreChange(this, '${item.id}')">
            ${partBadge}
            ${importConversionNote(item)}
        </span>
        <span class="chip-cat ${needsCat ? "review" : ""}">
            ${kbdHint}
            <button type="button" class="cat-chip-btn" data-staging-cat="${item.id}"
                    onclick="openStagingCatPicker(this, '${item.id}')">
                ${catChipInner(catId, "Pick category")}
            </button>
        </span>
        <span class="cell-amount ${type}">
            <span class="sign">${type === "income" ? "+" : "−"}</span>
            <input type="text" inputmode="decimal" class="cell-input" data-staging-amount="${item.id}"
                   value="${effAmount(item)}" title="Amount — comma or dot, e.g. 12,50"
                   onchange="onStagingAmountChange(this, '${item.id}')">
            <span class="sign">€</span>
        </span>
        <span class="staging-actions">
            ${splitBtn}
            <button class="btn-icon" onclick="removeStagingItem('${item.id}')" data-tip-delay="fast" title="Remove">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M18 6L6 18M6 6l12 12"/></svg>
            </button>
        </span>
    </div>`;
}

function renderStaging() {
    const wrap = document.getElementById("staging-groups");
    if (!wrap) return;

    // Preserve row selection across re-renders.
    const checkedIds = new Set([...document.querySelectorAll(".staging-checkbox:checked")].map(cb => cb.dataset.id));

    // Group by effective date, newest day first; keep item order inside a day.
    const byDay = new Map();
    for (const item of stagingItems) {
        const d = effDate(item);
        if (!byDay.has(d)) byDay.set(d, []);
        byDay.get(d).push(item);
    }
    const days = [...byDay.keys()].sort().reverse();

    wrap.innerHTML = days.map(day => {
        const items = byDay.get(day);
        const net = items.reduce((s, it) => s + (effType(it) === "income" ? 1 : -1) * effAmount(it), 0);
        const splits = items.filter(i => i._isSplit).length;
        const countLabel = `${items.length} transaction${items.length === 1 ? "" : "s"}${splits ? ` · ${splits} split` : ""}`;
        return `<div class="import-day">
            <div class="import-day-head">
                <b>${weekdayLabel(day)} ${isoToFi(day)}</b>
                <span>${countLabel}</span>
                <span class="day-total">${net >= 0 ? "+" : "−"}${fmt(Math.abs(net))}</span>
            </div>
            ${items.map(renderStagingRow).join("")}
        </div>`;
    }).join("");

    checkedIds.forEach(id => {
        const cb = document.querySelector(`.staging-checkbox[data-id="${id}"]`);
        if (cb) cb.checked = true;
    });
    updateImportSummary();
    syncBulkBar();
    // Re-apply the keyboard highlight after the DOM rebuild; do not reopen
    // the picker here — callers that just assigned a category must stay put.
    paintReviewFocus();
}

function updateImportSummary() {
    const n = stagingItems.length;
    let out = 0, inc = 0, needCat = 0;
    let minD = null, maxD = null;
    for (const item of stagingItems) {
        const a = effAmount(item);
        if (effType(item) === "income") inc += a; else out += a;
        if (effCatId(item) == null) needCat++;
        const d = effDate(item);
        if (!minD || d < minD) minD = d;
        if (!maxD || d > maxD) maxD = d;
    }
    const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    set("import-file-name", stagingMeta.filename || "Import");
    set("import-file-meta", n ? `${n} transaction${n === 1 ? "" : "s"} · ${isoToFi(minD)} – ${isoToFi(maxD)}` : "");
    set("import-sum-out", "−" + fmt(out));
    set("import-sum-in", "+" + fmt(inc));
    const rev = document.getElementById("import-sum-review");
    if (rev) {
        rev.textContent = needCat ? `${needCat} need review` : "All matched";
        rev.classList.toggle("warn", needCat > 0);
    }
    set("import-footer-note", needCat
        ? `${needCat} transaction${needCat === 1 ? "" : "s"} without a category will be saved as Other.`
        : "Confirming saves the transactions and retrains merchant rules.");
    const btn = document.getElementById("confirm-all-btn");
    if (btn) btn.textContent = `Confirm ${n} transaction${n === 1 ? "" : "s"}`;
}

// ── Import: Bulk select ─────────────────────────────────────────────
function syncBulkBar() {
    const checked = document.querySelectorAll(".staging-checkbox:checked").length;
    const total   = document.querySelectorAll(".staging-checkbox").length;
    const bar     = document.getElementById("bulk-bar");
    if (!bar) return;
    bar.classList.toggle("hidden", total === 0);
    document.getElementById("bulk-count").textContent = `${checked} of ${total} selected`;
    // keep header checkbox in sync
    const headerCb = document.getElementById("select-all-check-header");
    if (headerCb) headerCb.checked = total > 0 && checked === total;
    const topCb = document.getElementById("select-all-check");
    if (topCb) topCb.checked = total > 0 && checked === total;
}

function toggleSelectAll(checked) {
    document.querySelectorAll(".staging-checkbox").forEach(cb => cb.checked = checked);
    // keep both checkboxes in sync
    ["select-all-check", "select-all-check-header"].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.checked = checked;
    });
    syncBulkBar();
}

// Category chosen in the toolbar, waiting to be applied to the ticked rows.
let bulkCatId = null;

function populateBulkCategorySelect() {
    bulkCatId = null;
    renderBulkCatBtn();
}

function renderBulkCatBtn() {
    const btn = document.getElementById("bulk-category-btn");
    if (btn) btn.innerHTML = catChipInner(bulkCatId, "Assign category…");
}

function openBulkCatPicker(btn) {
    openCatPicker(btn, bulkCatId, cat => { bulkCatId = cat.id; renderBulkCatBtn(); });
}

function applyBulkCategory() {
    const cat = catById(bulkCatId);
    if (!cat) { toast("Pick a category first"); return; }
    const checked = [...document.querySelectorAll(".staging-checkbox:checked")];
    if (!checked.length) { toast("Select rows first"); return; }
    checked.forEach(cb => {
        const item = stagingItems.find(i => String(i.id) === String(cb.dataset.id));
        if (item) { item._selectedCatId = cat.id; item._selectedType = cat.type; }
    });
    renderStaging();
    toast(`${cat.name} applied to ${checked.length} row${checked.length === 1 ? "" : "s"}`);
}

// ── Import: Split ───────────────────────────────────────────────────
let splitVirtualCounter = -1;
let _splitCatOpts = "";   // category <option> HTML for the open split modal

function openSplitModal(itemId) {
    syncStagingFromDom();   // pick up any inline edits so the split total matches the table
    const item = stagingItems.find(i => String(i.id) === String(itemId));
    if (!item) return;

    const expenseCats = categories.filter(c => c.type === "expense");
    const currentCatId = effCatId(item);
    const catOpts = expenseCats.map(c =>
        `<option value="${c.id}" ${c.id === currentCatId ? "selected" : ""}>${escapeHtml(c.name)}</option>`
    ).join("");
    _splitCatOpts = catOpts;
    const total = item._editedAmount ?? item.amount;
    const half = (total / 2).toFixed(2);

    const html = `<div class="modal-overlay" onclick="if(event.target===this)this.remove()">
        <div class="modal" style="max-width:520px">
            <div class="modal-title">Split Transaction — <span class="money">${fmt(total)}</span></div>
            <p style="font-size:var(--text-subhead);color:var(--text-tertiary);margin-bottom:14px">${escapeHtml(item.store || "—")} &nbsp;·&nbsp; ${fmtDate(item.date)}</p>
            <div id="split-rows-wrap">
                ${splitRowHtml(0, half, catOpts)}
                ${splitRowHtml(1, half, catOpts)}
            </div>
            <div style="margin:10px 0;display:flex;justify-content:space-between;align-items:center">
                <button class="btn btn-ghost btn-sm" onclick="addSplitRow()">+ Add part</button>
                <span id="split-remaining" style="font-size:var(--text-subhead);color:var(--text-tertiary)"></span>
            </div>
            <div class="modal-actions">
                <button class="btn btn-secondary" onclick="this.closest('.modal-overlay').remove()">Cancel</button>
                <button class="btn btn-primary" onclick="confirmSplit('${item.id}', ${total})">Split</button>
            </div>
        </div>
    </div>`;
    document.body.insertAdjacentHTML("beforeend", html);
    updateSplitRemaining(total);
}

function splitRowHtml(idx, amount, catOpts) {
    return `<div class="split-row" data-split-idx="${idx}">
        <span style="font-size:var(--text-caption);color:var(--text-tertiary);width:20px;flex-shrink:0">${idx + 1}.</span>
        <input type="text" inputmode="decimal" class="form-input split-amount-input money" step="0.01" min="0.01" value="${amount}"
               style="width:110px;flex-shrink:0" oninput="onSplitAmountInput(this)">
        <select class="form-select split-cat-select" style="flex:1">${catOpts}</select>
        ${idx > 1 ? `<button class="btn-icon" data-tip="Remove this part" data-tip-delay="fast" aria-label="Remove this part" onclick="this.closest('.split-row').remove();updateSplitRemaining()">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 6L6 18M6 6l12 12"/></svg>
        </button>` : ""}
    </div>`;
}

// All split-modal lookups are scoped to the top-most overlay so a stray or
// stacked modal can never leak its inputs into this one's sums.
function topModal() {
    return [...document.querySelectorAll(".modal-overlay")].pop() || document;
}

function addSplitRow() {
    const wrap = topModal().querySelector("#split-rows-wrap");
    const idx  = wrap.querySelectorAll(".split-row").length;
    wrap.insertAdjacentHTML("beforeend", splitRowHtml(idx, "0.00", _splitCatOpts));
    updateSplitRemaining();
}

function onSplitAmountInput(input) {
    // With exactly two parts, editing one auto-fills the other with the
    // remainder so changing the ratio is a single edit. With 3+ parts the
    // "Remaining" indicator guides the user instead.
    const modal = topModal();
    const inputs = [...modal.querySelectorAll(".split-amount-input")];
    const el = modal.querySelector("#split-remaining");
    const total = parseFloat(el?.dataset.total) || 0;
    if (inputs.length === 2 && total > 0) {
        const other = inputs.find(i => i !== input);
        const v = parseAmountInput(input.value);
        if (other && v !== null) {
            other.value = Math.max(0, Math.round((total - v) * 100) / 100).toFixed(2);
        }
    }
    updateSplitRemaining();
}

function updateSplitRemaining(total) {
    const modal = topModal();
    const inputs = modal.querySelectorAll(".split-amount-input");
    const sum = [...inputs].reduce((s, i) => s + (parseAmountInput(i.value) || 0), 0);
    const el  = modal.querySelector("#split-remaining");
    if (!el) return;
    if (total !== undefined) el.dataset.total = total;
    const t = parseFloat(el.dataset.total) || 0;
    const diff = Math.round((t - sum) * 100) / 100;
    el.classList.add("money");
    el.textContent = diff === 0 ? "✓ Balanced" : `Remaining: ${fmt(diff)}`;
    el.style.color = diff === 0 ? "var(--green)" : "var(--red)";
}

function confirmSplit(itemId, totalAmount) {
    syncStagingFromDom();
    const modal = topModal();
    const inputs  = [...modal.querySelectorAll(".split-amount-input")];
    const catSels = [...modal.querySelectorAll(".split-cat-select")];

    const parts = inputs.map((inp, i) => ({
        amount: parseAmountInput(inp.value) || 0,
        category_id: parseInt(catSels[i].value),
    })).filter(p => p.amount > 0);

    const sum = parts.reduce((s, p) => s + p.amount, 0);
    if (Math.abs(sum - totalAmount) > 0.01) {
        toast(`Parts must sum to ${fmt(totalAmount)}`);
        return;
    }

    // Find the original item in stagingItems
    const origIdx = stagingItems.findIndex(i => String(i.id) === String(itemId));
    if (origIdx === -1) return;
    const orig = stagingItems[origIdx];

    // Replace original with virtual split items. syncStagingFromDom() above
    // stamped the table's full amount/category onto `orig` (_editedAmount,
    // _selectedCatId) — those must NOT leak into the parts, or every part
    // renders and confirms with the original's full amount and category.
    const fullAmount = effAmount(orig);
    const splitItems = parts.map((p, i) => ({
        ...orig,
        id: `split_${itemId}_${i}`,
        _isSplit: true,
        _stagingId: orig.id,
        _splitCategoryId: p.category_id,
        _splitOriginalAmount: fullAmount,
        _editedAmount: undefined,
        _selectedCatId: undefined,
        amount: p.amount,
        suggested_category: categories.find(c => c.id === p.category_id)?.name || "",
    }));

    stagingItems.splice(origIdx, 1, ...splitItems);
    if (modal !== document) modal.remove();
    renderStaging();
    syncBulkBar();
    toast(`Split into ${parts.length} transactions`);
}

async function confirmAllImports() {
    syncStagingFromDom();
    const items = stagingItems.map(item => {
        const type = effType(item);
        // Rows left without a category fall back to this type's "Other"
        // (the pre-redesign behaviour, now called out in the footer note).
        const catId = effCatId(item)
            || categories.find(c => c.name === "Other" && c.type === type)?.id
            || categories.find(c => c.type === type)?.id;
        const entry = {
            category_id: catId,
            type,
            store: effStore(item),
            date: effDate(item),
            amount: effAmount(item),
        };
        // ÷2 Split costs: remember the full pre-halve amount so a receipt for
        // the till total still auto-links. Category splits pass the parent
        // total the same way when the modal kept it.
        if (item._preHalveAmount != null) {
            entry.original_amount = item._preHalveAmount;
        } else if (item._isSplit && item._splitOriginalAmount != null) {
            entry.original_amount = item._splitOriginalAmount;
        }
        if (item._isSplit) entry.staging_id = item._stagingId;
        else entry.id = item.id;
        return entry;
    });

    const res = await api("/api/import/confirm", { method: "POST", body: { items, batch_id: stagingBatchId } });
    toast(res?.rules_retrained != null
        ? `All imports confirmed · ${res.rules_retrained} merchant rules retrained`
        : "All imports confirmed");
    cancelImport();
}

// "÷2 Split costs" is for a statement you share with someone: your half of the
// costs. It used to halve every row, salary included, which is not a cost and
// is not shared. It also compounded — a second click quartered the import with
// nothing on screen to say the first had landed — so it is a toggle now, and
// undoing restores the amounts exactly rather than doubling a rounded half.
let stagingHalved = false;

function halveAllAmounts() {
    syncStagingFromDom();
    const shared = stagingItems.filter(i => effType(i) === "expense");
    if (!shared.length) { toast("Nothing to split — no expenses in this import"); return; }

    if (stagingHalved) {
        shared.forEach(item => {
            if (item._preHalveAmount != null) item._editedAmount = item._preHalveAmount;
            delete item._preHalveAmount;
        });
        stagingHalved = false;
    } else {
        shared.forEach(item => {
            item._preHalveAmount = effAmount(item);
            item._editedAmount = Math.round((effAmount(item) / 2) * 100) / 100;
        });
        stagingHalved = true;
    }
    renderStaging();
    syncHalveButton();
    const kept = stagingItems.length - shared.length;
    toast(stagingHalved
        ? `Expenses halved${kept ? ` · ${kept} income row${kept === 1 ? "" : "s"} left alone` : ""}`
        : "Amounts restored");
}

function syncHalveButton() {
    const btn = document.getElementById("halve-btn");
    if (!btn) return;
    btn.classList.toggle("active-filter", stagingHalved);
    btn.textContent = stagingHalved ? "÷2 Halved — undo" : "÷2 Split costs";
}

// ── Import history ──────────────────────────────────────────────────
// import_batches was written by three code paths and read by none: an
// abandoned review disappeared with nowhere to resume from, and a finished one
// left no record of what it brought in. This is the reader.
async function loadImportHistory() {
    const card = document.getElementById("import-history");
    const list = document.getElementById("import-history-list");
    if (!card || !list) return;
    let batches;
    try {
        batches = await api("/api/import/batches");
    } catch (e) {
        card.style.display = "none";
        return;
    }
    if (!batches.length) { card.style.display = "none"; return; }
    card.style.display = "block";
    list.innerHTML = batches.map(renderImportHistoryRow).join("");
}

function renderImportHistoryRow(b) {
    const when = b.imported_at ? fmtDate(b.imported_at.slice(0, 10)) : "";
    let state, action = "", note;
    if (b.status === "pending") {
        state = `<span class="recurring-badge recurring-due">Unfinished</span>`;
        note  = `${b.staged} row${b.staged === 1 ? "" : "s"} waiting`;
        action = `<button class="import-link-btn" onclick="resumeImport(${b.id})">Resume</button>
                  <button class="import-link-btn danger" onclick="discardBatch(${b.id})">Discard</button>`;
    } else if (b.status === "undone") {
        state = `<span class="recurring-badge recurring-stopped">Undone</span>`;
        note  = "its transactions were removed";
    } else {
        state = `<span class="recurring-badge recurring-active">Imported</span>`;
        note  = b.imported
            ? `${b.imported} transaction${b.imported === 1 ? "" : "s"} · <span class="money">−${fmt(b.sum_expense)} / +${fmt(b.sum_income)}</span>`
            : "too old to undo — not linked to its transactions";
        // Only offer to take back an import we can actually identify.
        if (b.imported) {
            action = `<button class="import-link-btn danger" onclick="undoImport(${b.id}, ${b.imported})">Undo</button>`;
        }
    }
    return `<div class="import-history-row">
        <span class="ih-file" title="${escapeHtml(b.filename)}">${escapeHtml(b.filename)}</span>
        <span class="ih-when">${when}</span>
        <span class="ih-state">${state}</span>
        <span class="ih-note">${note}</span>
        <span class="ih-actions">${action}</span>
    </div>`;
}

// Pick an unfinished review back up where it was left.
async function resumeImport(batchId) {
    const data = await api(`/api/import/staging/${batchId}`);
    if (!data.items || !data.items.length) {
        toast("Nothing left to review in that import");
        loadImportHistory();
        return;
    }
    stagingMeta.filename = "Unfinished import";
    enterReview(data);
}

async function discardBatch(batchId) {
    if (!await confirmDialog({
        title: "Discard this unfinished import?",
        body: "The rows still waiting for review are thrown away. Nothing was added to your transactions.",
        confirmLabel: "Discard",
        danger: true,
    })) return;
    await api(`/api/import/batch/${batchId}`, { method: "DELETE" });
    toast("Unfinished import discarded");
    loadImportHistory();
}

async function undoImport(batchId, count) {
    if (!await confirmDialog({
        title: `Remove ${count} transaction${count === 1 ? "" : "s"}?`,
        body: "This import added them. Removing them cannot be undone.",
        confirmLabel: "Remove",
        danger: true,
    })) return;
    const res = await api(`/api/import/batch/${batchId}/undo`, { method: "POST" });
    toast(`${res.removed} transaction${res.removed === 1 ? "" : "s"} removed`);
    if (typeof refreshReceiptsAttention === "function") {
        await refreshReceiptsAttention();
    }
    loadImportHistory();
}

// Cancel means cancel. Without this the batch and its staged rows outlived the
// screen that made them: nothing reads them back, nothing cleans them up, and
// they pile up unseen. confirmAllImports() deliberately does NOT come through
// here — a confirmed batch is the record of what was imported.
async function discardImport() {
    const id = stagingBatchId;
    // Hide the review first, but do not start the history read yet. If
    // cancelImport() starts it before DELETE finishes, the old pending batch
    // can win the race and remain visible until the user navigates away.
    cancelImport(false);
    if (id == null) {
        loadBankStatus();
        loadImportHistory();
        return;
    }
    try {
        await api(`/api/import/batch/${id}`, { method: "DELETE" });
        toast("Unfinished import discarded");
    } catch (e) {
        // The rows are already off the screen; a failed cleanup is not worth
        // dragging the user back into a review they asked to leave.
        console.warn("Could not discard import batch", id, e);
    }
    loadBankStatus();
    loadImportHistory();
}

function cancelImport(refreshHistory = true) {
    stagingBatchId = null;
    stagingItems = [];
    stagingMeta = { filename: "" };
    clearReviewFocus();
    closeCatPicker();
    document.getElementById("import-upload").style.display = "block";
    document.getElementById("import-review").style.display = "none";
    const bar = document.getElementById("bulk-bar");
    if (bar) bar.classList.add("hidden");
    csvInput.value = "";
    // Restore the bank card (enterReview hid it) to its state-driven view.
    if (refreshHistory) {
        loadBankStatus();
        // Leaving a review always changes the history: a batch was just
        // confirmed, discarded, or left unfinished.
        loadImportHistory();
    }
}

async function removeStagingItem(id) {
    syncStagingFromDom();
    const item = stagingItems.find(i => String(i.id) === String(id));
    // only hit the API for real DB ids (not virtual split items)
    if (item && !item._isSplit) {
        await api(`/api/import/staging/${id}`, { method: "DELETE" });
    }
    stagingItems = stagingItems.filter(i => String(i.id) !== String(id));
    renderStaging();
    syncBulkBar();
}
