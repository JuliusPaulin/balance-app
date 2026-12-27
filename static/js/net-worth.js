// Balance — net-worth.js
//
// Accounts, balances, holdings and the investment import.
//
// One of the ordered classic scripts index.html loads. They share one global
// scope on purpose: index.html wires ~95 inline handlers straight to these
// names, so these are plain scripts and not modules.

// ── Net Worth ────────────────────────────────────────────────────────
let netWorthMonths = 12;
let investPreview = null;  // last parsed investment-import preview (review modal)

async function loadNetWorth() {
    const asof = document.getElementById("nw-asof");
    if (asof && !asof.value) asof.value = isoToFi(new Date().toISOString().slice(0, 10));
    await Promise.all([loadNetWorthSummary(), loadNetWorthChart()]);
}

async function loadNetWorthSummary() {
    const data = await api("/api/networth/summary");
    renderNetWorthCards(data);
    renderNetWorthAccounts(data.accounts || []);
}

function renderNetWorthCards(d) {
    const chg = d.change_vs_prev;
    const chgSign = chg > 0 ? "+" : "";
    // Net worth is the headline — it gets the accent; assets/liabilities stay
    // neutral. Change is colored by its sign (design #18).
    document.getElementById("networth-cards").innerHTML = `
        <div class="summary-card"><div class="label">Net Worth</div><div class="value money" style="color:var(--accent)">${fmt(d.net_worth)}</div></div>
        <div class="summary-card"><div class="label">Total Assets</div><div class="value money">${fmt(d.assets)}</div></div>
        <div class="summary-card"><div class="label">Total Liabilities</div><div class="value money">−${fmt(d.liabilities)}</div></div>
        <div class="summary-card"><div class="label">Change vs last month</div><div class="value money" style="color:${chg >= 0 ? "var(--green)" : "var(--red)"}">${chgSign}${fmt(chg)}</div></div>`;
}

// A chip only where the group heading does not already say it: an account
// filed under "Nordea" needs no "Nordea" chip beside its name.
function nwChip(a) {
    if (!a.group_name && a.external_id) return `<span class="nw-chip">Bank</span>`;
    return "";
}

function renderNetWorthAccounts(accounts) {
    const body = document.getElementById("networth-accounts-body");
    if (!accounts.length) {
        body.innerHTML = `<div class="nw-empty">No accounts yet. Add one below to start tracking your net worth.</div>`;
        return;
    }
    // Group by broker (group_name); ungrouped/manual accounts under "Other".
    const groups = new Map();
    for (const a of accounts) {
        const key = a.group_name || "__ungrouped__";
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(a);
    }
    // Named brokers first (alphabetical), ungrouped last.
    const keys = [...groups.keys()].sort((x, y) => {
        if (x === "__ungrouped__") return 1;
        if (y === "__ungrouped__") return -1;
        return x.localeCompare(y);
    });

    // The date most balances were last updated, said once in the column head;
    // a row names its own date only when it differs, so the odd one out stands
    // out instead of hiding in a column of the same date.
    const dateCount = new Map();
    for (const a of accounts) {
        if (!a.is_archived && a.latest_as_of) dateCount.set(a.latest_as_of, (dateCount.get(a.latest_as_of) || 0) + 1);
    }
    const commonDate = [...dateCount.entries()].sort((x, y) => y[1] - x[1])[0]?.[0] || null;
    const head = document.getElementById("nw-common-date");
    if (head) head.textContent = commonDate ? ` · updated ${fmtDate(commonDate)} unless shown` : "";

    let html = "";
    for (const key of keys) {
        const rows = groups.get(key);
        const label = key === "__ungrouped__" ? "Other accounts" : key;
        // Broker subtotal = sum of shown accounts' latest balances (assets +,
        // liabilities −), matching how net worth nets them.
        const subtotal = rows.reduce((s, a) => {
            if (a.is_archived || a.latest_balance == null) return s;
            return s + (a.type === "liability" ? -a.latest_balance : a.latest_balance);
        }, 0);
        html += `<section class="nw-group">
            <div class="nw-row nw-group-head"><span></span><span>${escapeHtml(label)}</span>
                <span class="nw-num">${fmt(subtotal)}</span><span></span><span></span></div>
            ${rows.map(a => nwAccountRow(a, commonDate)).join("")}
        </section>`;
    }
    body.innerHTML = html;
    // Show the asset-level breakdown by default: expand every account that has
    // holdings so individual assets appear separately (not just account sums).
    // Closed accounts stay collapsed — their last snapshot no longer counts, and
    // showing those values under a zero balance only reads as a contradiction.
    for (const a of accounts) {
        if ((a.holdings_count || 0) > 0 && !a.is_archived) toggleHoldings(a.id);
    }
}

function nwAccountRow(a, commonDate) {
    const closed = !!a.is_archived;
    const n = a.holdings_count || 0;
    const expandable = n > 0;
    const caret = expandable
        ? `<button type="button" class="nw-caret" onclick="toggleHoldings(${a.id})" id="nw-caret-${a.id}"
              aria-expanded="false" aria-label="Show holdings"><svg viewBox="0 0 24 24" width="14" height="14" fill="none"
              stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 6 6 6-6 6"/></svg></button>`
        : `<span></span>`;
    // The line under the name says only what is not the usual: "Asset" and
    // "Open" are nearly every row, so they are left unsaid. A closed account
    // keeps its history; it carries a zero from the day it was closed, so it
    // counts in past months and not in this one.
    const meta = [];
    if (closed) meta.push(`<span class="nw-status-closed" title="Counts in months before it was closed">Closed</span>`);
    if (a.type === "liability") meta.push("Liability");
    if (!a.latest_as_of) meta.push("no balance yet");
    else if (a.latest_as_of !== commonDate) meta.push(`updated ${fmtDate(a.latest_as_of)}`);
    if (expandable) meta.push(`${n} holding${n === 1 ? "" : "s"}`);
    // Blank means "no change", and the box says so in words: repeating the
    // balance from the column beside it put the same number on every row twice.
    const input = closed
        ? `<span class="nw-num nw-muted">closed</span>`
        : `<input type="text" inputmode="decimal" autocomplete="off" class="form-input nw-balance-input"
                placeholder="unchanged" title="Leave blank to keep the current balance">`;
    const closeBtn = closed
        ? `<button class="btn btn-ghost btn-sm" onclick="reopenNetWorthAccount(${a.id})" title="Reopen this account" aria-label="Reopen this account">↩</button>`
        : `<button class="btn btn-ghost btn-sm" onclick="closeNetWorthAccount(${a.id})" title="Sold or paid off — set to zero and close, keeping history" aria-label="Close this account">⊘</button>`;
    const balance = a.latest_balance != null
        ? (a.type === "liability" ? "−" : "") + fmt(a.latest_balance) : "—";
    return `
        <div class="nw-account" data-account-id="${a.id}" data-account-name="${escapeHtml(a.name)}" data-as-of="${a.latest_as_of || ""}">
            <div class="nw-row nw-account-row${closed ? " nw-account-closed" : ""}">
                ${caret}
                <div class="nw-account-main">
                    <div class="nw-account-name">${escapeHtml(a.name)}${nwChip(a)}</div>
                    ${meta.length ? `<div class="nw-account-meta">${meta.join(" · ")}</div>` : ""}
                </div>
                <span class="nw-num nw-balance">${balance}</span>
                ${input}
                <span class="nw-actions">${closeBtn}<button class="btn btn-ghost btn-sm"
                    onclick="deleteNetWorthAccount(${a.id})" title="Delete for good, including history" aria-label="Delete this account">✕</button></span>
            </div>
        </div>`;
}

async function toggleHoldings(accountId) {
    const account = document.querySelector(`#networth-accounts-body .nw-account[data-account-id="${accountId}"]`);
    if (!account) return;
    const caret = document.getElementById(`nw-caret-${accountId}`);
    const existing = account.querySelector(".nw-holdings");
    if (existing) {
        existing.remove();
        account.classList.remove("nw-open");
        caret?.setAttribute("aria-expanded", "false");
        return;
    }
    account.classList.add("nw-open");
    caret?.setAttribute("aria-expanded", "true");
    const panel = document.createElement("div");
    panel.className = "nw-holdings";
    panel.innerHTML = `<div class="nw-holdings-loading">Loading holdings…</div>`;
    account.appendChild(panel);
    let data;
    try {
        data = await api(`/api/networth/holdings?account_id=${accountId}`);
    } catch (e) {
        panel.innerHTML = `<div class="nw-holdings-loading">Could not load holdings.</div>`;
        return;
    }
    const holdings = data.holdings || [];
    if (!holdings.length) {
        panel.innerHTML = `<div class="nw-holdings-loading">No holdings recorded.</div>`;
        return;
    }
    const rows = holdings.map(h => {
        const pct = h.return_pct;
        const pctCls = pct == null ? "" : (pct >= 0 ? "income" : "expense");
        const pctTxt = pct == null ? "—" : `${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%`;
        const pcs = h.units == null ? "—" : (+h.units).toLocaleString("fi-FI", { maximumFractionDigits: 3 });
        return `<tr>
            <td>${escapeHtml(h.name)}</td>
            <td class="num">${pcs}</td>
            <td class="num money">${fmt(h.value_eur)}</td>
            <td class="num ${pctCls}">${pctTxt}</td>
            <td class="num"><button class="btn btn-ghost btn-sm"
                onclick="deleteHolding(${h.id}, '${data.as_of}', this)"
                title="Remove from this snapshot" aria-label="Remove from this snapshot">✕</button></td>
        </tr>`;
    }).join("");
    // Fixed widths, worked back from the account row's grid (.nw-row: 130px
    // balance, 150px new balance, 60px actions, 12px gaps) less the panel's
    // 1px border and 14px cell padding: Value ends under Balance, Return under
    // New balance, and the ✕ sits in the actions column. Change one, change
    // both.
    panel.innerHTML = `
        <table class="nw-holdings-table">
            <colgroup><col><col style="width:120px"><col style="width:142px"><col style="width:162px"><col style="width:57px"></colgroup>
            <thead><tr><th>Holding</th><th class="num">Units</th>
                <th class="num">Value</th><th class="num">Return</th>
                <th></th></tr></thead>
            <tbody>${rows}</tbody>
        </table>
        ${data.as_of !== account.dataset.asOf
            ? `<div class="nw-holdings-note">Snapshot of ${fmtDate(data.as_of)}</div>` : ""}`;
}

async function deleteHolding(holdingId, asOf, btn) {
    const cells = btn.closest("tr").querySelectorAll("td");
    const name = cells[0].textContent.trim();
    if (!await confirmDialog({
        title: `Remove "${name}" from the ${fmtDate(asOf)} snapshot?`,
        body: `The account total for that date drops by ${cells[2].textContent.trim()}, ` +
              `and every month reading from that snapshot changes with it.\n\n` +
              `Sold it? Import a newer statement instead — the new snapshot won't list it, ` +
              `and your history stays true to what you held.`,
        confirmLabel: "Remove",
        danger: true,
    })) return;
    await api(`/api/networth/holdings/${holdingId}`, { method: "DELETE" });
    await loadNetWorth();
}

function nwAccountName(id) {
    // Read the stored name, not the cell text — that also holds the caret and
    // the broker chip.
    const row = document.querySelector(`#networth-accounts-body .nw-account[data-account-id="${id}"]`);
    return row?.dataset.accountName || "this account";
}

async function closeNetWorthAccount(id) {
    // Sold or paid off: record a zero on the closing date rather than deleting.
    // Carry-forward then drops the account from this month on and leaves every
    // earlier month exactly as it was.
    const asOf = fiToIso(document.getElementById("nw-asof").value);
    if (!asOf) { toast("Set the date first (day.month.year)"); return; }
    const name = nwAccountName(id);
    if (!await confirmDialog({
        title: `Close "${name}" as of ${isoToFi(asOf)}?`,
        body: `Its balance goes to 0 from that date. Months before it keep the old value, ` +
              `so your history stays intact. You can reopen it later.`,
        confirmLabel: "Close account",
    })) return;
    await api(`/api/accounts/${id}/close`, { method: "POST", body: { as_of: asOf } });
    toast(`Closed ${name}`);
    await loadNetWorth();
}

async function reopenNetWorthAccount(id) {
    await api(`/api/accounts/${id}/reopen`, { method: "POST" });
    toast("Reopened — enter a balance to bring it back into the total");
    await loadNetWorth();
}

async function addNetWorthAccount() {
    const nameEl = document.getElementById("nw-new-name");
    const name = nameEl.value.trim();
    const type = document.getElementById("nw-new-type").value;
    if (!name) { toast("Enter an account name"); return; }
    await api("/api/accounts", { method: "POST", body: { name, type } });
    nameEl.value = "";
    await loadNetWorth();
}

async function deleteNetWorthAccount(id) {
    const name = nwAccountName(id);
    if (!await confirmDialog({
        title: `Delete "${name}" and every balance recorded for it?`,
        body: `This rewrites your net-worth history as if you never held it. ` +
              `If you sold it, close it instead (⊘) — that keeps the past.`,
        confirmLabel: "Delete",
        danger: true,
    })) return;
    await api(`/api/accounts/${id}`, { method: "DELETE" });
    await loadNetWorth();
}

async function saveNetWorthBalances() {
    const asOf = fiToIso(document.getElementById("nw-asof").value);
    if (!asOf) { toast("Pick a date first (day.month.year)"); return; }
    // Only the accounts you typed a figure into get a new balance row. The rest
    // are left alone on purpose: net worth carries the last balance forward, so
    // an untouched account keeps its old value instead of dropping to zero.
    const rows = document.querySelectorAll("#networth-accounts-body .nw-account[data-account-id]");
    // Read every box before saving any, so one typo stops the save rather than
    // landing halfway through it. Same reader as the import review: either
    // decimal mark, spaces allowed. Zero is a real balance here.
    const todo = [];
    let kept = 0, bad = 0;
    for (const row of rows) {
        const input = row.querySelector(".nw-balance-input");
        if (!input) continue;              // closed account, no input
        const raw = input.value.trim();
        if (raw === "") { kept++; input.classList.remove("input-invalid"); continue; }
        const n = /^0+([.,]0*)?$/.test(raw) ? 0 : parseAmountInput(raw);
        input.classList.toggle("input-invalid", n === null);
        if (n === null) { bad++; continue; }
        todo.push([row, n]);
    }
    if (bad) { toast(`Can't read ${bad === 1 ? "that amount" : `${bad} amounts`}. Try 1 250,50.`); return; }
    let saved = 0;
    for (const [row, balance] of todo) {
        try {
            await api(`/api/accounts/${row.dataset.accountId}/balances`,
                { method: "POST", body: { as_of: asOf, balance } });
        } catch (e) {
            // One account at a time, so a refusal halfway leaves the earlier
            // ones saved. Say so — a silent stop looks like nothing happened.
            if (!(e instanceof ApiError)) throw e;
            toast(saved ? `Saved ${saved}, then stopped: ${e.message}` : e.message);
            await loadNetWorth();
            return;
        }
        saved++;
    }
    if (!saved) { toast("Enter at least one new balance"); return; }
    toast(kept
        ? `Updated ${saved}, kept ${kept} unchanged`
        : `Updated ${saved} balance${saved > 1 ? "s" : ""}`);
    await loadNetWorth();
}

// ── Investment import (Nordnet CSV / Nordea xlsx → Net Worth) ─────────
function pickInvestmentFiles() {
    const input = document.getElementById("nw-invest-file");
    if (input) { input.value = ""; input.click(); }
}

async function onInvestmentFilesPicked(input) {
    if (!input.files || !input.files.length) return;
    openInvestModal();
    const body = document.getElementById("invest-body");
    body.innerHTML = `<div class="nw-holdings-loading">Parsing ${input.files.length} file(s)…</div>`;
    setInvestConfirmEnabled(false);

    const fd = new FormData();
    for (const f of input.files) fd.append("files", f);
    let res, data;
    try {
        res = await fetch("/api/networth/import-investments/preview", { method: "POST", body: fd });
        data = await res.json().catch(() => ({}));
    } catch (e) {
        body.innerHTML = `<div class="invest-error">Could not reach the server.</div>`;
        return;
    }
    if (!res.ok) {
        body.innerHTML = `<div class="invest-error">${escapeHtml(data.error || "Could not parse the file(s).")}</div>`;
        return;
    }
    investPreview = data;
    renderInvestPreview(data);
    setInvestConfirmEnabled(true);
}

function renderInvestPreview(data) {
    const body = document.getElementById("invest-body");
    const files = data.files || [];
    if (!files.length) {
        body.innerHTML = `<div class="invest-error">No accounts found in the file(s).</div>`;
        setInvestConfirmEnabled(false);
        return;
    }
    body.innerHTML = files.map((f, fi) => renderInvestFile(f, fi)).join("");
}

function renderInvestFile(f, fi) {
    const warns = (f.warnings || []).map(w =>
        `<div class="invest-warn">⚠ ${escapeHtml(w)}</div>`).join("");
    const dateRequired = !f.as_of;
    const dateField = `
        <label class="invest-asof">as of
            <input type="text" inputmode="numeric" placeholder="31.7.2026" title="Day.Month.Year" class="form-input invest-asof-input" data-file="${fi}"
                   value="${f.as_of ? isoToFi(f.as_of) : ""}" ${dateRequired ? 'data-required="1"' : ""}
                   style="width:auto;padding:4px 6px;font-size:12px">
            ${dateRequired ? '<span class="invest-warn-inline">date needed</span>' : ""}
        </label>`;
    const accounts = (f.accounts || []).map((a, ai) => renderInvestAccount(a, fi, ai)).join("");
    return `
        <div class="invest-file" data-file="${fi}">
            <div class="invest-file-head">
                <span class="nw-chip">${escapeHtml(sourceLabel(f.source))}</span>
                <span class="invest-file-name">${escapeHtml(f.filename || "")}</span>
                ${dateField}
            </div>
            ${warns}
            ${accounts || '<div class="invest-warn">No accounts parsed.</div>'}
        </div>`;
}

function sourceLabel(src) {
    return {
        nordnet_stocks: "Nordnet stocks",
        nordnet_funds: "Nordnet funds",
        nordea_xlsx: "Nordea",
    }[src] || (src || "Import");
}

function renderInvestAccount(a, fi, ai) {
    const match = a.match || {};
    const matched = match.existing_account_id != null;
    const matchHtml = matched ? `
        <div class="invest-match">
            <span>Matches an existing account (by ${escapeHtml(match.by || "id")}).</span>
            <label><input type="radio" name="map-${fi}-${ai}" class="invest-map" value="map"
                data-target="${match.existing_account_id}" checked> Update it</label>
            <label><input type="radio" name="map-${fi}-${ai}" class="invest-map" value="create"> Create new</label>
        </div>` : "";
    const holdings = a.kind === "cash"
        ? `<div class="invest-cash">Cash balance · ${fmt(a.total_eur)}</div>`
        : renderInvestHoldings(a.holdings || []);
    return `
        <div class="invest-account" data-file="${fi}" data-acct="${ai}">
            <div class="invest-account-head">
                <input type="checkbox" class="invest-include" checked title="Include in import">
                <input type="text" class="form-input invest-name" value="${escapeHtml(a.label || "")}"
                       style="flex:1;min-width:120px;padding:4px 8px;font-size:13px">
                <select class="form-input invest-type" style="width:auto;padding:4px 6px;font-size:12px">
                    <option value="asset" selected>Asset</option>
                    <option value="liability">Liability</option>
                </select>
                <span class="invest-total">${fmt(a.total_eur)}</span>
            </div>
            ${matchHtml}
            ${holdings}
        </div>`;
}

function renderInvestHoldings(holdings) {
    if (!holdings.length) return `<div class="invest-warn">No holdings.</div>`;
    const rows = holdings.map(h => {
        const pct = h.return_pct;
        const pctCls = pct == null ? "" : (pct >= 0 ? "income" : "expense");
        const pctTxt = pct == null ? "—" : `${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%`;
        const pcs = h.units == null ? "—" : (+h.units).toLocaleString("fi-FI", { maximumFractionDigits: 3 });
        return `<tr><td>${escapeHtml(h.name)}</td><td style="text-align:right">${pcs}</td>
            <td class="money" style="text-align:right">${fmt(h.value_eur)}</td>
            <td style="text-align:right" class="${pctCls}">${pctTxt}</td></tr>`;
    }).join("");
    return `<table class="nw-holdings-table invest-holdings"><thead><tr>
        <th>Holding</th><th style="text-align:right">pcs</th>
        <th style="text-align:right">Value</th><th style="text-align:right">Return %</th>
        </tr></thead><tbody>${rows}</tbody></table>`;
}

async function confirmInvestmentImport() {
    if (!investPreview) return;
    const out = [];
    let missingDate = false;
    (investPreview.files || []).forEach((f, fi) => {
        const dateEl = document.querySelector(`.invest-asof-input[data-file="${fi}"]`);
        const asOf = dateEl ? fiToIso(dateEl.value) : f.as_of;
        (f.accounts || []).forEach((a, ai) => {
            const el = document.querySelector(`.invest-account[data-file="${fi}"][data-acct="${ai}"]`);
            if (!el) return;
            const include = el.querySelector(".invest-include").checked;
            if (!include) return;
            if (!asOf) { missingDate = true; return; }
            const name = el.querySelector(".invest-name").value.trim() || a.label;
            const type = el.querySelector(".invest-type").value;
            const mapEl = el.querySelector('.invest-map[value="map"]:checked');
            const target = mapEl ? parseInt(mapEl.dataset.target, 10) : null;
            out.push({
                external_id: a.external_id,
                name, group_name: a.broker, type, kind: a.kind,
                as_of: asOf, target_account_id: target,
                include: true, total_eur: a.total_eur,
                holdings: a.holdings || [],
            });
        });
    });

    if (missingDate) { toast("Pick an 'as of' date for each file first"); return; }
    if (!out.length) { toast("Select at least one account to import"); return; }

    setInvestConfirmEnabled(false);
    let res, data;
    try {
        res = await fetch("/api/networth/import-investments/confirm", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ accounts: out }),
        });
        data = await res.json().catch(() => ({}));
    } catch (e) {
        toast("Could not reach the server"); setInvestConfirmEnabled(true); return;
    }
    if (!res.ok) { toast(data.error || "Import failed"); setInvestConfirmEnabled(true); return; }
    closeInvestModal();
    toast(`Updated ${data.updated} account${data.updated === 1 ? "" : "s"} · ${fmtDate(data.as_of)}`);
    await loadNetWorth();
}

function openInvestModal() {
    document.getElementById("invest-overlay").style.display = "flex";
}
function closeInvestModal() {
    document.getElementById("invest-overlay").style.display = "none";
    investPreview = null;
}
function setInvestConfirmEnabled(on) {
    const btn = document.getElementById("invest-confirm-btn");
    if (btn) btn.disabled = !on;
}

async function setNetWorthPeriod(m) {
    netWorthMonths = m;
    document.querySelectorAll(".nw-period-btn").forEach(b =>
        b.classList.toggle("active", parseInt(b.dataset.months) === m));
    await loadNetWorthChart();
}

async function loadNetWorthChart() {
    const { series } = await api(`/api/networth/history?months=${netWorthMonths}`);
    renderNetWorthChart(series);
}

function renderNetWorthChart(series) {
    const ctx = document.getElementById("chart-networth");
    if (!ctx) return;
    if (charts.networth) charts.networth.destroy();
    charts.networth = new Chart(ctx, {
        type: "line",
        data: {
            labels: series.map(p => monthLabel(p.month)),
            datasets: [{
                label: "Net Worth",
                data: series.map(p => p.net_worth),
                borderColor: chartTheme().accent,
                backgroundColor: (() => {
                    const g = ctx.getContext("2d").createLinearGradient(0, 0, 0, ctx.height || 240);
                    g.addColorStop(0, rgbaVar("--accent", 0.30));
                    g.addColorStop(1, rgbaVar("--accent", 0));
                    return g;
                })(),
                fill: true, tension: 0.3, cubicInterpolationMode: "monotone", pointRadius: 3, pointHoverRadius: 6,
                pointBackgroundColor: chartTheme().accent,
            }],
        },
        options: chartOptions(),
    });
}

