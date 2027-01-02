// Balance — cpi.js
//
// Personal CPI: Dashboard summary card + Trends detail section.
// Plain script on the shared global scope (see index.html load order).

let cpiCached = null;
let chartsCpi = { history: null };

function fmtCpiPct(value) {
    if (value == null || Number.isNaN(value)) return "—";
    const sign = value > 0 ? "+" : "";
    return `${sign}${Number(value).toLocaleString("fi-FI", {
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
    })} %`;
}

function fmtCpiUnitPrice(price, unit) {
    if (price == null || Number.isNaN(Number(price))) return "—";
    const n = Number(price).toLocaleString("fi-FI", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
    });
    return unit ? `${n} €/${unit}` : n;
}

function fmtCpiDay(iso) {
    if (!iso || iso.length < 10) return iso || "—";
    const [y, m, d] = iso.slice(0, 10).split("-");
    return new Date(+y, +m - 1, +d).toLocaleDateString("en-GB", {
        day: "numeric", month: "short", year: "numeric",
    });
}

function fmtCpiMonth(ym) {
    if (!ym || ym.length < 7) return "";
    return new Date(ym + "-01").toLocaleDateString("en-GB", {
        month: "short", year: "numeric",
    });
}

function finlandCpiLabel(data) {
    if (data.finland_as_of && data.as_of && data.finland_as_of !== data.as_of) {
        return `Finland · ${fmtCpiMonth(data.finland_as_of)}`;
    }
    return "Finland";
}

function openPersonalCpi() {
    const btn = document.querySelector('.nav-item[data-page="trends"]');
    if (btn) btn.click();
    requestAnimationFrame(() => {
        const el = document.getElementById("personal-cpi-section");
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    });
}

async function loadDashboardCpiCard() {
    const host = document.getElementById("cpi-dashboard-card");
    if (!host) return;
    try {
        const data = await api("/api/cpi/summary");
        const personal = fmtCpiPct(data.personal_yoy);
        const finland = fmtCpiPct(data.finland_yoy);
        const asOf = fmtCpiMonth(data.as_of);
        const finlandLabel = finlandCpiLabel(data);
        host.innerHTML = `
            <button type="button" class="cpi-dash-btn" onclick="openPersonalCpi()" aria-label="Open Personal CPI in Trends">
                <div class="cpi-dash-top">
                    <div class="card-title" style="margin:0">Personal CPI</div>
                    <span class="cpi-dash-asof">${escapeHtml(asOf)}</span>
                </div>
                <div class="cpi-dash-figures">
                    <div class="cpi-dash-main">
                        <span class="cpi-dash-label">Personal CPI</span>
                        <span class="cpi-dash-value">${personal}</span>
                    </div>
                    <div class="cpi-dash-sep" aria-hidden="true"></div>
                    <div class="cpi-dash-main">
                        <span class="cpi-dash-label">${escapeHtml(finlandLabel)}</span>
                        <span class="cpi-dash-value cpi-dash-muted">${finland}</span>
                    </div>
                </div>
                <div class="cpi-dash-basis">${escapeHtml(data.basis || "")}</div>
            </button>`;
    } catch (err) {
        host.innerHTML = `
            <div class="cpi-dash-btn cpi-dash-static">
                <div class="card-title" style="margin:0">Personal CPI</div>
                <div class="cpi-dash-basis">Unavailable right now</div>
            </div>`;
    }
}

async function loadPersonalCpiSection() {
    const root = document.getElementById("personal-cpi-section");
    if (!root) return;
    const data = await api("/api/cpi/history?months=13");
    cpiCached = data;
    renderPersonalCpiSection(data);
}

function renderPersonalCpiSection(data) {
    const headline = document.getElementById("cpi-trends-headline");
    const basis = document.getElementById("cpi-trends-basis");
    const contrib = document.getElementById("cpi-trends-contributors");
    const products = document.getElementById("cpi-trends-products");
    if (!headline) return;

    const personal = fmtCpiPct(data.personal_yoy);
    const finland = fmtCpiPct(data.finland_yoy);
    const asOfLabel = fmtCpiMonth(data.as_of) || "—";
    const finlandLabel = (data.finland_as_of && data.as_of && data.finland_as_of !== data.as_of)
        ? `Finland CPI · ${fmtCpiMonth(data.finland_as_of)}`
        : "Finland CPI";
    headline.innerHTML = `
        <div class="cpi-kpi">
            <div class="cpi-kpi-label">Personal CPI</div>
            <div class="cpi-kpi-value">${personal}</div>
        </div>
        <div class="cpi-kpi">
            <div class="cpi-kpi-label">${escapeHtml(finlandLabel)}</div>
            <div class="cpi-kpi-value">${finland}</div>
        </div>
        <div class="cpi-kpi">
            <div class="cpi-kpi-label">As of</div>
            <div class="cpi-kpi-value cpi-kpi-small">${escapeHtml(asOfLabel)}</div>
        </div>`;
    basis.textContent = data.basis || "";

    const coicopLabels = {};
    (data.category_map || []).forEach(row => {
        if (row.coicop && row.label) coicopLabels[row.coicop] = row.label;
    });
    const items = data.contributors || [];
    if (!items.length) {
        contrib.innerHTML = `<div class="cpi-empty">No contributors yet — import spending or receipts.</div>`;
    } else {
        contrib.innerHTML = items.map(c => {
            let label = c.key || "";
            if (label.startsWith("grocery:")) label = label.slice(8);
            else if (label.startsWith("coicop:")) {
                const code = label.slice(7);
                label = coicopLabels[code] || `COICOP ${code}`;
            }
            const cls = c.direction === "up" ? "cpi-up" : "cpi-down";
            return `<div class="cpi-contrib-row">
                <span class="cpi-contrib-name">${escapeHtml(label)}</span>
                <span class="cpi-contrib-val ${cls}">${fmtCpiPct((c.contribution_pct_pts))}</span>
            </div>`;
        }).join("");
    }

    const prods = data.products || [];
    if (!prods.length) {
        products.innerHTML = `<div class="cpi-empty">${
            data.grocery_layer_active
                ? "No multi-month products yet."
                : "Price history appears once enough receipts overlap."
        }</div>`;
    } else {
        products.innerHTML = `
            <table class="cpi-product-table">
                <thead><tr>
                    <th>Product</th><th>From</th><th>To</th><th class="r">Change</th>
                </tr></thead>
                <tbody>
                ${prods.slice(0, 12).map(p => `
                    <tr>
                        <td>${escapeHtml(p.label || p.key)}</td>
                        <td>
                            <div class="money">${fmtCpiUnitPrice(p.first_price, p.unit)}</div>
                            <div class="cpi-date">${escapeHtml(fmtCpiDay(p.first_date))}</div>
                        </td>
                        <td>
                            <div class="money">${fmtCpiUnitPrice(p.last_price, p.unit)}</div>
                            <div class="cpi-date">${escapeHtml(fmtCpiDay(p.last_date))}</div>
                        </td>
                        <td class="r ${p.change_pct > 0 ? "cpi-up" : (p.change_pct < 0 ? "cpi-down" : "")}">${
                            p.change_pct == null ? "—" : fmtCpiPct(p.change_pct)
                        }</td>
                    </tr>`).join("")}
                </tbody>
            </table>`;
    }

    renderPersonalCpiChart(data);
}

function renderPersonalCpiChart(data) {
    const canvas = document.getElementById("chart-cpi-history");
    if (!canvas || typeof Chart === "undefined") return;
    if (chartsCpi.history) chartsCpi.history.destroy();
    const theme = chartTheme();
    const rows = (data.history || []).filter(
        r => r.personal_index_chained != null || r.personal_index != null || r.finland_index != null
    );
    const labels = rows.map(r => {
        const [y, m] = r.month.split("-");
        return new Date(+y, +m - 1, 1).toLocaleDateString("en-GB", { month: "short", year: "2-digit" });
    });
    // Observation months only — nulls break the path; spanGaps + segment
    // dash draws a dashed bridge across months with no receipt data.
    const personalObs = rows.map(r => (
        r.observed ? (r.personal_index_chained ?? r.personal_index) : null
    ));
    const pointRadius = rows.map(r => r.observed ? 3 : 0);

    chartsCpi.history = new Chart(canvas, {
        type: "line",
        data: {
            labels,
            datasets: [
                {
                    label: "Personal CPI",
                    data: personalObs,
                    borderColor: theme.accent || "rgba(0,160,107,1)",
                    backgroundColor: theme.accent || "rgba(0,160,107,1)",
                    tension: 0,
                    spanGaps: true,
                    pointRadius,
                    pointHoverRadius: 5,
                    borderWidth: 2,
                    // Chart.js styles consecutive index pairs, then merges
                    // same-styled runs — so a dashed pair that touches a null
                    // month paints the whole bridge across the gap.
                    segment: {
                        borderDash: ctx => {
                            const v0 = personalObs[ctx.p0DataIndex];
                            const v1 = personalObs[ctx.p1DataIndex];
                            return (v0 == null || v1 == null) ? [5, 4] : undefined;
                        },
                    },
                },
                {
                    label: "Finland CPI",
                    data: rows.map(r => r.finland_index),
                    borderColor: theme.tick || "rgba(120,120,130,0.85)",
                    backgroundColor: "transparent",
                    tension: 0.3,
                    cubicInterpolationMode: "monotone",
                    pointRadius: 0,
                    borderWidth: 2,
                    borderDash: [4, 4],
                },
            ],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            plugins: {
                legend: {
                    labels: { color: theme.text, boxWidth: 12, font: { size: 11 } },
                },
                tooltip: {
                    callbacks: {
                        label: ctx => {
                            const v = ctx.parsed && ctx.parsed.y;
                            if (v == null || Number.isNaN(v)) return `${ctx.dataset.label}: —`;
                            const row = rows[ctx.dataIndex];
                            const note = (ctx.dataset.label === "Personal CPI" && row && !row.observed)
                                ? " (no receipt this month)" : "";
                            return `${ctx.dataset.label}: ${v.toLocaleString("fi-FI", { maximumFractionDigits: 1 })}${note}`;
                        },
                    },
                },
            },
            scales: {
                x: {
                    ticks: { color: theme.tick, font: { size: 10 }, maxRotation: 0 },
                    grid: { display: false },
                    border: { display: false },
                },
                y: {
                    ticks: { color: theme.tick, font: { size: 10 } },
                    grid: { color: theme.grid || "rgba(127,127,127,0.12)" },
                    border: { display: false },
                },
            },
        },
    });
}
