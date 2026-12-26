// Card Collection Viewer.
// Talks to server.py: GET /api/sets, /api/sets/<Set>, /api/search, /api/changes,
// GET /data/<Set>/<n>.json and POST /save. The set selection page also uses
// /api/catalog and /api/import.

let sets = [];               // [{ name, count, released }] (released: "1999-01-09" or null)
let currentSet = null;       // one entry of `sets`
let currentCard = 1;
let currentCardData = null;
let editingIndex = null;
let view = "set";            // "home", "set" (set home page), "search", "card", "settings", "import" or "audit"
let searchQuery = "";        // the sidebar search shown on the search page
let searchBackQuery = null;  // the search a card page was opened from, for its back link
let lastVisited = null;      // { set, card } of the last card page, to mark it in search results
let changes = {};            // { set name: [card numbers] } not yet committed to git
let pending = { available: false, cards: 0, files: 0 };   // from /api/changes, for the Save button
let saving = false;          // a Save changes request is running
let dataInfo = null;         // /api/data: where the collection lives, and its git status
let setViewMode = localStorage.getItem("setViewMode") || "grid";   // "grid", "images" or "list"
let setSort = localStorage.getItem("setSort") === "release" ? "release" : "name";   // sidebar order
const lastCardBySet = {};    // remembers the card you came from, to highlight it
let currentPrices = null;    // the open card's estimates, from /api/prices/<set>/<n>, or { error }
let priceMarket = localStorage.getItem("priceMarket") === "cardmarket" ? "cardmarket" : "tcgplayer";
let currentSummary = null;   // the open set page's data, from /api/sets/<set>
// Set page filters. Everything but the search carries over between sets.
const setFilter = {
    status: "all",          // all | owned | missing | changed
    search: "",
    versionHas: [],         // card has any/all of these versions
    versionHasMode: "any",
    versionLacks: [],       // card has none of these versions
    conditionHas: [],
    conditionHasMode: "any",
    conditionLacks: [],
    languageHas: [],
    languageHasMode: "any",
    languageLacks: [],
};
let filterSetName = null;
let filtersOpen = false;     // is the Filters panel expanded?

const isChanged = (setName, card) => (changes[setName] ?? []).includes(card);

const setLabel = name => name.replaceAll("_", " ");

// Escape text from the card data before putting it into HTML.
const esc = value => String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");

// ---------- Icons (drawn in the current text color) ----------

const svgIcon = paths =>
    `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
          stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;

const ICONS = {
    menu:  svgIcon('<path d="M4 6h16M4 12h16M4 18h16"/>'),
    close: svgIcon('<path d="M6 6l12 12M18 6L6 18"/>'),
    prev:  svgIcon('<path d="M15 18l-6-6 6-6"/>'),
    next:  svgIcon('<path d="M9 18l6-6-6-6"/>'),
    plus:  svgIcon('<path d="M12 5v14M5 12h14"/>'),
    grid:  svgIcon('<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>'),
    filter: svgIcon('<path d="M3 5h18l-7 8v6l-4 2v-8Z"/>'),
    image: svgIcon('<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-5-5L5 21"/>'),
    list:  svgIcon('<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>'),
    edit:  svgIcon('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>'),
    home:  svgIcon('<path d="M3 11l9-8 9 8"/><path d="M5 10v10h14V10"/>'),
    download: svgIcon('<path d="M12 4v11"/><path d="m7 10 5 5 5-5"/><path d="M5 20h14"/>'),
    stop:  svgIcon('<rect x="6" y="6" width="12" height="12" rx="1"/>'),
    trash: svgIcon('<path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/>'),
    search: svgIcon('<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>'),
    settings: svgIcon('<circle cx="12" cy="12" r="3"/><circle cx="12" cy="12" r="6.5"/><path d="M12 5.5V2.5M12 21.5v-3M5.5 12h-3M21.5 12h-3M7.4 7.4 5.3 5.3M18.7 18.7l-2.1-2.1M7.4 16.6l-2.1 2.1M18.7 5.3l-2.1 2.1"/>'),
    sortAlpha: svgIcon('<path d="M3 11 5.5 4 8 11M3.9 8.5h3.2"/><path d="M3 14h5l-5 6h5"/><path d="M17 4v16m-4-4 4 4 4-4"/>'),
    sortDate: svgIcon('<rect x="2" y="6" width="11" height="12" rx="1.5"/><path d="M2 10h11M5.5 4v3M9.5 4v3"/><path d="M17 4v16m-4-4 4 4 4-4"/>'),
    save:  svgIcon('<path d="M5 3h11l3 3v15H5Z"/><path d="M8 3v5h7V3"/><rect x="8" y="13" width="8" height="5"/>'),
    check: svgIcon('<path d="m5 12 5 5 9-10"/>'),
    folder: svgIcon('<path d="M3 6a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Z"/>'),
    history: svgIcon('<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/>'),
    copy:  svgIcon('<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>'),
};

// Energy types: TCG letter symbol for the round cost/type markers.
const ENERGY = {
    Grass: "G", Fire: "R", Water: "W", Lightning: "L", Psychic: "P",
    Fighting: "F", Colorless: "C", Darkness: "D", Metal: "M",
    Fairy: "Y", Dragon: "N",
};

const energyDot = type =>
    `<span class="energy energy-${esc(type).toLowerCase()}" title="${esc(type)}">${ENERGY[type] ?? "?"}</span>`;

const typeChip = type =>
    `<span class="typeChip energy-${esc(type).toLowerCase()}">${esc(type)}</span>`;

// ---------- Startup and routing ----------

async function init() {
    document.querySelector(".menuBtn").innerHTML = ICONS.menu;
    document.querySelector(".closeSidebar").innerHTML = ICONS.close;
    document.getElementById("prevBtn").innerHTML = ICONS.prev;
    document.getElementById("nextBtn").innerHTML = ICONS.next;
    document.querySelector(".sidebarSearch .searchIcon").innerHTML = ICONS.search;

    document.getElementById("settingsLink").innerHTML = ICONS.settings;

    await loadSets();
    await refreshChanges();
    window.addEventListener("hashchange", loadFromAddress);
    loadFromAddress();
    pollImport();      // picks up an import that was already running
}

// Fetches the sets and (re)builds the sidebar's list of them.
async function loadSets() {
    const response = await fetch("/api/sets");
    sets = await response.json();

    const nav = document.getElementById("sets");
    const selected = nav.querySelector(".setButton.selected")?.dataset.set;
    nav.innerHTML = `
        <a class="setButton homeButton" href="#" data-set="">
            ${ICONS.home}<span class="setName">Overview</span>
        </a>` + sets.map(set => `
        <a class="setButton" href="#${esc(set.name)}" data-set="${esc(set.name)}"
           ${set.released ? `title="Released ${esc(set.released)}"` : ""}>
            <span class="setSymbolSlot">${setSymbol(set.name, "setSymbol")}</span>
            <span class="setName">${esc(setLabel(set.name))}</span>
            <span class="changeDot" title="Has uncommitted changes"></span>
            <span class="setCount">${set.count}</span>
        </a>
    `).join("");
    nav.querySelectorAll(".setButton").forEach(link => {
        link.addEventListener("click", () => toggleSidebar(false));
    });
    sortSidebarSets();
    if (selected !== undefined) {
        nav.querySelector(`.setButton[data-set="${CSS.escape(selected)}"]`)?.classList.add("selected");
    }
}

// The address says what to show:
//   (no hash)      the home page: every set's totals and the picture cache
//   #Base_Set      the set's home page
//   #Base_Set/4    card 4 of the set
//   #search/char   cards in every set matching "char"
//   #settings      the settings page
//   #set-import    the set selection page, for importing more sets
//   #audit-log     every change made through the app
// so refreshes, bookmarks and the Back button all work.
function loadFromAddress() {
    const hash = location.hash.slice(1);
    if (hash === "search" || hash.startsWith("search/")) {
        openSearch(decodeURIComponent(hash.slice("search/".length)));
        return;
    }
    if (hash === "settings" || hash === "set-import" || hash === "audit-log") {
        searchBackQuery = null;
        if (hash === "settings") openSettings();
        else if (hash === "audit-log") openAuditLog();
        else openSetImport();
        return;
    }
    const [name, card] = decodeURIComponent(hash).split("/");
    if (!sets.some(s => s.name === name)) {
        if (location.hash) history.replaceState(null, "", location.pathname);
        searchBackQuery = null;
        openHome();
        return;
    }
    const number = parseInt(card);
    if (number >= 1) {
        // A card opened from the search page links back to those results.
        if (view === "search") searchBackQuery = searchQuery;
        else if (view !== "card") searchBackQuery = null;
        openCard(name, number);
    } else {
        searchBackQuery = null;
        openSet(name);
    }
}

function highlightSet(name) {
    currentSet = sets.find(s => s.name === name) ?? null;
    document.querySelectorAll(".setButton").forEach(link => {
        const isSelected = link.dataset.set === name;
        link.classList.toggle("selected", isSelected);
        if (isSelected) link.scrollIntoView({ block: "nearest" });
    });
}

// ---------- Sidebar sort order ----------

// Sidebar order: by name (A–Z) or by TCGdex release date, oldest first.
// Sets with no known date (not on TCGdex, or not looked at yet) go last, A–Z.
function compareSets(a, b) {
    if (setSort === "release" && a.released !== b.released) {
        if (!a.released) return 1;
        if (!b.released) return -1;
        return a.released < b.released ? -1 : 1;
    }
    return setLabel(a.name).localeCompare(setLabel(b.name));
}

// Puts the set links in setSort order (Overview stays first) and updates the button.
function sortSidebarSets() {
    const nav = document.getElementById("sets");
    const links = new Map([...nav.querySelectorAll(".setButton[data-set]:not(.homeButton)")]
        .map(link => [link.dataset.set, link]));
    [...sets].sort(compareSets).forEach(set => {
        const link = links.get(set.name);
        if (link) nav.appendChild(link);   // moving keeps the loaded symbols
    });

    const button = document.getElementById("setSortBtn");
    const byRelease = setSort === "release";
    button.innerHTML = byRelease ? ICONS.sortDate : ICONS.sortAlpha;
    button.title = byRelease
        ? "Sets sorted by release date. Click to sort A–Z."
        : "Sets sorted A–Z. Click to sort by release date.";
    button.setAttribute("aria-label", button.title);
}

function toggleSetSort() {
    setSort = setSort === "release" ? "name" : "release";
    localStorage.setItem("setSort", setSort);
    sortSidebarSets();
    document.querySelector(".setButton.selected")?.scrollIntoView({ block: "nearest" });
}

function setView(newView) {
    view = newView;
    document.body.classList.toggle("onSetPage", view !== "card");   // no pager
    if (view !== "home") stopCachePolling();
    document.getElementById("settingsLink").classList.toggle("active", ["settings", "import", "audit"].includes(view));
}

function openCard(name, card) {
    highlightSet(name);
    setView("card");
    currentCard = card;
    loadCard();
}

// ---------- Uncommitted ("unpublished") changes ----------

// Ask the server which card files differ from the last git commit, then
// update every yellow-dot indicator on screen.
async function refreshChanges() {
    try {
        const response = await fetch("/api/changes");
        const result = await response.json();
        changes = result.changes ?? {};
        pending = { available: !!result.available, cards: result.cards ?? 0, files: result.files ?? 0 };
    } catch (e) {
        console.error("refreshChanges() failed:", e);
        changes = {};
        pending = { available: false, cards: 0, files: 0 };
    }
    document.querySelectorAll(".setButton").forEach(link => {
        link.classList.toggle("hasChanges", (changes[link.dataset.set] ?? []).length > 0);
    });
    updateChangeBadge();
    updateSaveButton();
}

// The sidebar's Save changes button: hidden without a git-tracked collection,
// "All changes saved" when nothing is pending, else the count of changed cards
// (or files, e.g. a set list) waiting to be committed.
function updateSaveButton() {
    const bar = document.getElementById("saveBar");
    const button = document.getElementById("saveChangesBtn");
    bar.hidden = !pending.available;
    const count = pending.cards || pending.files;
    button.disabled = saving || !count;
    button.classList.toggle("hasPending", count > 0);
    const label = saving ? "Saving…" : count ? "Save changes" : "All changes saved";
    button.innerHTML = `${count && !saving ? ICONS.save : ICONS.check}<span class="saveLabel">${label}</span>
        ${count ? `<span class="saveCount">${count.toLocaleString()}</span>` : ""}`;
    const what = pending.cards ? plural(pending.cards, "card") : plural(pending.files, "file");
    button.title = count
        ? `Commit ${what} with uncommitted changes to the collection's git repository`
        : "Every change is committed to the collection's git repository";
}

// Asks for the commit message before saving. It may be left blank.
function askSaveMessage() {
    if (saving) return;
    const what = pending.cards ? plural(pending.cards, "card") : plural(pending.files, "file");
    const dialog = document.getElementById("saveDialog");
    dialog.innerHTML = `
        <form onsubmit="event.preventDefault(); saveChanges(document.getElementById('saveMessage').value)">
            <h2 id="saveDialogTitle">Save changes to ${what}</h2>
            <label for="saveMessage">What changed?</label>
            <input id="saveMessage" type="text" maxlength="200" autocomplete="off" autofocus
                   placeholder="e.g. Cards from the weekend trade" aria-describedby="saveMessageHint">
            <p id="saveMessageHint" class="fieldHint muted">Becomes the commit message, with the list of changes below it.
               Leave it blank for an automatic one.</p>
            <div class="modalActions">
                <button type="button" class="btn" onclick="document.getElementById('saveDialog').close()">Cancel</button>
                <button type="submit" class="btn primary">Save changes</button>
            </div>
        </form>`;
    dialog.showModal();
}

async function saveChanges(message) {
    if (saving) return;
    document.getElementById("saveDialog").close();
    saving = true;
    updateSaveButton();
    try {
        const response = await fetch("/api/changes/save", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ message }),
        });
        const result = await response.json().catch(() => ({}));
        if (response.ok && result.success) {
            showToast(result.committed ? `Saved: ${result.message} (${result.sha})` : "Nothing to save.");
        } else {
            showToast(result.message ?? "Couldn't save the changes.", true);
        }
    } catch (e) {
        console.error("saveChanges() failed:", e);
        showToast("Couldn't save: is the server running?", true);
    }
    saving = false;
    await refreshChanges();
    // Redraw the page so its yellow dots and counts clear.
    if (!isModalOpen() && view !== "import") loadFromAddress();
}

function updateChangeBadge() {
    const badge = document.getElementById("changeBadge");
    if (!badge || !currentSet) return;
    badge.hidden = !isChanged(currentSet.name, currentCard);
}

async function loadCard() {
    updatePager();
    // Replace rather than push, so stepping through cards doesn't flood
    // the browser's Back history.
    history.replaceState(null, "", `#${currentSet.name}/${currentCard}`);
    const requested = `${currentSet.name}/${currentCard}`;
    const isStale = () => view !== "card" || requested !== `${currentSet.name}/${currentCard}`;
    try {
        const response = await fetch(`/data/${requested}.json`);
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        const data = await response.json();
        if (isStale()) return;   // the user already moved on
        currentCardData = data;
        currentPrices = null;
        render();
        loadPrices();
    } catch (e) {
        if (isStale()) return;
        console.error("loadCard() failed:", e);
        currentCardData = null;
        document.getElementById("viewer").innerHTML = `
            ${backLinks()}
            <div class="panel emptyState">
                <h2>Couldn't load card #${currentCard}</h2>
                <p class="muted">${esc(setLabel(currentSet.name))} has ${currentSet.count} cards.
                   The file may be missing or not valid JSON.</p>
            </div>
        `;
    }
}

// ---------- Price estimates ----------
// The server works them out (see prices.py). Totals use only prices already
// downloaded, so they come with the number of copies they cover.

const MARKETS = {
    tcgplayer: { label: "TCGplayer", currency: "USD", price: "market price" },
    cardmarket: { label: "Cardmarket", currency: "EUR", price: "price trend" },
};

const formatPrice = amount => new Intl.NumberFormat(undefined,
    { style: "currency", currency: MARKETS[priceMarket].currency }).format(amount);

// Fetches the open card's estimates, then shows them.
let priceRequest = 0;
async function loadPrices() {
    const request = ++priceRequest;
    currentPrices = null;
    if (!currentCardData.Collection.length) return;
    let result;
    try {
        const response = await fetch(`/api/prices/${encodeURIComponent(currentSet.name)}/${currentCard}`);
        result = await response.json();
        if (!response.ok) result = { error: result.message ?? `HTTP ${response.status}` };
    } catch (e) {
        console.error("loadPrices() failed:", e);
        result = { error: "Couldn't get prices. Restart the server if you just updated the app." };
    }
    if (request !== priceRequest || view !== "card" || !currentCardData) return;
    currentPrices = result;
    showPrices();
}

// Fills in the open card's values, leaving its buttons and market select in
// place so they keep the keyboard focus.
function showPrices() {
    const panel = document.querySelector(".collectionPanel");
    if (!panel) return;
    panel.querySelectorAll("td.c-val").forEach((cell, index) => { cell.innerHTML = priceCell(index); });
    const text = panel.querySelector(".priceNote > span");
    if (text && currentPrices?.copies) {
        text.innerHTML = priceNoteText();
    } else {
        panel.querySelector(".priceNote")?.remove();
        panel.insertAdjacentHTML("beforeend", priceNote());
    }
}

const countCopies = card => card.Collection.reduce((sum, item) => sum + (parseInt(item.quantity) || 0), 0);

// The Value cell of one copy: its worth, and how that was worked out.
function priceCell(index) {
    if (!currentPrices) return `<span class="faint">…</span>`;
    const estimate = currentPrices.copies?.[index]?.[priceMarket];
    if (estimate?.total === undefined) {
        return `<span class="faint" title="${esc(estimate?.reason ?? currentPrices.error ?? "No price")}">–</span>`;
    }
    if (estimate.manual) {
        const title = `Your value: ${formatPrice(estimate.each)} each`;
        return `<span title="${esc(title)}">${formatPrice(estimate.total)}</span><span class="priceBasis">my value</span>`;
    }
    const percent = Math.round(estimate.factor * 100);
    const title = `${MARKETS[priceMarket].label} ${estimate.basis}: ${formatPrice(estimate.price)}`
        + ` × ${percent}% for its condition = ${formatPrice(estimate.each)} each`;
    return `<span title="${esc(title)}">≈ ${formatPrice(estimate.total)}</span>
        <span class="priceBasis">${formatPrice(estimate.price)} × ${percent}%</span>`;
}

// Under the collection table: the total, which market it's from, and how old.
function priceNote() {
    if (!currentPrices) return "";
    if (currentPrices.error) return `<p class="priceNote muted">${esc(currentPrices.error)}</p>`;
    return `
        <div class="priceNote muted">
            <span>${priceNoteText()}</span>
            ${marketSelect()}
        </div>`;
}

function priceNoteText() {
    const estimates = currentPrices.copies.map(c => c[priceMarket]);
    const priced = estimates.filter(e => e.total !== undefined);
    const total = priced.reduce((sum, e) => sum + e.total, 0);
    const reasons = [...new Set(estimates.filter(e => e.reason).map(e => e.reason))];
    const sources = [
        priced.some(e => !e.manual) ? `the ${MARKETS[priceMarket].price} on ${
            new Date(currentPrices.fetched * 1000).toLocaleDateString()} scaled by condition` : "",
        priced.some(e => e.manual) ? "your own values" : "",
    ].filter(Boolean).join(" and ");
    return `${priced.length ? `Estimated value <strong>${formatPrice(total)}</strong>, from ${sources}.` : "No estimate."}
        ${reasons.map(r => `${esc(r)}.`).join(" ")}`;
}

const marketSelect = () => `
    <select aria-label="Market to take prices from" onchange="setPriceMarket(this.value)">
        ${Object.entries(MARKETS).map(([key, m]) =>
            `<option value="${key}" ${key === priceMarket ? "selected" : ""}>${m.label} (${m.currency})</option>`).join("")}
    </select>`;

function setPriceMarket(market) {
    priceMarket = market;
    localStorage.setItem("priceMarket", market);
    if (view === "card") showPrices();
    else loadFromAddress();
}

// Total estimated value of cards or sets: { total, priced }.
const sumValue = list => list.reduce((sum, c) => {
    const value = c.value?.[priceMarket];
    return { total: sum.total + (value?.total ?? 0), priced: sum.priced + (value?.priced ?? 0) };
}, { total: 0, priced: 0 });

const valueText = value => value?.priced
    ? `≈ ${formatPrice(value.total)}` : `<span class="faint">–</span>`;

// The home page's Estimated value panel, with the price update's progress.
let priceTimer = null;
let homeValue = null;        // { total, priced, copies } of the open home page
let homePricesFinished;      // when the last price update those totals include ended, or null
async function pollPrices() {
    clearTimeout(priceTimer);
    let update;
    try {
        const response = await fetch("/api/prices");
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        update = (await response.json()).update;
    } catch (e) {
        console.error("pollPrices() failed:", e);
        if (view === "home") schedulePricePoll(4000);
        return;
    }
    if (view !== "home") return;
    // (undefined: the server is older than this page, and doesn't say)
    if (!update.running && homePricesFinished !== undefined && (update.finished ?? null) !== homePricesFinished) {
        openHome();              // an update ended since the totals were added up
        return;
    }
    renderPricePanel(update);
    if (update.running) schedulePricePoll(1000);
}

function schedulePricePoll(delay) {
    clearTimeout(priceTimer);
    priceTimer = setTimeout(pollPrices, delay);
}

// Runs every second during an update, so the select and button are only made
// once: replacing them would drop the keyboard focus and close an open list.
function renderPricePanel(update) {
    const panel = document.getElementById("pricePanel");
    if (!panel || !homeValue) return;
    const problems = [
        update.unmatched ? `${plural(update.unmatched, "card")} not found on TCGdex` : "",
        update.failed ? `${plural(update.failed, "card")} couldn't be downloaded` : "",
    ].filter(Boolean).join(" · ");
    if (!panel.firstElementChild) panel.innerHTML = `
        <div class="priceSummary">
            <div>
                <span class="priceTotal">${valueText(homeValue)}</span>
                <div class="muted">${homeValue.priced} of ${homeValue.copies} copies valued, from market prices scaled by condition and your own values</div>
            </div>
            <div class="cacheControls">
                ${marketSelect()}
                <button id="priceButton"></button>
            </div>
        </div>
        <div id="priceProgress"></div>`;
    const button = document.getElementById("priceButton");
    if (button.dataset.running !== String(update.running)) {
        button.dataset.running = update.running;
        button.className = update.running ? "btn" : "btn primary";
        button.onclick = update.running ? stopPriceUpdate : startPriceUpdate;
        button.innerHTML = update.running
            ? `${ICONS.stop}<span>Stop</span>` : `${ICONS.download}<span>Update prices</span>`;
    }
    document.getElementById("priceProgress").innerHTML = `
        ${update.running ? `
            <div class="progress"><div style="width: ${percentOf(update.done, update.total)}%"></div></div>
            <p class="muted">Getting prices: ${update.done} / ${update.total} cards</p>` : ""}
        ${problems ? `<p class="muted">Last update: ${problems}</p>` : ""}`;
}

async function startPriceUpdate() {
    try {
        const response = await fetch("/api/prices/update", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ sets: "all" }),
        });
        const result = await response.json();
        if (!result.success) {
            showToast(result.message ?? "Couldn't update the prices.", true);
            return;
        }
    } catch (e) {
        showToast("Couldn't update the prices.", true);
        return;
    }
    pollPrices();
}

async function stopPriceUpdate() {
    try {
        await fetch("/api/prices/stop", { method: "POST" });
    } catch (e) {
        showToast("Couldn't stop the update.", true);
    }
}

// Above a card: back to its set, and back to the search it was opened from.
function backLinks() {
    const toSet = `<a class="backLink" href="#${esc(currentSet.name)}">${ICONS.prev}<span>All ${esc(setLabel(currentSet.name))} cards</span></a>`;
    if (!searchBackQuery) return toSet;
    return `
        <div class="backLinks">
            <a class="backLink" href="${esc(searchHref(searchBackQuery))}">${ICONS.search}<span>Results for “${esc(searchBackQuery)}”</span></a>
            ${toSet}
        </div>`;
}

function updatePager() {
    const label = setLabel(currentSet.name);
    document.getElementById("setTitle").textContent = label;
    document.getElementById("cardNumber").value = currentCard;
    document.getElementById("cardNumber").max = currentSet.count || "";
    document.getElementById("cardCount").textContent = currentSet.count ? `/ ${currentSet.count}` : "";
    document.getElementById("prevBtn").disabled = currentCard <= 1;
    document.getElementById("nextBtn").disabled = currentSet.count > 0 && currentCard >= currentSet.count;
    document.title = `${label} #${currentCard} · Collection Viewer`;
}

function previousCard() {
    if (currentCard > 1) {
        currentCard--;
        loadCard();
    }
}

function nextCard() {
    if (!currentSet.count || currentCard < currentSet.count) {
        currentCard++;
        loadCard();
    }
}

function goToCard(input) {
    let value = parseInt(input.value);
    if (Number.isNaN(value)) {
        input.value = currentCard;
        return;
    }
    value = Math.max(1, currentSet.count ? Math.min(value, currentSet.count) : value);
    if (value !== currentCard) {
        currentCard = value;
        loadCard();
    } else {
        input.value = currentCard;
    }
}

// ---------- Home page: all sets, and the picture cache ----------

let cacheTimer = null;
let cacheStatus = null;            // last /api/cache answer
let prefetchSizes = "low";         // "low", "high" or "both", from the select

async function openHome() {
    highlightSet("");
    setView("home");
    document.getElementById("setTitle").textContent = "Collection";
    document.title = "Collection Viewer";
    if (!sets.length && await showStartHere()) return;
    const stopLoading = showOverviewProgress();
    try {
        const response = await fetch("/api/overview");
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        if (view !== "home") return;
        homePricesFinished = data.prices_finished;
        renderHome(data.sets);
        pollCache();
        pollPrices();
    } catch (e) {
        console.error("openHome() failed:", e);
        document.getElementById("viewer").innerHTML = `
            <div class="panel emptyState"><h2>Couldn't load the overview</h2>
            <p class="muted">Restart the server if you just updated the app.</p></div>`;
    } finally {
        stopLoading();
    }
}

// Shows how far the server has got with reading the cards, until the returned
// function is called. The first time after a while can take several seconds.
function showOverviewProgress() {
    const viewer = document.getElementById("viewer");
    let timer = null, stopped = false;
    const update = async () => {
        let progress = { done: 0, total: 0 };
        try {
            const response = await fetch("/api/overview/progress");
            if (response.ok) progress = await response.json();
        } catch (e) { /* the overview request reports a server that's gone */ }
        if (stopped || view !== "home") return;
        if (!viewer.querySelector(".loadingPanel .progress")) {
            viewer.innerHTML = `
                <div class="panel loadingPanel">
                    <p class="muted">Loading your collection…</p>
                    <div class="progress" role="progressbar" aria-label="Loading your collection"><div style="width: 0"></div></div>
                </div>`;
        }
        if (progress.total) {
            const percent = percentOf(progress.done, progress.total);
            viewer.querySelector(".loadingPanel p").textContent =
                `Reading your collection: ${progress.done.toLocaleString()} / ${progress.total.toLocaleString()} cards`;
            viewer.querySelector(".progress").setAttribute("aria-valuenow", percent);
            viewer.querySelector(".progress > div").style.width = `${percent}%`;
        }
        timer = setTimeout(update, 300);
    };
    // Another page's content stays up for a moment, so a quick load doesn't
    // flash. An open home page being refreshed stays until it's replaced.
    if (!document.getElementById("pricePanel")) {
        timer = setTimeout(update, viewer.querySelector(".loadingPanel") ? 200 : 1000);
    }
    return () => { stopped = true; clearTimeout(timer); };
}

// With no sets to show: a pointer to Settings (no collection yet) or to Set
// selection (an empty one). Returns false if there are sets after all.
async function showStartHere() {
    try {
        dataInfo = await (await fetch("/api/data")).json();
    } catch (e) {
        console.error("showStartHere() failed:", e);
        return false;
    }
    if (view !== "home") return true;
    const viewer = document.getElementById("viewer");
    if (!dataInfo.configured) {
        viewer.innerHTML = `
            <div class="panel emptyState startHere">
                <h2>No collection yet</h2>
                <p class="muted">Your card data lives in its own folder, tracked with git and kept apart
                   from this app. Create a new collection, or connect one you already have.</p>
                <p><a class="btn primary" href="#settings">${ICONS.folder}<span>Set up collection data</span></a></p>
            </div>`;
        return true;
    }
    if (!sets.length) {
        viewer.innerHTML = `
            <div class="panel emptyState startHere">
                <h2>Your collection is empty</h2>
                <p class="muted">Pick the sets you collect, and they'll appear in the sidebar with no copies owned.</p>
                <p><a class="btn primary" href="#set-import">${ICONS.grid}<span>Set selection</span></a></p>
            </div>`;
        return true;
    }
    return false;
}

const sumCounts = (list, field) => {
    const totals = {};
    list.forEach(s => Object.entries(s[field] ?? {}).forEach(([k, n]) => {
        totals[k] = (totals[k] ?? 0) + n;
    }));
    return totals;
};

const orderedKeys = (totals, order) => [
    ...order.filter(k => k in totals),
    ...Object.keys(totals).filter(k => !order.includes(k)).sort(),
];

const percentOf = (part, whole) => whole ? Math.round(part / whole * 100) : 0;

function renderHome(setTotals) {
    const cards = setTotals.reduce((n, s) => n + s.cards, 0);
    const owned = setTotals.reduce((n, s) => n + s.owned, 0);
    const copies = setTotals.reduce((n, s) => n + s.copies, 0);
    const changed = setTotals.reduce((n, s) => n + s.changed, 0);
    const versionTotals = sumCounts(setTotals, "versions");
    const languageTotals = sumCounts(setTotals, "languages");
    homeValue = { ...sumValue(setTotals), copies };
    const versions = orderedKeys(versionTotals, VERSION_ORDER);
    const languages = orderedKeys(languageTotals, LANGUAGE_ORDER);
    const percent = percentOf(owned, cards);

    const stat = (label, value, extra = "") =>
        `<div class="stat ${extra}"><span class="statValue">${value}</span><span class="statLabel">${label}</span></div>`;

    const rows = setTotals.map(s => {
        const p = percentOf(s.owned, s.cards);
        return `
            <tr class="${s.owned ? "" : "unowned"}" onclick="location.hash='#${esc(s.name)}'">
                <td class="nameCell">
                    <a href="#${esc(s.name)}" onclick="event.stopPropagation()">${esc(setLabel(s.name))}</a>
                    ${s.changed ? `<span class="dot" title="${s.changed} uncommitted"></span>` : ""}
                </td>
                <td class="ownedCell">
                    <span class="ownedText">${s.owned}<span class="muted"> / ${s.cards}</span></span>
                    <span class="miniBar ${p === 100 ? "complete" : ""}" title="${p}% owned"><span style="width: ${p}%"></span></span>
                </td>
                <td class="num">${p}%</td>
                <td class="num copiesCell">${s.copies || `<span class="faint">–</span>`}</td>
                <td class="num">${valueText(s.value?.[priceMarket])}</td>
                ${versions.map(v => `<td class="num hideNarrow">${s.versions[v]
                    ? `<span class="vcard ${versionClass(v)}">${s.versions[v]}</span>`
                    : `<span class="faint">–</span>`}</td>`).join("")}
                <td class="hideNarrow"><span class="langCounts">${orderedLanguages(Object.keys(s.languages))
                    .map(l => `<span class="langCount">${flagIcon(l, "inline")}${s.languages[l]}</span>`).join("")}</span></td>
            </tr>`;
    }).join("");

    document.getElementById("viewer").innerHTML = `
        <div class="setHeader">
            <div>
                <h1>Collection</h1>
                <div class="subtitle">${owned} of ${cards} cards owned across ${setTotals.length} sets · ${copies} copies</div>
            </div>
        </div>

        <div class="progress" title="${percent}% of all cards owned"><div style="width: ${percent}%"></div></div>

        <div class="statRow">
            ${stat("Owned", `${owned}<span class="muted"> / ${cards}</span>`)}
            ${stat("Complete", `${percent}%`)}
            ${stat("Copies", copies)}
            ${versions.map(v => stat(
                `<span class="vcard ${versionClass(v)} swatch"></span>${esc(optionLabel("version", v))}`,
                versionTotals[v])).join("")}
            ${languages.map(l => stat(`${flagIcon(l, "inline")}${esc(l)}`, languageTotals[l])).join("")}
            ${changed ? stat("Uncommitted", `<span class="dot"></span>${changed}`, "statChanged") : ""}
        </div>

        <h2 class="sectionTitle">Estimated value</h2>
        <div id="pricePanel" class="panel"></div>

        <h2 class="sectionTitle">Sets</h2>
        <div class="panel setListPanel">
            <div class="tableScroll">
                <table class="dataTable setTable homeTable">
                    <thead>
                        <tr>
                            <th>Set</th>
                            <th>Owned</th>
                            <th class="num">%</th>
                            <th class="num">Copies</th>
                            <th class="num">Value</th>
                            ${versions.map(v => `<th class="num hideNarrow"><span class="vcard ${versionClass(v)} swatch"></span>${esc(optionLabel("version", v))}</th>`).join("")}
                            <th class="hideNarrow">Languages</th>
                        </tr>
                    </thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
        </div>

        <h2 class="sectionTitle">Picture cache</h2>
        <div id="cachePanel" class="panel cachePanel"><p class="muted">Checking the cache…</p></div>
    `;
    window.scrollTo(0, 0);
}

// Ask the server for the cache's state; again in 1 s while a download runs,
// else every 4 s, until the user leaves the home page.
async function pollCache() {
    clearTimeout(cacheTimer);
    try {
        const response = await fetch("/api/cache");
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        cacheStatus = await response.json();
        if (view !== "home") return;
        renderCachePanel();
    } catch (e) {
        if (view !== "home") return;
        console.error("pollCache() failed:", e);
        const panel = document.getElementById("cachePanel");
        if (panel) panel.innerHTML = `<p class="errorText">Couldn't read the cache status. Restart the server if you just updated the app.</p>`;
    }
    cacheTimer = setTimeout(pollCache, cacheStatus?.prefetch?.running ? 1000 : 4000);
}

function stopCachePolling() {
    clearTimeout(cacheTimer);
    cacheTimer = null;
}

const formatBytes = n => n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB`
    : n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`;

const formatTime = seconds => new Date(seconds * 1000)
    .toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

function formatDuration(seconds) {
    seconds = Math.round(seconds);
    return seconds >= 60 ? `${Math.floor(seconds / 60)}m ${seconds % 60}s` : `${seconds}s`;
}

const SIZE_LABELS = { low: "thumbnail", high: "full-size" };

function renderCachePanel() {
    const panel = document.getElementById("cachePanel");
    if (!panel || !cacheStatus) return;
    const { sets: cacheSets, session, recent, prefetch } = cacheStatus;
    const onTcgdex = cacheSets.filter(s => s.tcgdex);
    const known = onTcgdex.filter(s => s.available !== null);
    const available = known.reduce((n, s) => n + s.available, 0);
    const low = cacheSets.reduce((n, s) => n + s.cached.low, 0);
    const high = cacheSets.reduce((n, s) => n + s.cached.high, 0);
    const disk = cacheSets.reduce((n, s) => n + s.bytes, 0);
    const unknownSets = onTcgdex.length - known.length;
    const running = !!prefetch.running;

    const bar = (part, whole, extra = "") => {
        const p = whole ? Math.min(100, part / whole * 100) : 0;
        return `<span class="miniBar ${extra} ${whole && part >= whole ? "complete" : ""}"><span style="width: ${p}%"></span></span>`;
    };

    // The running (or last) prefetch job.
    let job = "";
    if (prefetch.started) {
        const elapsed = (prefetch.finished ?? Date.now() / 1000) - prefetch.started;
        const p = percentOf(prefetch.done, prefetch.total);
        const state = running
            ? `Downloading${prefetch.current ? ` · ${esc(setLabel(prefetch.current))}` : "…"}`
            : prefetch.cancelled ? "Stopped" : "Finished";
        job = `
            <div class="prefetchJob ${running ? "running" : ""}">
                <div class="prefetchHead">
                    <strong>${state}</strong>
                    <span class="muted">${prefetch.done} / ${prefetch.total} · ${p}% · ${formatDuration(elapsed)}</span>
                </div>
                <div class="progress"><div style="width: ${p}%"></div></div>
                <div class="prefetchCounts muted">
                    ${prefetch.downloaded} downloaded · ${prefetch.skipped} already cached
                    ${prefetch.failed ? ` · <span class="errorText">${prefetch.failed} failed</span>` : ""}
                    ${prefetch.error ? ` · <span class="errorText">${esc(prefetch.error)}</span>` : ""}
                </div>
            </div>`;
    }

    const setRows = cacheSets.map(s => {
        let thumbs, full;
        if (!s.tcgdex) {
            thumbs = `<span class="muted">Not on TCGdex</span>`;
            full = "";
        } else if (s.available === null) {
            thumbs = `<span class="muted" title="The set's card list hasn't been fetched from TCGdex yet, so the number of pictures is unknown">${
                s.cached.low ? `${s.cached.low} cached · ` : ""}Not checked yet</span>`;
            full = s.cached.high ? `${s.cached.high}` : `<span class="faint">–</span>`;
        } else {
            thumbs = `${bar(s.cached.low, s.available)}<span class="cacheCount">${s.cached.low} / ${s.available}</span>`;
            full = `${bar(s.cached.high, s.available, "thin")}<span class="cacheCount">${s.cached.high} / ${s.available}</span>`;
        }
        return `
            <tr>
                <td class="nameCell"><a href="#${esc(s.name)}">${esc(setLabel(s.name))}</a></td>
                <td class="cacheCell">${thumbs}</td>
                <td class="cacheCell hideNarrow">${full}</td>
                <td class="num hideNarrow">${s.bytes ? formatBytes(s.bytes) : `<span class="faint">–</span>`}</td>
                <td class="num">${s.tcgdex ? `
                    <button class="iconBtn small" title="Download ${esc(setLabel(s.name))}'s pictures"
                            aria-label="Download ${esc(setLabel(s.name))}'s pictures"
                            onclick="startPrefetch(['${esc(s.name)}'])" ${running ? "disabled" : ""}>${ICONS.download}</button>` : ""}
                </td>
            </tr>`;
    }).join("");

    const recentRows = recent.slice(0, 12).map(r => `
        <li class="${r.error ? "failed" : ""}">
            <span class="recentTime">${formatTime(r.time)}</span>
            <a href="#${esc(r.set)}/${r.card}">${esc(setLabel(r.set))} #${r.card}</a>
            <span class="recentName">${esc(r.name ?? "")}</span>
            <span class="recentSize">${SIZE_LABELS[r.size] ?? esc(r.size)}</span>
            <span class="recentInfo">${r.error ? `<span class="errorText">${esc(r.error)}</span>`
                : `${formatBytes(r.bytes)} · ${Math.round(r.seconds * 1000)} ms`}</span>
        </li>`).join("");

    const sizeOption = (value, label) =>
        `<option value="${value}" ${prefetchSizes === value ? "selected" : ""}>${label}</option>`;

    const html = `
        <div class="cacheSummary">
            <div class="cacheStats">
                <span><strong>${low}</strong> / ${unknownSets ? `${available}+` : available} thumbnails</span>
                <span><strong>${high}</strong> full-size</span>
                <span><strong>${formatBytes(disk)}</strong> on disk</span>
                <span title="Since the server started">This session: <strong>${session.downloads}</strong> downloaded (${formatBytes(session.bytes)})${
                    session.failures ? `, <span class="errorText">${session.failures} failed</span>` : ""}</span>
            </div>
            <div class="cacheControls">
                <select id="prefetchSizes" aria-label="Pictures to download"
                        onchange="prefetchSizes = this.value" ${running ? "disabled" : ""}>
                    ${sizeOption("low", "Thumbnails")}
                    ${sizeOption("high", "Full-size")}
                    ${sizeOption("both", "Both")}
                </select>
                ${running
                    ? `<button class="btn" onclick="stopPrefetch()">${ICONS.stop}<span>Stop</span></button>`
                    : `<button class="btn primary" onclick="startPrefetch('all')">${ICONS.download}<span>Download all sets</span></button>`}
            </div>
        </div>
        ${unknownSets ? `<p class="muted cacheNote">${unknownSets} set${unknownSets === 1 ? "'s" : "s'"} card lists aren't downloaded yet, so their totals are unknown. Opening a picture, or downloading, fetches them.</p>` : ""}
        ${job}
        <div class="cacheColumns">
            <div class="tableScroll">
                <table class="dataTable setTable cacheTable">
                    <thead><tr>
                        <th>Set</th><th>Thumbnails</th><th class="hideNarrow">Full-size</th>
                        <th class="num hideNarrow">Size</th><th></th>
                    </tr></thead>
                    <tbody>${setRows}</tbody>
                </table>
            </div>
            <div class="recentDownloads">
                <h3>Recent downloads</h3>
                ${recentRows ? `<ul>${recentRows}</ul>` : `<p class="muted">Nothing downloaded since the server started.</p>`}
            </div>
        </div>`;

    // Skip identical updates, so buttons aren't replaced under the pointer.
    if (panel.dataset.html !== html) {
        panel.innerHTML = html;
        panel.dataset.html = html;
    }
}

async function startPrefetch(setNames) {
    const sizes = prefetchSizes === "both" ? ["low", "high"] : [prefetchSizes];
    try {
        const response = await fetch("/api/cache/prefetch", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ sets: setNames, sizes }),
        });
        const result = await response.json();
        if (!result.success) showToast(result.message ?? "Couldn't start the download.", true);
    } catch (e) {
        showToast("Couldn't start the download.", true);
    }
    pollCache();
}

async function stopPrefetch() {
    try {
        await fetch("/api/cache/stop", { method: "POST" });
    } catch (e) {
        showToast("Couldn't stop the download.", true);
    }
    pollCache();
}

// ---------- Settings page ----------

async function openSettings() {
    highlightSet(null);
    setView("settings");
    document.getElementById("setTitle").textContent = "Settings";
    document.title = "Settings · Collection Viewer";
    if (!dataInfo) {
        document.getElementById("viewer").innerHTML =
            `<div class="panel emptyState"><p class="muted">Loading settings…</p></div>`;
    }
    try {
        const response = await fetch("/api/data");
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        dataInfo = await response.json();
    } catch (e) {
        console.error("openSettings() failed:", e);
        dataInfo = null;
    }
    if (view !== "settings") return;
    renderSettings();
    window.scrollTo(0, 0);
}

function renderSettings() {
    const d = dataInfo;
    const ready = d?.configured;
    document.getElementById("viewer").innerHTML = `
        <div class="setHeader"><h1>Settings</h1></div>
        <div class="settingsPage">
            ${d ? dataPanel(d) : `<section class="panel"><h2>Collection data</h2>
                <p class="muted">Couldn't ask the server about the collection. Restart it if you just updated the app.</p></section>`}
            <section class="panel settingsRow">
                <div>
                    <h2>Sets</h2>
                    <p class="muted">${ready ? `${plural(sets.length, "set")} in your collection. ` : ""}Browse every
                       Pokémon TCG set and import more.</p>
                </div>
                ${ready
                    ? `<a class="btn primary" href="#set-import">${ICONS.grid}<span>Set selection</span></a>`
                    : `<button class="btn" disabled title="Set up the collection data first">${ICONS.grid}<span>Set selection</span></button>`}
            </section>
            <section class="panel settingsRow">
                <div>
                    <h2>Audit log</h2>
                    <p class="muted">Every change made through the app: copies added, edited or removed,
                       sets imported, and each Save changes.</p>
                </div>
                <a class="btn" href="#audit-log">${ICONS.history}<span>Audit log</span></a>
            </section>
        </div>`;
}

// Where the collection lives and how it's tracked; or, with none yet, the
// forms to create or connect one.
function dataPanel(d) {
    if (!d.configured) {
        const problem = d.path
            ? `<p class="dataWarning">The data folder in your settings, <code>${esc(d.path)}</code>,
                ${d.exists ? "doesn't hold a collection" : "doesn't exist any more"}. Create or connect one below.</p>`
            : "";
        return `
            <section class="panel dataPanel">
                <h2>Collection data</h2>
                <p class="muted">Your cards live in their own folder, kept apart from this app and tracked with
                   git, so every change is recorded and you can back it up to a private remote.
                   Start a new collection, or connect one you already have.</p>
                ${problem}
                ${gitMissing(d)}
                ${dataForms(d)}
            </section>`;
    }
    const g = d.git;
    const head = g.head
        ? `last saved ${esc(formatWhen(g.head.time))}: “${esc(g.head.subject)}” <code>${esc(g.head.sha)}</code>`
        : "nothing saved yet";
    const pendingText = d.pending.files
        ? `<span class="dot"></span> ${d.pending.cards ? plural(d.pending.cards, "card") : plural(d.pending.files, "file")}
           with uncommitted changes. Press <strong>Save changes</strong> at the top of the sidebar to commit them.`
        : `${ICONS.check} Everything is saved.`;
    return `
        <section class="panel dataPanel">
            <div class="panelHeader"><h2>Collection data</h2></div>
            <dl class="dataFacts">
                <dt>Location</dt>
                <dd class="pathRow">
                    <code class="pathText">${esc(d.path)}</code>
                    <button class="iconBtn small" onclick="copyText(dataInfo.path, 'Location copied')"
                            title="Copy the folder path" aria-label="Copy the folder path">${ICONS.copy}</button>
                </dd>
                <dt>Changes</dt>
                <dd class="pendingRow">${pendingText}</dd>
                <dt>Version control</dt>
                <dd>${g.repo
                    ? `git, branch <code>${esc(g.branch ?? "?")}</code> · ${head}`
                    : `<span class="dataWarning">Not tracked by git${g.error ? `: ${esc(g.error)}` : ""}.</span>
                       Connect the folder again below to start tracking it.`}</dd>
                <dt>Cloud backup</dt>
                <dd>${remoteText(d)}</dd>
            </dl>
            ${d.source === "env"
                ? `<p class="muted dataNote">Set by the <code>${esc(d.env_var)}</code> environment variable.
                   Change it there and restart the server to use a different folder.</p>`
                : `<details class="changeData">
                       <summary>Use a different collection</summary>
                       ${gitMissing(d)}
                       ${dataForms(d)}
                   </details>`}
        </section>`;
}

function remoteText(d) {
    const g = d.git;
    if (!g.repo) return `<span class="muted">Needs git tracking first.</span>`;
    if (g.remote) {
        const unpushed = g.unpushed === null
            ? `<span class="muted">Not pushed yet: run <code>git push -u ${esc(g.remote.name)} ${esc(g.branch ?? "main")}</code> in the folder.</span>`
            : g.unpushed
                ? `<span class="dataWarning">${plural(g.unpushed, "save")} not pushed yet.</span>
                   Run <code>git push</code> in the folder to update the remote.`
                : `<span class="muted">Up to date with the remote.</span>`;
        return `<code>${esc(g.remote.url)}</code><br>${unpushed}`;
    }
    const folder = d.path.includes(" ") ? `"${d.path}"` : d.path;
    return `
        Local only: the history stays on this computer.
        <details class="remoteHelp">
            <summary>Back it up to a private remote</summary>
            <p>Create an empty <strong>private</strong> repository (on GitHub, GitLab or similar, with no
               README), then run:</p>
            <pre>cd ${esc(folder)}
git remote add origin &lt;your repository's URL&gt;
git push -u origin ${esc(g.branch ?? "main")}</pre>
            <p class="muted">Save changes commits on this computer. Run <code>git push</code> in the folder
               whenever you want the remote brought up to date.</p>
        </details>`;
}

function gitMissing(d) {
    return d.git.available ? "" : `<p class="dataWarning">${esc(d.git.error ?? "git isn't available.")}</p>`;
}

function dataForms(d) {
    const suggestNew = d.default_exists ? "" : d.default;
    const suggestExisting = d.default_exists && d.default !== d.path ? d.default : "";
    const field = (value, placeholder) => `
        <input name="path" type="text" value="${esc(value)}" placeholder="${esc(placeholder)}"
               spellcheck="false" autocomplete="off" aria-label="Folder path">`;
    return `
        <div class="dataForms">
            <form class="dataForm" onsubmit="event.preventDefault(); changeDataFolder('init', this)">
                <h3>Start a new collection</h3>
                <p class="muted">Creates the folder with an empty collection and starts tracking it with git.
                   Then add sets from Set selection.</p>
                ${field(suggestNew, d.default)}
                <p class="formError" hidden></p>
                <button class="btn primary" type="submit">${ICONS.plus}<span>Initialize</span></button>
            </form>
            <form class="dataForm" onsubmit="event.preventDefault(); changeDataFolder('connect', this)">
                <h3>Use an existing collection</h3>
                <p class="muted">A folder this app made before, such as a clone of your private collection
                   repository.${suggestExisting ? " One was found next to the app." : ""}</p>
                ${field(suggestExisting, d.default)}
                <p class="formError" hidden></p>
                <button class="btn" type="submit">${ICONS.folder}<span>Connect</span></button>
            </form>
        </div>`;
}

async function changeDataFolder(action, form) {
    const error = form.querySelector(".formError");
    const button = form.querySelector("button");
    error.hidden = true;
    button.disabled = true;
    try {
        const response = await fetch(`/api/data/${action}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ path: form.elements.path.value }),
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok || !result.success) {
            throw new Error(result.message ?? `The server answered HTTP ${response.status}.`);
        }
        dataInfo = result.data;
        showToast(action === "init" ? "New collection created" : "Collection connected");
        await loadSets();
        await refreshChanges();
        if (view === "settings") renderSettings();
    } catch (e) {
        error.textContent = e.message === "Failed to fetch" ? "Couldn't reach the server: is it running?" : e.message;
        error.hidden = false;
        button.disabled = false;
    }
}

async function copyText(text, message) {
    try {
        await navigator.clipboard.writeText(text);
        showToast(message);
    } catch (e) {
        showToast("Couldn't copy: select the text and copy it instead.", true);
    }
}

// "today 14:05", "yesterday 09:12", or a date and time.
function formatWhen(iso) {
    const when = new Date(iso);
    if (Number.isNaN(when.getTime())) return iso ?? "";
    const time = when.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const day = new Date(when).setHours(0, 0, 0, 0);
    const today = new Date().setHours(0, 0, 0, 0);
    if (day === today) return `today ${time}`;
    if (today - day === 86400000) return `yesterday ${time}`;
    return `${when.toLocaleDateString([], { year: "numeric", month: "short", day: "numeric" })} ${time}`;
}

// ---------- Audit log page ----------
// Every change made through the app, newest first, from the collection's
// audit-log.jsonl. Entries made since the last Save changes are marked.

const AUDIT_PAGE = 100;
const AUDIT_ACTIONS = {
    card:    "Card",
    import:  "Import",
    save:    "Save",
    init:    "Created",
    connect: "Connected",
};
const AUDIT_FILTERS = [["", "All"], ["card", "Card edits"], ["import", "Imports"], ["save", "Saves"]];
const audit = { entries: [], total: 0, pending: 0, action: "" };

async function openAuditLog() {
    highlightSet(null);
    setView("audit");
    document.getElementById("setTitle").textContent = "Audit log";
    document.title = "Audit log · Collection Viewer";
    document.getElementById("viewer").innerHTML = `
        <a class="backLink" href="#settings">${ICONS.prev}<span>Settings</span></a>
        <div class="setHeader">
            <div>
                <h1>Audit log</h1>
                <div class="subtitle" id="auditSubtitle">Loading…</div>
            </div>
        </div>
        <div class="segmented auditFilters" role="group" aria-label="Show">
            ${AUDIT_FILTERS.map(([key, label]) => `
                <button data-action="${key}" onclick="setAuditFilter('${key}')"
                        class="${audit.action === key ? "active" : ""}">${label}</button>`).join("")}
        </div>
        <div id="auditList"></div>`;
    window.scrollTo(0, 0);
    await loadAudit();
}

function setAuditFilter(action) {
    audit.action = action;
    document.querySelectorAll(".auditFilters button").forEach(b =>
        b.classList.toggle("active", b.dataset.action === action));
    loadAudit();
}

async function loadAudit(more = false) {
    const offset = more ? audit.entries.length : 0;
    try {
        const response = await fetch(`/api/audit?limit=${AUDIT_PAGE}&offset=${offset}` +
            `&action=${encodeURIComponent(audit.action)}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const result = await response.json();
        if (view !== "audit") return;
        audit.entries = more ? [...audit.entries, ...result.entries] : result.entries;
        audit.total = result.total;
        audit.pending = result.pending;
        renderAudit();
    } catch (e) {
        console.error("loadAudit() failed:", e);
        if (view !== "audit") return;
        document.getElementById("auditList").innerHTML = `
            <div class="panel emptyState"><h2>Couldn't load the audit log</h2>
            <p class="muted">Restart the server if you just updated the app.</p></div>`;
    }
}

function renderAudit() {
    document.getElementById("auditSubtitle").innerHTML = `${plural(audit.total, "entry").replace(/entrys$/, "entries")}`
        + (audit.pending ? ` · <span class="dot"></span> ${audit.pending.toLocaleString()} not saved yet` : "");
    const list = document.getElementById("auditList");
    if (!audit.entries.length) {
        list.innerHTML = `<div class="panel emptyState"><h2>Nothing here yet</h2>
            <p class="muted">${dataInfo && !dataInfo.configured
                ? "There's no collection yet: set one up in Settings."
                : "Changes appear here as you make them."}</p></div>`;
        return;
    }
    let lastDay = null;
    const rows = audit.entries.map(e => {
        const when = new Date(e.time);
        const day = Number.isNaN(when.getTime()) ? "" :
            when.toLocaleDateString([], { weekday: "long", year: "numeric", month: "long", day: "numeric" });
        const dayRow = day !== lastDay
            ? `<tr class="auditDay"><th colspan="4">${esc(day || "Unknown date")}</th></tr>` : "";
        lastDay = day;
        const time = Number.isNaN(when.getTime()) ? "" :
            when.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
        const link = e.action === "card" && e.set && e.card && sets.some(s => s.name === e.set)
            ? `<a class="auditLink" href="${cardHref(e.set, e.card)}">${esc(e.summary)}</a>`
            : e.action === "import" && e.set && sets.some(s => s.name === e.set)
                ? `<a class="auditLink" href="#${esc(e.set)}">${esc(e.summary)}</a>`
                : esc(e.summary);
        return `${dayRow}
            <tr class="${e.saved ? "" : "unsaved"}">
                <td class="auditTime">${esc(time)}</td>
                <td><span class="auditAction a-${esc(e.action)}">${esc(AUDIT_ACTIONS[e.action] ?? e.action)}</span></td>
                <td class="auditSummary">${link}</td>
                <td class="auditState">${e.saved
                    ? `<span class="muted" title="Committed to the collection's git repository">Saved</span>`
                    : `<span class="unsavedTag" title="Press Save changes to commit it"><span class="dot"></span>Not saved</span>`}</td>
            </tr>`;
    }).join("");
    const more = audit.entries.length < audit.total
        ? `<p class="auditMore"><button class="btn" onclick="loadAudit(true)">Show older entries</button>
           <span class="muted">${audit.entries.length.toLocaleString()} of ${audit.total.toLocaleString()}</span></p>`
        : "";
    list.innerHTML = `
        <div class="panel auditPanel">
            <div class="tableScroll">
                <table class="dataTable auditTable">
                    <thead><tr><th>Time</th><th>What</th><th>Change</th><th>Status</th></tr></thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
        </div>
        ${more}`;
}

// ---------- Set selection page (import more sets) ----------
// Every set on TCGdex as a checkable tile, grouped by series. Sets already in
// the collection are checked and locked; checking others and pressing Import
// (then confirming) has the server add them with nothing owned.

let catalog = null;                // [{ id, name, series, digital, released, symbol, cards, total, folder }]
const importSelected = new Set();  // TCGdex ids checked for import
let importState = { running: false };
let importTimer = null;
const importFilter = {
    search: "",
    status: "all",       // all | new | imported
    after: "",           // years, "" for any; both leave out the year itself
    before: "",
};

const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
const isImportable = s => !s.folder && s.cards > 0;
const selectedSets = () => (catalog ?? []).filter(s => importSelected.has(s.id));

async function openSetImport() {
    highlightSet(null);
    setView("import");
    document.getElementById("setTitle").textContent = "Set selection";
    document.title = "Set selection · Collection Viewer";
    document.getElementById("viewer").innerHTML =
        `<div class="panel emptyState"><p class="muted">Loading the list of sets…</p></div>`;
    try {
        await loadCatalog();
        if (view === "import") renderSetImport();
    } catch (e) {
        console.error("openSetImport() failed:", e);
        if (view !== "import") return;
        document.getElementById("viewer").innerHTML = `
            <a class="backLink" href="#settings">${ICONS.prev}<span>Settings</span></a>
            <div class="panel emptyState"><h2>Couldn't load the list of sets</h2>
            <p class="muted">${esc(e.message)}</p>
            <p><button class="btn" onclick="openSetImport()">Try again</button></p></div>`;
    }
}

async function loadCatalog() {
    const response = await fetch("/api/catalog");
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
        throw new Error(result.message ?? "Restart the server if you just updated the app.");
    }
    catalog = result.sets;
    // Drop anything that can't be imported any more (e.g. it just was).
    const importable = new Set(catalog.filter(isImportable).map(s => s.id));
    [...importSelected].forEach(id => { if (!importable.has(id)) importSelected.delete(id); });
}

function renderSetImport() {
    const imported = catalog.filter(s => s.folder).length;
    const statusButton = (key, label, count) => `
        <button data-status="${key}" onclick="setImportStatus('${key}')">${label}
            <span class="filterCount">${count}</span></button>`;
    document.getElementById("viewer").innerHTML = `
        <a class="backLink" href="#settings">${ICONS.prev}<span>Settings</span></a>
        <div class="setHeader">
            <div>
                <h1>Set selection</h1>
                <div class="subtitle">Check the sets to add. They start with no copies owned.</div>
            </div>
        </div>
        <div id="importStatus"></div>
        <div class="filterBar">
            <div class="segmented" role="group" aria-label="Show">
                ${statusButton("all", "All", catalog.length)}
                ${statusButton("new", "Not imported", catalog.length - imported)}
                ${statusButton("imported", "Imported", imported)}
            </div>
            ${yearSelect("after", "Released after")}
            ${yearSelect("before", "Released before")}
            <input id="cardSearch" type="search" placeholder="Search sets" value="${esc(importFilter.search)}"
                   oninput="importFilter.search = this.value; renderCatalog()"
                   aria-label="Search sets by name, series or year">
        </div>
        <div id="catalog"></div>
        <div class="importBar">
            <span id="importSummary"></span>
            <button id="importClear" class="linkBtn" onclick="clearImportSelection()">Clear</button>
            <button id="importBtn" class="btn primary" onclick="confirmImport()">${ICONS.download}<span></span></button>
        </div>`;
    renderCatalog();
    renderImportStatus();
    window.scrollTo(0, 0);
}

const releaseYear = s => s.released?.slice(0, 4) ?? "";

// A "Released after / before" dropdown of the years that have sets.
function yearSelect(key, label) {
    const years = [...new Set(catalog.map(releaseYear).filter(Boolean))].sort();
    return `
        <label class="yearFilter">
            <span>${label}</span>
            <select onchange="importFilter.${key} = this.value; renderCatalog()">
                <option value="">Any year</option>
                ${years.map(y => `<option ${importFilter[key] === y ? "selected" : ""}>${y}</option>`).join("")}
            </select>
        </label>`;
}

// The tiles, grouped by series in order of each series' first set, with the
// odds and ends and the digital-only sets last.
function renderCatalog() {
    const q = importFilter.search.trim().toLowerCase();
    const shown = catalog.filter(s =>
        (importFilter.status === "all" || (importFilter.status === "imported") === !!s.folder)
        && (!importFilter.after || releaseYear(s) > importFilter.after)
        // Sets without a known date match neither year filter.
        && (!importFilter.before || (releaseYear(s) && releaseYear(s) < importFilter.before))
        && (!q || `${s.name} ${s.series} ${s.released ?? ""}`.toLowerCase().includes(q)));
    document.querySelectorAll(".filterBar button[data-status]").forEach(button => {
        const active = button.dataset.status === importFilter.status;
        button.classList.toggle("active", active);
        button.setAttribute("aria-pressed", active);
    });

    const groups = new Map();
    shown.forEach(s => groups.set(s.series, [...(groups.get(s.series) ?? []), s]));
    const rank = ([series, list]) =>
        list[0].digital ? 2 : ["Miscellaneous", "Other"].includes(series) ? 1 : 0;
    const ordered = [...groups].sort((a, b) => rank(a) - rank(b));   // stable: keeps date order

    document.getElementById("catalog").innerHTML = ordered.map(([series, list]) => `
        <section class="seriesGroup">
            <div class="seriesHead">
                <h2>${esc(series)}</h2>
                ${list[0].digital ? `<span class="muted">Digital only: no physical cards</span>` : ""}
                ${list.some(isImportable) ? `<button class="linkBtn" onclick="toggleSeries(this)"></button>` : ""}
            </div>
            <div class="setPicker">${list.map(setPickTile).join("")}</div>
        </section>`).join("")
        || `<div class="panel emptyState"><h2>No sets match</h2>
            <p class="muted">Try a different filter or search.</p></div>`;
    updateImportSelection();
}

function setPickTile(s) {
    const partial = s.cards > 0 && s.cards < s.total;
    const count = !s.cards ? "No card list on TCGdex"
        : partial ? `${s.cards} of ${plural(s.total, "card")}` : plural(s.cards, "card");
    const title = s.folder ? `${s.name} is in your collection`
        : !s.cards ? "TCGdex has no card list for this set, so it can't be imported"
        : partial ? `TCGdex lists only ${s.cards} of this set's ${s.total} cards` : s.name;
    const state = s.folder ? "imported" : s.cards ? "" : "unavailable";
    return `
        <label class="pickTile ${state}" title="${esc(title)}">
            <input type="checkbox" value="${esc(s.id)}" ${s.folder ? "checked" : ""} ${state ? "disabled" : ""}
                   onchange="toggleImportSet(this)">
            <span class="setSymbolSlot">${s.symbol
                ? `<img class="setSymbol" src="/api/catalog/symbol/${encodeURIComponent(s.id)}" alt=""
                        loading="lazy" onerror="this.remove()">` : ""}</span>
            <span class="pickText">
                <span class="pickName">${esc(s.name)}</span>
                <span class="pickInfo">${[s.released?.slice(0, 4), count].filter(Boolean).map(esc).join(" · ")}${
                    s.folder ? ` · <span class="pickBadge">Imported</span>` : ""}</span>
            </span>
        </label>`;
}

function toggleImportSet(input) {
    if (input.checked) importSelected.add(input.value);
    else importSelected.delete(input.value);
    updateImportSelection();
}

// The importable checkboxes of a series that are on screen (a filter may hide some).
const seriesInputs = button => [...button.closest(".seriesGroup")
    .querySelectorAll(".pickTile:not(.imported, .unavailable) input")];

function toggleSeries(button) {
    const inputs = seriesInputs(button);
    const select = inputs.some(input => !importSelected.has(input.value));
    inputs.forEach(input => select ? importSelected.add(input.value) : importSelected.delete(input.value));
    updateImportSelection();
}

function clearImportSelection() {
    importSelected.clear();
    updateImportSelection();
}

function setImportStatus(status) {
    importFilter.status = status;
    renderCatalog();
}

// Checkmarks, "Select all" links and the import bar, without redrawing tiles.
function updateImportSelection() {
    const running = !!importState.running;
    document.querySelectorAll(".pickTile:not(.imported, .unavailable) input").forEach(input => {
        input.checked = importSelected.has(input.value);
        input.disabled = running;
        input.closest(".pickTile").classList.toggle("checked", input.checked);
    });
    document.querySelectorAll(".seriesHead .linkBtn").forEach(button => {
        button.textContent = seriesInputs(button).every(i => importSelected.has(i.value)) ? "Clear all" : "Select all";
        button.hidden = running;
    });
    const button = document.getElementById("importBtn");
    if (!button) return;
    const chosen = selectedSets();
    const cards = chosen.reduce((n, s) => n + s.cards, 0);
    document.getElementById("importSummary").innerHTML = running
        ? `<span class="muted">Import running…</span>`
        : chosen.length ? `<strong>${plural(chosen.length, "set")}</strong> selected · ${plural(cards, "card")}`
        : `<span class="muted">No sets selected</span>`;
    document.getElementById("importClear").hidden = running || !chosen.length;
    button.disabled = running || !chosen.length;
    button.querySelector("span").textContent = chosen.length ? `Import ${plural(chosen.length, "set")}` : "Import";
}

// Says how much is about to be added, and starts the import once accepted.
function confirmImport() {
    const chosen = selectedSets();
    if (!chosen.length) return;
    const cards = chosen.reduce((n, s) => n + s.cards, 0);
    const dialog = document.getElementById("importDialog");
    dialog.innerHTML = `
        <h2 id="importDialogTitle">Import ${plural(chosen.length, "set")}?</h2>
        <p><strong>${plural(chosen.length, "set")}</strong> (${plural(cards, "card")}) will be added to your
           collection, with no copies owned. Card details are downloaded from TCGdex.</p>
        <ul class="importList">${chosen.map(s =>
            `<li><span>${esc(s.name)}</span><span class="muted">${plural(s.cards, "card")}</span></li>`).join("")}</ul>
        <div class="modalActions">
            <button class="btn" onclick="document.getElementById('importDialog').close()">Cancel</button>
            <button class="btn primary" onclick="startImport()" autofocus>Import ${plural(chosen.length, "set")}</button>
        </div>`;
    dialog.showModal();
}

async function startImport() {
    document.getElementById("importDialog").close();
    try {
        const response = await fetch("/api/import", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ sets: selectedSets().map(s => s.id) }),
        });
        const result = await response.json();
        if (!result.success) showToast(result.message ?? "Couldn't start the import.", true);
    } catch (e) {
        showToast("Couldn't start the import: is the server running?", true);
    }
    await pollImport();
    if (view === "import") window.scrollTo(0, 0);    // the progress is at the top
}

async function stopImport() {
    try {
        await fetch("/api/import/stop", { method: "POST" });
    } catch (e) {
        showToast("Couldn't stop the import.", true);
    }
    pollImport();
}

const importedCount = state => (state.sets ?? []).filter(s => s.status === "done").length;

// Follows a running import from any page, adding sets to the sidebar as they
// finish. An import can finish between two polls, so a new `started` time
// counts as a change too.
async function pollImport() {
    clearTimeout(importTimer);
    const before = importState;
    let now;
    try {
        const response = await fetch("/api/import");
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        now = await response.json();
    } catch (e) {
        console.error("pollImport() failed:", e);
        if (before.running) importTimer = setTimeout(pollImport, 4000);
        return;
    }
    importState = now;
    if (now.running) importTimer = setTimeout(pollImport, 1000);

    const isNewJob = now.started !== before.started;
    const newSets = importedCount(now) > (isNewJob ? 0 : importedCount(before));
    const justFinished = !now.running && now.started && (isNewJob || before.running);
    if (newSets) {
        await loadSets();
        await refreshChanges();
    }
    if (justFinished && importPolled) {
        const failed = now.sets.filter(s => s.status === "failed").length;
        if (failed) showToast(`${plural(failed, "set")} couldn't be imported.`, true);
        else if (importedCount(now)) showToast(`Imported ${plural(importedCount(now), "set")}`);
    }
    importPolled = true;
    if (view !== "import" || !document.getElementById("catalog")) return;
    if (newSets) {
        await loadCatalog().catch(e => console.error("loadCatalog() failed:", e));
        if (view !== "import") return;
        const scroll = window.scrollY;
        renderSetImport();
        window.scrollTo(0, scroll);
    } else {
        renderImportStatus();
        updateImportSelection();
    }
}
let importPolled = false;    // the first poll may report an import from before this page load

// Progress of the running import, or how the last one went.
function renderImportStatus() {
    const box = document.getElementById("importStatus");
    if (!box) return;
    const { running, started, finished, cancelled, total, done, sets: jobSets = [] } = importState;
    if (!started) {
        box.innerHTML = "";
        return;
    }
    const p = percentOf(done, total);
    const elapsed = formatDuration(Math.max(0, (finished ?? Date.now() / 1000) - started));
    const label = {
        waiting: () => `<span class="muted">Waiting</span>`,
        importing: () => `<span class="muted">Downloading…</span>`,
        done: s => `<span class="muted">${plural(s.cards, "card")}${
            s.incomplete ? ` · ${s.incomplete} with only a name and number` : ""}</span>`,
        failed: s => `<span class="errorText">${esc(s.error)}</span>`,
        stopped: () => `<span class="muted">Not imported</span>`,
    };
    const scroll = box.querySelector(".importList")?.scrollTop ?? 0;
    box.innerHTML = `
        <div class="prefetchJob importJob ${running ? "running" : ""}">
            <div class="prefetchHead">
                <strong>${running ? "Importing" : cancelled ? "Import stopped" : "Import finished"}
                    · ${importedCount(importState)} of ${plural(jobSets.length, "set")}</strong>
                <span class="muted">${running ? `${done} / ${plural(total, "card")} · ${p}% · ` : ""}${elapsed}</span>
                ${running ? `<button class="btn" onclick="stopImport()">${ICONS.stop}<span>Stop</span></button>` : ""}
            </div>
            ${running ? `<div class="progress"><div style="width: ${p}%"></div></div>` : ""}
            <ul class="importList">${jobSets.map(s => `
                <li>${s.status === "done" ? `<a href="#${esc(s.folder)}">${esc(s.name)}</a>` : `<span>${esc(s.name)}</span>`}
                    ${label[s.status](s)}</li>`).join("")}</ul>
        </div>`;
    box.querySelector(".importList").scrollTop = scroll;
}

// ---------- Search (the box at the top of the sidebar) ----------
// Finds cards in every set by name, or by exact card / printed number, and
// shows them like a set page: stats, filters, and grid / images / list.

const SEARCH_DELAY = 250;      // ms after the last keystroke before searching
let searchTimer = null;

const searchHref = query => `#search/${encodeURIComponent(query)}`;

function onGlobalSearchInput(text) {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => goToSearch(text), SEARCH_DELAY);
}

function onGlobalSearchKey(event, input) {
    if (event.key === "Enter") {
        clearTimeout(searchTimer);
        goToSearch(input.value, true);
        toggleSidebar(false);        // on narrow screens, show the results
    } else if (event.key === "Escape" && input.value) {
        event.stopPropagation();     // first Escape clears; the next closes the drawer
        input.value = "";
        onGlobalSearchInput("");
    }
}

// Show the results for `text`. While already on the search page, the address
// is replaced rather than pushed, so typing doesn't flood the Back history.
function goToSearch(text, force = false) {
    const query = text.trim();
    if (view === "search") {
        if (query === searchQuery && !force) return;
        history.replaceState(null, "", searchHref(query));
        openSearch(query);
    } else if (query) {
        location.hash = searchHref(query);    // hashchange opens the search page
    }
}

// Jump to the search box with "/" from anywhere but a text field.
document.addEventListener("keydown", e => {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || isModalOpen()
            || isDialogOpen()
            || e.target.closest("input, select, textarea")) return;
    e.preventDefault();
    toggleSidebar(true);
    const input = document.getElementById("globalSearch");
    input.focus();
    input.select();
});

async function openSearch(query) {
    highlightSet(null);
    setView("search");
    searchQuery = query;
    const input = document.getElementById("globalSearch");
    if (document.activeElement !== input) input.value = query;
    document.getElementById("setTitle").textContent = "Search";
    document.title = `${query ? `“${query}” · ` : ""}Search · Collection Viewer`;

    if (!query) {
        currentSummary = null;
        document.getElementById("viewer").innerHTML = `
            <div class="panel emptyState">
                <h2>Search all cards</h2>
                <p class="muted">Type a card name, such as <em>Charizard</em>, or a number, such as <em>4</em>,
                   in the box at the top of the sidebar.</p>
            </div>`;
        return;
    }
    try {
        const response = await fetch(`/api/search?q=${encodeURIComponent(query)}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const result = await response.json();
        if (view !== "search" || searchQuery !== query) return;    // a newer search is under way
        currentSummary = { name: null, query, cards: result.cards };
        if (!result.cards.length) {
            document.getElementById("viewer").innerHTML = `
                <div class="panel emptyState">
                    <h2>No cards match “${esc(query)}”</h2>
                    <p class="muted">Search looks for names containing the text, or an exact card number.</p>
                </div>`;
            return;
        }
        renderSetPage(currentSummary);
    } catch (e) {
        if (view !== "search" || searchQuery !== query) return;
        console.error("openSearch() failed:", e);
        document.getElementById("viewer").innerHTML = `
            <div class="panel emptyState"><h2>Couldn't search</h2>
            <p class="muted">Restart the server if you just updated the app.</p></div>`;
    }
}

// ---------- Set home page ----------

// Versions in display order; any other stored value is listed after these.
const VERSION_ORDER = ["Normal", "Reverse / Edition 1", "Special", "Promotional"];
const CONDITION_ORDER = ["Mint", "Near Mint", "Excellent", "Good", "Played", "Damaged"];

// Each version has a color (see .v-* in style.css), used for the small
// "version cards" that show copy counts, the legend, and filter pills.
const VERSION_CLASSES = {
    "Normal": "v-normal",
    "Reverse / Edition 1": "v-first",
    "Special": "v-special",
    "Promotional": "v-promo",
};
const versionClass = v => VERSION_CLASSES[v] ?? "v-other";

// A small colored card with the copy count on it, e.g. a purple "2" for
// two 1st Edition copies.
function versionCard(version, count) {
    const label = optionLabel("version", version);
    return `<span class="vcard ${versionClass(version)}"
                  title="${esc(label)}: ${count} ${count === 1 ? "copy" : "copies"}">${count}</span>`;
}

// The owned versions of a card, in display order.
function ownedVersions(versions) {
    const owned = Object.keys(versions ?? {}).filter(v => versions[v] > 0);
    return [
        ...VERSION_ORDER.filter(v => owned.includes(v)),
        ...owned.filter(v => !VERSION_ORDER.includes(v)).sort(),
    ];
}

// ---- Language flags ----
// Drawn as small SVGs: Windows doesn't render flag emoji (they show as "US").

const LANGUAGE_ORDER = ["English", "Japanese", "German"];

const flagSvg = body =>
    `<svg viewBox="0 0 20 20" preserveAspectRatio="xMidYMid slice" aria-hidden="true">${body}</svg>`;

const FLAGS = {
    // United States: 7 stripes (simplified) and a blue canton.
    English: flagSvg(
        [0, 1, 2, 3, 4, 5, 6].map(i =>
            `<rect y="${i * 20 / 7}" width="20" height="${20 / 7 + 0.1}" fill="${i % 2 ? "#fff" : "#c8102e"}"/>`
        ).join("") +
        `<rect width="10" height="${20 * 4 / 7}" fill="#0a3161"/>` +
        `<circle cx="3" cy="3" r=".9" fill="#fff"/><circle cx="7" cy="3" r=".9" fill="#fff"/>` +
        `<circle cx="5" cy="5.8" r=".9" fill="#fff"/><circle cx="3" cy="8.6" r=".9" fill="#fff"/>` +
        `<circle cx="7" cy="8.6" r=".9" fill="#fff"/>`
    ),
    // Japan: red disc on white.
    Japanese: flagSvg(`<rect width="20" height="20" fill="#fff"/><circle cx="10" cy="10" r="5.6" fill="#bc002d"/>`),
    // Germany: black, red, gold bands.
    German: flagSvg(
        `<rect width="20" height="6.7" fill="#000"/>` +
        `<rect y="6.6" width="20" height="6.8" fill="#dd0000"/>` +
        `<rect y="13.3" width="20" height="6.7" fill="#ffce00"/>`
    ),
};

// A round flag; unknown languages get their first two letters instead.
function flagIcon(language, extraClass = "") {
    const art = FLAGS[language]
        ?? `<span class="flagCode">${esc(String(language || "?").slice(0, 2).toUpperCase())}</span>`;
    return `<span class="flag ${extraClass}" title="${esc(language)}">${art}</span>`;
}

function orderedLanguages(languages) {
    return [
        ...LANGUAGE_ORDER.filter(l => languages.includes(l)),
        ...languages.filter(l => !LANGUAGE_ORDER.includes(l)).sort(),
    ];
}

// One count per version + language: the language flag sits on top of the
// version-colored card with the count, e.g. a US flag over a blue "3".
// Hovering it shows the stack's details (see showStackTooltip).
function variantCard(setName, cardNumber, version, language, count) {
    const label = `${optionLabel("version", version)} · ${language}: ${count} ${count === 1 ? "copy" : "copies"}`;
    return `
        <span class="variant" aria-label="${esc(label)}" data-set="${esc(setName)}"
              data-card="${cardNumber}" data-version="${esc(version)}" data-language="${esc(language)}">
            <span class="flag" aria-hidden="true">${FLAGS[language]
                ?? `<span class="flagCode">${esc(String(language || "?").slice(0, 2).toUpperCase())}</span>`}</span>
            <span class="vcard ${versionClass(version)}">${count}</span>
        </span>`;
}

// All of a card's version + language counts, versions first in display
// order, then languages. If only one version is given, just that version's.
function variantCards(card, onlyVersion = null) {
    const versions = onlyVersion ? [onlyVersion] : ownedVersions(card.versions);
    return versions.flatMap(version => {
        // Older summaries without the breakdown: fall back to the version total.
        const byLanguage = card.variants?.[version] ?? { "": card.versions?.[version] ?? 0 };
        return orderedLanguages(Object.keys(byLanguage))
            .filter(language => byLanguage[language] > 0)
            .map(language => language
                ? variantCard(cardSet(card), card.card, version, language, byLanguage[language])
                : versionCard(version, byLanguage[language]));
    }).join("");
}

// ---- Stack tooltip (hovering a mini count card on the set page) ----
//
//   Charizard · #4
//   ■ 1st Edition · 🇩🇪 German
//   1 copy
//   ● Excellent  ×1
//   Note: Non-Holo

function showStackTooltip(el) {
    const card = currentSummary?.cards.find(c =>
        String(c.card) === el.dataset.card && cardSet(c) === el.dataset.set);
    if (!card) return;
    const { version, language } = el.dataset;
    const entries = (card.collection ?? []).filter(e =>
        e.version === version && e.language === language && parseInt(e.quantity) > 0);
    const total = entries.reduce((sum, e) => sum + parseInt(e.quantity), 0);

    // Copies per condition, best condition first.
    const byCondition = {};
    entries.forEach(e => byCondition[e.condition] = (byCondition[e.condition] ?? 0) + parseInt(e.quantity));
    const conditions = [
        ...CONDITION_ORDER.filter(c => c in byCondition),
        ...Object.keys(byCondition).filter(c => !CONDITION_ORDER.includes(c)),
    ];
    const notes = entries.filter(e => e.notes).map(e => `${e.notes} (${e.condition})`);

    const tooltip = document.getElementById("tooltip");
    tooltip.innerHTML = `
        <div class="tipCard">${esc(card.name)} <span class="muted">· #${card.card}${
            view === "search" ? ` · ${esc(setLabel(cardSet(card)))}` : ""}</span></div>
        <div class="tipHead">
            <span class="vcard ${versionClass(version)} swatch"></span>${esc(optionLabel("version", version))}
            <span class="muted">·</span>
            ${flagIcon(language, "inline")}${esc(language)}
        </div>
        <div class="tipTotal">${total} ${total === 1 ? "copy" : "copies"}</div>
        <ul class="tipList">
            ${conditions.map(c => `
                <li><span class="condSwatch ${conditionClass(c)}"></span>${esc(c)}<span class="tipQty">×${byCondition[c]}</span></li>
            `).join("")}
        </ul>
        ${notes.map(n => `<div class="tipNote">Note: ${esc(n)}</div>`).join("")}
    `;
    tooltip.classList.add("visible");

    // Above the stack, centered; below it if there's no room above.
    const box = el.getBoundingClientRect();
    const tip = tooltip.getBoundingClientRect();
    let top = box.top - tip.height - 8;
    if (top < 8) top = box.bottom + 8;
    const left = Math.min(Math.max(8, box.left + box.width / 2 - tip.width / 2),
                          window.innerWidth - tip.width - 8);
    tooltip.style.top = `${top}px`;
    tooltip.style.left = `${left}px`;
}

function hideStackTooltip() {
    document.getElementById("tooltip")?.classList.remove("visible");
}

document.addEventListener("mouseover", e => {
    const el = e.target.closest?.(".variant[data-card]");
    if (el) showStackTooltip(el);
});
document.addEventListener("mouseout", e => {
    const el = e.target.closest?.(".variant[data-card]");
    if (el && !el.contains(e.relatedTarget)) hideStackTooltip();
});
window.addEventListener("scroll", hideStackTooltip, { passive: true });
window.addEventListener("hashchange", hideStackTooltip);

function renderLegend() {
    const versions = VERSION_ORDER.map(v => `
        <span class="legendItem"><span class="vcard ${versionClass(v)} swatch"></span>${esc(optionLabel("version", v))}</span>
    `).join("");
    const languages = LANGUAGE_ORDER.map(l => `
        <span class="legendItem">${flagIcon(l, "inline")}${esc(l)}</span>
    `).join("");
    return `
        <div class="legend" aria-label="Legend">
            ${versions}
            <span class="legendDivider"></span>
            ${languages}
            <span class="muted legendNote">number = copies</span>
        </div>`;
}

async function openSet(name) {
    highlightSet(name);
    setView("set");
    const label = setLabel(name);
    document.getElementById("setTitle").textContent = label;
    document.title = `${label} · Collection Viewer`;
    try {
        const response = await fetch(`/api/sets/${encodeURIComponent(name)}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const summary = await response.json();
        if (view !== "set" || currentSet.name !== name) return;   // user moved on
        // The summary carries fresh change flags; keep the sidebar in step.
        changes[name] = summary.cards.filter(c => c.changed).map(c => c.card);
        document.querySelector(`.setButton[data-set="${CSS.escape(name)}"]`)
            ?.classList.toggle("hasChanges", changes[name].length > 0);
        if (filterSetName !== name) {
            setFilter.search = "";    // search is per set; other filters carry over
            filterSetName = name;
        }
        currentSummary = summary;
        renderSetPage(summary);
    } catch (e) {
        console.error("openSet() failed:", e);
        document.getElementById("viewer").innerHTML = `
            <div class="panel emptyState"><h2>Couldn't load ${esc(label)}</h2></div>
        `;
    }
}

function renderSetPage(summary) {
    const cards = summary.cards;
    const owned = cards.filter(c => c.copies > 0).length;
    const copies = cards.reduce((sum, c) => sum + (c.copies || 0), 0);
    const changedCount = cards.filter(c => c.changed).length;
    const value = sumValue(cards);
    const percent = cards.length ? Math.round(owned / cards.length * 100) : 0;

    // Copies per version across the set, in display order.
    const versionTotals = {};
    cards.forEach(c => Object.entries(c.versions ?? {}).forEach(([v, n]) => {
        versionTotals[v] = (versionTotals[v] ?? 0) + n;
    }));
    const versions = [
        ...VERSION_ORDER.filter(v => v in versionTotals),
        ...Object.keys(versionTotals).filter(v => !VERSION_ORDER.includes(v)).sort(),
    ];

    const stat = (label, value, extra = "") =>
        `<div class="stat ${extra}"><span class="statValue">${value}</span><span class="statLabel">${label}</span></div>`;

    const viewButton = (mode, icon, label) => `
        <button class="${setViewMode === mode ? "active" : ""}" onclick="setSetViewMode('${mode}')"
                title="${label}" aria-label="${label}" aria-pressed="${setViewMode === mode}">
            ${icon}<span>${label}</span>
        </button>`;

    // The search page is a set page over the matching cards from every set.
    const isSearch = view === "search";
    const setCount = new Set(cards.map(cardSet)).size;
    const heading = isSearch
        ? `<span class="muted">Search:</span> “${esc(summary.query)}”`
        : esc(setLabel(summary.name));
    const subtitle = (isSearch
        ? [`${cards.length} ${cards.length === 1 ? "card" : "cards"} in ${setCount} ${setCount === 1 ? "set" : "sets"}`]
        : []).concat(`${owned} of ${cards.length} owned`, `${copies} ${copies === 1 ? "copy" : "copies"}`);

    document.getElementById("viewer").innerHTML = `
        <div class="setHeader">
            <div>
                <h1>${heading}</h1>
                <div class="subtitle">${subtitle.join(" · ")}</div>
            </div>
            <div class="viewToggle" role="group" aria-label="View as">
                ${viewButton("grid", ICONS.grid, "Grid")}
                ${viewButton("images", ICONS.image, "Images")}
                ${viewButton("list", ICONS.list, "List")}
            </div>
        </div>

        <div class="progress" title="${percent}% of ${isSearch ? "these cards" : "the set"} owned"><div style="width: ${percent}%"></div></div>

        <div class="statRow">
            ${stat("Owned", `${owned}<span class="muted"> / ${cards.length}</span>`)}
            ${stat("Complete", `${percent}%`)}
            ${isSearch ? stat("Sets", setCount) : ""}
            ${stat("Copies", copies)}
            ${value.priced ? stat(`Est. value (${value.priced} of ${copies} priced)`, valueText(value)) : ""}
            ${versions.map(v => stat(
                `<span class="vcard ${versionClass(v)} swatch"></span>${esc(optionLabel("version", v))}`,
                versionTotals[v])).join("")}
            ${changedCount ? stat("Uncommitted", `<span class="dot"></span>${changedCount}`, "statChanged") : ""}
        </div>

        ${renderFilterBar(changedCount)}

        <div id="setResults"></div>
    `;
    currentSummary.listVersions = versions;
    renderFilterPanel();
    renderSetResults();

    // Coming back from a card: bring that card into view and mark it.
    const last = document.querySelector(".lastVisited");
    if (last) last.scrollIntoView({ block: "center" });
    else window.scrollTo(0, 0);
}

function setSetViewMode(mode) {
    setViewMode = mode;
    localStorage.setItem("setViewMode", mode);
    renderSetPage(currentSummary);   // re-render from what we already loaded
}

// ---------- Set page filters ----------

const STATUS_FILTERS = [
    ["all", "All"],
    ["owned", "Owned"],
    ["missing", "Missing"],
    ["changed", "Uncommitted"],
];

function matchesStatus(c, status) {
    switch (status) {
        case "owned":   return !c.error && c.copies > 0;
        case "missing": return !c.error && !c.copies;
        case "changed": return c.changed;
        default:        return true;
    }
}

// Version and condition checkboxes. Each kind has a "has" list (any or all
// of them) and a "lacks" list (none of them).
const FILTER_KINDS = {
    version:   { title: "Version",   field: "versions",   values: VERSION_ORDER },
    condition: { title: "Condition", field: "conditions", values: CONDITION_ORDER },
    language:  { title: "Language",  field: "languages",  values: LANGUAGE_ORDER },
};

const hasCopies = (counts, value) => (counts?.[value] ?? 0) > 0;

function matchesKind(c, kind) {
    const counts = c[FILTER_KINDS[kind].field];
    const has = setFilter[`${kind}Has`];
    const lacks = setFilter[`${kind}Lacks`];
    if (has.length) {
        const ok = setFilter[`${kind}HasMode`] === "all"
            ? has.every(v => hasCopies(counts, v))
            : has.some(v => hasCopies(counts, v));
        if (!ok) return false;
    }
    return !lacks.some(v => hasCopies(counts, v));
}

const activeCheckboxCount = () => Object.keys(FILTER_KINDS)
    .reduce((n, kind) => n + setFilter[`${kind}Has`].length + setFilter[`${kind}Lacks`].length, 0);

function matchesCheckboxes(c) {
    if (c.error) return activeCheckboxCount() === 0;
    return Object.keys(FILTER_KINDS).every(kind => matchesKind(c, kind));
}

// Name contains the text, or it's an exact card / printed number ("4", "h1").
// Only on set pages: search results were already matched by the server.
function matchesSearch(c) {
    if (view !== "set") return true;
    const q = setFilter.search.trim().toLowerCase();
    if (!q) return true;
    return (c.name ?? "").toLowerCase().includes(q)
        || String(c.card) === q
        || String(c.number ?? "").toLowerCase() === q;
}

function renderFilterBar(changedCount) {
    const statusButtons = STATUS_FILTERS
        // Only offer "Uncommitted" when the set has some (unless it's selected).
        .filter(([key]) => key !== "changed" || changedCount || setFilter.status === "changed")
        .map(([key, label]) => `
            <button data-status="${key}" onclick="setStatusFilter('${key}')">
                ${key === "changed" ? `<span class="dot"></span>` : ""}${label}
                <span class="filterCount"></span>
            </button>`)
        .join("");
    return `
        <div class="filterBar">
            <div class="segmented" role="group" aria-label="Show">${statusButtons}</div>
            <button id="filtersToggle" class="btn" onclick="toggleFiltersPanel()" aria-expanded="${filtersOpen}">
                ${ICONS.filter}<span>Filters</span><span id="filtersBadge" class="filterCount"></span>
            </button>
            ${view === "set" ? `
            <input id="cardSearch" type="search" placeholder="Search name or number"
                   value="${esc(setFilter.search)}" oninput="setSearchFilter(this.value)"
                   aria-label="Search cards in this set">` : ""}
        </div>
        <div id="filterPanel" class="panel filterPanel" ${filtersOpen ? "" : "hidden"}></div>
        <div class="resultsLine">
            <span id="resultsCount" class="muted"></span>
            <button id="clearFilters" class="linkBtn" onclick="clearFilters()">Clear filters</button>
            ${renderLegend()}
        </div>
    `;
}

// The Version and Condition filters inside the Filters panel. Each kind is a
// small matrix, one column per value, so a value's "Has" checkbox sits right
// above its "Doesn't have" checkbox:
//
//                   Normal  1st Edition  Special  Promotional
//   Has [Any|All]     ☐         ☑          ☐          ☐
//   Doesn't have      ☐         ☐          ☐          ☑
//
// Every cell carries its column/row (--c, --r); on narrow screens the CSS
// swaps them, turning values into rows.
function renderFilterPanel() {
    const panel = document.getElementById("filterPanel");
    panel.hidden = !filtersOpen;
    if (!filtersOpen) return;

    const cell = (c, r, cls, html) =>
        `<div class="fpCell ${cls}" style="--c:${c}; --r:${r}">${html}</div>`;

    const modeToggle = kind => ["any", "all"].map(mode => `
        <button class="${setFilter[`${kind}HasMode`] === mode ? "active" : ""}"
                onclick="setHasMode('${kind}', '${mode}')">${mode === "any" ? "Any of" : "All of"}</button>
    `).join("");

    panel.innerHTML = Object.entries(FILTER_KINDS).map(([kind, { title, values }]) => {
        const label = value => kind === "version" ? optionLabel("version", value) : value;
        const swatch = value => ({
            version:   () => `<span class="vcard ${versionClass(value)} swatch"></span>`,
            condition: () => `<span class="condSwatch ${conditionClass(value)}"></span>`,
            language:  () => flagIcon(value, "inline"),
        })[kind]();

        const checkbox = (value, c, r, row) => {
            const listName = `${kind}${row}`;
            const checked = setFilter[listName].includes(value);
            const rowText = row === "Has" ? "has" : "doesn't have";
            return `
                <label class="fpCell fpCheck ${row === "Has" ? "has" : "lacks"} ${checked ? "checked" : ""}"
                       style="--c:${c}; --r:${r}" title="${esc(`${title} ${rowText}: ${label(value)}`)}">
                    <input type="checkbox" value="${esc(value)}" ${checked ? "checked" : ""}
                           aria-label="${esc(`${title} ${rowText} ${label(value)}`)}"
                           onchange="toggleFilterValue('${kind}', '${listName}', this.value)">
                </label>`;
        };

        const cells = [
            cell(1, 1, "fpCorner", `<span class="fpTitle">${title}</span>`),
            cell(1, 2, "fpRowLabel", `
                <span>Has</span>
                <div class="segmented small" role="group" aria-label="${title} has: match">${modeToggle(kind)}</div>`),
            cell(1, 3, "fpRowLabel", `<span>Doesn't have</span>`),
            ...values.flatMap((value, i) => [
                cell(i + 2, 1, "fpHead", `${swatch(value)}<span>${esc(label(value))}</span>`),
                checkbox(value, i + 2, 2, "Has"),
                checkbox(value, i + 2, 3, "Lacks"),
            ]),
        ];
        return `<div class="fpMatrix" style="--n:${values.length}">${cells.join("")}</div>`;
    }).join("");
}

// Redraw only the cards and the filter counts, so typing in the search box
// keeps its focus.
function renderSetResults() {
    const summary = currentSummary;
    const all = summary.cards;

    // Counts on the status buttons follow the search and the checkboxes.
    const searched = all.filter(c => matchesSearch(c) && matchesCheckboxes(c));
    document.querySelectorAll(".filterBar .segmented button[data-status]").forEach(button => {
        const key = button.dataset.status;
        button.classList.toggle("active", key === setFilter.status);
        button.setAttribute("aria-pressed", key === setFilter.status);
        button.querySelector(".filterCount").textContent = searched.filter(c => matchesStatus(c, key)).length;
    });

    const checkboxCount = activeCheckboxCount();
    const badge = document.getElementById("filtersBadge");
    badge.textContent = checkboxCount;
    badge.hidden = checkboxCount === 0;
    document.getElementById("filtersToggle").classList.toggle("hasActive", checkboxCount > 0);

    const shown = searched.filter(c => matchesStatus(c, setFilter.status));
    const filtered = { name: summary.name, cards: shown };

    const isFiltered = setFilter.status !== "all" || checkboxCount > 0
        || (view === "set" && setFilter.search.trim() !== "");
    document.getElementById("resultsCount").textContent = isFiltered
        ? `Showing ${shown.length} of ${all.length} cards`
        : `${all.length} cards`;
    document.getElementById("clearFilters").hidden = !isFiltered;

    document.getElementById("setResults").innerHTML = shown.length
        ? (setViewMode === "list" ? renderSetList(filtered, summary.listVersions)
            : setViewMode === "images" ? renderSetGallery(filtered)
            : renderSetGrid(filtered))
        : `<div class="panel emptyState">
               <h2>No cards match</h2>
               <p class="muted">Try a different filter or search.</p>
           </div>`;
}

function setStatusFilter(status) {
    setFilter.status = status;
    renderSetResults();
}

function setSearchFilter(text) {
    setFilter.search = text;
    renderSetResults();
}

function toggleFiltersPanel() {
    filtersOpen = !filtersOpen;
    document.getElementById("filtersToggle").setAttribute("aria-expanded", filtersOpen);
    renderFilterPanel();
}

// Check or uncheck a version/condition. A value can't be in both "Has" and
// "Doesn't have", so checking it in one list removes it from the other.
function toggleFilterValue(kind, listName, value) {
    const list = setFilter[listName];
    const index = list.indexOf(value);
    if (index >= 0) {
        list.splice(index, 1);
    } else {
        list.push(value);
        const other = listName.endsWith("Has") ? `${kind}Lacks` : `${kind}Has`;
        setFilter[other] = setFilter[other].filter(v => v !== value);
    }
    renderFilterPanel();
    renderSetResults();
}

function setHasMode(kind, mode) {
    setFilter[`${kind}HasMode`] = mode;
    renderFilterPanel();
    renderSetResults();
}

function clearFilters() {
    setFilter.status = "all";
    setFilter.search = "";
    for (const kind of Object.keys(FILTER_KINDS)) {
        setFilter[`${kind}Has`] = [];
        setFilter[`${kind}Lacks`] = [];
    }
    const setSearch = document.getElementById("cardSearch");
    if (setSearch) setSearch.value = "";
    renderFilterPanel();
    renderSetResults();
}

// The printed number, when it says more than the card's place in the set:
// "SH3" does, "004" on card 4 doesn't.
const printedNumber = c =>
    c.number && String(c.number).replace(/^0+(?=\d)/, "") !== String(c.card) ? c.number : "";

const cardHref = (setName, card) => `#${esc(setName)}/${card}`;

// The set a card on the open page belongs to: search results carry their own
// set, a set page's cards are all from that set.
const cardSet = c => c.set ?? currentSummary?.name;

// Mark the card you came back from: per set on set pages, and the one last
// card page on the search page (which mixes sets).
const isLastVisited = c => view === "search"
    ? lastVisited?.set === cardSet(c) && lastVisited.card === c.card
    : lastCardBySet[cardSet(c)] === c.card;

function renderSetGrid(summary) {
    const tiles = summary.cards.map(c => {
        const setName = cardSet(c);
        const classes = ["tile", "artTile", `element-${tileElement(c)}`];
        if (!c.copies) classes.push("unowned");
        if (isLastVisited(c)) classes.push("lastVisited");
        const printed = printedNumber(c)
            ? `<span class="printedNo" title="Printed number">No. ${esc(c.number)}</span>` : "";
        const vcards = variantCards(c);
        const best = CONDITION_ORDER.find(k => c.conditions?.[k] > 0);
        const symbol = setSymbol(setName, "tileSymbol");
        return `
            <a class="${classes.join(" ")}" href="${cardHref(setName, c.card)}">
                ${artImage(setName, c.card, c.name, c.supertype, c.rarity)}
                <div class="tileBody">
                    <div class="tileName">${c.error ? `<span class="errorText">Can't read file (${esc(c.error)})</span>` : esc(c.name)}</div>
                    <div class="tileTop">
                        <span class="tileNo">#${c.card}</span>
                        ${printed}
                        ${c.rarity ? `<span class="tileRarity">${esc(c.rarity)}</span>` : ""}
                        <span class="tileSet" title="${esc(setLabel(setName))}">${esc(setLabel(setName))}</span>
                        ${c.changed ? `<span class="dot" title="Uncommitted changes"></span>` : ""}
                    </div>
                    <div class="tileCollection">
                        ${c.copies
                            ? `<div class="tileCounts"><span class="vcards">${vcards}</span>${symbol}</div>
                               <div class="tileStats">
                                   <span>${c.copies} ${c.copies === 1 ? "copy" : "copies"}</span>
                                   ${best ? `<span title="Best condition owned">Best: ${esc(best)}</span>` : ""}
                               </div>`
                            : `<div class="tileCounts"><span class="muted">Not owned</span>${symbol}</div>`}
                    </div>
                </div>
            </a>`;
    }).join("");
    return `<div class="cardGrid">${tiles}</div>`;
}

// The set's symbol, from TCGdex via the server's cache. Sets without one
// (Base Set never printed one; some sets aren't on TCGdex) answer 404, and
// the image just removes itself.
function setSymbol(setName, className) {
    return `<img class="${className}" src="/api/symbol/${encodeURIComponent(setName)}" alt=""
                 title="${esc(setLabel(setName))}" onerror="this.remove()">`;
}

// Which background pattern a grid tile gets (web/patterns/<element>.svg):
// a Pokémon's first type, a basic energy's own type, otherwise neutral.
function tileElement(c) {
    const known = type => {
        const t = type === "Electric" ? "Lightning" : type;
        return ENERGY[t] ? t.toLowerCase() : null;
    };
    if (c.supertype === "Pokemon") return known(c.types?.[0]) ?? "colorless";
    if (c.supertype === "Energy") return known(c.types?.[0]) ?? (c.name ?? "").split(" ").map(known).find(Boolean) ?? "colorless";
    return "trainer";
}

// ---------- 3D hover on grid tiles ----------
// The hovered tile pops out and turns to "look at" the mouse. Each frame the
// tile's values ease toward a target (the cursor's offset from its centre,
// -1..1 on each axis); on leave the target goes back to rest. The CSS turns
// the values into the tilt, the art sliding in its window, and the raised
// text panel (see .artTile.tilting in style.css).

const TILT = {
    maxDeg: 12,      // tilt at the tile's edge
    pop: 1.1,        // scale while hovered
    smoothing: 12,   // higher = snappier follow
    margin: 4,       // px kept clear of the grid / window edges when popped
};

const tiltStates = new Map();    // tile -> { cur, target }
let tiltPointer = null;          // last mouse position { x, y }
let tiltActive = null;           // the tile under the mouse
let tiltFrame = 0;
let tiltLastTime = 0;

const tiltEnabled = () => !matchMedia("(prefers-reduced-motion: reduce)").matches;

// The tile's position without its transform, so the tilt doesn't feed back
// into the cursor maths.
function layoutRect(el) {
    const parent = el.offsetParent ?? document.body;
    const p = parent.getBoundingClientRect();
    const left = p.left + parent.clientLeft + el.offsetLeft;
    const top = p.top + parent.clientTop + el.offsetTop;
    return { left, top, width: el.offsetWidth, height: el.offsetHeight,
             right: left + el.offsetWidth, bottom: top + el.offsetHeight };
}

const restPose = () => ({ nx: 0, ny: 0, pop: 0, dx: 0, dy: 0 });

function setTiltActive(tile) {
    if (tile === tiltActive) return;
    tiltActive = tile;
    if (tile && !tiltStates.has(tile)) {
        tiltStates.set(tile, { cur: restPose(), target: restPose() });
        tile.classList.add("tilting");
    }
    if (!tiltFrame) {
        tiltLastTime = performance.now();
        tiltFrame = requestAnimationFrame(tiltStep);
    }
}

function tiltStep(now) {
    // (The first frame's timestamp can be a little before tiltLastTime.)
    const dt = Math.max(0, Math.min(0.05, (now - tiltLastTime) / 1000));
    tiltLastTime = now;
    const k = 1 - Math.exp(-dt * TILT.smoothing);

    // Read every rectangle first, then write, so the browser lays out once.
    const plans = [];
    for (const [tile, state] of tiltStates) {
        if (!tile.isConnected) { tiltStates.delete(tile); continue; }
        if (tile === tiltActive && tiltPointer) {
            const r = layoutRect(tile);
            const grid = tile.parentElement.getBoundingClientRect();
            const topBar = document.getElementById("topBar")?.getBoundingClientRect().bottom ?? 0;
            // Push a popped tile back inside the grid sideways and inside the
            // visible window vertically.
            const growX = r.width * (TILT.pop - 1) / 2 + TILT.margin;
            const growY = r.height * (TILT.pop - 1) / 2 + TILT.margin;
            const dx = Math.max(0, grid.left - (r.left - growX)) - Math.max(0, (r.right + growX) - grid.right);
            // Never shift more than the growth itself, or a tile half off screen
            // would jump out from under the cursor.
            const dy = Math.max(-growY, Math.min(growY,
                Math.max(0, topBar - (r.top - growY)) - Math.max(0, (r.bottom + growY) - innerHeight)));
            const cx = r.left + r.width / 2 + state.cur.dx;
            const cy = r.top + r.height / 2 + state.cur.dy;
            const clamp = v => Math.max(-1, Math.min(1, v));
            state.target = {
                nx: clamp((tiltPointer.x - cx) / (r.width / 2)),
                ny: clamp((tiltPointer.y - cy) / (r.height / 2)),
                pop: 1, dx, dy,
            };
        } else {
            state.target = restPose();
        }
        plans.push([tile, state]);
    }

    for (const [tile, state] of plans) {
        let settled = true;
        for (const key of Object.keys(state.cur)) {
            state.cur[key] += (state.target[key] - state.cur[key]) * k;
            if (Math.abs(state.target[key] - state.cur[key]) > 0.002) settled = false;
        }
        if (settled && tile !== tiltActive) {
            tiltStates.delete(tile);
            tile.classList.remove("tilting");
            tile.style.cssText = "";
            continue;
        }
        const { nx, ny, pop, dx, dy } = state.cur;
        const s = tile.style;
        s.setProperty("--nx", nx.toFixed(4));
        s.setProperty("--ny", ny.toFixed(4));
        s.setProperty("--pop", pop.toFixed(4));
        // "Look at" the cursor: the edge nearest it turns away from the viewer.
        s.setProperty("--ry", (nx * TILT.maxDeg * pop).toFixed(3) + "deg");
        s.setProperty("--rx", (-ny * TILT.maxDeg * pop).toFixed(3) + "deg");
        s.setProperty("--dx", dx.toFixed(2) + "px");
        s.setProperty("--dy", dy.toFixed(2) + "px");
    }

    tiltFrame = tiltStates.size ? requestAnimationFrame(tiltStep) : 0;
}

document.addEventListener("pointermove", e => {
    if (e.pointerType !== "mouse" || !tiltEnabled()) return;
    tiltPointer = { x: e.clientX, y: e.clientY };
    setTiltActive(e.target.closest?.(".artTile") ?? null);
});
document.documentElement.addEventListener("pointerleave", () => setTiltActive(null));
window.addEventListener("hashchange", () => setTiltActive(null));

// ---------- Card images (from TCGdex, through the server's cache) ----------

const cardImageUrl = (setName, card, size) =>
    `/api/image/${encodeURIComponent(setName)}/${card}?size=${size}`;

// A card-shaped frame; if there's no picture it says so instead.
function cardImage(setName, card, name, size, extraClass = "") {
    const src = cardImageUrl(setName, card, size);
    const lazy = size === "low" ? ` loading="lazy"` : "";
    return `
        <div class="cardImage ${extraClass}">
            <img src="${src}" alt="${esc(name)}"${lazy}
                 onerror="this.parentElement.classList.add('noImage')">
            <span class="noImageNote">No image</span>
        </div>`;
}

// Just the artwork window of a card, cut out of the full picture with CSS.
// The crop box depends on the card's layout (see .artCrop in style.css).
function artImage(setName, card, name, supertype, rarity) {
    let kind = { Trainer: "trainer", Energy: "energy" }[supertype] ?? "pokemon";
    // Basic energies are the Common ones; special energies have their symbol higher up.
    if (kind === "energy" && rarity && rarity !== "Common") kind = "special-energy";
    return `
        <div class="artFrame">
            <div class="artCrop art-${kind}">
                <img src="${cardImageUrl(setName, card, "low")}" alt="${esc(name)}" loading="lazy"
                     onerror="this.closest('.artFrame').classList.add('noImage')">
            </div>
            <span class="noImageNote">No image</span>
        </div>`;
}

function renderSetGallery(summary) {
    const tiles = summary.cards.map(c => {
        const setName = cardSet(c);
        const classes = ["tile", "galleryTile"];
        if (!c.copies) classes.push("unowned");
        if (isLastVisited(c)) classes.push("lastVisited");
        return `
            <a class="${classes.join(" ")}" href="${cardHref(setName, c.card)}">
                ${cardImage(setName, c.card, c.name, "low", "thumb")}
                <div class="tileTop">
                    <span class="tileNo">#${c.card}</span>
                    <span class="tileName">${c.error ? `<span class="errorText">Can't read file</span>` : esc(c.name)}</span>
                    ${c.changed ? `<span class="dot" title="Uncommitted changes"></span>` : ""}
                </div>
                ${view === "search" ? `<div class="gallerySet muted">${esc(setLabel(setName))}</div>` : ""}
                <div class="tileBottom">
                    ${c.copies ? `<span class="vcards">${variantCards(c)}</span>` : `<span class="muted">Not owned</span>`}
                </div>
            </a>`;
    }).join("");
    return `<div class="cardGrid galleryGrid">${tiles}</div>`;
}

function renderSetList(summary, versions) {
    const showSet = view === "search";
    const rows = summary.cards.map(c => {
        const setName = cardSet(c);
        const href = cardHref(setName, c.card);
        const printed = printedNumber(c)
            ? ` <span class="printedNo">No. ${esc(c.number)}</span>` : "";
        const versionCells = versions.map(v => {
            const n = c.versions?.[v] ?? 0;
            return `<td class="num hideNarrow">${n
                ? `<span class="vcards listVariants">${variantCards(c, v)}</span>`
                : `<span class="faint">–</span>`}</td>`;
        }).join("");
        return `
            <tr class="${c.copies ? "" : "unowned"} ${isLastVisited(c) ? "lastVisited" : ""}"
                onclick="location.hash='${href}'">
                <td class="num">${c.card}</td>
                <td class="thumbCell">${cardImage(setName, c.card, "", "low", "mini")}</td>
                <td class="nameCell">
                    <a href="${href}" onclick="event.stopPropagation()">${c.error ? `<span class="errorText">Can't read file</span>` : esc(c.name)}</a>${printed}
                    ${c.changed ? `<span class="dot" title="Uncommitted changes"></span>` : ""}
                </td>
                ${showSet ? `<td class="setCell">${esc(setLabel(setName))}</td>` : ""}
                <td class="hideNarrow">${esc(c.rarity ?? "")}</td>
                <td class="num copiesCell">${c.copies || `<span class="faint">–</span>`}</td>
                <td class="num">${valueText(c.value?.[priceMarket])}</td>
                ${versionCells}
            </tr>`;
    }).join("");
    return `
        <div class="panel setListPanel">
            <div class="tableScroll">
                <table class="dataTable setTable">
                    <thead>
                        <tr>
                            <th class="num">#</th>
                            <th class="thumbCell"><span class="srOnly">Picture</span></th>
                            <th>Name</th>
                            ${showSet ? `<th>Set</th>` : ""}
                            <th class="hideNarrow">Rarity</th>
                            <th class="num">Copies</th>
                            <th class="num">Value</th>
                            ${versions.map(v => `<th class="num hideNarrow"><span class="vcard ${versionClass(v)} swatch"></span>${esc(optionLabel("version", v))}</th>`).join("")}
                        </tr>
                    </thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
        </div>`;
}

// ---------- Card page rendering ----------

function render() {
    const card = currentCardData;
    const d = card.Details;
    const isPokemon = d.supertype === "Pokemon";
    const totalCopies = countCopies(card);

    document.title = `${card.Name} · ${setLabel(currentSet.name)} #${currentCard}`;

    const subtitle = [setLabel(currentSet.name), d.number && `No. ${d.number}`, d.rarity]
        .filter(Boolean).map(esc).join(" · ");

    lastCardBySet[currentSet.name] = currentCard;
    lastVisited = { set: currentSet.name, card: currentCard };

    document.getElementById("viewer").innerHTML = `
        ${backLinks()}
        <div class="cardHeader">
            <div>
                <h1>
                    ${esc(card.Name)}
                    <span id="changeBadge" class="changeBadge" title="This card has changes that aren't committed to git yet" hidden>
                        <span class="dot"></span>Uncommitted
                    </span>
                </h1>
                <div class="subtitle">${subtitle}</div>
            </div>
            <span class="ownedBadge ${totalCopies ? "owned" : "missing"}">
                ${totalCopies ? `Owned × ${totalCopies}` : "Not owned"}
            </span>
        </div>

        <div class="cardMain">
            <a class="cardArt" href="${cardImageUrl(currentSet.name, currentCard, "high")}" target="_blank"
               rel="noopener" title="Open the full-size picture">
                ${cardImage(currentSet.name, currentCard, card.Name, "high")}
            </a>
            <div class="layout">
                ${renderCollection(card, totalCopies)}
                <div class="infoGrid">
                    ${renderDetails(d, isPokemon)}
                    ${isPokemon ? renderMoves(d) : renderCardText(d)}
                </div>
            </div>
        </div>
    `;
    updateChangeBadge();

    // Fetch the next card's picture now so stepping forward feels instant.
    if (currentCard < currentSet.count) {
        new Image().src = cardImageUrl(currentSet.name, currentCard + 1, "high");
    }
}

function renderCollection(card, totalCopies) {
    let body;
    if (card.Collection.length === 0) {
        body = `<p class="emptyNote">You don't have this card yet.</p>`;
    } else {
        const rows = card.Collection.map((item, index) => `
            <tr>
                <td class="c-cond"><span class="condition ${conditionClass(item.condition)}">${esc(item.condition)}</span></td>
                <td class="c-qty num">${esc(item.quantity)}</td>
                <td class="c-lang">${flagIcon(item.language, "inline")}${esc(item.language)}</td>
                <td class="c-ver">
                    <span class="vcard ${versionClass(item.version)} swatch"></span>${esc(optionLabel("version", item.version))}
                    ${item.notes ? `<span class="note">${esc(item.notes)}</span>` : ""}
                </td>
                <td class="c-val">${priceCell(index)}</td>
                <td class="c-act actions">
                    <button class="iconBtn" title="Edit" aria-label="Edit" onclick="editCollectionEntry(${index})">${ICONS.edit}</button>
                    <button class="iconBtn danger" title="Delete" aria-label="Delete" onclick="removeCollectionEntry(${index})">${ICONS.trash}</button>
                </td>
            </tr>
        `).join("");
        body = `
            <div class="tableScroll">
                <table class="dataTable collectionTable">
                    <thead>
                        <tr>
                            <th>Condition</th>
                            <th class="num">Qty</th>
                            <th>Language</th>
                            <th>Version</th>
                            <th>Value</th>
                            <th class="actions"><span class="visuallyHidden">Actions</span></th>
                        </tr>
                    </thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
        `;
    }
    return `
        <section class="panel collectionPanel">
            <div class="panelHeader">
                <h2>Collection <span class="muted">${totalCopies} ${totalCopies === 1 ? "copy" : "copies"}</span></h2>
                <button class="btn primary" onclick="addCollectionEntry()">${ICONS.plus}<span>Add copy</span></button>
            </div>
            ${body}
            ${card.Collection.length ? priceNote() : ""}
        </section>
    `;
}

function renderDetails(d, isPokemon) {
    const list = values => (values ?? []).map(esc).join(", ");
    const modifiers = entries => (entries ?? [])
        .map(e => `${typeChip(e.type)} <span class="modValue">${esc(e.value)}</span>`).join(" ");

    const rows = [
        ["Card type", [d.supertype === "Pokemon" ? "Pokémon" : d.supertype, d.subtype].filter(Boolean).map(esc).join(" · ")],
        ["Number", esc(d.number)],
        ["Rarity", esc(d.rarity)],
    ];
    if (isPokemon) {
        rows.push(
            ["HP", esc(d.hp)],
            ["Type", (d.types ?? []).map(typeChip).join(" ")],
            ["Level", esc(d.level)],
            ["Evolves from", esc(d.evolvesFrom)],
            ["Evolves into", list(d.evolvesTo)],
            ["Weakness", modifiers(d.weaknesses)],
            ["Resistance", modifiers(d.resistances)],
            ["Retreat cost", d.retreatCost?.length
                ? d.retreatCost.map(energyDot).join("")
                : (d.convertedRetreatCost === 0 ? "None" : "")],
            ["Pokédex no.", esc(d.nationalPokedexNumber)],
        );
    }
    rows.push(
        ["Artist", esc(d.artist)],
        ["Set", esc(d.set)],
        ["Series", esc(d.series)],
    );

    const tableRows = rows
        .filter(([, value]) => value !== "")
        .map(([label, value]) => `<tr><th scope="row">${label}</th><td>${value}</td></tr>`)
        .join("");

    return `
        <section class="panel">
            <h2>Details</h2>
            <table class="dataTable detailsTable"><tbody>${tableRows}</tbody></table>
        </section>
    `;
}

function renderMoves(d) {
    const blocks = [];
    // Cards with more than one ability list them all in "abilities".
    (d.abilities ?? (d.ability ? [d.ability] : [])).forEach(ability => {
        blocks.push(`
            <div class="move">
                <div class="moveHead">
                    <span class="abilityTag">${esc(ability.type || "Ability")}</span>
                    <span class="moveName">${esc(ability.name)}</span>
                </div>
                ${ability.text ? `<p class="moveText">${esc(ability.text)}</p>` : ""}
            </div>
        `);
    });
    (d.attacks ?? []).forEach(attack => {
        blocks.push(`
            <div class="move">
                <div class="moveHead">
                    <span class="cost">${(attack.cost ?? []).map(energyDot).join("")}</span>
                    <span class="moveName">${esc(attack.name)}</span>
                    ${attack.damage ? `<span class="damage">${esc(attack.damage)}</span>` : ""}
                </div>
                ${attack.text ? `<p class="moveText">${esc(attack.text)}</p>` : ""}
            </div>
        `);
    });
    if (!blocks.length) return "";
    return `
        <section class="panel">
            <h2>Attacks</h2>
            ${blocks.join("")}
        </section>
    `;
}

function renderCardText(d) {
    if (!Array.isArray(d.text) || !d.text.length) return "";
    return `
        <section class="panel">
            <h2>Card text</h2>
            ${d.text.map(line => `<p class="moveText">${esc(line)}</p>`).join("")}
        </section>
    `;
}

// CSS class for a condition's colored pill, e.g. "Near Mint" -> "cond-near-mint".
function conditionClass(condition) {
    return "cond-" + String(condition).toLowerCase().replace(/[^a-z]+/g, "-");
}

// ---------- Sidebar (drawer on narrow screens) ----------

function toggleSidebar(open) {
    document.body.classList.toggle("sidebarOpen", open);
}

// ---------- Keyboard ----------

document.addEventListener("keydown", e => {
    if (isModalOpen()) {
        if (e.key === "Escape") closeModal();
        return;
    }
    if (isDialogOpen()) return;     // it closes itself on Escape
    if (e.key === "Escape") {
        toggleSidebar(false);
        return;
    }
    // Arrow keys step through cards only on a card page, and never while
    // typing in a field.
    if (view !== "card" || e.target.closest("input, select, textarea")) {
        return;
    }
    if (e.key === "ArrowLeft") previousCard();
    if (e.key === "ArrowRight") nextCard();
});

// ---------- Collection editing ----------

// Display text for a stored value, taken from the matching dropdown option
// (e.g. version "Reverse / Edition 1" shows as "1st Edition").
function optionLabel(selectId, value) {
    const select = document.getElementById(selectId);
    const option = [...select.options].find(o => o.value === value);
    return option ? option.text : value;
}

// Select a value in a dropdown. If the stored value isn't one of the listed
// options, add it temporarily so editing an entry never silently changes it.
function setSelectValue(selectId, value) {
    const select = document.getElementById(selectId);
    select.querySelectorAll("option.unlisted").forEach(o => o.remove());
    if (![...select.options].some(o => o.value === value)) {
        const option = new Option(`${value} (unlisted)`, value);
        option.className = "unlisted";
        select.add(option);
    }
    select.value = value;
}

function addCollectionEntry() {
    editingIndex = null;
    setSelectValue("condition", "Near Mint");
    document.getElementById("quantity").value = 1;
    setSelectValue("language", "English");
    setSelectValue("version", "Normal");
    setValueFields({});
    openModal("Add copy");
}

function editCollectionEntry(index) {
    editingIndex = index;
    const item = currentCardData.Collection[index];
    setSelectValue("condition", item.condition);
    document.getElementById("quantity").value = item.quantity;
    setSelectValue("language", item.language);
    setSelectValue("version", item.version);
    setValueFields(item);
    openModal("Edit copy");
}

// The user's own value of a copy; its currency starts as the chosen market's.
function setValueFields(item) {
    document.getElementById("copyValue").value = item.value ?? "";
    const valued = (item.value ?? "") !== "";      // 0 is a value too
    setSelectValue("copyCurrency", valued ? item.currency ?? "USD" : MARKETS[priceMarket].currency);
}

function isModalOpen() {
    return document.body.classList.contains("modalOpen");
}

// Whether a <dialog> (save, import) is open.
function isDialogOpen() {
    return document.querySelector("dialog[open]") !== null;
}

function openModal(title) {
    document.getElementById("modalTitle").textContent = `${title} · ${currentCardData.Name}`;
    document.body.classList.add("modalOpen");
    document.getElementById("condition").focus();
}

function closeModal() {
    document.body.classList.remove("modalOpen");
}

function saveCollectionEntry() {
    const quantity = parseInt(document.getElementById("quantity").value);
    if (!(quantity >= 1)) {
        showToast("Quantity must be at least 1.", true);
        return;
    }
    const valueInput = document.getElementById("copyValue");
    if (valueInput.validity.badInput || valueInput.valueAsNumber < 0) {
        showToast("My value must be a price, or blank.", true);
        return;
    }
    const item = {
        condition: document.getElementById("condition").value,
        quantity: String(quantity),   // stored as a string, like the rest of the data
        language: document.getElementById("language").value,
        version: document.getElementById("version").value
    };
    if (valueInput.value !== "") {
        item.value = valueInput.valueAsNumber.toFixed(2);
        item.currency = document.getElementById("copyCurrency").value;
    } else if (editingIndex !== null) {
        delete currentCardData.Collection[editingIndex].value;       // cleared
        delete currentCardData.Collection[editingIndex].currency;
    }
    if (editingIndex === null) {
        currentCardData.Collection.push(item);
    } else {
        // Merge, so fields the modal doesn't edit (e.g. "notes") are kept.
        currentCardData.Collection[editingIndex] = {
            ...currentCardData.Collection[editingIndex],
            ...item
        };
    }
    saveCard();
    closeModal();
    render();
}

function removeCollectionEntry(index) {
    const item = currentCardData.Collection[index];
    if (!item) return;
    const description =
        `${item.quantity}× ${item.condition} ${item.language} ${optionLabel("version", item.version)}`;
    if (!confirm(`Remove ${description} from ${currentCardData.Name}?`)) {
        return;
    }
    currentCardData.Collection.splice(index, 1);
    saveCard();
    render();
}

async function saveCard() {
    const saved = `${currentSet.name}/${currentCard}`;
    // Prices match copies by position, so any already on their way no longer fit.
    // They're asked for again once the last save is done.
    const request = ++priceRequest;
    currentPrices = null;
    try {
        const response = await fetch("/save", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                set: currentSet.name,
                card: currentCard,
                data: currentCardData
            })
        });
        const result = await response.json().catch(() => ({}));
        if (response.ok && result.success) {
            showToast("Saved");
            if (request === priceRequest && view === "card" && saved === `${currentSet.name}/${currentCard}`) loadPrices();
            refreshChanges();   // the card is now uncommitted: show its yellow dots
        } else {
            showToast(result.message ?? "Save failed.", true);
        }
    } catch (e) {
        console.error("saveCard() failed:", e);
        showToast("Save failed: is the server running?", true);
    }
}

let toastTimer = null;
function showToast(message, isError = false) {
    const toast = document.getElementById("toast");
    toast.textContent = message;
    toast.className = "visible" + (isError ? " error" : "");
    clearTimeout(toastTimer);
    // Errors stay up longer so they aren't missed.
    toastTimer = setTimeout(() => toast.className = "", isError ? 6000 : 1800);
}

init();
