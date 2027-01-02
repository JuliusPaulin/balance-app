// Receipts — upload photos/PDF/CSV, review line items, link to bank rows.

let receiptsCache = [];

async function loadReceipts() {
    const status = await api("/api/receipts/ocr-status").catch(() => null);
    const hint = document.getElementById("receipt-ocr-hint");
    if (hint && status) {
        hint.textContent = status.vision_available
            ? "jpg, png, heic, PDF or CSV — OCR runs on this Mac"
            : "CSV or pasted text here; photo OCR needs macOS Vision";
    }
    receiptsCache = await api("/api/receipts");
    renderReceiptsList();
}

function renderReceiptsList() {
    const root = document.getElementById("receipts-list");
    if (!root) return;
    if (!receiptsCache.length) {
        root.innerHTML = `<p class="hint" id="receipts-empty">No receipts yet.</p>`;
        return;
    }
    root.innerHTML = receiptsCache.map(r => {
        const status = receiptStatusLabel(r);
        const total = r.total != null ? fmt2(r.total) : "—";
        const date = r.receipt_date ? isoToFi(r.receipt_date) : "No date";
        const merchant = escapeHtml(r.merchant || "Receipt");
        const n = (r.items || []).length;
        return `<button type="button" class="receipt-row" onclick="openReceiptDetail(${r.id})">
            <div class="receipt-row-main">
                <div class="receipt-row-title">${merchant}</div>
                <div class="receipt-row-meta">${date} · ${n} item${n === 1 ? "" : "s"} · ${escapeHtml(status)}</div>
            </div>
            <div class="receipt-row-total money">${total}</div>
        </button>`;
    }).join("");
}

function receiptStatusLabel(r) {
    if (r.match_status === "auto" || r.match_status === "manual") {
        const store = r.transaction?.store;
        return store ? `Linked · ${store}` : "Linked";
    }
    if (r.match_status === "ambiguous") return "Pick a match";
    return "Unmatched";
}

function initReceiptUpload() {
    const zone = document.getElementById("receipt-drop-zone");
    const input = document.getElementById("receipt-input");
    if (!zone || !input || zone.dataset.ready) return;
    zone.dataset.ready = "1";
    zone.addEventListener("click", () => input.click());
    zone.addEventListener("dragover", e => {
        e.preventDefault();
        zone.classList.add("drag-over");
    });
    zone.addEventListener("dragleave", () => zone.classList.remove("drag-over"));
    zone.addEventListener("drop", e => {
        e.preventDefault();
        zone.classList.remove("drag-over");
        const file = e.dataTransfer?.files?.[0];
        if (file) uploadReceiptFile(file);
    });
    input.addEventListener("change", () => {
        const file = input.files?.[0];
        if (file) uploadReceiptFile(file);
        input.value = "";
    });
}

async function uploadReceiptFile(file) {
    const fd = new FormData();
    fd.append("file", file);
    try {
        const res = await fetch("/api/receipts/upload", {
            method: "POST",
            body: fd,
            headers: csrfTokenCache ? { "X-CSRFToken": csrfTokenCache } : {},
            credentials: "same-origin",
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new ApiError(data.error || "Upload failed", res.status, data);
        await loadReceipts();
        await refreshReceiptsAttention();
        openReceiptDetail(data.id, data);
        if (data.match_status === "auto") toast("Receipt added and linked");
        else if (data.match_status === "ambiguous") toast("Receipt added — pick the matching charge");
        else toast("Receipt added");
    } catch (e) {
        toast(e.message || "Upload failed");
    }
}

function receiptOriginalBlock(r) {
    if (r.has_original) {
        const name = escapeHtml(r.source_filename || "Original");
        const kind = r.source_type || "file";
        let preview = "";
        if (kind === "image") {
            preview = `<button type="button" class="receipt-original-thumb" onclick="openReceiptOriginal(${r.id}, 'image')" title="Open full size">
                <img src="/api/receipts/${r.id}/file" alt="${name}">
            </button>`;
        } else if (kind === "pdf") {
            preview = `<button type="button" class="receipt-original-doc" onclick="openReceiptOriginal(${r.id}, 'pdf')">
                <span class="receipt-original-doc-label">PDF</span>
                <span class="receipt-original-doc-name">${name}</span>
            </button>`;
        } else {
            preview = `<button type="button" class="receipt-original-doc" onclick="openReceiptOriginal(${r.id}, '${escapeHtml(kind)}')">
                <span class="receipt-original-doc-label">${escapeHtml(String(kind).toUpperCase())}</span>
                <span class="receipt-original-doc-name">${name}</span>
            </button>`;
        }
        return `<div class="receipt-original">
            <div class="receipt-original-label">Original</div>
            ${preview}
            <div class="receipt-original-actions">
                <button type="button" class="btn btn-secondary btn-sm" onclick="saveReceiptOriginal(${r.id})">Save original…</button>
                <button type="button" class="btn btn-secondary btn-sm" onclick="revealReceiptOriginal(${r.id})">Show in Finder</button>
            </div>
        </div>`;
    }
    if (r.original_missing || (r.source_type && r.source_type !== "text")) {
        return `<div class="receipt-original missing">
            <div class="receipt-original-label">Original</div>
            <p class="hint" style="margin:0">Original not saved</p>
        </div>`;
    }
    return "";
}

async function openReceiptDetail(id, preloaded) {
    const r = preloaded || await api(`/api/receipts/${id}`);
    const items = (r.items || []).map(it => `
        <div class="receipt-item-row">
            <div class="receipt-item-name">${escapeHtml(it.name)}</div>
            <div class="receipt-item-qty">${it.quantity != null ? String(it.quantity).replace(".", ",") : ""}</div>
            <div class="receipt-item-price money">${fmt2(it.total_price)}</div>
        </div>`).join("") || `<p class="hint">No line items parsed.</p>`;

    const candidates = r.candidates || [];
    let matchBlock = "";
    if (r.transaction) {
        matchBlock = `<div class="receipt-match linked">
            <div class="receipt-match-label">Linked transaction</div>
            <div>${escapeHtml(r.transaction.store)} · ${isoToFi(r.transaction.date)} · <span class="money">${fmt2(r.transaction.amount)}</span></div>
            <button class="btn btn-secondary btn-sm mt-2" onclick="unlinkReceipt(${r.id})">Unlink</button>
        </div>`;
    } else if (candidates.length) {
        matchBlock = `<div class="receipt-match">
            <div class="receipt-match-label">${candidates.length === 1 ? "Suggested match" : "Several charges fit — pick one"}</div>
            ${candidates.map(c => `
                <button type="button" class="receipt-candidate" onclick="linkReceipt(${r.id}, ${c.id})">
                    <span>${escapeHtml(c.store)}</span>
                    <span>${isoToFi(c.date)}</span>
                    <span class="money">${fmt2(c.amount)}</span>
                </button>`).join("")}
        </div>`;
    } else {
        matchBlock = `<div class="receipt-match">
            <div class="receipt-match-label">No matching bank charge</div>
            <p class="hint">Matched on amount and date only (±3 days). Link manually once the transaction is imported.</p>
            <button class="btn btn-secondary btn-sm" onclick="pickReceiptLink(${r.id})">Find transaction…</button>
        </div>`;
    }

    const html = `<div class="modal-overlay" onclick="if(event.target===this)this.remove()">
        <div class="modal modal-receipt">
            <div class="modal-title">${escapeHtml(r.merchant || "Receipt")}</div>
            <div class="receipt-detail-meta">
                <span>${r.receipt_date ? isoToFi(r.receipt_date) : "No date"}</span>
                <span class="money">${r.total != null ? fmt2(r.total) : "—"}</span>
            </div>
            ${receiptOriginalBlock(r)}
            <div class="receipt-items">${items}</div>
            ${matchBlock}
            <div class="modal-actions">
                <button class="btn btn-secondary" style="color:var(--red)" onclick="deleteReceipt(${r.id})">Delete</button>
                <div style="flex:1"></div>
                <button class="btn btn-secondary" onclick="closeTopOverlay()">Close</button>
            </div>
        </div>
    </div>`;
    document.body.insertAdjacentHTML("beforeend", html);
}

function openReceiptOriginal(rid, sourceType) {
    const url = `/api/receipts/${rid}/file`;
    if (sourceType && sourceType !== "image") {
        window.open(url, "_blank");
        return;
    }
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay receipt-original-viewer";
    overlay.onclick = (ev) => { if (ev.target === overlay) overlay.remove(); };
    overlay.innerHTML = `<div class="receipt-original-full">
        <img src="${url}" alt="Receipt original" onclick="event.stopPropagation()">
        <button type="button" class="btn btn-secondary btn-sm" onclick="this.closest('.modal-overlay').remove()">Close</button>
    </div>`;
    document.body.appendChild(overlay);
}

function saveReceiptOriginal(rid) {
    // Attachment download — the browser / WebKit Save panel, not a new tab.
    const a = document.createElement("a");
    a.href = `/api/receipts/${rid}/file?download=1`;
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
}

async function revealReceiptOriginal(rid) {
    try {
        await api(`/api/receipts/${rid}/reveal`, { method: "POST", body: "{}" });
    } catch (e) {
        toast(e.message || "Could not show in Finder");
    }
}

async function linkReceipt(rid, tid) {
    await api(`/api/receipts/${rid}/link`, {
        method: "POST",
        body: { transaction_id: tid },
    });
    closeTopOverlay();
    await loadReceipts();
    await refreshReceiptsAttention();
    openReceiptDetail(rid);
    toast("Linked");
}

async function unlinkReceipt(rid) {
    await api(`/api/receipts/${rid}/link`, {
        method: "POST",
        body: { transaction_id: null },
    });
    closeTopOverlay();
    await loadReceipts();
    await refreshReceiptsAttention();
    openReceiptDetail(rid);
    toast("Unlinked");
}

async function deleteReceipt(rid) {
    if (!await confirmDialog({
        title: "Delete this receipt?",
        body: "Line items and the stored original are removed. The bank transaction is left alone.",
        confirmLabel: "Delete",
        danger: true,
    })) return;
    await api(`/api/receipts/${rid}`, { method: "DELETE" });
    closeTopOverlay();
    await loadReceipts();
    await refreshReceiptsAttention();
    toast("Receipt deleted");
}

const RECEIPT_PICKER_DAY_WINDOW = 14;
let receiptPicker = null;

function closeReceiptLinkPicker() {
    const overlay = document.getElementById("receipt-link-picker");
    if (overlay) overlay.remove();
    receiptPicker = null;
}

function receiptPickerNorm(s) {
    return String(s || "")
        .toLowerCase()
        .replace(/[^\p{L}\p{N}\s]/gu, " ")
        .replace(/\s+/g, " ")
        .trim();
}

function receiptPickerStoreScore(merchant, store) {
    const a = receiptPickerNorm(merchant);
    const b = receiptPickerNorm(store);
    if (!a || !b) return 0;
    if (a === b) return 3;
    if (a.includes(b) || b.includes(a)) return 2;
    const ta = new Set(a.split(" "));
    const tb = b.split(" ");
    const hit = tb.filter(tok => ta.has(tok)).length;
    return hit / Math.max(ta.size, tb.length, 1);
}

function receiptPickerDaysApart(isoA, isoB) {
    if (!isoA || !isoB) return Infinity;
    const a = Date.parse(isoA + "T00:00:00");
    const b = Date.parse(isoB + "T00:00:00");
    if (Number.isNaN(a) || Number.isNaN(b)) return Infinity;
    return Math.abs(Math.round((a - b) / 86400000));
}

function receiptPickerShiftDate(iso, days) {
    const d = new Date(iso + "T00:00:00");
    if (Number.isNaN(d.getTime())) return null;
    d.setDate(d.getDate() + days);
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
}

function receiptPickerCents(amount) {
    const n = Number(amount);
    if (!Number.isFinite(n)) return null;
    return Math.round(n * 100);
}

function receiptPickerTxAmount(t) {
    return t.original_amount != null ? t.original_amount : t.amount;
}

async function fetchReceiptPickerExpenses() {
    const items = [];
    const perPage = 200;
    for (let page = 1; page <= 50; page++) {
        const data = await api(
            `/api/transactions?type=expense&sort=date&dir=desc&page=${page}&per_page=${perPage}`
        );
        const batch = data.items || [];
        items.push(...batch);
        const total = data.total ?? items.length;
        if (!batch.length || items.length >= total || batch.length < perPage) break;
    }
    return items;
}

function receiptPickerVisibleRows() {
    if (!receiptPicker) return [];
    const { receipt, expenses, query, dateWindow, sameAmount } = receiptPicker;
    const q = (query || "").trim();
    const qNorm = receiptPickerNorm(q);
    const qAmount = q ? parseAmountInput(q) : null;
    const qCents = qAmount != null ? receiptPickerCents(qAmount) : null;
    const receiptCents = receipt.total != null ? receiptPickerCents(receipt.total) : null;
    const from = dateWindow && receipt.receipt_date
        ? receiptPickerShiftDate(receipt.receipt_date, -RECEIPT_PICKER_DAY_WINDOW)
        : null;
    const to = dateWindow && receipt.receipt_date
        ? receiptPickerShiftDate(receipt.receipt_date, RECEIPT_PICKER_DAY_WINDOW)
        : null;

    const rows = expenses.filter(t => {
        if (from && to && (t.date < from || t.date > to)) return false;
        if (sameAmount && receiptCents != null) {
            const cents = receiptPickerCents(receiptPickerTxAmount(t));
            if (cents !== receiptCents) return false;
        }
        if (!q) return true;
        const store = receiptPickerNorm(t.store);
        const dateFi = t.date ? isoToFi(t.date) : "";
        const amountText = fmt2(t.amount);
        const origText = t.original_amount != null ? fmt2(t.original_amount) : "";
        if (qNorm && store.includes(qNorm)) return true;
        if (t.date && (t.date.includes(q) || dateFi.includes(q))) return true;
        if (amountText.toLowerCase().includes(q.toLowerCase())) return true;
        if (origText && origText.toLowerCase().includes(q.toLowerCase())) return true;
        if (qCents != null) {
            if (receiptPickerCents(t.amount) === qCents) return true;
            if (t.original_amount != null && receiptPickerCents(t.original_amount) === qCents) return true;
        }
        return false;
    });

    rows.sort((a, b) => {
        const da = receiptPickerDaysApart(receipt.receipt_date, a.date);
        const db = receiptPickerDaysApart(receipt.receipt_date, b.date);
        if (da !== db) return da - db;
        const sa = receiptPickerStoreScore(receipt.merchant, a.store);
        const sb = receiptPickerStoreScore(receipt.merchant, b.store);
        if (sa !== sb) return sb - sa;
        return (b.date || "").localeCompare(a.date || "") || (b.id - a.id);
    });
    return rows;
}

function renderReceiptPickerList() {
    if (!receiptPicker) return;
    const list = document.getElementById("receipt-picker-list");
    if (!list) return;
    const rows = receiptPickerVisibleRows();
    receiptPicker.rows = rows;
    if (receiptPicker.highlight >= rows.length) receiptPicker.highlight = Math.max(0, rows.length - 1);
    if (!rows.length) {
        const empty = receiptPicker.expenses.length
            ? "No transactions match these filters."
            : "No expenses yet.";
        list.innerHTML = `<p class="hint receipt-picker-empty">${empty}</p>`;
        return;
    }
    list.innerHTML = rows.map((t, i) => `
        <button type="button" class="receipt-candidate${i === receiptPicker.highlight ? " is-highlighted" : ""}"
            data-tid="${t.id}" data-index="${i}"
            onclick="chooseReceiptPickerRow(${receiptPicker.receipt.id}, ${t.id})">
            <span>${escapeHtml(t.store)}</span>
            <span>${isoToFi(t.date)}</span>
            <span class="money">${fmt2(t.amount)}</span>
        </button>`).join("");
    const active = list.querySelector(".receipt-candidate.is-highlighted");
    if (active) active.scrollIntoView({ block: "nearest" });
}

function setReceiptPickerHighlight(index) {
    if (!receiptPicker || !receiptPicker.rows.length) return;
    const next = Math.max(0, Math.min(index, receiptPicker.rows.length - 1));
    receiptPicker.highlight = next;
    const list = document.getElementById("receipt-picker-list");
    if (!list) return;
    list.querySelectorAll(".receipt-candidate").forEach((el, i) => {
        el.classList.toggle("is-highlighted", i === next);
    });
    const active = list.querySelector(".receipt-candidate.is-highlighted");
    if (active) active.scrollIntoView({ block: "nearest" });
}

function onReceiptPickerQuery(value) {
    if (!receiptPicker) return;
    receiptPicker.query = value;
    receiptPicker.highlight = 0;
    renderReceiptPickerList();
}

function toggleReceiptPickerDateWindow() {
    if (!receiptPicker || !receiptPicker.receipt.receipt_date) return;
    receiptPicker.dateWindow = !receiptPicker.dateWindow;
    receiptPicker.highlight = 0;
    const btn = document.getElementById("receipt-picker-date-window");
    if (btn) {
        btn.classList.toggle("active", receiptPicker.dateWindow);
        btn.setAttribute("aria-pressed", receiptPicker.dateWindow ? "true" : "false");
    }
    renderReceiptPickerList();
}

function toggleReceiptPickerSameAmount() {
    if (!receiptPicker || receiptPicker.receipt.total == null) return;
    receiptPicker.sameAmount = !receiptPicker.sameAmount;
    receiptPicker.highlight = 0;
    const btn = document.getElementById("receipt-picker-same-amount");
    if (btn) {
        btn.classList.toggle("active", receiptPicker.sameAmount);
        btn.setAttribute("aria-pressed", receiptPicker.sameAmount ? "true" : "false");
    }
    renderReceiptPickerList();
}

function onReceiptPickerKey(e) {
    if (!receiptPicker) return;
    if (e.key === "ArrowDown") {
        e.preventDefault();
        setReceiptPickerHighlight(receiptPicker.highlight + 1);
    } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setReceiptPickerHighlight(receiptPicker.highlight - 1);
    } else if (e.key === "Enter") {
        const row = receiptPicker.rows[receiptPicker.highlight];
        if (!row) return;
        e.preventDefault();
        chooseReceiptPickerRow(receiptPicker.receipt.id, row.id);
    }
}

async function chooseReceiptPickerRow(rid, tid) {
    closeReceiptLinkPicker();
    await linkReceipt(rid, tid);
}

async function pickReceiptLink(rid) {
    const receipt = await api(`/api/receipts/${rid}`);
    const expenses = await fetchReceiptPickerExpenses();
    closeReceiptLinkPicker();
    receiptPicker = {
        receipt,
        expenses,
        query: "",
        dateWindow: !!receipt.receipt_date,
        sameAmount: false,
        highlight: 0,
        rows: [],
    };

    const merchant = escapeHtml(receipt.merchant || "Receipt");
    const dateLabel = receipt.receipt_date ? isoToFi(receipt.receipt_date) : "No date";
    const totalLabel = receipt.total != null ? fmt2(receipt.total) : "—";
    const dateDisabled = receipt.receipt_date ? "" : " disabled";
    const amountDisabled = receipt.total != null ? "" : " disabled";
    const datePressed = receipt.receipt_date ? "true" : "false";

    const html = `<div class="modal-overlay" id="receipt-link-picker" data-close="closeReceiptLinkPicker"
            onclick="if(event.target===this)closeReceiptLinkPicker()">
        <div class="modal modal-receipt-picker" role="dialog" aria-modal="true" aria-labelledby="receipt-picker-title"
             onkeydown="onReceiptPickerKey(event)">
            <div class="receipt-picker-header">
                <div class="modal-title" id="receipt-picker-title">Link to a transaction</div>
                <div class="receipt-detail-meta">
                    <span>${merchant}</span>
                    <span>${dateLabel}</span>
                    <span class="money">${totalLabel}</span>
                </div>
                <input type="search" class="form-input" id="receipt-picker-search"
                    placeholder="Search store, amount, or date"
                    autocomplete="off" spellcheck="false"
                    oninput="onReceiptPickerQuery(this.value)">
                <div class="receipt-picker-filters">
                    <button type="button" class="btn btn-secondary btn-sm${receipt.receipt_date ? " active" : ""}"
                        id="receipt-picker-date-window" aria-pressed="${datePressed}"${dateDisabled}
                        onclick="toggleReceiptPickerDateWindow()">±${RECEIPT_PICKER_DAY_WINDOW} days</button>
                    <button type="button" class="btn btn-secondary btn-sm" id="receipt-picker-same-amount"
                        aria-pressed="false"${amountDisabled}
                        onclick="toggleReceiptPickerSameAmount()">Same amount</button>
                </div>
            </div>
            <div class="receipt-picker-list" id="receipt-picker-list"></div>
            <div class="modal-actions receipt-picker-footer">
                <button type="button" class="btn btn-secondary" onclick="closeReceiptLinkPicker()">Cancel</button>
            </div>
        </div>
    </div>`;
    document.body.insertAdjacentHTML("beforeend", html);
    renderReceiptPickerList();
    const search = document.getElementById("receipt-picker-search");
    if (search) search.focus();
}

document.addEventListener("DOMContentLoaded", initReceiptUpload);
initReceiptUpload();

// ── Receipt originals (local store) ─────────────────────────────────

function formatReceiptBytes(n) {
    const bytes = Number(n) || 0;
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0)} MB`;
}

async function loadReceiptOriginalsSettings() {
    const statsEl = document.getElementById("receipt-originals-stats");
    const pathEl = document.getElementById("receipt-originals-path");
    if (!statsEl) return;
    try {
        const data = await api("/api/receipts/storage");
        const n = data.file_count || 0;
        const size = formatReceiptBytes(data.bytes || 0);
        statsEl.textContent = n
            ? `${n} file${n === 1 ? "" : "s"} · ${size} on this Mac`
            : "No originals stored yet.";
        if (pathEl) {
            pathEl.hidden = !data.path;
            pathEl.textContent = data.path || "";
        }
    } catch (_) {
        statsEl.textContent = "Could not read original storage.";
        if (pathEl) pathEl.hidden = true;
    }
}

// ── iPhone inbox (iCloud Drive) ─────────────────────────────────────

let iphoneInboxState = null;
let receiptsAttention = { needs_choice: 0 };
let iphoneInboxPollTimer = null;
let iphoneInboxLoadGen = 0;
const IPHONE_INBOX_POLL_MS = 10000;

async function refreshReceiptsAttention() {
    // Live unlinked-receipt count — what the sidebar badge shows.
    try {
        const data = await api("/api/receipts/attention");
        receiptsAttention = {
            needs_choice: data?.needs_choice || 0,
            imported_today: data?.imported_today || 0,
            failed_count: data?.failed_count || 0,
        };
        if (iphoneInboxState) {
            iphoneInboxState.needs_choice = receiptsAttention.needs_choice;
            iphoneInboxState.imported_today = receiptsAttention.imported_today;
            iphoneInboxState.failed_count = receiptsAttention.failed_count;
        }
    } catch (_) {
        receiptsAttention = { needs_choice: 0 };
    }
    updateReceiptsInboxBadge();
}

async function loadIphoneInboxSettings() {
    const gen = ++iphoneInboxLoadGen;
    try {
        const data = await api("/api/receipts/inbox");
        // A newer load or a save landed while this GET was in flight — drop it.
        if (gen !== iphoneInboxLoadGen) return;
        iphoneInboxState = data;
        receiptsAttention = {
            needs_choice: data?.needs_choice || 0,
            imported_today: data?.imported_today || 0,
            failed_count: data?.failed_count || 0,
        };
    } catch (e) {
        if (gen !== iphoneInboxLoadGen) return;
        iphoneInboxState = null;
    }
    renderIphoneInboxSettings();
    updateReceiptsInboxBadge();
    scheduleIphoneInboxPoll();
}

function renderIphoneInboxSettings() {
    const toggle = document.getElementById("iphone-inbox-enabled");
    const actions = document.getElementById("iphone-inbox-actions");
    const pathEl = document.getElementById("iphone-inbox-path");
    const hint = document.getElementById("iphone-inbox-hint");
    const urlInput = document.getElementById("iphone-shortcut-url");
    const retryBtn = document.getElementById("iphone-inbox-retry-failed");
    if (!toggle) return;
    const enabled = !!iphoneInboxState?.enabled;
    toggle.checked = enabled;
    if (actions) actions.hidden = !enabled;
    if (retryBtn) {
        const failedN = (iphoneInboxState?.failed_files || 0)
            + (iphoneInboxState?.failed_count || 0);
        retryBtn.hidden = !enabled || failedN <= 0;
    }
    if (pathEl) {
        pathEl.hidden = !enabled;
        const paths = (iphoneInboxState?.inbox_paths || []).filter(Boolean);
        if (enabled && paths.length > 1) {
            pathEl.textContent = `Watching ${paths.length} folders (Shortcuts + iCloud Drive)`;
        } else if (enabled && iphoneInboxState?.inbox_path) {
            pathEl.textContent = `Watching ${iphoneInboxState.inbox_path}`;
        } else {
            pathEl.textContent = "";
        }
    }
    if (hint) {
        if (!enabled) {
            hint.textContent = "Off by default. Manual import on the Receipts page stays as it is.";
        } else if (iphoneInboxState?.needs_choice > 0) {
            hint.textContent = `${iphoneInboxState.needs_choice} receipt${iphoneInboxState.needs_choice === 1 ? "" : "s"} need a match — open Receipts.`;
        } else if ((iphoneInboxState?.failed_files || 0) > 0
                   || (iphoneInboxState?.failed_count || 0) > 0) {
            hint.textContent = "Some receipts failed — Retry failed re-runs them after a fix.";
        } else if (iphoneInboxState?.imported_today > 0) {
            hint.textContent = `${iphoneInboxState.imported_today} imported from the inbox today.`;
        } else {
            hint.textContent = "Watching Balance Inbox (Shortcuts share folder + iCloud Drive).";
        }
    }
    if (urlInput && document.activeElement !== urlInput) {
        urlInput.value = iphoneInboxState?.shortcut_url || "";
    }
    renderIphoneShortcutQr(iphoneInboxState?.shortcut_url || "");
}

async function saveIphoneInboxEnabled(el) {
    const enabled = !!el.checked;
    // Invalidate in-flight GETs so they cannot paint the old off state over this.
    const gen = ++iphoneInboxLoadGen;
    try {
        const data = await api("/api/receipts/inbox", {
            method: "PUT",
            body: { enabled },
        });
        if (gen !== iphoneInboxLoadGen) return;
        iphoneInboxState = data;
        renderIphoneInboxSettings();
        updateReceiptsInboxBadge();
        if (enabled) {
            toast("iPhone inbox on — set up the Shortcut next");
            openIphoneInboxGuide();
        } else {
            toast("iPhone inbox off");
        }
        scheduleIphoneInboxPoll();
    } catch (e) {
        if (gen === iphoneInboxLoadGen) el.checked = !enabled;
        toast(e.message || "Could not save");
    }
}

async function saveIphoneShortcutUrl() {
    const input = document.getElementById("iphone-shortcut-url");
    const url = (input?.value || "").trim();
    const gen = ++iphoneInboxLoadGen;
    try {
        const data = await api("/api/receipts/inbox", {
            method: "PUT",
            body: { shortcut_url: url },
        });
        if (gen !== iphoneInboxLoadGen) return;
        iphoneInboxState = data;
        renderIphoneInboxSettings();
        toast(url ? "Shortcut link saved" : "Shortcut link cleared");
    } catch (e) {
        toast(e.message || "Could not save link");
    }
}

async function revealIphoneInbox() {
    try {
        await api("/api/receipts/inbox/reveal", { method: "POST", body: "{}" });
    } catch (e) {
        toast(e.message || "Could not open the folder");
    }
}

async function scanIphoneInbox() {
    try {
        const data = await api("/api/receipts/inbox/scan", {
            method: "POST", body: "{}",
        });
        iphoneInboxState = data;
        receiptsAttention = {
            needs_choice: data?.needs_choice || 0,
            imported_today: data?.imported_today || 0,
            failed_count: data?.failed_count || 0,
        };
        renderIphoneInboxSettings();
        updateReceiptsInboxBadge();
        const n = (data.results || []).filter(r => r.status === "imported").length;
        if (n) {
            toast(`Imported ${n} receipt${n === 1 ? "" : "s"}`);
            if (document.getElementById("page-receipts")?.classList.contains("active")) {
                loadReceipts();
            }
        } else {
            toast("Inbox is empty");
        }
    } catch (e) {
        toast(e.message || "Scan failed");
    }
}

async function retryFailedIphoneInbox() {
    try {
        const data = await api("/api/receipts/inbox/retry-failed", {
            method: "POST", body: "{}",
        });
        iphoneInboxState = data;
        receiptsAttention = {
            needs_choice: data?.needs_choice || 0,
            imported_today: data?.imported_today || 0,
            failed_count: data?.failed_count || 0,
        };
        renderIphoneInboxSettings();
        updateReceiptsInboxBadge();
        const results = data.results || [];
        const n = results.filter(r => r.status === "imported").length;
        const failed = results.filter(r => r.status === "failed").length;
        if (n) {
            toast(`Retried — imported ${n}`);
            if (document.getElementById("page-receipts")?.classList.contains("active")) {
                loadReceipts();
            }
        } else if (failed) {
            toast(`Still failing (${failed})`);
        } else {
            toast("Nothing to retry");
        }
    } catch (e) {
        toast(e.message || "Retry failed");
    }
}

let iphoneHowIndex = 0;
let iphoneHowTimer = null;
const IPHONE_HOW_COUNT = 4;
const IPHONE_HOW_MS = 3400;

function openIphoneInboxGuide() {
    const el = document.getElementById("iphone-inbox-guide");
    if (!el) return;
    el.style.display = "flex";
    setIphoneSetupStatus("");
    for (const id of ["iphone-guide-manual", "iphone-guide-more"]) {
        const fold = document.getElementById(id);
        if (fold) fold.open = false;
    }
    renderIphoneInboxSettings();
    iphoneHowGo(0);
    startIphoneHowCarousel();
}

function closeIphoneInboxGuide() {
    stopIphoneHowCarousel();
    const el = document.getElementById("iphone-inbox-guide");
    if (el) el.style.display = "none";
}

function iphoneHowGo(index) {
    const n = ((index % IPHONE_HOW_COUNT) + IPHONE_HOW_COUNT) % IPHONE_HOW_COUNT;
    iphoneHowIndex = n;
    const slides = document.querySelectorAll("#iphone-how-viewport .iphone-how-slide");
    slides.forEach((slide) => {
        const i = Number(slide.dataset.how);
        const on = i === n;
        slide.classList.toggle("is-active", on);
        slide.hidden = !on;
    });
    const dots = document.querySelectorAll("#iphone-how-dots .iphone-how-dot");
    dots.forEach((dot, i) => {
        const on = i === n;
        dot.classList.toggle("is-active", on);
        dot.setAttribute("aria-selected", on ? "true" : "false");
    });
}

function iphoneHowStep(delta) {
    iphoneHowGo(iphoneHowIndex + delta);
    startIphoneHowCarousel(); // reset timer after manual move
}

function startIphoneHowCarousel() {
    stopIphoneHowCarousel();
    const root = document.getElementById("iphone-how");
    if (!root) return;
    if (!root.dataset.howHoverBound) {
        root.dataset.howHoverBound = "1";
        root.addEventListener("mouseenter", stopIphoneHowCarousel);
        root.addEventListener("mouseleave", startIphoneHowCarousel);
        root.addEventListener("focusin", stopIphoneHowCarousel);
        root.addEventListener("focusout", (ev) => {
            if (!root.contains(ev.relatedTarget)) startIphoneHowCarousel();
        });
    }
    iphoneHowTimer = setInterval(() => {
        // Pause while the guide is hidden or the tab is in the background.
        const guide = document.getElementById("iphone-inbox-guide");
        if (!guide || guide.style.display === "none" || document.hidden) return;
        iphoneHowGo(iphoneHowIndex + 1);
    }, IPHONE_HOW_MS);
}

function stopIphoneHowCarousel() {
    if (iphoneHowTimer) {
        clearInterval(iphoneHowTimer);
        iphoneHowTimer = null;
    }
}

function setIphoneSetupStatus(message, { error = false } = {}) {
    const status = document.getElementById("iphone-setup-shortcut-status");
    if (!status) return;
    if (!message) {
        status.hidden = true;
        status.textContent = "";
        status.classList.remove("is-error", "is-ok");
        return;
    }
    status.hidden = false;
    status.textContent = message;
    status.classList.toggle("is-error", !!error);
    status.classList.toggle("is-ok", !error);
}

function expandIphoneManualSetup() {
    const manual = document.getElementById("iphone-guide-manual");
    if (manual) {
        manual.open = true;
        try { manual.scrollIntoView({ block: "nearest", behavior: "smooth" }); } catch (_) {}
    }
}

async function setupIphoneShortcut() {
    const btn = document.getElementById("iphone-setup-shortcut-btn");
    if (btn) btn.disabled = true;
    setIphoneSetupStatus("Signing the Shortcut on this Mac…");
    try {
        const data = await api("/api/receipts/inbox/setup-shortcut", {
            method: "POST",
            body: {},
        });
        setIphoneSetupStatus(
            data.message
            || "Shortcuts should ask you to Add Shortcut. Then share a receipt on the iPhone."
        );
        toast("Add Shortcut in the Shortcuts sheet");
    } catch (e) {
        const msg = e.message || "Could not set up the Shortcut";
        setIphoneSetupStatus(msg, { error: true });
        expandIphoneManualSetup();
        toast(msg);
    } finally {
        if (btn) btn.disabled = false;
    }
}

function renderIphoneShortcutQr(url) {
    const wrap = document.getElementById("iphone-guide-qr-wrap");
    const host = document.getElementById("iphone-guide-qr");
    const link = document.getElementById("iphone-guide-open-link");
    if (!wrap || !host) return;
    host.innerHTML = "";
    if (!url) {
        wrap.hidden = true;
        return;
    }
    wrap.hidden = false;
    if (link) {
        link.href = url;
        link.textContent = "Open on iPhone";
    }
    if (typeof QRCode === "function") {
        try {
            // qrcodejs clears and draws into the host element.
            // eslint-disable-next-line no-new
            new QRCode(host, {
                text: url,
                width: 168,
                height: 168,
                correctLevel: QRCode.CorrectLevel.M,
            });
        } catch (e) {
            host.textContent = url;
        }
    } else {
        host.textContent = url;
    }
}

function updateReceiptsInboxBadge() {
    const badge = document.getElementById("receipts-inbox-badge");
    if (!badge) return;
    // Only existing receipts that are not linked. Pending inbox files are not
    // receipts yet; counting them left a badge up after Julius deleted the row.
    const n = receiptsAttention?.needs_choice
        ?? iphoneInboxState?.needs_choice
        ?? 0;
    if (n > 0) {
        badge.hidden = false;
        badge.textContent = String(n);
    } else {
        badge.hidden = true;
    }
}

function scheduleIphoneInboxPoll() {
    if (iphoneInboxPollTimer) clearInterval(iphoneInboxPollTimer);
    iphoneInboxPollTimer = null;
    if (!iphoneInboxState?.enabled) return;
    iphoneInboxPollTimer = setInterval(async () => {
        if (document.visibilityState !== "visible") return;
        try {
            const prevChoice = receiptsAttention?.needs_choice
                || iphoneInboxState?.needs_choice || 0;
            const prevImported = iphoneInboxState?.imported_today || 0;
            iphoneInboxState = await api("/api/receipts/inbox");
            receiptsAttention = {
                needs_choice: iphoneInboxState?.needs_choice || 0,
                imported_today: iphoneInboxState?.imported_today || 0,
                failed_count: iphoneInboxState?.failed_count || 0,
            };
            renderIphoneInboxSettings();
            updateReceiptsInboxBadge();
            const choice = receiptsAttention.needs_choice || 0;
            const imported = iphoneInboxState?.imported_today || 0;
            if (imported > prevImported) {
                toast("New receipt from iPhone");
                if (document.getElementById("page-receipts")?.classList.contains("active")) {
                    loadReceipts();
                }
            } else if (choice > prevChoice) {
                toast("A receipt needs a match — open Receipts");
            }
        } catch (_) { /* ignore transient */ }
    }, IPHONE_INBOX_POLL_MS);
}
