// Balance — portfolio.js
// Portfolio analysis stays a separate surface so its assumptions and stale
// states cannot be confused with the ordinary net-worth ledger.

let portfolioData = null;
let portfolioRequest = 0;
let portfolioSettings = null;
let portfolioPreviewRequest = 0;
let portfolioLastPreview = null;
let portfolioPerformanceReason = "";
// The chevron every styled <select> on the page draws instead of the stock
// stepper arrows, and the calendar mark the date boxes carry.
const PF_CHEV = '<svg class="pf-chev" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
const PF_CAL = '<svg class="date-field-icon" role="button" aria-label="Open calendar" onmousedown="event.preventDefault()" onclick="const i=this.previousElementSibling; i.focus(); openDatePicker(i)" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4.5" width="18" height="16.5" rx="3"/><path d="M3 9.5h18M8 2.5v4M16 2.5v4"/></svg>';

const PORTFOLIO_COLORS_LIGHT = ["#0a84ff", "#34c759", "#ff9f0a", "#af52de", "#ff375f", "#64d2ff", "#30d158", "#ffd60a"];
const PORTFOLIO_COLORS_DARK = ["#7aa2d4", "#7eae86", "#d4ae74", "#b498cc", "#d48498", "#8ec4d4", "#86b892", "#d4c68a"];
const PORTFOLIO_MANDATES_LIGHT = {World: "#0a84ff", US: "#34c759", EM: "#ff9f0a", Norway: "#af52de", Europe: "#ff375f", Finland: "#64d2ff", Sweden: "#ffd60a", Apple: "#5856d6", Bonds: "#30d158", Unknown: "#8e8e93"};
const PORTFOLIO_MANDATES_DARK = {World: "#7aa2d4", US: "#7eae86", EM: "#d4ae74", Norway: "#b498cc", Europe: "#d48498", Finland: "#8ec4d4", Sweden: "#d4c68a", Apple: "#9a98cc", Bonds: "#7eae96", Unknown: "#9a9a9a"};
const portfolioAllocationColor = (name, i) => {
    const dark = document.documentElement.getAttribute("data-theme") === "dark";
    const mandates = dark ? PORTFOLIO_MANDATES_DARK : PORTFOLIO_MANDATES_LIGHT;
    const colors = dark ? PORTFOLIO_COLORS_DARK : PORTFOLIO_COLORS_LIGHT;
    const hash = [...name].reduce((n, c) => (n * 31 + c.charCodeAt(0)) >>> 0, 0);
    return mandates[name] || colors[hash % colors.length];
};
const portfolioEsc = value => typeof escapeHtml === "function" ? escapeHtml(value) : String(value ?? "");
const portfolioMoney = value => value == null ? "—" : fmt(Number(value));
const portfolioPercent = value => value == null ? "—" : `${(Number(value) * 100).toFixed(1)}%`;
const portfolioRows = rows => Array.isArray(rows) ? rows : [];
// Dates the way the rest of the app writes them (1.11.2026), not ISO.
const portfolioDate = iso => iso ? fmtDate(String(iso).slice(0, 10)) : "—";
// A "2022-01" month as "Jan 2022".
const portfolioMonth = ym => {
    const m = /^(\d{4})-(\d{2})/.exec(ym || "");
    return m ? `${["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"][+m[2] - 1]} ${m[1]}` : (ym || "?");
};
// A number typed into a text box: either decimal mark, spaces, € and % allowed.
// The boxes are text, not type="number", for the reason the rest of the app's
// are: no stock spinner, and a comma is what a Finnish hand types.
const portfolioNum = v => {
    const t = String(v ?? "").replace(/[\s\u00a0\u202f€%]/g, "").replace(",", ".");
    return t === "" ? NaN : Number(t);
};

function portfolioDestroyChart(key) {
    if (charts[key]) { charts[key].destroy(); delete charts[key]; }
}

async function loadPortfolio() {
    const token = ++portfolioRequest;
    ++portfolioPreviewRequest; portfolioLastPreview = null;
    document.getElementById("portfolio-status").textContent = "Loading portfolio…";
    const error = document.getElementById("portfolio-error");
    if (!error) return;
    error.hidden = true;
    try {
        const data = await api("/api/portfolio");
        if (token !== portfolioRequest) return;
        portfolioData = data || {};
        portfolioSettings = portfolioData.settings || {};
        renderPortfolio();
    } catch (e) {
        if (token !== portfolioRequest) return;
        error.textContent = e.message || "Portfolio could not be loaded.";
        error.hidden = false;
        document.getElementById("portfolio-summary").innerHTML = "";
    }
}

function renderPortfolio() {
    const d = portfolioData || {};
    const total = d.total ?? d.listed_value;
    document.getElementById("portfolio-status").textContent = d.valuation_date ? `Valued ${fmtDate(d.valuation_date)}` : "Allocation, costs and risk";
    document.getElementById("portfolio-valuation-date").textContent = d.valuation_date ? `As of ${fmtDate(d.valuation_date)}` : "No valuation date";
    if (d.invalid_reason) { document.getElementById("portfolio-error").textContent=d.invalid_reason; document.getElementById("portfolio-error").hidden=false; }
    const cost = d.annual_cost_eur;
    document.getElementById("portfolio-summary").innerHTML = [
        ["Portfolio value", portfolioMoney(total), "accent"],
        ["Known annual fund costs", cost == null ? "Unknown" : portfolioMoney(cost), ""],
        ["Holdings", portfolioRows(d.holdings).length, ""],
        ["Holdings coverage", portfolioPercent(d.coverage?.holdings), ""],
    ].map(([label, value, tone]) => `<div class="summary-card"><div class="label">${label}</div><div class="value money ${tone}">${value}</div></div>`).join("");
    const dates = portfolioRows(d.accounts).filter(a => a.included && a.balance).map(a => a.as_of).filter(Boolean).sort();
    const unclassified = total - d.listed_value;
    const stale = d.stale_accounts?.length || 0;
    const span = dates.length ? (dates[0] === dates[dates.length - 1]
        ? `Balances from ${portfolioDate(dates[0])}`
        : `Balances from ${portfolioDate(dates[0])} to ${portfolioDate(dates[dates.length - 1])}`) : "";
    document.getElementById("portfolio-dates-note").textContent = total > 0
        ? [`Investments ${portfolioMoney(d.listed_value)}` + (unclassified > 0.5 ? `, plus ${portfolioMoney(unclassified)} not yet sorted into a fund type` : ""),
           span, "Emergency cash is left out",
           stale ? `${stale} account${stale === 1 ? " hasn't" : "s haven't"} been updated in over 45 days` : ""].filter(Boolean).join(". ") + "."
        : "No investments counted yet. Import broker holdings on the Net Worth page, or count an investment account under Accounts below.";
    document.getElementById("portfolio-preview-result").textContent = "Preview only; existing holdings are retained and no trades are placed.";
    renderPortfolioValueChart();
    renderPortfolioAllocation();
    renderPortfolioTargets();
    renderPortfolioHistory();
    renderPortfolioQuality();
    renderPortfolioHoldings();
    renderPortfolioTreemap();
    renderPortfolioFees();
    renderPortfolioAccounts();
    renderPortfolioAssumptions();
    renderPortfolioCurrentDrift();
    renderPortfolioRisk();
    renderPortfolioPerformance();
    renderPortfolioFlows();
    loadPortfolioModel();
}

function renderPortfolioValueChart() {
    const rows = portfolioRows(portfolioData?.history);
    portfolioDestroyChart("portfolioValue");
    if (!rows.length || typeof Chart === "undefined") return;
    charts.portfolioValue = new Chart(document.getElementById("chart-portfolio-value"), {
        // The fill is the line's own green, faint. It was a light blue in light
        // mode, a leftover of the old accent under a green line.
        type: "line", data: { labels: rows.map(r => portfolioDate(r.date)), datasets: [{ label: "Value", data: rows.map(r => r.value), borderColor: chartTheme().accent, backgroundColor: rgbaVar("--accent", 0.12), fill: true, tension: .28, cubicInterpolationMode: "monotone", pointRadius: 2 }] },
        // Five axis labels, not eleven: every 500 € crowded a 250px chart.
        options: { maintainAspectRatio: false, scales: { y: { ticks: { callback: v => privacyMoney(v), maxTicksLimit: 5 }, grid: { color: chartTheme().grid } }, x: { grid: { display: false } } }, plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => `Value: ${fmt(c.raw)}` } } } }
    });
}

function renderPortfolioAllocation() {
    const basis = document.getElementById("portfolio-allocation-basis")?.value || "mandate";
    const rows = portfolioRows(portfolioData?.allocation?.[basis]);
    const list = document.getElementById("portfolio-allocation-list");
    const legendRow = (r, i) => `<div class="portfolio-legend-row"><span><i style="background:${portfolioAllocationColor(r.name, i)}"></i>${portfolioEsc(r.name)}</span><strong>${portfolioPercent(r.weight)}</strong></div>`;
    list.innerHTML = rows.length ? rows.slice(0, 9).map(legendRow).join("") + (rows.length > 9 ? `<details><summary>${rows.length - 9} smaller country exposures</summary>${rows.slice(9).map((r, i) => legendRow(r, i + 9)).join("")}</details>` : "") : `<div class="portfolio-muted">No verified ${portfolioEsc(basis.replace("_", " "))} breakdown.</div>`;
    portfolioDestroyChart("portfolioAllocation");
    if (!rows.length || typeof Chart === "undefined") return;
    charts.portfolioAllocation = new Chart(document.getElementById("chart-portfolio-allocation"), {
        type: "doughnut", data: { labels: rows.map(r => r.name), datasets: [{ data: rows.map(r => r.value), backgroundColor: rows.map((r, i) => portfolioAllocationColor(r.name, i)), borderWidth: 0 }] },
        options: { maintainAspectRatio: false, cutout: "68%", plugins: { legend: { display: false }, tooltip: { callbacks: { title: () => "", label: c => `${c.label}: ${fmt(c.raw)}` } } } }
    });
}

// Starting points for the targets, by mandate. Common textbook mixes to
// compare against, not advice: a preset only fills the boxes, and nothing is
// kept until Save. Market-size weights are approximate and drift. None names
// Apple or Unknown, so a direct share or an unclassified fund reads as over
// target under all of them — which is the truth of it. Each totals 100.
const PORTFOLIO_PRESETS = [
    { id: "global", name: "Global equity", targets: { World: .88, EM: .12 },
      desc: "Roughly the world's stock market by size, as an all-country index fund holds it." },
    { id: "home", name: "Global, Nordic tilt", targets: { World: .75, EM: .10, Finland: .05, Sweden: .05, Norway: .05 },
      desc: "The global mix with a deliberate lean toward the Nordic markets." },
    { id: "growth", name: "Growth 80/20", targets: { World: .70, EM: .10, Bonds: .20 },
      desc: "Mostly shares, with a fifth in bonds to soften the falls. The 80/20 point on the risk chart." },
    { id: "balanced", name: "Balanced 60/40", targets: { World: .52, EM: .08, Bonds: .40 },
      desc: "The classic middle mix: smaller swings, lower expected growth." },
    { id: "regional", name: "Regional, market weights", targets: { US: .63, Europe: .15, EM: .11, World: .11 },
      desc: "For separate regional funds: US, Europe and emerging markets at roughly market size, World for the rest (Japan, Pacific, Canada)." },
];
let portfolioTargetDraft = null;   // a preset's targets, shown in the boxes until saved
let portfolioPresetId = null;
function applyPortfolioPreset(id) {
    const preset = PORTFOLIO_PRESETS.find(p => p.id === id);
    if (!preset) return;
    portfolioTargetDraft = { ...preset.targets };
    portfolioPresetId = id;
    renderPortfolioTargets();
}
function renderPortfolioTargets() {
    const basis = document.getElementById("portfolio-allocation-basis").value;
    const rows = portfolioRows(portfolioData?.allocation?.[basis]);
    // Presets are mandate targets; on any other basis the saved ones show.
    const draft = basis === "mandate" ? portfolioTargetDraft : null;
    const targets = draft || portfolioSettings?.targets?.[basis] || {};
    const names = [...new Set([...rows.map(r=>r.name),...Object.keys(targets)])];
    const chosen = draft && PORTFOLIO_PRESETS.find(p => p.id === portfolioPresetId);
    const presets = basis !== "mandate" ? "" : `<div class="pf-presets"><span class="pf-presets-label">Start from a preset</span><div class="pf-preset-row">${PORTFOLIO_PRESETS.map(p => `<button type="button" class="pf-preset${chosen?.id === p.id ? " active" : ""}" onclick="applyPortfolioPreset('${p.id}')">${portfolioEsc(p.name)}</button>`).join("")}</div>${chosen ? `<p class="portfolio-note pf-preset-desc">${portfolioEsc(chosen.desc)} Adjust the boxes if you like, then Save.</p>` : ""}</div>`;
    const extra = portfolioRows(portfolioData?.target_options?.[basis]).filter(name=>!names.includes(name));
    document.getElementById("portfolio-targets").innerHTML = presets + `<div class="portfolio-target-head"><span>Targets must total 100%</span><button class="btn btn-secondary btn-sm" onclick="savePortfolioTargets()">Save</button><button class="btn btn-secondary btn-sm" onclick="clearPortfolioTargets()">Clear</button></div>` + names.map(name=>`<label>${portfolioEsc(name)}<input aria-label="${portfolioEsc(name)} target percent" class="form-input portfolio-target-input" data-target-name="${portfolioEsc(name)}" value="${targets[name]==null?"":(targets[name]*100).toFixed(2)}" type="text" inputmode="decimal" autocomplete="off" placeholder="—"><span>%</span></label>`).join("") + `<label><span class="pf-select"><select class="form-input" id="portfolio-target-new" aria-label="Additional target allocation"><option value="">Additional allocation</option>${extra.map(name=>`<option>${portfolioEsc(name)}</option>`).join("")}</select>${PF_CHEV}</span><input class="form-input" id="portfolio-target-new-value" type="text" inputmode="decimal" autocomplete="off" placeholder="%"><span>%</span></label>`;
}
async function savePortfolioTargets() {
    const basis = document.getElementById("portfolio-allocation-basis").value, targets = {};
    document.querySelectorAll(".portfolio-target-input").forEach(i=>{if(i.value.trim()!=="") targets[i.dataset.targetName]=portfolioNum(i.value)/100;});
    const key=document.getElementById("portfolio-target-new").value.trim(), val=document.getElementById("portfolio-target-new-value").value.trim();
    if(key && val!=="") targets[key]=portfolioNum(val)/100;
    if(Object.values(targets).some(v=>!Number.isFinite(v)||v<0) || (Object.keys(targets).length && Math.abs(Object.values(targets).reduce((a,b)=>a+b,0)-1)>1e-6)) {toast("Targets must add up to 100%.");return;}
    try {await api("/api/portfolio/settings",{method:"PUT",body:{targets:{...(portfolioSettings?.targets||{}),[basis]:targets}}});portfolioTargetDraft=null;portfolioPresetId=null;toast("Targets saved");await loadPortfolio();}catch(e){toast(e.message);}
}
async function clearPortfolioTargets() {
    const basis=document.getElementById("portfolio-allocation-basis").value;
    portfolioTargetDraft=null; portfolioPresetId=null;
    try{await api("/api/portfolio/settings",{method:"PUT",body:{targets:{...(portfolioSettings?.targets||{}),[basis]:{}}}});await loadPortfolio();}catch(e){toast(e.message);}
}

function renderPortfolioHistory() {
    const rows = portfolioRows(portfolioData?.history), basis = document.getElementById("portfolio-history-basis")?.value || "mandate";
    portfolioDestroyChart("portfolioHistory");
    if (!rows.length || typeof Chart === "undefined") return;
    const names = [...new Set(rows.flatMap(r => portfolioRows(r.allocation?.[basis]).map(x => x.name)))];
    const datasets = names.map((name, i) => ({ label: name, data: rows.map(r => (portfolioRows(r.allocation?.[basis]).find(x => x.name === name)?.weight || 0) * 100), backgroundColor: portfolioAllocationColor(name, i), borderWidth: 0, fill: true, pointRadius: 0 }));
    charts.portfolioHistory = new Chart(document.getElementById("chart-portfolio-history"), { type: "line", data: { labels: rows.map(r => portfolioDate(r.date)), datasets }, options: { maintainAspectRatio: false, scales: { y: { stacked: true, min: 0, max: 100, ticks: { callback: v => `${v}%` } }, x: { grid: { display: false } } }, plugins: { legend: { position: "bottom" }, tooltip: { callbacks: { label: c => `${c.dataset.label}: ${c.parsed.y.toFixed(1)}%` } } }, elements: { line: { tension: .2, cubicInterpolationMode: "monotone" } } } });
}

function renderPortfolioQuality() {
    const d = portfolioData || {}, c = d.coverage || {}, concentration = d.concentration || {};
    const coverage = [["Holdings with country data", c.country], ["Holdings with known costs", c.cost], ["Holdings with risk data", c.risk]];
    const dates = portfolioRows(d.valuation_dates);
    // Two columns: how much is known, then how spread out it is. Over the full
    // width of a card the meters stretched across the whole page.
    document.getElementById("portfolio-quality").innerHTML = `<div class="pf-q-col">` + coverage.map(([label, value]) => `<div class="portfolio-meter"><div><span>${label}</span><b>${portfolioPercent(value)}</b></div><span class="portfolio-meter-track"><i style="width:${Math.max(0, Math.min(100, Number(value || 0) * 100))}%"></i></span></div>`).join("") + `</div><div class="pf-q-col"><div class="portfolio-concentration"><span>Largest holding</span><b>${portfolioPercent(concentration.largest)}</b></div>` +
        // HHI as the number of equal holdings it amounts to (1 / HHI): "0.114"
        // meant nothing to read; "about 9 equal holdings" does. The index
        // itself stays in the tooltip for anyone who wants it.
        `<div class="portfolio-concentration" title="${concentration.holding_hhi == null ? "" : `Herfindahl index ${Number(concentration.holding_hhi).toFixed(3)}`}"><span>Spread, as equal holdings</span><b>${concentration.holding_hhi ? `about ${Math.round(1 / Number(concentration.holding_hhi))}` : "—"}</b></div>` +
        `<div class="portfolio-concentration"><span>History recorded</span><b>${dates.length ? `${portfolioDate(dates[0])} – ${portfolioDate(dates[dates.length - 1])}` : "None"}</b></div>` +
        // The fine print, folded: it qualifies the figures, it is not one.
        `<details class="portfolio-fineprint"><summary>How funds overlap</summary>` + (portfolioRows(concentration.overlap).length ? `<p class="portfolio-note">${concentration.overlap.map(portfolioEsc).join(" ")}</p>` : "") + `<p class="portfolio-note">Exposure that can't be identified still counts toward the total. A fund's mandate and the countries it actually holds are measured differently, so the two views can disagree.</p></details></div>`;
    document.getElementById("portfolio-cost-total").textContent = d.cost_known_value == null ? "Costs incomplete" : `${portfolioMoney(d.cost_known_value)} with known cost`;
}

function renderPortfolioHoldings() {
    const rows = [...portfolioRows(portfolioData?.holdings)].sort((a,b)=>b.value-a.value);
    const body = document.getElementById("portfolio-holdings");
    // Name only in the first column; the fee carries the rest. Its colour is
    // the fee rate (green cheap, red dear, grey unknown), and hovering it
    // says whether the figures are actual or estimated and where they come
    // from. The "Estimated" tag and "Source" link under every name are gone.
    body.innerHTML = rows.length ? rows.map((h, i) => `<tr><td><strong>${portfolioEsc(h.name)}</strong></td><td>${portfolioEsc(h.mandate || "—")}</td><td class="money" style="text-align:right">${portfolioMoney(h.value)}</td><td style="text-align:right">${portfolioPercent(h.weight)}</td><td>${h.as_of ? fmtDate(h.as_of) : "—"}</td><td style="text-align:right"><span class="pf-fee${h.estimated ? " est" : ""}" data-i="${i}" style="--fee:${portfolioCostColor(h.annual_cost)}" tabindex="0">${h.annual_cost == null ? "unknown" : `${(Number(h.annual_cost) * 100).toFixed(2)}%`}</span></td></tr>`).join("") : `<tr><td colspan="6" class="portfolio-empty">No holdings recorded.</td></tr>`;
    portfolioHoverEnd();   // a redraw under the pointer must not strand the hover box
    const fill = (tip, n) => {
        const h = rows[Number(n.dataset.i)];
        const fee = h.annual_cost == null ? null : h.value * h.annual_cost;
        tip.innerHTML = `<b>${h.annual_cost == null ? "Cost unknown" : h.estimated ? "Estimate" : "Actual"}</b>`
            + `<div><span>Yearly cost</span><i>${h.annual_cost == null ? "unknown" : `${(h.annual_cost * 100).toFixed(2)}% · ${fee.toLocaleString("fi-FI", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €`}</i></div>`
            + `<p class="pf-tip-note">${h.annual_cost == null && !h.estimated ? "" : h.estimated
                ? `What this fund holds is estimated from public fund data${h.composition_date ? ` dated ${portfolioDate(h.composition_date)}` : ""}, not read from your statement.`
                : "Matched to this exact fund, not estimated."}${h.note ? ` ${portfolioEsc(h.note)}` : ""}${h.source ? ` Source: ${portfolioEsc(h.source.replace(/^https?:\/\/(www\.)?/, "").split("/")[0])}.` : ""}</p>`;
    };
    portfolioHoverBind(body.querySelectorAll(".pf-fee"), body, fill);
    const select = document.getElementById("portfolio-preview-holding");
    const preferred = rows.find(h => /iShares Core MSCI World/i.test(h.name || ""));
    select.innerHTML = rows.filter(h => h.classified).map(h => `<option value="${portfolioEsc(h.key || h.name)}" ${preferred && h === preferred ? "selected" : ""}>${portfolioEsc(h.name)}</option>`).join("");
}

function renderPortfolioAccounts() {
    const rows = portfolioRows(portfolioData?.accounts);
    const counted = rows.filter(a => a.included).length;
    const summary = document.getElementById("portfolio-accounts-summary");
    if (summary) summary.textContent = rows.length ? `${counted} of ${rows.length} accounts count as investments` : "No accounts yet";
    document.getElementById("portfolio-accounts").innerHTML = rows.length ? rows.map(a => `<div class="portfolio-account-row"><span><strong>${portfolioEsc(a.name)}</strong><small>${a.as_of ? `As of ${fmtDate(a.as_of)}` : "No balance date"}</small></span><span>${portfolioMoney(a.balance)}</span><span class="pf-select"><select class="form-input portfolio-account-mode" data-account-id="${a.id}"><option value="investment" ${a.included ? "selected" : ""}>Included</option><option value="excluded" ${!a.included && !a.emergency ? "selected" : ""}>Excluded</option><option value="emergency" ${a.emergency ? "selected" : ""}>Emergency</option></select>${PF_CHEV}</span></div>`).join("") + `<button class="btn btn-primary btn-sm" onclick="savePortfolioAccountModes()">Save account settings</button>` : `<div class="portfolio-muted">No accounts configured.</div>`;
}

function togglePortfolioAccounts() { const el = document.getElementById("portfolio-accounts"); el.hidden = !el.hidden; }
function togglePortfolioAssumptions() { const el = document.getElementById("portfolio-assumptions"); el.hidden = !el.hidden; }

async function savePortfolioAccountModes() {
    const account_modes = {};
    document.querySelectorAll(".portfolio-account-mode").forEach(select => { account_modes[select.dataset.accountId] = select.value; });
    try { await api("/api/portfolio/settings", { method: "PUT", body: { ...(portfolioSettings || {}), account_modes } }); toast("Account settings saved"); await loadPortfolio(); } catch (e) { toast(e.message); }
}

function renderPortfolioRisk() {
    const risk = portfolioData?.risk || {}, el = document.getElementById("portfolio-risk-state");
    if (!risk.available) { el.textContent = risk.reason || "Risk model unavailable until enough dated history is available."; portfolioDestroyChart("portfolioModel"); return; }
    // Each figure says what it is in words first; the term of art follows in
    // brackets for anyone who knows it.
    el.innerHTML = `<div class="portfolio-risk-stats">
        <div><span>Swings a year</span><b>${portfolioPercent(risk.volatility)}</b><small>volatility</small></div>
        <div><span>Worst fall</span><b>${portfolioPercent(risk.max_drawdown)}</b><small>max drawdown</small></div>
        <div><span>Return per unit of risk</span><b>${risk.sharpe == null ? "—" : Number(risk.sharpe).toFixed(2)}</b><small>Sharpe ratio</small></div>
    </div><p class="portfolio-note">Estimated from ${risk.n || 0} months of market prices, ${portfolioMonth(risk.start)} – ${portfolioMonth(risk.end)}, using public index funds as stand-ins for your holdings. Prices last fetched ${portfolioData?.market?.refreshed_at ? portfolioDate(portfolioData.market.refreshed_at) : "never"}.</p>`;
    renderPortfolioModel(portfolioData.model || risk);
}

async function loadPortfolioModel() {
    const token = portfolioRequest;
    try {
        const model = await api("/api/portfolio/model");
        if (token !== portfolioRequest || !model) return;
        portfolioData.model = model;
        renderPortfolioModel(model);
        if (model.available === false) document.getElementById("portfolio-risk-state").textContent = model.reason || "Risk model unavailable.";
    } catch (e) { if (token === portfolioRequest) document.getElementById("portfolio-risk-state").textContent = e.message; }
}

function renderPortfolioModel(model) {
    const points = portfolioRows(model?.points);
    portfolioDestroyChart("portfolioModel");
    const container = document.getElementById("portfolio-model-comparison");
    container.innerHTML = "";
    if (!model?.available || !points.length || typeof Chart === "undefined") { renderPortfolioMethods(model); return; }
    // One colour per series. The frontier line and the World benchmark were
    // both green, and your own portfolio was the red dot — red reads as a
    // warning, and it is not one. Your portfolio is the larger point.
    const t = chartTheme();
    const point = (items, color, label, r = 6) => ({label, data:items.filter(Boolean).map(p=>({x:p.volatility*100,y:p.return*100})), backgroundColor:color, borderColor:color, pointRadius:r, pointHoverRadius:r + 2, pointStyle:"circle"});
    const datasets = [ {...point(points,t.accent,"Best possible mix",2),showLine:true,borderWidth:2,pointStyle:"line"},
        point([model.current],t.orange,"Your portfolio",8), point([model.benchmark],t.purple,"World index"),
        point([model.hypothetical_80_20],cssVar("--chart-muted"),"80% shares, 20% bonds") ].filter(d=>d.data.length);
    charts.portfolioModel = new Chart(document.getElementById("chart-portfolio-model"),{type:"scatter",data:{datasets},options:{maintainAspectRatio:false,scales:{x:{title:{display:true,text:"Risk: swings a year, %"}},y:{title:{display:true,text:"Expected return a year, %"}}},plugins:{legend:{labels:{usePointStyle:true,boxWidth:8,boxHeight:8}},tooltip:{callbacks:{label:c=>`${c.dataset.label}: ${c.parsed.x.toFixed(1)}% risk, ${c.parsed.y.toFixed(1)}% expected return`}}}}});
    container.innerHTML = (model.same_return?.available ? `<p class="portfolio-headline">For the same expected return (${portfolioPercent(model.same_return.return)}), the best mix would swing <b>${(model.same_return.risk_reduction*100).toFixed(1)} percentage points</b> less a year.</p>` : `<p class="portfolio-note">${portfolioEsc(model.same_return?.reason || "Same-return comparison unavailable.")}</p>`) + `<p class="portfolio-note">Your point covers ${portfolioPercent(model.coverage)} of your investments, scaled up to 100%. Bonds are shown as a what-if; you hold none. Costs and taxes are left out. At today's mix the model's long-run growth is about ${portfolioPercent(model.current.compound_approx)} a year — an estimate from assumptions, not a forecast.</p>`;
    renderPortfolioMethods(model);
}

function renderPortfolioMethods(model) {
    const risk = portfolioData?.risk || {}, market = portfolioData?.market || {}, sensitivity = model?.sensitivity || {};
    const cases = Object.entries(sensitivity).map(([name,p]) => {
        if (!p) return `<li>${portfolioEsc(name.replaceAll("_"," "))}: unavailable.</li>`;
        if (name === "last36_months") return `<li>Last 36 months: current volatility ${portfolioPercent(p.current_volatility)}, same-return frontier ${portfolioPercent(p.frontier_volatility)}.</li>`;
        return `<li>${portfolioEsc(name.replaceAll("_"," "))}: same-return frontier volatility ${portfolioPercent(p.volatility)} under the changed assumptions.</li>`;
    }).join("");
    const snapshots = portfolioRows(portfolioData?.history).map(h=>`<tr><td>${portfolioDate(h.date)}</td><td>${h.risk?.available?portfolioPercent(h.risk.volatility):"Unavailable"}</td><td>${portfolioPercent(h.risk?.coverage)}</td></tr>`).join("");
    const weights = model?.same_return?.alternative || {};
    document.getElementById("portfolio-methods").innerHTML = `<p>Historical risk is a hypothetical monthly rebalanced backtest of the covered proxy mix, not your realised performance. Sample ${portfolioMonth(risk.start)} to ${portfolioMonth(risk.end)}, ${risk.n||0} common monthly returns. Monthly sample covariance × 12 captures correlations. Monthly drawdown can miss losses within a month.</p><p>Prices are adjusted for distributions and splits as supplied by Yahoo. USD prices are divided by matching EUR/USD rates. Cached public data refreshed ${market.refreshed_at ? portfolioDate(market.refreshed_at) : "never"}. No private balances or account identifiers leave Balance.</p><ul>${portfolioRows(market.proxies).map(p=>`<li>${portfolioEsc(p.group)} → ${portfolioEsc(p.symbol)} (${portfolioEsc(p.currency)}): Yahoo adjusted close.</li>`).join("")}</ul><p>Nordic country ETFs differ from Nordnet indices; broad EM includes China and differs from ex-China. World approximates Nordea's active global fund. Proxy coverage does not establish exact holdings performance.</p><p>The model uses explicit annual arithmetic assumptions, long-only weights summing to 100%, no borrowing and the edited caps. Approximate compound growth subtracts half the variance from arithmetic return. Optimiser weights are diagnostics and may change with the assumptions.</p><ul>${cases}</ul><p class="portfolio-model-weights">Same-return model weights: ${Object.entries(weights).map(([k,v])=>`${portfolioEsc(k)} ${portfolioPercent(v)}`).join(" · ") || "unavailable"}</p><p>Snapshot mix risk uses the same ${risk.n||0}-month sample for each recorded allocation. It estimates composition changes retrospectively, not what was known on each date.</p><table class="portfolio-drift-table"><thead><tr><th>Snapshot</th><th>Proxy volatility</th><th>Coverage</th></tr></thead><tbody>${snapshots}</tbody></table><p>Historical look-through uses current cached fund composition. Other undisclosed countries, fund cash and unclassified investments remain unknown. Fund costs exclude platform fees, trading costs, taxes and personal discounts. HHI and effective holdings describe instrument concentration, not independent underlying companies.</p>` + (market.warnings?.length?`<p>${market.warnings.map(portfolioEsc).join("<br>")}</p>`:"");
}

function renderPortfolioAssumptions() {
    const m = portfolioSettings?.model || {}, returns = m.returns || {}, max = m.max_weights || {};
    document.getElementById("portfolio-assumptions").innerHTML = `<div class="portfolio-assumption-grid"><label>Risk-free %<input class="form-input" data-model="risk_free" value="${Number((Number(m.risk_free || 0) * 100).toFixed(3))}" type="text" inputmode="decimal" autocomplete="off"></label><label>History months<span class="pf-select"><select class="form-input" data-model="months"><option ${m.months === 36 ? "selected" : ""}>36</option><option ${m.months === 60 || !m.months ? "selected" : ""}>60</option></select>${PF_CHEV}</span></label><label class="portfolio-check"><input data-model="include_bonds" type="checkbox" ${m.include_bonds ? "checked" : ""}> Include bonds</label>${Object.entries(returns).map(([k, v]) => `<label>${portfolioEsc(k)} expected return %<input class="form-input portfolio-return" data-key="${portfolioEsc(k)}" value="${Number((Number(v) * 100).toFixed(3))}" type="text" inputmode="decimal" autocomplete="off"></label><label>${portfolioEsc(k)} maximum %<input class="form-input portfolio-cap" data-key="${portfolioEsc(k)}" value="${Number((Number((m.max_weights || {})[k] ?? 1) * 100).toFixed(3))}" type="text" inputmode="decimal" autocomplete="off"></label>`).join("")}</div><button class="btn btn-primary btn-sm" onclick="savePortfolioSettings()">Save assumptions</button>`;
}

function renderPortfolioPerformance() {
    const p = portfolioData?.performance || {}, el = document.getElementById("portfolio-performance");
    // No card at all until there is a return to show: an empty card saying
    // what is missing took half a row. The reason moves to the ledger line,
    // which is where the missing data gets entered.
    const card = document.getElementById("portfolio-performance-card");
    const quality = document.getElementById("portfolio-quality-card");
    if (card) card.hidden = !p.available;
    quality?.classList.toggle("portfolio-span-2", !p.available);
    if (!p.available) { el.innerHTML = ""; portfolioPerformanceReason = p.reason || ""; return; }
    portfolioPerformanceReason = "";
    el.innerHTML = `<div class="portfolio-concentration"><span>Return a year, after money in and out</span><b>${portfolioPercent(p.mwr)}</b></div><div class="portfolio-concentration"><span>Money put in</span><b>${portfolioMoney(p.net_flows)}</b></div><div class="portfolio-concentration"><span>Investment gains</span><b>${portfolioMoney(p.gains)}</b></div><div class="portfolio-concentration"><span>Period</span><b>${portfolioDate(p.start)} – ${portfolioDate(p.end)}</b></div>`;
}

function renderPortfolioFlows() {
    const el = document.getElementById("portfolio-flows"), flows = portfolioRows(portfolioData?.flows), accounts = portfolioRows(portfolioData?.accounts);
    const s = portfolioSettings || {};
    const summary = document.getElementById("portfolio-flows-summary");
    if (summary) summary.textContent = (flows.length ? `${flows.length} flow${flows.length === 1 ? "" : "s"} recorded` : "No flows recorded")
        + (portfolioPerformanceReason ? ". Performance shows once the ledger is complete." : "");
    // Dates are day-first text boxes with the app's calendar, like every other
    // date in Balance: <input type="date"> draws month-first under en_FI.
    const dateBox = (id, value, ph) => `<span class="date-field"><input type="text" inputmode="numeric" autocomplete="off" class="form-input" id="${id}" placeholder="${ph}" value="${value ? isoToFi(value) : ""}" onclick="openDatePicker(this)" onfocus="openDatePicker(this)">${PF_CAL}</span>`;
    el.innerHTML = `<div class="portfolio-flow-form"><span class="pf-select"><select class="form-input" id="portfolio-flow-account">${accounts.filter(a => a.included !== false && !a.emergency).map(a => `<option value="${a.id}">${portfolioEsc(a.name)}</option>`).join("")}</select>${PF_CHEV}</span>${dateBox("portfolio-flow-date", "", "Date")}<input class="form-input" id="portfolio-flow-amount" type="text" inputmode="decimal" autocomplete="off" placeholder="+ put in / − taken out"><button class="btn btn-primary btn-sm" onclick="addPortfolioFlow()">Add flow</button></div><div class="portfolio-flow-complete"><span>Use this only after checking the ledger is complete for the whole period.</span>${dateBox("portfolio-flow-from", s.flow_complete_from, "From")}<span>to</span>${dateBox("portfolio-flow-to", s.flow_complete_to, "To")}<label class="portfolio-confirm"><input id="portfolio-flow-confirm" type="checkbox"> I confirm all contributions and withdrawals in this period are recorded</label><button class="btn btn-secondary btn-sm" onclick="savePortfolioFlowPeriod()">Save period</button></div>` + (flows.length ? flows.map(f => `<div class="portfolio-flow-row"><span>${portfolioDate(f.date)} · ${portfolioEsc(accounts.find(a => String(a.id) === String(f.account_id))?.name || "Account")}</span><b>${portfolioMoney(f.amount)}</b><button class="btn btn-secondary btn-sm" onclick="deletePortfolioFlow(${f.id})">Delete</button></div>`).join("") : `<div class="portfolio-muted">No flows recorded.</div>`);
}
function togglePortfolioFlows() { const el = document.getElementById("portfolio-flows"); el.hidden = !el.hidden; }
async function addPortfolioFlow() {
    const date = fiToIso(document.getElementById("portfolio-flow-date").value);
    const amount = portfolioNum(document.getElementById("portfolio-flow-amount").value);
    if (!date) { toast("Pick a date (day.month.year)"); return; }
    if (!Number.isFinite(amount) || amount === 0) { toast("Can't read that amount. Try 500 or −250,50."); return; }
    try { await api("/api/portfolio/flows", { method: "POST", body: { account_id: Number(document.getElementById("portfolio-flow-account").value), date, amount } }); toast("Flow added"); await loadPortfolio(); } catch (e) { toast(e.message); }
}
async function deletePortfolioFlow(id) { try { await api(`/api/portfolio/flows/${id}`, { method: "DELETE" }); toast("Flow deleted"); await loadPortfolio(); } catch (e) { toast(e.message); } }
async function savePortfolioFlowPeriod() { if (!document.getElementById("portfolio-flow-confirm")?.checked) { toast("Confirm that the ledger is complete first."); return; } try { await api("/api/portfolio/settings", { method: "PUT", body: { flow_complete_from: fiToIso(document.getElementById("portfolio-flow-from").value) || null, flow_complete_to: fiToIso(document.getElementById("portfolio-flow-to").value) || null } }); toast("Performance period saved"); await loadPortfolio(); } catch (e) { toast(e.message); } }

async function savePortfolioSettings() {
    const model = { ...(portfolioSettings?.model || {}), risk_free: (portfolioNum(document.querySelector('[data-model="risk_free"]')?.value) || 0) / 100, months: Number(document.querySelector('[data-model="months"]')?.value || 60), include_bonds: !!document.querySelector('[data-model="include_bonds"]')?.checked, returns: {}, max_weights: {} };
    document.querySelectorAll(".portfolio-return").forEach(i => { model.returns[i.dataset.key] = portfolioNum(i.value) / 100; });
    document.querySelectorAll(".portfolio-cap").forEach(i => { model.max_weights[i.dataset.key] = portfolioNum(i.value) / 100; });
    if ([model.risk_free, ...Object.values(model.returns), ...Object.values(model.max_weights)].some(v => !Number.isFinite(v))) { toast("One of the numbers can't be read. Try 7 or 7,5."); return; }
    try { await api("/api/portfolio/settings", { method: "PUT", body: { model } }); toast("Portfolio assumptions saved"); await loadPortfolio(); } catch(e) { toast(e.message); }
}

const PORTFOLIO_REGION_LABELS = { "North America": "US & Canada", "Europe ex Nordics": "Europe", "Emerging markets": "Emerging" };
function portfolioDriftTable(rows) {
    return `<table class="portfolio-drift-table"><thead><tr><th>Allocation</th><th>Current</th><th>After</th><th>Target</th><th>Gap</th></tr></thead><tbody>${rows.map(r=>`<tr><td>${portfolioEsc(PORTFOLIO_REGION_LABELS[r.name] || r.name)}</td><td>${portfolioPercent(r.current)}</td><td>${portfolioPercent(r.after)}</td><td>${portfolioPercent(r.target)}</td><td>${r.gap==null?"—":Math.abs(r.gap)<.001?"On target":`${(Math.abs(r.gap)*100).toFixed(1)} pp ${r.gap>0?"overweight":"underweight"}`}</td></tr>`).join("")}</tbody></table>`;
}
// Target vs actual: a bar per allocation, filled to what you hold, with a
// line at the target and the gap in points and euros. Was a five-column table
// inside the Allocation card; drawn, the over and under read at a glance.
function renderPortfolioCurrentDrift() {
    const basis = document.getElementById("portfolio-allocation-basis").value;
    const label = document.getElementById("portfolio-allocation-basis").selectedOptions[0]?.textContent || "";
    // Mandate targets are compared by what both sides hold underneath (the
    // server's look-through), so a World target and a US fund meet in the
    // same US & Canada bucket instead of reading as "100% over US".
    const lookThrough = basis === "mandate";
    const tag = document.getElementById("portfolio-target-basis");
    if (tag) tag.textContent = lookThrough ? "by underlying region" : `by ${label.toLowerCase()}`;
    const el = document.getElementById("portfolio-current-drift");
    const targets = portfolioSettings?.targets?.[basis];
    if (!targets || !Object.keys(targets).length) {
        el.innerHTML = `<div class="pf-empty"><p class="portfolio-note">No targets set ${label ? `by ${portfolioEsc(label.toLowerCase())}` : ""}. Set the share you want in each, and this shows how far off you are.</p><button class="btn btn-secondary btn-sm" onclick="openPortfolioTargets()">Set targets</button></div>`;
        return;
    }
    const total = Number(portfolioData?.total ?? portfolioData?.listed_value) || 0;
    const rows = portfolioRows(portfolioData?.drift?.[lookThrough ? "exposure" : basis]).filter(r => r.current > 0 || r.target > 0)
        .sort((a, b) => Math.max(b.current, b.target) - Math.max(a.current, a.target));
    const regionLabel = { "North America": "US & Canada", "Europe ex Nordics": "Europe", "Japan & Pacific": "Japan & Pacific", "Emerging markets": "Emerging" };
    // A region takes the colour of the fund type that mostly fills it, so the
    // bars read with the donut's legend.
    const regionColor = { "North America": "US", "Europe ex Nordics": "Europe", "Nordics": "Finland", "Japan & Pacific": "World", "Emerging markets": "EM" };
    const max = Math.max(...rows.map(r => Math.max(r.current, r.target || 0)), 0.01) * 1.08;
    el.innerHTML = rows.map(r => {
        const gap = r.current - (r.target || 0);
        const near = Math.abs(gap) < 0.01;
        const cls = near ? "ok" : gap > 0 ? "over" : "under";
        const txt = near ? "on target" : `${(Math.abs(gap) * 100).toFixed(1)} pp ${gap > 0 ? "over" : "under"}`;
        return `<div class="pf-trow" title="Hold ${portfolioPercent(r.current)}, target ${portfolioPercent(r.target)}">
            <span class="pf-trow-name">${portfolioEsc(lookThrough ? (regionLabel[r.name] || r.name) : r.name)}</span>
            <span class="pf-ttrack"><i style="width:${r.current / max * 100}%;background:${portfolioAllocationColor(lookThrough ? (regionColor[r.name] || r.name) : r.name)}"></i>${r.target ? `<b style="left:${r.target / max * 100}%"></b>` : ""}</span>
            <span class="pf-gap ${cls}">${txt}${near || !total ? "" : `<small>${portfolioMoney(Math.abs(gap) * total)}</small>`}</span>
        </div>`;
    }).join("") + `<p class="portfolio-note pf-tkey"><span class="pf-tkey-line"></span>target · fill is what you hold</p>`
        + (lookThrough ? `<p class="portfolio-note">Funds and targets are split into the regions they hold, using approximate index weights (World is about three-quarters US & Canada), so US shares inside a World fund and a US fund count together.</p>` : "");
}
function openPortfolioTargets() {
    const d = document.getElementById("portfolio-targets-details");
    if (!d) return;
    d.open = true;
    d.scrollIntoView({ behavior: "smooth", block: "center" });
}

// ── Holdings treemap ─────────────────────────────────────────────────
// One tile per holding, area by value, laid out squarified so the tiles stay
// close to square and their labels readable.
let portfolioTreemapMode = "mandate";
let portfolioTreemapObserver = null;
function setPortfolioTreemapMode(mode) {
    portfolioTreemapMode = mode;
    document.querySelectorAll("#portfolio-treemap-mode .seg-btn").forEach(b => b.classList.toggle("active", b.dataset.mode === mode));
    renderPortfolioTreemap();
}
function portfolioSquarify(items, x, y, w, h) {
    const out = [], total = items.reduce((s, i) => s + i.value, 0);
    if (!total || w <= 0 || h <= 0) return out;
    let rest = items.map(i => ({ item: i, area: i.value * w * h / total }));
    const worst = (row, side) => {
        const sum = row.reduce((a, r) => a + r.area, 0), mx = Math.max(...row.map(r => r.area)), mn = Math.min(...row.map(r => r.area));
        return Math.max(side * side * mx / (sum * sum), sum * sum / (side * side * mn));
    };
    while (rest.length) {
        const side = Math.min(w, h);
        let row = [rest[0]], best = worst(row, side), k = 1;
        while (k < rest.length) { const next = row.concat(rest[k]); const v = worst(next, side); if (v > best) break; row = next; best = v; k++; }
        const sum = row.reduce((a, r) => a + r.area, 0);
        if (w >= h) { const cw = sum / h; let cy = y; row.forEach(r => { const rh = r.area / cw; out.push({ ...r, x, y: cy, w: cw, h: rh }); cy += rh; }); x += cw; w -= cw; }
        else { const ch = sum / w; let cx = x; row.forEach(r => { const rw = r.area / ch; out.push({ ...r, x: cx, y, w: rw, h: ch }); cx += rw; }); y += ch; h -= ch; }
        rest = rest.slice(row.length);
    }
    return out;
}
// Fee rate as a colour: the app's green at 0%, amber in the middle, red at
// 0.6% a year and up; grey when the cost is not known.
function portfolioCostColor(rate) {
    const dark = document.documentElement.getAttribute("data-theme") === "dark";
    if (rate == null) return dark ? "#4a4a4a" : "#c9ccd3";
    const stops = dark ? [[95, 166, 131], [201, 166, 92], [201, 107, 112]] : [[0, 160, 107], [240, 166, 30], [224, 68, 91]];
    const t = Math.min(Math.max(rate / 0.006, 0), 1);
    const [a, b, u] = t < 0.5 ? [stops[0], stops[1], t * 2] : [stops[1], stops[2], (t - 0.5) * 2];
    return `rgb(${a.map((c, i) => Math.round(c + (b[i] - c) * u)).join(",")})`;
}
// White or near-black text, whichever reads on the tile: yellow and light
// blue tiles need dark text, the rest light.
function portfolioInk(color) {
    let r, g, b;
    const m = /^#([0-9a-f]{6})$/i.exec(color);
    if (m) { r = parseInt(m[1].slice(0, 2), 16); g = parseInt(m[1].slice(2, 4), 16); b = parseInt(m[1].slice(4, 6), 16); }
    else { [r, g, b] = (color.match(/\d+/g) || [0, 0, 0]).map(Number); }
    const lin = c => { c /= 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b) > 0.4 ? "#141414" : "#ffffff";
}
const portfolioShortName = n => String(n || "").replace(" UCITS ETF", "").replace(" — unclassified", "").replace("iShares Core ", "iShares ");
function renderPortfolioTreemap() {
    const el = document.getElementById("portfolio-treemap"), key = document.getElementById("portfolio-treemap-key");
    if (!el) return;
    const items = portfolioRows(portfolioData?.holdings).filter(h => h.value > 0).sort((a, b) => b.value - a.value);
    if (!items.length) { el.innerHTML = `<div class="portfolio-muted">No holdings recorded.</div>`; key.innerHTML = ""; return; }
    // Redraw when the card changes width; made on first draw rather than at
    // load, so the page's load-time listeners stay the ones index.html lists.
    if (!portfolioTreemapObserver && typeof ResizeObserver !== "undefined") {
        let lastW = 0;
        portfolioTreemapObserver = new ResizeObserver(() => { if (Math.abs(el.clientWidth - lastW) > 2) { lastW = el.clientWidth; renderPortfolioTreemap(); } });
        portfolioTreemapObserver.observe(el);
    }
    const W = el.clientWidth, H = el.clientHeight;
    if (!W || !H) return;
    const cost = portfolioTreemapMode === "cost";
    el.innerHTML = portfolioSquarify(items, 0, 0, W, H).map((t, i) => {
        const h = t.item;
        const bg = cost ? portfolioCostColor(h.annual_cost) : portfolioAllocationColor(h.mandate || "Unknown");
        const size = (t.w < 38 || t.h < 26) ? "tiny" : (t.w < 76 || t.h < 46) ? "small" : "";
        return `<div class="pf-tile ${size}" data-i="${i}" style="left:${t.x}px;top:${t.y}px;width:${t.w}px;height:${t.h}px;background:${bg};color:${portfolioInk(bg)}"><b>${portfolioEsc(portfolioShortName(h.name))}</b><span>${portfolioMoney(h.value)} · ${portfolioPercent(h.weight)}</span></div>`;
    }).join("");
    portfolioHoverEnd();
    portfolioHoverBind(el.querySelectorAll(".pf-tile"), el, (tip, n) => {
        const h = items[Number(n.dataset.i)];
        tip.innerHTML = `<b>${portfolioEsc(h.name)}</b><div><span>Value</span><i>${portfolioMoney(h.value)}</i></div><div><span>Weight</span><i>${portfolioPercent(h.weight)}</i></div><div><span>Mandate</span><i>${portfolioEsc(h.mandate || "—")}</i></div><div><span>Yearly cost</span><i>${h.annual_cost == null ? "unknown" : `${(h.annual_cost * 100).toFixed(2)}% · ${(h.value * h.annual_cost).toLocaleString("fi-FI", { maximumFractionDigits: 2 })} €`}</i></div>${h.estimated ? `<div><span>Split</span><i>estimated</i></div>` : ""}`;
    });
    const alloc = portfolioRows(portfolioData?.allocation?.mandate);
    key.innerHTML = cost
        ? `<div class="pf-scale">0%<span style="background:linear-gradient(90deg,${portfolioCostColor(0)},${portfolioCostColor(0.003)},${portfolioCostColor(0.006)})"></span>0.6% a year or more<i style="background:${portfolioCostColor(null)}"></i>cost unknown</div>`
        : `<div class="pf-key">${alloc.map(a => `<span><i style="background:${portfolioAllocationColor(a.name)}"></i>${portfolioEsc(a.name)} ${portfolioPercent(a.weight)}</span>`).join("")}</div>`;
}
function portfolioTip() {
    let tip = document.getElementById("pf-tip");
    if (!tip) { tip = document.createElement("div"); tip.id = "pf-tip"; tip.className = "pf-tip"; tip.setAttribute("role", "tooltip"); document.body.appendChild(tip); }
    return tip;
}

// The Portfolio hovers keep the Dashboard's timing (core.js): the first box
// waits HOVER_CARD_DELAY, and once one is open the next in the same widget
// shows at once, until HOVER_COOL_MS after the last one closes. They also
// appear, glide and fade through popShow/popHide, as the Dashboard cards do.
// The box is placed once, by the pointer where it entered, and glides when
// the pointer moves on to the next tile or fee.
const portfolioHover = { timer: 0, el: null };
function portfolioHoverBind(nodes, scope, fill) {
    nodes.forEach(n => {
        n.onmouseenter = e => portfolioHoverStart(n, scope, fill, e.clientX, e.clientY, false);
        n.onmouseleave = () => portfolioHoverEnd();
        n.onfocus = () => { const r = n.getBoundingClientRect(); portfolioHoverStart(n, scope, fill, r.left, r.bottom, true); };
        n.onblur = () => portfolioHoverEnd();
    });
}
function portfolioHoverStart(trigger, scope, fill, x, y, now) {
    clearTimeout(portfolioHover.timer);
    portfolioHover.el = trigger;
    const show = () => {
        if (portfolioHover.el !== trigger || !trigger.isConnected) return;
        const tip = portfolioTip();
        fill(tip, trigger);
        const left = Math.max(8, Math.min(x + 14, window.innerWidth - tip.offsetWidth - 8));
        const top = Math.max(8, Math.min(y + 14, window.innerHeight - tip.offsetHeight - 8));
        popShow(tip, left, top, "below");
        hoverShown(scope);
    };
    if (now || hoverWarm(scope)) show();
    else portfolioHover.timer = setTimeout(show, HOVER_CARD_DELAY);
}
function portfolioHoverEnd() {
    clearTimeout(portfolioHover.timer);
    if (!portfolioHover.el) return;
    portfolioHover.el = null;
    const tip = document.getElementById("pf-tip");
    if (tip && popHide(tip)) hoverHidden();
}

// ── Where the yearly fees go ─────────────────────────────────────────
// The headline cost split by fund, largest first. Funds under 0.50 € a year
// and funds with no known cost are named in one line under the bars.
function renderPortfolioFees() {
    const el = document.getElementById("portfolio-fees");
    if (!el) return;
    const all = portfolioRows(portfolioData?.holdings);
    const rows = all.filter(h => h.annual_cost != null).map(h => ({ ...h, fee: h.value * h.annual_cost })).sort((a, b) => b.fee - a.fee);
    const total = rows.reduce((s, r) => s + r.fee, 0);
    document.getElementById("portfolio-fees-total").textContent = rows.length ? `${total.toLocaleString("fi-FI", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} € a year` : "";
    if (!rows.length) { el.innerHTML = `<div class="portfolio-muted">No fund costs known yet.</div>`; return; }
    const shown = rows.filter(r => r.fee >= 0.5), small = rows.filter(r => r.fee < 0.5), unknown = all.filter(h => h.annual_cost == null);
    const max = Math.max(...shown.map(r => r.fee), 0.01);
    const euros = v => `${v.toLocaleString("fi-FI", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €`;
    el.innerHTML = shown.map(r => `<div class="pf-frow">
            <span class="pf-frow-name" title="${portfolioEsc(r.name)}">${portfolioEsc(portfolioShortName(r.name))}<small>${(r.annual_cost * 100).toFixed(2)}%</small></span>
            <span class="pf-ftrack"><i style="width:${r.fee / max * 100}%;background:${portfolioCostColor(r.annual_cost)}"></i></span>
            <span class="pf-fval">${euros(r.fee)}<small>${Math.round(r.fee / total * 100)}%</small></span>
        </div>`).join("")
        + `<p class="portfolio-note pf-fnote">${small.length ? `${small.length} fund${small.length === 1 ? " costs" : "s cost"} under 0.50 € a year: ${small.map(f => portfolioEsc(portfolioShortName(f.name))).join(", ")}.` : ""}${unknown.length ? ` Cost unknown for ${unknown.map(u => portfolioEsc(portfolioShortName(u.name))).join(", ")}.` : ""}</p>`;
}
function changePortfolioBasis() {
    renderPortfolioAllocation(); renderPortfolioTargets(); renderPortfolioCurrentDrift();
    if (portfolioLastPreview) renderPortfolioPreview(portfolioLastPreview);
}
function renderPortfolioPreview(data) {
    const basis = document.getElementById("portfolio-allocation-basis").value;
    // By underlying region for mandate targets, the same comparison as the
    // Target vs actual card.
    const key = basis === "mandate" && data.drift?.exposure ? "exposure" : basis;
    document.getElementById("portfolio-preview-result").innerHTML = `<strong>${portfolioMoney(data.after.total)}</strong> after ${data.steps} monthly contribution${data.steps === 1 ? "" : "s"} of ${portfolioMoney(data.amount)}.${portfolioDriftTable(portfolioRows(data.drift?.[key]))}<p class="portfolio-note">${portfolioEsc(data.assumptions)}</p>`;
}
async function previewPortfolioContribution() {
    const token = ++portfolioPreviewRequest, revision = portfolioRequest;
    const result = document.getElementById("portfolio-preview-result");
    const amount = portfolioNum(document.getElementById("portfolio-preview-amount").value);
    const steps = portfolioNum(document.getElementById("portfolio-preview-steps").value);
    if (!Number.isFinite(amount) || amount <= 0) { result.textContent = "Can't read that amount. Try 500 or 250,50."; return; }
    if (!Number.isInteger(steps) || steps < 1 || steps > 120) { result.textContent = "Months must be a whole number from 1 to 120."; return; }
    result.textContent = "Calculating preview…";
    try {
        const data = await api("/api/portfolio/preview",{method:"POST",body:{amount,key:document.getElementById("portfolio-preview-holding").value,steps}});
        if (token!==portfolioPreviewRequest || revision!==portfolioRequest) return;
        portfolioLastPreview=data; renderPortfolioPreview(data);
    } catch(e) { if (token===portfolioPreviewRequest) result.textContent=e.message; }
}

async function refreshPortfolioMarket() {
    try { const result = await api("/api/portfolio/refresh", { method: "POST" }); if (result?.status === "error") { toast(result.warning || "Market refresh failed"); } else { toast(result?.warnings?.length ? "Market data refreshed with warnings" : "Market data refreshed"); } await loadPortfolio(); } catch (e) { toast(e.message); }
}
