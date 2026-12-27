// Balance — settings.js
//
// The Settings actions: quit, retrain the merchant rules, the guide.
//
// One of the ordered classic scripts index.html loads. They share one global
// scope on purpose: index.html wires ~95 inline handlers straight to these
// names, so these are plain scripts and not modules.

// ── Updates ─────────────────────────────────────────────────────────
let updatesState = null;
let updatesRequestInFlight = false;
let updatesPreferencesSaving = false;
let updatesCheckPending = false;
let updatesPollTimer = null;
let updatesPollDeadline = 0;
let updatesPollForCheck = false;
let updatesLastCheckBeforeRequest = null;
const UPDATES_POLL_INTERVAL_MS = 3000;
const UPDATES_POLL_LIMIT_MS = 30000;

function updatesPageIsVisible() {
    return document.visibilityState === "visible" &&
        document.getElementById("page-settings")?.classList.contains("active");
}

function stopUpdatesPolling() {
    if (updatesPollTimer) clearTimeout(updatesPollTimer);
    updatesPollTimer = null;
    updatesPollDeadline = 0;
    updatesPollForCheck = false;
}

function formatUpdateCheckTime(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return new Intl.DateTimeFormat(undefined, {
        dateStyle: "medium", timeStyle: "short",
    }).format(date);
}

function updateSessionPhase(state = updatesState) {
    return state?.session?.phase || "idle";
}

function updateSessionIsActive(state = updatesState) {
    const phase = updateSessionPhase(state);
    return phase && phase !== "idle";
}

function renderUpdatesSettings() {
    const state = updatesState;
    applyUpdateNotice(state);
    const version = document.getElementById("updates-version");
    const status = document.getElementById("updates-status");
    const statusText = document.getElementById("updates-status-text");
    const checkButton = document.getElementById("updates-check-button");
    const automaticChecks = document.getElementById("updates-automatic-checks");
    const automaticInstallation = document.getElementById("updates-automatic-installation");
    const progress = document.getElementById("updates-inline-progress");
    const fill = document.getElementById("updates-inline-fill");
    const progressLabel = document.getElementById("updates-inline-progress-label");
    if (!version || !status || !statusText || !checkButton || !automaticChecks || !automaticInstallation) return;

    const available = state?.available === true;
    const session = state?.session || null;
    const phase = session?.phase || "idle";
    const installed = state?.version || "";
    // Installed version is always the running binary — never the download target.
    version.textContent = installed
        ? `Installed version ${installed}`
        : "Installed version unavailable";

    const message = typeof state?.message === "string" ? state.message.trim() : "";
    const checkedAt = formatUpdateCheckTime(state?.last_check);
    if (message) {
        statusText.textContent = message;
    } else if (!state) {
        statusText.textContent = "Update settings could not be loaded.";
    } else if (!available) {
        statusText.textContent = "Update checks are unavailable in this run.";
    } else if (phase === "checking" || state.checking === true || updatesCheckPending) {
        statusText.textContent = "Checking for updates…";
    } else if (state.can_check !== true && updateSessionIsActive(state)) {
        statusText.textContent = "An update is in progress.";
    } else if (state.can_check !== true) {
        statusText.textContent = "An update check is not available right now.";
    } else if (checkedAt) {
        statusText.textContent = `Last checked ${checkedAt}`;
    } else {
        statusText.textContent = "Ready to check for updates.";
    }

    const busyPhase = phase === "checking" || phase === "downloading" || phase === "installing"
        || state?.checking === true || updatesCheckPending;
    status.classList.toggle("is-unavailable", !available);
    status.classList.toggle("is-checking", busyPhase);
    checkButton.disabled = !available || state?.can_check !== true ||
        phase === "checking" || phase === "downloading" || phase === "installing" ||
        state?.checking === true || updatesCheckPending || updatesPreferencesSaving;
    if (available && typeof state?.automatic_checks === "boolean") {
        automaticChecks.checked = state.automatic_checks;
    }
    if (available && typeof state?.automatic_installation === "boolean") {
        automaticInstallation.checked = state.automatic_installation;
    }
    automaticChecks.disabled = !available || updatesPreferencesSaving;
    automaticInstallation.disabled = !available || state?.automatic_checks !== true || updatesPreferencesSaving;
    automaticChecks.closest(".updates-preference")?.classList.toggle("is-disabled", automaticChecks.disabled);
    automaticInstallation.closest(".updates-preference")?.classList.toggle("is-disabled", automaticInstallation.disabled);

    renderUpdatesInlineProgress(session, progress, fill, progressLabel);
}

function renderUpdatesInlineProgress(session, progress, fill, label) {
    if (!progress || !fill) return;
    const phase = session?.phase || "idle";
    const show = phase === "checking" || phase === "downloading" || phase === "installing";
    progress.hidden = !show;
    if (!show) return;
    const known = typeof session?.progress === "number";
    fill.classList.toggle("is-indeterminate", !known);
    fill.style.width = known ? `${Math.round(session.progress * 100)}%` : "";
    if (!label) return;
    if (phase === "checking") label.textContent = "Checking…";
    else if (phase === "installing") label.textContent = "Installing…";
    else if (session?.detail === "extract" && known) label.textContent = `Preparing… ${Math.round(session.progress * 100)}%`;
    else if (session?.detail === "extract") label.textContent = "Preparing…";
    else if (known) label.textContent = `${Math.round(session.progress * 100)}% downloaded`;
    else label.textContent = "Downloading…";
}

function mergeUpdatesState(data) {
    if (!data || typeof data !== "object" || Array.isArray(data)) return false;
    const fields = [
        "available", "version", "automatic_checks", "automatic_installation",
        "can_check", "checking", "last_check", "message",
        "update_available", "available_version", "session",
    ];
    const next = { ...(updatesState || {}) };
    let changed = false;
    for (const field of fields) {
        if (Object.prototype.hasOwnProperty.call(data, field)) {
            next[field] = data[field];
            changed = true;
        }
    }
    if (!changed) return false;
    updatesState = next;
    return true;
}

function scheduleUpdatesPoll() {
    if (updatesPollTimer) clearTimeout(updatesPollTimer);
    updatesPollTimer = null;
    // Keep polling while Settings is open *or* the update card/session is live
    // (pill-started downloads must keep refreshing progress off Settings).
    const settingsOpen = updatesPageIsVisible();
    const sessionActive = updateSessionIsActive() || updateCardIsOpen();
    if (!settingsOpen && !sessionActive) {
        stopUpdatesPolling();
        return;
    }

    const nativeBusy = updatesState?.checking === true || updateSessionIsActive();
    const checkWasRequested = updatesPollForCheck;
    // A native Sparkle session can outlast the short grace window after the
    // request (for example while its prompt stays open or a download runs).
    // Keep checking its real state until it ends; the deadline only caps a
    // request that never reports an active native session.
    if (!nativeBusy && Date.now() >= updatesPollDeadline) {
        stopUpdatesPolling();
        return;
    }
    if (!nativeBusy && !checkWasRequested && !sessionActive) {
        stopUpdatesPolling();
        return;
    }

    // A completed native check has a fresh last_check value. If Sparkle never
    // reports an active session, the post-request window still lets its result
    // appear here without leaving a permanent poll running.
    if (checkWasRequested && !nativeBusy && updatesState?.can_check === true &&
        updatesState?.last_check && updatesState.last_check !== updatesLastCheckBeforeRequest &&
        !sessionActive) {
        stopUpdatesPolling();
        return;
    }

    updatesPollTimer = setTimeout(async () => {
        updatesPollTimer = null;
        await refreshUpdatesSettings({ fromPoll: true });
    }, UPDATES_POLL_INTERVAL_MS);
}

async function refreshUpdatesSettings({ fromPoll = false } = {}) {
    const settingsOpen = updatesPageIsVisible();
    const sessionActive = updateSessionIsActive() || updateCardIsOpen();
    if ((!settingsOpen && !sessionActive) || updatesRequestInFlight || updatesPreferencesSaving) return;
    updatesRequestInFlight = true;
    try {
        const data = await api("/api/updates");
        if (!updatesPageIsVisible() && !updateSessionIsActive(data) && !updateCardIsOpen()) return;
        mergeUpdatesState(data);
        if (data.session) renderUpdateCard(data.session);
        if (data.pending === true) {
            updatesPollForCheck = true;
            updatesLastCheckBeforeRequest = updatesState.last_check ?? null;
            updatesPollDeadline = Date.now() + UPDATES_POLL_LIMIT_MS;
        }
        if (updatesPageIsVisible()) renderUpdatesSettings();
        else applyUpdateNotice(updatesState);
        if (!fromPoll && (updatesState?.checking === true || updateSessionIsActive())) {
            updatesPollDeadline = Date.now() + UPDATES_POLL_LIMIT_MS;
        }
        scheduleUpdatesPoll();
    } catch (error) {
        if (updatesPageIsVisible()) {
            if (!updatesState) renderUpdatesSettings();
            else if (fromPoll) {
                const statusText = document.getElementById("updates-status-text");
                if (statusText) statusText.textContent = "Update status could not be refreshed.";
            }
        }
        if (fromPoll) stopUpdatesPolling();
    } finally {
        updatesRequestInFlight = false;
    }
}

async function loadUpdatesSettings() {
    if (!updatesPageIsVisible()) return;
    await refreshUpdatesSettings();
}

async function saveUpdatePreference(field, input) {
    const oldValue = updatesState?.[field];
    if (!updatesState || updatesState.available !== true || typeof oldValue !== "boolean") {
        renderUpdatesSettings();
        return;
    }

    const value = input.checked;
    if (value === oldValue) return;
    updatesState[field] = value;
    updatesPreferencesSaving = true;
    renderUpdatesSettings();
    try {
        const data = await api("/api/updates/preferences", {
            method: "PUT", body: { [field]: value },
        });
        mergeUpdatesState(data);
        if (data.pending === true) {
            updatesPollForCheck = true;
            updatesLastCheckBeforeRequest = updatesState.last_check ?? null;
            updatesPollDeadline = Date.now() + UPDATES_POLL_LIMIT_MS;
        }
        renderUpdatesSettings();
    } catch (error) {
        updatesState[field] = oldValue;
        renderUpdatesSettings();
        toast(`Couldn't save update settings: ${error.message}`);
    } finally {
        updatesPreferencesSaving = false;
        renderUpdatesSettings();
        scheduleUpdatesPoll();
    }
}

async function checkForUpdates() {
    if (updatesState?.available !== true) {
        toast("Updates are unavailable in this run.");
        return false;
    }
    const phase = updateSessionPhase();
    if (phase === "checking" || phase === "downloading" || phase === "installing"
        || updatesState.checking === true || updatesCheckPending) {
        renderUpdateCard(updatesState.session?.phase === "idle"
            ? checkingUpdateView()
            : (updatesState.session || checkingUpdateView()), { force: true });
        scheduleUpdatesPoll();
        return true;
    }
    if (updatesState.can_check !== true) {
        if (updateSessionIsActive()) {
            renderUpdateCard(updatesState.session, { force: true });
            return true;
        }
        toast("An update check isn't available right now. Try again in a moment.");
        return false;
    }

    updatesCheckPending = true;
    updatesLastCheckBeforeRequest = updatesState.last_check ?? null;
    renderUpdateCard(checkingUpdateView(), { force: true });
    if (updatesPageIsVisible()) renderUpdatesSettings();
    try {
        const result = await api("/api/updates/check", { method: "POST" });
        mergeUpdatesState(result);
        updatesPollForCheck = true;
        updatesPollDeadline = Date.now() + UPDATES_POLL_LIMIT_MS;
        if (updatesPageIsVisible()) renderUpdatesSettings();
        if (result.session) renderUpdateCard(result.session);
        await refreshUpdatesSettings();
        scheduleUpdatesPoll();
        clearTimeout(updateNoticeTimer);
        updateNoticeTimer = setTimeout(pollUpdateNotice, 1000);
        return true;
    } catch (error) {
        hideUpdateCard();
        toast(`Couldn't start the update check: ${error.message}`);
        await refreshUpdatesSettings();
        return false;
    } finally {
        updatesCheckPending = false;
        if (updatesPageIsVisible()) renderUpdatesSettings();
    }
}

document.addEventListener("visibilitychange", () => {
    if (!updatesPageIsVisible()) {
        stopUpdatesPolling();
        return;
    }
    loadUpdatesSettings();
});

// ── Update notice ─────────────────────────────────────────────────────
// The packaged app probes Sparkle quietly (services/updates.py) and /api/updates
// reports what it found. This asks at start-up and every six hours, and shows a
// pill above "Balance AI" plus a dot on Settings when a version is waiting.
// Source runs and plain browsers answer "unavailable": nothing shows, nothing
// is logged. The × hides the notice until the next version.
const UPDATE_NOTICE_INTERVAL_MS = 6 * 60 * 60 * 1000;
const UPDATE_NOTICE_WARMUP_MS   = 30 * 1000;   // the first probe runs ~20s after launch
const UPDATE_NOTICE_WARMUP_TRIES = 10;
const UPDATE_DISMISSED_KEY = "balance.updateDismissed";
let updateNoticeVersion = null;
let updateNoticeTimer = null;
let updateNoticeTries = 0;

function dismissedUpdateVersion() {
    try { return localStorage.getItem(UPDATE_DISMISSED_KEY); } catch (e) { return null; }
}

function applyUpdateNotice(state) {
    const found = state && state.available === true && state.update_available === true &&
        state.available_version ? String(state.available_version) : null;
    updateNoticeVersion = found;
    const skipped = state?.session?.skipped_version || null;
    const show = !!found && dismissedUpdateVersion() !== found && skipped !== found;
    const pill = document.getElementById("update-pill");
    const dot  = document.getElementById("settings-update-dot");
    if (pill) {
        pill.hidden = !show;
        const text = document.getElementById("update-pill-text");
        if (text && found) text.textContent = `Update to ${found}`;
    }
    if (dot) dot.hidden = !show;
    if (state?.session) renderUpdateCard(state.session);
}

function dismissUpdateNotice() {
    if (updateNoticeVersion) {
        try { localStorage.setItem(UPDATE_DISMISSED_KEY, updateNoticeVersion); } catch (e) { /* private mode */ }
    }
    applyUpdateNotice(updatesState || { available: false });
}

// The pill, the Settings dot and the Check button all open this card.
// Sparkle's own window is not used.
async function startUpdateFromPill() {
    const phase = updateSessionPhase();
    if (phase && phase !== "idle" && phase !== "uptodate") {
        renderUpdateCard(updatesState.session, { force: true });
        scheduleUpdatesPoll();
        return;
    }
    try {
        await checkForUpdates();
    } catch (error) {
        toast(`Couldn't start the update: ${error.message}`);
    }
}

let updateCardHold = false;
let updateCardView = null;
let updateCardSeenPrompt = 0;

function checkingUpdateView() {
    return {
        phase: "checking",
        current_version: updatesState?.version || "",
        version: null,
        notes: null,
        progress: null,
        detail: null,
        error: null,
        error_kind: null,
        actions: ["cancel"],
    };
}

function hideUpdateCard() {
    const overlay = document.getElementById("update-overlay");
    if (overlay) overlay.style.display = "none";
}

function showUpdateCard() {
    const overlay = document.getElementById("update-overlay");
    if (overlay) overlay.style.display = "flex";
}

const UPDATE_ACTION_LABELS = {
    install: "Download update",
    later: "Later",
    skip: "Skip this version",
    cancel: "Cancel",
    retry: "Try again",
    close: "Close",
};

function updateCardCopy(view) {
    const version = view.version || "the update";
    const current = view.current_version || updatesState?.version || "";
    if (view.phase === "checking") {
        return ["Checking for updates", current
            ? `Looking for a newer version. You are on Balance ${current}.`
            : "Looking for a newer version of Balance."];
    }
    if (view.phase === "available") {
        return [`Update to ${version}`, current
            ? `Installed now: Balance ${current}.`
            : ""];
    }
    if (view.phase === "downloading" && view.detail === "extract") {
        return [`Preparing ${version}`, "The download finished. Balance is getting it ready to install."];
    }
    if (view.phase === "downloading") {
        const pct = typeof view.progress === "number"
            ? ` ${Math.round(view.progress * 100)}% so far.`
            : "";
        return [`Downloading ${version}`, `Balance is downloading the update.${pct}`];
    }
    if (view.phase === "ready") {
        return ["Ready to install", `${version} is downloaded. Balance will quit and reopen. You are still on ${current || "the current version"} until then.`];
    }
    if (view.phase === "installing") {
        return [`Installing ${version}`, "Balance will quit and reopen in a moment."];
    }
    if (view.phase === "uptodate") {
        return ["You're up to date", current ? `Balance ${current} is the latest version.` : "Balance is up to date."];
    }
    if (view.phase === "error" && view.error_kind === "offline") {
        return ["You're offline", view.error || "Balance couldn't reach the update server."];
    }
    if (view.phase === "error") {
        return ["Couldn't update", view.error || "The update didn't finish. Nothing was changed."];
    }
    return ["Update", ""];
}

function renderUpdateCard(view, { force = false } = {}) {
    if (updateCardHold && !force) return;
    if (!view) return;
    updateCardView = view;
    const opened = !updateCardHold && !!view.prompt && view.prompt !== updateCardSeenPrompt;
    if (!updateCardHold && view.prompt) updateCardSeenPrompt = view.prompt;
    if (view.phase === "idle") {
        if (!force) hideUpdateCard();
        return;
    }
    if (!force && !opened && !updateCardIsOpen() && view.phase !== "downloading" &&
        view.phase !== "ready" && view.phase !== "installing" && view.phase !== "error") {
        return;
    }
    const title = document.getElementById("update-card-title");
    const body = document.getElementById("update-card-body");
    const notes = document.getElementById("update-card-notes");
    const progress = document.getElementById("update-card-progress");
    const fill = document.getElementById("update-card-fill");
    const label = document.getElementById("update-card-progress-label");
    const actions = document.getElementById("update-card-actions");
    const auto = document.getElementById("update-card-auto");
    const autoInput = document.getElementById("update-card-auto-input");
    if (!title || !actions) return;

    const [heading, sentence] = updateCardCopy(view);
    title.textContent = heading;
    body.textContent = sentence;
    body.hidden = !sentence;

    const showNotes = view.phase === "available" && view.notes;
    notes.hidden = !showNotes;
    notes.textContent = showNotes ? view.notes : "";

    const showProgress = view.phase === "checking" || view.phase === "downloading" || view.phase === "installing";
    progress.hidden = !showProgress;
    if (showProgress && fill) {
        const known = typeof view.progress === "number";
        fill.classList.toggle("is-indeterminate", !known);
        fill.style.width = known ? `${Math.round(view.progress * 100)}%` : "";
        if (label) {
            if (view.phase === "checking") label.textContent = "Checking…";
            else if (view.phase === "installing") label.textContent = "Installing…";
            else if (view.detail === "extract" && known) label.textContent = `Preparing… ${Math.round(view.progress * 100)}%`;
            else if (view.detail === "extract") label.textContent = "Preparing…";
            else if (known) label.textContent = `${Math.round(view.progress * 100)}% downloaded`;
            else label.textContent = "Downloading…";
        }
    }

    const showAuto = view.phase === "available" &&
        (updatesState?.available === true || updateCardHold);
    if (auto) auto.hidden = !showAuto;
    if (showAuto && autoInput && document.activeElement !== autoInput) {
        autoInput.checked = updateCardHold
            ? !!view.automatic_installation
            : updatesState?.automatic_installation === true;
        autoInput.disabled = !updateCardHold && updatesState?.automatic_checks !== true;
    }

    actions.replaceChildren();
    for (const name of view.actions || []) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = name === "install" || name === "retry" ? "btn btn-primary" : "btn btn-secondary";
        button.textContent = name === "install" && view.phase === "ready"
            ? "Install and relaunch"
            : (UPDATE_ACTION_LABELS[name] || name);
        button.addEventListener("click", () => sendUpdateAction(name));
        actions.appendChild(button);
    }
    showUpdateCard();
}

function updateCardIsOpen() {
    const overlay = document.getElementById("update-overlay");
    return !!overlay && getComputedStyle(overlay).display !== "none";
}

async function sendUpdateAction(name) {
    if (updateCardHold) {
        hideUpdateCard();
        updateCardHold = false;
        return;
    }
    try {
        const data = await api("/api/updates/session", { method: "POST", body: { action: name } });
        mergeUpdatesState(data);
        if (name === "skip" && data.session?.skipped_version) {
            try { localStorage.setItem(UPDATE_DISMISSED_KEY, data.session.skipped_version); } catch (e) { /* private mode */ }
        }
        // Cancel / later / close return to idle with the target version cleared
        // server-side — hide the card and refresh notice/Settings from that.
        if (data.session) renderUpdateCard(data.session, { force: true });
        applyUpdateNotice(data);
        if (updatesPageIsVisible()) renderUpdatesSettings();
        scheduleUpdatesPoll();
    } catch (error) {
        toast(error.message || "Couldn't update.");
    }
}

function dismissUpdateCard() {
    const phase = updateCardView?.phase;
    if (phase === "installing") return;
    if (updateCardHold) {
        hideUpdateCard();
        updateCardHold = false;
        return;
    }
    if (phase === "available" || phase === "ready") return sendUpdateAction("later");
    if (phase === "checking" || (phase === "downloading" && updateCardView?.detail !== "extract")) {
        return sendUpdateAction("cancel");
    }
    if (phase === "error" || phase === "uptodate") return sendUpdateAction("close");
    hideUpdateCard();
}

// Screenshots and a local check drive the same card the live session does.
function previewUpdateCard(view) {
    updateCardHold = true;
    renderUpdateCard(view, { force: true });
}

async function refreshUpdateNotice() {
    let data = null;
    try {
        // Plain fetch: a quiet background question must not raise the loading
        // overlay or a toast if it fails.
        const res = await fetch("/api/updates", { cache: "no-store" });
        if (res.ok) data = await res.json();
    } catch (e) { /* offline: nothing to say */ }
    if (data && data.available === true) {
        updatesState = { ...(updatesState || {}), ...data };
        applyUpdateNotice(data);
    } else {
        applyUpdateNotice(null);
    }
    return data;
}

// Ask now, and again every six hours. Until the app's first probe has answered
// (update_available is null) ask again every 30s, ten times at most.
async function pollUpdateNotice() {
    clearTimeout(updateNoticeTimer);
    const data = await refreshUpdateNotice();
    let delay = UPDATE_NOTICE_INTERVAL_MS;
    const phase = data?.session?.phase;
    if (phase && phase !== "idle") {
        delay = 1000;
    } else if (data && data.available === true && data.update_available === null &&
        updateNoticeTries < UPDATE_NOTICE_WARMUP_TRIES) {
        updateNoticeTries += 1;
        delay = UPDATE_NOTICE_WARMUP_MS;
    }
    updateNoticeTimer = setTimeout(pollUpdateNotice, delay);
}

function startUpdateNotice() {
    pollUpdateNotice();
}

// ── Import currency ──────────────────────────────────────────────────
async function loadImportCurrency() {
    const data = await api("/api/import/preferences");
    document.getElementById("default-import-currency").value = data.default_currency;
    document.getElementById("import-currency").value = data.default_currency;
}

async function saveImportCurrency() {
    const field = document.getElementById("default-import-currency");
    const currency = field.value.trim().toUpperCase();
    if (!/^[A-Z]{3}$/.test(currency)) {
        toast("Use a three-letter currency code, such as EUR or SEK");
        return;
    }
    const data = await api("/api/import/preferences", {
        method: "PUT", body: { default_currency: currency },
    });
    field.value = data.default_currency;
    document.getElementById("import-currency").value = data.default_currency;
    toast("Default import currency saved");
}

// ── Quit ─────────────────────────────────────────────────────────────
async function quitApp() {
    await flushPendingSaves();
    fetch("/api/quit", { method: "POST" });
}

// ── Train Merchant Rules ─────────────────────────────────────────────
async function trainMerchantRules() {
    const html = `<div class="modal-overlay" onclick="if(event.target===this)this.remove()">
        <div class="modal">
            <div class="modal-title">Rebuild rules from history?</div>
            <p class="confirm-text" style="margin-bottom:16px">
                This will analyse all your transactions and rebuild the merchant rules from scratch.
                Any rules you added manually will be removed.
            </p>
            <div class="modal-actions">
                <button class="btn btn-secondary" onclick="this.closest('.modal-overlay').remove()">Cancel</button>
                <button class="btn btn-primary" onclick="runTraining(this)">Rebuild rules</button>
            </div>
        </div>
    </div>`;
    document.body.insertAdjacentHTML("beforeend", html);
}

async function runTraining(btn) {
    btn.disabled = true;
    btn.textContent = "Rebuilding…";
    try {
        const r = await fetch("/api/merchant-rules/train", { method: "POST" });
        const j = await r.json();
        if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
        btn.closest(".modal-overlay").remove();
        toast(`Training complete — ${j.inserted} rules generated from ${j.total_stores} stores`);
        loadMerchantRules();
    } catch (e) {
        btn.disabled = false;
        btn.textContent = "Rebuild rules";
        toast(`Training failed${e.message ? ": " + e.message : ""}`);
    }
}

// ── App Guide ────────────────────────────────────────────────────────
const GUIDE_SLIDES = [
    {
        title: "Welcome to Balance.",
        icon: `<svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="var(--accent)" stroke-width="1.5"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>`,
        body: "Balance. gives you the full picture of your money — income, spending, and net worth in one place. Import your bank CSV, categorise transactions, and track trends over time.",
    },
    {
        title: "Import Your Transactions",
        icon: `<svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="var(--accent)" stroke-width="1.5"><path d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1M12 4v12m0 0l-4-4m4 4l4-4"/></svg>`,
        body: "Go to <strong>Import</strong> and drop a CSV from your bank. Supported formats: Finnair credit card, Finnish bank statement (EtuTili), and Nordea Platinum. Review each transaction before confirming — you can edit the category, amount, or delete rows.",
    },
    {
        title: "Categories & Merchant Rules",
        icon: `<svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="var(--accent)" stroke-width="1.5"><path d="M7 7h.01M7 3h5a1.99 1.99 0 011.414.586l7 7a2 2 0 010 2.828l-7 7a2 2 0 01-2.828 0l-7-7A1.99 1.99 0 013 12V7a4 4 0 014-4z"/></svg>`,
        body: "Go to <strong>Settings → Categories</strong> to manage your expense and income groups. <em>Merchant Rules</em> automatically assign a category to a store — so \"K-Market\" always maps to Groceries. Press <strong>Rebuild rules</strong> to regenerate them from your transaction history (this also happens automatically after each import).",
    },
    {
        title: "Dashboard & Trends",
        icon: `<svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="var(--accent)" stroke-width="1.5"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>`,
        body: "The <strong>Dashboard</strong> gives you a monthly overview — expenses vs income, top categories, and daily totals. Click any bar in the category chart to drill into individual transactions. <strong>Trends</strong> opens on all your spending and narrows to one category. <strong>Subscriptions</strong> is its own sidebar page for recurring charges.",
    },
    {
        title: "Reports",
        icon: `<svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="var(--accent)" stroke-width="1.5"><path d="M3 3v18h18"/><path d="M7 14l4-4 3 3 5-6"/></svg>`,
        body: "<strong>Reports</strong> shows your full annual summary — every category, month over month — so you can see where your money goes across the whole year.",
    },
    {
        title: "Planning",
        icon: `<svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="var(--accent)" stroke-width="1.5"><path d="M3 3v18h18"/><path d="M7 15l4-4 3 3 6-7"/></svg>`,
        body: "<strong>Planning</strong> projects cash flow and net worth out to the age you choose. Income, spending, rent and today's net worth start from your own figures. Add a home, a child, a loan or any other event, and the charts update as you move the sliders. Scenarios stay on this machine.",
    },
];

let _guideStep = 0;

function showGuide() {
    _guideStep = 0;
    _renderGuide();
    document.getElementById("guide-overlay").style.display = "flex";
    localStorage.setItem("guide_seen", "1");
}

function _renderGuide() {
    const slide = GUIDE_SLIDES[_guideStep];
    const total = GUIDE_SLIDES.length;

    document.getElementById("guide-slides").innerHTML = `
        <div style="padding:40px 40px 32px;text-align:center">
            <div style="margin-bottom:20px">${slide.icon}</div>
            <div style="font-size:22px;font-weight:600;color:var(--text-primary);margin-bottom:12px">${slide.title}</div>
            <p style="font-size:15px;color:var(--text-secondary);line-height:1.6;margin:0">${slide.body}</p>
        </div>`;

    const dots = document.getElementById("guide-dots");
    dots.innerHTML = Array.from({ length: total }, (_, i) =>
        `<span style="width:7px;height:7px;border-radius:50%;background:${i === _guideStep ? "var(--accent)" : "var(--border)"};display:inline-block;transition:background 0.2s"></span>`
    ).join("");

    document.getElementById("guide-prev").style.display = _guideStep === 0 ? "none" : "";
    const nextBtn = document.getElementById("guide-next");
    nextBtn.textContent = _guideStep === total - 1 ? "Done" : "Next";
}

// Hiding the guide also marks it seen, so it does not reopen on next launch.
// One function, because the backdrop click, the Done button and Escape all mean
// the same thing.
function closeGuide() {
    document.getElementById("guide-overlay").style.display = "none";
    localStorage.setItem("guide_seen", "1");
}

function guideStep(dir) {
    const total = GUIDE_SLIDES.length;
    _guideStep += dir;
    if (_guideStep >= total) {
        closeGuide();
        return;
    }
    if (_guideStep < 0) _guideStep = 0;
    _renderGuide();
}

function resetGuide() {
    localStorage.removeItem("guide_seen");
    toast("Guide state reset — will show on next launch");
}
