// Balance — dashboard.js
//
// The Dashboard: month notes, the cards, the category breakdowns and
// their baselines, the summary table and the heatmap.
//
// One of the ordered classic scripts index.html loads. They share one global
// scope on purpose: index.html wires ~95 inline handlers straight to these
// names, so these are plain scripts and not modules.

// ── Month Notes ─────────────────────────────────────────────────────
async function loadMonthsWithNotes() {
    const months = await api("/api/notes");
    monthsWithNotes = new Set(months);
}

function openNoteModal(month) {
    api(`/api/notes/${month}`).then(data => {
        const label = monthLabelFull(month);
        const note  = data.note || "";
        const html = `<div class="modal-overlay" onclick="if(event.target===this)this.remove()">
            <div class="modal">
                <div class="modal-title">Note for ${label}</div>
                <div class="form-group">
                <textarea class="note-textarea" id="modal-note-text" placeholder="Add a note for this month…">${escapeHtml(note)}</textarea>
                </div>
                <div class="modal-actions">
                    <button class="btn btn-secondary" onclick="this.closest('.modal-overlay').remove()">Cancel</button>
                    <button class="btn btn-primary" onclick="saveNote('${month}')">Save</button>
                </div>
            </div>
        </div>`;
        document.body.insertAdjacentHTML("beforeend", html);
        document.getElementById("modal-note-text").focus();
    });
}

async function saveNote(month) {
    const note = document.getElementById("modal-note-text").value;
    await api(`/api/notes/${month}`, { method: "PUT", body: { note } });
    if (note.trim()) monthsWithNotes.add(month);
    else monthsWithNotes.delete(month);
    closeTopOverlay();
    renderSummaryTable(cachedMonthly);
    toast("Note saved");
}

// ── Dashboard ───────────────────────────────────────────────────────
// CHART_COLORS (the active category palette) is defined with the palette
// registry near the top of the file and is user-selectable in Settings.

let yearViewCollapsed = {};
let showYearView = false;
let cachedMonthly = [];
// The months each category card last drew, by type, so a click on a bar opens
// a drill-down over the same months the bar was measured over.
const breakdownMonthsByType = { expense: [], income: [] };

// Every card on this page owns its own period (state in period.js,
// `cardPeriods`). loadDashboard() loads the data, then draws each card from its
// own state; setCardPeriod() redraws one card.
async function loadDashboard() {
    const [monthly, topExpenses] = await Promise.all([
        api("/api/dashboard/monthly-summary"),
        api("/api/dashboard/top-expenses"),
    ]);

    cachedMonthly = monthly;
    await loadMonthsWithNotes();
    renderAllCardPeriods();

    const [expenseBreakdown, incomeBreakdown] = await Promise.all([
        api(breakdownUrl("expense")),
        api(breakdownUrl("income")),
    ]);

    const rows = overviewRows();
    renderSummaryCards(rows);
    renderMonthlyChart(rows);
    renderCategoryBars(expenseBreakdown);
    renderTrendsChart(topExpenses);
    renderSummaryTable(monthly);
    renderIncomeBars(incomeBreakdown);
    await loadHeatmap();
    if (typeof loadDashboardCpiCard === "function") await loadDashboardCpiCard();
}

// The monthly rows inside the Monthly Overview card's period.
function overviewRows() {
    const months = periodMonths(cardPeriods.overview);
    return cachedMonthly.filter(r => months.includes(r.month));
}

// The breakdown request for one category card. An empty month list (no data
// yet) leaves the endpoint's own fallback, the latest month, to answer.
function breakdownUrl(type) {
    const months = periodMonths(cardPeriods[type]);
    const params = new URLSearchParams();
    if (type === "income") params.set("type", "income");
    if (months.length) params.set("months", months.join(","));
    const qs = params.toString();
    return "/api/dashboard/category-breakdown" + (qs ? `?${qs}` : "");
}

function renderSummaryCards(monthly) {
    const container = document.getElementById("summary-cards");
    const months = [...new Set(monthly.map(r => r.month))].sort();
    const latest = months[months.length - 1];

    if (!latest) {
        container.innerHTML = `
            <div class="summary-card"><div class="label">Income</div><div class="value income money">${fmt(0)}</div></div>
            <div class="summary-card"><div class="label">Expenses</div><div class="value expense money">${fmt(0)}</div></div>
            <div class="summary-card"><div class="label">Net</div><div class="value money">${fmt(0)}</div></div>`;
        return;
    }

    const totalIncome  = monthly.filter(r => r.type === "income").reduce((s, r) => s + r.total, 0);
    const totalExpense = monthly.filter(r => r.type === "expense").reduce((s, r) => s + r.total, 0);
    const totalInvest  = monthly.filter(r => r.type === "investment").reduce((s, r) => s + r.total, 0);
    const net = totalIncome - totalExpense;
    const avgExpense = totalExpense / months.length;
    // Savings rate treats money moved into Investments as saved, not spent —
    // so it's added back on top of the plain net (income − all expenses).
    const savedNet = net + totalInvest;
    const savingsRate = totalIncome > 0 ? ((savedNet / totalIncome) * 100).toFixed(1) : "0.0";

    container.innerHTML = `
        <div class="summary-card"><div class="label">Total Income</div><div class="value income money">+${fmt(totalIncome)}</div></div>
        <div class="summary-card"><div class="label">Total Expenses</div><div class="value expense money">${fmt(totalExpense)}</div></div>
        <div class="summary-card"><div class="label">Net</div><div class="value net money ${net >= 0 ? "positive" : "negative"}">${net >= 0 ? "+" : ""}${fmt(net)}</div></div>
        <div class="summary-card"><div class="label">Savings Rate</div><div class="value ${savedNet >= 0 ? "positive" : "negative"}" title="Net savings incl. money invested, as a share of income">${savingsRate}%</div></div>
        <div class="summary-card"><div class="label">Avg. Monthly Expense</div><div class="value expense money">${fmt(avgExpense)}</div></div>`;
}

function renderMonthlyChart(monthly) {
    const ctx = document.getElementById("chart-monthly");
    if (charts.monthly) charts.monthly.destroy();
    const theme = chartTheme();

    const months = [...new Set(monthly.map(r => r.month))].sort();
    const incomeData  = months.map(m => monthly.filter(r => r.month === m && r.type === "income").reduce((s, r) => s + r.total, 0));
    const expenseData = months.map(m => monthly.filter(r => r.month === m && r.type === "expense").reduce((s, r) => s + r.total, 0));
    const diffData    = months.map((_, i) => incomeData[i] - expenseData[i]);
    const yMax        = Math.max(...incomeData, ...expenseData) * 1.15;

    const fontSize   = months.length > 18 ? 9 : months.length > 12 ? 10 : 11;
    // Without a cap, one month's two bars stretch to half the card each. The cap
    // alone is not enough there: with a single category Chart.js measures the
    // slot from the gap between neighbours, has none to measure, and on the
    // first paint after load settles on a sliver. An explicit thickness skips
    // that measurement, so the bar is the width we asked for either way.
    const barSizing = months.length === 1
        ? { barThickness: 72 }
        : { maxBarThickness: 72 };
    // Room for the net-difference badges, kept BETWEEN the legend and the bars.
    // Layout padding sits outside the legend and pushes it down the card, so the
    // legend's own fitted height grows by the same amount instead.
    const BADGE_ROOM = 44;
    const diffPlugin = {
        id: "monthlyDiffLabels",
        beforeLayout(chart) {
            const lg = chart.legend;
            if (!lg || lg._badgeRoom) return;
            lg._badgeRoom = true;
            const fit = lg.fit;
            lg.fit = function () { fit.call(this); this.height += BADGE_ROOM; };
        },
        afterDatasetsDraw(chart) {
            const { ctx: c, scales } = chart;
            const m0 = chart.getDatasetMeta(0);
            const m1 = chart.getDatasetMeta(1);
            const bottom = chart.chartArea.bottom;
            c.save();
            c.textAlign = "center";
            c.textBaseline = "middle";

            // Inside-bar value labels — drawn only when the value fits INSIDE the
            // bar both vertically (tall enough) and horizontally (narrower than the
            // bar), so the number never spills outside a slim bar.
            const barFs = months.length > 18 ? 8 : months.length > 12 ? 9 : 10;
            c.font = `600 ${barFs}px -apple-system, BlinkMacSystemFont, sans-serif`;
            // Privacy Mode: leave the bars, hide the euro labels painted on them.
            if (!isPrivacyOn()) {
                [[m0, incomeData, cssVar("--bar-income-text")], [m1, expenseData, cssVar("--bar-expense-text")]].forEach(([meta, data, color]) => {
                    data.forEach((val, i) => {
                        if (!val) return;
                        const bar = meta.data[i];
                        if (!bar) return;
                        const barH = bottom - bar.y;
                        const label = fmt(val);
                        const labelH = barFs + 4;
                        if (barH < labelH + 8) return;                      // bar too short
                        if (c.measureText(label).width > bar.width - 4) return; // too narrow
                        c.fillStyle = color;
                        c.fillText(label, bar.x, bar.y + labelH);
                    });
                });

                // Net diff badge above each month — drawn only when the pill fits within
                // the month's column width, so badges never overlap or spill on dense
                // ranges (e.g. 18+ months). Exact values are always in the tooltip.
                const padX = 6, padY = 3, radius = 4, gap = 8;
                const slotW = (chart.chartArea.right - chart.chartArea.left) / Math.max(1, months.length);
                c.font = `600 ${fontSize}px -apple-system, BlinkMacSystemFont, sans-serif`;
                diffData.forEach((diff, i) => {
                    const b0 = m0.data[i], b1 = m1.data[i];
                    if (!b0 || !b1) return;
                    const label  = (diff >= 0 ? "+" : "") + fmt(diff);
                    const x      = scales.x.getPixelForValue(i);
                    const bh     = fontSize + padY * 2;
                    const topBar = Math.min(b0.y, b1.y);
                    const cy     = Math.max(chart.chartArea.top + bh / 2 + 2, topBar - gap - bh / 2);
                    const w      = c.measureText(label).width;
                    if (w + padX * 2 > slotW - 2) return;                  // wouldn't fit the column
                    const bx     = x - w / 2 - padX;
                    const by     = cy - bh / 2;
                    const bw     = w + padX * 2;
                    const color  = diff >= 0 ? theme.green : theme.red;
                    c.beginPath();
                    c.roundRect(bx, by, bw, bh, radius);
                    c.fillStyle   = diff >= 0 ? rgbaVar("--green", 0.14) : rgbaVar("--red", 0.12);
                    c.fill();
                    c.strokeStyle = diff >= 0 ? rgbaVar("--green", 0.45) : rgbaVar("--red", 0.40);
                    c.lineWidth   = 1;
                    c.stroke();
                    c.fillStyle = color;
                    c.fillText(label, x, cy);
                });
            }
            c.restore();
        },
    };

    charts.monthly = new Chart(ctx, {
        type: "bar",
        plugins: [diffPlugin],
        data: {
            labels: months.map(monthLabel),
            datasets: [
                { label: "Income",   data: incomeData,  backgroundColor: cssVar("--bar-income"), borderRadius: 6, borderSkipped: false, ...barSizing },
                { label: "Expenses", data: expenseData, backgroundColor: cssVar("--bar-expense"), borderRadius: 6, borderSkipped: false, ...barSizing },
            ],
        },
        options: {
            ...chartOptions(),
            // A click on a month's bars points both category cards at that
            // month. Only a click ON a bar counts (intersect), the same rule
            // the hover already follows, so the empty space stays inert.
            onClick(evt, _els, chart) {
                const hit = chart.getElementsAtEventForMode(evt, "index", { intersect: true }, false);
                if (!hit.length) return;
                const month = months[hit[0].index];
                if (month) setCategoryCardsMonth(month);
            },
            onHover(evt, _els, chart) {
                const hit = chart.getElementsAtEventForMode(evt, "index", { intersect: true }, false);
                chart.canvas.style.cursor = hit.length ? "pointer" : "default";
            },
            scales: {
                x: { grid: { display: false }, ticks: { font: { size: 11, family: "-apple-system, BlinkMacSystemFont, sans-serif" }, color: theme.tick }, border: { display: false } },
                y: { display: false, max: yMax },
            },
            plugins: {
                ...chartOptions().plugins,
                tooltip: {
                    callbacks: {
                        footer(items) {
                            const i = items[0]?.dataIndex;
                            if (i === undefined) return "";
                            const diff = diffData[i];
                            return `Difference: ${diff >= 0 ? "+" : ""}${fmt(diff)}`;
                        },
                    },
                },
            },
        },
    });
}

// Expenses and Income share one renderer: same bars, same period, same
// drill-down. Only the data and the empty-state wording differ.
function renderCategoryBars(breakdown) { renderBreakdownBars("category-bars", breakdown, "expense"); }
function renderIncomeBars(breakdown)   { renderBreakdownBars("income-bars",   breakdown, "income"); }

function renderBreakdownBars(containerId, breakdown, type) {
    dismissBreakdownHoverCard();
    // Capture which months this breakdown covers so drill-down can match
    breakdownMonthsByType[type] = breakdown.months || (breakdown.month ? [breakdown.month] : []);

    const container = document.getElementById(containerId);
    if (!container) return;
    ensureBreakdownHoverCard();
    if (!breakdown.items || breakdown.items.length === 0) {
        container.innerHTML = `<div class="empty-state"><p>No ${type === "income" ? "income" : "expenses"} for this period</p></div>`;
        return;
    }
    const total = breakdown.items.reduce((s, i) => s + i.total, 0);
    // The track has to hold the baseline tick as well as the bar, so it is
    // scaled by whichever is larger. Scaling by the bars alone would push a
    // tick for an over-median month clean off the end of its own track.
    const max = Math.max(...breakdown.items.map(i => Math.max(i.total, i.median || 0)));
    // One quiet bar color; the category's identity color lives in the label
    // dot (design #8). Bars keep a minimum width so tail rows stay visible.
    const fill = cssVar("--bar-category");
    const months = (breakdown.months || (breakdown.month ? [breakdown.month] : []))
        .filter(Boolean).slice().sort();
    const period = breakdownPeriodLabel(breakdown, months, breakdown.year);
    container.innerHTML = breakdown.items.map((item, index) => {
        const pct   = ((item.total / total) * 100).toFixed(1);
        const width = Math.max(2, (item.total / max) * 100).toFixed(1);
        // Match the type as well as the name — "Other" and "Investments" exist
        // on both sides, and the wrong id would drill into the wrong category.
        const catId = categories.find(c => c.name === item.name && c.type === type)?.id ?? "";
        const { tick, delta, hot } = baselineMarks(item, max, type);
        const accessibleName = `${item.name}, ${fmt(item.total)}, ${pct}% of ${type} total. Press Enter or Space to view transactions.`;
        return `<div class="cat-bar-row" role="button" tabindex="0" aria-label="${escapeHtml(accessibleName)}" data-breakdown-row="${index}">
        <div class="cat-bar-label">${categoryIcon({ id: catId, name: item.name })}<span class="cat-bar-name" title="${escapeHtml(item.name)}">${escapeHtml(item.name)}</span></div>
            <div class="cat-bar-track"><div class="cat-bar-fill${hot ? " over" : ""}" style="width:${width}%${hot ? "" : `;background:${fill}`}"></div>${tick}</div>
            <div class="cat-bar-amount">${fmt(item.total)} <span class="cat-bar-pct-inline">· ${pct}%</span>${delta}</div>
        </div>`;
    }).join("");

    container.querySelectorAll(".cat-bar-row").forEach((row, index) => {
        const item = breakdown.items[index];
        const catId = categories.find(c => c.name === item.name && c.type === type)?.id ?? "";
        row._breakdownHover = { item, type, total, period, months, catId };
        row.addEventListener("pointermove", event => { breakdownPointerX = event.clientX; });
        row.addEventListener("mouseenter", event => {
            breakdownPointerX = event.clientX;
            clearTimeout(breakdownHoverHideTimer);
            requestBreakdownHoverCard(row);
        });
        row.addEventListener("mouseleave", scheduleBreakdownHoverCardDismissal);
        row.addEventListener("focus", () => {
            if (!row.matches(":hover")) breakdownPointerX = null;
            clearTimeout(breakdownHoverHideTimer);
            showBreakdownHoverCard(row);
        });
        row.addEventListener("blur", scheduleBreakdownHoverCardDismissal);
        row.addEventListener("keydown", event => {
            const card = breakdownHoverCardNode;
            const scrollKeys = ["ArrowDown", "ArrowUp", "PageDown", "PageUp", "Home", "End"];
            if (breakdownHoverActiveRow === row && card && !card.hidden
                && card.scrollHeight > card.clientHeight && scrollKeys.includes(event.key)) {
                event.preventDefault();
                if (event.key === "Home") card.scrollTop = 0;
                else if (event.key === "End") card.scrollTop = card.scrollHeight;
                else {
                    const step = event.key.startsWith("Page") ? card.clientHeight * 0.8 : 40;
                    card.scrollTop += ["ArrowUp", "PageUp"].includes(event.key) ? -step : step;
                }
                return;
            }
            if (["Enter", " "].includes(event.key)) {
                event.preventDefault();
                row.click();
            }
        });
        row.addEventListener("click", () => {
            dismissBreakdownHoverCard();
            if (catId) openCategoryDrilldown(catId, item.name, months);
        });
    });
}

let breakdownHoverCardNode = null;
let breakdownHoverActiveRow = null;
let breakdownHoverDismissListenersAttached = false;
let breakdownHoverHideTimer = null;
let breakdownHoverShowTimer = null;
let breakdownPointerX = null;   // last clientX over a row; null for keyboard-only shows

// A cold card waits like the other popups; a warm one swaps at once.
function requestBreakdownHoverCard(row) {
    clearTimeout(breakdownHoverShowTimer);
    if (hoverWarm(row.parentElement)) { showBreakdownHoverCard(row); return; }
    breakdownHoverShowTimer = setTimeout(() => {
        if (row.isConnected && row.matches(":hover")) showBreakdownHoverCard(row);
    }, HOVER_CARD_DELAY);
}

function ensureBreakdownHoverCard() {
    if (!breakdownHoverCardNode || !breakdownHoverCardNode.isConnected) {
        breakdownHoverCardNode = document.getElementById("breakdown-hover-card");
        if (!breakdownHoverCardNode) {
            document.body.insertAdjacentHTML("beforeend", `<div id="breakdown-hover-card" class="breakdown-hover-card" role="tooltip" aria-live="polite" aria-hidden="true" hidden>
                <div class="breakdown-hover-head"><div class="breakdown-hover-category"></div><div class="breakdown-hover-period"></div></div>
                <div class="breakdown-hover-stats">
                    <div><span>Period total</span><strong class="breakdown-hover-total"></strong></div>
                    <div><span>Share of total</span><strong class="breakdown-hover-share"></strong></div>
                </div>
                <div class="breakdown-hover-baseline">
                    <div class="breakdown-hover-baseline-label"></div>
                    <div class="breakdown-hover-comparison"></div>
                    <div class="breakdown-hover-baseline-note"></div>
                </div>
            </div>`);
            breakdownHoverCardNode = document.getElementById("breakdown-hover-card");
        }
        if (!breakdownHoverDismissListenersAttached) {
            breakdownHoverDismissListenersAttached = true;
            breakdownHoverCardNode.addEventListener("mouseenter", () => clearTimeout(breakdownHoverHideTimer));
            breakdownHoverCardNode.addEventListener("mouseleave", scheduleBreakdownHoverCardDismissal);
            window.addEventListener("scroll", dismissBreakdownHoverCardOnScroll, true);
            window.addEventListener("resize", dismissBreakdownHoverCard);
            document.addEventListener("click", event => {
                if (event.target.closest(".nav-item[data-page]")) dismissBreakdownHoverCard();
            });
            // Capture Escape and stop the fullscreen card handler from also
            // closing its card when the user only meant to dismiss this popup.
            document.addEventListener("keydown", event => {
                if (event.key === "Escape" && breakdownHoverCardNode && !breakdownHoverCardNode.hidden) {
                    event.preventDefault();
                    event.stopPropagation();
                    dismissBreakdownHoverCard();
                }
            }, true);
        }
    }
    return breakdownHoverCardNode;
}

function breakdownPeriodLabel(breakdown, months, year) {
    if (year) return `Year ${year}`;
    if (months.length === 1) return monthLabelFull(months[0]);
    if (months.length < 1) return "Selected period";
    const indices = months.map(month => Number(month.slice(0, 4)) * 12 + Number(month.slice(5, 7)));
    const contiguous = indices.every((value, index) => index === 0 || value === indices[index - 1] + 1);
    if (!contiguous) return months.map(monthLabelFull).join(", ");
    const [firstYear, firstMonth] = months[0].split("-").map(Number);
    const [lastYear, lastMonth] = months[months.length - 1].split("-").map(Number);
    const firstName = new Date(firstYear, firstMonth - 1).toLocaleDateString("en-US", { month: "long" });
    const lastName = new Date(lastYear, lastMonth - 1).toLocaleDateString("en-US", { month: "long" });
    return firstYear === lastYear
        ? `${firstName}–${lastName} ${lastYear}`
        : `${firstName} ${firstYear}–${lastName} ${lastYear}`;
}

function showBreakdownHoverCard(row) {
    clearTimeout(breakdownHoverShowTimer);
    const card = ensureBreakdownHoverCard();
    const { item, type, total, period, months, catId } = row._breakdownHover;
    if (breakdownHoverActiveRow && breakdownHoverActiveRow !== row) {
        breakdownHoverActiveRow.removeAttribute("aria-describedby");
    }
    breakdownHoverActiveRow = row;
    const amount = Number(item.total) || 0;
    const share = total > 0 ? amount / total * 100 : 0;
    card.querySelector(".breakdown-hover-category").innerHTML = `${categoryIcon({ id: catId, name: item.name })}<strong>${escapeHtml(item.name)}</strong>`;
    card.querySelector(".breakdown-hover-period").textContent = period;
    card.querySelector(".breakdown-hover-total").textContent = fmt(amount);
    card.querySelector(".breakdown-hover-share").textContent = `${share.toLocaleString("fi-FI", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`;

    const comparison = card.querySelector(".breakdown-hover-comparison");
    const note = card.querySelector(".breakdown-hover-baseline-note");
    const label = card.querySelector(".breakdown-hover-baseline-label");
    if (item.median == null) {
        comparison.className = "breakdown-hover-comparison unavailable";
        label.textContent = "Monthly comparison unavailable";
        if (months.length > 1 || period.startsWith("Year ")) {
            comparison.textContent = "This view combines multiple months.";
            note.textContent = "Choose one month to compare with its previous six-month median.";
        } else {
            comparison.textContent = "Not enough prior history.";
            note.textContent = "At least three prior months with activity are needed.";
        }
    } else {
        const median = Number(item.median) || 0;
        const difference = amount - median;
        const direction = difference > 0 ? "above median" : difference < 0 ? "below median" : "at the monthly median";
        const tone = difference === 0 ? "neutral"
            : (type === "income" ? difference > 0 : difference < 0) ? "good" : "bad";
        comparison.className = `breakdown-hover-comparison ${tone}`;
        comparison.innerHTML = `<strong>${difference === 0 ? "At median" : `${difference > 0 ? "+" : "−"}${fmt(Math.abs(difference))}`}</strong><span>${difference === 0 ? "" : direction}</span><em>${fmt(median)} median</em>`;
        label.textContent = "Compared with monthly median";
        note.textContent = median === 0
            ? "Six prior calendar months; a zero median can still include active months."
            : "Median across the six prior calendar months.";
    }

    card.hidden = false;
    card.setAttribute("aria-hidden", "false");
    row.setAttribute("aria-describedby", card.id);
    positionBreakdownHoverCard(card, row);
    hoverShown(row.parentElement);
    card.scrollTop = 0;
}

function positionBreakdownHoverCard(card, row) {
    // offsetWidth/Height ignore the scale mid-animation; getBoundingClientRect would not.
    card.style.maxHeight = `${Math.max(0, window.innerHeight - 24)}px`;
    const rect = row.getBoundingClientRect();
    const popupWidth = card.offsetWidth, popupHeight = card.offsetHeight;
    const margin = 12;
    let anchorX = rect.left;
    if (breakdownPointerX !== null) anchorX = breakdownPointerX - 16;
    else {
        const fill = row.querySelector(".cat-bar-fill");
        if (fill) anchorX = fill.getBoundingClientRect().right - 16;
    }
    const left = Math.max(margin, Math.min(anchorX, window.innerWidth - popupWidth - margin));
    const spaceBelow = Math.max(0, window.innerHeight - rect.bottom - 10 - margin);
    const spaceAbove = Math.max(0, rect.top - 10 - margin);
    const below = popupHeight <= spaceBelow || spaceBelow >= spaceAbove;
    // Keep long cards beside the row so their pointer surface cannot cover
    // the row's click target. Extra content scrolls inside the card.
    card.style.maxHeight = `${below ? spaceBelow : spaceAbove}px`;
    const height = card.offsetHeight;
    const top = below ? rect.bottom + 10 : rect.top - height - 10;
    const originX = breakdownPointerX !== null ? breakdownPointerX - left : undefined;
    popShow(card, left, Math.max(margin, top), below ? "below" : "above", originX);
}

function dismissBreakdownHoverCard() {
    clearTimeout(breakdownHoverHideTimer);
    clearTimeout(breakdownHoverShowTimer);
    if (breakdownHoverActiveRow) breakdownHoverActiveRow.removeAttribute("aria-describedby");
    breakdownHoverActiveRow = null;
    const card = breakdownHoverCardNode;
    if (card) {
        card.setAttribute("aria-hidden", "true");
        // Stay in the layout while it fades; a quick re-show cancels this.
        if (popHide(card, () => { card.hidden = true; })) hoverHidden();
        else card.hidden = true;
    }
}

function dismissBreakdownHoverCardOnScroll(event) {
    if (breakdownHoverCardNode?.contains(event.target)) return;
    dismissBreakdownHoverCard();
}

function scheduleBreakdownHoverCardDismissal() {
    clearTimeout(breakdownHoverHideTimer);
    clearTimeout(breakdownHoverShowTimer);
    breakdownHoverHideTimer = setTimeout(() => {
        const row = breakdownHoverActiveRow;
        if (row && document.activeElement !== row && !row.matches(":hover") && !breakdownHoverCardNode?.matches(":hover")) {
            dismissBreakdownHoverCard();
        }
    }, 140);
}

// How far off its median a category has to land before the card says anything
// (QUIET_BAND), and before the bar itself takes the warning colour
// (OUTLIER_BAND). Real spending swings; the bands are wide on purpose.
const QUIET_BAND = 0.25;
const OUTLIER_BAND = 0.50;

// "Normal" for a category, drawn on the same track as the month itself: a tick
// where the median sits, and how far this month lands from it. The endpoint
// sends a median only for a single month — over a longer period `median` is
// null and every one of these comes back empty, so the bars draw as they did
// before any of this existed.
function baselineMarks(item, max, type) {
    const empty = { tick: "", delta: "", hot: false };
    if (item.median == null) return empty;

    // A category that never moves has no news in it; saying "0%" beside rent
    // every month teaches the eye to skip the column that carries the news.
    if (item.fixed) return { ...empty, delta: `<span class="cat-bar-delta flat">fixed</span>` };

    // No usual to be off. Reporting a share of zero would be a divide by
    // nothing dressed up as a percentage.
    if (item.median === 0) {
        return { ...empty, delta: `<span class="cat-bar-delta flat">unusual</span>` };
    }

    const ratio  = item.total / item.median;
    const change = ratio - 1;
    // A quarter either way is ordinary month-to-month movement, not a story.
    // It still gets a tick — seeing the month land near its own median is the
    // point — but no number. A tenth, which this used to be, painted most of
    // a real card red and taught the eye to ignore the colour.
    const quiet = Math.abs(change) < QUIET_BAND;
    // Up is bad on spending and good on income. The Trends page already knows
    // this; a rising salary painted red reads as a warning about earning more.
    const good = type === "income" ? change > 0 : change < 0;
    const tone = quiet ? "flat" : good ? "down" : "up";
    // Past a few times over, a percentage stops being readable — "+3726%" is
    // a category you barely ever buy, not a number anyone reads. Say it as a
    // multiple, which is both shorter and how you'd say it out loud.
    const text = quiet ? "as usual"
        : ratio >= 4 ? `${Math.round(ratio)}× usual`
        : `${change > 0 ? "+" : ""}${Math.round(change * 100)}%`;

    return {
        tick: `<span class="cat-bar-tick" style="left:${Math.min(100, (item.median / max) * 100).toFixed(1)}%"></span>`,
        delta: `<span class="cat-bar-delta ${tone}">${text}</span>`,
        // The bar itself only turns colour for a real outlier. Half the card
        // in red says nothing; two rows in red is the card doing its job.
        hot: !good && change >= OUTLIER_BAND,
    };
}

async function openCategoryDrilldown(catId, catName, months = []) {
    if (!catId) return;
    let url = `/api/transactions?category_ids=${catId}&sort=amount&dir=desc&per_page=500`;
    if (months.length > 0) url += `&months=${months.join(",")}`;
    const data = await fetchAllDashboardTransactions(url);
    const rows = data.items || [];
    const total = data.sum_expense + data.sum_income;

    const tableRows = rows.map(r => `
        <tr class="row-clickable" style="cursor:pointer" title="Open transaction" onclick="openEditTransaction(${r.id})">
            <td style="font-size:13px;white-space:nowrap">${fmtDate(r.date)}</td>
            <td style="font-size:13px">${escapeHtml(r.store || "—")}</td>
            <td class="amount" style="font-size:13px;white-space:nowrap">${fmt2(r.amount)}</td>
        </tr>`).join("");

    const html = `<div class="modal-overlay" onclick="if(event.target===this)this.remove()">
        <div class="modal" style="max-width:560px">
            <div class="modal-title">${escapeHtml(catName)}</div>
            <div style="max-height:420px;overflow-y:auto;margin:0 -4px">
                <table style="width:100%">
                    <thead><tr>
                        <th style="font-size:12px">Date</th>
                        <th style="font-size:12px">Store</th>
                        <th style="font-size:12px;text-align:right">Amount</th>
                    </tr></thead>
                    <tbody>${tableRows}</tbody>
                    <tfoot><tr style="border-top:2px solid var(--border)">
                        <td colspan="2" style="font-size:13px;font-weight:600;padding-top:8px">Total (${rows.length} transactions)</td>
                        <td class="amount" style="font-size:13px;font-weight:600;padding-top:8px">${fmt(total)}</td>
                    </tr></tfoot>
                </table>
            </div>
            <div class="modal-actions">
                <button class="btn btn-secondary" onclick="this.closest('.modal-overlay').remove()">Close</button>
            </div>
        </div>
    </div>`;
    document.body.insertAdjacentHTML("beforeend", html);
}

async function fetchAllDashboardTransactions(url) {
    const first = await api(url);
    const items = [...(first.items || [])];
    const pageSize = Number(new URLSearchParams(url.split("?")[1] || "").get("per_page")) || 50;
    const pages = Math.ceil((first.total || items.length) / pageSize);
    for (let page = 2; page <= pages; page++) {
        const sep = url.includes("?") ? "&" : "?";
        const next = await api(`${url}${sep}page=${page}`);
        items.push(...(next.items || []));
    }
    return { ...first, items };
}

// Clicking a Monthly Summary row lists everything in that month.
async function openMonthDrilldown(month) {
    const data = await fetchAllDashboardTransactions(`/api/transactions?months=${month}&sort=date&dir=desc&per_page=1000`);
    const rows = data.items || [];

    const tableRows = rows.length ? rows.map(r => `
        <tr class="row-clickable" style="cursor:pointer" title="Open transaction" onclick="openEditTransaction(${r.id})">
            <td style="font-size:13px;white-space:nowrap">${fmtDate(r.date)}</td>
            <td style="font-size:13px">${escapeHtml(r.store || "—")}</td>
            <td style="font-size:13px;color:var(--text-secondary)">${categoryIcon({ id: r.category_id, name: r.category_name })}${escapeHtml(r.category_name || "—")}</td>
            <td class="amount ${r.type === "income" ? "income" : ""}" style="font-size:13px;white-space:nowrap;text-align:right">${r.type === "income" ? "+" : "−"}${fmt2(r.amount)}</td>
        </tr>`).join("")
        : `<tr><td colspan="4" style="text-align:center;padding:24px;color:var(--text-tertiary)">No transactions this month</td></tr>`;

    const net = data.sum_income - data.sum_expense;
    const html = `<div class="modal-overlay" onclick="if(event.target===this)this.remove()">
        <div class="modal" style="max-width:680px">
            <div class="modal-title">${monthLabelFull(month)}</div>
            <div style="font-size:13px;color:var(--text-secondary);margin:-8px 0 12px">
                <span class="money">${fmt(data.sum_income)}</span> in · <span class="money">${fmt(data.sum_expense)}</span> out ·
                <span class="${net >= 0 ? "diff-positive" : "diff-negative"}">${net >= 0 ? "+" : ""}${fmt(net)} net</span>
            </div>
            <div style="max-height:440px;overflow-y:auto;margin:0 -4px">
                <table style="width:100%">
                    <thead><tr>
                        <th style="font-size:12px">Date</th>
                        <th style="font-size:12px">Store</th>
                        <th style="font-size:12px">Category</th>
                        <th style="font-size:12px;text-align:right">Amount</th>
                    </tr></thead>
                    <tbody>${tableRows}</tbody>
                </table>
            </div>
            <div class="modal-actions">
                <button class="btn btn-secondary" onclick="this.closest('.modal-overlay').remove()">Close</button>
            </div>
        </div>
    </div>`;
    document.body.insertAdjacentHTML("beforeend", html);
}

// cached top-5 data and selected category IDs
let cachedTopExpenses = null;
let drawnTrendsData = null;     // whichever data the chart last drew, top 5 or a pick
let selectedTrendCatIds = null;

function renderTrendsChart(data) {
    cachedTopExpenses = data;
    drawTrendsFromData(data);
    populateTrendDropdown();
}

function drawTrendsFromData(data) {
    drawnTrendsData = data;
    const ctx = document.getElementById("chart-trends");
    if (charts.trends) charts.trends.destroy();

    if (!data.trends || data.trends.length === 0) {
        charts.trends = new Chart(ctx, { type: "line", data: { labels: ["No data"], datasets: [{ data: [0] }] }, options: chartOptions() });
        return;
    }

    // The months come from the card's own period. They are read from the
    // monthly rows, so a month where none of these categories spent still gets
    // its place on the axis; before those rows load, fall back to the data's.
    const inPeriod = periodMonths(cardPeriods.trends);
    const months = cachedMonthly.length
        ? inPeriod
        : [...new Set(data.trends.map(r => r.month))].sort();

    // Lines only — overlapping area fills turned to mud where series cross
    // (design #9). Line color = the category's stable identity color (#2),
    // de-duplicated so two series never share one color.
    const lineColors = distinctCatColors(data.categories.map(c => c.id));
    const datasets = data.categories.map((cat, i) => ({
        label: cat.name,
        data: months.map(m => {
            const match = data.trends.find(r => r.month === m && r.category_id === cat.id);
            return match ? match.total : 0;
        }),
        borderColor: lineColors[i],
        backgroundColor: lineColors[i],
        fill: false, tension: 0, pointRadius: 3, pointHoverRadius: 6,
    }));

    charts.trends = new Chart(ctx, {
        type: "line",
        data: { labels: months.map(monthLabel), datasets },
        options: chartOptions(),
    });
}

// ── Trend Dropdown ───────────────────────────────────────────────────
function populateTrendDropdown() {
    const container = document.getElementById("trend-options");
    const expenseCats = categories.filter(c => c.type === "expense");
    container.innerHTML = expenseCats.map(c => {
        const checked = selectedTrendCatIds === null
            ? (cachedTopExpenses?.categories?.some(t => t.id === c.id) ?? false)
            : selectedTrendCatIds.includes(c.id);
        return `<label class="trend-option">
            <input type="checkbox" value="${c.id}" ${checked ? "checked" : ""}>
            <span>${escapeHtml(c.name)}</span>
        </label>`;
    }).join("");
}

function filterTrendCategories() {
    const q = document.getElementById("trend-search").value.toLowerCase();
    document.querySelectorAll(".trend-option").forEach(el => {
        el.style.display = el.querySelector("span").textContent.toLowerCase().includes(q) ? "" : "none";
    });
}

function toggleTrendDropdown() {
    const dd = document.getElementById("trend-dropdown");
    const open = dd.style.display === "none";
    dd.style.display = open ? "block" : "none";
    if (open) {
        populateTrendDropdown();
        openDropdownMenu(dd, document.getElementById("trend-selector-btn"));
        document.getElementById("trend-search").focus({ preventScroll: true });
    }
}

document.addEventListener("click", e => {
    const sel = document.getElementById("trend-selector");
    if (sel && !sel.contains(e.target)) {
        document.getElementById("trend-dropdown").style.display = "none";
    }
});

async function applyTrendSelection() {
    const checked = [...document.querySelectorAll("#trend-options input:checked")];
    if (checked.length === 0) { toast("Select at least one category"); return; }
    const ids = checked.map(el => parseInt(el.value));
    selectedTrendCatIds = ids;
    const expenseCats = categories.filter(c => c.type === "expense");
    const isTop5 = cachedTopExpenses?.categories?.every(c => ids.includes(c.id)) && ids.length === 5;
    const label = isTop5 ? "Top 5 categories"
        : ids.length === 1 ? expenseCats.find(c => c.id === ids[0])?.name
        : `${ids.length} categories`;
    document.getElementById("trend-selector-btn").textContent = label;
    document.getElementById("trend-dropdown").style.display = "none";
    const data = await api(`/api/dashboard/category-trends?ids=${ids.join(",")}`);
    drawTrendsFromData(data);
}

async function resetTrendToTop5() {
    selectedTrendCatIds = null;
    document.getElementById("trend-selector-btn").textContent = "Top 5 categories";
    document.getElementById("trend-dropdown").style.display = "none";
    if (cachedTopExpenses) drawTrendsFromData(cachedTopExpenses);
}

// ── Summary Table ───────────────────────────────────────────────────
function toggleYearView() {
    showYearView = !showYearView;
    document.getElementById("toggle-year-btn").textContent = showYearView ? "Show Monthly" : "Show Yearly";
    renderSummaryTable(cachedMonthly);
}

function renderSummaryTable(monthly) {
    const thead = document.getElementById("summary-table-head");
    const tbody = document.getElementById("summary-table-body");

    const months = [...new Set(monthly.map(r => r.month))].sort();

    const monthData = months.map(m => {
        const income  = monthly.filter(r => r.month === m && r.type === "income").reduce((s, r) => s + r.total, 0);
        const expense = monthly.filter(r => r.month === m && r.type === "expense").reduce((s, r) => s + r.total, 0);
        return { month: m, income, expense, diff: income - expense };
    });

    thead.innerHTML = `<tr>
        <th>Period</th>
        <th style="text-align:right">Income</th>
        <th style="text-align:right">Expenses</th>
        <th style="text-align:right">Difference</th>
        <th style="width:32px"></th>
    </tr>`;

    function noteBtn(month) {
        const hasNote = monthsWithNotes.has(month);
        // stopPropagation: the row itself now opens the month.
        return `<button class="note-btn ${hasNote ? "has-note" : ""}" onclick="event.stopPropagation();openNoteModal(${escapeHtml(JSON.stringify(String(month)))})" title="${hasNote ? "View/edit note" : "Add note"}">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
                <path d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5"/>
                <path d="M18.5 2.5a2.121 2.121 0 013 3L12 15l-4 1 1-4 9.5-9.5z"/>
            </svg>
        </button>`;
    }

    if (showYearView) {
        const years = {};
        monthData.forEach(d => {
            const y = d.month.slice(0, 4);
            if (!years[y]) years[y] = { income: 0, expense: 0, diff: 0, months: [] };
            years[y].income += d.income;
            years[y].expense += d.expense;
            years[y].diff += d.diff;
            years[y].months.push(d);
        });

        let html = "";
        Object.keys(years).sort().reverse().forEach(year => {
            const y = years[year];
            const collapsed = yearViewCollapsed[year] ?? true;
            const chevron = collapsed ? "collapsed" : "";

            html += `<tr class="row-year" onclick="toggleYear(${escapeHtml(JSON.stringify(String(year)))})">
                <td><span class="year-chevron ${chevron}">&#9660;</span>${year}</td>
                <td style="text-align:right" class="amount income">+${fmt(y.income)}</td>
                <td style="text-align:right" class="amount">${fmt(y.expense)}</td>
                <td style="text-align:right" class="${y.diff >= 0 ? "diff-positive" : "diff-negative"}">${y.diff >= 0 ? "+" : ""}${fmt(y.diff)}</td>
                <td></td>
            </tr>`;

            y.months.reverse().forEach(d => {
                html += `<tr class="row-month row-clickable ${collapsed ? "hidden" : ""}" data-year="${escapeHtml(year)}" onclick="openMonthDrilldown(${escapeHtml(JSON.stringify(String(d.month)))})">
                    <td style="padding-left:36px">${monthLabel(d.month)}<span class="row-go">&#8250;</span></td>
                    <td style="text-align:right" class="amount income">+${fmt(d.income)}</td>
                    <td style="text-align:right" class="amount">${fmt(d.expense)}</td>
                    <td style="text-align:right" class="${d.diff >= 0 ? "diff-positive" : "diff-negative"}">${d.diff >= 0 ? "+" : ""}${fmt(d.diff)}</td>
                    <td>${noteBtn(d.month)}</td>
                </tr>`;
            });
        });

        tbody.innerHTML = html;
    } else {
        tbody.innerHTML = monthData.slice().reverse().map(d => `<tr class="row-clickable" onclick="openMonthDrilldown(${escapeHtml(JSON.stringify(String(d.month)))})">
            <td>${monthLabel(d.month)}<span class="row-go">&#8250;</span></td>
            <td style="text-align:right" class="amount income">+${fmt(d.income)}</td>
            <td style="text-align:right" class="amount">${fmt(d.expense)}</td>
            <td style="text-align:right" class="${d.diff >= 0 ? "diff-positive" : "diff-negative"}">${d.diff >= 0 ? "+" : ""}${fmt(d.diff)}</td>
            <td>${noteBtn(d.month)}</td>
        </tr>`).join("");
    }
}

function toggleYear(year) {
    yearViewCollapsed[year] = !(yearViewCollapsed[year] ?? true);
    const rows    = document.querySelectorAll(`.row-month[data-year="${year}"]`);
    const chevron = document.querySelector(`.row-year[onclick*="${year}"] .year-chevron`);
    rows.forEach(r => r.classList.toggle("hidden"));
    if (chevron) chevron.classList.toggle("collapsed");
}

// ── Spending Heatmap ────────────────────────────────────────────────
let heatmapYear = null;
let heatmapYears = [];

async function loadHeatmap(year) {
    const url = year ? `/api/dashboard/heatmap?year=${year}` : "/api/dashboard/heatmap";
    const data = await api(url);
    heatmapYear = data.year;
    heatmapYears = (data.available_years || []).slice().sort((a, b) => a - b);
    renderHeatmapYear(heatmapYears, heatmapYear);
    renderHeatmap(data);
}

function renderHeatmap(data) {
    const grid = document.getElementById("heatmap-grid");
    const monthRow = document.getElementById("heatmap-month-labels");
    const summary = document.getElementById("heatmap-summary");
    if (!grid) return;

    const byDate = {};
    (data.items || []).forEach(it => { byDate[it.date] = it.total; });

    const totals = Object.values(byDate).filter(v => v > 0).sort((a, b) => a - b);
    const total = totals.reduce((s, v) => s + v, 0);
    const days = totals.length;

    if (summary) {
        summary.textContent = days
            ? `${fmt(total)} across ${days} days · max ${fmt(totals[totals.length - 1])}`
            : "No expense data";
    }

    // Quintile thresholds for 5 buckets
    const q = (p) => totals.length ? totals[Math.min(totals.length - 1, Math.floor(totals.length * p))] : 0;
    const t1 = q(0.20), t2 = q(0.40), t3 = q(0.60), t4 = q(0.80);
    function level(v) {
        if (v <= 0) return null;
        if (v <= t1) return 0;
        if (v <= t2) return 1;
        if (v <= t3) return 2;
        if (v <= t4) return 3;
        return 4;
    }

    const year = data.year;
    const jan1 = new Date(year, 0, 1);
    const dec31 = new Date(year, 11, 31);
    const isLeap = ((year % 4 === 0) && (year % 100 !== 0)) || (year % 400 === 0);
    const daysInYear = isLeap ? 366 : 365;
    // Mon=0..Sun=6
    const firstDow = (jan1.getDay() + 6) % 7;

    const cells = [];
    for (let i = 0; i < firstDow; i++) cells.push(`<div class="heatmap-cell empty"></div>`);

    const monthCols = {}; // colIdx -> short month name
    for (let i = 0; i < daysInYear; i++) {
        const d = new Date(year, 0, 1 + i);
        const ds = `${year}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
        const v = byDate[ds] || 0;
        const lvl = level(v);
        const cellCol = Math.floor((firstDow + i) / 7) + 1; // 1-based grid col
        if (d.getDate() === 1) {
            monthCols[cellCol] = d.toLocaleDateString("en-US", { month: "short" });
        }
        const cls = lvl == null ? "heatmap-cell" : "heatmap-cell has-data";
        const lvlAttr = lvl == null ? "" : `data-level="${lvl}"`;
        const titleAttr = v > 0
            ? `${ds}: ${fmt(v)}`
            : `${ds}: no spend`;
        cells.push(`<div class="${cls}" ${lvlAttr} title="${titleAttr}" data-date="${ds}"></div>`);
    }

    grid.innerHTML = cells.join("");

    const totalCols = Math.ceil((firstDow + daysInYear) / 7);
    if (monthRow) {
        const labelCells = [];
        for (let c = 1; c <= totalCols; c++) {
            labelCells.push(`<span style="grid-column:${c}">${monthCols[c] || ""}</span>`);
        }
        monthRow.innerHTML = labelCells.join("");
    }

    // Click → drill to that day's transactions
    grid.querySelectorAll(".heatmap-cell.has-data").forEach(el => {
        el.addEventListener("click", () => openDayDrilldown(el.dataset.date));
    });
}

async function openDayDrilldown(dateStr) {
    const data = await api(`/api/transactions?date_from=${dateStr}&date_to=${dateStr}&type=expense&per_page=200&sort=amount&dir=desc`);
    const rows = data.items || [];
    const total = rows.reduce((s, r) => s + r.amount, 0);
    const tableRows = rows.map(r => `
        <tr class="row-clickable" style="cursor:pointer" title="Open transaction" onclick="openEditTransaction(${r.id})">
            <td style="font-size:13px">${escapeHtml(r.store || "—")}</td>
            <td style="font-size:13px"><span class="category-tag">${categoryIcon({ id: r.category_id, name: r.category_name })}${escapeHtml(r.category_name || "")}</span></td>
            <td class="amount" style="font-size:13px;white-space:nowrap;text-align:right">${fmt2(r.amount)}</td>
        </tr>`).join("");

    const html = `<div class="modal-overlay" onclick="if(event.target===this)this.remove()">
        <div class="modal" style="max-width:540px">
            <div class="modal-title">${fmtDate(dateStr)}</div>
            <div style="max-height:400px;overflow-y:auto;margin:0 -4px">
                ${rows.length ? `<table style="width:100%">
                    <thead><tr>
                        <th style="font-size:12px">Store</th>
                        <th style="font-size:12px">Category</th>
                        <th style="font-size:12px;text-align:right">Amount</th>
                    </tr></thead>
                    <tbody>${tableRows}</tbody>
                    <tfoot><tr style="border-top:2px solid var(--border)">
                        <td colspan="2" style="font-size:13px;font-weight:600;padding-top:8px">Total (${rows.length})</td>
                        <td class="amount" style="font-size:13px;font-weight:600;padding-top:8px;text-align:right">${fmt(total)}</td>
                    </tr></tfoot>
                </table>` : `<p style="text-align:center;padding:24px;color:var(--text-tertiary)">No expenses on this day</p>`}
            </div>
            <div class="modal-actions">
                <button class="btn btn-secondary" onclick="this.closest('.modal-overlay').remove()">Close</button>
            </div>
        </div>
    </div>`;
    document.body.insertAdjacentHTML("beforeend", html);
}
