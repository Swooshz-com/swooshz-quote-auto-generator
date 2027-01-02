// Runs the page's own code in a VM for the exchange rate of a quote (#260): staff change the Customer fields, pick or take
// another pricing reference, open or duplicate a saved quote or refresh the tab. Only screen effects and the server are left out. The
// number field keeps nothing but a number, as in a browser. Reads named cases as JSON from stdin and prints what each step shows.
const fs = require("node:fs"), vm = require("node:vm");
const source = fs.readFileSync("webapp/static/app.js", "utf8");
const top = (pattern) => [...source.matchAll(pattern)];
const funcs = top(/^(?:async )?function ([A-Za-z0-9_]+)\([^]*?^}/gm).map((m) => m[0]);
const declarations = top(/^(?:const|let) ([A-Za-z0-9_]+)[^]*?(?=^(?:async function|function|const|let|class|boot\(\))\b)/gm)
  .filter((m) => m[1] !== "state" && m[1] !== "elements").map((m) => m[0]);
const classes = top(/^class [A-Za-z0-9_]+ [^]*?^}/gm).map((m) => m[0]);
const ignored = new Proxy(function () {}, {
  get: (target, key) => (key === Symbol.toPrimitive ? () => "" : key === "length" ? 0 : key === Symbol.iterator ? function* () {} : ignored),
  apply: () => ignored, set: () => true,
});
const field = (value, kept = (next) => next) => ({ kept: value, get value() { return this.kept; }, set value(next) { this.kept = kept(String(next ?? "")); }, bubble: "", setCustomValidity(text) { this.bubble = text; }, reportValidity() {}, setAttribute() {} });
const CODES = ["SGD", "AUD", "CNY", "EUR", "GBP", "IDR", "MYR", "THB", "USD", "__CUSTOM__"];
const fields = {
  quoteCurrency: field("SGD", (next) => (CODES.includes(next) ? next : "")), quoteCurrencyCustom: Object.assign(field(""), { dataset: {} }), quoteExchangeRateField: field(""),
  quoteExchangeRate: field("1", (next) => (/^-?\d*\.?\d+(?:e[-+]?\d+)?$/i.test(next) ? next : "")),
  profileSelect: field(""), quoteTaxLabel: field("GST"), quoteTaxRate: field("9"), taxLabel: field("GST"), taxRate: field("9"), pricingMatchesBody: null,
};
for (const id of ["quoteDate", "projectNumber", "clientName", "clientAttention", "clientTitle", "clientAddress", "projectTitle", "showName", "knownDetails", "quoteCompanyName", "headerDetails",
  "termsHeading", "paymentTerms", "notesHeading", "standardNotes", "acceptanceText", "personLabel", "stampLabel", "dateLabel", "companySignatory", "companyTitle", "companyDateLabel"]) fields[id] = field("Synthetic");
const ctx = { console, TextEncoder, fields, input: fs.readFileSync(0, "utf8"), finish: (value) => process.stdout.write(JSON.stringify(value)),
  elements: new Proxy({}, { get: (target, key) => (key in fields ? fields[key] : ignored) }), document: { querySelectorAll: () => [], querySelector: () => null, addEventListener() {} },
  window: { localStorage: { setItem() {}, getItem: () => null, removeItem() {} }, setTimeout: () => 0, clearTimeout() {} }, navigator: {}, quoteTemplatesSettings: ignored, pricingReferenceTemplateTag: ignored };
vm.createContext(ctx);
vm.runInContext([...classes, ...declarations, ...funcs].join("\n"), ctx);
vm.runInContext(`
var state = ${source.match(/^const state = (\{[^]*?^\});/m)[1]};
const emptyPage = JSON.stringify(state);
["syncControlStates", "updateDownloadButton", "renderPresetStatus", "renderHeaderLogoPreview", "syncRichTextSources", "restoreRichTextDetails", "applyDefaultQuoteDate", "queueQuoteSessionDraftStateSave",
  "syncPricingReferenceChoices", "persistLastPricingReferenceSelection", "clearGeneratedQuoteState", "setWorkflowStage", "applyQuoteDateFormatFromHtml",
  "syncPricingReferenceContextPills", "saveSessionState", "renderFiles", "renderMatchSummary", "clearPricingReviewMessages", "renderBasisEmptyState", "updateQuoteBasisCard", "setResultStatus",
  "clearAiFailureBanner", "setSidePanel", "renderPresetOptions", "renderPricingMatches", "renderMatchedOutput", "loadDefaultProfilePreset", "updateOutputHeader",
  "rememberRecoveryAcknowledgedDraft", "confirmServerLoadedQuoteSessionDraft"].forEach((name) => { globalThis[name] = () => {}; });
persistSessionFiles = async () => {}; restoreSessionImages = async () => []; restoreQuoteDetailsLogo = async (details) => details;
collectRichTextDetails = () => ({}); quoteSessionDraftStateCanSave = () => false; canStartAnalysis = () => false;
let said = [];
// The page's own message window, with stand-ins for its boxes. A pricing review is seen there only.
Object.assign(stepMessagePopup, { popup: { hidden: true, classList: { toggle() {}, remove() {} }, setAttribute() {} }, list: { removeAttribute() {} } });
const showMessages = renderMessages;
renderMessages = (messages, ...how) => { if (how[1]?.source !== "commercial_review") said.push(...messages); showMessages(messages, ...how); };
const reference = (id) => ({ id, source: "local", label: id, currency: id.slice(4, 7).toUpperCase(), digest_sha256: "sha256:" + id.charCodeAt(4).toString(16).repeat(32), tax: { label: "GST", rate: 0.09 }, items: [] });
const references = ["ref-sgd", "ref-sgd-other", "ref-aud", "ref-usd"].map(reference);
const priceRecord = (id) => { const { currency, source, digest_sha256: digest } = references.find((entry) => entry.id === id); return { currency, source, id, digest }; };
const changed = (target) => ["input", "change"].forEach((type) => handleQuoteDetailFieldChange({ type, target }));
const opened = Date.now();
let clock = 60000, pressed = clock; // since the page opened, as its own clock and the time of a press are
Date.now = () => opened + clock;
performance = { now: () => clock };
const syntheticRow = () => normalizeOutputRow({ quantity: 1, unit: "nos", description: "Synthetic" });
// A finished new quote with one line, 36 sqm at a typed price of 14.40, and its Excel.
// own: a pricing reference of the server's, for a case the server answers.
const newQuote = (life, currency, own) => {
  Object.assign(state, JSON.parse(emptyPage), { browserRecoveryScope: "synthetic", pricingReferences: references, pricingReferenceId: "ref-" + currency.toLowerCase(), pricingReferenceSource: "local",
    quoteCommercialLifecycle: life, activeAppView: "quote", outputRevision: 5, downloadFileRevision: 5, downloadFile: { url: "/synthetic.xlsx", name: "quotation.xlsx" } });
  if (own) Object.assign(state, { pricingReferences: [own], pricingReferenceId: own.id, pricingReferenceSource: own.source });
  forgetQuoteErrors(); stepMessagePopup.close();
  resetQuoteCommercialTouched();
  applyQuoteDetails({ currency, exchange_rate: 1, tax: { label: "GST", rate: 0.09 } });
  setQuoteCurrencyControls(currency); fields.quoteExchangeRate.value = "1"; fields.quoteTaxLabel.value = "GST"; fields.quoteTaxRate.value = "9";
  const row = { source_basis_line_id: "line-1", section: "Floors", description: "Synthetic carpet", quantity: 36, unit: "sqm", price_mode: "Priced", unit_price_override: 14.4 };
  row.pricing_authority = buildPricingAuthority("manual", row, { price: 14.4 });
  state.outputRows = [normalizeOutputRow(row)];
};
const movedReferences = (currency) => state.pricingReferences.map((entry) => (currency && entry.id === state.pricingReferenceId ? { ...entry, currency, digest_sha256: "sha256:" + "e".repeat(64) } : entry));
const steps = {
  currency(code) { fields.quoteCurrency.value = code; changed(fields.quoteCurrency); },
  custom(text) { steps.currency("__CUSTOM__"); fields.quoteCurrencyCustom.value = text; changed(fields.quoteCurrencyCustom); },
  rate(text) { fields.quoteExchangeRate.value = text; changed(fields.quoteExchangeRate); },
  // Letter by letter, as staff type it.
  typedRate(text) {
    for (let end = 1; end <= text.length; end += 1) { fields.quoteExchangeRate.value = text.slice(0, end); handleQuoteDetailFieldChange({ type: "input", target: fields.quoteExchangeRate }); }
    handleQuoteDetailFieldChange({ type: "change", target: fields.quoteExchangeRate });
    return { meant: currentQuoteSessionDraftState().rateOfOneMeant };
  },
  // Staff press Confirm Quotation Basis, this many ms after the last press. resume: a Confirm taken up again after a refresh.
  // went: it sent the quote's rows to the server. late: the page gets to the press this many ms later. draws: and needs this many ms to show
  // what it says. time: the press names this time.
  async confirm({ after = 5000, late = 0, draws = 0, resume = false, time } = {}) {
    pressed += after;
    const press = { timeStamp: time === undefined ? pressed : time };
    clock = Math.max(clock, pressed + late);
    let went = false;
    missingDetailFields = () => []; // Quote Company is not part of these cases.
    refreshLineItemsFromServer = async () => { went = true; return { ok: false, data: { page_unloading: true } }; };
    if (resume) state.activeJob = normalizeActiveJob({ id: newClientOperationId(), type: "confirm_basis", phase: "running", startedAt: new Date().toISOString() });
    if (resume) await confirmBasis({ resume, operation: state.activeJob });
    else {
      const page = { nextStepBlockReason, quoteDependencyChangesForNext, showBlockedBasisAction }, { activeSidePanel } = state;
      showBlockedBasisAction = (...words) => { page.showBlockedBasisAction(...words); clock += draws; };
      nextStepBlockReason = () => ""; quoteDependencyChangesForNext = () => []; state.activeSidePanel = "basis";
      await goToNextSidePanel(press);
      ({ nextStepBlockReason, quoteDependencyChangesForNext, showBlockedBasisAction } = page);
      state.activeSidePanel = activeSidePanel;
    }
    const running = Boolean(state.activeJob);
    Object.assign(state, { activeJob: null, isPreparingOutput: false });
    return { went, running };
  },
  // Staff pick a pricing reference on Customer; take is Next taking the one they picked.
  pick(id) { fields.profileSelect.value = "local::" + id; handleProfileSelectionChange(); },
  take() { applyPendingPricingReferenceSelection(); },
  dashboard() { showDashboard({ load: false }); },
  uploadReset() { resetImagesDraft(); }, // Reset Draft on Upload
  // The page reads the pricing references again and this one is gone, or it could not read them the first time.
  deleted(id) { state.pricingReferences = state.pricingReferences.filter((entry) => entry.id !== id); renderProfileOptions(); },
  notRead() { const { pricingReferences } = state; [[], pricingReferences].forEach((read) => { state.pricingReferences = read; renderProfileOptions(); }); },
  // The page reads the pricing references again, and this one went to another currency.
  moved([id, currency]) { state.pricingReferences = references.map((entry) => (entry.id === id ? { ...entry, currency } : entry)); renderProfileOptions(); },
  // An empty new quote that has no pricing reference yet.
  noReference() { Object.assign(state, JSON.parse(emptyPage), { browserRecoveryScope: "synthetic", pricingReferences: references, activeAppView: "quote" }); },
  onlyReference(id) { state.pricingReferences = references.filter((entry) => entry.id === id); },
  // Staff type in another box, and the page saves by itself meanwhile.
  client(text) {
    const saved = [], page = { saveSessionState, queueQuoteSessionDraftStateSave, quoteSessionDraftStateCanSave };
    saveSessionState = () => {}; quoteSessionDraftStateCanSave = () => true;
    queueQuoteSessionDraftStateSave = () => { if (!openBoxHoldsSave({})) saved.push(collectQuoteDetails().client.name); };
    fields.clientName.value = text; changed(fields.clientName);
    ({ saveSessionState, queueQuoteSessionDraftStateSave, quoteSessionDraftStateCanSave } = page);
    return { saved };
  },
  // Staff press something that leaves Customer, such as a step's tab or Dashboard.
  leave() { return { left: commitActiveOutputEditor() !== "blocked", bubble: fields.quoteCurrency.bubble }; },
  async next(options) { Object.assign(state, { activeSidePanel: "images", images: [{ name: "synthetic.png", type: "image/png", size: 1 }] }); await goToNextSidePanel(options || {}); },
  // The server says that the pricing reference changed; staff choose it again, and only Next reads that it went to this currency.
  async nextReads(currency) {
    const page = { loadProfiles, showQuoteNotSavedModal, waitForUiPaint }, { pricingReferenceId: id } = state;
    let notSaved = "";
    for (const name of ["clientName", "clientAttention", "clientTitle", "clientAddress", "projectTitle", "showName", "projectNumber"]) fields[name].value = "Synthetic";
    fields.quoteDate.value = "2026-12-24";
    setQuoteCommercialReview("pricing_reference_digest_mismatch", id, "local"); renderProfileOptions(); steps.pick(id);
    loadProfiles = async () => steps.wentTo(currency); showQuoteNotSavedModal = (text) => { notSaved = text; }; waitForUiPaint = async () => {};
    await steps.next({ dependencyChangeConfirmed: true });
    ({ loadProfiles, showQuoteNotSavedModal, waitForUiPaint } = page);
    return { notSaved };
  },
  // The page is left with what staff were typing.
  keepOpen() { keepOpenEntries(); },
  // What staff read when the server refuses to save the quote without a rate.
  notSaved() { return quoteSessionDraftSynchronizationFailureMessage({ exchange_rate_invalid: true }); },
  tax(text) { fields.quoteTaxRate.value = text; changed(fields.quoteTaxRate); },
  taxTyping(text) { fields.quoteTaxRate.value = text; handleQuoteDetailFieldChange({ type: "input", target: fields.quoteTaxRate }); },
  companyReset() { clearQuoteCompanyDetails(); }, // Reset Draft on Quote Company
  // Load of the default company profile with nothing in it.
  loadEmptyProfile() {
    selectedPreset = () => ({ source: "profile", id: "default", name: "Default", details: {} });
    loadSelectedPreset();
  },
  startAgain() { resetCurrentQuoteDraftState(); state.outputRows = [syntheticRow()]; }, // New Quote; a row for shown()
  // The page opens with no quote to bring back; the boxes hold what the browser puts there: nothing, or what they held before.
  async firstPage(boxes) {
    const pricingReferences = state.pricingReferences;
    Object.assign(state, JSON.parse(emptyPage), { browserRecoveryScope: "synthetic", pricingReferences });
    committedOutputCurrency = "";
    Object.entries(boxes).forEach(([name, value]) => { fields[name].value = value; });
    restoreSessionState = async () => false;
    await setInitialValues();
    state.outputRows = [syntheticRow()];
  },
  reference(id) { state.quoteCommercialSnapshot = null; state.pricingReferenceSelectionIntent = { id, source: "local" }; applyPendingPricingReferenceSelection(); },
  // A quote saved in USD at this rate, opened again: lines of [quantity, unit price, amount]. Without an amount the line was
  // saved by an earlier release, which converted it whole.
  async openLines({ rate, lines }) {
    steps.currency("USD"); steps.rate(String(rate));
    const draft = { ...savedQuote({ currency: "USD", rate }), quoteDetails: JSON.parse(JSON.stringify(collectQuoteDetails())) };
    draft.outputRows = lines.map(([quantity, price, amount], index) => {
      const row = { source_basis_line_id: "line-" + index, section: "Floors", description: "Synthetic carpet " + index, quantity, unit: "sqm", price_mode: "Priced" };
      row.pricing_authority = buildPricingAuthority("manual", row, { price });
      return JSON.parse(JSON.stringify({ ...normalizeOutputRow(row), approved_quote_amount: amount ?? roundCommercialCents(roundCommercialCents(quantity, price), rate) }));
    });
    draft.quoteBasisSections[0].lines = draft.outputRows.map((row) => ({ id: row.source_basis_line_id, tag: "Include", text: row.description, quantity: row.quantity, unit: row.unit }));
    await applyQuoteSessionSnapshot(draft, { sessionId: "quote-synthetic", forceQuoteView: true, restoreFurthestPanel: true, serverDraftVersion: "", serverFiles: [] });
  },
  rateTyping(text) { fields.quoteExchangeRate.value = text; handleQuoteDetailFieldChange({ type: "input", target: fields.quoteExchangeRate }); },
  quantities(typed) { Object.entries(typed).forEach(([index, quantity]) => changeOutputRow(Number(index), { ...state.outputRows[index], quantity })); },
  // Each line's amount as Output shows it and as the page saves it.
  amounts() {
    const saved = buildSessionSnapshot();
    return { shown: state.outputRows.map((row) => Number(outputCellDisplayValue(row, "amount").replaceAll(",", ""))),
      saved: saved.outputRows.map((row) => row.approved_quote_amount), rate: saved.quoteDetails.exchange_rate };
  },
  // The quote as it is saved, opened again.
  async reopened() {
    await applyQuoteSessionSnapshot(JSON.parse(JSON.stringify(currentQuoteSessionDraftState())), { sessionId: "quote-synthetic", forceQuoteView: true, restoreFurthestPanel: true, serverDraftVersion: "", serverFiles: [] });
  },
  // The quote as a page saved it in this currency at this rate, opened from the Dashboard. prices: the reference its own
  // record of its prices names, if it has one. meant: the currencies it says a rate of 1 is right for. gone: its pricing reference was deleted since. currencyTyped: staff chose the currency.
  async open(saved) {
    const draft = savedQuote(saved), asSaved = JSON.stringify(draft);
    await applyQuoteSessionSnapshot(draft, { sessionId: "quote-synthetic", forceQuoteView: true, restoreFurthestPanel: true, serverDraftVersion: "", serverFiles: [], viewOnly: saved.viewOnly === true });
    saySavedQuoteDiffers();
    if (JSON.stringify(draft) !== asSaved) throw new Error("opening the quote changed what is saved");
  },
  // The quote as this page would save it now, opened from the Dashboard. changed: with the pricing references as they are now.
  // unread and moved: as at refresh.
  async reopen(options) {
    const { changed = false, unread = false, moved = "" } = options || {}, pricingReferences = changed || moved ? movedReferences(moved) : references;
    const draft = JSON.parse(JSON.stringify({ ...currentQuoteSessionDraftState(), quoteSessionId: "quote-synthetic" }));
    Object.assign(state, JSON.parse(emptyPage), { browserRecoveryScope: "synthetic", pricingReferences: unread ? [] : pricingReferences });
    committedOutputCurrency = "";
    await applyQuoteSessionSnapshot(draft, { sessionId: "quote-synthetic", forceQuoteView: true, restoreFurthestPanel: true, serverDraftVersion: "", serverFiles: [] });
    if (unread) { state.pricingReferences = pricingReferences; renderProfileOptions(); }
    saySavedQuoteDiffers();
  },
  async duplicate(saved) {
    loadQuoteSessionDetail = async () => ({ draft_state: savedQuote(saved), draft_files: [] });
    if (!await duplicateDashboardQuote("quote-synthetic", { targetSessionId: "quote-copy" })) throw new Error("the quote was not duplicated");
  },
  // Staff type the line's price in Output, in the quote's own currency.
  typed(price) {
    const { source_basis_line_id, section, description, quantity, unit } = state.outputRows[0], row = { source_basis_line_id, section, description, quantity, unit, price_mode: "Priced" };
    state.outputRows = [normalizeOutputRow({ ...row, pricing_authority: buildPricingAuthority("manual", row, { price, priceCurrency: collectQuoteCurrency() }) })];
  },
  includedLine() {
    const { pricing_authority, ...row } = state.outputRows[0];
    state.outputRows = [normalizeOutputRow({ ...row, price_mode: "Included", pricing_authority: buildPricingAuthority("included", row) })];
  },
  excelMade() { state.downloadFileRevision = state.outputRevision; },
  closeMessage() { stepMessagePopup.dismiss(); }, // its X
  // Re-Analyse, with the line written as before: the price stays on it, and Output is closed until the next Confirm.
  analysedAgain() {
    const line_items = outputRowsToLineItems();
    applyAnalysedDraft({ line_items, quote_basis: {}, quote_basis_sections: [{ id: "floors", title: "Floors", lines: line_items.map((row) => ({ id: row.source_basis_line_id, tag: "Include", text: row.description, quantity: row.quantity, unit: row.unit })) }] });
    Object.assign(state, { downloadFile: null, workflowStage: "basis_review" });
  },
  // What Duplicate, Save as a new quote and Confirm send the server for the quote's rows, with the quote as it is saved.
  asked() {
    state.lineItems = outputRowsToLineItems();
    const canSave = quoteSessionDraftStateCanSave;
    quoteSessionDraftStateCanSave = () => true;
    try { return buildLineItemNormalizePayload(); } finally { quoteSessionDraftStateCanSave = canSave; }
  },
  // An admin changed the currency of the quote's pricing reference: staff owe a choice.
  wentTo(currency) {
    const before = state.pricingReferences.find((entry) => entry.id === state.pricingReferenceId);
    state.pricingReferences = movedReferences(currency);
    if (!quoteCommercialReviewRequired()) setQuoteCommercialReview("pricing_reference_digest_mismatch", before.id, before.source);
    renderProfileOptions();
  },
  // And they choose it again.
  changedReference(currency) { steps.wentTo(currency); steps.pick(state.pricingReferenceId); steps.take(); },
  // The tab is refreshed: the page starts again with nothing but the tab's own copy of the quote. deleted: this reference is gone by then.
  // unread: the page reads the pricing references only later.
  // moved: an admin changed the currency of the quote's pricing reference to this one meanwhile.
  async refresh(deleted, { unread = false, moved = "" } = deleted?.constructor === Object ? deleted : {}) {
    const copy = JSON.parse(JSON.stringify(buildSessionSnapshot())), pricingReferences = movedReferences(moved).filter((entry) => entry.id !== deleted);
    Object.assign(state, JSON.parse(emptyPage), { browserRecoveryScope: "synthetic", pricingReferences: unread ? [] : pricingReferences });
    committedOutputCurrency = "";
    await applyQuoteSessionSnapshot(copy, {});
    if (unread) { state.pricingReferences = pricingReferences; renderProfileOptions(); }
    saySavedQuoteDiffers();
  },
};
const savedQuote = ({ currency, rate, prices = "", gone = false, currencyTyped = true, payee = "", meant = null }) => {
  const details = { ...JSON.parse(JSON.stringify(collectQuoteDetails())), currency, exchange_rate: rate };
  delete details.commercial_snapshot;
  if (payee) details.quote_text.cheque_payee = payee; // as quotes of an early release hold it
  if (gone) state.pricingReferences = [];
  if (prices) details.commercial_snapshot = { ...quoteCommercialSnapshotForDetails(details, { lifecycle: state.quoteCommercialLifecycle }), pricing_basis: priceRecord(prices) };
  return JSON.parse(JSON.stringify({ version: QUOTE_SESSION_STATE_VERSION, quoteCommercialLifecycle: state.quoteCommercialLifecycle, pricingReferenceId: state.pricingReferenceId, pricingReferenceSource: "local",
    quoteDetails: details, outputRows: [{ ...state.outputRows[0], approved_quote_amount: convertedLineAmount({ quantity: 36, unitPrice: 14.4, rate, basisAmount: 518.4 }) }], lineItems: [], quoteBasisSections: [{ id: "floors", title: "Floors", lines: [{ id: "line-1", tag: "Include", text: "Synthetic carpet", quantity: 36, unit: "sqm" }] }], basisConfirmed: true, quoteSessionId: "quote-synthetic",
    quoteCommercialTouched: { quoteCurrency: currencyTyped, quoteExchangeRate: true, quoteTaxLabel: false, quoteTaxRate: false }, outputRevision: 5, downloadFileRevision: 5, downloadFile: state.downloadFile, ...(meant ? { rateOfOneMeant: meant } : {}) }));
};
// The server's part of Duplicate; what the page makes of the copy it opens for that is its own.
loadProfiles = async () => true;
saveDraftAsNewQuote = async (draft, files, sourceId, targetId) => {
  await applyQuoteSessionSnapshot({ ...draft, quoteSessionId: targetId, downloadFile: null, pdfFile: null }, { sessionId: targetId, forceQuoteView: false, createDraft: true });
  return { session: { session_id: targetId } };
};
["renderQuoteDashboard", "scrollDashboardSessionIntoView", "setDashboardLoadingState"].forEach((name) => { globalThis[name] = () => {}; });
const shown = () => { const messages = said; said = []; return { asks: Boolean(untypedRateOfOneMessage()), recorded: state.quoteCommercialSnapshot?.presence.exchange_rate, currency: collectQuoteCurrency(), tax: fields.quoteTaxRate.value, payee: collectQuoteDetails().quote_text.cheque_payee, next: missingUploadFields().includes("Exchange rate above 0"), box: fields.quoteExchangeRate.value, rate: collectQuoteDetails().exchange_rate, list: shownPricingReferenceValue().replace("local::", ""), total: matchSummaryStats(state.outputRows).total, taxed: Number((matchSummaryStats(state.outputRows).total * (1 + collectTaxDetails().rate)).toFixed(2)), price: outputCellDisplayValue(state.outputRows[0] || {}, "quoted_unit_price"), uncounted: uncountedTypedPricesMessage(), excel: downloadFileIsFresh(), said: messages, window: stepMessagePopup.isOpen() ? stepMessagePopup.text : "" }; };
(async () => {
  const results = {};
  for (const [name, { life, currency, walk, reference: own }] of Object.entries(JSON.parse(input))) {
    newQuote(life, currency, own); said = [];
    results[name] = [];
    for (const [step, value] of walk) { const sent = await steps[step](value); results[name].push({ ...shown(), ...(sent ? { sent } : {}) }); }
  }
  return results;
})().then(finish);
`, ctx);
