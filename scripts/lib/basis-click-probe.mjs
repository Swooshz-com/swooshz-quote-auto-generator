// Quote Basis click probe: counts the work each tick or X causes in the page.
// Shared by the CI click-budget job (scripts/playwright-basis-click-budget.mjs, on a synthetic
// real-sized quote) and Pass A of the live-data test (scripts/rehearsal-check.mjs --click-budget,
// on the copy of live). The page functions it reads (state, renderQuoteBasisMessage,
// QUOTE_SESSION_STORAGE_KEY, tabRecordKey) are the app's own globals in webapp/static/app.js.

// A deferred quote save is armed 650 ms after a click, so it must be sent within 1.5 s of the last
// click; only its answer may come later (a slow server), and the sample waits for that. Work before
// the 400 ms mark belongs to the click itself.
export const CLICK_WINDOW_MS = 1500;
export const CLICK_PHASE_MS = 400;

// The exact counts. A click that changes the quote writes one browser copy of it and renders the
// Quote Basis once; it never rewrites reference files to IndexedDB, rebuilds unchanged rows or saves
// more than once per burst. A click on a line already in that state changes and writes nothing.
// A click on one line sends only that line (#429): a line save of at most postedBytesPerLineSave, never the
// whole quote, but for a click that sets Output aside (its rows leave Output until the next Confirm) or that brings
// back a row staff deleted in Output, which may save the whole quote. A block's X or tick sends its lines, or the whole quote when they are too many for one
// line save or one of them has no id (#209).
// The byte budgets here are the CI job's first pass, on its never-reopened synthetic quote (about
// 215 KB per click, 1.3 MB per whole-quote save); any other quote gets its own (see quoteClickBudget).
export const CLICK_COUNT_BUDGET = Object.freeze({
  clickQuoteLocalStorageWrites: 1, indexedDbPuts: 0, basisRenders: 1, rebuiltRows: 0, quoteSavesPerBurst: 1,
  serialisedBytesPerClick: 256 * 1024, serialisedBytesPerIdleClick: 64 * 1024, serialisedBytesPerQuoteSave: 1.5 * 1024 * 1024,
  serialisedBytesPerLineSave: 256 * 1024, postedBytesPerLineSave: 32 * 1024,
  encodedBytesPerClick: 16 * 1024,
});

// The two ways the page saves a quote: the whole quote, and a tick or X's lines alone (#429).
export const WHOLE_QUOTE_SAVE_ROUTE = "/api/quote-sessions";
export const LINE_SAVE_ROUTE = "/api/quote-sessions/line-decisions";

// One quote save seen leaving the page, or null for any other request: its route, the reference files
// it carries and the size of its body.
export function quoteSavePost(request) {
  const route = request.method() === "POST" ? new URL(request.url()).pathname : "";
  if (route !== WHOLE_QUOTE_SAVE_ROUTE && route !== LINE_SAVE_ROUTE) return null;
  let files = -1;
  try { const body = request.postDataJSON(); files = Array.isArray(body?.draft_files) ? body.draft_files.length : 0; } catch { files = -1; }
  return { lineSave: route === LINE_SAVE_ROUTE, files, bytes: (request.postData() || "").length };
}

// The largest draft an opened quote may have, from the draft the server holds, which the app under test did not write
// (the copy's quotes were saved on live): opening fills in missing fields, a second copy would double it. A quote saved
// by an older version also holds the rendered copy of its Output rows. The page no longer saves that, so it adds nothing.
const OPENED_DRAFT_RATIO = 1.75;
export function openedDraftLimit(savedDraft) {
  const draft = savedDraft?.outputRows?.length ? { ...savedDraft, pricingMatches: [] } : savedDraft;
  return Math.floor(OPENED_DRAFT_RATIO * JSON.stringify(draft ?? null).length);
}

// The sizes of the open quote, measured before the first measured click, so nothing the clicks do can
// raise a budget. Only a click that sets Output aside has them measured again: the quote then also holds
// the rows it set aside (see probeOpenQuote).
// A reopened quote's browser copy also holds the dashboard-restore key (a JSON string
// of the whole draft), so it is about twice the draft; a quote never reopened holds the draft once.
export function measureQuoteSizes(page) {
  return page.evaluate(() => {
    const chars = (value) => (JSON.stringify(value) ?? "").length;
    const draft = currentQuoteSessionDraftState();
    const snapshot = buildSessionSnapshot();
    const total = (items, cost) => (items || []).reduce((sum, item) => sum + cost(item), 0);
    const lines = (draft.quoteBasisSections || []).flatMap((section) => (section.lines || []).map((line) => ({ section, line })));
    const rows = draft.lineItems || [];
    // A row put off without a price holds its receipt, and the page checks no price for it.
    const checkedRows = (draft.outputRows || []).filter((row) => row?.pricing_authority && !row.deferred_pricing);
    // What ticks and Xs write on the quote's own lines and rows, at its longest: a line's tag and two flags, and on its
    // row either the row's own receipt twice (a line without a price) or a re-include key of up to 14 characters.
    const flags = { tag: "Exclude", custom_pricing: true, custom_confirmed: false };
    const marks = (row) => {
      const receipt = row.unmatched_pricing_offer || row.deferred_pricing;
      return { ...(receipt ? { deferred_pricing: receipt, unmatched_pricing_offer: receipt } : {}),
        ...(row.pricing_authority?.variant === "catalog" ? { reincluded_catalog_selection: "x".repeat(14) } : {}) };
    };
    const added = (item, more) => Math.max(0, chars({ ...item, ...more }) - chars(item));
    // The same inside a text that holds the quote, where every quotation mark takes one character more.
    const addedAsText = (item, more) => Math.max(0, chars(JSON.stringify({ ...item, ...more })) - chars(JSON.stringify(item)));
    // The page looks at a row's price a second time when the row no longer has the words its price was given for, such as
    // "[ item ]" for "item": it then checks the price's own words against themselves (pricingAuthorityPresentationRow).
    const secondLook = ({ description = "", pricing_authority: { variant, context } }) =>
      (variant === "catalog" && canonicalPricingAuthorityText(description) !== canonicalPricingAuthorityText(context.description) ? 2 * chars(context) : 0);
    const basisFlags = total(lines, ({ line }) => Math.max(0, flags.tag.length - normalizeBasisTag(line.tag).length));
    const noMarks = { deferred_pricing: null, unmatched_pricing_offer: null, reincluded_catalog_selection: null };
    return {
      quote_bytes: chars(draft), quote_as_text_bytes: chars(JSON.stringify(draft)), sections_bytes: chars(draft.quoteBasisSections), basis_bytes: chars(draft.quoteBasis),
      browser_copy_bytes: chars(snapshot), restored_key_bytes: chars(snapshot.quoteSessionRestoredDraftKey), view_bytes: chars(buildWorkspaceViewSnapshot()),
      // The rendered copy of the Output rows, which the browser copy keeps and a saved draft leaves out.
      rendered_rows_bytes: Math.max(0, chars(snapshot.pricingMatches) - chars(draft.pricingMatches)), output_rows_bytes: chars(draft.outputRows),
      // The rest are costs read from the draft's own lines and rows, which its own limit bounds.
      line_flags_bytes: total(lines, ({ line }) => added(line, flags)),
      row_marks_bytes: total(rows, (row) => added(row, marks(row))),
      // Each line's tag stands in the quote's basis text too, and once a click saved the whole quote, the browser copy's
      // restore key holds all of it again, as text.
      basis_flags_bytes: basisFlags,
      restored_ticks_bytes: basisFlags + total(lines, ({ line }) => addedAsText(line, flags)) + total(rows, (row) => addedAsText(row, marks(row))),
      // A line save that sends every line: each line's entry and each row's.
      line_request_bytes: total(lines, ({ section, line }) => chars({ section_id: section.id, id: line.id || "", source_line_item_id: line.source_line_item_id || "", ...flags }))
        + total(rows, (row) => chars({ source_basis_line_id: row.source_basis_line_id, ...noMarks, ...marks(row) })),
      // One price check of every priced Output row: the words its price was given for, and its own; and a second look where it takes one.
      price_checked_rows: checkedRows.length,
      price_check_bytes: total(checkedRows, ({ source_basis_line_id = "", section = "", description = "", unit = "", pricing_keyword = "", pricing_authority }) =>
        chars(pricing_authority.context) + chars({ source_basis_line_id, section, description, unit, pricing_keyword }) + secondLook({ description, pricing_authority })),
    };
  });
}

// The small calls of one click or save that no size below covers: the view, the browser copy's own fields and
// the fixed part of a line save, 800 to 1,250 characters.
export const SMALL_CALLS_BYTES = 2 * 1024;
// A quote opens before its pictures (#429). Settles once the page has them, or could not read them: it renders once more then.
// An app from before that opens a quote with its pictures.
export const picturesHere = (page) => page.waitForFunction(() => !draftFileContents.picturesAreComing?.(), null, { timeout: 60000 });
// A click checks each priced Output row four times: twice for the Excel button and twice for the PDF button. A
// whole-quote save does too, for the dashboard's totals; a line save checks none.
export const PRICE_CHECKS = 4;
// What the browser copy holds besides the draft and the restore key (ledger revisions, ids): 920 to 2,270.
export const COPY_EXTRA_BYTES = 8 * 1024;
// The workspace view holds ids and dashboard choices, no quote data: 668 characters.
export const VIEW_BYTES = 4 * 1024;
// One save copies the draft, builds two comparison keys (two serialisations each) and posts it.
const DRAFT_SERIALISATIONS_PER_SAVE = 6;

// The basis texts a click or a line save, and a whole-quote save, writes beside the copies of the quote.
const BASIS_TEXTS_PER_CLICK = 2;
const BASIS_TEXTS_PER_SAVE = 4;

// What ticks and Xs since the quote was measured can have added to each copy of it, and to its browser copy, which holds
// it once more as its restore key after a click saved the whole quote.
export const ticksInDraft = (sizes) => sizes.line_flags_bytes + sizes.row_marks_bytes + sizes.basis_flags_bytes;
export const ticksInBrowserCopy = (sizes) => ticksInDraft(sizes) + sizes.restored_ticks_bytes;
const copyAndTexts = (sizes) => SMALL_CALLS_BYTES + ticksInBrowserCopy(sizes) + BASIS_TEXTS_PER_CLICK * sizes.basis_flags_bytes;
const clickAllowance = (sizes) => copyAndTexts(sizes) + sizes.line_flags_bytes + PRICE_CHECKS * sizes.price_check_bytes;
const idleAllowance = (sizes) => SMALL_CALLS_BYTES + sizes.line_flags_bytes;
const lineSaveAllowance = (sizes) => copyAndTexts(sizes) + sizes.line_request_bytes;
const quoteSaveAllowance = (sizes) => SMALL_CALLS_BYTES + DRAFT_SERIALISATIONS_PER_SAVE * ticksInDraft(sizes) + ticksInBrowserCopy(sizes)
  + BASIS_TEXTS_PER_SAVE * sizes.basis_flags_bytes + PRICE_CHECKS * sizes.price_check_bytes;
// The most a click and its line save, or a whole-quote save, may serialise beyond exact copies.
export const rowAndLineAllowance = (sizes) => Math.max(clickAllowance(sizes) + lineSaveAllowance(sizes), quoteSaveAllowance(sizes));

// The byte budgets of a measured quote. A changing click: one browser copy, the section clone and two
// basis projections. A click with nothing to change: the section clone alone. A whole-quote save: the
// draft six times, one browser copy and four basis projections. A line save: its own small request
// and the browser copy and two basis projections its acknowledgement writes. Each is exact but for the
// allowances above. Those of a click and its line save together, and of a whole-quote save, are smaller than one
// copy of the quote (judgeQuoteSizes), so one extra copy goes over whatever the quote's size.
export function quoteClickBudget(sizes) {
  return {
    ...CLICK_COUNT_BUDGET,
    serialisedBytesPerClick: sizes.browser_copy_bytes + sizes.sections_bytes + BASIS_TEXTS_PER_CLICK * sizes.basis_bytes + clickAllowance(sizes),
    serialisedBytesPerIdleClick: sizes.sections_bytes + idleAllowance(sizes),
    serialisedBytesPerQuoteSave: DRAFT_SERIALISATIONS_PER_SAVE * sizes.quote_bytes + sizes.browser_copy_bytes + BASIS_TEXTS_PER_SAVE * sizes.basis_bytes + quoteSaveAllowance(sizes),
    serialisedBytesPerLineSave: sizes.browser_copy_bytes + BASIS_TEXTS_PER_CLICK * sizes.basis_bytes + lineSaveAllowance(sizes),
  };
}

// Every size a budget adds is bounded, so a fault that is there before the sizes are read cannot raise
// its own budget:
// - the draft by the caller's limit, which the page does not set (Pass A: the quote as live saved it;
//   CI: a constant of its synthetic quote);
// - the sections and the basis by the draft they are read from;
// - the restore key by that draft as a JSON string, and the browser copy by the draft, the key, the rendered
//   Output rows and COPY_EXTRA_BYTES;
// - the rendered Output rows by the draft's own Output rows;
// - what its lines and rows cost, read from that draft, by one copy of it: their allowance never reaches its size;
// - the view by VIEW_BYTES; no budget adds its size.
export function judgeQuoteSizes(sizes, draftLimit, check) {
  check(Number.isSafeInteger(draftLimit) && sizes.quote_bytes <= draftLimit, "the draft is larger than the quote it was opened from allows", { ...sizes, draft_limit: draftLimit });
  check(sizes.restored_key_bytes <= sizes.quote_as_text_bytes + COPY_EXTRA_BYTES, "the browser copy's restore key is larger than one copy of the quote", sizes);
  check(sizes.browser_copy_bytes - sizes.restored_key_bytes <= sizes.quote_bytes + sizes.rendered_rows_bytes + COPY_EXTRA_BYTES, "the browser copy holds the quote more than once beside its restore key", sizes);
  check(sizes.rendered_rows_bytes <= sizes.output_rows_bytes + COPY_EXTRA_BYTES, "the browser copy's rendered Output rows are larger than the quote's Output rows", sizes);
  check(rowAndLineAllowance(sizes) < sizes.quote_bytes, "the allowances for rows and lines are as large as the quote", sizes);
  check(sizes.view_bytes <= VIEW_BYTES, "the workspace view holds more than ids and dashboard choices", sizes);
}

// Probes in the page. Each counts only while armed, so the caller's own page reads never count.
export function installClickProbe(page) {
  return page.evaluate(() => {
    const probe = window.__clickProbe = { armed: false, events: [], writers: [], clickStates: [] };
    const log = (kind, amount = 1) => { if (probe.armed) probe.events.push({ kind, at: performance.now(), amount }); };
    const setItem = Storage.prototype.setItem;
    // Name the code that wrote, so a failure says where an extra write came from.
    const caller = () => (new Error().stack || "").split("\n").slice(3, 7).map((frame) => (frame.match(/at (\S+)/) || [])[1] || "?").join("<");
    // The tab's own browser copy (#209); an app from before per-tab copies writes the plain key.
    const quoteKey = typeof tabRecordKey === "function" ? tabRecordKey(QUOTE_SESSION_STORAGE_KEY) : QUOTE_SESSION_STORAGE_KEY;
    Storage.prototype.setItem = function (key, value) {
      if (key === quoteKey && probe.armed) { log("quoteLocalStorageWrite"); probe.writers.push(caller()); }
      return setItem.call(this, key, value);
    };
    const put = IDBObjectStore.prototype.put;
    IDBObjectStore.prototype.put = function (...values) { log("indexedDbPut"); return put.apply(this, values); };
    const stringify = JSON.stringify;
    JSON.stringify = function (...values) { const text = stringify.apply(this, values); if (typeof text === "string") log("serialisedBytes", text.length); return text; };
    const encode = TextEncoder.prototype.encode;
    TextEncoder.prototype.encode = function (...values) { const bytes = encode.apply(this, values); log("encodedBytes", bytes.byteLength); return bytes; };
    // A render may re-enter itself once to build its pricing index; count only the outer call.
    const render = window.renderQuoteBasisMessage;
    let depth = 0;
    window.renderQuoteBasisMessage = function (...values) {
      if (!depth) log("basisRender");
      depth += 1;
      try { return render.apply(this, values); } finally { depth -= 1; }
    };
    // Whether each click changed the quote: its sections and rows just before the app handles the
    // click and once it has. A click that changed nothing must have had nothing to change, judged
    // here both by the line's own tag and confirmation and by the app's own plan for that click, so
    // neither a click dropped after the plan nor a plan that finds nothing counts as nothing to change.
    const quoteNow = () => stringify([state.quoteBasisSections, state.lineItems]);
    const settled = (line, wanted) => {
      const tag = normalizeBasisTag(line.tag);
      const custom = isCustomPricingBasisLine(line);
      if (wanted === "Exclude") return tag === "Exclude" && !(custom && line.custom_confirmed);
      return (tag === wanted || tag === "Custom") && (!custom || Boolean(line.custom_confirmed));
    };
    const linesToChange = (target) => {
      const button = target?.closest?.("#basisReviewSurface [data-basis-section-action], #basisReviewSurface [data-basis-tag]");
      const section = state.quoteBasisSections.find((item) => item.id === button?.dataset.basisSection);
      if (!section) return 1;
      const { basisSectionAction: blockAction, basisSectionGroup: group, basisTag, basisLineIndex } = button.dataset;
      const lines = blockAction
        ? withBasisPricingIndex(() => section.lines.filter((line) => !group || (!basisLineIsInformationalDimension(line) && basisPricingGroup(line, section) === group)))
        : [section.lines[Number(basisLineIndex)]];
      const unsettled = lines.filter((line) => !line || !settled(line, blockAction || basisTag)).length;
      const plan = () => (blockAction ? planBasisTagChanges(section.id, blockAction, null, group || null) : planBasisTagChanges(section.id, normalizeBasisTag(basisTag), Number(basisLineIndex)));
      return unsettled || (withBasisPricingIndex(plan) ? 1 : 0);
    };
    document.addEventListener("click", (event) => {
      log("click");
      if (!probe.armed) return;
      const entry = { changed: null, linesToChange: 0, outputSetAside: false, deletedRowLine: false };
      probe.clickStates.push(entry);
      const before = quoteNow();
      const outputRows = state.outputRows.length;
      // The lines whose row staff deleted in Output: an X or tick of one brings its row back (#260 row 27).
      const deleted = new Set(HeldOutput.deletedIds());
      const deletedLines = () => stringify(state.quoteBasisSections.flatMap((section) => (section.lines || []).filter((line) => deleted.has(line.id))));
      const deletedBefore = deletedLines();
      setTimeout(() => {
        entry.changed = quoteNow() !== before;
        entry.deletedRowLine = deletedLines() !== deletedBefore;
        entry.outputSetAside = outputRows > 0 && state.outputRows.length === 0;
        if (entry.changed) return;
        // The app's own functions, read while nothing is counted.
        const armed = probe.armed;
        probe.armed = false;
        // A read that throws leaves the click ignored, never "nothing to change".
        entry.linesToChange = 1;
        try { entry.linesToChange = linesToChange(event.target); } finally { probe.armed = armed; }
      }, 0);
    }, true);
    new PerformanceObserver((list) => { for (const entry of list.getEntries()) if (probe.armed) probe.events.push({ kind: "longFrame", at: entry.startTime, amount: entry.duration }); })
      .observe({ type: "long-animation-frame" });
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) if (probe.armed && ["pointerdown", "pointerup", "mousedown", "mouseup", "click"].includes(entry.name)) probe.events.push({ kind: "inputToPaint", at: entry.startTime, amount: entry.duration });
    }).observe({ type: "event", durationThreshold: 16 });
  });
}

// Rows the clicks changed may be redrawn; every other row must keep its DOM node.
export function armClickProbe(page, touched = []) {
  return page.evaluate((touched) => {
    window.__touchedRows = new Set(touched);
    window.__rowsBefore = new Map([...document.querySelectorAll("#basisReviewSurface li[data-basis-key]")].map((row) => [row.dataset.basisKey, { row, html: row.outerHTML }]));
    window.__clickProbe.events = [];
    window.__clickProbe.writers = [];
    window.__clickProbe.clickStates = [];
    window.__ownerUatProfile = {};
    window.__clickProbe.armed = true;
  }, touched);
}

export function readClickProbe(page, phaseMs = CLICK_PHASE_MS) {
  return page.evaluate((phaseMs) => {
    const probe = window.__clickProbe;
    probe.armed = false;
    const clicks = probe.events.filter((event) => event.kind === "click").map((event) => event.at);
    // A long frame starts before the click handler runs, so the click's own frame begins up to 100 ms earlier.
    const inClickPhase = (at) => clicks.some((click) => at >= click - 100 && at < click + phaseMs);
    const sum = (kind, phase = null) => probe.events.filter((event) => event.kind === kind && (phase === null || inClickPhase(event.at) === phase)).reduce((total, event) => total + event.amount, 0);
    let rebuilt = 0, kept = 0;
    for (const row of document.querySelectorAll("#basisReviewSurface li[data-basis-key]")) {
      const before = window.__rowsBefore.get(row.dataset.basisKey);
      if (!before || before.html !== row.outerHTML || window.__touchedRows.has(row.dataset.basisKey)) continue;
      if (before.row === row) kept += 1; else rebuilt += 1;
    }
    const profileMs = Object.fromEntries(Object.entries(window.__ownerUatProfile || {}).map(([name, entry]) => [name, Math.round(entry.ms)]));
    // A partial redraw must leave exactly the DOM a full render of the same state gives.
    const fresh = document.createElement("div");
    fresh.innerHTML = renderQuoteBasisMessage(state.quoteBasis, "edited");
    return {
      matchesFullRender: fresh.innerHTML === document.querySelector("#basisReviewSurface").innerHTML,
      writers: probe.writers,
      // Time per app function (the CI carrier wraps them; add more with --profile=name,name).
      profileMs,
      clicks: clicks.length,
      changingClicks: probe.clickStates.filter((entry) => entry.changed === true).length,
      // Nothing to change: the lines were already in the clicked state. Ignored: they were not.
      idleClicks: probe.clickStates.filter((entry) => entry.changed === false && entry.linesToChange === 0).length,
      ignoredClicks: probe.clickStates.filter((entry) => entry.changed === false && entry.linesToChange > 0).length,
      outputSetAside: probe.clickStates.filter((entry) => entry.outputSetAside).length,
      deletedRowLines: probe.clickStates.filter((entry) => entry.deletedRowLine).length,
      clickQuoteLocalStorageWrites: sum("quoteLocalStorageWrite", true),
      quoteLocalStorageWrites: sum("quoteLocalStorageWrite"),
      indexedDbPuts: sum("indexedDbPut"),
      basisRenders: sum("basisRender"),
      serialisedBytes: sum("serialisedBytes"),
      encodedBytes: sum("encodedBytes"),
      inputToPaintMs: Math.max(0, ...probe.events.filter((event) => event.kind === "inputToPaint").map((event) => event.amount)),
      clickFrames: probe.events.filter((event) => event.kind === "longFrame" && inClickPhase(event.at)).map((event) => Math.round(event.amount)),
      laterFrames: probe.events.filter((event) => event.kind === "longFrame" && !inClickPhase(event.at)).map((event) => Math.round(event.amount)),
      rebuiltRows: rebuilt, keptRows: kept,
    };
  }, phaseMs);
}

// The exact checks; they block. `posts` are the quote saves seen during the sample.
export function judgeClickCounts(sample, posts, budget, check) {
  const label = sample.group + ":" + sample.action;
  check(sample.clicks === sample.expectedClicks, label + " click was not seen by the page", sample.clicks);
  check(sample.changingClicks + sample.idleClicks === sample.clicks, label + " changed nothing although a line it acts on was not in that state yet",
    { changing: sample.changingClicks, nothing_to_change: sample.idleClicks, ignored: sample.ignoredClicks });
  check(sample.clickQuoteLocalStorageWrites <= budget.clickQuoteLocalStorageWrites * sample.changingClicks, label + " wrote the quote to browser storage more than once per click that changed it",
    { writes: sample.clickQuoteLocalStorageWrites, changing: sample.changingClicks });
  // Any time in the sample: on a slow machine the click's own write can come after the click phase. A
  // save's acknowledgement is its own write, so it never stands in for the click's.
  check(sample.quoteLocalStorageWrites >= sample.changingClicks + posts.length, label + " changed the quote without writing it to browser storage",
    { writes: sample.quoteLocalStorageWrites, changing: sample.changingClicks, saves: posts.length });
  // A deferred quote save writes its acknowledgement once; nothing else may write after the click.
  check(sample.quoteLocalStorageWrites <= sample.changingClicks + posts.length, label + " wrote the quote to browser storage outside the click and its save", { writes: sample.quoteLocalStorageWrites, writers: sample.writers });
  check(sample.indexedDbPuts === budget.indexedDbPuts, label + " rewrote unchanged reference files to IndexedDB", sample.indexedDbPuts);
  check(sample.basisRenders <= budget.basisRenders * sample.clicks, label + " rendered the Quote Basis more than once per click", sample.basisRenders);
  check(sample.matchesFullRender, label + " left the Quote Basis different from a full render of the same state");
  check(sample.rebuiltRows === budget.rebuiltRows, label + " rebuilt unchanged basis rows", { rebuilt: sample.rebuiltRows, kept: sample.keptRows });
  // Only the clicks the probe made and the saves a burst may make add to the budget.
  const changing = Math.min(sample.changingClicks, sample.expectedClicks);
  const allowed = budget.serialisedBytesPerClick * changing + budget.serialisedBytesPerIdleClick * (sample.expectedClicks - changing)
    + posts.slice(0, budget.quoteSavesPerBurst).reduce((total, post) => total + (post.lineSave ? budget.serialisedBytesPerLineSave : budget.serialisedBytesPerQuoteSave), 0);
  check(sample.serialisedBytes <= allowed, label + " serialised too much data", { serialised: sample.serialisedBytes, allowed });
  check(sample.encodedBytes <= budget.encodedBytesPerClick * sample.clicks, label + " text-encoded too much data", sample.encodedBytes);
  check(posts.length <= budget.quoteSavesPerBurst, label + " saved the quote more than once", posts.length);
  check(sample.lateSaves === 0, label + " sent a quote save after the " + CLICK_WINDOW_MS + " ms click window", sample.lateSaves);
  check(posts.every((post) => post.files === 0), label + " sent reference files the server already has", posts.map((post) => post.files));
  const block = sample.action.startsWith("block_");
  check(block || sample.outputSetAside > 0 || sample.deletedRowLines > 0 || posts.every((post) => post.lineSave), label + " saved the whole quote instead of only its lines", posts.length);
  check(block || posts.every((post) => !post.lineSave || post.bytes <= budget.postedBytesPerLineSave), label + " sent a line save larger than its lines need",
    posts.map((post) => post.bytes));
}

// Where a basis line is now, by its id.
export function basisTarget(page, lineId) {
  return page.evaluate((id) => {
    for (const section of state.quoteBasisSections) {
      const index = (section.lines || []).findIndex((line) => line.id === id);
      if (index >= 0) {
        const row = document.querySelector('#basisReviewSurface li[data-basis-key="' + CSS.escape(id) + '"]');
        return { section: section.id, index, tag: normalizeBasisTag(section.lines[index].tag), group: row?.closest(".basis-review-grid")?.getAttribute("aria-label") || "" };
      }
    }
    return null;
  }, lineId);
}

export async function lineButton(page, lineId, exclude) {
  const at = await basisTarget(page, lineId);
  if (!at) throw new Error("basis line missing: " + lineId);
  return page.locator('#basisReviewSurface [data-basis-section="' + at.section + '"][data-basis-line-index="' + at.index + '"]'
    + (exclude ? '[data-basis-tag="Exclude"]' : "[data-basis-tag]:not([data-basis-tag='Exclude'])")).first();
}

export async function blockButton(page, lineId, action) {
  const at = await basisTarget(page, lineId);
  if (!at?.group) throw new Error("basis line has no group: " + lineId);
  return page.locator('#basisReviewSurface .basis-review-grid[aria-label="' + at.group + '"] .basis-review-item[data-basis-key="' + at.group + ":" + at.section + '"] [data-basis-section-action="' + action + '"]').first();
}

// Basis line ids shown in one group (Matched, Review or Unmatched), optionally only those with a prefix.
export function linesIn(page, group, prefix = "") {
  return page.evaluate(({ group, prefix }) => [...document.querySelectorAll('#basisReviewSurface .basis-review-grid[aria-label="' + group + '"] li[data-basis-key]')]
    .map((row) => row.dataset.basisKey).filter((key) => key.startsWith(prefix)), { group, prefix });
}

// A slow server's answer to a quote save lands in the sample that caused it, never in the next one.
// Only the answer may be late: a save sent after the click window fails its sample (lateSaves).
const finishQuoteSaves = (page) => page.waitForFunction(() => !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise && !appIsBusy(), null, { timeout: 30000 });

// One sample: arm, click, wait out the click window and the answer to a save sent in it, read and judge.
// `quotePosts` is the caller's live list of quote saves; `judge(sample, posts)`, awaited, adds the caller's checks.
export async function measureClicks(page, { group, action, clicks, expectedClicks = 1, touched = [], quotePosts, judge }) {
  // The page spaces its saves once there are many in a minute (#209); a click then would be sent later than the click window.
  await page.waitForFunction(() => quoteSavePace.waitMs() === 0, null, { timeout: 10000 });
  const postsBefore = quotePosts.length;
  await armClickProbe(page, touched);
  for (const [index, click] of clicks.entries()) {
    if (index) await page.waitForTimeout(200);
    await (await click()).click();
  }
  await page.waitForTimeout(CLICK_WINDOW_MS);
  const postsInWindow = quotePosts.length;
  await finishQuoteSaves(page);
  const sample = { group, action, expectedClicks, ...(await readClickProbe(page)) };
  const posts = quotePosts.slice(postsBefore);
  sample.quoteSaves = posts.length;
  sample.savedRequestBytes = posts.map((post) => post.bytes);
  sample.lateSaves = quotePosts.length - postsInWindow;
  await judge(sample, posts);
  return sample;
}

// The four clicks every group gets: X then tick on one line, then the block's X and tick.
export function groupActions(page, lineId) {
  return [
    ["line_cross", () => lineButton(page, lineId, true)],
    ["line_tick", () => lineButton(page, lineId, false)],
    ["block_cross", () => blockButton(page, lineId, "Exclude")],
    ["block_tick", () => blockButton(page, lineId, "Include")],
  ];
}

// One sample's facts for a result file: counts and timings only, never quote text. Timings vary
// with the machine: recorded, never judged here.
export const clickFacts = (sample) => ({
  group: sample.group, action: sample.action, clicks: sample.clicks,
  clicks_that_changed: sample.changingClicks, clicks_with_nothing_to_change: sample.idleClicks, clicks_ignored: sample.ignoredClicks,
  output_set_aside: sample.outputSetAside, deleted_row_lines: sample.deletedRowLines,
  quote_local_storage_writes: sample.quoteLocalStorageWrites, indexed_db_puts: sample.indexedDbPuts, basis_renders: sample.basisRenders,
  rebuilt_rows: sample.rebuiltRows, kept_rows: sample.keptRows, matches_full_render: sample.matchesFullRender,
  serialised_bytes: sample.serialisedBytes, encoded_bytes: sample.encodedBytes, quote_saves: sample.quoteSaves, late_saves: sample.lateSaves,
  saved_request_bytes: sample.savedRequestBytes,
  input_to_paint_ms: Math.round(sample.inputToPaintMs), longest_frame_ms: Math.max(0, ...sample.clickFrames, ...sample.laterFrames),
});

// The whole probe of the quote shown in Quote Basis: its own size and budgets, the four clicks in
// every group, then five fast clicks on three lines of the largest group and of Unmatched, whose
// clicks save: five clicks arm one save, not five. A click that sets Output aside leaves a larger quote that
// holds the rows it set aside: its sizes are measured and held to the same limits again, and it and the clicks
// after it are judged on them. `draftLimit` is the largest draft this quote may
// have (see judgeQuoteSizes). `facts` is filled as it goes, so a probe that stops half way keeps what
// it measured.
export async function probeOpenQuote(page, { quotePosts, facts, check, draftLimit }) {
  await picturesHere(page);
  // Any save that opening Quote Basis armed finishes before the first measured click.
  await page.waitForTimeout(CLICK_WINDOW_MS);
  await finishQuoteSaves(page);
  let sizes = await measureQuoteSizes(page);
  let budget = quoteClickBudget(sizes);
  Object.assign(facts, { ...sizes, draft_limit: draftLimit, budget, groups: {}, samples: [], bursts: [] });
  judgeQuoteSizes(sizes, draftLimit, check);
  await installClickProbe(page);
  const judge = async (sample, posts) => {
    if (!sample.outputSetAside) return judgeClickCounts(sample, posts, budget, check);
    const checked = sizes.price_check_bytes;
    sizes = await measureQuoteSizes(page);
    judgeQuoteSizes(sizes, draftLimit, check);
    budget = quoteClickBudget(sizes);
    facts.after_output_set_aside = { ...sizes, budget };
    // The click clears Output before it checks a price; only clicks before it in the same sample checked those rows.
    return judgeClickCounts(sample, posts, quoteClickBudget({ ...sizes, price_check_bytes: sample.clicks > 1 ? checked : 0 }), check);
  };
  const measure = async (options) => clickFacts(await measureClicks(page, { ...options, quotePosts, judge }));
  for (const group of ["Matched", "Review", "Unmatched"]) {
    const lines = await linesIn(page, group);
    facts.groups[group] = lines.length;
    if (!lines.length) continue;
    const first = facts.samples.length;
    for (const [action, click] of groupActions(page, lines[0])) facts.samples.push(await measure({ group, action, clicks: [click] }));
    check(facts.samples.slice(first).some((sample) => sample.clicks_that_changed > 0), group + " clicks all had nothing to change, so the group was not measured");
  }
  check(facts.samples.length > 0, "the quote shows no basis line to click");
  const largest = Object.entries(facts.groups).sort((a, b) => b[1] - a[1])[0][0];
  for (const group of new Set([largest, "Unmatched"])) {
    const three = (await linesIn(page, group)).slice(0, 3);
    if (three.length < 3) continue;
    // Each line is turned to what it is not, X or tick, and two of them back, so all five clicks change something. A click that
    // changes nothing puts no save off: with two of them in a row, the page rightly saves before the burst is over.
    const crossed = [];
    for (const lineId of three) crossed.push((await basisTarget(page, lineId)).tag === "Exclude");
    const turn = (at) => () => lineButton(page, three[at], !crossed[at]);
    const turnBack = (at) => () => lineButton(page, three[at], crossed[at]);
    const burst = await measure({ group, action: "burst", expectedClicks: 5, touched: three, clicks: [turn(0), turn(1), turn(2), turnBack(0), turnBack(1)] });
    facts.bursts.push(burst);
    check(burst.clicks_that_changed > 0, group + " burst clicks all had nothing to change, so the burst was not measured");
  }
  return { sizes, budget };
}
