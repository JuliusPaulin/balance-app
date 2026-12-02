// Balance — categories.js
//
// The Categories tab.
//
// One of the ordered classic scripts index.html loads. They share one global
// scope on purpose: index.html wires ~95 inline handlers straight to these
// names, so these are plain scripts and not modules.

// ── Categories ──────────────────────────────────────────────────────
async function loadCategories() {
    categories = await api("/api/categories");
    const [rules, stats] = await Promise.all([
        api("/api/merchant-rules"),
        api("/api/merchant-rules/stats"),
    ]);
    const statsById = Object.fromEntries((stats || []).map(s => [s.rule_id, s]));
    merchantRules = rules.map(r => ({
        ...r,
        hit_count: statsById[r.id]?.hit_count ?? 0,
        last_match: statsById[r.id]?.last_match ?? null,
    }));
    renderCategoryLists();
    renderMerchantRules();
    // The rail's category list comes from the facet counts, not from this
    // array, so it is refreshed by loadFacets() rather than from here.
    renderRailCategories();
}

function renderCategoryLists() {
    const expenseList = document.getElementById("expense-categories-list");
    const incomeList = document.getElementById("income-categories-list");

    expenseList.innerHTML = categories
        .filter(c => c.type === "expense")
        .map(c => categoryRow(c)).join("");

    incomeList.innerHTML = categories
        .filter(c => c.type === "income")
        .map(c => categoryRow(c)).join("");
}

function categoryRow(c) {
    // The Categories page is where a category's identity color lives: the
    // swatch opens a picker (stored on the category, used app-wide). Usage
    // info makes deleting an informed choice (design #20, #21).
    const used = c.tx_count
        ? `${c.tx_count.toLocaleString()} transaction${c.tx_count === 1 ? "" : "s"}${c.last_used ? " · last " + fmtDate(c.last_used) : ""}`
        : "Not used yet";
    return `<div class="category-row" style="display:flex;align-items:center;gap:10px;padding:7px 0;border-bottom:1px solid var(--bg-secondary)">
        ${categoryIcon(c)}
        <button class="cat-swatch" style="background:${catDotColor(c.id)}" title="Change color accent" onclick="openCatColorPicker(${c.id}, this)"></button>
        <div style="flex:1;min-width:0">
            <div style="font-size:14px">${escapeHtml(c.name)}</div>
            <div style="font-size:11px;color:var(--text-tertiary)">${used}</div>
        </div>
        <div class="btn-group">
            <button class="btn-icon" onclick="editCategory(${c.id},${escapeHtml(JSON.stringify(String(c.name)))},${escapeHtml(JSON.stringify(String(c.type)))})" data-tip-delay="fast" title="Edit">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M11 4H4a2 2 0 00-2 2v14a2 2 0 002 2h14a2 2 0 002-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 013 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>
            </button>
            <button class="btn-icon" onclick="deleteCategory(${c.id},${escapeHtml(JSON.stringify(String(c.name)))})" data-tip-delay="fast" title="Delete">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M3 6h18M19 6v14a2 2 0 01-2 2H7a2 2 0 01-2-2V6m3 0V4a2 2 0 012-2h4a2 2 0 012 2v2"/></svg>
            </button>
        </div>
    </div>`;
}

function openCatColorPicker(catId, anchor) {
    document.getElementById("cat-color-pop")?.remove();
    const cat = catById(catId);
    if (!cat) return;
    const swatches = CHART_COLORS.map(col =>
        `<button class="cat-swatch-opt ${cat.color === col ? "on" : ""}" style="background:${col}"
                 onclick="setCategoryColor(${catId}, '${col}')" title="${col}"></button>`
    ).join("");
    const pop = document.createElement("div");
    pop.id = "cat-color-pop";
    pop.className = "cat-color-pop";
    pop.innerHTML = swatches +
        `<button class="import-link-btn" style="font-size:11px" onclick="setCategoryColor(${catId}, null)">Auto</button>`;
    document.body.appendChild(pop);
    placeBelowOrAbove(pop, anchor, 6, -8);
    popIn(pop, anchor);
    setTimeout(() => document.addEventListener("click", function close(e) {
        if (!pop.contains(e.target)) { pop.remove(); document.removeEventListener("click", close); }
    }), 0);
    // The list scrolls under the anchor now; the popover is fixed to the body,
    // so it closes rather than float away from its row.
    document.querySelectorAll(".cat-list-scroll").forEach(el =>
        el.addEventListener("scroll", () => pop.remove(), { once: true }));
}

async function setCategoryColor(catId, color) {
    await api(`/api/categories/${catId}`, { method: "PUT", body: { color } });
    document.getElementById("cat-color-pop")?.remove();
    await loadCategories();
    toast(color ? "Color updated" : "Color reset to automatic");
}

// What the open Add/Edit Category modal is holding. `iconAuto` is true while
// the icon may still follow the name; picking one by hand turns it off.
let catModal = null;

// The first palette colour no category of this type already uses, else null (Auto).
function defaultNewCategoryColor(type) {
    const used = new Set(categories.filter(c => c.type === type && c.color)
        .map(c => c.color.toLowerCase()));
    return CHART_COLORS.find(col => !used.has(col.toLowerCase())) || null;
}

function catModalColor() {
    if (catModal.color) return catModal.color;
    return catModal.id ? catDotColor(catModal.id) : "var(--accent)";
}

function renderCatModalPreview() {
    const m = catModal;
    document.getElementById("cat-preview-icon").innerHTML = categoryIconSvg(m.icon, catModalColor());
    const name = document.getElementById("modal-cat-name").value.trim();
    const el = document.getElementById("cat-preview-name");
    el.textContent = name || "Category name";
    el.classList.toggle("is-empty", !name);
    el.style.color = name ? catModalColor() : "";
    document.getElementById("cat-preview-note").textContent = m.suggested && m.icon !== CATEGORY_ICON_FALLBACK ? "✦ Suggested" : "";
    document.querySelectorAll("#cat-icon-grid .cat-icon-opt").forEach(b =>
        b.classList.toggle("on", b.dataset.icon === m.icon));
}

function renderCatModalSwatches() {
    const m = catModal;
    document.getElementById("cat-color-opts").innerHTML = CHART_COLORS.map(col =>
        `<button type="button" class="cat-swatch-opt ${m.color === col ? "on" : ""}" style="background:${col}"
                 onclick="pickCatModalColor('${col}')" title="${col}"></button>`
    ).join("") + `<button type="button" class="import-link-btn ${m.color ? "" : "cat-auto-on"}"
                 style="font-size:12px" onclick="pickCatModalColor(null)">Auto</button>`;
}

function pickCatModalColor(color) {
    catModal.color = color;
    catModal.colorPicked = true;
    renderCatModalSwatches();
    renderCatModalPreview();
}

function pickCatModalIcon(icon) {
    catModal.icon = icon;
    catModal.iconAuto = false;
    catModal.suggested = false;
    catModal.seq++;
    renderCatModalPreview();
}

function filterCatModalIcons() {
    const q = normaliseCategoryName(document.getElementById("cat-icon-search").value);
    const words = q.split(" ").filter(Boolean);
    document.querySelectorAll("#cat-icon-grid .cat-icon-opt").forEach(b => {
        b.hidden = !words.every(w => b.dataset.search.includes(w));
    });
}

// The name changed: the keyword answer is instant and local; only a name the
// keywords cannot place goes to the server (and so to the model), after a pause.
function onCatModalNameInput() {
    const m = catModal;
    renderCatModalPreview();
    if (!m.iconAuto) return;
    clearTimeout(m.timer);
    const name = document.getElementById("modal-cat-name").value.trim();
    const mySeq = ++m.seq;
    if (!name) {
        m.icon = CATEGORY_ICON_FALLBACK; m.suggested = false;
        renderCatModalPreview();
        return;
    }
    const kw = keywordCategoryIcon(name);
    if (kw) {
        m.icon = kw; m.suggested = true;
        renderCatModalPreview();
        return;
    }
    m.timer = setTimeout(async () => {
        let res = null;
        try {
            res = await api("/api/categories/suggest-icon", { method: "POST", body: { name, type: document.getElementById("modal-cat-type").value } });
        } catch (e) { /* the fallback below is the answer */ }
        // A newer keystroke, or a hand-picked icon, or a closed modal, wins.
        if (catModal !== m || m.seq !== mySeq || !m.iconAuto
            || !document.getElementById("cat-preview-icon")) return;
        m.icon = res && CATEGORY_ICONS[res.icon] ? res.icon : CATEGORY_ICON_FALLBACK;
        m.suggested = true;
        renderCatModalPreview();
    }, 350);
}

function onCatModalTypeChange() {
    if (catModal.id || catModal.colorPicked) return;
    catModal.color = defaultNewCategoryColor(document.getElementById("modal-cat-type").value);
    renderCatModalSwatches();
    renderCatModalPreview();
}

function openCategoryModal(id = null, name = "", type = "expense") {
    const isEdit = id !== null;
    const existing = isEdit ? catById(id) : null;
    catModal = {
        id: isEdit ? id : null,
        icon: existing ? categoryIconName(existing) : CATEGORY_ICON_FALLBACK,
        // An edit keeps a stored icon; one never chosen may still follow the name.
        iconAuto: !(existing && existing.icon),
        suggested: false,
        color: isEdit ? (existing?.color || null) : defaultNewCategoryColor(type),
        colorPicked: isEdit,
        seq: 0,
        timer: null,
    };
    const grid = Object.keys(CATEGORY_ICONS).sort().map(n =>
        `<button type="button" class="cat-icon-opt" data-icon="${n}" title="${n}"
                 data-search="${escapeHtml(normaliseCategoryName(n + " " + CATEGORY_ICONS[n].keywords.join(" ")))}"
                 onclick="pickCatModalIcon('${n}')">${categoryIconSvg(n, "currentColor")}</button>`
    ).join("");
    const html = `<div class="modal-overlay" onclick="if(event.target===this){clearTimeout(catModal?.timer);this.remove()}">
        <div class="modal cat-modal">
            <div class="modal-title">${isEdit ? "Edit" : "Add"} Category</div>
            <div class="cat-preview">
                <span id="cat-preview-icon"></span>
                <span id="cat-preview-name"></span>
                <span id="cat-preview-note" class="cat-suggest-note"></span>
            </div>
            <div class="form-group">
                <label class="form-label">Name</label>
                <input class="form-input" id="modal-cat-name" value="${escapeHtml(name)}" autocomplete="off"
                       oninput="onCatModalNameInput()"
                       onkeydown="if(event.key==='Enter'){event.preventDefault();saveCategory(${id})}">
            </div>
            <div class="form-group">
                <label class="form-label">Type</label>
                <span class="pf-select"><select class="form-select" id="modal-cat-type" ${isEdit ? "disabled" : ""} onchange="onCatModalTypeChange()">
                    <option value="expense" ${type === "expense" ? "selected" : ""}>Expense</option>
                    <option value="income" ${type === "income" ? "selected" : ""}>Income</option>
                </select>${PF_CHEV}</span>
            </div>
            <div class="form-group">
                <label class="form-label">Icon</label>
                <input class="form-input cat-icon-search" id="cat-icon-search" type="search" placeholder="Search icons" autocomplete="off" oninput="filterCatModalIcons()">
                <div class="cat-icon-grid" id="cat-icon-grid">${grid}</div>
            </div>
            <div class="form-group">
                <label class="form-label">Color</label>
                <div class="cat-color-opts" id="cat-color-opts"></div>
            </div>
            <div class="modal-actions">
                <button class="btn btn-secondary" onclick="clearTimeout(catModal?.timer);this.closest('.modal-overlay').remove()">Cancel</button>
                <button class="btn btn-primary" onclick="saveCategory(${id})">Save</button>
            </div>
        </div>
    </div>`;
    document.body.insertAdjacentHTML("beforeend", html);
    renderCatModalSwatches();
    renderCatModalPreview();
    const selected = document.querySelector("#cat-icon-grid .cat-icon-opt.on");
    const gridEl = document.getElementById("cat-icon-grid");
    if (selected) gridEl.scrollTop = Math.max(0, selected.offsetTop - gridEl.clientHeight / 2);
    const input = document.getElementById("modal-cat-name");
    input.focus();
    // A new name starts empty; an edit may be unplaced by keyword, so ask once.
    if (isEdit && catModal.iconAuto) onCatModalNameInput();
}

function editCategory(id, name, type) {
    openCategoryModal(id, name, type);
}

async function saveCategory(id) {
    const name = document.getElementById("modal-cat-name").value.trim();
    const type = document.getElementById("modal-cat-type").value;
    if (!name || !catModal) return;
    clearTimeout(catModal.timer);
    const { icon, color } = catModal;

    if (id) {
        await api(`/api/categories/${id}`, { method: "PUT", body: { name, icon, color } });
    } else {
        await api("/api/categories", { method: "POST", body: { name, type, icon, color } });
    }
    closeTopOverlay();
    await loadCategories();
    toast(id ? "Category updated" : "Category added");
}

async function deleteCategory(id, name) {
    const others = categories.filter(c => c.id !== id && c.type === categories.find(x => x.id === id)?.type);
    if (others.length === 0) {
        toast("Cannot delete last category of this type");
        return;
    }

    const options = others.map(c => `<option value="${c.id}">${escapeHtml(c.name)}</option>`).join("");
    const txCount = categories.find(c => c.id === id)?.tx_count || 0;
    const html = `<div class="modal-overlay" onclick="if(event.target===this)this.remove()">
        <div class="modal">
            <div class="modal-title">Delete "${escapeHtml(name)}"?</div>
            <p class="text-sm text-muted mb-4">${txCount ? `Reassign its ${txCount.toLocaleString()} transaction${txCount === 1 ? "" : "s"} to:` : "No transactions use this category. Pick a fallback anyway:"}</p>
            <span class="pf-select"><select class="form-select" id="modal-reassign">${options}</select>${PF_CHEV}</span>
            <div class="modal-actions">
                <button class="btn btn-secondary" onclick="this.closest('.modal-overlay').remove()">Cancel</button>
                <button class="btn btn-danger" onclick="confirmDeleteCategory(${id})">Delete</button>
            </div>
        </div>
    </div>`;
    document.body.insertAdjacentHTML("beforeend", html);
}

async function confirmDeleteCategory(id) {
    const reassignTo = document.getElementById("modal-reassign").value;
    await api(`/api/categories/${id}?reassign_to=${reassignTo}`, { method: "DELETE" });
    closeTopOverlay();
    await loadCategories();
    toast("Category deleted");
}
