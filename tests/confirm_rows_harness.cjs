// Runs the rows a Confirm sends, the row Re leaves behind, what the page says when a quote is not saved, and the size of a
// whole Confirm, on quotes read from stdin (#445), for tests/test_confirm_rows.py and tests/test_long_quotes.py. Every page
// function and constant the roots use is taken from app.js unchanged; only what the page reads from its own screen (tax,
// currency, exchange rate, the selected reference) is given here. Made-up quotes only.
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("webapp/static/app.js", "utf8");
const parts = (pattern) => new Map([...source.matchAll(pattern)].map((match) => [match[1], match[0]]));
const functions = parts(/^(?:async )?function ([A-Za-z0-9_]+)\([^]*?^}/gm);
const constants = parts(/^const ([A-Z][A-Z0-9_]*) = [^]*?;$/gm);
const classes = parts(/^class ([A-Za-z0-9]+) (?:.*\{\}$|[^]*?^\})/gm);
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const page = { input, result: null };
vm.createContext(page);
const given = {
  collectTaxDetails: "() => ({ label: 'GST', rate: 0.09 })",
  collectQuoteCurrency: "() => 'SGD'",
  collectQuoteExchangeRate: "() => 1",
  quoteCommercialStateIsOwned: "() => false",
  outputRowFxMultiplier: "() => 1",
  currentPricingReference: "() => input.reference",
  synchronizeOwnedOutputRowPrice: "(row) => row",
  exactPricingReferenceSectionTitle: "() => ''",
  showQuoteNotSavedModal: "(message) => dialogs.push(message)",
  generationProfileIdForPayload: "() => 'company:synthetic'",
  selectedPreset: "() => null",
  currentProfile: "() => null",
  selectedPricingReferenceTax: "() => ({ label: 'GST', rate: 0.09 })",
  selectedPricingReferenceCurrency: "() => 'SGD'",
  collectQuoteDetails: "() => ({ client: {}, project: {} })",
  dashboardCommercialsFromState: "() => ({})",
  buildSessionSnapshot: "() => ({ ...state })",
  currentGenerationContext: "() => ({ session_id: state.quoteSessionId, run_id: '' })",
  elements: "{}",
  refusedQuoteSave: "{ hold() {} }",
  ownQuoteSaves: "{ answered() {} }",
};
Object.entries(given).forEach(([name, body]) => vm.runInContext(`var ${name} = ${body};`, page));
vm.runInContext("var state = {}, dialogs = [], DEFAULT_TAX_RATE = 0.09;", page);
const loaded = new Set([...Object.keys(given), "DEFAULT_TAX_RATE"]);
function load(name) {
  const body = functions.get(name) || constants.get(name) || classes.get(name);
  if (loaded.has(name) || !body) return;
  loaded.add(name);
  for (const used of body.matchAll(/\b([a-zA-Z_][A-Za-z0-9_]*)\b/g)) load(used[1]);
  vm.runInContext(body, page);
}
["HeldOutput", "outputRowsToLineItems", "normalizeLineItem", "revisedQuoteRowForApply", "copiedCatalogueMatches", "QuoteSaveConflict", "buildLineItemNormalizePayload", "captureOriginalAnalysisSnapshot",
  "settlePricingSelection", "resetPricesNotGiven", "transitionGenerationContext"].forEach(load);
vm.runInContext(`
  const say = (row) => ({ id: row.source_basis_line_id, quantity: row.quantity, unit: row.unit, price: row.pricing_authority?.variant || "", words: row.description });
  // The quote as it is when Confirm is pressed: Output held these rows, staff deleted some, then changed a line.
  const confirm = ({ lines, now, rows }) => {
    const sections = (all) => [{ id: "floors", title: "Floors", lines: all }];
    Object.assign(state, { basisConfirmed: false, outputRows: [], quoteBasisSections: sections(lines) });
    const heldOutput = { rows: rows.map(normalizeLineItem), confirmedRows: rows.map(normalizeLineItem), lines: HeldOutput.lines() };
    Object.assign(state, { quoteBasisSections: sections(now), lineItems: rows.map(normalizeLineItem) });
    const typed = new HeldOutput(heldOutput);
    const sent = typed.basisRows(state.lineItems);
    return { sent: sent.map(say), after_a_refusal: typed.ownRows(sent).map(say) };
  };
  // A copy, a line of it changed by Re: the row it leaves.
  const revise = ({ copied, analysed, row, before, line }) => {
    state.originalAnalysisSnapshot = { copied_matches: copied, quote_basis_sections: analysed };
    return say(revisedQuoteRowForApply(row, before, line));
  };
  result = { confirms: (input.confirms || []).map(confirm), notes: (input.sources || []).map(copiedCatalogueMatches), revised: [] };
  for (const why of input.held || []) {
    Object.assign(state, { pricingDraftVersion: false, quoteSaveUnanswered: why, quoteSessionId: "quote-synthetic", activeAppView: "quote" });
    new QuoteSaveConflict({}).report();
  }
  result.dialogs = dialogs;
  // What a request for prices was answered: what the quote is left as, and what Reset Draft says of it.
  result.answers = (input.answers || []).map((answer) => {
    Object.assign(state, { quoteSessionId: "quote-synthetic", pricingDraftVersion: "saved-version", quoteSaveUnanswered: "" });
    const refused = settlePricingSelection(answer, "saved-version", {});
    const left = [refused, state.pricingDraftVersion, state.quoteSaveUnanswered, resetPricesNotGiven(answer)];
    // Staff move on to another quote, which has its own state.
    transitionGenerationContext("quote-other", "");
    return [...left, state.quoteSaveUnanswered];
  });
  // Every row staff deleted, and what changed since: whether a Confirm would leave Output empty.
  result.emptied = (input.emptied || []).map(({ lines, now, confirmed, rows, again }) => {
    const sections = (all) => [{ id: "floors", title: "Floors", lines: all }];
    const own = (all) => all.map(normalizeOutputRow);
    Object.assign(state, { basisConfirmed: true, quoteBasisSections: sections(lines), outputRows: own(rows), originalOutputRows: own(confirmed), heldOutput: null });
    HeldOutput.clearForBasisChange();
    if (again) HeldOutput.tagged(again);
    state.quoteBasisSections = sections(now);
    return HeldOutput.everyRowDeleted();
  });
  // The request of a Confirm: every line with its row, in the quote, on Output and in the last Confirm.
  const biggest = (quoteBasisSections) => {
    const fingerprint = "sha256:" + "1".repeat(64);
    const rows = quoteBasisSections.flatMap((section) => section.lines.map((line) => {
      const said = { section: section.title, description: line.text, unit: line.unit, ...(line.pricing_keyword ? { pricing_keyword: line.pricing_keyword } : {}) };
      const catalogue = line.pricing_keyword ? { catalog_source: "company", catalog_item_id: line.pricing_keyword, catalog_digest: fingerprint,
        catalog_section: section.title, catalog_description: line.text, catalog_unit: line.unit } : {};
      return { ...said, quantity: 1, price_mode: "Priced", source_basis_line_id: line.id, unit_price_override: 6, catalog_unit_price: 6, pricing_basis_amount: 6,
        ...(line.pricing_keyword ? { catalog_description: line.text, pricing_reference_description: line.text } : {}),
        pricing_authority: { schema: "swooshz.pricing-authority.v1", version: 1, variant: line.pricing_keyword ? "catalog" : "manual", context: { ...said, source_basis_line_id: line.id }, price: 6, currency: "SGD", ...catalogue },
        category_order: 5, item_order: 21, basis_order: 300001, status: "matched", amount: 6, effective_unit_price: 6, approved_quote_amount: 6,
        pricing_basis_currency: "SGD", pricing_reference_source: "company", pricing_reference_id: "synthetic", pricing_basis_digest: fingerprint };
    }));
    Object.assign(state, { quoteBasisSections, quoteBasis: quoteBasisFromSections(quoteBasisSections), lineItems: rows, outputRows: rows, originalOutputRows: rows,
      heldOutput: null, basisConfirmed: true, quoteSessionId: "quote-synthetic", quoteSessionDraftSaveStarted: true, boothDimensions: {}, images: [], analysisFindings: [] });
    captureOriginalAnalysisSnapshot({ quote_basis_sections: quoteBasisSections });
    // The booth size card still waits for Apply or Discard: the whole draft it would give is in the quote as well.
    state.knownDetailsSize = { decision: null, proposal: normalizeKnownDetailsSizeProposal({ booth_size: "7m x 6m", floor_checked: true, applied: { quote_basis_sections: quoteBasisSections,
      quote_basis: state.quoteBasis, line_items: rows, project: {}, analysis_findings: [] } }) };
    state.pricingMatches = state.outputRows;
    HeldOutput.hold();
    const request = buildLineItemNormalizePayload({ admitReinclusions: true }), draft = request.quote_session.draft_state;
    return [unescape(encodeURIComponent(JSON.stringify(request))).length, rows.length, [draft.lineItems, draft.outputRows, draft.originalOutputRows].map((list) => list.length),
      // The card as Confirm sends it: 0 lines and rows when the page dropped it.
      [draft.knownDetailsSize?.proposal?.applied.quote_basis_sections.flatMap((section) => section.lines), draft.knownDetailsSize?.proposal?.applied.line_items].map((list) => list?.length || 0)];
  };
  if (input.biggest) {
    // The rows are as the server gave them; what the page checks and rounds on its way is not what is measured.
    normalizeLineItem = normalizeOutputRow = (row) => row;
    result.biggest = JSON.parse(JSON.stringify(input.biggest)).map(biggest);
  }
  result.revised = (input.revisions || []).map((revision) => revise({ copied: result.notes[0], ...revision }));
`, page);
process.stdout.write(JSON.stringify(page.result));
