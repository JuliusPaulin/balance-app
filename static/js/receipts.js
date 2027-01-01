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
        openReceiptDetail(data.id, data);
        if (data.match_status === "auto") toast("Receipt added and linked");
        else if (data.match_status === "ambiguous") toast("Receipt added — pick the matching charge");
        else toast("Receipt added");
    } catch (e) {
        toast(e.message || "Upload failed");
    }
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

async function linkReceipt(rid, tid) {
    await api(`/api/receipts/${rid}/link`, {
        method: "POST",
        body: { transaction_id: tid },
    });
    closeTopOverlay();
    await loadReceipts();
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
    openReceiptDetail(rid);
    toast("Unlinked");
}

async function deleteReceipt(rid) {
    if (!await confirmDialog({
        title: "Delete this receipt?",
        body: "Line items are removed. The bank transaction is left alone.",
        confirmLabel: "Delete",
        danger: true,
    })) return;
    await api(`/api/receipts/${rid}`, { method: "DELETE" });
    closeTopOverlay();
    await loadReceipts();
    toast("Receipt deleted");
}

async function pickReceiptLink(rid) {
    // Simple chooser: recent expenses near the receipt total.
    const receipt = await api(`/api/receipts/${rid}`);
    const data = await api("/api/transactions?type=expense&sort=date&dir=desc&page=1&per_page=40");
    const rows = (data.items || []).map(t => `
        <button type="button" class="receipt-candidate" onclick="linkReceipt(${rid}, ${t.id}); this.closest('.modal-overlay').remove()">
            <span>${escapeHtml(t.store)}</span>
            <span>${isoToFi(t.date)}</span>
            <span class="money">${fmt2(t.amount)}</span>
        </button>`).join("");
    const html = `<div class="modal-overlay" onclick="if(event.target===this)this.remove()">
        <div class="modal modal-receipt">
            <div class="modal-title">Link to a transaction</div>
            <p class="hint">Receipt total ${receipt.total != null ? fmt2(receipt.total) : "—"} · ${receipt.receipt_date ? isoToFi(receipt.receipt_date) : "no date"}</p>
            <div class="receipt-match">${rows || `<p class="hint">No expenses yet.</p>`}</div>
            <div class="modal-actions">
                <button class="btn btn-secondary" onclick="this.closest('.modal-overlay').remove()">Cancel</button>
            </div>
        </div>
    </div>`;
    document.body.insertAdjacentHTML("beforeend", html);
}

document.addEventListener("DOMContentLoaded", initReceiptUpload);
initReceiptUpload();
