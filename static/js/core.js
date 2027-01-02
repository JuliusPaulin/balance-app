// Balance — core.js
//
// The plumbing every area shares: state, the fetch wrapper, api(),
// toasts, confirmDialog(), navigation, theme, chart theming, the category
// palette, fmt() and the card-fullscreen affordance.
//
// One of the ordered classic scripts index.html loads. They share one global
// scope on purpose: index.html wires ~95 inline handlers straight to these
// names, so these are plain scripts and not modules.

// ── State ────────────────────────────────────────────────────────────
let categories = [];
let currentPage = 1;
let stagingBatchId = null;
let stagingItems = [];   // may contain split virtual items
let stagingMeta = { filename: "" };   // set by whichever path enters review
let charts = {};
let merchantRules = [];
let monthsWithNotes = new Set();

// ── CSRF: global fetch wrapper ───────────────────────────────────────
// Server enforces a double-submit CSRF token on POST/PUT/PATCH/DELETE. Rather
// than touch each of the ~21 mutating call sites, we wrap window.fetch once so
// every same-origin mutating request automatically carries the X-CSRF-Token
// header. The token comes from the non-httpOnly `csrf_token` cookie the server
// sets on each response (also cached from /api/me as a fallback). GET/HEAD and
// cross-origin requests are passed through untouched.
const CSRF_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
let csrfTokenCache = null;  // populated by /api/me (loadAppState) as a fallback

function readCsrfCookie() {
    const m = document.cookie.match(/(?:^|;\s*)csrf_token=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : null;
}

function csrfToken() {
    return readCsrfCookie() || csrfTokenCache;
}

(function installCsrfFetch() {
    const nativeFetch = window.fetch.bind(window);
    window.fetch = function (input, init = {}) {
        const method = (init.method || (typeof input !== "string" && input.method) || "GET").toUpperCase();
        // Determine the request URL to confirm it's same-origin.
        let url;
        try {
            url = new URL(typeof input === "string" ? input : input.url, window.location.origin);
        } catch (e) {
            url = null;
        }
        const sameOrigin = !url || url.origin === window.location.origin;
        if (CSRF_METHODS.has(method) && sameOrigin) {
            const token = csrfToken();
            if (token) {
                const headers = new Headers(init.headers || (typeof input !== "string" && input.headers) || undefined);
                if (!headers.has("X-CSRF-Token")) headers.set("X-CSRF-Token", token);
                init = { ...init, headers };
            }
        }
        const promise = nativeFetch(input, init);
        // Show the top loading bar while any real request is in flight (skip the
        // silent keep-alive pings so the bar doesn't flash every 10 minutes, and
        // Balance AI, which waits on a local model for ten or twenty seconds and
        // shows that in its own panel — blurring out the figures being asked
        // about is the one thing that must not happen while it thinks).
        if (!url || !SELF_TIMED_PATHS.some(p => url.pathname.startsWith(p))) {
            beginLoading();
            promise.then(endLoading, endLoading);
        }
        return promise;
    };
})();

// Requests that carry their own waiting state, and so must not raise the
// app-wide one.
// /api/updates* carries its own card and Settings progress; the global overlay
// sat above that card (z-index 9999 vs 1000) and hid every phase behind a bare
// spinner whenever Sparkle's main-thread status call took longer than 400ms.
const SELF_TIMED_PATHS = [
    "/healthz", "/api/chat", "/api/planning", "/api/categories/suggest-icon",
    "/api/updates", "/api/receipts/inbox",
];

// ── Global loading indicator ────────────────────────────────────────
// The overlay only appears when a request is actually slow (>400 ms). Fast
// page switches render without the full-screen blur flash; long work (first
// recurring scan, big imports) still gets covered (design #4).
let _loadingCount = 0;
let _loadingTimer = null;
const LOADING_DELAY_MS = 400;
function beginLoading() {
    _loadingCount++;
    if (_loadingCount === 1 && !_loadingTimer) {
        _loadingTimer = setTimeout(() => {
            _loadingTimer = null;
            if (_loadingCount > 0) document.documentElement.classList.add("loading");
        }, LOADING_DELAY_MS);
    }
}
function endLoading() {
    _loadingCount = Math.max(0, _loadingCount - 1);
    if (_loadingCount === 0) {
        if (_loadingTimer) { clearTimeout(_loadingTimer); _loadingTimer = null; }
        document.documentElement.classList.remove("loading");
    }
}

// ── API Helper ──────────────────────────────────────────────────────
// Nearly every call the app makes runs through here, so this is the one place
// that decides what a failed request looks like. It throws, and that is the
// point: it used to hand the error body back as if it were data, so the caller
// read on, closed the modal over what the user had typed, and toasted
// "Transaction added" for a row the server had refused. Throwing stops the
// caller at the failed line, and the listener below says what went wrong.
class ApiError extends Error {
    constructor(message, status, code) {
        super(message);
        this.name   = "ApiError";
        this.status = status;
        this.code   = code;   // the server's short machine code, when it sent one
    }
}

// What to say when the server refuses without prose of its own — these are the
// failures that happen before the route, so no route writes a message for them.
const API_STATUS_MESSAGES = {
    403: "That request was refused — reload the app and try again.",
    429: "Too many requests just now — wait a moment and try again.",
    500: "The app hit an error. Nothing was saved.",
};

async function apiError(res) {
    // A Flask error page is HTML, so reading the body has to be allowed to fail.
    let body = null;
    try { body = await res.json(); } catch (e) { /* not JSON — go on the status */ }
    const detail = body && typeof body.error === "string" ? body.error : null;
    return new ApiError(
        detail || API_STATUS_MESSAGES[res.status] || `The server said ${res.status}.`,
        res.status,
        detail,
    );
}

async function api(url, options = {}) {
    if (options.body && typeof options.body === "object" && !(options.body instanceof FormData)) {
        options.headers = { "Content-Type": "application/json", ...options.headers };
        options.body = JSON.stringify(options.body);
    }
    let res;
    try {
        res = await fetch(url, options);
    } catch (e) {
        // fetch rejects only when the request never reached the server at all.
        throw new ApiError("Could not reach the server.", 0, "unreachable");
    }
    if (!res.ok) throw await apiError(res);
    if (res.status === 204) return null;
    return res.json();
}

// api() throws instead of making all its call sites check, so this is where the
// failures land. Only ApiError is claimed here: a plain bug in a handler must
// still reach the console as a bug, not as a message about the server. A caller
// that wants to handle its own catches first and never gets here — see
// loadBankStatus(), which keeps its card hidden and stays quiet.
window.addEventListener("unhandledrejection", (ev) => {
    if (!(ev.reason instanceof ApiError)) return;
    console.error("Request failed:", ev.reason.status, ev.reason.message);
    ev.preventDefault();
    toast(ev.reason.message);
});

// ── Toast ───────────────────────────────────────────────────────────
function toast(message) {
    const container = document.getElementById("toast-container");
    const el = document.createElement("div");
    el.className = "toast";
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => el.remove(), 3000);
}

// ── Confirm dialog ──────────────────────────────────────────────────
// The app asked its "are you sure?" questions through the browser's own
// confirm(), which inside a pywebview window is a system alert box: another
// app's typeface, no way to mark the destructive answer as destructive, and
// paragraphs faked with "\n\n". This asks the same question in the app's own
// modal, and resolves true or false so a caller reads as it always did:
//     if (!await confirmDialog({ title: "Delete this?", danger: true })) return;
function confirmDialog({ title, body = "", confirmLabel = "Confirm", danger = false }) {
    return new Promise(resolve => {
        const overlay = document.createElement("div");
        overlay.className = "modal-overlay";
        const paragraphs = String(body).split(/\n{2,}/).map(t => t.trim()).filter(Boolean)
            .map(t => `<p class="confirm-text">${escapeHtml(t).replace(/\n/g, "<br>")}</p>`)
            .join("");
        overlay.innerHTML = `
            <div class="modal confirm-modal" role="alertdialog" aria-modal="true">
                <div class="modal-title">${escapeHtml(title)}</div>
                ${paragraphs}
                <div class="modal-actions">
                    <button class="btn btn-secondary" data-confirm="no">Cancel</button>
                    <button class="btn ${danger ? "btn-danger" : "btn-primary"}" data-confirm="yes">${escapeHtml(confirmLabel)}</button>
                </div>
            </div>`;

        const close = answer => {
            document.removeEventListener("keydown", onKey, true);
            overlay.remove();
            resolve(answer);
        };
        // Escape cancels, the way it did in the box this replaces. Captured, so
        // an input underneath the overlay cannot swallow the key first.
        const onKey = e => { if (e.key === "Escape") { e.preventDefault(); close(false); } };
        overlay.addEventListener("click", e => {
            if (e.target === overlay) return close(false);
            const btn = e.target.closest("[data-confirm]");
            if (btn) close(btn.dataset.confirm === "yes");
        });
        document.addEventListener("keydown", onKey, true);
        document.body.appendChild(overlay);
        overlay.querySelector('[data-confirm="yes"]').focus({ preventScroll: true });
    });
}

// ── Closing the modal a save just finished with ─────────────────────
// A modal built per open used to close itself with
// `document.querySelector(".modal-overlay").remove()`, which takes the FIRST
// overlay in the document — not the open one. `#invest-overlay` is declared in
// index.html and so sits ahead of everything appended to the body, and it is a
// `.modal-overlay` whether or not it is showing. So every one of those saves
// deleted the hidden investment-import overlay and left the modal the user was
// looking at on screen, with a toast saying the save had landed: the "it does
// not close, you have to click outside" bug. (Clicking outside then worked
// because the backdrop handler is bound to the element itself.) It also took
// the investment overlay out of the DOM for good, so Import investments did
// nothing until the app was reloaded.
//
// The last VISIBLE overlay is the one on top and the one a save means, the
// same rule closeTopModal() uses for Escape.
function closeTopOverlay() {
    const open = [...document.querySelectorAll(".modal-overlay")]
        .filter(o => getComputedStyle(o).display !== "none");
    const top = open[open.length - 1];
    if (!top) return;
    const closer = window[top.dataset.close];
    if (typeof closer === "function") closer();
    else top.remove();
}

// ── Escape closes the top modal ─────────────────────────────────────
// Every modal closes on a click outside it, and confirmDialog() has always
// taken Escape too. None of the others did, so a drilldown opened by clicking
// a bar could only be dismissed by aiming at the backdrop behind it — and in a
// pywebview window there is no browser chrome to fall back on.
//
// The last overlay in the DOM is the one on top, and the one Escape means. The
// modals built per open are removed; an overlay declared in index.html is
// reused rather than rebuilt, so it names its own closer in `data-close` —
// which is also how a surface that is not a `.modal-overlay` at all (the guide)
// joins in.
function closeTopModal() {
    const open = [...document.querySelectorAll(".modal-overlay, [data-close]")]
        .filter(o => getComputedStyle(o).display !== "none");
    const top = open[open.length - 1];
    if (!top) return false;
    const closer = window[top.dataset.close];
    if (typeof closer === "function") closer();
    else top.remove();
    return true;
}

document.addEventListener("keydown", e => {
    if (e.key !== "Escape" || e.defaultPrevented) return;
    // Whatever is above the modal gets the key first: confirmDialog() and the
    // import category picker mark it handled, and these two say so by class.
    if (document.body.classList.contains("fs-active")) return;
    if (document.body.classList.contains("nav-open")) return;
    if (closeTopModal()) e.preventDefault();
});

// ── Navigation ──────────────────────────────────────────────────────
// Scope to page tabs only — sidebar action buttons (theme toggle, Sync, Quit)
// are also .nav-item but have no data-page, so they must not hijack the
// active tab or blank the page.
document.querySelectorAll(".nav-item[data-page]").forEach(btn => {
    btn.addEventListener("click", () => {
        const leaving = document.querySelector(".nav-item[data-page].active")?.dataset.page;
        if (leaving === "planning" && btn.dataset.page !== "planning" && typeof flushPlanningSave === "function") {
            flushPlanningSave();
        }
        if (btn.dataset.page !== "settings") stopUpdatesPolling();
        document.querySelectorAll(".nav-item[data-page]").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        document.querySelectorAll(".page").forEach(p => p.classList.remove("active"));
        document.getElementById("page-" + btn.dataset.page).classList.add("active");

        switch (btn.dataset.page) {
            case "dashboard": loadDashboard(); break;
            case "transactions": loadTransactions(); break;
            case "trends": loadTrends(); break;
            case "subscriptions": loadRecurring(); break;
            case "reports": loadReport(); break;
            case "networth": loadNetWorth(); break;
            case "planning": loadPlanning(); break;
            case "portfolio": loadPortfolio(); break;
            case "import": loadBankStatus(); loadImportHistory(); break;
            case "receipts": loadReceipts(); break;
            // Categories and merchant rules live in Settings now.
            case "settings":
                loadUpdatesSettings();
                loadCategories();
                loadIphoneInboxSettings();
                loadReceiptOriginalsSettings();
                break;
        }

        // Tapping a nav tab closes the mobile drawer (no-op on desktop).
        closeMobileNav();
    });
});

// ── Mobile navigation drawer ─────────────────────────────────────────
// Toggling body.nav-open drives the off-canvas .sidebar + .nav-backdrop
// purely via CSS @media rules; on desktop the class has no visual effect.
function toggleMobileNav() {
    if (document.body.classList.contains("nav-open")) closeMobileNav();
    else openMobileNav();
}

function openMobileNav() {
    document.body.classList.add("nav-open");
    const burger = document.getElementById("mobile-hamburger");
    if (burger) burger.setAttribute("aria-expanded", "true");
}

function closeMobileNav() {
    document.body.classList.remove("nav-open");
    const burger = document.getElementById("mobile-hamburger");
    if (burger) burger.setAttribute("aria-expanded", "false");
}

// Escape closes the drawer when it's open.
document.addEventListener("keydown", e => {
    if (e.key === "Escape" && document.body.classList.contains("nav-open")) closeMobileNav();
});

// ── Privacy Mode ─────────────────────────────────────────────────────
// One keystroke (⇧⌘P) blurs every monetary amount for screen-sharing.
// Persisted like the theme, and applied in <head> before first paint so a
// reload never flashes unblurred figures. CSS does the hiding; charts that
// paint euros onto a canvas re-render when this flips.
const PRIVACY_KEY = "privacyMode";

function isPrivacyOn() {
    return document.documentElement.getAttribute("data-privacy") === "true";
}

// Axis ticks and any string that must not reveal a figure while privacy is on.
function privacyMoney(amount) {
    return isPrivacyOn() ? "····" : fmt(amount);
}

function syncPrivacyControls() {
    const on = isPrivacyOn();
    const btn = document.getElementById("privacy-quick-toggle");
    const label = document.getElementById("privacy-quick-label");
    const iconOff = document.getElementById("privacy-icon-off");
    const iconOn = document.getElementById("privacy-icon-on");
    const kbd = btn && btn.querySelector(".privacy-kbd");
    const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
    if (btn) {
        btn.classList.toggle("privacy-active", on);
        btn.setAttribute("aria-pressed", on ? "true" : "false");
        btn.setAttribute("data-tip", on ? "Show monetary amounts" : "Hide monetary amounts");
        btn.setAttribute("data-tip-kbd", isMac ? "⇧⌘P" : "Ctrl+Shift+P");
    }
    if (kbd) kbd.textContent = isMac ? "⇧⌘P" : "Ctrl+⇧P";
    if (label) label.textContent = on ? "Privacy on" : "Privacy mode";
    if (iconOff && iconOn) {
        iconOff.style.display = on ? "none" : "";
        iconOn.style.display = on ? "" : "none";
    }
}

function setPrivacy(on) {
    const next = !!on;
    if (next) document.documentElement.setAttribute("data-privacy", "true");
    else document.documentElement.removeAttribute("data-privacy");
    localStorage.setItem(PRIVACY_KEY, next ? "1" : "0");
    syncPrivacyControls();
    // Canvas-drawn euro labels only update when the chart is rebuilt.
    rerenderActivePage();
}

function togglePrivacy() {
    setPrivacy(!isPrivacyOn());
}

function initPrivacy() {
    // Head script already set the attribute when stored; sync the control.
    if (localStorage.getItem(PRIVACY_KEY) === "1") {
        document.documentElement.setAttribute("data-privacy", "true");
    }
    syncPrivacyControls();
}

// ── Theme (light / dark / auto) ──────────────────────────────────────
const THEME_KEY = "theme";
const darkMql = window.matchMedia("(prefers-color-scheme: dark)");

// Resolve a stored preference ("light" | "dark" | "auto") to an actual theme.
function resolvedTheme(pref) {
    pref = pref || localStorage.getItem(THEME_KEY) || "light";
    return (pref === "dark" || (pref === "auto" && darkMql.matches)) ? "dark" : "light";
}

// Tell the desktop window which theme it is wearing, so macOS draws its title
// bar to match. Left alone, that strip is drawn in the *system's* appearance:
// a Mac in Dark Mode put a black bar directly above a white sidebar, which is
// the whole reason the window read as a page in a frame rather than an app.
//
// It goes over HTTP rather than through pywebview's `js_api` because the
// server runs inside the desktop process — the route reaches the real window —
// and because `js_api` injected `window.pywebview` with no methods on it under
// pywebview 6. Only sent inside the window: `.desktop-shell` is on <html>
// there and nowhere else, so a browser tab never makes the call.
// The window's own buttons, in a frameless window that has none of its own.
// Nothing is confirmed here: these are the three things every Mac window does,
// and a dialog in front of a close button would be its own bug. Quitting from
// the sidebar still asks, because that ends the app rather than the window.
async function windowAction(action) {
    if (action === "close") await flushPendingSaves();
    fetch("/api/window/" + action, { method: "POST" })
        .catch(() => toast("The window did not respond."));
}

// Closing the window or quitting ends the page without an unload, so a save
// still waiting out its debounce (Planning waits 250ms after the last key)
// would be lost. Both send it first and wait for the server to have it.
async function flushPendingSaves() {
    if (typeof flushPlanningSave !== "function") return;
    flushPlanningSave();
    try { await planningSaveChain; } catch (e) { /* the save reports its own error */ }
}

// macOS greys the buttons out when the window is not the active one.
window.addEventListener("focus", () =>
    document.documentElement.classList.remove("window-blurred"));
window.addEventListener("blur", () =>
    document.documentElement.classList.add("window-blurred"));

let lastWindowTheme = null;
function tellTheWindowTheTheme(theme) {
    if (!document.documentElement.classList.contains("desktop-shell")) return;
    if (theme === lastWindowTheme) return;
    lastWindowTheme = theme;
    fetch("/api/window/appearance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ theme }),
    }).catch(() => { lastWindowTheme = null; });   // decoration; retry next time
}

function applyThemeAttr(pref) {
    const theme = resolvedTheme(pref);
    document.documentElement.setAttribute("data-theme", theme);
    tellTheWindowTheTheme(theme);
}

// Reflect the current preference in both the Settings segmented control
// and the sidebar quick-toggle (which shows the action it will perform).
function syncThemeControls(pref) {
    pref = pref || localStorage.getItem(THEME_KEY) || "light";
    document.querySelectorAll(".theme-seg-btn").forEach(b => {
        b.classList.toggle("active", b.dataset.themeChoice === pref);
    });
    const isDark = resolvedTheme(pref) === "dark";
    const sun = document.getElementById("theme-icon-sun");
    const moon = document.getElementById("theme-icon-moon");
    const label = document.getElementById("theme-quick-label");
    if (sun && moon && label) {
        sun.style.display  = isDark ? "" : "none";
        moon.style.display = isDark ? "none" : "";
        label.textContent  = isDark ? "Light mode" : "Dark mode";
    }
}

function setTheme(pref) {
    localStorage.setItem(THEME_KEY, pref);
    applyThemeAttr(pref);
    syncThemeControls(pref);
    refreshChartsForTheme();
}

// Sidebar quick toggle: flip between explicit light and dark.
function toggleTheme() {
    setTheme(resolvedTheme() === "dark" ? "light" : "dark");
}

// While "auto", track OS appearance changes live.
darkMql.addEventListener("change", () => {
    if ((localStorage.getItem(THEME_KEY) || "light") === "auto") {
        applyThemeAttr("auto");
        syncThemeControls("auto");
        refreshChartsForTheme();
    }
});

function initTheme() {
    const pref = localStorage.getItem(THEME_KEY) || "light";
    applyThemeAttr(pref);   // head script already set this; harmless re-apply
    syncThemeControls(pref);
}

// The bridge is injected after the page has loaded, so the call inside
// initTheme can be a fraction too early. This is the one that always lands.
// ── Chart theming ────────────────────────────────────────────────────
function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

// Convert a hex CSS variable (#rgb / #rrggbb) into an rgba() string.
// Consumed tokens are expected to be hex; the guards below just keep us
// safe (no NaN output) if one is ever pointed at a non-hex value.
function rgbaVar(name, alpha) {
    const raw = cssVar(name);
    // Already an rgb()/rgba() value: re-emit with the requested alpha.
    if (raw.startsWith("rgb")) {
        const nums = raw.match(/[\d.]+/g);
        if (nums && nums.length >= 3) {
            return `rgba(${nums[0]}, ${nums[1]}, ${nums[2]}, ${alpha})`;
        }
        return raw;
    }
    let h = raw.replace("#", "");
    if (h.length === 3) h = h.split("").map(c => c + c).join("");
    const r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
    // Hex parse failed (non-hex token): fall back to the raw value.
    if (Number.isNaN(r) || Number.isNaN(g) || Number.isNaN(b)) return raw;
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

// Live, theme-aware palette read from the CSS variables.
function chartTheme() {
    return {
        text:          cssVar("--text-secondary"),
        tick:          cssVar("--text-tertiary"),
        grid:          cssVar("--chart-grid"),
        gridZero:      cssVar("--chart-grid-zero"),
        accent:        cssVar("--accent"),
        green:         cssVar("--green"),
        red:           cssVar("--red"),
        purple:        cssVar("--purple"),
        orange:        cssVar("--orange"),
        surface:       cssVar("--bg"),
    };
}

function applyChartDefaults() {
    if (typeof Chart === "undefined") return;
    const t = chartTheme();
    Chart.defaults.color = t.text;
    Chart.defaults.borderColor = t.grid;
    Chart.defaults.font.family = "-apple-system, BlinkMacSystemFont, sans-serif";
    // Every chart shows its tooltip as the HTML card below, not on the canvas.
    // Chart.js merges these defaults into each chart's own tooltip options, so
    // per-chart `callbacks` still decide the content.
    Chart.defaults.plugins.tooltip.enabled = false;
    Chart.defaults.plugins.tooltip.external = chartCardTooltip;
    // The card shows only on a bar or point (intersect: true). Points are often
    // radius 0, so give them a small forgiving target to hover.
    Chart.defaults.elements.point.hitRadius = 8;
    // Chart's own label prints raw en-US numbers; money charts want euros.
    // A chart whose values are not euros must supply its own label callback.
    Chart.defaults.plugins.tooltip.callbacks.label = c => {
        const v = c.parsed && typeof c.parsed === "object" ? (c.parsed.y ?? c.parsed.x) : c.parsed;
        if (v === null || v === undefined || Number.isNaN(v)) return "";
        const name = c.dataset.label || "";
        return name ? `${name}: ${fmt(v)}` : fmt(v);
    };
}

// ── Shared hover popups ──────────────────────────────────────────────
// The app tooltip, the chart card and the category hover card share one
// warm-up: the first popup waits a moment, and once one is open the next
// shows at once. 400ms after the last one closes, the wait comes back.
const HOVER_COOL_MS = 400;
const HOVER_CARD_DELAY = 600;
const _hover = { warm: false, scope: null, coolTimer: 0 };

// Warmth belongs to one widget: moving between items of the same widget is
// instant, entering another widget waits the full delay again.
function hoverWarm(scope) { return _hover.warm && scope === _hover.scope; }

function hoverShown(scope) {
    clearTimeout(_hover.coolTimer);
    _hover.warm = true;
    _hover.scope = scope;
}

function hoverHidden() {
    clearTimeout(_hover.coolTimer);
    _hover.coolTimer = setTimeout(() => { _hover.warm = false; }, HOVER_COOL_MS);
}

// The same appear, glide and fade for all three (timings are CSS variables).
// `side` is where the popup sits against its trigger; it rises out of that edge.
const POP_OUT_MS = 110;
const _popSides = {
    above: [0, 4, "50% 100%"], below: [0, -4, "50% 0"],
    left: [4, 0, "100% 50%"], right: [-4, 0, "0 50%"],
};

function popShow(el, left, top, side, originX) {
    // Still open, or still fading out: glide to the new spot, no re-fade.
    const live = el.classList.contains("on") || el._popLeaving;
    clearTimeout(el._popTimer);
    el._popLeaving = false;
    const [dx, dy, origin] = _popSides[side] || _popSides.above;
    el._popVec = [dx, dy];
    if (live) el.classList.add("glide");
    else el.classList.add("snap");
    el.style.setProperty("--pop-x", Math.round(left) + "px");
    el.style.setProperty("--pop-y", Math.round(top) + "px");
    el.style.setProperty("--pop-dx", dx + "px");
    el.style.setProperty("--pop-dy", dy + "px");
    const ox = Number.isFinite(originX) ? Math.round(originX) + "px" : null;
    el.style.setProperty("--pop-origin", ox ? `${ox} ${origin.split(" ")[1]}` : origin);
    if (!live) {
        // Place it with no transition so it never slides in from its old spot.
        void el.offsetWidth;
        el.classList.remove("snap", "glide");
    }
    el.classList.add("on");
}

// Returns true when a fade started or is running; `done` runs once it ends.
// A popShow in between clears the timer, so a quick re-show wins.
function popHide(el, done) {
    if (el._popLeaving) return true;
    if (!el.classList.contains("on")) return false;
    const [dx, dy] = el._popVec || [0, 0];
    el.style.setProperty("--pop-dx", dx / 2 + "px");
    el.style.setProperty("--pop-dy", dy / 2 + "px");
    el.classList.remove("on", "glide");
    el._popLeaving = true;
    el._popTimer = setTimeout(() => {
        el._popLeaving = false;
        if (done) done();
    }, POP_OUT_MS + 30);
    return true;
}

// ── Chart tooltip card ───────────────────────────────────────────────
// Chart.js hands its tooltip to this function instead of drawing it, so every
// chart gets the same white card as the category bar hover card.
const _chartTip = { el: null, shown: false, timer: 0, ctx: null };

function _chartTipEl() {
    if (_chartTip.el) return _chartTip.el;
    const el = document.createElement("div");
    el.className = "chart-card-tip";
    el.setAttribute("role", "tooltip");
    el.setAttribute("aria-hidden", "true");
    document.body.appendChild(el);
    _chartTip.el = el;
    // A card left behind by a scroll or a lost window would point at nothing.
    window.addEventListener("scroll", _chartTipHide, true);
    window.addEventListener("blur", _chartTipHide);
    return el;
}

function _chartTipHide() {
    clearTimeout(_chartTip.timer);
    _chartTip.timer = 0;
    _chartTip.ctx = null;
    if (!_chartTip.el) return;
    _chartTip.el.setAttribute("aria-hidden", "true");
    if (_chartTip.shown) hoverHidden();
    popHide(_chartTip.el);
    _chartTip.shown = false;
}

// "Income: 5 604,63 €" -> label + value, split on the LAST ": ".
function _chartTipRow(text, color, withDot) {
    const row = document.createElement("div");
    row.className = "chart-tip-row";
    if (withDot !== null) {
        const dot = document.createElement("span");
        dot.className = "chart-tip-dot";
        if (withDot) { if (color) dot.style.background = color; }
        else dot.style.visibility = "hidden";
        row.appendChild(dot);
    }
    const i = text.lastIndexOf(": ");
    const label = document.createElement("span");
    label.className = "chart-tip-label";
    label.textContent = i < 0 ? text.trim() : text.slice(0, i).trim();
    row.appendChild(label);
    if (i >= 0) {
        const value = document.createElement("span");
        value.className = "chart-tip-value";
        value.textContent = text.slice(i + 2).trim();
        row.appendChild(value);
    }
    return row;
}

function _chartTipLines(arr) {
    return (arr || []).flatMap(t => String(t).split("\n")).map(t => t.trim()).filter(Boolean);
}

// Chart.js calls this on every pointer move. A cold card waits, and fills in
// whatever point the pointer is on when the wait ends.
function chartCardTooltip(context) {
    const { tooltip } = context;
    if (!tooltip || tooltip.opacity === 0) { _chartTipHide(); return; }
    if (_chartTip.shown && _chartTip.ctx && _chartTip.ctx.chart.canvas !== context.chart.canvas) _chartTipHide();
    _chartTip.ctx = context;
    if (_chartTip.shown || hoverWarm(context.chart.canvas)) {
        clearTimeout(_chartTip.timer);
        _chartTip.timer = 0;
        _chartTipRender(context);
        return;
    }
    if (_chartTip.timer) return;
    _chartTip.timer = setTimeout(() => {
        _chartTip.timer = 0;
        const c = _chartTip.ctx;
        if (c && c.tooltip && c.tooltip.opacity !== 0 && c.chart.canvas.isConnected) _chartTipRender(c);
    }, HOVER_CARD_DELAY);
}

function _chartTipRender(context) {
    const { chart, tooltip } = context;
    const el = _chartTipEl();

    el.textContent = "";
    const titles = _chartTipLines(tooltip.title);
    if (titles.length) {
        const title = document.createElement("div");
        title.className = "chart-tip-title";
        title.textContent = titles.join(" · ");
        el.appendChild(title);
    }

    const rows = document.createElement("div");
    rows.className = "chart-tip-rows";
    _chartTipLines(tooltip.beforeBody).forEach(t => rows.appendChild(_chartTipRow(t, null, false)));
    // Area fills on line charts are faint or gradients, so the dot takes the
    // line colour there and the fill colour everywhere else.
    const isLine = chart.config.type === "line";
    (tooltip.body || []).forEach((b, i) => {
        const lc = tooltip.labelColors?.[i] || {};
        const pick = (a, z) => (typeof a === "string" ? a : (typeof z === "string" ? z : null));
        const color = isLine ? pick(lc.borderColor, lc.backgroundColor) : pick(lc.backgroundColor, lc.borderColor);
        _chartTipLines(b.before).forEach(t => rows.appendChild(_chartTipRow(t, null, false)));
        (b.lines || []).forEach((line, j) => {
            const t = String(line).trim();
            if (t) rows.appendChild(_chartTipRow(t, color, j === 0));
        });
        _chartTipLines(b.after).forEach(t => {
            const note = document.createElement("div");
            note.className = "chart-tip-note";
            note.textContent = t;
            rows.appendChild(note);
        });
    });
    _chartTipLines(tooltip.afterBody).forEach(t => rows.appendChild(_chartTipRow(t, null, false)));
    if (rows.childNodes.length) el.appendChild(rows);

    const footer = _chartTipLines(tooltip.footer);
    if (footer.length) {
        const foot = document.createElement("div");
        foot.className = "chart-tip-foot";
        footer.forEach(t => foot.appendChild(_chartTipRow(t, null, null)));
        el.appendChild(foot);
    }
    if (!el.childNodes.length) { _chartTipHide(); return; }

    el.setAttribute("aria-hidden", "false");
    const box = chart.canvas.getBoundingClientRect();
    const cx = box.left + tooltip.caretX, cy = box.top + tooltip.caretY;
    const w = el.offsetWidth, h = el.offsetHeight, vw = window.innerWidth, vh = window.innerHeight;
    let left = cx + 14, side = "right";
    if (left + w > vw - 8) { left = cx - 14 - w; side = "left"; }
    left = Math.max(8, Math.min(left, vw - w - 8));
    const top = Math.max(8, Math.min(cy - h / 2, vh - h - 8));
    popShow(el, left, top, side);
    hoverShown(chart.canvas);
    _chartTip.shown = true;
}

// Re-run the active page's loader so its charts/bars re-render with the
// current theme + category palette.
function rerenderActivePage() {
    const active = document.querySelector(".nav-item[data-page].active")?.dataset.page;
    switch (active) {
        case "dashboard":     loadDashboard();    break;
        case "transactions":  loadTransactions(); break;
        case "settings":      loadCategories();   break;
        case "trends":        loadTrends();       break;
        case "subscriptions": loadRecurring();    break;
        case "reports":       loadReport();       break;
        case "networth":      loadNetWorth();     break;
        case "planning":      loadPlanning();     break;
        case "portfolio":     loadPortfolio();    break;
    }
}

// Re-render the charts on the active page so they pick up the new theme.
function refreshChartsForTheme() {
    syncChartPalette();
    if (document.getElementById("palette-options")) renderPaletteOptions();
    if (typeof Chart === "undefined") return;
    applyChartDefaults();
    rerenderActivePage();
}

// ── Category color palette (user-selectable in Settings) ─────────────
const CATEGORY_PALETTES = {
    // colorsDark is the same hue family, desaturated and lifted so the lines
    // stay distinct on a near-black card. Light mode keeps `colors`.
    vibrant: { name: "Vibrant", desc: "Lively & most distinct",
        colors: ["#10b981","#06b6d4","#3b82f6","#6366f1","#8b5cf6","#ec4899","#f43f5e","#f59e0b","#84cc16","#14b8a6","#a855f7","#ef4444"],
        colorsDark: ["#7eae96","#7aafbe","#7f9ec4","#9496c4","#9c92cc","#c48aa6","#c48490","#c4a36e","#a3b56e","#6aa8b4","#c4a0cc","#c47c7c"] },
    cool: { name: "Cool analogous", desc: "Green → blue → violet, no warm",
        colors: ["#00a06b","#0d9488","#0891b2","#0284c7","#2563eb","#4f46e5","#6d28d9","#7c3aed","#9333ea","#0e7490","#1d4ed8","#5b21b6"],
        colorsDark: ["#7eae96","#6eaea4","#7aa8b8","#7a9cc0","#8a96c4","#9490c0","#a494c0","#b09cc8","#c0a8cc","#6e98a8","#8098c4","#9a90b8"] },
    green: { name: "Green / teal", desc: "Greens & teals only — most on-brand",
        colors: ["#0b6e4f","#00a06b","#0d9488","#11998e","#16a34a","#15803d","#0e7c66","#2a9d8f","#1a936f","#2d6a4f","#40916c","#1e7a5e"],
        colorsDark: ["#8fbfa4","#7eae96","#6eaea0","#7eb8a8","#a8c48a","#86b892","#6ea888","#8eb8a0","#b4c8a0","#7a9e86","#9ab892","#6e9880"] },
    muted: { name: "Muted jewel", desc: "Desaturated & sophisticated",
        colors: ["#3f8f7b","#4a7fa5","#6b6b9e","#8a6a9e","#a86a78","#b08968","#9e8a5e","#5e8a6b","#6a8caf","#7d7d92","#a47b8e","#8f9e6a"],
        colorsDark: ["#6eae9c","#7a9eb8","#9494b8","#b094b8","#c498a4","#c4a888","#c4b48a","#7eae8e","#8aabc4","#a0a0b0","#c4a0ae","#a8b88a"] },
    slate: { name: "Accent + slate", desc: "Green accent over cool grays — quiet",
        colors: ["#00a06b","#5b8a72","#0d9488","#4a6b8a","#64748b","#475569","#7c8da3","#33586a","#8a9ba8","#3d5a5a","#5f7d6e","#6b7f8c"],
        colorsDark: ["#6cc59a","#7eae96","#6eaea0","#7a90aa","#8a98a8","#7a8898","#9aa8b4","#6e8a98","#a8b4bc","#6e8888","#8aa898","#8a98a4"] },
};
const PALETTE_KEY = "categoryPalette";
const DEFAULT_PALETTE = "vibrant";

function activePaletteKey() {
    const k = localStorage.getItem(PALETTE_KEY);
    return CATEGORY_PALETTES[k] ? k : DEFAULT_PALETTE;
}

// The swatches and the charts use the same list. Dark mode reads colorsDark
// so a palette chosen in light mode does not turn neon on a black card.
function paletteColors(key) {
    const p = CATEGORY_PALETTES[key || activePaletteKey()];
    if (document.documentElement.getAttribute("data-theme") === "dark" && p.colorsDark) {
        return p.colorsDark;
    }
    return p.colors;
}

function syncChartPalette() {
    CHART_COLORS = paletteColors();
}

// Mutable so existing CHART_COLORS[...] reads pick up the chosen palette.
let CHART_COLORS = paletteColors();

function setCategoryPalette(key) {
    if (!CATEGORY_PALETTES[key]) return;
    localStorage.setItem(PALETTE_KEY, key);
    CHART_COLORS = paletteColors(key);
    syncPaletteControls(key);
    applyChartDefaults();
    rerenderActivePage();
}

// Category icons are Lucide, from the generated CATEGORY_ICONS (category-icons.js).
// The markup comes only from that file; a category name is a lookup key and is
// never put into the returned SVG. The name rules below must match
// services/category_icons.py, so an icon on screen is the one the
// suggest-icon endpoint would have named.
const CATEGORY_DEFAULT_ICONS = {
    "car charging": "plug-zap", "car maintenance": "wrench",
    "car parking": "square-parking", "car payment": "car",
    clothing: "shirt", "condo fees": "building-2", debt: "hand-coins",
    dog: "dog", electronics: "laptop", entertainment: "clapperboard",
    exercise: "dumbbell", gas: "fuel", gifts: "gift",
    "going out": "wine", groceries: "shopping-cart",
    "home maintenance": "hammer", insurance: "shield-check",
    investments: "trending-up", lunch: "sandwich", medical: "pill",
    other: "circle-ellipsis", "public transportation": "tram-front",
    rent: "house", restaurant: "utensils-crossed",
    telecom: "smartphone", travel: "plane", utilities: "zap",
    work: "briefcase", job: "banknote", "side project": "lightbulb",
    kela: "landmark", "expense reimbursement": "receipt"
};
const CATEGORY_ICON_FALLBACK = "circle-ellipsis";

function normaliseCategoryName(text) {
    return String(text || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "")
        .toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
}

let _categoryIconWords = null;
function _categoryIconIndex() {
    if (!_categoryIconWords) {
        _categoryIconWords = Object.keys(CATEGORY_ICONS).map(name => [
            name,
            new Set(normaliseCategoryName(CATEGORY_ICONS[name].keywords.join(" ") + " " + name)
                .split(" ").filter(Boolean))
        ]);
    }
    return _categoryIconWords;
}

function _iconWordHit(word, keyword) {
    if (word === keyword) return 2;
    if (word.length >= 4 && keyword.length >= 4
        && (word.startsWith(keyword) || keyword.startsWith(word))) return 1;
    return 0;
}

// The icon a name points to without asking anyone, or null.
function keywordCategoryIcon(name) {
    const norm = normaliseCategoryName(name);
    if (Object.prototype.hasOwnProperty.call(CATEGORY_DEFAULT_ICONS, norm)) {
        return CATEGORY_DEFAULT_ICONS[norm];
    }
    const words = norm.split(" ").filter(Boolean);
    let best = null, bestScore = 0;
    for (const [icon, keywords] of _categoryIconIndex()) {
        let score = 0;
        words.forEach((w, i) => {
            let top = 0;
            for (const k of keywords) top = Math.max(top, _iconWordHit(w, k));
            if (top && i === words.length - 1) top += 0.5;
            score += top;
        });
        if (score > bestScore) { best = icon; bestScore = score; }
    }
    return best;
}

// The icon name for a category: its stored one, else the name's own.
function categoryIconName(category) {
    const obj = category && typeof category === "object" ? category : null;
    const rawName = typeof category === "string"
        ? category
        : obj && (obj.name ?? obj.category_name ?? obj.label);
    let icon = obj ? obj.icon : null;
    // Callers often pass only {id, name}; the stored icon lives on the list.
    if (obj && icon === undefined && obj.id && typeof catById === "function") {
        icon = catById(obj.id)?.icon;
    }
    if (icon && Object.prototype.hasOwnProperty.call(CATEGORY_ICONS, icon)) return icon;
    return keywordCategoryIcon(rawName) || CATEGORY_ICON_FALLBACK;
}

// Draw a named icon in the given colour (a hex or a CSS variable).
function categoryIconSvg(iconName, color) {
    const svg = Object.prototype.hasOwnProperty.call(CATEGORY_ICONS, iconName)
        ? CATEGORY_ICONS[iconName].svg : CATEGORY_ICONS[CATEGORY_ICON_FALLBACK].svg;
    return `<svg class="category-icon" style="color:${color}" viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">${svg}</svg>`;
}

function categoryIcon(category) {
    const id = category && typeof category === "object" ? category.id : null;
    const savedColor = id && typeof catDotColor === "function" ? catDotColor(id) : "";
    const color = /^#[0-9a-f]{3,8}$/i.test(savedColor || "") ? savedColor : "var(--accent)";
    return categoryIconSvg(categoryIconName(category), color);
}

// Build the palette picker rows in Settings (swatches come from the data).
function renderPaletteOptions() {
    const host = document.getElementById("palette-options");
    if (!host) return;
    host.innerHTML = Object.entries(CATEGORY_PALETTES).map(([key, p]) => `
        <button type="button" class="palette-opt" data-palette="${key}" onclick="setCategoryPalette('${key}')">
            <span class="palette-swatches">${paletteColors(key).slice(0, 9).map(c => `<span style="background:${c}"></span>`).join("")}</span>
            <span class="palette-meta"><span class="palette-name">${p.name}</span><span class="palette-desc">${p.desc}</span></span>
            <span class="palette-check">✓</span>
        </button>`).join("");
    syncPaletteControls(activePaletteKey());
}

function syncPaletteControls(key) {
    document.querySelectorAll(".palette-opt").forEach(el => {
        el.classList.toggle("active", el.dataset.palette === key);
    });
}

// ── Format Helpers ──────────────────────────────────────────────────
function fmt(amount) {
    return new Intl.NumberFormat("fi-FI", { style: "currency", currency: "EUR", maximumFractionDigits: 0 }).format(amount);
}

// Only a single transaction's own amount shows cents; every total, summary and chart uses fmt().
function fmt2(amount) {
    return new Intl.NumberFormat("fi-FI", { style: "currency", currency: "EUR", minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(amount);
}

function fmtDate(dateStr) {
    const d = new Date(dateStr + "T00:00:00");
    return d.toLocaleDateString("fi-FI", { day: "numeric", month: "short", year: "numeric" });
}

function monthLabel(ym) {
    const [y, m] = ym.split("-");
    const d = new Date(parseInt(y), parseInt(m) - 1);
    return d.toLocaleDateString("en-US", { month: "short", year: "2-digit" });
}

function monthLabelFull(ym) {
    const [y, m] = ym.split("-");
    const d = new Date(parseInt(y), parseInt(m) - 1);
    return d.toLocaleDateString("en-US", { month: "long", year: "numeric" });
}

function escapeHtml(s) {
    return String(s == null ? "" : s)
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

// ── Card fullscreen ─────────────────────────────────────────────────
const FS_ICON_OPEN = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg>';
const FS_ICON_CLOSE = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9 4H4v5M15 4h5v5M9 20H4v-5M15 20h5v-5"/></svg>';

function _isVisualCard(card) {
    if (card.classList.contains("no-fs")) return false;
    return !!(
        card.querySelector("canvas") ||
        card.querySelector(".heatmap-grid") ||
        card.querySelector("#category-bars") ||
        card.querySelector("#income-bars") ||
        card.querySelector("#report-category-bars") ||
        card.querySelector("#report-income-bars")
    );
}

function _findCardHeader(card) {
    const flex = card.querySelector(":scope > .flex.items-center");
    if (flex) return flex;
    const title = card.querySelector(":scope > .card-title");
    if (!title) return null;
    // Wrap loose .card-title in a flex header so we can drop the button next to it
    const wrap = document.createElement("div");
    wrap.className = "flex items-center";
    wrap.style.cssText = "justify-content:space-between;margin-bottom:14px";
    title.parentNode.insertBefore(wrap, title);
    title.style.margin = "0";
    wrap.appendChild(title);
    return wrap;
}

function injectFullscreenButtons(root = document) {
    root.querySelectorAll(".card").forEach(card => {
        if (card.dataset.fsInjected) return;
        if (!_isVisualCard(card)) return;
        const header = _findCardHeader(card);
        if (!header) return;
        const btn = document.createElement("button");
        btn.className = "card-fs-btn";
        btn.dataset.tip = "Fullscreen";
        btn.dataset.tipDelay = "fast";
        btn.setAttribute("aria-label", "Fullscreen");
        btn.innerHTML = FS_ICON_OPEN;
        btn.addEventListener("click", e => { e.stopPropagation(); toggleCardFullscreen(card); });
        header.appendChild(btn);
        card.dataset.fsInjected = "1";
    });
}

let _fsBackdrop = null;
let _fsKeyHandler = null;

function toggleCardFullscreen(card) {
    if (card.classList.contains("is-fullscreen")) {
        exitFullscreen(card);
    } else {
        enterFullscreen(card);
    }
}

function enterFullscreen(card) {
    document.querySelectorAll(".card.is-fullscreen").forEach(c => exitFullscreen(c));
    card.classList.add("is-fullscreen");
    document.body.classList.add("fs-active");
    _fsBackdrop = document.createElement("div");
    _fsBackdrop.className = "fs-backdrop";
    _fsBackdrop.addEventListener("click", () => exitFullscreen(card));
    document.body.appendChild(_fsBackdrop);
    const btn = card.querySelector(":scope .card-fs-btn");
    if (btn) { btn.innerHTML = FS_ICON_CLOSE; btn.dataset.tip = "Exit fullscreen"; btn.setAttribute("aria-label", "Exit fullscreen"); }
    _fsKeyHandler = e => { if (e.key === "Escape") exitFullscreen(card); };
    document.addEventListener("keydown", _fsKeyHandler);
    // Resize all chart.js charts so they fit the new container
    requestAnimationFrame(() => {
        Object.values(charts).forEach(c => c && c.resize && c.resize());
    });
}

function exitFullscreen(card) {
    card.classList.remove("is-fullscreen");
    document.body.classList.remove("fs-active");
    if (_fsBackdrop) { _fsBackdrop.remove(); _fsBackdrop = null; }
    if (_fsKeyHandler) { document.removeEventListener("keydown", _fsKeyHandler); _fsKeyHandler = null; }
    const btn = card.querySelector(":scope .card-fs-btn");
    if (btn) { btn.innerHTML = FS_ICON_OPEN; btn.dataset.tip = "Fullscreen"; btn.setAttribute("aria-label", "Fullscreen"); }
    requestAnimationFrame(() => {
        Object.values(charts).forEach(c => c && c.resize && c.resize());
    });
}


// ── App tooltip ──────────────────────────────────────────────────────
// One floating box replaces the browser's own `title` bubble, which is slow,
// unstyled and ignores the theme. Any element with `data-tip` (or a legacy
// `title`) gets it, so the ~70 existing title="" attributes need no edit.
//   data-tip-delay="fast" | <ms>   300ms / custom; default 700ms
//   data-tip-kbd="⌘K"              shortcut chip after the text
const _tip = {
    el: null, textEl: null, trigger: null, pending: null,
    showTimer: 0, watch: 0,
    describedBefore: null,
};

function _tipEl() {
    if (_tip.el) return _tip.el;
    const el = document.createElement("div");
    el.className = "app-tip";
    el.id = "app-tip";
    el.setAttribute("role", "tooltip");
    el.innerHTML = `<span class="app-tip-text"></span>`;
    document.body.appendChild(el);
    _tip.el = el;
    _tip.textEl = el.firstChild;
    return el;
}

// The browser draws its own box for any title that is still there, so the text
// moves to data-tip the first time the element is hovered or focused.
function _tipNormalize(t) {
    if (!t.hasAttribute("title")) return;
    const text = t.getAttribute("title").trim();
    t.removeAttribute("title");
    if (!text) return;
    t.dataset.tip = text;
    const field = /^(INPUT|SELECT|TEXTAREA)$/.test(t.tagName);
    if (!field && !t.hasAttribute("aria-label") && !t.hasAttribute("aria-labelledby")
        && !t.textContent.trim()) {
        t.setAttribute("aria-label", text);
    }
}

function _tipTarget(node) {
    return node instanceof Element ? node.closest("[data-tip], [title]") : null;
}

const _TIP_SCOPES = "[data-tip-group], .card, .sidebar, .chat-panel, .modal, .tx-rail, .page-header";
function _tipScope(t) { return t.closest(_TIP_SCOPES) || document.body; }

function _tipDelay(t) {
    const d = t.dataset.tipDelay;
    if (d === "fast") return 300;
    const n = parseInt(d, 10);
    return Number.isFinite(n) && n >= 0 ? n : 700;
}

function _tipEnter(t) {
    _tipNormalize(t);
    if (t === _tip.pending || t === _tip.trigger) return;
    clearTimeout(_tip.showTimer);
    _tip.pending = null;
    // The hover card on the dashboard bars is its own tooltip; two would stack.
    if (!t.dataset.tip || t.closest(".breakdown-hover-card, [data-breakdown-row], .wc")) return;
    _tip.pending = t;
    if (hoverWarm(_tipScope(t))) _tipShow(t);
    else _tip.showTimer = setTimeout(() => _tipShow(t), _tipDelay(t));
}

function _tipLeave(t) {
    if (_tip.pending === t) { clearTimeout(_tip.showTimer); _tip.pending = null; }
    if (_tip.trigger === t) _tipHide();
}

function _tipShow(t) {
    if (!t.isConnected || t.disabled) { _tip.pending = null; return; }
    if (_tip.trigger) _tipRestoreDescribed();
    const el = _tipEl();
    _tip.pending = null;
    _tip.trigger = t;
    _tip.textEl.textContent = t.dataset.tip;
    el.querySelector(".app-tip-kbd")?.remove();
    if (t.dataset.tipKbd) {
        const k = document.createElement("kbd");
        k.className = "app-tip-kbd";
        k.textContent = t.dataset.tipKbd;
        el.appendChild(k);
    }
    const r = t.getBoundingClientRect();
    const w = el.offsetWidth, h = el.offsetHeight;
    const left = Math.max(8, Math.min(r.left + r.width / 2 - w / 2, window.innerWidth - w - 8));
    let top = r.top - h - 6, above = true;
    if (top < 8) { top = r.bottom + 6; above = false; }
    popShow(el, left, top, above ? "above" : "below");

    _tip.describedBefore = t.getAttribute("aria-describedby");
    const ids = (_tip.describedBefore || "").split(/\s+/).filter(Boolean);
    if (!ids.includes("app-tip")) ids.push("app-tip");
    t.setAttribute("aria-describedby", ids.join(" "));
    hoverShown(_tipScope(t));
    // A removed or newly disabled trigger sends no pointerout, so look for it.
    clearInterval(_tip.watch);
    _tip.watch = setInterval(() => {
        if (!t.isConnected || t.disabled) _tipHide();
    }, 200);
}

function _tipRestoreDescribed() {
    const t = _tip.trigger;
    if (!t) return;
    if (_tip.describedBefore) t.setAttribute("aria-describedby", _tip.describedBefore);
    else t.removeAttribute("aria-describedby");
    _tip.describedBefore = null;
}

function _tipHide() {
    clearTimeout(_tip.showTimer);
    clearInterval(_tip.watch);
    _tip.pending = null;
    if (!_tip.trigger) return;
    _tipRestoreDescribed();
    _tip.trigger = null;
    popHide(_tip.el);
    hoverHidden();
}

document.addEventListener("pointerover", e => {
    if (e.pointerType === "touch") return;
    const t = _tipTarget(e.target);
    if (t) _tipEnter(t);
});
document.addEventListener("pointerout", e => {
    if (e.pointerType === "touch") return;
    const t = _tipTarget(e.target);
    if (!t || (e.relatedTarget instanceof Node && t.contains(e.relatedTarget))) return;
    _tipLeave(t);
});
document.addEventListener("focusin", e => {
    const t = _tipTarget(e.target);
    if (t && t.matches(":focus-visible")) _tipEnter(t);
});
document.addEventListener("focusout", e => {
    const t = _tipTarget(e.target);
    if (t) _tipLeave(t);
});
document.addEventListener("pointerdown", _tipHide, true);
document.addEventListener("click", _tipHide, true);
document.addEventListener("keydown", e => { if (e.key === "Escape") _tipHide(); }, true);
document.addEventListener("scroll", _tipHide, true);
window.addEventListener("blur", _tipHide);


// ── Menus grow out of their trigger ──────────────────────────────────
// Put a body-appended popover below its anchor, or above when there is no room
// below, and keep it 8px inside the window. Works for fixed and absolute menus.
// `dx` nudges it sideways from the anchor's left edge. Returns "below"/"above".
function placeBelowOrAbove(menu, anchor, gap = 6, dx = 0) {
    const fixed = getComputedStyle(menu).position === "fixed";
    const sx = fixed ? 0 : window.scrollX, sy = fixed ? 0 : window.scrollY;
    const r = anchor.getBoundingClientRect();
    const w = menu.offsetWidth, h = menu.offsetHeight;
    const left = Math.max(8, Math.min(r.left + dx, window.innerWidth - w - 8));
    const below = r.bottom + gap + h + 8 <= window.innerHeight;
    const top = below ? r.bottom + gap : Math.max(8, r.top - gap - h);
    menu.style.left = Math.round(left + sx) + "px";
    menu.style.top = Math.round(top + sy) + "px";
    return below ? "below" : "above";
}

// Play the entrance once the menu sits in its final place. The scale starts at
// the anchor's centre, on the edge facing the anchor, so the menu seems to
// grow out of the button. Safe to call again on re-open; closing stays instant.
function popIn(menu, anchor) {
    menu._popAnim?.cancel();
    const m = menu.getBoundingClientRect(), a = anchor.getBoundingClientRect();
    const below = m.top + m.height / 2 >= a.top + a.height / 2;
    const ox = Math.max(0, Math.min(m.width, a.left + a.width / 2 - m.left));
    menu.style.transformOrigin = `${Math.round(ox)}px ${below ? "top" : "bottom"}`;
    if (!menu.animate) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    menu._popAnim = menu.animate(
        still ? [{ opacity: 0 }, { opacity: 1 }]
              : [{ opacity: 0, transform: "scale(0.96)" }, { opacity: 1, transform: "scale(1)" }],
        { duration: still ? 80 : 130, easing: "cubic-bezier(0.2, 0, 0, 1)" });
}

// For menus the stylesheet already places under their button: flip above it
// (class `.pop-up`) when the bottom would leave the window, then animate.
// Measured at open time, because where a menu opens depends on the window.
function openDropdownMenu(menu, anchor) {
    menu.classList.remove("pop-up");
    const m = menu.getBoundingClientRect(), a = anchor.getBoundingClientRect();
    if (m.bottom > window.innerHeight - 8 && a.top > window.innerHeight - a.bottom) {
        menu.classList.add("pop-up");
    }
    popIn(menu, anchor);
}

// ── Date picker ─────────────────────────────────────────────────────
// A calendar that drops from a D.M.YYYY text box. Not <input type="date">:
// WebKit draws that month-first under the en_FI locale, so 1.7 reads as
// January the 7th (see the note above isoToFi in import.js). The box stays
// a text box — typing a date still works, and the calendar follows it — and
// a picked day is written back as text with a `change` event, so whatever
// already listens to the box needs nothing new.
//
// Weeks start on Monday, as a Finnish calendar does. `data-range-from` /
// `data-range-to` on the box name its partner, and the days between the two
// are shaded so a From/To pair reads as one span.
let datePick = null;   // { input, pop, year, month }

function openDatePicker(input) {
    if (datePick?.input === input) return;
    closeDatePicker();
    const iso = fiToIso(input.value);
    const base = iso ? new Date(iso + "T00:00") : new Date();
    const pop = document.createElement("div");
    pop.className = "date-pop";
    pop.addEventListener("mousedown", e => e.preventDefault());   // keep focus in the box
    document.body.appendChild(pop);
    datePick = { input, pop, year: base.getFullYear(), month: base.getMonth() };
    input.addEventListener("input", datePickFollowTyping);
    document.addEventListener("mousedown", datePickOutside, true);
    document.addEventListener("keydown", datePickKey, true);
    window.addEventListener("scroll", datePickScroll, true);
    window.addEventListener("resize", closeDatePicker);
    renderDatePicker();
}

function closeDatePicker() {
    if (!datePick) return;
    datePick.input.removeEventListener("input", datePickFollowTyping);
    document.removeEventListener("mousedown", datePickOutside, true);
    document.removeEventListener("keydown", datePickKey, true);
    window.removeEventListener("scroll", datePickScroll, true);
    window.removeEventListener("resize", closeDatePicker);
    datePick.pop.remove();
    datePick = null;
}

function datePickOutside(e) {
    if (!datePick) return;
    // Clicking into the window while it is in the background first sends a
    // mousedown to the page root at (-1, -1). That is the window waking up,
    // not a click outside, and closing on it let the real click fall through
    // to whatever sat under the calendar.
    if (e.target === document.documentElement || e.clientX < 0 || e.clientY < 0) return;
    if (datePick.pop.contains(e.target) || datePick.input.contains(e.target)) return;
    if (e.target.closest?.(".date-field") === datePick.input.closest(".date-field")) return;
    closeDatePicker();
}
// A scroll moves the calendar with its box rather than closing it: bringing
// the window forward can nudge the rail's scroll by a pixel, and closing on
// that threw away the click that was on its way to a day.
function datePickScroll(e) {
    if (!datePick || datePick.pop.contains(e.target)) return;
    const r = datePick.input.getBoundingClientRect();
    if (r.bottom < 0 || r.top > window.innerHeight) closeDatePicker();
    else placeDatePicker();
}
function datePickKey(e) {
    if (!datePick) return;
    if (e.key === "Escape") {
        // One press closes one thing: the calendar, not the modal under it.
        e.preventDefault();
        e.stopPropagation();
        closeDatePicker();
    } else if (e.key === "Enter" || e.key === "Tab") {
        closeDatePicker();
    }
}
function datePickFollowTyping() {
    const iso = fiToIso(datePick.input.value);
    if (iso) {
        const d = new Date(iso + "T00:00");
        datePick.year = d.getFullYear();
        datePick.month = d.getMonth();
    }
    renderDatePicker();
}

function datePickStep(delta) {
    const d = new Date(datePick.year, datePick.month + delta, 1);
    datePick.year = d.getFullYear();
    datePick.month = d.getMonth();
    renderDatePicker();
}

function datePickSet(iso) {
    const input = datePick.input;
    input.value = iso ? isoToFi(iso) : "";
    closeDatePicker();
    input.dispatchEvent(new Event("change", { bubbles: true }));
}

function renderDatePicker() {
    if (!datePick) return;
    const { input, pop, year, month } = datePick;
    const pad = n => String(n).padStart(2, "0");
    const isoOf = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    const picked = fiToIso(input.value);
    const today = isoOf(new Date());

    // The span a From/To pair covers, when both ends are readable.
    const partnerFrom = input.dataset.rangeFrom && document.getElementById(input.dataset.rangeFrom);
    const partnerTo   = input.dataset.rangeTo && document.getElementById(input.dataset.rangeTo);
    const lo = partnerFrom ? fiToIso(partnerFrom.value) : picked;
    const hi = partnerTo ? fiToIso(partnerTo.value) : picked;

    const first = new Date(year, month, 1);
    const lead = (first.getDay() + 6) % 7;                  // Monday = 0
    const start = new Date(year, month, 1 - lead);
    const label = first.toLocaleDateString("en-GB", { month: "long", year: "numeric" });

    let cells = "";
    for (let i = 0; i < 42; i++) {
        const d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
        const iso = isoOf(d);
        const cls = ["date-day"];
        if (d.getMonth() !== month) cls.push("other");
        if (iso === today) cls.push("today");
        if (iso === picked) cls.push("picked");
        if (lo && hi && lo < hi && iso >= lo && iso <= hi) cls.push("in-range");
        cells += `<button type="button" class="${cls.join(" ")}" onclick="datePickSet('${iso}')">${d.getDate()}</button>`;
    }

    pop.innerHTML = `
        <div class="date-pop-head">
            <button type="button" class="date-pop-nav" onclick="datePickStep(-1)" aria-label="Previous month">‹</button>
            <span>${label}</span>
            <button type="button" class="date-pop-nav" onclick="datePickStep(1)" aria-label="Next month">›</button>
        </div>
        <div class="date-pop-week">${["Mo","Tu","We","Th","Fr","Sa","Su"].map(w => `<span>${w}</span>`).join("")}</div>
        <div class="date-pop-grid">${cells}</div>
        <div class="date-pop-foot">
            <button type="button" onclick="datePickSet('${today}')">Today</button>
            <button type="button" onclick="datePickSet('')">Clear</button>
        </div>`;

    placeDatePicker();
}

// Below the box, or above it when the window runs out underneath.
function placeDatePicker() {
    const { input, pop } = datePick;
    const r = input.getBoundingClientRect();
    const h = pop.offsetHeight, w = pop.offsetWidth;
    const below = r.bottom + 6 + h <= window.innerHeight;
    pop.style.top  = `${below ? r.bottom + 6 : Math.max(8, r.top - 6 - h)}px`;
    pop.style.left = `${Math.min(Math.max(8, r.left), window.innerWidth - w - 8)}px`;
}
