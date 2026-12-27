// ── Balance AI ───────────────────────────────────────────────────────
// The panel around the assistant. The loop, the tools and the model all live
// on the server; this is what you talk to them through.
//
// Two things here are not decoration:
//
//   1. Every answer shows which of the app's own screens it read, and over
//      which months. The whole claim of this feature is that its figures are
//      the Dashboard's figures, and a number with nothing behind it is one you
//      have to take on trust.
//   2. Errors land in the transcript, not in a toast. api() throws, and the
//      global handler would float the message over a panel still showing the
//      question it failed to answer.
let chatMessages = [];      // the conversation, as the API wants it
let chatBusy = false;
let chatReady = null;       // null = not probed yet; else the status payload
// The answer as it arrives: what it is doing now, and what it has written so
// far. Null when nothing is in flight.
let chatPending = null;
// The download poller, so opening the panel twice does not start two.
let chatPoll = null;

// The six tools, said in English. The point is not the function name — it is
// which screen of the app the number came off.
const CHAT_TOOL_NAMES = {
    search_transactions: "Read your transactions",
    category_breakdown: "Read the category breakdown",
    monthly_summary: "Read the monthly summary",
    list_subscriptions: "Read your subscriptions",
    annual_report: "Read the annual report",
    net_worth_summary: "Read your net worth",
    analyse_month: "Read the whole month",
    planning_overview: "Read your plan",
    plan_what_if: "Ran a what-if on your plan",
    propose_plan_changes: "Drafted a change to your plan",
    propose_memory_note: "Drafted a note for memory",
};

// The same six, said as something happening rather than something done.
const CHAT_TOOL_DOING = {
    search_transactions: "Reading your transactions",
    category_breakdown: "Reading the category breakdown",
    monthly_summary: "Reading the monthly summary",
    list_subscriptions: "Reading your subscriptions",
    annual_report: "Reading the annual report",
    net_worth_summary: "Reading your net worth",
    analyse_month: "Going through the whole month",
    planning_overview: "Reading your plan",
    plan_what_if: "Running the plan with your what-if",
    propose_plan_changes: "Drafting the change",
    propose_memory_note: "Drafting a note for memory",
};

// All about the month just gone, because that is the one a person can still do
// something about. The analysis is first: it is the question you would not
// think to ask, and the only one worth waiting twenty seconds for.
const CHAT_SUGGESTIONS = [
    "Help me set up my retirement plan",
    "Make a trend analysis of my latest month",
    "What was my largest spending category last month, and the top 3 items in it?",
    "How did last month compare to my usual?",
    "What are my subscriptions costing me?",
];

// What the panel says while it waits. Each stage is a short run of lines that
// steps on every CHAT_STAGE_STEP and then holds on its last: a status that
// never changes reads as stuck, and one that loops back to its start reads as
// starting over. Every line is true of that stage. The long wait is the model
// reading a lookup's result back before it writes, so that stage has most.
const CHAT_STAGE_STEP = 2800;
const CHAT_ELAPSED_AFTER = 8;   // seconds before the count appears
const CHAT_STAGE_THINKING = ["Thinking…", "Working out what to look up…"];
const CHAT_STAGE_READING = [
    "Reading what came back…",
    "Going through the figures…",
    "Picking out what matters…",
    "Still reading — this one has a lot in it…",
];
const CHAT_STAGE_WRITING = ["Writing…"];
let chatStatusTimer = null;

function setChatStage(lines) {
    chatPending.stage = lines;
    chatPending.stageAt = Date.now();
}

function chatStatusText() {
    const lines = chatPending.stage;
    const step = Math.floor((Date.now() - chatPending.stageAt) / CHAT_STAGE_STEP);
    return lines[Math.min(step, lines.length - 1)];
}

function chatElapsedText() {
    const secs = Math.floor((Date.now() - chatPending.startedAt) / 1000);
    return secs >= CHAT_ELAPSED_AFTER ? ` · ${secs} s` : "";
}

// Patches the two spans in place rather than rebuilding the transcript, which
// would drop any text the user had selected in an earlier answer.
function tickChatStatus() {
    if (!chatPending) return;
    const text = document.getElementById("chat-status-text");
    const elapsed = document.getElementById("chat-elapsed");
    if (text) {
        const next = chatStatusText();
        if (text.textContent !== next) {
            text.textContent = next;
            text.classList.remove("chat-status-swap");
            void text.offsetWidth;          // restart the fade
            text.classList.add("chat-status-swap");
        }
    }
    if (elapsed) elapsed.textContent = chatElapsedText();
}

function toggleChat() {
    document.getElementById("chat-panel").classList.contains("open")
        ? closeChat() : openChat();
}

function openChat() {
    const panel = document.getElementById("chat-panel");
    panel.classList.add("open");
    panel.setAttribute("aria-hidden", "false");
    // The bar takes its focused look from this class.
    document.body.classList.add("chat-open");
    document.getElementById("chat-open-btn").classList.add("active");
    // Probe once per session. The model runs on this machine and can simply be
    // off, so what matters is whether it is answering *now*.
    if (chatReady === null) loadChatStatus().then(resumePollingIfBusy);
    else resumePollingIfBusy();
    // Have the model read its instructions while the question is typed. Does
    // nothing when it already has them; a failure costs only the head start.
    fetch("/api/chat/warm", { method: "POST" }).catch(() => {});
    document.getElementById("chat-input").focus({ preventScroll: true });
}

function closeChat() {
    closeChatMemory({ silent: true });
    const panel = document.getElementById("chat-panel");
    panel.classList.remove("open");
    panel.setAttribute("aria-hidden", "true");
    document.body.classList.remove("chat-open");
    document.getElementById("chat-open-btn").classList.remove("active");
}

// A download started before the panel was last closed is still going.
function resumePollingIfBusy() {
    if (chatPoll || !chatReady) return;
    if (["downloading", "starting"].includes(chatReady.state)) downloadPoll();
}

function downloadPoll() {
    chatPoll = setInterval(async () => {
        await loadChatStatus();
        if (!chatReady || !["downloading", "starting"].includes(chatReady.state)) {
            clearInterval(chatPoll);
            chatPoll = null;
        }
    }, 2000);
}

async function loadChatStatus() {
    try {
        chatReady = await api("/api/chat/status");
    } catch (e) {
        // Caught rather than thrown on: the panel says what is wrong itself,
        // which is more use than a toast over an empty transcript.
        chatReady = { configured: false, detail: "Could not reach the app's own server." };
    }
    // Which model is answering is a setting, not a brand. It stays on the
    // set-up card, where it is the thing you have to type, and nowhere else.
    renderChatLog();
}

function resetChat() {
    chatMessages = [];
    renderChatLog();
    document.getElementById("chat-input").focus();
}

// ── Rendering ────────────────────────────────────────────────────────

function renderChatLog() {
    const log = document.getElementById("chat-log");

    if (!chatMessages.length && !chatPending) {
        log.innerHTML = chatReady && !chatReady.configured
            ? chatSetupHtml() : chatEmptyHtml();
        updateChatLengthNote();
        updateChatNotice();
        return;
    }

    log.innerHTML = chatMessages.map(chatMessageHtml).join("")
        + (chatPending ? chatPendingHtml() : "");
    // Proposal notes are rebuilt from scratch; size them to their text now,
    // not only on the next keystroke.
    log.querySelectorAll(".chat-proposal-note").forEach(
        el => autoGrowTextarea(el, MEMORY_NOTE_MAX));
    scrollChatToEnd();
    updateChatLengthNote();
    updateChatNotice();
}

function updateChatNotice() {
    // Which of the two ways it is running, said out loud when it is the slow
    // one. Measured on one M1 Pro, the CPU reads a question at 60 tokens a
    // second against the GPU's 132 and writes an answer at 25.3 against 31.7 —
    // so roughly twice the wait, and long enough that a question about a whole
    // month can run out of time. Without this the assistant looks hung, which is
    // exactly how one Mac stayed at half the speed it should be through six
    // releases.
    const notice = document.getElementById("chat-notice");
    if (!chatReady || chatReady.state !== "ready" || chatReady.accelerator !== "cpu") {
        notice.hidden = true;
        return;
    }
    notice.hidden = false;
    notice.innerHTML = `
        <strong>Balance AI is running on the processor, not the graphics chip.</strong>
        Answers take about twice as long, and a question about a whole month
        may run out of time before it finishes.
        <span class="chat-notice-why">${escapeHtml(chatReady.accelerator_detail || "")}</span>`;
}

function chatPendingHtml() {
    // The lookups it has already done, then what it is doing now, then what it
    // has written. The lookups stay up because most of the wait is the model
    // reading the result back — a second or two of "Reading the category
    // breakdown · Jul 2026" is the answer's provenance arriving before the
    // answer, which is the part worth waiting for.
    const done = chatPending.toolCalls.map(c => {
        const name = CHAT_TOOL_NAMES[c.tool] || c.tool;
        const when = c.period ? ` · ${escapeHtml(chatPeriodLabel(c.period))}` : "";
        return `<div class="chat-step${c.ok === false ? " chat-source-failed" : ""}">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6"><path d="M20 6L9 17l-5-5"/></svg>
            ${escapeHtml(name)}${when}
        </div>`;
    }).join("");

    const status = `<div class="chat-thinking">
        <span class="chat-dots"><span></span><span></span><span></span></span>
        <span class="chat-status-text chat-status-swap" id="chat-status-text">${escapeHtml(chatStatusText())}</span><span class="chat-elapsed" id="chat-elapsed">${chatElapsedText()}</span>
    </div>`;
    const text = chatPending.text
        ? `<div class="chat-msg chat-msg-assistant">
               <div class="chat-bubble" id="chat-live">${chatFormat(chatPending.text)}</div>
           </div>`
        : "";
    // Once words are coming they are the news, so the status drops below them.
    return done + (chatPending.text ? text + status : status);
}

function scrollChatToEnd() {
    const log = document.getElementById("chat-log");
    log.scrollTop = log.scrollHeight;
}

function chatEmptyHtml() {
    return `<div class="chat-empty">
        <div class="chat-empty-title">Ask about your money</div>
        <div class="chat-empty-sub">Uses the active Balance AI backend. Local backends keep data on this Mac;
            Anthropic sends prompts to Anthropic. Every answer says which screen it read.</div>
        <div class="chat-suggestions">
            ${CHAT_SUGGESTIONS.map(q => `
                <button class="chat-suggestion" onclick="askChat(this.textContent.trim())">${escapeHtml(q)}</button>
            `).join("")}
        </div>
    </div>`;
}

// "Unavailable" tells someone with Ollama running and a different model pulled
// exactly nothing. The status endpoint knows which of the two it is, so say it,
// and give the command.
// Not ready yet, and there are several of those now. Ollama had two — not
// running, model not pulled — and both wanted the same thing: a command typed
// into a terminal. Owning the weights changes that. A first run asks permission
// for a 2.7 GB download, a download in flight asks for patience, and a server
// still loading asks for nothing at all. Only one of these is the user's to act
// on, so only one gets a button.
function chatSetupHtml() {
    const s = chatReady || {};
    const p = s.progress || {};

    if (s.state === "downloading") {
        const done = p.bytes || 0, total = p.total || 1;
        const pct = Math.min(100, Math.round((done / total) * 100));
        return `<div class="chat-setup">
            <h4>Getting Balance AI ready</h4>
            <p>Downloading the model — ${gb(done)} of ${gb(total)}. This happens
               once. You can keep using the rest of the app, and it picks up
               where it left off if it is interrupted.</p>
            <div class="chat-progress"><div class="chat-progress-bar" style="width:${pct}%"></div></div>
            <div class="chat-progress-label">${pct}%</div>
        </div>`;
    }

    if (s.state === "needs_download") {
        return `<div class="chat-setup">
            <h4>Balance AI needs its model</h4>
            <p>${escapeHtml(s.detail || "")} It runs on this Mac afterwards —
               nothing you ask it leaves the machine, and it works offline.</p>
            <button class="btn btn-primary btn-sm" onclick="downloadModel()">Download</button>
        </div>`;
    }

    if (s.state === "download_failed") {
        return `<div class="chat-setup">
            <h4>The download stopped</h4>
            <p>${escapeHtml(s.detail || "")}</p>
            <p>Nothing already fetched is lost — starting again picks up from
               where it stopped.</p>
            <button class="btn btn-primary btn-sm" onclick="downloadModel()">Try again</button>
        </div>`;
    }

    if (s.state === "unsupported_os") {
        return `<div class="chat-setup">
            <h4>This Mac can't run Balance AI</h4>
            <p>${escapeHtml(s.detail || "")}</p>
        </div>`;
    }

    if (s.state === "start_failed") {
        return `<div class="chat-setup">
            <h4>Balance AI could not start</h4>
            <p>${escapeHtml(s.detail || "")}</p>
            <p>The most common cause is a model file that did not finish
               downloading. Fetching it again picks up from where it stopped.</p>
            <button class="btn btn-primary btn-sm" onclick="downloadModel()">Download it again</button>
            <button class="btn btn-secondary btn-sm" onclick="chatReady=null;loadChatStatus()">Try again</button>
        </div>`;
    }

    if (s.state === "starting") {
        return `<div class="chat-setup">
            <h4>Starting up</h4>
            <p>Balance AI is loading its model. This takes a few seconds the
               first time after opening the app.</p>
        </div>`;
    }

    // A shipped build carries its own runtime, so there is nothing here a user
    // could install and nothing to tell them to. Saying "run ollama pull" to
    // someone who has never heard of Ollama — and who was never asked to — is
    // worse than saying nothing.
    if (s.backend === "bundled") {
        return `<div class="chat-setup">
            <h4>Balance AI isn't available</h4>
            <p>${escapeHtml(s.detail || "Something went wrong starting it.")}</p>
            <p>Reopening Balance usually fixes it. If it does not, this build is
               missing part of itself and needs replacing.</p>
            <button class="btn btn-secondary btn-sm" onclick="chatReady=null;loadChatStatus()">Try again</button>
        </div>`;
    }

    // Ollama, which is a development backend and never what a user runs.
    const model = s.model;
    let what, how;
    if (s.reachable === false && s.state !== "no_runtime") {
        what = "Ollama isn't running on this Mac.";
        how = "ollama serve";
    } else if (s.model_installed === false && model) {
        what = `Ollama is running, but <strong>${escapeHtml(model)}</strong> isn't installed.`;
        how = `ollama pull ${model}`;
        if (s.installed_models && s.installed_models.length) {
            what += ` You have: ${s.installed_models.map(escapeHtml).join(", ")}.`;
        }
    } else {
        what = escapeHtml(s.detail || "Balance AI isn't set up yet.");
        how = model ? `ollama pull ${model}` : "ollama serve";
    }
    return `<div class="chat-setup">
        <h4>Not ready yet</h4>
        <p>${what}</p>
        <code>${escapeHtml(how)}</code>
        <p>Balance AI answers from your own database using a model on this
           machine, so it needs one installed.</p>
        <button class="btn btn-secondary btn-sm" onclick="chatReady=null;loadChatStatus()">Check again</button>
    </div>`;
}

function gb(bytes) {
    return `${(bytes / 1e9).toFixed(1)} GB`;
}

// Start the download, then keep asking how it is going. Polling rather than a
// second event stream: it is one small request every two seconds against a
// thing that takes minutes, and it survives the panel being closed and reopened
// halfway through, which a stream would not.
async function downloadModel() {
    try {
        await api("/api/chat/download", { method: "POST" });
    } catch (e) {
        if (!(e instanceof ApiError)) throw e;
        toast(e.message);
        return;
    }
    if (chatPoll) { clearInterval(chatPoll); chatPoll = null; }
    downloadPoll();
    loadChatStatus();
}

function chatMessageHtml(m, index) {
    if (m.role === "user") {
        return `<div class="chat-msg chat-msg-user">
            <div class="chat-bubble">${escapeHtml(m.content)}</div>
        </div>`;
    }
    const cls = m.isError ? "chat-msg chat-msg-assistant chat-msg-error"
                          : "chat-msg chat-msg-assistant";
    return `<div class="${cls}">
        <div class="chat-bubble">${chatFormat(m.content)}</div>
        ${m.isError ? "" : chatProposalsHtml(m, index)}
        ${m.isError ? "" : chatSourcesHtml(m)}
    </div>`;
}

// ── Plan changes & memory notes ──────────────────────────────────────
// The assistant never writes. When it drafts a plan change or a memory note,
// the server sends the exact payload and it shows here as a card. Only Apply /
// Save writes — plan through /api/planning, memory through /api/chat/memory/append.
function chatProposalsHtml(m, mi) {
    return (m.toolCalls || []).map((c, ci) => {
        if (!c.proposal || !c.ok) return "";
        if (c.proposal.kind === "memory") return chatMemoryProposalHtml(c, mi, ci);
        return chatPlanProposalHtml(c, mi, ci);
    }).join("");
}

function chatPlanProposalHtml(c, mi, ci) {
    const p = c.proposal;
    const rows = (p.changes || []).map(ch => `<div class="chat-proposal-row">
            <span>${escapeHtml(ch.label)}</span>
            <span class="chat-proposal-from">${escapeHtml(ch.from_text)}</span>
            <span class="chat-proposal-arrow" aria-hidden="true">→</span>
            <span class="chat-proposal-to">${escapeHtml(ch.to_text)}</span>
        </div>`).join("");
    const state = c.proposalState;
    const foot = state === "applied"
        ? `<span class="chat-proposal-done">✓ Applied to your plan</span>`
        : state === "discarded"
            ? `<span class="chat-proposal-done muted">Discarded — your plan is unchanged</span>`
            : `<button class="btn btn-primary btn-sm" ${state === "applying" ? "disabled" : ""} onclick="applyChatProposal(${mi}, ${ci})">${state === "applying" ? "Applying…" : "Apply"}</button>
               <button class="btn btn-secondary btn-sm" ${state === "applying" ? "disabled" : ""} onclick="discardChatProposal(${mi}, ${ci})">Discard</button>
               <span class="chat-proposal-hint">Not saved until you apply it</span>`;
    return `<div class="chat-proposal${state ? " " + state : ""}">
        <div class="chat-proposal-head">Change to your plan${p.scenario ? ` · ${escapeHtml(p.scenario)}` : ""}</div>
        ${rows}
        ${c.proposalError ? `<div class="chat-proposal-error">${escapeHtml(c.proposalError)}</div>` : ""}
        <div class="chat-proposal-actions">${foot}</div>
    </div>`;
}

function chatMemoryProposalHtml(c, mi, ci) {
    const state = c.proposalState;
    const note = c.editedNote != null ? c.editedNote : (c.proposal.note || "");
    const editing = !state || state === "applying";
    const foot = state === "applied"
        ? `<span class="chat-proposal-done">✓ Saved to memory</span>`
        : state === "discarded"
            ? `<span class="chat-proposal-done muted">Dismissed — nothing saved</span>`
            : `<button class="btn btn-primary btn-sm" ${state === "applying" ? "disabled" : ""} onclick="applyChatMemoryProposal(${mi}, ${ci})">${state === "applying" ? "Saving…" : "Save"}</button>
               <button class="btn btn-secondary btn-sm" ${state === "applying" ? "disabled" : ""} onclick="discardChatProposal(${mi}, ${ci})">Dismiss</button>
               <span class="chat-proposal-hint">Not written until you save it</span>`;
    return `<div class="chat-proposal${state ? " " + state : ""}">
        <div class="chat-proposal-head">Save to memory</div>
        <textarea class="chat-proposal-note" ${editing ? "" : "disabled"}
                  rows="1" aria-label="Proposed memory note"
                  oninput="editChatMemoryProposal(${mi}, ${ci}, this)">${escapeHtml(note)}</textarea>
        ${c.proposalError ? `<div class="chat-proposal-error">${escapeHtml(c.proposalError)}</div>` : ""}
        <div class="chat-proposal-actions">${foot}</div>
    </div>`;
}

function editChatMemoryProposal(mi, ci, el) {
    const call = chatMessages[mi]?.toolCalls?.[ci];
    if (!call || call.proposalState) return;
    call.editedNote = el.value;
    autoGrowTextarea(el, MEMORY_NOTE_MAX);
}

function discardChatProposal(mi, ci) {
    const call = chatMessages[mi]?.toolCalls?.[ci];
    if (!call || call.proposalState) return;
    call.proposalState = "discarded";
    renderChatLog();
}

async function applyChatMemoryProposal(mi, ci) {
    const call = chatMessages[mi]?.toolCalls?.[ci];
    if (!call || !call.proposal || (call.proposalState && call.proposalState !== "applying")) return;
    if (call.proposalState === "applying") return;
    const note = (call.editedNote != null ? call.editedNote : call.proposal.note || "").trim();
    if (!note) {
        call.proposalError = "Write a short note before saving.";
        renderChatLog();
        return;
    }
    call.proposalState = "applying";
    call.proposalError = null;
    renderChatLog();
    try {
        await api("/api/chat/memory/append", { method: "POST", body: { note } });
        call.proposalState = "applied";
        call.proposal.note = note;
        call.editedNote = note;
        toast("Saved to memory");
    } catch (e) {
        call.proposalState = null;
        call.proposalError = (e && e.message) || "The note could not be saved.";
    }
    renderChatLog();
}

async function applyChatProposal(mi, ci) {
    const call = chatMessages[mi]?.toolCalls?.[ci];
    if (!call || !call.proposal || (call.proposalState && call.proposalState !== "applying")) return;
    if (call.proposalState === "applying") return;
    call.proposalState = "applying";
    call.proposalError = null;
    renderChatLog();
    const changes = call.proposal.changes;
    try {
        // Anything still waiting to save on the Planning tab goes first, so
        // the change lands on the plan as it now stands.
        await flushPendingSaves();
        if (typeof planningState !== "undefined" && planningState && planningState.ready) {
            // Planning is loaded: change it in place and save it the way a
            // slider does, so the tab shows the new figures at once.
            const assumptions = planningScenario().assumptions;
            changes.forEach(ch => { assumptions[ch.field] = ch.to; });
            try { renderPlanningFields(); planningUpdate(); } catch (e) { /* redrawn when shown */ }
            schedulePlanningSave();
            flushPlanningSave();
            await planningSaveChain;
            if (planningDirty) throw new Error("The plan could not be saved.");
        } else {
            const data = await api("/api/planning");
            const plan = data.plan || {
                scenarios: [{ name: "Base plan", assumptions: Object.assign({}, data.defaults), events: [] }],
                current: 0, unit: "real", compare: false,
            };
            const scenario = plan.scenarios[Math.min(plan.current || 0, plan.scenarios.length - 1)];
            changes.forEach(ch => { scenario.assumptions[ch.field] = ch.to; });
            await api("/api/planning", { method: "PUT", body: plan });
        }
        call.proposalState = "applied";
        toast(changes.length === 1 ? `${changes[0].label} set to ${changes[0].to_text}` : "Plan updated");
    } catch (e) {
        call.proposalState = null;
        call.proposalError = (e && e.message) || "The plan could not be saved.";
    }
    renderChatLog();
}

// ── Memory editor ────────────────────────────────────────────────────
// Standing notes in ai_memory.md. Opens inside the drawer so the chat itself
// stays clean when Memory is closed.
let chatMemoryMax = 4000;
let chatMemoryLoaded = false;

function chatMemoryOpen() {
    const el = document.getElementById("chat-memory");
    return el && !el.hidden;
}

function toggleChatMemory() {
    chatMemoryOpen() ? closeChatMemory() : openChatMemory();
}

async function openChatMemory() {
    const drawer = document.getElementById("chat-panel");
    const panel = document.getElementById("chat-memory");
    const btn = document.getElementById("chat-memory-btn");
    panel.hidden = false;
    drawer.classList.add("memory-open");
    btn.setAttribute("aria-pressed", "true");
    setChatMemoryStatus("");
    try {
        const data = await api("/api/chat/memory");
        chatMemoryMax = data.max_chars || 4000;
        document.getElementById("chat-memory-text").value = data.content || "";
        const pathEl = document.getElementById("chat-memory-path");
        pathEl.textContent = data.path || "";
        pathEl.title = data.path || "";
        chatMemoryLoaded = true;
        updateChatMemoryCount();
        autoGrowTextarea(document.getElementById("chat-memory-text"), MEMORY_EDITOR_MAX);
    } catch (e) {
        setChatMemoryStatus((e && e.message) || "Could not load memory.", true);
    }
    document.getElementById("chat-memory-text").focus({ preventScroll: true });
}

function closeChatMemory(opts) {
    const drawer = document.getElementById("chat-panel");
    const panel = document.getElementById("chat-memory");
    if (!panel || panel.hidden) return;
    panel.hidden = true;
    drawer.classList.remove("memory-open");
    document.getElementById("chat-memory-btn").setAttribute("aria-pressed", "false");
    updateChatLengthNote();
    updateChatNotice();
    if (!(opts && opts.silent)) {
        document.getElementById("chat-input").focus({ preventScroll: true });
    }
}

function onChatMemoryInput() {
    updateChatMemoryCount();
    autoGrowTextarea(document.getElementById("chat-memory-text"), MEMORY_EDITOR_MAX);
}

function updateChatMemoryCount() {
    const text = document.getElementById("chat-memory-text");
    const count = document.getElementById("chat-memory-count");
    if (!text || !count) return;
    const n = text.value.length;
    count.textContent = `${n} / ${chatMemoryMax}`;
    count.classList.toggle("over", n > chatMemoryMax);
    const save = document.getElementById("chat-memory-save");
    if (save) save.disabled = n > chatMemoryMax;
}

function setChatMemoryStatus(msg, isError) {
    const el = document.getElementById("chat-memory-status");
    if (!el) return;
    if (!msg) { el.hidden = true; el.textContent = ""; return; }
    el.hidden = false;
    el.textContent = msg;
    el.classList.toggle("is-error", !!isError);
}

async function saveChatMemory() {
    const text = document.getElementById("chat-memory-text");
    if (!text) return;
    if (text.value.length > chatMemoryMax) {
        setChatMemoryStatus(`Keep memory under ${chatMemoryMax} characters.`, true);
        return;
    }
    const save = document.getElementById("chat-memory-save");
    save.disabled = true;
    setChatMemoryStatus("Saving…");
    try {
        const data = await api("/api/chat/memory", {
            method: "PUT",
            body: { content: text.value },
        });
        chatMemoryMax = data.max_chars || chatMemoryMax;
        text.value = data.content || "";
        updateChatMemoryCount();
        autoGrowTextarea(text, MEMORY_EDITOR_MAX);
        setChatMemoryStatus("Saved");
        toast("Memory saved");
    } catch (e) {
        setChatMemoryStatus((e && e.message) || "Could not save memory.", true);
    } finally {
        save.disabled = text.value.length > chatMemoryMax;
    }
}

// The working. A tool that failed is shown as one: the model was handed the
// error and may have answered around it, and that is worth seeing.
function chatSourcesHtml(m) {
    const calls = m.toolCalls || [];
    if (!calls.length) {
        // A refusal ("I can't delete things") legitimately reads nothing, and
        // flagging it would be noise. An unsourced *figure* is the real fault,
        // so the warning follows the digits.
        return /\d/.test(m.content || "")
            ? `<div class="chat-unsourced">
                   <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"
                        style="width:12px;height:12px"><path d="M12 9v4m0 4h.01M10.3 3.9L1.8 18a2 2 0 001.7 3h17a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z"/></svg>
                   No lookup behind this answer — check it before trusting it
               </div>`
            : "";
    }
    const rows = calls.map(c => {
        const name = CHAT_TOOL_NAMES[c.tool] || c.tool;
        const args = chatArgSummary(c.arguments);
        return `<div class="${c.ok ? "" : "chat-source-failed"}">
            ${c.ok ? "" : "couldn't read — "}${escapeHtml(name)}
            ${args ? `<span class="chat-source-args">${escapeHtml(args)}</span>` : ""}
        </div>`;
    }).join("");
    // The months read, on the summary line rather than inside the fold. The
    // model is asked to name them and mostly does, but this is the one fact
    // that decides whether an answer is right, so it should not depend on that.
    const periods = [...new Set(calls.map(c => c.period).filter(Boolean))];
    const when = periods.length === 1 ? chatPeriodLabel(periods[0]) : null;
    const count = calls.length === 1 ? "1 lookup" : `${calls.length} lookups`;
    const label = when ? `${escapeHtml(when)} · ${count}` : count;
    return `<details class="chat-sources">
        <summary>
            <svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M9 18l6-6-6-6"/></svg>
            ${label}
        </summary>
        <div class="chat-source-list">${rows}</div>
    </details>`;
}

// "2026-07" → "Jul 2026"; "2026-06 to 2026-08" → "Jun 2026 to Aug 2026". A
// label the tools already computed, said the way the rest of the app says it.
function chatPeriodLabel(period) {
    if (!period) return "";
    return String(period).replace(/\d{4}-\d{2}/g, m => fmtMonthLabel(m));
}

function chatArgSummary(args) {
    if (!args || typeof args !== "object") return "";
    return Object.entries(args)
        .filter(([k]) => k !== "period" && k !== "months")
        .filter(([, v]) => v !== null && v !== undefined && v !== "")
        .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`)
        .join(" · ");
}

// Escape first, then the little the model actually emits: **bold**, and
// amounts. Everything else is left as typed — `white-space: pre-wrap` keeps the
// line breaks, so there is no need to build HTML out of them.
function chatFormat(text) {
    return escapeHtml(text || "")
        .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
        .replace(/(-?\d[\d\s .,]*\s?€)/g, '<span class="amt">$1</span>');
}

function updateChatLengthNote() {
    // The whole history is resent every turn, so a long conversation is slower
    // and dearer than a short one. The server refuses at 20 turns; warn first.
    const note = document.getElementById("chat-length-note");
    const turns = chatMessages.filter(m => m.role === "user").length;
    if (turns >= 15) {
        note.hidden = false;
        note.textContent = turns >= 19
            ? "This conversation is full — start a new one."
            : "Getting long. A new conversation will be quicker.";
    } else {
        note.hidden = true;
    }
}

// ── Sending ──────────────────────────────────────────────────────────

function askChat(question) {
    const input = document.getElementById("chat-input");
    input.value = question;
    sendChat();
}

async function sendChat(event) {
    if (event) event.preventDefault();
    if (chatBusy) return false;

    const input = document.getElementById("chat-input");
    const question = input.value.trim();
    if (!question) return false;

    chatMessages.push({ role: "user", content: question });
    input.value = "";
    autoGrowChatInput();
    setChatBusy(true);
    const now = Date.now();
    chatPending = { stage: CHAT_STAGE_THINKING, stageAt: now, startedAt: now,
                    text: "", toolCalls: [] };
    renderChatLog();
    chatStatusTimer = setInterval(tickChatStatus, 500);

    try {
        // Only role and content go up; the tool trace is ours to display and
        // the server rejects anything else in a message.
        const payload = chatMessages.map(m => ({ role: m.role, content: m.content }));
        const result = await streamChat(payload);
        chatMessages.push({
            role: "assistant",
            // An empty answer is not an answer, and it has a usual cause: a
            // conversation long enough to crowd out the room to reply in.
            content: result.reply
                || "Balance AI had nothing to say. If this conversation has been "
                 + "going a while, start a new one — a long one leaves less room "
                 + "for the answer.",
            toolCalls: result.tool_calls || [],
        });
    } catch (e) {
        if (!(e instanceof ApiError)) throw e;
        // In the transcript, beneath the question it failed to answer.
        chatMessages.push({ role: "assistant", content: e.message, isError: true });
        // A model that is off now was probably on when the panel opened.
        if (e.status === 503 || e.status === 400) chatReady = null;
    } finally {
        clearInterval(chatStatusTimer);
        chatStatusTimer = null;
        chatPending = null;
        setChatBusy(false);
        renderChatLog();
        input.focus();
    }
    return false;
}

// Reads /api/chat/stream and moves the panel along as the events land.
// Resolves with the same payload the plain endpoint returns, because the last
// event carries it: the final state is rendered from one authoritative object
// rather than from whatever the stream was caught mid-way through.
async function streamChat(messages) {
    const res = await fetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages }),
    });
    // A refused conversation is still an ordinary JSON error with a status.
    if (!res.ok) throw await apiError(res);

    // Every browser this ships in reads a response as a stream, but the app
    // runs inside whatever WebKit the Mac happens to have. Without it the whole
    // answer still arrives — just all at once, as it did before.
    if (!res.body || typeof res.body.getReader !== "function") {
        const events = (await res.text()).split("\n\n")
            .map(part => part.split("\n").find(l => l.startsWith("data: ")))
            .filter(Boolean)
            .map(line => { try { return JSON.parse(line.slice(6)); } catch (e) { return null; } })
            .filter(Boolean);
        const last = events[events.length - 1];
        if (!last || last.type === "error") {
            throw new ApiError((last && last.error) || "The answer stopped halfway.",
                               503, last && last.code);
        }
        return last;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let done = null;

    for (;;) {
        const { value, done: finished } = await reader.read();
        if (finished) break;
        buffer += decoder.decode(value, { stream: true });

        // Events are separated by a blank line; the last piece may be partial.
        const parts = buffer.split("\n\n");
        buffer = parts.pop();
        for (const part of parts) {
            const line = part.split("\n").find(l => l.startsWith("data: "));
            if (!line) continue;
            let event;
            try { event = JSON.parse(line.slice(6)); } catch (e) { continue; }
            if (event.type === "done" || event.type === "error") done = event;
            else applyChatEvent(event);
        }
    }

    if (!done) throw new ApiError("The answer stopped halfway.", 0, "truncated");
    if (done.type === "error") {
        throw new ApiError(done.error || "The assistant could not be reached",
                           done.code === "backend_unavailable" ? 503 : 502, done.code);
    }
    return done;
}

function applyChatEvent(event) {
    if (!chatPending) return;

    if (event.type === "tool") {
        // Anything written before a lookup was a preamble, not the answer.
        chatPending.text = "";
        setChatStage([(CHAT_TOOL_DOING[event.tool] || "Looking that up") + "…"]);
        renderChatLog();
    } else if (event.type === "looked_up") {
        chatPending.toolCalls.push(event);
        setChatStage(CHAT_STAGE_READING);
        renderChatLog();
    } else if (event.type === "token") {
        const first = !chatPending.text;
        if (first) setChatStage(CHAT_STAGE_WRITING);
        chatPending.text += event.text;
        const live = document.getElementById("chat-live");
        if (live && !first) {
            // Patch the one bubble rather than rebuilding the transcript on
            // every token — that would drop any text the user had selected.
            live.innerHTML = chatFormat(chatPending.text);
            scrollChatToEnd();
        } else {
            renderChatLog();
        }
    }
}

function setChatBusy(busy) {
    chatBusy = busy;
    document.getElementById("chat-input").disabled = busy;
    document.getElementById("chat-send").disabled = busy
        || !document.getElementById("chat-input").value.trim();
}

const CHAT_INPUT_MAX = 160;
const MEMORY_NOTE_MAX = 160;    // Save-to-memory card — same budget as the composer
const MEMORY_EDITOR_MAX = 280;  // full Memory editor — room for a few paragraphs

function autoGrowTextarea(el, maxPx) {
    if (!el) return;
    // scrollHeight leaves out the border, so a box set to it alone is a
    // pixel short and shows a scrollbar on the very first line.
    const border = el.offsetHeight - el.clientHeight;
    el.style.height = "auto";
    const full = el.scrollHeight + border;
    el.style.height = Math.min(full, maxPx) + "px";
    // Scroll only once the box has stopped growing.
    el.style.overflowY = full > maxPx ? "auto" : "hidden";
}

function autoGrowChatInput() {
    autoGrowTextarea(document.getElementById("chat-input"), CHAT_INPUT_MAX);
}

function initChat() {
    const input = document.getElementById("chat-input");

    input.addEventListener("input", () => {
        autoGrowChatInput();
        document.getElementById("chat-send").disabled = chatBusy || !input.value.trim();
    });

    // Enter sends, Shift+Enter breaks the line — what every chat box does, and
    // the opposite would surprise everyone.
    input.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            sendChat();
        }
    });

    // Clicking anywhere but the bar and the drop-down closes it. The sidebar
    // button toggles on its own, so it is left alone here.
    document.addEventListener("mousedown", (e) => {
        if (!document.getElementById("chat-panel").classList.contains("open")) return;
        if (e.target.closest("#ask-wrap, #chat-open-btn")) return;
        closeChat();
    });

    initShortcuts();
    renderChatLog();
}

// ── Shortcuts ───────────────────────────────────────────────────────
// One keydown listener. ⌘ on a Mac, Ctrl elsewhere. Holding ⌘ alone for 400ms
// shows each shortcut beside what it does (body.kbd-hints).
const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
const HINT_DELAY_MS = 400;
let hintTimer = 0;

function hideKbdHints() {
    clearTimeout(hintTimer);
    hintTimer = 0;
    document.body.classList.remove("kbd-hints");
}

function modalOpen() {
    return [...document.querySelectorAll(".modal-overlay")]
        .some(o => getComputedStyle(o).display !== "none");
}

// The first nine page tabs in sidebar order, plus Settings on ⌘,. Built from
// the DOM so a reordered sidebar renumbers itself.
function shortcutTabs() {
    const tabs = [...document.querySelectorAll(".nav-item[data-page]")]
        .filter(b => b.dataset.page !== "settings");
    return tabs.slice(0, 9);
}

function buildNavHints() {
    shortcutTabs().forEach((btn, i) => addNavKbd(btn, "⌘" + (i + 1)));
    const settings = document.querySelector('.nav-item[data-page="settings"]');
    if (settings) addNavKbd(settings, "⌘,");
}

function addNavKbd(btn, text) {
    btn.querySelector(".nav-kbd")?.remove();
    const k = document.createElement("kbd");
    k.className = "kbd nav-kbd";
    k.textContent = text;
    btn.appendChild(k);
}

function initShortcuts() {
    buildNavHints();

    document.addEventListener("keydown", (e) => {
        if (e.key === "Meta") {
            if (!hintTimer && !e.repeat && IS_MAC) {
                hintTimer = setTimeout(() => document.body.classList.add("kbd-hints"), HINT_DELAY_MS);
            }
            return;
        }
        // Any other key ends the hint, so ⌘1 itself does not flash it.
        hideKbdHints();

        const panel = document.getElementById("chat-panel");
        const isOpen = panel.classList.contains("open");

        if (e.key === "Escape") {
            if (isOpen && !e.defaultPrevented) {
                // One layer at a time: Memory first, then the whole drawer.
                if (chatMemoryOpen()) closeChatMemory();
                else closeChat();
            }
            return;
        }

        const mod = IS_MAC ? e.metaKey : e.ctrlKey;
        // ⇧⌘P / Ctrl+Shift+P — Privacy Mode. Checked before the no-shift gate
        // below, which every other shortcut still requires.
        if (mod && e.shiftKey && !e.altKey && e.key.toLowerCase() === "p") {
            e.preventDefault();
            togglePrivacy();
            return;
        }
        if (!mod || e.altKey || e.shiftKey) return;
        const key = e.key.toLowerCase();

        if (key === "l" || key === "k") {
            e.preventDefault();
            if (key === "k") toggleChat();
            else if (!isOpen) openChat();
            else if (document.activeElement !== document.getElementById("chat-input")) {
                document.getElementById("chat-input").focus();
            }
            return;
        }

        if (modalOpen()) return;

        if (key === "n" && isOpen) {
            e.preventDefault();
            resetChat();
            return;
        }

        let target = null;
        if (/^[1-9]$/.test(key)) target = shortcutTabs()[Number(key) - 1];
        else if (key === ",") target = document.querySelector('.nav-item[data-page="settings"]');
        if (!target) return;

        e.preventDefault();
        closeChat();
        target.click();
    });

    document.addEventListener("keyup", (e) => { if (e.key === "Meta") hideKbdHints(); });
    window.addEventListener("blur", hideKbdHints);
    document.addEventListener("visibilitychange", hideKbdHints);
}

