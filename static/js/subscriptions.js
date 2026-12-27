// Balance — subscriptions.js
//
// Recurring charges: calendar month view (default) + list/management.
// Wired to GET /api/recurring/calendar and the existing /api/recurring* APIs.
//
// One of the ordered classic scripts index.html loads. They share one global
// scope on purpose: index.html wires ~95 inline handlers straight to these
// names, so these are plain scripts and not modules.

// ── Recurring & subscriptions ───────────────────────────────────────
const RECURRING_STATUS = {
    active:        { label: "Active",     cls: "recurring-active" },
    due_soon:      { label: "Due soon",   cls: "recurring-due" },
    overdue:       { label: "Overdue",    cls: "recurring-overdue" },
    stopped:       { label: "Stopped",    cls: "recurring-stopped" },
    price_changed: { label: "Price ↑",    cls: "recurring-price" },
};

// The groups, in the order they earn their place on the page. Detection finds
// every charge that repeats; these say what kind of thing each one is, which is
// the difference between a page that answers "what am I subscribed to" and one
// that lists rent at the top under the wrong heading.
const RECURRING_GROUPS = [
    { key: "subscription", label: "Subscriptions",
      blurb: "Services you pay for and could stop" },
    { key: "bill",         label: "Bills & housing",
      blurb: "Fixed obligations — real money, but not a decision" },
    { key: "spending",     label: "Regular spending",
      blurb: "Shops you visit on a rhythm. Nothing to cancel" },
    { key: "transfer",     label: "Transfers & investments",
      blurb: "Money moved, not money spent" },
    { key: "income",       label: "Income",
      blurb: "A salary repeats monthly too. It is not a subscription" },
];
const RECURRING_GROUP_LABEL =
    Object.fromEntries(RECURRING_GROUPS.map(g => [g.key, g.label]));

const SUB_MONTHS = ["January","February","March","April","May","June",
                    "July","August","September","October","November","December"];
const SUB_WEEKDAYS = ["Sunday","Monday","Tuesday","Wednesday","Thursday","Friday","Saturday"];
const SUB_CHEV_L = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m15 18-6-6 6-6"/></svg>';
const SUB_SORT_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>';

// Fixed brand colours for known merchants; everything else gets a deterministic
// monogram colour. Never fetch external logo URLs — the desktop app is offline.
const SUB_BRAND_COLORS = {
    spotify: "#1DB954", netflix: "#E50914", youtube: "#FF0000",
    disney: "#15307A", notion: "#111111", figma: "#A259FF",
    dropbox: "#0061FF", icloud: "#2F80ED", "google one": "#4285F4",
    google: "#4285F4", apple: "#555555", adobe: "#FF0000",
    github: "#24292F", slack: "#4A154B", openai: "#10A37F",
    anthropic: "#D4A27F", cursor: "#8a857b",
};
const SUB_BRAND_LOGOS = {
    spotify: '<svg viewBox="0 0 32 32"><rect width="32" height="32" fill="#1DB954"/><g fill="none" stroke="#0b0b0b" stroke-linecap="round"><path d="M8 12.2c5.2-1.6 11.2-1.1 15.8 1.6" stroke-width="2.6"/><path d="M9.2 16.6c4.3-1.3 9.3-.9 13.2 1.4" stroke-width="2.2"/><path d="M10.4 20.7c3.4-1 7.4-.7 10.5 1.1" stroke-width="1.9"/></g></svg>',
    netflix: '<svg viewBox="0 0 32 32"><rect width="32" height="32" fill="#0b0b0b"/><path d="M10 6h4v20h-4z" fill="#B1060F"/><path d="M18 6h4v20h-4z" fill="#B1060F"/><path d="M10 6h4l8 20h-4z" fill="#E50914"/></svg>',
    youtube: '<svg viewBox="0 0 32 32"><rect width="32" height="32" fill="#FF0000"/><rect x="5" y="9" width="22" height="14" rx="4" fill="#fff"/><path d="M13.8 12.6v6.8l6-3.4z" fill="#FF0000"/></svg>',
    notion: '<svg viewBox="0 0 32 32"><rect width="32" height="32" fill="#ffffff"/><path d="M7 8.5 21.5 7.4l4 2.6v14.2l-3.6 1.3L8.6 24.4 7 22.3z" fill="none" stroke="#111" stroke-width="1.6" stroke-linejoin="round"/><path d="M21.5 7.4 25.5 10l-3.4 1.1-13.5 1" fill="none" stroke="#111" stroke-width="1.3" stroke-linejoin="round"/><path d="M11.5 21v-6.6l1.6-.1 4.3 5.4v-5.1l1.4-.1v6.7l-1.7.2-4.2-5.3v5z" fill="#111"/></svg>',
    figma: '<svg viewBox="0 0 32 32"><rect width="32" height="32" fill="#1E1E1E"/><g transform="translate(9.2 5) scale(0.9)"><path d="M0 2.5A2.5 2.5 0 0 1 2.5 0H7.5V5H2.5A2.5 2.5 0 0 1 0 2.5z" fill="#F24E1E"/><path d="M7.5 0H12.5A2.5 2.5 0 0 1 12.5 5H7.5z" fill="#FF7262"/><path d="M0 7.5A2.5 2.5 0 0 1 2.5 5H7.5V10H2.5A2.5 2.5 0 0 1 0 7.5z" fill="#A259FF"/><circle cx="10" cy="7.5" r="2.5" fill="#1ABCFE"/><path d="M0 12.5A2.5 2.5 0 0 1 2.5 10H7.5V12.5A2.5 2.5 0 0 1 2.5 15 2.5 2.5 0 0 1 0 12.5z" fill="#0ACF83"/></g></svg>',
    dropbox: '<svg viewBox="0 0 32 32"><rect width="32" height="32" fill="#0061FF"/><g fill="#fff" transform="translate(6 7) scale(0.83)"><path d="M6 0 0 3.8l6 3.8 6-3.8zM18 0l-6 3.8 6 3.8 6-3.8zM0 11.4l6 3.8 6-3.8-6-3.8zM18 7.6l-6 3.8 6 3.8 6-3.8zM6 16.3l6 3.8 6-3.8-6-3.8z"/></g></svg>',
};

const SUB_MONO_PALETTE = [
    "#00a06b", "#e0445b", "#5856D6", "#FF9500", "#2F80ED",
    "#AF52DE", "#5AC8FA", "#FF2D55", "#34C759", "#8E8E93",
];

let recurringData       = null;
let recurringShowEnded  = false;
let recurringShowHidden = false;
let subCalData          = null;   // last /api/recurring/calendar payload
let subCalLoading       = false;
const subState = {
    month: null,              // "YYYY-MM"
    latest: null,
    available: { min: null, max: null },
    filter: "all",
    sort: "date",             // rail: date | amount
    view: "calendar",         // calendar | list
    sel: null,                // charge key
    listSort: "date",
    listDir: 1,
};

function sub$(id) { return document.getElementById(id); }

function subMonthParts(ym) {
    if (!ym) return null;
    const [y, m] = ym.split("-").map(Number);
    return { y, m: m - 1, ym };
}
function subMonthKey(y, m0) { return `${y}-${String(m0 + 1).padStart(2, "0")}`; }
function subShiftMonth(ym, delta) {
    const p = subMonthParts(ym);
    if (!p) return null;
    let m = p.m + delta, y = p.y;
    while (m < 0) { m += 12; y--; }
    while (m > 11) { m -= 12; y++; }
    return subMonthKey(y, m);
}
function subDaysIn(y, m0) { return new Date(y, m0 + 1, 0).getDate(); }
function subOrd(n) {
    const s = ["th", "st", "nd", "rd"], v = n % 100;
    return n + (s[(v - 20) % 10] || s[v] || s[0]);
}
function subShortDate(iso) {
    const d = new Date(iso + "T00:00:00");
    return SUB_WEEKDAYS[d.getDay()].slice(0, 3) + ", " +
           SUB_MONTHS[d.getMonth()].slice(0, 3) + " " + d.getDate();
}
function subChargeKey(c) {
    return `${c.signature || c.store}|${c.date}|${c.amount}`;
}
function subBrandKey(store) {
    const s = (store || "").toLowerCase();
    for (const k of Object.keys(SUB_BRAND_COLORS)) {
        if (s.includes(k)) return k;
    }
    return null;
}
function subHash(str) {
    let h = 0;
    for (let i = 0; i < str.length; i++) h = (h * 31 + str.charCodeAt(i)) >>> 0;
    return h;
}
function subBrandColor(store, category) {
    const key = subBrandKey(store);
    if (key) return SUB_BRAND_COLORS[key];
    // Prefer the category's chart colour when we have one.
    if (category && typeof categories !== "undefined") {
        const cat = categories.find(c => c.name === category && c.type === "expense");
        if (cat && cat.color) return cat.color;
    }
    return SUB_MONO_PALETTE[subHash((store || "").toLowerCase()) % SUB_MONO_PALETTE.length];
}
function subInitials(store) {
    const words = (store || "?").replace(/[^a-zA-Z0-9\s]/g, " ").trim().split(/\s+/).filter(Boolean);
    if (!words.length) return "?";
    if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
    return (words[0][0] + words[1][0]).toUpperCase();
}
function subLogoHtml(store) {
    const key = subBrandKey(store);
    if (key && SUB_BRAND_LOGOS[key]) return SUB_BRAND_LOGOS[key];
    const color = subBrandColor(store);
    const initials = escapeHtml(subInitials(store));
    // Light text on saturated brand colours; dark on pale ones.
    const r = parseInt(color.slice(1, 3), 16), g = parseInt(color.slice(3, 5), 16), b = parseInt(color.slice(5, 7), 16);
    const ink = (0.299 * r + 0.587 * g + 0.114 * b) > 170 ? "#0d1320" : "#ffffff";
    return `<svg viewBox="0 0 32 32"><rect width="32" height="32" fill="${color}"/>` +
           `<text x="16" y="21" text-anchor="middle" font-family="system-ui,sans-serif" font-weight="700" font-size="12" fill="${ink}">${initials}</text></svg>`;
}
function subCadenceLabel(c) {
    const cad = (c.cadence || "monthly").toLowerCase();
    if (cad === "monthly") {
        const day = c.day || Number(String(c.date || "").slice(8, 10));
        return day ? `Monthly on the ${subOrd(day)}` : "Monthly";
    }
    return cad.charAt(0).toUpperCase() + cad.slice(1);
}
function subVisibleCharges(charges) {
    const list = charges || [];
    if (subState.filter === "all") return list;
    return list.filter(c => (c.category || "Other") === subState.filter);
}
function subMonthCategories(charges) {
    const counts = {};
    (charges || []).forEach(c => {
        const name = c.category || "Other";
        counts[name] = (counts[name] || 0) + 1;
    });
    return Object.entries(counts).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
        .map(([name]) => name);
}

// ── Load ────────────────────────────────────────────────────────────
async function loadRecurring() {
    // Calendar first (default view), then the management table in parallel.
    const body = sub$("recurring-body");
    if (body) {
        body.innerHTML = `<tr><td colspan="6" style="color:var(--text-tertiary);padding:16px">Scanning…</td></tr>`;
    }
    await Promise.all([
        loadSubCalendar(subState.month),
        loadRecurringList(),
    ]);
}

async function loadRecurringList() {
    const body = sub$("recurring-body");
    let data;
    try {
        data = await api("/api/recurring");
    } catch (e) {
        if (body) body.innerHTML = `<tr><td colspan="6" style="color:var(--red);padding:16px">Could not load recurring data</td></tr>`;
        return;
    }
    recurringData = data;
    renderRecurring(data);
    renderUpcoming(data);
    loadRecurringHistory();
}

async function loadSubCalendar(month, opts = {}) {
    if (subCalLoading) return;
    subCalLoading = true;
    const dir = opts.dir || 0;
    const q = month ? `?month=${encodeURIComponent(month)}` : "";
    let data;
    try {
        data = await api(`/api/recurring/calendar${q}`);
    } catch (e) {
        subCalLoading = false;
        renderSubEmptyError();
        return;
    }
    subCalLoading = false;
    subCalData = data;
    subState.month = data.month;
    subState.latest = data.latest_imported_month;
    subState.available = data.available_months || { min: null, max: null };
    if (opts.clearSel) subState.sel = null;
    // Drop a filter that is no longer in this month.
    const cats = subMonthCategories(data.charges);
    if (subState.filter !== "all" && !cats.includes(subState.filter)) {
        subState.filter = "all";
    }
    renderSubAll(dir, !!opts.animateKpi);
}

function renderSubEmptyError() {
    const grid = sub$("sub-grid");
    if (grid) grid.innerHTML = `<div class="sub-empty-msg">Could not load the calendar.</div>`;
}

function setSubsView(view) {
    subState.view = view === "list" ? "list" : "calendar";
    document.querySelectorAll("#subs-view-seg .seg-btn").forEach(b =>
        b.classList.toggle("active", b.dataset.subView === subState.view));
    const cal = sub$("sub-cal-workspace");
    const list = sub$("sub-list-view");
    const manage = sub$("sub-manage");
    if (cal) cal.hidden = subState.view !== "calendar";
    if (list) list.hidden = subState.view !== "list";
    // Management table stays available under List; hide under Calendar to keep
    // the month grid as one composition.
    if (manage) manage.hidden = subState.view !== "list";
    if (subState.view === "list") subState.sel = null;
    if (subCalData) renderSubAll(0, false);
}

// ── KPIs ────────────────────────────────────────────────────────────
function renderSubKpis(animate) {
    const s = (subCalData && subCalData.summary) || {};
    const p = subMonthParts(subState.month);
    const monthName = p ? SUB_MONTHS[p.m] : "Month";
    const total = s.month_total || 0;
    const count = s.charge_count || 0;
    const delta = s.delta_vs_prev_month;
    const prev = s.prev_month_total;

    sub$("sub-k1-label").textContent = `${monthName} total`;
    sub$("sub-k1-value").textContent = subCalData && subCalData.month != null ? fmt2(total) : "—";
    if (!subCalData || subCalData.month == null) {
        sub$("sub-k1-sub").textContent = "Import transactions to see recurring charges";
    } else if (prev == null || (prev === 0 && count === 0 && !subShiftMonth(subState.month, -1))) {
        sub$("sub-k1-sub").textContent = `${count} recurring charge${count === 1 ? "" : "s"}`;
    } else {
        const prevP = subMonthParts(subShiftMonth(subState.month, -1));
        const prevName = prevP ? SUB_MONTHS[prevP.m] : "previous month";
        let deltaText;
        if (Math.abs(delta || 0) < 0.005) deltaText = `same as ${prevName}`;
        else if (delta > 0) deltaText = `+${fmt2(delta)} vs. ${prevName}`;
        else deltaText = `−${fmt2(Math.abs(delta))} vs. ${prevName}`;
        sub$("sub-k1-sub").textContent = `${count} recurring charge${count === 1 ? "" : "s"} · ${deltaText}`;
    }

    const annual = s.annualized_total || 0;
    const active = s.active_subscriptions_count || 0;
    const daily = s.daily_average || 0;
    sub$("sub-k2-value").innerHTML = subCalData && subCalData.month != null
        ? `${escapeHtml(String(fmt2(annual)).replace(/[\s\u00a0\u202f]*€\s*$/u, "").trim())} €<small>/yr</small>`
        : "—";
    sub$("sub-k2-sub").innerHTML = subCalData && subCalData.month != null
        ? `${active} active subscription${active === 1 ? "" : "s"} · <span class="money">${fmt2(daily)} per day</span>`
        : "";

    const top = s.top_category;
    if (top) {
        const color = subBrandColor(top.name, top.name);
        sub$("sub-k3-value").innerHTML =
            `<span class="sub-cat-dot" style="background:${color}"></span>` +
            `${escapeHtml(top.name)} · <span class="money">${fmt2(top.amount)}</span>`;
        sub$("sub-k3-value").style.fontSize = "19px";
        sub$("sub-k3-sub").textContent =
            `${Math.round(top.share_pct)} % of ${monthName} total · ` +
            `${top.count} charge${top.count === 1 ? "" : "s"}`;
    } else {
        sub$("sub-k3-value").textContent = "—";
        sub$("sub-k3-value").style.fontSize = "";
        sub$("sub-k3-sub").textContent = count === 0 && subCalData && subCalData.month
            ? `No charges in ${monthName}` : "";
    }

    if (animate) {
        document.querySelectorAll(".sub-kpi").forEach(k => {
            k.classList.remove("swap");
            void k.offsetWidth;
            k.classList.add("swap");
        });
    }
}

// ── Filters ─────────────────────────────────────────────────────────
function renderSubFilters() {
    const cats = subMonthCategories(subCalData && subCalData.charges);
    const html = [`<button type="button" class="sub-pill${subState.filter === "all" ? " active" : ""}" data-filter="all">All</button>`]
        .concat(cats.map(c =>
            `<button type="button" class="sub-pill${subState.filter === c ? " active" : ""}" data-filter="${escapeHtml(c)}">${escapeHtml(c)}</button>`))
        .join("");
    ["sub-cal-filters", "sub-list-filters"].forEach(id => {
        const el = sub$(id);
        if (el) el.innerHTML = html;
    });
}

// ── Calendar grid ───────────────────────────────────────────────────
function renderSubGrid(dir) {
    const grid = sub$("sub-grid");
    const title = sub$("sub-cal-title");
    const listTitle = sub$("sub-list-title");
    if (!grid) return;

    const p = subMonthParts(subState.month);
    if (!p) {
        grid.className = "sub-grid rows-5";
        grid.innerHTML = `<div class="sub-empty-msg">No imported months yet. Add transactions to open the calendar.</div>`;
        if (title) title.textContent = "";
        if (listTitle) listTitle.textContent = "";
        _subNavDisabled(true, true, true);
        return;
    }

    const { y, m } = p;
    const first = new Date(y, m, 1);
    const lead = (first.getDay() + 6) % 7;
    const dim = subDaysIn(y, m);
    const rows = Math.ceil((lead + dim) / 7);
    const charges = subCalData.charges || [];
    const byDay = {};
    charges.forEach(c => {
        (byDay[c.day] || (byDay[c.day] = [])).push(c);
    });
    Object.values(byDay).forEach(list => list.sort((a, b) => b.amount - a.amount));

    const todayIso = new Date().toISOString().slice(0, 10);
    let html = "";
    for (let i = 0; i < rows * 7; i++) {
        const dnum = i - lead + 1;
        const out = dnum < 1 || dnum > dim;
        const date = new Date(y, m, dnum);
        const iso = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
        const isToday = !out && iso === todayIso;
        let label = String(date.getDate());
        if (date.getDate() === 1) {
            label = `<span class="mon">${SUB_MONTHS[date.getMonth()].slice(0, 3)}</span>${label}`;
        }
        html += `<div class="sub-cell${out ? " out" : ""}" data-day="${out ? "" : dnum}">` +
                `<div class="sub-cell-top"><span class="sub-dn${isToday ? " today" : ""}">${label}</span></div>`;
        if (!out) {
            const items = byDay[dnum] || [];
            html += `<div class="sub-chips">`;
            items.forEach(c => {
                const stacked = items.length > 1;
                const key = subChargeKey(c);
                const sel = subState.sel === key;
                const visible = subState.filter === "all" || (c.category || "Other") === subState.filter;
                const brand = subBrandColor(c.store, c.category);
                html += `<button type="button" class="sub-chip${sel ? " selected" : ""}${stacked ? " stacked" : ""}${visible ? "" : " dim"}" ` +
                        `style="--brand:${brand}" data-key="${escapeHtml(key)}" ` +
                        `title="${escapeHtml(c.store)} · ${fmt2(c.amount)}">` +
                        `<span class="lg">${subLogoHtml(c.store)}</span>` +
                        `<span class="nm">${escapeHtml(c.store)}</span>` +
                        `<span class="am">${fmt2(c.amount)}</span></button>`;
            });
            html += `</div>`;
        }
        html += `</div>`;
    }
    grid.innerHTML = html;
    grid.className = `sub-grid rows-${rows}`;
    if (dir) {
        void grid.offsetWidth;
        grid.classList.add(dir > 0 ? "slide-next" : "slide-prev");
    }

    const titleHtml = `${SUB_MONTHS[m]} <span>${y}</span>`;
    if (title) title.innerHTML = titleHtml;
    if (listTitle) listTitle.innerHTML = titleHtml;

    const atMin = subState.available.min && subState.month <= subState.available.min;
    const atMax = subState.available.max && subState.month >= subState.available.max;
    const atLatest = !subState.latest || subState.month === subState.latest;
    _subNavDisabled(!!atMin, !!atMax, !!atLatest);
}

function _subNavDisabled(atMin, atMax, atLatest) {
    ["sub-prev-month", "sub-prev-month-list"].forEach(id => {
        const el = sub$(id); if (el) el.disabled = atMin || !subState.month;
    });
    ["sub-next-month", "sub-next-month-list"].forEach(id => {
        const el = sub$(id); if (el) el.disabled = atMax || !subState.month;
    });
    ["sub-btn-today", "sub-btn-today-list"].forEach(id => {
        const el = sub$(id); if (el) el.disabled = atLatest || !subState.latest;
    });
}

// ── Right rail ──────────────────────────────────────────────────────
function renderSubRail() {
    const rail = sub$("sub-rail");
    if (!rail) return;
    if (subState.sel) { renderSubDetail(rail); return; }

    const p = subMonthParts(subState.month);
    const monthName = p ? SUB_MONTHS[p.m] : "Month";
    const occ = subVisibleCharges(subCalData && subCalData.charges);
    const sorted = occ.slice().sort((a, b) => {
        if (subState.sort === "amount") return b.amount - a.amount || a.day - b.day;
        return a.date.localeCompare(b.date) || b.amount - a.amount;
    });

    let html = `<div class="sub-rail-head"><h2>${monthName} charges</h2>` +
        `<button type="button" class="sub-sort-btn" id="sub-sort-btn" data-sort="${subState.sort}">` +
        `<span>${subState.sort === "date" ? "By date" : "By amount"}</span>${SUB_SORT_SVG}</button></div>` +
        `<div class="sub-rail-body">`;
    sorted.forEach(c => { html += subRailRow(c); });
    if (!sorted.length) {
        html += `<div class="sub-empty">${subState.filter === "all"
            ? `No recurring charges in ${monthName}.`
            : `No ${escapeHtml(subState.filter)} charges in ${monthName}.`}</div>`;
    }
    html += `</div>`;
    rail.innerHTML = html;
}

function subRailRow(c, opts = {}) {
    const key = subChargeKey(c);
    const sel = !opts.noSel && subState.sel === key;
    return `<button type="button" class="sub-r-row${sel ? " selected" : ""}" data-key="${escapeHtml(key)}">` +
        `<span class="lg">${subLogoHtml(c.store)}</span>` +
        `<div class="sub-r-main"><div class="sub-r-name">${escapeHtml(c.store)}</div>` +
        `<div class="sub-r-when">${opts.when || `${subShortDate(c.date)} · ${escapeHtml(c.category || "Other")}`}</div></div>` +
        `<div class="sub-r-amt">${fmt2(c.amount)}</div></button>`;
}

function renderSubDetail(rail) {
    const c = (subCalData.charges || []).find(x => subChargeKey(x) === subState.sel);
    if (!c) { subState.sel = null; renderSubRail(); return; }
    const p = subMonthParts(subState.month);
    const monthName = p ? SUB_MONTHS[p.m] : "Month";
    const sameDay = (subCalData.charges || []).filter(x => x.day === c.day && subChargeKey(x) !== subState.sel);
    const series = (recurringData && recurringData.items || [])
        .find(i => i.signature === c.signature);
    const rawNote = c.raw_store && c.raw_store.trim().toLowerCase() !== (c.store || "").trim().toLowerCase()
        ? `<div class="sub-d-raw">${escapeHtml(c.raw_store)}</div>` : "";

    let html = `<div class="sub-rail-head"><button type="button" class="sub-back" id="sub-detail-back">${SUB_CHEV_L}Back to ${monthName} charges</button></div>`;
    html += `<div class="sub-rail-body" style="padding:0 0 10px">`;
    html += `<div class="sub-d-hero"><span class="lg">${subLogoHtml(c.store)}</span>` +
            `<div><div class="sub-d-name">${escapeHtml(c.store)}</div>` +
            `<span class="sub-d-cat">${escapeHtml(c.category || "Other")}</span>${rawNote}</div></div>`;
    html += `<div class="sub-d-amount"><span class="v">${fmt2(c.amount)}</span></div>`;
    html += `<dl class="sub-d-list">` +
        `<div class="sub-d-item"><dt>Charge date</dt><dd>${subShortDate(c.date)} ${c.date.slice(0, 4)}</dd></div>` +
        `<div class="sub-d-item"><dt>Repeats</dt><dd>${escapeHtml(subCadenceLabel(c))}</dd></div>` +
        `<div class="sub-d-item"><dt>Annual cost</dt><dd class="money">${fmt2(c.annual_cost != null ? c.annual_cost : c.amount * 12)}</dd></div>` +
        `<div class="sub-d-item"><dt>Share of month</dt><dd>${(c.share_pct != null ? c.share_pct : 0).toLocaleString("fi-FI", { maximumFractionDigits: 1 })} %</dd></div>` +
        `<div class="sub-d-item"><dt>Category</dt><dd>${escapeHtml(c.category || "Other")}</dd></div>` +
        `<div class="sub-d-item"><dt>Group</dt><dd>${escapeHtml(RECURRING_GROUP_LABEL[c.group] || c.group || "Subscriptions")}</dd></div>` +
        `</dl>`;

    html += `<div class="sub-d-actions">`;
    if (c.signature) {
        html += `<button type="button" class="btn btn-secondary btn-sm" id="sub-detail-move">Move group</button>`;
        html += `<button type="button" class="btn btn-ghost btn-sm" id="sub-detail-hide" style="color:var(--red)">Hide</button>`;
    }
    if (series && series.is_manual && series.manual_id) {
        html += `<button type="button" class="btn btn-ghost btn-sm" id="sub-detail-delete" style="color:var(--red)">Remove</button>`;
    }
    html += `</div>`;

    if (sameDay.length) {
        html += `<div class="sub-d-others"><h3>Also on ${SUB_MONTHS[p.m].slice(0, 3)} ${c.day}</h3>`;
        sameDay.forEach(x => { html += subRailRow(x); });
        html += `</div>`;
    }
    html += `</div>`;
    rail.innerHTML = html;

    // Wire actions after insert.
    const hideBtn = sub$("sub-detail-hide");
    if (hideBtn) hideBtn.onclick = () => dismissRecurring(encodeURIComponent(c.signature));
    const moveBtn = sub$("sub-detail-move");
    if (moveBtn) moveBtn.onclick = () => openMoveRecurring(encodeURIComponent(c.signature));
    const delBtn = sub$("sub-detail-delete");
    if (delBtn && series) delBtn.onclick = () => deleteSubscription(series.manual_id);
}

// ── List (month charges table) ──────────────────────────────────────
function renderSubTable() {
    const body = sub$("sub-tbl-body");
    if (!body) return;
    const charges = subVisibleCharges(subCalData && subCalData.charges).slice();
    const monthTotal = (subCalData && subCalData.summary && subCalData.summary.month_total) ||
        charges.reduce((s, c) => s + c.amount, 0);
    const dir = subState.listDir;
    charges.sort((a, b) => {
        let cmp = 0;
        if (subState.listSort === "amount" || subState.listSort === "share") cmp = a.amount - b.amount;
        else if (subState.listSort === "name") cmp = (a.store || "").localeCompare(b.store || "");
        else cmp = a.date.localeCompare(b.date) || b.amount - a.amount;
        return cmp * dir;
    });

    document.querySelectorAll(".sub-tbl th.sortable").forEach(th => {
        const labels = { amount: "Amount", share: "Share", name: "Subscription", date: "Charge date" };
        const base = labels[th.dataset.sort] || th.dataset.sort;
        th.innerHTML = base + (subState.listSort === th.dataset.sort
            ? `<span class="arr">${dir > 0 ? "↑" : "↓"}</span>` : "");
    });

    body.innerHTML = charges.map(c => {
        const key = subChargeKey(c);
        const sel = subState.sel === key;
        const share = c.share_pct != null ? c.share_pct
            : (monthTotal ? Math.round(c.amount / monthTotal * 1000) / 10 : 0);
        const annual = c.annual_cost != null ? c.annual_cost : c.amount * 12;
        return `<tr class="row${sel ? " selected" : ""}" data-key="${escapeHtml(key)}">` +
            `<td><div class="sub-svc-cell"><span class="lg">${subLogoHtml(c.store)}</span>${escapeHtml(c.store)}</div></td>` +
            `<td>${escapeHtml(c.category || "Other")}</td>` +
            `<td>${subShortDate(c.date)}</td>` +
            `<td>${escapeHtml((c.cadence || "monthly").replace(/^./, ch => ch.toUpperCase()))}</td>` +
            `<td class="r money">${fmt2(c.amount)}</td>` +
            `<td class="r money">${fmt2(annual)}</td>` +
            `<td class="r">${share.toLocaleString("fi-FI", { maximumFractionDigits: 1 })} %</td></tr>`;
    }).join("") || `<tr><td colspan="7" class="sub-empty">No charges match this filter.</td></tr>`;

    const p = subMonthParts(subState.month);
    const tot = charges.reduce((s, c) => s + c.amount, 0);
    const countEl = sub$("sub-tbl-count");
    const totalEl = sub$("sub-tbl-total");
    if (countEl) {
        countEl.textContent = p
            ? `${charges.length} charge${charges.length === 1 ? "" : "s"} · ${SUB_MONTHS[p.m]} ${p.y}`
            : "";
    }
    if (totalEl) totalEl.textContent = charges.length ? `Total ${fmt2(tot)}` : "";
}

function renderSubAll(dir, kpiAnim) {
    renderSubKpis(kpiAnim);
    renderSubFilters();
    renderSubGrid(dir);
    renderSubRail();
    renderSubTable();
    // Keep calendar/list visibility in sync with state.
    const cal = sub$("sub-cal-workspace");
    const list = sub$("sub-list-view");
    const manage = sub$("sub-manage");
    if (cal) cal.hidden = subState.view !== "calendar";
    if (list) list.hidden = subState.view !== "list";
    if (manage) manage.hidden = subState.view !== "list";
}

function subSelectKey(key) {
    if (!key) return;
    if (subState.sel === key) subState.sel = null;
    else subState.sel = key;
    if (subState.view === "list" && subState.sel) setSubsView("calendar");
    else {
        renderSubGrid(0);
        renderSubRail();
        renderSubTable();
    }
}

function subGo(dir) {
    if (!subState.month) return;
    const next = subShiftMonth(subState.month, dir);
    if (!next) return;
    const { min, max } = subState.available;
    if (min && next < min) return;
    if (max && next > max) return;
    loadSubCalendar(next, { dir, animateKpi: true, clearSel: true });
}

function subGoLatest() {
    if (!subState.latest || subState.month === subState.latest) return;
    const a = subMonthParts(subState.month);
    const b = subMonthParts(subState.latest);
    const dir = (b.y * 12 + b.m) >= (a.y * 12 + a.m) ? 1 : -1;
    loadSubCalendar(subState.latest, { dir, animateKpi: true, clearSel: true });
}

// ── Event wiring (once) ─────────────────────────────────────────────
function initSubCalendarUi() {
    if (initSubCalendarUi._done) return;
    initSubCalendarUi._done = true;

    const grid = sub$("sub-grid");
    if (grid) grid.addEventListener("click", e => {
        const chip = e.target.closest(".sub-chip");
        if (chip) { subSelectKey(chip.dataset.key); return; }
        const cell = e.target.closest(".sub-cell");
        if (!cell || cell.classList.contains("out") || !cell.dataset.day) return;
        const day = Number(cell.dataset.day);
        const items = (subCalData && subCalData.charges || []).filter(c => c.day === day);
        if (items.length) subSelectKey(subChargeKey(items[0]));
        else if (subState.sel) { subState.sel = null; renderSubAll(0, false); }
    });

    const rail = sub$("sub-rail");
    if (rail) rail.addEventListener("click", e => {
        if (e.target.closest("#sub-detail-back")) {
            subState.sel = null; renderSubRail(); renderSubGrid(0); renderSubTable(); return;
        }
        if (e.target.closest("#sub-sort-btn")) {
            subState.sort = subState.sort === "date" ? "amount" : "date";
            renderSubRail(); return;
        }
        const row = e.target.closest(".sub-r-row");
        if (row) subSelectKey(row.dataset.key);
    });

    const tblBody = sub$("sub-tbl-body");
    if (tblBody) tblBody.addEventListener("click", e => {
        const tr = e.target.closest("tr.row");
        if (tr) subSelectKey(tr.dataset.key);
    });

    document.querySelectorAll(".sub-tbl th.sortable").forEach(th => {
        th.addEventListener("click", () => {
            const s = th.dataset.sort;
            if (subState.listSort === s) subState.listDir = -subState.listDir;
            else {
                subState.listSort = s;
                subState.listDir = (s === "amount" || s === "share") ? -1 : 1;
            }
            renderSubTable();
        });
    });

    ["sub-prev-month", "sub-prev-month-list"].forEach(id =>
        sub$(id)?.addEventListener("click", () => subGo(-1)));
    ["sub-next-month", "sub-next-month-list"].forEach(id =>
        sub$(id)?.addEventListener("click", () => subGo(1)));
    ["sub-btn-today", "sub-btn-today-list"].forEach(id =>
        sub$(id)?.addEventListener("click", () => subGoLatest()));

    document.addEventListener("click", e => {
        const pill = e.target.closest(".sub-pill[data-filter]");
        if (!pill || !pill.closest("#page-subscriptions")) return;
        subState.filter = pill.dataset.filter;
        renderSubAll(0, false);
    });

    document.addEventListener("keydown", e => {
        if (!document.getElementById("page-subscriptions")?.classList.contains("active")) return;
        if (e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
        if (e.key === "ArrowLeft") { e.preventDefault(); subGo(-1); }
        if (e.key === "ArrowRight") { e.preventDefault(); subGo(1); }
        if (e.key === "Escape" && subState.sel) {
            subState.sel = null; renderSubAll(0, false);
        }
    });
}

// Boot the listeners once the DOM is ready (script is at the end of body).
initSubCalendarUi();

// ── The management table (existing) ─────────────────────────────────
function recurringRow(i) {
    const s = RECURRING_STATUS[i.status] || { label: i.status, cls: "" };
    const cat = i.category ? ` · ${i.category}` : "";
    const manualTag = i.is_manual ? ` <span class="recurring-manual">added</span>` : "";
    const movedTag  = i.moved ? ` <span class="recurring-manual" title="You filed this here">moved</span>` : "";
    const seen = i.is_manual ? "Added manually" : `${i.occurrences}× seen`;
    const todayIso = new Date().toISOString().slice(0, 10);
    const duePast = i.next_date && i.next_date < todayIso && i.status !== "stopped";
    const nextDue = i.next_date
        ? (duePast
            ? `<span style="color:var(--orange)" title="Expected date has passed — the series may have lapsed">${fmtDate(i.next_date)}</span>`
            : i.status === "stopped"
                ? `<span style="color:var(--text-tertiary)" title="The charge expected on this date never arrived">${fmtDate(i.next_date)}</span>`
                : fmtDate(i.next_date))
        : "—";
    const priceMove = i.prev_amount
        ? `<div class="recurring-pricemove" title="Charged ${fmt(i.prev_amount)} until ${fmtDate(i.price_changed_on)}">
               ${fmt(i.prev_amount)} → <strong>${fmt(i.last_amount)}</strong>
               <span class="recurring-pricepct">${i.price_change_pct > 0 ? "+" : ""}${i.price_change_pct}%</span>
           </div>`
        : "";
    const cadenceCell = i.cadence === "monthly"
        ? `<span style="text-transform:capitalize">${i.cadence}</span>`
        : `<span style="text-transform:capitalize">${i.cadence}</span>
           <div class="recurring-cadence-note">${fmt(i.last_amount)} at a time</div>`;
    const remove = i.is_manual
        ? { fn: `deleteSubscription(${i.manual_id})`, title: "Remove this subscription" }
        : { fn: `dismissRecurring('${encodeURIComponent(i.signature || "")}')`, title: "Hide this series" };
    const move = i.signature
        ? `<button class="recurring-hide recurring-move" title="Move to another group" aria-label="Move to another group"
              onclick="openMoveRecurring('${encodeURIComponent(i.signature)}')">⇄</button>`
        : "";
    return `<tr>
        <td><div style="font-weight:600">${escapeHtml(i.store)}${manualTag}${movedTag}</div>
            <div style="font-size:11px;color:var(--text-tertiary)">${seen}${escapeHtml(cat)}</div>
            ${priceMove}</td>
        <td>${cadenceCell}</td>
        <td class="money" style="text-align:right;font-weight:600" title="Typical charge: ${fmt(i.avg_amount)}">${fmt(i.monthly_cost)}</td>
        <td>${nextDue}</td>
        <td><span class="recurring-badge ${s.cls}">${s.label}</span></td>
        <td style="text-align:right;white-space:nowrap">${move}<button class="recurring-hide" title="${remove.title}" aria-label="${remove.title}"
            onclick="${remove.fn}">✕</button></td>
    </tr>`;
}

function groupHeaderRow(label, blurb, total, count) {
    const right = total != null
        ? `<span class="recurring-group-total">${fmt(total)}/mo</span>`
        : count != null ? `<span class="recurring-group-total">${count}</span>` : "";
    return `<tr class="recurring-group-row"><td colspan="6">
        <div class="recurring-group-head">
            <div><span class="recurring-group-label">${escapeHtml(label)}</span>
                 <span class="recurring-group-blurb">${escapeHtml(blurb)}</span></div>
            ${right}
        </div></td></tr>`;
}

function collapsibleHeaderRow(label, count, open, toggle) {
    return `<tr class="recurring-group-row"><td colspan="6">
        <button class="recurring-group-head recurring-group-toggle" onclick="${toggle}">
            <div><span class="recurring-group-label">${escapeHtml(label)}</span>
                 <span class="recurring-group-blurb">${count} ${count === 1 ? "series" : "series"}</span></div>
            <span class="recurring-group-total">${open ? "Hide" : "Show"}</span>
        </button></td></tr>`;
}

function renderRecurring(data) {
    const body    = document.getElementById("recurring-body");
    const summary = document.getElementById("recurring-summary");
    if (!body) return;
    const items   = data.items || [];
    const groups  = (data.summary && data.summary.groups) || {};
    const hidden  = data.dismissed || [];

    if (summary) {
        summary.innerHTML = (items.length || hidden.length)
            ? `<span class="money"><strong>${fmt(data.summary.monthly_total)}</strong>/mo</span>` +
              `<span class="money" style="margin-left:12px"><strong>${fmt(data.summary.annual_total)}</strong>/yr</span>` +
              `<span style="margin-left:12px">${data.summary.active_count} subscription${data.summary.active_count === 1 ? "" : "s"}</span>`
            : "";
    }

    if (!items.length && !hidden.length) {
        body.innerHTML = `<tr><td colspan="6" style="color:var(--text-tertiary);padding:16px">No recurring charges detected yet.</td></tr>`;
        return;
    }

    const live  = items.filter(i => i.status !== "stopped");
    const ended = items.filter(i => i.status === "stopped");

    let html = "";
    for (const g of RECURRING_GROUPS) {
        const rows = live.filter(i => i.group === g.key);
        if (!rows.length) continue;
        const gs = groups[g.key] || {};
        const total = g.key === "income" ? null : gs.monthly_total;
        html += groupHeaderRow(g.label, g.blurb, total, rows.length);
        html += rows.map(recurringRow).join("");
    }
    if (ended.length) {
        html += collapsibleHeaderRow("Ended", ended.length, recurringShowEnded,
                                     "toggleRecurringEnded()");
        if (recurringShowEnded) html += ended.map(recurringRow).join("");
    }
    if (hidden.length) {
        html += collapsibleHeaderRow("Hidden", hidden.length, recurringShowHidden,
                                     "toggleRecurringHidden()");
        if (recurringShowHidden) html += hidden.map(hiddenRow).join("");
    }
    body.innerHTML = html;
}

function hiddenRow(h) {
    return `<tr class="recurring-hidden-row">
        <td><div style="font-weight:600">${escapeHtml(h.store)}</div>
            <div style="font-size:11px;color:var(--text-tertiary)">Hidden — not counted anywhere</div></td>
        <td style="text-transform:capitalize">${escapeHtml(h.cadence || "")}</td>
        <td colspan="3"></td>
        <td style="text-align:right"><button class="btn btn-ghost btn-sm"
            onclick="restoreRecurring('${encodeURIComponent(h.signature)}')">Restore</button></td>
    </tr>`;
}

function toggleRecurringEnded()  { recurringShowEnded  = !recurringShowEnded;  renderRecurring(recurringData); }
function toggleRecurringHidden() { recurringShowHidden = !recurringShowHidden; renderRecurring(recurringData); }

function renderUpcoming(data) {
    const box   = document.getElementById("recurring-upcoming");
    const total = document.getElementById("recurring-upcoming-total");
    if (!box) return;
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const horizon = new Date(today); horizon.setDate(horizon.getDate() + 30);
    const isoToday   = today.toISOString().slice(0, 10);
    const isoHorizon = horizon.toISOString().slice(0, 10);

    const due = (data.items || [])
        .filter(i => i.group === "subscription" && i.status !== "stopped"
                     && i.next_date && i.next_date >= isoToday && i.next_date <= isoHorizon)
        .sort((a, b) => a.next_date.localeCompare(b.next_date));

    if (!due.length) {
        if (total) total.textContent = "";
        box.innerHTML = `<div class="sub-upcoming-empty">Nothing due in the next 30 days.</div>`;
        return;
    }
    const sum = due.reduce((a, i) => a + i.last_amount, 0);
    if (total) {
        total.textContent = `${fmt(sum)} due`;
        total.classList.add("money");
    }
    box.innerHTML = due.map(i => {
        const days = Math.round((new Date(i.next_date) - today) / 86400000);
        const when = days === 0 ? "today" : days === 1 ? "tomorrow" : `in ${days} days`;
        const yearly = i.cadence === "yearly"
            ? ` <span class="recurring-manual" title="Billed once a year">yearly</span>` : "";
        return `<div class="sub-upcoming-row">
            <div><div class="sub-upcoming-store">${escapeHtml(i.store)}${yearly}</div>
                 <div class="sub-upcoming-when">${fmtDate(i.next_date)} · ${when}</div></div>
            <div class="sub-upcoming-amt">${fmt(i.last_amount)}</div>
        </div>`;
    }).join("");
}

async function loadRecurringHistory() {
    const canvas = document.getElementById("chart-recurring-history");
    if (!canvas || typeof Chart === "undefined") return;
    let data;
    try {
        data = await api("/api/recurring/history?months=12");
    } catch (e) {
        return;
    }
    renderRecurringHistory(data.months || []);
}

function renderRecurringHistory(months) {
    if (charts.recurringHistory) charts.recurringHistory.destroy();
    const note = document.getElementById("recurring-history-note");
    const ctx  = document.getElementById("chart-recurring-history");
    if (!ctx) return;
    const thisMonth = new Date().toISOString().slice(0, 7);
    const full = months.filter(m => m.month !== thisMonth);
    const totals = full.map(m => m.total);
    const nonZero = totals.filter(v => v > 0);

    if (note) {
        if (nonZero.length >= 4) {
            const firstHalf = nonZero.slice(0, Math.floor(nonZero.length / 2));
            const lastHalf  = nonZero.slice(Math.floor(nonZero.length / 2));
            const a = firstHalf.reduce((x, y) => x + y, 0) / firstHalf.length;
            const b = lastHalf.reduce((x, y) => x + y, 0) / lastHalf.length;
            const pct = a > 0 ? Math.round((b - a) / a * 100) : 0;
            note.innerHTML = Math.abs(pct) < 5
                ? `Steady near <span class="money">${fmt(b)}/mo</span>`
                : `<span style="color:var(--${pct > 0 ? "red" : "green"})">${pct > 0 ? "↑" : "↓"} ${Math.abs(pct)}%</span> — <span class="money">${fmt(a)} → ${fmt(b)}/mo</span>`;
        } else {
            note.textContent = "Month by month";
        }
    }

    charts.recurringHistory = new Chart(ctx, {
        type: "bar",
        data: {
            labels: months.map(m => monthLabel(m.month)),
            datasets: [{
                label: "Subscriptions",
                data: months.map(m => m.total),
                backgroundColor: months.map(m => m.month === thisMonth
                    ? rgbaVar("--accent", 0.3) : rgbaVar("--accent", 0.85)),
                borderRadius: 6, borderSkipped: false,
            }],
        },
        options: {
            ...chartOptions(),
            plugins: {
                ...chartOptions().plugins,
                tooltip: {
                    callbacks: {
                        label: c => `Subscriptions: ${fmt(c.parsed.y)}`,
                        afterLabel: c => months[c.dataIndex].month === thisMonth
                            ? "  this month so far" : "",
                    },
                },
            },
        },
    });
}

// After hide / restore / move / add / delete, refresh both calendar and list.
async function refreshSubscriptions() {
    await Promise.all([
        loadSubCalendar(subState.month, { clearSel: true }),
        loadRecurringList(),
    ]);
}

async function dismissRecurring(sig) {
    try {
        await api("/api/recurring/dismiss", { method: "POST", body: { signature: decodeURIComponent(sig) } });
        toast("Hidden — see Hidden under All recurring (List view)");
        await refreshSubscriptions();
    } catch (e) {
        toast("Could not hide series");
    }
}

async function restoreRecurring(sig) {
    try {
        await api(`/api/recurring/dismiss/${encodeURIComponent(decodeURIComponent(sig))}`,
                  { method: "DELETE" });
        toast("Restored");
        await refreshSubscriptions();
    } catch (e) {
        toast("Could not restore series");
    }
}

function openMoveRecurring(sigEnc) {
    const sig  = decodeURIComponent(sigEnc);
    const item = (recurringData?.items || []).find(i => i.signature === sig);
    // Calendar detail can open before /api/recurring returns; fall back to a
    // minimal item so Move still works from the charge's signature alone.
    const store = item ? item.store
        : ((subCalData && subCalData.charges) || []).find(c => c.signature === sig)?.store || sig;
    const current = item ? item.group : "subscription";
    const moved = !!(item && item.moved);
    const opts = RECURRING_GROUPS.map(g => `
        <button class="sub-move-opt ${g.key === current ? "active" : ""}"
                onclick="moveRecurring('${sigEnc}', '${g.key}')">
            <div class="sub-move-label">${escapeHtml(g.label)}</div>
            <div class="sub-move-blurb">${escapeHtml(g.blurb)}</div>
        </button>`).join("");
    const html = `<div class="modal-overlay" onclick="if(event.target===this)this.remove()">
        <div class="modal" style="max-width:420px">
            <div class="modal-title">Move “${escapeHtml(store)}”</div>
            <p class="confirm-text">Only the Subscriptions group counts toward the headline figure.</p>
            <div class="sub-move-list">${opts}</div>
            <div class="modal-actions">
                <button class="btn btn-secondary" onclick="this.closest('.modal-overlay').remove()">Cancel</button>
                ${moved ? `<button class="btn btn-ghost" onclick="moveRecurring('${sigEnc}', null)">Use the category again</button>` : ""}
            </div>
        </div>
    </div>`;
    document.body.insertAdjacentHTML("beforeend", html);
}

async function moveRecurring(sigEnc, group) {
    try {
        await api("/api/recurring/group",
                  { method: "PUT", body: { signature: decodeURIComponent(sigEnc), group } });
        closeTopOverlay();
        toast(group ? `Moved to ${RECURRING_GROUP_LABEL[group]}` : "Back to the category's own group");
        await refreshSubscriptions();
    } catch (e) {
        toast("Could not move it");
    }
}

function openAddSubscription() {
    const catOptions = ['<option value="">No category</option>'].concat(
        [...new Set(categories.map(c => c.name))].sort((a, b) => a.localeCompare(b))
            .map(n => `<option value="${escapeHtml(n)}">${escapeHtml(n)}</option>`)
    ).join("");
    const html = `<div class="modal-overlay" onclick="if(event.target===this)this.remove()">
        <div class="modal" style="max-width:440px">
            <div class="modal-title">Add subscription</div>
            <div class="form-group">
                <label class="form-label">Merchant</label>
                <input class="form-input" id="sub-store" placeholder="e.g. Spotify" autocomplete="off">
            </div>
            <div class="form-row">
                <div class="form-group">
                    <label class="form-label">Amount</label>
                    <input class="form-input" id="sub-amount" type="number" step="0.01" min="0" placeholder="0">
                </div>
                <div class="form-group">
                    <label class="form-label">Cadence</label>
                    <span class="pf-select"><select class="form-select" id="sub-cadence">
                        <option value="monthly">Monthly</option>
                        <option value="quarterly">Quarterly</option>
                        <option value="yearly">Yearly</option>
                    </select>${PF_CHEV}</span>
                </div>
            </div>
            <div class="form-row">
                <div class="form-group">
                    <label class="form-label">Type</label>
                    <span class="pf-select"><select class="form-select" id="sub-type">
                        <option value="expense">Expense</option>
                        <option value="income">Income</option>
                    </select>${PF_CHEV}</span>
                </div>
                <div class="form-group">
                    <label class="form-label">Category</label>
                    <span class="pf-select"><select class="form-select" id="sub-category">${catOptions}</select>${PF_CHEV}</span>
                </div>
            </div>
            <div class="modal-actions">
                <button class="btn btn-secondary" onclick="this.closest('.modal-overlay').remove()">Cancel</button>
                <button class="btn btn-primary" onclick="submitAddSubscription(this)">Add</button>
            </div>
        </div>
    </div>`;
    document.body.insertAdjacentHTML("beforeend", html);
    document.getElementById("sub-store").focus();
}

async function submitAddSubscription(btn) {
    const store    = document.getElementById("sub-store").value.trim();
    const amount   = parseFloat(document.getElementById("sub-amount").value);
    const cadence  = document.getElementById("sub-cadence").value;
    const type     = document.getElementById("sub-type").value;
    const category = document.getElementById("sub-category").value || null;
    if (!store)              { toast("Enter a merchant name"); return; }
    if (!(amount > 0))       { toast("Enter an amount greater than 0"); return; }
    try {
        await api("/api/subscriptions", { method: "POST", body: { store, amount, cadence, type, category } });
        btn.closest(".modal-overlay").remove();
        toast("Subscription added");
        await refreshSubscriptions();
    } catch (e) {
        toast("Could not add subscription");
    }
}

async function deleteSubscription(id) {
    try {
        await api(`/api/subscriptions/${id}`, { method: "DELETE" });
        toast("Removed");
        await refreshSubscriptions();
    } catch (e) {
        toast("Could not remove subscription");
    }
}
