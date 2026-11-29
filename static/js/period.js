// Balance — period.js
//
// The per-card period selector on the Dashboard: a stepper (‹ label ▾ ›) in the
// header of each card that has a period, the menu behind its label, and the
// "Set all" button that points every card at once.
//
// One of the ordered classic scripts index.html loads. They share one global
// scope on purpose: index.html wires ~95 inline handlers straight to these
// names, so these are plain scripts and not modules.
//
// A period is a small object: { preset: "ytd" | "3" | "6" | "12" | "24" | "all"
// | "latest" } or { from: "YYYY-MM", to: "YYYY-MM" }. periodMonths() turns it
// into the months with data that it covers, and every card reads its months
// from there.

const CARD_PERIOD_LABELS = {
    ytd: "Year to date", "3": "Last 3 months", "6": "Last 6 months",
    "12": "Last 12 months", "24": "Last 2 years", all: "All time",
};
const CARD_PERIOD_RANGES = ["ytd", "3", "6", "12", "24", "all"];
const MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// Which cards take a single month as well as a range. The other two read
// better over a span: one month alone is a poor line, and a poor pair of bars.
const CARD_PERIOD_TAKES_MONTHS = { overview: false, expense: true, income: true, trends: false };

// "latest" is live: it follows whichever month has data newest, so an import
// moves the category cards on with it.
const cardPeriods = {
    overview: { preset: "ytd" },
    expense:  { preset: "latest" },
    income:   { preset: "latest" },
    trends:   { preset: "ytd" },
};

const CP_ICON_PREV = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M15 18l-6-6 6-6"/></svg>';
const CP_ICON_NEXT = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18l6-6-6-6"/></svg>';
const CP_ICON_DOWN = '<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg>';
const CP_ICON_CHECK = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6L9 17l-5-5"/></svg>';

// ── Months ──────────────────────────────────────────────────────────
function availableMonths() {
    return [...new Set(cachedMonthly.map(r => r.month))].sort();
}

function monthIndex(ym) {
    const [y, m] = ym.split("-").map(Number);
    return y * 12 + m - 1;
}

function addMonths(ym, k) {
    const i = monthIndex(ym) + k;
    return `${Math.floor(i / 12)}-${String(i % 12 + 1).padStart(2, "0")}`;
}

function monthShortYear(ym) {
    return `${MONTH_ABBR[Number(ym.slice(5, 7)) - 1]} ${ym.slice(0, 4)}`;
}

// The months with data that a period covers, oldest first.
function periodMonths(state) {
    const avail = availableMonths();
    if (state.from) return avail.filter(m => m >= state.from && m <= state.to);
    switch (state.preset) {
        case "ytd": {
            const year = String(new Date().getFullYear());
            return avail.filter(m => m.startsWith(year));
        }
        case "latest": return avail.slice(-1);
        case "all":    return avail;
        default:       return avail.slice(-parseInt(state.preset, 10));
    }
}

function isSingleMonth(state) {
    return state.preset === "latest" || (!!state.from && state.from === state.to);
}

function periodLabel(state) {
    if (state.preset && state.preset !== "latest") return CARD_PERIOD_LABELS[state.preset];
    const ms = periodMonths(state);
    if (state.preset === "latest") return ms.length ? monthShortYear(ms[0]) : "Latest month";
    if (state.from === state.to) return monthShortYear(state.from);
    const [y1, y2] = [state.from.slice(0, 4), state.to.slice(0, 4)];
    const m1 = MONTH_ABBR[Number(state.from.slice(5, 7)) - 1];
    const m2 = MONTH_ABBR[Number(state.to.slice(5, 7)) - 1];
    return y1 === y2 ? `${m1}–${m2} ${y1}` : `${m1} ${y1}–${m2} ${y2}`;
}

// What the arrow would set, or null when it has nowhere to go. A single month
// steps to the next month that has data. A range of N months shifts by N, and
// the result is held inside the months with data.
function stepPeriod(state, dir) {
    const avail = availableMonths();
    const ms = periodMonths(state);
    if (!ms.length) return null;
    if (isSingleMonth(state)) {
        const next = avail[avail.indexOf(ms[0]) + dir];
        return next ? { from: next, to: next } : null;
    }
    const first = ms[0], last = ms[ms.length - 1];
    const span = monthIndex(last) - monthIndex(first) + 1;
    if (dir < 0) {
        if (first <= avail[0]) return null;
        const from = addMonths(first, -span);
        return { from: from < avail[0] ? avail[0] : from, to: addMonths(first, -1) };
    }
    if (last >= avail[avail.length - 1]) return null;
    const to = addMonths(last, span);
    const end = avail[avail.length - 1];
    return { from: addMonths(last, 1), to: to > end ? end : to };
}

// ── The stepper ─────────────────────────────────────────────────────
function renderCardPeriod(key) {
    const host = document.querySelector(`[data-card-period="${key}"]`);
    if (!host) return;
    closePeriodMenu();
    const state = cardPeriods[key];
    const hidePrev = stepPeriod(state, -1) ? "" : ' style="visibility:hidden"';
    const hideNext = stepPeriod(state, 1) ? "" : ' style="visibility:hidden"';
    host.querySelector(".card-stepper")?.remove();
    host.insertAdjacentHTML("afterbegin", `<div class="card-stepper">
        <button type="button" class="cp-arrow" data-dir="-1" aria-label="Previous period" data-tip="Previous period" data-tip-delay="fast"${hidePrev}>${CP_ICON_PREV}</button>
        <button type="button" class="cp-label" aria-haspopup="menu" aria-expanded="false"><span>${escapeHtml(periodLabel(state))}</span>${CP_ICON_DOWN}</button>
        <button type="button" class="cp-arrow" data-dir="1" aria-label="Next period" data-tip="Next period" data-tip-delay="fast"${hideNext}>${CP_ICON_NEXT}</button>
    </div>`);
}

// The Spending Heatmap steps by calendar year, not by month range, so it has
// its own small stepper built from the same pieces. "Set all" never touches it.
function renderHeatmapYear(years, current) {
    const host = document.getElementById("heatmap-year");
    if (!host) return;
    closePeriodMenu();
    host.querySelector(".card-stepper")?.remove();
    if (!years.length) return;
    const i = years.indexOf(current);
    const hidePrev = i > 0 ? "" : ' style="visibility:hidden"';
    const hideNext = i >= 0 && i < years.length - 1 ? "" : ' style="visibility:hidden"';
    host.insertAdjacentHTML("afterbegin", `<div class="card-stepper">
        <button type="button" class="cp-arrow" data-dir="-1" aria-label="Previous year" data-tip="Previous year" data-tip-delay="fast"${hidePrev}>${CP_ICON_PREV}</button>
        <button type="button" class="cp-label" aria-haspopup="menu" aria-expanded="false"><span>${current}</span>${CP_ICON_DOWN}</button>
        <button type="button" class="cp-arrow" data-dir="1" aria-label="Next year" data-tip="Next year" data-tip-delay="fast"${hideNext}>${CP_ICON_NEXT}</button>
    </div>`);
}

function stepHeatmapYear(dir) {
    const y = heatmapYears[heatmapYears.indexOf(heatmapYear) + dir];
    if (y !== undefined) loadHeatmap(y);
}

function toggleHeatmapYearMenu(anchor) {
    const host = anchor.closest("#heatmap-year");
    if (periodMenu && host.contains(periodMenu.el)) { closePeriodMenu(); return; }
    closePeriodMenu();
    const check = on => `<span class="cp-check">${on ? CP_ICON_CHECK : ""}</span>`;
    const el = document.createElement("div");
    el.className = "cp-menu";
    el.setAttribute("role", "menu");
    el.innerHTML = `<div class="cp-head">Years</div>` + [...heatmapYears].reverse().map(y =>
        `<button type="button" class="cp-item" role="menuitem" data-v="${y}"><span>${y}</span>${check(y === heatmapYear)}</button>`
    ).join("");
    host.appendChild(el);
    anchor.setAttribute("aria-expanded", "true");
    periodMenu = { el, anchor };
    el.addEventListener("click", e => {
        const btn = e.target.closest("[data-v]");
        if (!btn) return;
        closePeriodMenu();
        loadHeatmap(Number(btn.dataset.v));
    });
    openDropdownMenu(el, anchor);
}

function renderAllCardPeriods() {
    Object.keys(cardPeriods).forEach(renderCardPeriod);
}

// Redraw one card from its own period. A later request wins: stepping fast
// must not let a slow answer land over a newer one.
const _cardSeq = {};
async function reloadCard(key) {
    const seq = _cardSeq[key] = (_cardSeq[key] || 0) + 1;
    if (key === "overview") {
        const rows = overviewRows();
        renderSummaryCards(rows);
        renderMonthlyChart(rows);
    } else if (key === "trends") {
        if (drawnTrendsData) drawTrendsFromData(drawnTrendsData);
    } else {
        const data = await api(breakdownUrl(key));
        if (seq !== _cardSeq[key]) return;
        if (key === "income") renderIncomeBars(data);
        else renderCategoryBars(data);
    }
}

async function setCardPeriod(key, state, { flash = false } = {}) {
    cardPeriods[key] = state;
    renderCardPeriod(key);
    await reloadCard(key);
    if (flash) flashCards([key]);
}

function stepCardPeriod(key, dir) {
    const next = stepPeriod(cardPeriods[key], dir);
    if (next) setCardPeriod(key, next);
}

// A click on a month's bars in the Monthly Overview: both category cards go
// to that month.
async function setCategoryCardsMonth(month) {
    const state = { from: month, to: month };
    await Promise.all(["expense", "income"].map(k => setCardPeriod(k, { ...state })));
    flashCards(["expense", "income"]);
}

// A short wash of the accent on the cards that just moved, so the eye finds
// what a click far away changed. It does not scroll.
function flashCards(keys) {
    keys.forEach(key => {
        const card = document.querySelector(`[data-card-period="${key}"]`)?.closest(".card");
        if (!card) return;
        card.classList.remove("card-flash");
        void card.offsetWidth;
        card.classList.add("card-flash");
        setTimeout(() => card.classList.remove("card-flash"), 950);
    });
}

// ── Set all ─────────────────────────────────────────────────────────
let _setAllNoteTimer = null;

async function setAllPeriods(state) {
    // One month alone is a poor line and a poor pair of bars, so it goes to
    // the two category cards only; the other two keep their range.
    const single = isSingleMonth(state) || periodMonths(state).length === 1;
    const keys = single ? ["expense", "income"] : Object.keys(cardPeriods);
    const sig = k => periodMonths(cardPeriods[k]).join(",");
    const changed = keys.filter(k => sig(k) !== periodMonths(state).join(","));
    keys.forEach(k => { cardPeriods[k] = { ...state }; renderCardPeriod(k); });
    await Promise.all(keys.map(reloadCard));
    flashCards(changed);

    const note = document.getElementById("dash-setall-note");
    if (note) {
        note.textContent = `${single ? "Category cards" : "All cards"}: ${periodLabel(state)}`;
        note.classList.add("on");
        clearTimeout(_setAllNoteTimer);
        _setAllNoteTimer = setTimeout(() => note.classList.remove("on"), 2500);
    }
}

// ── The menu ────────────────────────────────────────────────────────
let periodMenu = null;   // { el, anchor }

function closePeriodMenu() {
    if (!periodMenu) return;
    periodMenu.el.remove();
    periodMenu.anchor.setAttribute("aria-expanded", "false");
    periodMenu = null;
}

// opts: host (element the menu sits in), anchor (the button), title, withMonths,
// current (the card's period, or null), onPick(state).
function openPeriodMenu({ host, anchor, title, withMonths, current, onPick }) {
    closePeriodMenu();
    const avail = availableMonths();
    const check = on => `<span class="cp-check">${on ? CP_ICON_CHECK : ""}</span>`;
    const item = (kind, value, text, on) =>
        `<button type="button" class="cp-item" role="menuitem" data-kind="${kind}" data-v="${value}">
            <span>${escapeHtml(text)}</span>${check(on)}</button>`;

    const ms = current ? periodMonths(current) : [];
    const customOn = !!current && !!current.from && current.from !== current.to;
    const single = !!current && isSingleMonth(current);
    const preset = current && current.preset;
    const from0 = ms.length ? ms[0] : avail[Math.max(0, avail.length - 6)];
    const to0 = ms.length ? ms[ms.length - 1] : avail[avail.length - 1];
    const options = sel => avail.map(m =>
        `<option value="${m}"${m === sel ? " selected" : ""}>${monthShortYear(m)}</option>`).join("");

    let html = `<div class="cp-head">${escapeHtml(title)}</div>`;
    html += CARD_PERIOD_RANGES.map(r => item("preset", r, CARD_PERIOD_LABELS[r], preset === r)).join("");
    html += item("custom", "", "Custom range…", customOn);
    html += `<div class="cp-custom" hidden>
        <label>From <select class="form-select" data-role="from">${options(from0)}</select></label>
        <label>To <select class="form-select" data-role="to">${options(to0)}</select></label>
        <button type="button" class="btn btn-primary btn-sm" data-kind="apply">Apply</button>
    </div>`;
    if (withMonths && avail.length) {
        html += `<div class="cp-sep"></div><div class="cp-head">Months</div>`;
        html += [...avail].reverse().map(m =>
            item("month", m, monthShortYear(m), single && ms[0] === m)).join("");
    }

    const el = document.createElement("div");
    el.className = "cp-menu";
    el.setAttribute("role", "menu");
    el.innerHTML = html;
    host.appendChild(el);
    anchor.setAttribute("aria-expanded", "true");
    periodMenu = { el, anchor };

    el.addEventListener("click", e => {
        const btn = e.target.closest("[data-kind]");
        if (!btn) return;
        const kind = btn.dataset.kind;
        if (kind === "custom") {
            const box = el.querySelector(".cp-custom");
            box.hidden = !box.hidden;
            if (!box.hidden) openDropdownMenu(el, anchor);
            return;
        }
        let state;
        if (kind === "preset") state = { preset: btn.dataset.v };
        else if (kind === "month") state = { from: btn.dataset.v, to: btn.dataset.v };
        else {
            let from = el.querySelector('[data-role="from"]').value;
            let to = el.querySelector('[data-role="to"]').value;
            if (from > to) [from, to] = [to, from];
            state = { from, to };
        }
        closePeriodMenu();
        onPick(state);
    });
    openDropdownMenu(el, anchor);
}

function toggleCardMenu(key, anchor) {
    const host = anchor.closest("[data-card-period]");
    if (periodMenu && host.contains(periodMenu.el)) { closePeriodMenu(); return; }
    openPeriodMenu({
        host, anchor,
        title: "Ranges",
        withMonths: CARD_PERIOD_TAKES_MONTHS[key],
        current: cardPeriods[key],
        onPick: state => setCardPeriod(key, state, { flash: false }),
    });
}

function toggleSetAllMenu(anchor) {
    const host = anchor.closest(".dash-setall");
    if (periodMenu && host.contains(periodMenu.el)) { closePeriodMenu(); return; }
    openPeriodMenu({
        host, anchor,
        title: "Set every card to",
        withMonths: true,
        current: null,
        onPick: setAllPeriods,
    });
}

document.addEventListener("click", e => {
    const arrow = e.target.closest(".cp-arrow");
    if (arrow && arrow.closest("#heatmap-year")) { stepHeatmapYear(Number(arrow.dataset.dir)); return; }
    if (arrow) {
        const host = arrow.closest("[data-card-period]");
        if (host) stepCardPeriod(host.dataset.cardPeriod, Number(arrow.dataset.dir));
        return;
    }
    const label = e.target.closest(".cp-label");
    if (label && label.closest("#heatmap-year")) { toggleHeatmapYearMenu(label); return; }
    if (label) {
        const host = label.closest("[data-card-period]");
        if (host) toggleCardMenu(host.dataset.cardPeriod, label);
        return;
    }
    const setAll = e.target.closest("#dash-setall-btn");
    if (setAll) { toggleSetAllMenu(setAll); return; }
    if (periodMenu && !periodMenu.el.contains(e.target)) closePeriodMenu();
});

// Capture phase, so Escape closes the menu and nothing else: the modal handler
// in core.js listens on the same node and would take the key for a modal below.
document.addEventListener("keydown", e => {
    if (e.key !== "Escape" || !periodMenu) return;
    e.preventDefault();
    e.stopPropagation();
    const anchor = periodMenu.anchor;
    closePeriodMenu();
    anchor.focus?.();
}, true);
