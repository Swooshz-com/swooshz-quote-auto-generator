// Runs the page's own code in a VM against the app's own local server, for the booth size card of a saved quote (#260):
// save, open from the Dashboard as another browser does, Apply, Discard and Duplicate. Only screen effects and the
// Customer fields, which it takes from the input, are stand-ins. Reads {base_url, headers, details, reference,
// profile_id, steps} as JSON from stdin and prints what each step gives.
const fs = require("node:fs"), vm = require("node:vm");
const source = fs.readFileSync("webapp/static/app.js", "utf8");
const inputText = fs.readFileSync(0, "utf8"), input = JSON.parse(inputText);
const top = (pattern) => [...source.matchAll(pattern)];
const funcs = top(/^(?:async )?function ([A-Za-z0-9_]+)\([^]*?^}/gm).map((m) => m[0]);
const declarations = top(/^(?:const|let) ([A-Za-z0-9_]+)[^]*?(?=^(?:async function|function|const|let|class|boot\(\))\b)/gm)
  .filter((m) => m[1] !== "state" && m[1] !== "elements").map((m) => m[0]);
const classes = top(/^class [A-Za-z0-9_]+ [^]*?^}/gm).map((m) => m[0]);
const ignored = new Proxy(function () {}, {
  get: (target, key) => (key === Symbol.toPrimitive ? () => "" : key === "length" ? 0 : key === "then" ? undefined : ignored),
  apply: () => ignored, set: () => true,
});
const store = new Map();
const storage = { get length() { return store.size; }, key: (index) => [...store.keys()][index] ?? null,
  getItem: (key) => store.get(key) ?? null, setItem: (key, value) => store.set(key, String(value)), removeItem: (key) => store.delete(key) };
const saves = [], posts = [];
const http = async (method, url, body) => {
  const response = await fetch(input.base_url + url, { method, headers: { ...input.headers, "Content-Type": "application/json" }, ...(body ? { body: JSON.stringify(body) } : {}) });
  if (method === "POST" && url === "/api/quote-sessions") saves.push(response.status);
  if (method === "POST") posts.push(`${url} ${response.status}`);
  return JSON.stringify({ ok: response.ok, status: response.status, data: JSON.parse(await response.text()) });
};
const knownDetails = { value: input.details.project.known_details };
const ctx = { inputText, console, http, saves, posts, URL, URLSearchParams, TextEncoder, structuredClone, setTimeout, clearTimeout, AbortSignal, crypto: globalThis.crypto,
  CSS: { escape: String }, MutationObserver: function () { return { observe() {} }; }, localStorage: storage, document: ignored,
  window: { localStorage: storage, sessionStorage: storage, setTimeout: () => 0, clearTimeout() {}, crypto: globalThis.crypto, location: { origin: input.base_url }, addEventListener() {} },
  elements: new Proxy({}, { get: (target, key) => (key === "knownDetails" ? knownDetails : ignored), set: () => true }),
  quoteTemplatesSettings: ignored, pricingReferenceTemplateTag: ignored, finish: (value) => process.stdout.write(JSON.stringify(value)) };
vm.createContext(ctx);
vm.runInContext([...classes, ...declarations, ...funcs].join("\n"), ctx);
vm.runInContext(`
const input = JSON.parse(inputText);
var state = ${source.match(/^const state = (\{[^]*?^\});/m)[1]};
const emptyPage = JSON.stringify(state);
let details = input.details;
collectQuoteDetails = () => JSON.parse(JSON.stringify(details));
applyQuoteDetails = (value) => { details = JSON.parse(JSON.stringify(value)); };
quoteDetailsWithSessionLogoMetadata = (value) => value;
quoteDetailsWithFallbackDefaults = (defaults, value) => value;
restoreQuoteDetailsLogo = async (value) => value;
collectQuoteCurrency = () => "SGD"; collectQuoteExchangeRate = () => 1; collectTaxDetails = () => ({ label: "GST", rate: 0.09 });
quoteCommercialReviewRequired = () => false; quoteCommercialRestorationReviewReason = () => "";
appIsBusy = () => false; commitActiveOutputEditor = () => "committed"; missingDetailFields = () => [];
customerStepCheckpointIsCurrent = () => true; restampCopiedCustomerStepCheckpoint = () => true;
persistSessionFiles = async () => {}; loadSessionFileMap = async () => new Map();
hydrateProfileLogoFingerprints = async ({ profiles, companyProfiles }) => ({ profiles, companyProfiles });
["setDownloadFiles", "updateDownloadButton", "syncControlStates", "renderMatchSummary", "renderPricingMatches", "setResultStatus", "showBlockedAction", "showAiRunningBanner",
 "clearAiFailureBanner", "renderQuoteDashboard", "scrollDashboardSessionIntoView", "renderMessages", "setDashboardLoadingState", "renderFiles", "renderProfileOptions", "renderPresetOptions",
 "showQuoteFlow", "setSidePanel", "renderQuoteCommercialReviewState", "logClientEvent", "clearPricingReviewMessages", "forgetQuoteErrors", "saveWorkspaceViewState", "saySavedQuoteDiffers",
 "waitForUiPaint", "showQuoteNotSavedModal"].forEach((name) => { globalThis[name] = () => {}; });
let basisHtml = "", olderRows = [];
updateQuoteBasisCard = () => { basisHtml = renderQuoteBasisMessage(state.quoteBasis, state.draftSource || "restored"); };
postJson = async (url, body) => JSON.parse(await http("POST", url, body));
getJson = async (url) => JSON.parse(await http("GET", url));
const look = () => {
  updateQuoteBasisCard();
  const lines = state.quoteBasisSections.flatMap((section) => section.lines);
  return { card: (/Booth size from Known details: ([^<]+)</.exec(basisHtml) || [])[1] || "", decision: state.knownDetailsSize.decision, booth: state.boothDimensions.booth_size,
    carpet: [Number(lines.find((line) => line.id === "carpet").quantity), state.lineItems.find((row) => row.source_basis_line_id === "carpet")?.approved_quote_amount ?? null] };
};
const place = (id) => { const section = state.quoteBasisSections.find((entry) => entry.lines.some((line) => line.id === id)); return { section, index: section.lines.findIndex((line) => line.id === id) }; };
const steps = {
  // A new quote with its analysis on Quote Basis.
  async analysed([id, draft]) {
    Object.assign(state, { quoteSessionId: id, pricingDraftVersion: "create", quoteSessionDraftSaveStarted: true, images: [{ name: "synthetic.png", type: "image/png", size: 1, session_file_key: "k1" }],
      profileId: input.profile_id, pricingReferenceId: input.reference.id, pricingReferenceSource: input.reference.source, quoteCommercialLifecycle: "NEW_UNINITIALISED" });
    applyAnalysedDraft(draft);
    state.boothDimensions = normalizeBoothDimensions(draft.project);
    state.knownDetailsSize = { proposal: normalizeKnownDetailsSizeProposal(draft.known_details_size_proposal), decision: null };
    captureOriginalAnalysisSnapshot(draft);
    setWorkflowStage("basis_review");
    return look();
  },
  // Staff press Re-Analyse, and this is its answer. Until the next Confirm the quote opened again shows the rows of before
  // it: renderPricingMatches, left out here, puts them back from the last ones it drew (olderOutput).
  async reanalysed(draft) { olderRows = JSON.parse(JSON.stringify(state.outputRows)); applyAnalysedDraft(draft); captureOriginalAnalysisSnapshot(draft); setWorkflowStage("basis_review"); return look(); },
  async olderOutput() { state.outputRows = olderRows.map((row) => normalizeRestoredPricingRow(row, normalizeOutputRow)); return { older: outputIsOlder() }; },
  async save() { const failure = {}; const saved = await saveCurrentQuoteSession({ includeDraftState: true, saveFailure: failure }); return { saved: Boolean(saved), status: failure.failure?.status || 200 }; },
  // Another browser: nothing of this page is left, only the saved quote.
  async open(id) {
    state = JSON.parse(emptyPage); Object.assign(state, { browserRecoveryScope: "another-browser", isBooting: false }); store.clear();
    await loadProfiles();
    await modifyDashboardQuote(id);
    return look();
  },
  // The first page load after an update, in the browser an earlier build ran in: that build's one shared copy of the open
  // quote, whose card says nothing of the floor check.
  async updated() {
    const copy = JSON.parse(JSON.stringify(buildSessionSnapshot()));
    delete copy.knownDetailsSize.proposal.floor_checked;
    state = JSON.parse(emptyPage); Object.assign(state, { browserRecoveryScope: copy.browserRecoveryScope, isBooting: false }); store.clear();
    localStorage.setItem("swooshz_quote_session_v1", JSON.stringify(copy));
    await loadProfiles();
    return { adopted: browserTabRecovery.adoptLegacyRecords(), restored: await restoreSessionState(), ...look() };
  },
  async decide(action) { const before = saves.length; await decideKnownDetailsSize(action); return { ...look(), saves: saves.slice(before) }; },
  // What Quote Basis says of each line: ticked, open or left out, its quantity and its words; the first match offered; and why Confirm would refuse.
  async lines() {
    return { block: basisConfirmBlockReason(), findings: (state.analysisFindings || []).map((finding) => finding.text),
      ...Object.fromEntries(state.quoteBasisSections.flatMap((section) => section.lines).filter((line) => line.id).map((line) => [line.id,
        [normalizeBasisTag(line.tag) === "Exclude" ? "left out" : basisLineAllowsOutput(line) ? "ticked" : "open", Number(line.quantity), line.text, line.possible_pricing_matches?.[0]?.pricing_keyword || ""]])) };
  },
  // Staff press the tick or X of one line.
  // The same press after a save, and with its own save: what it sent.
  async tagSaved([id, tag]) {
    clearQuoteSessionDraftSaveTimer(); const { section, index } = place(id), before = posts.length;
    applyBasisTag(section.id, tag, index); sendQueuedQuoteSave(clearQuoteSessionDraftSaveTimer()); await quoteSessionDraftSavePromise;
    return { sent: posts.slice(before) };
  },
  async tag([id, tag]) { const { section, index } = place(id); applyBasisTag(section.id, tag, index); return look(); },
  // Staff press the tick or X of a block: one group's lines of each section it has.
  async block([group, tag]) { for (const section of [...state.quoteBasisSections]) retagBasisSectionConfirmLines(section.id, tag, group); return look(); },
  // Staff type a quantity in the line's quantity box.
  async type([id, text]) { const { section, index } = place(id); return applyBasisFreeQuantity(section.id, index, text); },
  // Staff accept Re's change of the line: its words, its quantity or both.
  async revise([id, change]) {
    const { section, index } = place(id), sections = cloneQuoteBasisSections(state.quoteBasisSections);
    sections.find((entry) => entry.id === section.id).lines[index] = { ...section.lines[index], ...change };
    const revised = applyRevisedRow({ quoteBasisSections: sections, _origin: { quoteBasisSections: state.quoteBasisSections, selector: { sectionId: section.id, lineIndex: index } } });
    Object.assign(state, { quoteBasisSections: revised.sections, quoteBasis: quoteBasisFromSections(revised.sections), lineItems: revised.lineItems, basisConfirmed: false });
    return look();
  },
  // Staff choose one of the matches the line offers.
  async choose([id, item]) { const { section, index } = place(id); applyPossiblePricingMatch(section.id, index, normalizePossiblePricingMatches(section.lines[index].possible_pricing_matches).findIndex((match) => match.pricing_keyword === item)); return look(); },
  // Staff type a unit price for the line's row.
  async price([id, price]) {
    const reference = currentPricingReference();
    state.lineItems = state.lineItems.map((row) => (row.source_basis_line_id !== id ? row
      : normalizeLineItem({ ...row, unit_price_override: price, pricing_authority: buildPricingAuthority("manual", row, { reference, price }) })));
    return state.lineItems.find((row) => row.source_basis_line_id === id).pricing_authority;
  },
  // Staff type in a cell of Output: what the row then holds, and what Output still asks for.
  async output([id, field, value]) {
    const row = state.outputRows.find((entry) => entry.source_basis_line_id === id);
    const editor = { dataset: { outputEditorField: field }, value, isConnected: true, setAttribute() {}, setCustomValidity() {}, closest: () => null };
    activeOutputEditor = { editor, row, revision: state.outputRevision, denomination: outputPriceDenomination(row), staged: false };
    const done = commitOutputEditor(editor), now = state.outputRows.find((entry) => entry.source_basis_line_id === id);
    return { done, size: [Number(now.quantity), now.unit], later: outputPricingIsDeferred(now), errors: outputRowsValid().errors };
  },
  // Staff choose another order for Output's rows.
  async sort(mode) { state.outputSortMode = mode; state.outputRows = sortOutputRows(state.outputRows); return { errors: outputRowsValid().errors }; },
  // Staff press Reset Draft on Output.
  async reset() { await resetOutputDraft(); return { later: Object.fromEntries(state.outputRows.map((row) => [row.source_basis_line_id, [Number(row.quantity), outputPricingIsDeferred(row)]])), errors: outputRowsValid().errors }; },
  // The quote as an earlier release left it at "???": the row lost its price-later receipts (where: "output", "unit" if its
  // unit was typed there, or "basis").
  async lost([id, where]) {
    const without = (rows) => rows.map((row) => { if (row.source_basis_line_id !== id) return row; const { deferred_pricing, unmatched_pricing_offer, ...rest } = row; return rest; });
    state.lineItems = without(state.lineItems);
    state.outputRows = without(state.outputRows);
    if (where === "unit") state.outputRows = state.outputRows.map((row) => (row.source_basis_line_id === id ? { ...row, pricing_authority: buildPricingAuthority("historical", row) } : row));
    if (where === "basis") state.originalOutputRows = without(state.originalOutputRows);
    return { later: state.outputRows.filter((row) => row.source_basis_line_id === id).map(outputPricingIsDeferred), errors: outputRowsValid().errors };
  },
  // The answer Download Excel got: what Output asks for then.
  async answered(result) {
    state.lineItems = retainExcludedBasisPricingRows(outputRowsToLineItems());
    return { status: adoptGenerationOutputRows(result).status, errors: outputRowsValid().errors };
  },
  // What Download Excel sends.
  async request() { return buildPayload(); },
  // Staff X the line on Quote Basis.
  async exclude(id) { state.quoteBasisSections = state.quoteBasisSections.map((section) => ({ ...section, lines: section.lines.map((line) => (line.id === id ? { ...line, tag: "Exclude" } : line)) })); return look(); },
  // Where Quote Basis shows each line.
  async groups() { return Object.fromEntries(state.quoteBasisSections.flatMap((section) => section.lines.map((line) => [line.id, basisPricingGroup(line, section)]))); },
  // Staff tick every line, then Confirm, which gives the rows of the quotation: whether it went through, their quantity, whether they are for later, their price, and what is missing.
  async tick() { for (const section of [...state.quoteBasisSections]) retagBasisSectionConfirmLines(section.id, "Include"); return look(); },
  async confirm() { await confirmBasis(); return { confirmed: state.basisConfirmed, later: Object.fromEntries(state.outputRows.map((row) => [row.source_basis_line_id, [Number(row.quantity), Boolean(row.deferred_pricing)]])),
    prices: Object.fromEntries(state.outputRows.map((row) => [row.source_basis_line_id, row.pricing_authority?.price ?? null])), errors: outputRowsValid().errors }; },
  async duplicate([id, copyId]) { return { copied: await duplicateDashboardQuote(id, { targetSessionId: copyId }) }; },
  // Staff choose the matches of a long quote: its lines no longer hold their price choices.
  async shorten() { state.quoteBasisSections = state.quoteBasisSections.map((section) => ({ ...section, lines: section.lines.map(({ possible_pricing_matches, ...line }) => line) })); return quoteBasisIsTooLong(state.quoteBasisSections); },
  async draft() { return currentQuoteSessionDraftState(); },
  // The Output rows staff see while the quote waits for its Confirm.
  async keepOutput() { olderRows = JSON.parse(JSON.stringify(state.outputRows)); return {}; },
  // What a press leaves of each line, its block's X included, and whether Quote Basis is still confirmed.
  async marks() { return { confirmed: state.basisConfirmed, rows: state.outputRows.length, ...Object.fromEntries(state.quoteBasisSections.flatMap((section) => section.lines.map((line) => [line.id, [normalizeBasisTag(line.tag), line.block_x || ""]]))) }; },
};
(async () => {
  Object.assign(state, { browserRecoveryScope: "first-browser", isBooting: false });
  await loadProfiles();
  const results = [];
  for (const [name, value] of input.steps) results.push(await steps[name](value));
  return results;
})().then(finish);
`, Object.assign(ctx, { store }));
