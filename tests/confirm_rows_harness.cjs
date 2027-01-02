// Runs the rows a Confirm sends, the row Re leaves behind, what X and the tick do to a line, what the page says when a quote is not saved, and the size of a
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
  quoteSaveConflict: "{ holdsNoChange: () => false }",
  recoveryAcknowledgement: "() => null",
  forgetRecoveryAcknowledgedDraft: "() => {}",
  commitActiveOutputEditor: "() => 'none'",
  appIsBusy: "() => false",
  markOutputRowsDirty: "() => {}",
  outputRowsValid: "() => ({ errors: [] })",
  renderPricingMatches: "() => {}",
  renderMatchSummary: "() => {}",
  renderOutputValidationMessages: "() => {}",
  setResultStatus: "() => {}",
  syncControlStates: "() => {}",
  keepQuoteChange: "(change) => kept.push(change)",
  invalidateBasisChatAuthority: "() => {}",
  setDownloadFiles: "() => {}",
  clearPricingReviewMessages: "() => {}",
  setWorkflowStage: "() => {}",
  updateQuoteBasisCard: "() => {}",
  quoteCommercialReviewRequired: "() => false",
  updateBasisLines: "() => {}",
  // The server's answer to a request for prices: each line asked for has its own item's price (input.reference), unless the
  // server refuses it (429) or no answer comes.
  refreshLineItemsFromServer: `async ({ copiedPrices }) => {
    if (serverSays === "refused") return { ok: false, status: 429, data: { status: "failed" } };
    if (serverSays === "lost") return { ok: false, status: 0, data: { status: "failed", fetch_failed: true } };
    state.lineItems = state.lineItems.map((row) => {
      if (!copiedPrices(row)) return row;
      const reference = currentPricingReference(), catalogItem = pricingReferenceCatalogItem(reference, includedBasisLines().get(row.source_basis_line_id).pricing_keyword);
      const next = { ...row, pricing_keyword: catalogItem.id, price_mode: "Priced" };
      return { ...next, pricing_authority: buildPricingAuthority("catalog", next, { price: catalogItem.catalog_unit_price, reference, catalogItem }) };
    });
    return { ok: true, data: { status: "normalized" } };
  }`,
};
Object.entries(given).forEach(([name, body]) => vm.runInContext(`var ${name} = ${body};`, page));
vm.runInContext("var state = { outputRows: [], lineItems: [] }, basisPricingIndex = null, browserRecoveryEpoch = 1, quoteSessionDraftSavePromise = null, serverSays = 'given', dialogs = [], kept = [], DEFAULT_TAX_RATE = 0.09;", page);
const loaded = new Set([...Object.keys(given), "DEFAULT_TAX_RATE"]);
function load(name) {
  const body = functions.get(name) || constants.get(name) || classes.get(name);
  if (loaded.has(name) || !body) return;
  loaded.add(name);
  for (const used of body.matchAll(/\b([a-zA-Z_][A-Za-z0-9_]*)\b/g)) load(used[1]);
  vm.runInContext(body, page);
}
["HeldOutput", "outputRowsToLineItems", "normalizeLineItem", "revisedQuoteRowForApply", "copiedCatalogueMatches", "QuoteSaveConflict", "buildLineItemNormalizePayload", "captureOriginalAnalysisSnapshot",
  "settlePricingSelection", "resetPricesNotGiven", "transitionGenerationContext", "basisGroupsAsShown", "copiedAnalysis", "copiedQuotePricingRow", "forgetConfirmedCopiedMatches",
  "resetOutputDraft", "resetQuoteBasisToOriginal", "outputRowsAlignedToBasis", "effectiveOutputUnitPrice", "retagBasisLine", "retagBasisSectionConfirmLines",
  "renderQuoteBasisMessage", "basisOutputLineCount", "includedBasisOutputRows", "unresolvedConfirmLines"].forEach(load);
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
  // Every row staff deleted, and what changed since: whether a Confirm would leave Output empty, and whose price it does not ask.
  result.emptied = (input.emptied || []).map(({ lines, now, confirmed, rows, again }) => {
    const sections = (all) => [{ id: "floors", title: "Floors", lines: all }];
    const own = (all) => all.map(normalizeOutputRow);
    Object.assign(state, { basisConfirmed: true, quoteBasisSections: sections(lines), outputRows: own(rows), originalOutputRows: own(confirmed), heldOutput: null });
    HeldOutput.clearForBasisChange();
    if (again) HeldOutput.tagged(again);
    state.quoteBasisSections = sections(now);
    const held = new HeldOutput(state.heldOutput);
    return { empty: HeldOutput.everyRowDeleted(), settled: includedBasisOutputRows().filter((row) => held.isSettled(row)).map(HeldOutput.idOf) };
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
  const open = (draft) => Object.assign(state, { heldOutput: null, knownDetailsSize: null, outputRows: [], lineItems: [], ...JSON.parse(JSON.stringify(draft)) });
  const copyOf = (draft) => ({ ...draft, ...Object.fromEntries(["lineItems", "outputRows", "originalOutputRows"].map((name) => [name,
    (draft[name] || []).map((row) => copiedQuotePricingRow(row, normalizeOutputRow))])), originalAnalysisSnapshot: copiedAnalysis(draft.originalAnalysisSnapshot, draft) });
  // What staff do, one step after the other, on the quote and on its copy.
  const steps = {
    delete: (id) => ["lineItems", "outputRows"].forEach((name) => { state[name] = state[name].filter((row) => row.source_basis_line_id !== id); }),
    unit: ([id, unit]) => ["lineItems", "outputRows"].forEach((name) => { state[name] = state[name].map((row) => (row.source_basis_line_id !== id ? row
      : { ...row, unit, pricing_authority: { ...row.pricing_authority, variant: "historical" } })); }),
    exclude: (id) => {
      state.quoteBasisSections[0].lines.find((line) => line.id === id).tag = "Exclude";
      state.basisConfirmed = false;
    },
    tag: ([id, tag]) => applyBasisTag("floors", tag, state.quoteBasisSections[0].lines.findIndex((line) => line.id === id)),
    reword: ([id, text]) => { state.quoteBasisSections[0].lines.find((line) => line.id === id).text = text; },
    // Confirm's answer: these rows, for the lines as they are.
    confirm: (rows) => {
      Object.assign(state, JSON.parse(JSON.stringify({ outputRows: rows, originalOutputRows: rows, lineItems: rows })), { basisConfirmed: true });
      forgetConfirmedCopiedMatches();
    },
    resetOutput: async (answer = "given") => {
      serverSays = answer;
      await resetOutputDraft();
      serverSays = "given";
    },
    resetBasis: () => resetQuoteBasisToOriginal(),
  };
  // One line and a press of its own button, or of its block's as the card shows it: the line then kept, as shown, how it is saved, and whether
  // its row asks for its old price again. Each line was saved as left out.
  result.presses = (input.presses || []).map(({ line, beside = [], tag, block, rows = [] }) => {
    open({ lineItems: rows, originalOutputRows: [], quoteBasisSections: [{ id: "floors", title: "Floors", lines: [line, ...beside] }] });
    kept.length = 0;
    state.savedExclusions = { sessionId: safeQuoteSessionId(state.quoteSessionId || ""), ids: new Set([line.id]) };
    const group = block ? basisGroupsAsShown(normalizeQuoteBasisSections(state.quoteBasisSections)).find(({ sections }) => sections.length).group : "";
    if (block) retagBasisSectionConfirmLines("floors", tag, group);
    else retagBasisLine("floors", 0, tag);
    return { group, stored: state.quoteBasisSections[0].lines[0], beside: state.quoteBasisSections[0].lines.slice(1), shown: normalizeQuoteBasisSections(state.quoteBasisSections)[0].lines, kept: [...kept],
      priceAgain: state.lineItems.some((row) => Boolean(row.reincluded_catalog_selection)) };
  });
  // The Quote Basis group of each line after the steps, on a quote and on its copy.
  result.copies = (async () => {
    const found = [];
    for (const { draft, does = [], times = 1 } of input.copies || []) {
      const both = [];
      for (const copied of [false, true]) {
        open(copied ? Array.from({ length: times }).reduce(copyOf, draft) : draft);
        if (copied && draft.basisConfirmed) {
          // The server prices the copy of a confirmed quote for itself before staff see it (priceDuplicatedOutput).
          Object.assign(state, JSON.parse(JSON.stringify({ outputRows: draft.outputRows, lineItems: draft.lineItems })));
          forgetConfirmedCopiedMatches();
        }
        for (const [step, given] of does) await steps[step](given);
        both.push(Object.fromEntries(basisGroupsAsShown(state.quoteBasisSections).flatMap(({ group, sections }) => sections.flatMap((section) => section.reviewLineEntries.map(({ line }) => [line.id, group])))));
      }
      found.push(both);
    }
    return found;
  })();
  // The rows Confirm keeps for these lines, and how often it compared a row's group with a line's.
  const sameGroup = outputRowSectionMatchesBasis;
  result.aligned = (input.aligned || []).map(({ sections, rows }) => {
    let compared = 0;
    outputRowSectionMatchesBasis = (...given) => { compared += 1; return sameGroup(...given); };
    state.quoteBasisSections = sections;
    const kept = outputRowsAlignedToBasis(rows.map(normalizeOutputRow)).map((row) => [row.source_basis_line_id, row.quantity, row.description]);
    outputRowSectionMatchesBasis = sameGroup;
    return { kept, compared };
  });
  // One saved line: how the card shows it and what it counts, whether Confirm waits for it, and the rows Output is built with.
  result.read = (input.read || []).map((line) => {
    Object.assign(state, { basisConfirmed: false, heldOutput: null, outputRows: [], lineItems: [], quoteBasisSections: [{ id: "floors", title: "Floors", lines: [line] }] });
    const ids = (rows) => rows.map((row) => row.source_basis_line_id);
    const row = normalizeOutputRow({ section: "Floors", description: line.text, quantity: line.quantity, unit: line.unit, source_basis_line_id: line.id });
    return {
      shown: basisGroupsAsShown(basisSections()).flatMap(({ sections }) => sections.flatMap((section) => section.lines.map(({ tag, text }) => [tag, text]))),
      card_count: Number(renderQuoteBasisMessage().split("</strong> output line")[0].split("<strong>").at(-1)), count: basisOutputLineCount(),
      waits: unresolvedConfirmLines().length, rows: ids(outputRowsAlignedToBasis([row])), made: ids(outputRowsAlignedToBasis([])), missing: ids(includedBasisOutputRows()),
    };
  });
  // The rows Reset Draft on Output leaves.
  result.resets = result.copies.then(async () => {
    const found = [];
    for (const { draft, copied, answers = ["given"] } of input.resets || []) {
      open(copied ? copyOf(draft) : draft);
      state.outputRows = draft.outputRows.map(normalizeOutputRow);
      for (const answer of answers) await steps.resetOutput(answer);
      found.push(state.outputRows.map((row) => [row.source_basis_line_id, row.pricing_authority?.variant, row.pricing_keyword, row.catalog_description, effectiveOutputUnitPrice(row)]));
    }
    return found;
  });
`, page);
Promise.all([page.result.copies, page.result.resets]).then(([copies, resets]) => process.stdout.write(JSON.stringify({ ...page.result, copies, resets })));
