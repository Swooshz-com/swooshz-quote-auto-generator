// Runs the production Quote Basis code for the standard service rows (#363) in a VM and prints what it did.
// It starts from the page's own state, constants and functions. Only screen effects (rendering, chat authority,
// status text) are replaced with no-ops, and the DOM element table is a stand-in that ignores every update.
const fs = require("node:fs"), vm = require("node:vm");
const source = fs.readFileSync("webapp/static/app.js", "utf8");
// One line of JSON at a time: the steps, then the server's answer to each Confirm (confirmed_by in the Python test).
const readLine = () => {
  const bytes = [], byte = Buffer.alloc(1);
  while (fs.readSync(0, byte, 0, 1, null) === 1 && byte[0] !== 10) bytes.push(byte[0]);
  return Buffer.from(bytes).toString("utf8");
};
const inputText = readLine();
const askServer = (request) => { fs.writeSync(1, JSON.stringify({ request }) + "\n"); return readLine(); };
const funcs = [...source.matchAll(/^(?:async )?function ([A-Za-z0-9_]+)\([^]*?^}/gm)].map((m) => m[0]);
// Every top-level constant and counter of the page, in source order, except the state object (built below)
// and the DOM element table (a stand-in that ignores every screen update).
const declarations = [...source.matchAll(/^(?:const|let) ([A-Za-z0-9_]+)[^]*?(?=^(?:async function|function|const|let|class|boot\(\))\b)/gm)]
  .filter((m) => m[1] !== "state" && m[1] !== "elements").map((m) => m[0]);
// Top-level classes come first: some constants are instances of them (the page's owner objects).
const classes = [...source.matchAll(/^class [A-Za-z0-9_]+ [^]*?^}/gm)].map((m) => m[0]);
const constants = [...classes, ...declarations].join("\n");
// Parsed inside the VM so the drafts are plain objects of its own realm, as in the page.
const ignored = new Proxy(function () {}, {
  get: (target, key) => (key === Symbol.toPrimitive ? () => "" : key === "length" ? 0 : ignored),
  apply: () => ignored, set: () => true,
});
// A failed step rejects the run, which exits non-zero with the error.
const finish = (value) => console.log(JSON.stringify(value));
// Download Excel and View PDF keep what the page sets on them; every other element ignores it.
const button = () => ({ title: "", disabled: "", classList: { toggle: () => {} },
  setAttribute(name, value) { if (name === "aria-disabled") this.disabled = value; },
  getAttribute(name) { return name === "aria-disabled" ? this.disabled : null; } });
const buttons = { sideDownloadButton: button(), sideViewPdfButton: button() };
const ctx = { inputText, askServer, TextEncoder, console, finish, buttons, elements: new Proxy({}, { get: (target, key) => buttons[key] || ignored }), document: ignored, window: {},
  quoteTemplatesSettings: ignored, pricingReferenceTemplateTag: ignored };
vm.createContext(ctx);
vm.runInContext(constants + "\n" + funcs.join("\n"), ctx);
const pageState = source.match(/^const state = (\{[^]*?^\});/m)[1];
vm.runInContext(`
const input = JSON.parse(inputText);
if (input.old_browser) delete Intl.Segmenter; // as in a browser of before 2024
// The page's own starting state; a reopened older draft passes decisions: null.
var state = ${pageState};
if (input.decisions !== undefined) state.standardServiceRows = input.decisions;
state.browserRecoveryScope = "standard-rows-browser"; // a signed-in page: without it no analysis may start
// A selected pricing reference, as the page always has once an analysis has run.
// Its catalogue holds every row the steps give a catalog_price, at that price.
const catalogItem = (row) => ({
  id: row.pricing_keyword, pricing_keyword: row.pricing_keyword, section: row.section, description: row.description,
  unit: row.unit, sale_unit_price: row.catalog_price,
});
const catalogue = [...new Map(input.steps.flatMap((step) => [...(step.adopt?.line_items || []), ...(step.analyse?.draft?.line_items || []), ...(step.reopen?.lineItems || [])])
  .filter((row) => row.catalog_price !== undefined).map((row) => [row.pricing_keyword, catalogItem(row)])).values()];
const reference = { id: "standard-rows-reference", source: "local", currency: "SGD", digest_sha256: "sha256:" + "a".repeat(64), ...input.reference, items: catalogue };
currentPricingReference = () => reference;
appIsBusy = () => false;
collectQuoteCurrency = () => committedOutputCurrency || "SGD"; // an opened quote's own, as on the page
collectQuoteExchangeRate = () => 1;
collectTaxDetails = () => ({ label: "GST", rate: 0.09 });
commitActiveOutputEditor = () => "committed";
referenceFilesDependencySignature = () => "";
[
  "invalidateBasisChatAuthority", "setDownloadFiles", "clearPricingReviewMessages", "setWorkflowStage",
  "updateQuoteBasisCard", "syncControlStates", "markOutputRowsDirty", "updateBasisLines", "queueQuoteSessionDraftStateSave",
  "renderMatchSummary", "renderPricingMatches", "setResultStatus", "showBlockedAction",
].forEach((name) => { globalThis[name] = () => {}; });
const view = () => ({
  sections: state.quoteBasisSections.map((section) => ({
    id: section.id, title: section.title,
    lines: section.lines.map((line) => ({ id: line.id, tag: line.tag, text: line.text, quantity: line.quantity, unit: line.unit })),
  })),
  line_items: state.lineItems.map((item) => ({
    source_basis_line_id: item.source_basis_line_id, description: item.description, quantity: item.quantity, unit: item.unit,
    price_mode: item.price_mode, variant: item.pricing_authority?.variant || null, price: item.pricing_authority?.price ?? null,
  })),
  // Whether each row holds a price that counts in the quote's currency.
  counts: Object.fromEntries(state.lineItems.map((item) => [item.source_basis_line_id, Boolean(normalizeOutputPricingAuthority(item.pricing_authority, item))])),
  // What the priced rows add up to (price x quantity), so a dropped priced row shows as a lower total.
  priced_total: state.lineItems.reduce((sum, item) => sum + (Number(item.pricing_authority?.price) || 0) * (Number(item.quantity) || 0), 0),
  basis_agrees: JSON.stringify(state.quoteBasis) === JSON.stringify({ ...state.quoteBasis, ...quoteBasisFromSections(state.quoteBasisSections) }),
  // The lines staff see on the card with a tick and X, in its order, and those Confirm still names.
  shown: basisGroupsAsShown(basisSections()).flatMap((group) => group.sections.flatMap((section) => section.lines.map((line) => line.id))),
  undecided: unresolvedConfirmLines(),
  findings: currentAnalysisFindings().map((finding) => finding.text),
  // For a test of what the next analysis is sent.
  findings_sent: input.sent ? aiRequest().analysis_findings.map((finding) => finding.text) : undefined,
  // The page's own lines and rows, for a test that sends them on to the server's Confirm.
  raw: input.raw ? { quote_basis_sections: state.quoteBasisSections, line_items: state.lineItems } : undefined,
  decisions: state.standardServiceRows,
  saved: standardServiceDecisionsForSave(),
  // Output, once a step has edited it: each row with its full authority, which the server checks again.
  output_rows: state.outputRows.map((row) => ({
    source_basis_line_id: row.source_basis_line_id, section: row.section, description: row.description, unit: row.unit,
    pricing_keyword: row.pricing_keyword, price_mode: row.price_mode, pricing_authority: outputPriceAuthority(row),
  })),
});
// A row given a catalog_price carries a catalogue pricing authority, as a priced analysis row does.
const priced = ({ catalog_price: price, ...item }) => (price === undefined ? item : {
  ...item,
  pricing_authority: buildPricingAuthority("catalog", normalizeLineItem(item), { price, catalogItem: catalogItem({ ...item, catalog_price: price }) }),
});
// An analysis through the page's own code: started by staff (handleDraftBasis) or picked up after a refresh
// (resumeSavedJob). Only the requests are stood in for; "answer" is what the finished job returns.
let answer = null;
missingDetailFields = () => []; uploadBlockReason = () => "";
const aiRequest = buildPayload; // what an analysis now would send the server
buildPayload = () => ({});
ensureQuoteSession = async () => "quote-standard-rows";
saveQuoteSessionDraftState = async () => true;
draftPricingReferenceBasisIsCurrent = async () => true;
startJob = async (_type, _payload, options) => ({ ok: true, data: { job_id: options.jobId, generation_run_id: "run-standard-rows" } });
ensureSavedServerJobStarted = async (job) => ({ ok: true, data: { job_id: job.id } });
pollJob = async () => answer;
// Words typed in Output are no other listed item here; scripts/playwright-re-prints.mjs has the question that asks.
postJson = async (url, request) => (url === "/api/line-items/listed-item" ? { ok: true, data: { status: "read", line: null } }
  : { ok: true, data: JSON.parse(askServer(request)) });
["saveSessionState", "transitionGenerationContext", "restoreQuoteCommercialOverrideSnapshot", "quoteCommercialOverrideSnapshot",
  "setSidePanel", "waitForUiPaint", "clearBasisReviewSurface", "showAiRunningBanner", "clearAiFailureBanner", "showAiFailureBanner", "showAiBlockedBanner",
  "renderClarificationQuestions", "renderBasisFailureState", "logClientEvent", "queueActionButtonFocus",
].forEach((name) => { globalThis[name] = () => {}; });
const finished = (status, result) => ({ ok: true, data: { status, generation_run_id: "run-standard-rows", result: { generation_run_id: "run-standard-rows", ...result } } });
const ANSWERS = {
  success: (draft) => finished("completed", { quote_basis: {}, ...draft, line_items: (draft.line_items || []).map(priced) }),
  failed: () => finished("failed", { status: "failed", errors: ["Synthetic failure."] }),
  blocked: () => finished("blocked", { status: "blocked", reason_code: "no_quote_basis", errors: ["Synthetic refusal."] }),
  ai_failed: () => finished("degraded", { source: "local", ai_failed: true, warnings: ["Synthetic warning."] }),
  // As the server sends it (webapp/server.py, the draft result): questions come with an empty basis.
  clarification: () => finished("completed", { blocking_clarification_questions: [{ id: "q1", question: "Synthetic question?" }], quote_basis: {}, quote_basis_sections: [], line_items: [] }),
  connection_lost: () => ({ ok: false, data: { fetch_failed: true } }),
  page_left: () => ({ aborted: true }),
};
const analyse = async ({ outcome = "success", draft = {}, after_refresh: afterRefresh = false }) => {
  answer = ANSWERS[outcome](draft);
  state.images = [{ name: "synthetic.png" }];
  state.pendingFeedback = "";
  state.isAnalysisRunning = false;
  if (!afterRefresh) return handleDraftBasis({});
  Object.assign(state, standardServiceDecisionsForSave()); // the refresh restores the record as it was saved
  state.activeJob = { id: "job-standard-rows", type: "draft", phase: "running", startedAt: new Date().toISOString().replace(/\.\d+Z$/, "Z"), analysisMode: "standard",
    browserRecoveryScope: currentBrowserRecoveryScope() };
  await resumeSavedJob();
  if (!outcome.match(/^(?:connection_lost|page_left)$/) && state.activeJob) throw new Error("the refreshed analysis was not picked up");
};
// The tick and X controls call applyBasisTag with the row's section and index.
const setTag = (id, tag) => {
  const section = state.quoteBasisSections.find((item) => item.lines.some((line) => line.id === id));
  applyBasisTag(section.id, tag, section.lines.findIndex((line) => line.id === id));
};
// New words for one line, applied as Re applies them.
const reword = ({ id, ...words }) => {
  const quoteBasisSections = cloneQuoteBasisSections(state.quoteBasisSections);
  const section = quoteBasisSections.find((item) => item.lines.some((line) => line.id === id));
  const lineIndex = section.lines.findIndex((line) => line.id === id);
  Object.assign(section.lines[lineIndex], words);
  const applied = applyRevisedRow({ quoteBasisSections, _origin: { quoteBasisSections: state.quoteBasisSections, selector: { sectionId: section.id, lineIndex } } });
  state.quoteBasisSections = applied.sections;
  state.quoteBasis = quoteBasisFromSections(applied.sections);
  state.lineItems = applied.lineItems;
};
// A saved draft reopened through the page's own restore, as the saved quotes list and a reload do.
const reopen = async (saved, viewOnly = false) => {
  const restored = await applyQuoteSessionSnapshot({
    version: QUOTE_SESSION_STATE_VERSION, browserRecoveryScope: currentBrowserRecoveryScope(), images: [], quoteBasis: {},
    outputRows: [], originalOutputRows: [], analysisFindings: [], blockingClarificationQuestions: [], pricingMatches: [],
    basisChat: {}, ...saved, lineItems: (saved.lineItems || []).map(priced),
  }, { forceQuoteView: true, viewOnly });
  if (restored !== true) throw new Error("the saved draft was not restored");
};
// An edit typed into an Output cell (denomination "quote": the cell for the quote's own currency), committed by the page's own editor code. Output starts from the priced rows.
const editOutput = ({ id, field, value, denomination }) => {
  if (!state.outputRows.length) state.outputRows = state.lineItems.map(normalizeOutputRow);
  const index = state.outputRows.findIndex((row) => row.source_basis_line_id === id);
  const editor = { dataset: { outputEditorField: field, outputRow: String(index) }, value, isConnected: true,
    setAttribute: () => {}, setCustomValidity: () => {}, closest: () => null };
  activeOutputEditor = { editor, row: state.outputRows[index], revision: state.outputRevision,
    denomination: denomination || outputPriceDenomination(state.outputRows[index]), staged: false };
  if (commitOutputEditor(editor) !== "committed") throw new Error("the Output edit was not committed");
};
// Staff press Confirm: every line still open gets its tick, and the page's own Confirm runs. Only the request is stood in
// for: the test answers it with the server's own function.
let said = [];
const showMessages = renderOutputValidationMessages;
renderOutputValidationMessages = (messages) => { said = messages || []; return showMessages(messages); };
const tickOpenLines = () => {
  const open = () => state.quoteBasisSections.flatMap((section) => section.lines).find((line) => line.tag === "Confirm");
  while (open()) setTag(open().id, "Include");
};
const confirm = async () => {
  tickOpenLines();
  await confirmBasis();
  if (!state.basisConfirmed) throw new Error("Confirm was refused");
};
// Output as staff read it: the rows as the page saves and sends them, what each Amount cell shows, the status, and
// for Download Excel and View PDF whether each is off, why, and the messages above the table once it is pressed.
const outputView = () => {
  state.activeSidePanel = "output";
  updateDownloadButton();
  const press = ({ title, disabled }, pressed) => {
    state.outputErrors = [];
    if (disabled === "true") pressed();
    return { off: disabled === "true", why: title, named: [...state.outputErrors] };
  };
  return {
    lifecycle: state.quoteCommercialLifecycle, review: quoteCommercialReviewRequired(), rows: state.outputRows, line_items: outputRowsToLineItems(),
    amounts: state.outputRows.map((row) => outputCellDisplayValue(row, "amount")), status: outputHeaderStatus().label,
    excel: press(buttons.sideDownloadButton, () => sayDownloadBlocked()),
    pdf: press(buttons.sideViewPdfButton, () => handleViewPdf({ preventDefault: () => {} })),
  };
};
// Use reference price in the row's price cell, through the page's own code. The server has given this row's price before, so it
// answers the first request with it. Returns whether the page sent anything.
// refused: the server gives no price.
const chooseListPrice = async (id, refused) => {
  const row = state.outputRows.find((entry) => entry.source_basis_line_id === id), editor = {}, asked = [];
  activeOutputEditor = { editor, row, revision: state.outputRevision };
  Object.assign(state, { quoteSessionId: "quote-standard-rows", pricingDraftVersion: "a".repeat(64) });
  const [baseline, post] = [outputCatalogueBaseline, postJson];
  outputCatalogueBaseline = (entry) => outputReferenceCatalogItem(entry)?.sale_unit_price ?? null; // as for a signed-in quote of this reference
  buildLineItemNormalizePayload = () => ({ quote_session: { draft_state: {} } });
  postJson = async (url, payload) => { asked.push(url); return refused ? { ok: false, data: {} } : { ok: true, data: { status: "normalized", line_items: payload.line_items } }; };
  const outcome = await applyOutputReferencePricing({ isConnected: true, disabled: false, dataset: {}, closest: () => ({ contains: () => true }) });
  [outputCatalogueBaseline, postJson] = [baseline, post];
  if (outcome !== (!asked.length ? "unchanged" : refused ? "blocked" : "committed")) throw new Error("Use reference price: " + outcome + " " + JSON.stringify(said));
  return Boolean(asked.length);
};
(async () => {
const steps = [];
let lastOutput = []; // the Output the last analysis closed
for (const step of input.steps) {
  if (step.adopt && state.outputRows.length) lastOutput = state.outputRows;
  if (step.reopen) await reopen(step.reopen, step.view_only);
  if (step.adopt) await analyse({ draft: step.adopt });
  if (step.analyse) await analyse(step.analyse);
  if (step.reword) reword(step.reword);
  if (step.apply_size) { // Apply on a Known details size, through the card's own button
    state.knownDetailsSize = { proposal: { booth_size: "6m x 6m", applied: { ...step.apply_size, line_items: step.apply_size.line_items.map(priced) }, resized_lines: null, passed_items: step.passed_items } };
    await decideKnownDetailsSize("apply");
  }
  if (step.decide_size) await decideKnownDetailsSize(step.decide_size); // The same card's own buttons, for an adopted draft that has one
  if (step.tag) setTag(step.tag.id, step.tag.tag);
  if (step.pick) { // A possible match of a line, by the item it stands for
    const section = state.quoteBasisSections.find((item) => item.lines.some((line) => line.id === step.pick.id));
    const lineIndex = section.lines.findIndex((line) => line.id === step.pick.id);
    applyPossiblePricingMatch(section.id, lineIndex, section.lines[lineIndex].possible_pricing_matches.findIndex((match) => match.pricing_keyword === step.pick.item));
  }
  // The words on each line's offers, as Quote Basis shows them.
  const offers = Object.fromEntries(state.quoteBasisSections.flatMap((section) => section.lines.map((line, index) => [line.id,
    [...basisPossibleMatchesHtml(section, line, index).matchAll(/<button[^>]*>([^]*?)<\\/button>/g)].map(([, words]) => words.replace(/<[^>]*>/g, "").replace(/\\s+/g, " ").trim())])));
  if (step.reset) resetQuoteBasisToOriginal();
  if (step.restore !== undefined) state.standardServiceRows = normalizeStandardServiceDecisions(step.restore);
  if (step.confirmed) { // Output after a Confirm: the rows staff type in are the quote's own, without a row for an X'd line.
    tickOpenLines();
    const left = new Set(state.quoteBasisSections.flatMap((section) => section.lines.filter((line) => line.tag === "Exclude").map((line) => line.id)));
    state.outputRows = state.lineItems.filter((item) => !left.has(item.source_basis_line_id)).map(normalizeOutputRow);
    Object.assign(state, { originalOutputRows: snapshotOutputRows(state.outputRows), basisConfirmed: true });
  }
  if (step.confirm) await confirm();
  // A quote reopened before its next Confirm shows the Output from before again, as the server kept it.
  if (step.reopened) state.outputRows = (state.heldOutput?.rows || lastOutput).map(normalizeOutputRow);
  if (step.basis_quantity) { // The quantity box of a Quote Basis line
    const section = state.quoteBasisSections.find((item) => item.lines.some((line) => line.id === step.basis_quantity.id));
    if (!applyBasisFreeQuantity(section.id, section.lines.findIndex((line) => line.id === step.basis_quantity.id), step.basis_quantity.value)) throw new Error("the quantity was not taken");
  }
  if (step.price_list_changed) reference.digest_sha256 = "sha256:" + "b".repeat(64); // an admin saved the pricing reference anew
  if (step.currency) committedOutputCurrency = step.currency; // the quote's own, as Customer sets it
  if (step.edit) editOutput(step.edit);
  if (step.delete_row) { // The row's own Delete, answered with yes
    requestOutputRowDelete(state.outputRows.findIndex((row) => row.source_basis_line_id === step.delete_row));
    confirmOutputRowDelete();
  }
  let usedReference;
  if (step.use_reference) usedReference = await chooseListPrice(step.use_reference, step.refused_by_server);
  if (step.reset_output) await resetOutputDraft();
  if (step.refused) { // Confirm refused these lines: { text, clash: the item and words that do not fit, if any, out: X'd since }
    const refusedLines = step.refused.map((line, index) => ({ id: "refused-" + index, ...line }));
    state.quoteBasisSections = [{ id: "refused", title: "Refused", lines: refusedLines.map(({ id, text, out }) => ({ id, text, tag: out ? "Exclude" : "Include" })) }];
    said = [refusedReinclusionsMessage(new Map(refusedLines.map(({ id, text, clash }) => [id, { text, clash }])))];
  }
  if (step.shortened) said = [duplicateLinesNote([{ text: step.shortened }]), clashingWordsText({ item: "deck", words: [step.shortened] }),
    quoteSessionDeleteNames([{ session_id: "quote-01", customer_summary: { customer_name: step.shortened } }])];
  if (step.included !== undefined) applyOutputIncludedAction({ dataset: { outputRow: String(step.included) } });
  const errorsAfterStep = [...state.outputErrors];
  steps.push({ ...view(), offers, used_reference: usedReference, said: [...said], output: step.output ? { errors_after_step: errorsAfterStep, ...outputView() } : undefined });
}
return { steps, rows: STANDARD_SERVICE_ROWS };
})().then(finish);
`, ctx);
