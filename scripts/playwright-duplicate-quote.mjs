// Duplicate Quote lands the copy where its source ended (#445). A finished quote's copy opens at Output with the
// same customer, company, Quote Basis decisions, rows, wording and prices, priced afresh by the server for the copy,
// with no Excel or PDF of its own until staff press Generate (staff are told so); the source keeps its own files. A
// quote that stopped at Quote Basis gives a copy at Quote Basis, a re-analysed quote (before and after its new Confirm)
// is copied whole, a copy the server answers short is refused in plain words with a code and nothing saved, and Modify
// still opens a finished quote at Output. Each copy's saved state is compared field by field with its source's
// (copiedQuoteStateDifferences says what a copy may differ in). Synthetic data, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { copiedQuoteStateDifferences } from "./lib/copied-quote-state.mjs";
import fs from "node:fs/promises";
import path from "node:path";

// Parts, each on a server of its own: the app takes at most 30 quote saves a minute from one person.
const part = ["reanalysed", "later", "rowsLoaded", "rowsUnloaded"].includes(process.argv[2]) ? process.argv[2] : "finished";
const run = new SyntheticQuoteRun("duplicate-quote-" + part);
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
const lines = [
  { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm" },
  { id: "spotlight", section: "Synthetic Lighting And AV", text: "nos. synthetic spotlight 6 inch", quantity: 8, unit: "nos" },
  { id: "chair", section: "Synthetic Rentals", text: "nos. synthetic cafe chair", quantity: 4, unit: "nos" },
].map((line) => ({ ...line, keyword: slug(line.section) + "-" + slug(line.text.replace(/^(?:sqm|nos\.) /, "")) }));
const scenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [...new Set(lines.map((line) => line.section))].map((title) => ({ id: slug(title), title,
    lines: lines.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => (
      { id, tag: "Include", text, quantity, unit, confidence_pct: 95, pricing_keyword: keyword })) })),
  line_items: lines.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} };
// The second analysis of a re-analysed quote: its lines come back with new ids, one is gone (the decal), and two are
// new, one of them with no catalogue match (a Custom line Output asks a price for).
const reanalysis = { raw: {
  ...scenario.raw,
  quote_basis_sections: [
    { id: "synthetic-floors", title: "Synthetic Floors", lines: [
      { id: "carpet-2", tag: "Include", text: "sqm synthetic carpet tile", quantity: 30, unit: "sqm", confidence_pct: 95, pricing_keyword: lines[0].keyword },
      { id: "edging-2", tag: "Include", text: "Curved lounge edging with inlay", quantity: 4, unit: "nos", confidence_pct: 90, pricing_keyword: "" }] },
    { id: "synthetic-lighting-and-av", title: "Synthetic Lighting And AV", lines: [
      { id: "spotlight-2", tag: "Include", text: "nos. synthetic spotlight 6 inch", quantity: 10, unit: "nos", confidence_pct: 95, pricing_keyword: lines[1].keyword }] },
    { id: "synthetic-rentals", title: "Synthetic Rentals", lines: [
      { id: "chair-2", tag: "Include", text: "nos. synthetic cafe chair", quantity: 6, unit: "nos", confidence_pct: 95, pricing_keyword: lines[2].keyword }] },
  ],
  line_items: [
    { source_basis_line_id: "carpet-2", section: "Synthetic Floors", description: "sqm synthetic carpet tile", quantity: 30, unit: "sqm", pricing_keyword: lines[0].keyword },
    { source_basis_line_id: "edging-2", section: "Synthetic Floors", description: "Curved lounge edging with inlay", quantity: 4, unit: "nos", pricing_keyword: "" },
    { source_basis_line_id: "spotlight-2", section: "Synthetic Lighting And AV", description: "nos. synthetic spotlight 6 inch", quantity: 10, unit: "nos", pricing_keyword: lines[1].keyword },
    { source_basis_line_id: "chair-2", section: "Synthetic Rentals", description: "nos. synthetic cafe chair", quantity: 6, unit: "nos", pricing_keyword: lines[2].keyword },
  ],
} };
// A quote with a line the catalogue does not have (its price is left for later) and catalogue lines staff re-word, then
// price by hand or set Included.
const withLaterLine = { raw: {
  ...scenario.raw,
  quote_basis_sections: [
    { id: "synthetic-floors", title: "Synthetic Floors", lines: [
      ...scenario.raw.quote_basis_sections[0].lines,
      { id: "edging", tag: "Include", text: "Curved lounge edging with inlay", quantity: 4, unit: "nos", confidence_pct: 90, pricing_keyword: "" }] },
    ...scenario.raw.quote_basis_sections.slice(1),
  ],
  line_items: [
    ...scenario.raw.line_items,
    { source_basis_line_id: "edging", section: "Synthetic Floors", description: "Curved lounge edging with inlay", quantity: 4, unit: "nos", pricing_keyword: "" },
  ],
} };
// Every kind of Output row by every field staff can change there. Each line gets one of these edits, typed in order.
const OUTPUT_EDITS = {
  untouched: [],
  words: [["description", "Warm white finish, by the front counter"]],
  countedWords: [["description", "12 nos. warm white finish, 300mm high"]],
  unit: [["unit", "days"]],
  quantity: [["quantity", "7"]],
  price: [["unit_price_override", "41.5"]],
  section: [["section", "Front Counter"]],
  included: [["unit_price_override", "Included"]],
  wordsPriced: [["description", "Matt black finish, along the fascia"], ["unit_price_override", "41.5"]],
  wordsIncluded: [["description", "Matt black finish, behind the stage"], ["unit_price_override", "Included"]],
  quantityPriced: [["quantity", "9"], ["unit_price_override", "41.5"]],
  everything: [["section", "Front Counter"], ["description", "Brushed steel finish"], ["unit", "days"], ["quantity", "11"], ["unit_price_override", "41.5"]],
};
// "hand" is a Custom line staff priced by hand before the edit, "later" one the catalogue does not have whose price is
// left for later. The first catalogue line says more than its catalogue item, as an analysis may write it.
const CATALOGUE_ITEMS = [["Synthetic Rentals", "nos. synthetic round table"], ["Synthetic Rentals", "nos. synthetic cafe chair"],
  ["Synthetic Rentals", "nos. synthetic storage cabinet"], ["Synthetic Rentals", "lot synthetic plant set"],
  ["Synthetic Structures", "nos. synthetic rigging point"], ["Synthetic Structures", "m length synthetic wall rail"],
  ["Synthetic Graphics", "sqm synthetic hanging banner"], ["Synthetic Graphics", "nos. synthetic counter decal"],
  ["Synthetic Lighting And AV", "nos. synthetic spotlight 6 inch"], ["Synthetic Lighting And AV", "nos. synthetic socket point"],
  ["Synthetic Floors", "sqm synthetic carpet tile"], ["Synthetic Floors", "sqm synthetic raised deck panel"]];
const OWN_WORDS = ["Curved lounge edging", "Hand painted mural", "Scented hedge arch", "Woven rope ceiling", "Cork message wall", "Mirrored plinth",
  "Velvet backdrop drape", "Bamboo archway", "Neon slogan", "Pebble garden", "Origami mobile", "Copper rain curtain"];
const editedLines = Object.keys(OUTPUT_EDITS).flatMap((edit, index) => {
  const [section, text] = CATALOGUE_ITEMS[index];
  const [, unit, item] = text.match(/^(sqm|nos\.|lot|m length) (.+)$/);
  return [
    { id: "catalogue-" + edit, edit, section, text: index ? text : text + ", white top", quantity: 4 + index, unit: unit.replace(".", ""), keyword: slug(section) + "-" + slug(item) },
    ...["hand", "later"].map((kind, at) => ({ id: kind + "-" + edit, edit, hand: kind === "hand", section: "Bespoke Works",
      text: OWN_WORDS[index] + (at ? " with inlay" : " with trim"), quantity: 3 + index, unit: "nos", keyword: "" })),
  ];
});
const editedRows = { raw: {
  ...scenario.raw,
  quote_basis_sections: [...new Set(editedLines.map((line) => line.section))].map((title) => ({ id: slug(title), title,
    lines: editedLines.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => (
      { id, tag: "Include", text, quantity, unit, confidence_pct: keyword ? 95 : 90, pricing_keyword: keyword })) })),
  line_items: editedLines.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} };
// The two standard service rows, in rounds: each round's edits come on top of the one before.
const STANDARD_EDITS = [
  [],
  [["standard-project-management-fee", [["description", "Project management, two site visits"]]], ["standard-waste-disposal", [["quantity", "2"]]]],
  [["standard-project-management-fee", [["section", "Site Services"], ["unit", "days"]]], ["standard-waste-disposal", [["unit_price_override", "250"]]]],
  [["standard-project-management-fee", [["quantity", "3"], ["unit_price_override", "80"]]], ["standard-waste-disposal", [["description", "Waste disposal, two skips"]]]],
];
const result = {};
const COPIED_WITHOUT_FILES = "Quote copied. The copy has the same Output but no Excel or PDF yet: open it and press Download Excel or View PDF to make them.";
const COPIED_NOT_READY = "Quote copied, but the copy is not ready for Excel or PDF yet: open it, do what Output asks first (such as a price for each row that needs one), then press Download Excel or View PDF.";

const idle = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
const toDashboard = async (page) => {
  await idle(page);
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
};
// What staff see of a quote: the step it opens at, its customer and company, its Quote Basis decisions and its Output.
const quoteOnScreen = (page) => page.evaluate(() => {
  syncRichTextSources();
  return {
    step: state.activeSidePanel,
    customer: elements.clientName.value,
    project: elements.projectTitle.value,
    company: elements.quoteCompanyName.value,
    tags: Object.fromEntries(state.quoteBasisSections.flatMap((section) => section.lines || [])
      .map((line) => [line.id, [normalizeBasisTag(line.tag), Number(line.quantity)]])),
    output: Object.fromEntries(state.outputRows.map((row) => [row.source_basis_line_id || row.description,
      [row.price_mode, row.pricing_authority?.variant || "", effectiveOutputUnitPrice(row), Number(row.quantity), row.description,
        row.unit, row.section, outputCatalogueBaseline(row), outputPricingIsDeferred(row)]])),
    files: [state.downloadFile?.url || "", state.pdfFile?.url || ""],
    outputErrors: state.outputErrors.length,
  };
});
const duplicate = async (page, sourceId) => {
  await toDashboard(page);
  const card = page.locator(`#dashboardSessionsList [data-quote-session-id="${sourceId}"]`);
  await card.waitFor({ state: "visible", timeout: 20000 });
  await card.click();
  await page.locator(`#dashboardSelectedSessionPanel [data-dashboard-panel-action="duplicate-session"]`).click();
  await page.waitForFunction((id) => !appIsBusy() && !state.quoteSessionRestoreBusy && (state.quoteSessionRestoreError
    || (state.activeAppView === "dashboard" && state.dashboardActiveSessionId && state.dashboardActiveSessionId !== id)), sourceId, { timeout: 90000 });
  const done = await page.evaluate(() => ({ id: state.dashboardActiveSessionId, error: state.quoteSessionRestoreError,
    notice: stepMessagePopup.isOpen() ? stepMessagePopup.text : "" }));
  assert(!done.error, "Duplicate failed", done.error);
  copyNotices.push(done.notice);
  return done.id;
};
const copyNotices = [];
// Every line still waiting for a decision gets its tick (Include, or Custom for a line with no catalogue match).
const decideAll = async (page) => {
  const ticks = "#basisReviewSurface .basis-line-tag-button:is([data-basis-tag='Include'], [data-basis-tag='Custom'])";
  for (let round = 0; round < 40 && (await page.evaluate(() => unresolvedConfirmLines().length)) > 0; round += 1) {
    const index = await page.evaluate((selector) => [...document.querySelectorAll(selector)].findIndex((button) => {
      const line = state.quoteBasisSections.find((section) => section.id === button.dataset.basisSection)?.lines?.[Number(button.dataset.basisLineIndex)];
      return line && (normalizeBasisTag(line.tag) === "Confirm" || isPendingAiProposalLine(line));
    }), ticks);
    assert(index >= 0, "a line waiting for a decision has no tick");
    await page.locator(ticks).nth(index).click();
    await idle(page);
  }
};
const toOutput = async (page) => {
  await decideAll(page);
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await idle(page);
};
const outputIndex = (page, lineId) => page.evaluate((id) => state.outputRows.findIndex((row) => row.source_basis_line_id === id), lineId);
// Staff type in an Output cell; leaving the cell keeps what they typed. saved false goes on before the quote is saved, as
// staff do, so a run of edits is one save.
const typeInOutput = async (page, lineId, field, value, { saved = true } = {}) => {
  const index = await outputIndex(page, lineId);
  assert(index >= 0, "Output has no row for " + lineId);
  await page.locator(`#pricingMatchesBody tr[data-output-row="${index}"] [data-output-edit-field="${field}"]`).first().click();
  const editor = page.locator("#pricingMatchesBody [data-output-editor-field]").first();
  await editor.waitFor({ state: "visible", timeout: 15000 });
  await editor.fill(value);
  await editor.press(field === "description" ? "Tab" : "Enter");
  await page.waitForFunction(() => !document.querySelector("#pricingMatchesBody [data-output-editor-field]"), null, { timeout: 15000 });
  if (saved) await idle(page);
};
// Each row still without a price gets one typed in, as Output asks.
const priceOpenRows = async (page) => {
  for (let round = 0; round < 20; round += 1) {
    const open = await page.evaluate(() => state.outputRows.find((row) => row.price_mode !== "Included" && !outputPricingIsDeferred(row)
      && effectiveOutputUnitPrice(row) === null)?.source_basis_line_id || "");
    if (!open) return;
    await typeInOutput(page, open, "unit_price_override", "10");
  }
  assert(false, "Output still asks for prices");
};
const downloadExcel = async (page, name) => {
  const download = page.waitForEvent("download", { timeout: 90000 });
  await page.locator("#sideDownloadButton").click();
  try { await (await download).saveAs(path.join(run.runRoot, name)); }
  catch (error) {
    await page.screenshot({ path: path.join(run.runRoot, name + ".png") });
    console.error("Excel was not downloaded:", JSON.stringify(await page.evaluate(() => ({ editor: Boolean(document.querySelector("[data-output-editor-field]")), popup: stepMessagePopup.text, errors: state.outputErrors, busy: appIsBusy(),
      box: document.querySelector("#excelGeneratingModal")?.innerText.trim(), file: state.downloadFile?.name || "", stage: state.workflowStage, button: document.querySelector("#sideDownloadButton").title }))));
    throw error;
  }
  await idle(page);
};
const savedFiles = async (sessionId) => {
  const record = await run.record(sessionId);
  return Object.fromEntries(Object.entries(record.exports || {}).map(([kind, file]) => [kind, Boolean(file?.filename)]));
};

// A copy holds every row as its source's Output has it: a quote with every kind of row, each changed in another way, and
// the copy read back from storage and on screen after each round of edits.
const everyRow = async (page, loadCompany) => {
  await run.buildToBasis(page, { loadCompany });
  await toOutput(page);
  const sourceId = await page.evaluate(() => state.quoteSessionId);
  const type = async (lineId, edits) => { for (const [field, value] of edits) await typeInOutput(page, lineId, field, value, { saved: false }); };
  for (const line of editedLines) await type(line.id, [...(line.hand ? [["unit_price_override", "30"]] : []), ...OUTPUT_EDITS[line.edit]]);
  await idle(page);
  // What differs, by round and row: the saved fields, and the row on screen.
  const wrong = {};
  const note = (round, row, what) => { (wrong[`round ${round}, ${row}`] ||= []).push(what); };
  let copyId = "";
  for (const [round, edits] of STANDARD_EDITS.entries()) {
    for (const [lineId, fields] of edits) await type(lineId, fields);
    await idle(page);
    const source = await quoteOnScreen(page);
    copyId = await duplicate(page, sourceId);
    const saved = JSON.stringify((await run.record(sourceId)).draft_state);
    copiedQuoteStateDifferences(await run.record(sourceId), await run.record(copyId)).forEach((difference) => {
      const at = difference.path.match(/^draft_state\.(\w+)\[(\d+)\]/);
      note(round, at ? JSON.parse(saved)[at[1]]?.[at[2]]?.source_basis_line_id : "the quote", `${difference.path}: ${difference.source} > ${difference.copy}`);
    });
    await run.openDashboardQuote(page, copyId);
    const copy = await quoteOnScreen(page);
    for (const id of Object.keys({ ...source.output, ...copy.output })) {
      const [shown, expected] = [copy, source].map((quote) => JSON.stringify(quote.output[id]));
      if (shown !== expected) note(round, id, `on screen: ${expected} > ${shown}`);
    }
    if (copy.step !== "output") note(round, "the quote", "the copy opens at " + copy.step);
    if (JSON.stringify((await run.record(sourceId)).draft_state) !== saved) note(round, "the quote", "opening the copy changed the source");
    if (round < STANDARD_EDITS.length - 1) {
      await toDashboard(page);
      await run.openDashboardQuote(page, sourceId);
      const { outputErrors } = await quoteOnScreen(page);
      if (outputErrors !== copy.outputErrors) note(round, "the quote", `messages in Output: ${outputErrors} > ${copy.outputErrors}`);
    }
  }
  const rowsWrong = Object.keys(wrong);
  assert(!rowsWrong.length, "a copied row differs from its source's Output: " + rowsWrong.join("; "), wrong);
  // The server takes every price the copy shows: with the rows its source leaves open priced too, Excel downloads.
  await priceOpenRows(page);
  await downloadExcel(page, "every-row.xlsx");
  return { source: sourceId, copy: copyId, rows: editedLines.length + 2, rounds: STANDARD_EDITS.length };
};

const cases = {
  async rowsLoaded(page) { result.rows = await everyRow(page, true); },
  async rowsUnloaded(page) { result.rows = await everyRow(page, false); },

  async finished(page) {
    // A finished quote: Quote Basis decided (one line X'd), Output confirmed, one row deleted in Output, an Excel generated.
    await run.buildToBasis(page);
    await run.tickOpenLines(page);
    await run.tag(page, "chair", "Exclude");
    await run.confirm(page);
    await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
    await idle(page);
    const deletedIndex = await page.evaluate(() => state.outputRows.findIndex((row) => row.source_basis_line_id === "spotlight"));
    assert(deletedIndex >= 0, "the source has no spotlight row to delete");
    await page.locator(`[data-output-delete-row="${deletedIndex}"]`).click();
    await page.locator("#confirmOutputDeleteButton").click();
    await idle(page);
    const sourceId = await page.evaluate(() => state.quoteSessionId);
    await downloadExcel(page, "source.xlsx");
    const source = await quoteOnScreen(page);
    assert(source.step === "output" && source.files[0] && !source.outputErrors, "the source quote did not finish", source);
    assert(Object.values(source.output).some(([mode, variant, price]) => mode === "Priced" && variant === "catalog" && price > 0)
      && !("spotlight" in source.output), "the source has no catalogue price or kept the deleted row", source.output);
    const sourceDraft = (await run.record(sourceId)).draft_state;
    const sourceRecord = JSON.stringify(sourceDraft.outputRows);
    const rowIds = (rows) => (rows || []).map((row) => row.source_basis_line_id);
    const sourceFiles = await savedFiles(sourceId);
    assert(sourceFiles.xlsx, "the source has no saved Excel", sourceFiles);

    // Duplicate: the copy's saved state is its source's, and staff are told it has no Excel or PDF yet. Then open the
    // copy: Output, same quote, priced, no files of its own.
    const copyId = await duplicate(page, sourceId);
    assert(copyNotices.at(-1) === COPIED_WITHOUT_FILES, "staff were not told the copy has no Excel or PDF yet", copyNotices.at(-1));
    // The source is read once the Dashboard has saved it; the copy never changes it.
    const copyDiffers = copiedQuoteStateDifferences(await run.record(sourceId), await run.record(copyId));
    assert(!copyDiffers.length, "the copy's saved state differs from its source's", copyDiffers);
    await run.openDashboardQuote(page, copyId);
    const copy = await quoteOnScreen(page);
    const same = (key) => JSON.stringify(copy[key]) === JSON.stringify(source[key]);
    assert(copy.step === "output", "the copy of a finished quote did not open at Output", { step: copy.step });
    for (const key of ["customer", "project", "company", "tags", "output"]) assert(same(key), "the copy differs from its source: " + key, { copy: copy[key], source: source[key] });
    assert(!copy.files[0] && !copy.files[1] && !copy.outputErrors, "the copy carries the source's files or asks for prices", copy);
    const copyRecord = await run.record(copyId);
    assert(copyRecord.draft_state.activeSidePanel === "output" && !Object.values(await savedFiles(copyId)).some(Boolean),
      "the saved copy is not at Output or holds files", { step: copyRecord.draft_state.activeSidePanel, files: await savedFiles(copyId) });
    result.finished = { source: sourceId, copy: copyId, step: copy.step, output: copy.output };

    // Generate works on the copy, and the source keeps its own rows and files.
    await downloadExcel(page, "copy.xlsx");
    assert((await savedFiles(copyId)).xlsx, "Generate on the copy saved no Excel", await savedFiles(copyId));
    assert(JSON.stringify((await run.record(sourceId)).draft_state.outputRows) === sourceRecord
      && JSON.stringify(await savedFiles(sourceId)) === JSON.stringify(sourceFiles), "duplicating or generating the copy changed the source");

    // Modify of the finished source still opens at Output.
    await toDashboard(page);
    await run.openDashboardQuote(page, sourceId);
    const reopened = await quoteOnScreen(page);
    assert(reopened.step === "output" && JSON.stringify(reopened.output) === JSON.stringify(source.output), "Modify did not open the source at Output", reopened);

    // If the copy cannot be priced (the pricing request fails), it keeps its source's Output and Reset rows, the row deleted in
    // Output stays deleted, and it opens at Output with its catalogue rows asking for a price; nothing is rebuilt from the basis.
    // Staff are told to do what Output asks first, not sent to Download Excel, which stays off until then.
    const refusePricing = (route) => route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ status: "failed", errors: ["Synthetic failure."] }) });
    await page.route("**/api/quote-sessions/pricing-selections", refusePricing);
    const unpricedId = await duplicate(page, sourceId);
    await page.unroute("**/api/quote-sessions/pricing-selections", refusePricing);
    assert(copyNotices.at(-1) === COPIED_NOT_READY, "staff were sent to Download Excel on a copy that could not be priced", copyNotices.at(-1));
    await run.openDashboardQuote(page, unpricedId);
    const unpriced = await quoteOnScreen(page);
    const unpricedDownload = await page.locator("#sideDownloadButton").evaluate((button) => ({ off: button.getAttribute("aria-disabled") === "true", title: button.title }));
    assert(unpricedDownload.off && unpricedDownload.title === "Price every row first.",
      "the copy that could not be priced was said not to be ready for Excel, but Download Excel is on", unpricedDownload);
    const unpricedDraft = (await run.record(unpricedId)).draft_state;
    const kept = {
      step: unpriced.step, confirmed: unpricedDraft.basisConfirmed,
      saved: rowIds(unpricedDraft.outputRows), reset: rowIds(unpricedDraft.originalOutputRows), shown: Object.keys(unpriced.output),
      catalogue: Object.values(unpriced.output).filter(([, variant]) => variant === "catalog").length,
    };
    assert(kept.step === "output" && kept.confirmed === true && JSON.stringify(unpriced.tags) === JSON.stringify(source.tags)
      && JSON.stringify(kept.saved) === JSON.stringify(rowIds(sourceDraft.outputRows))
      && JSON.stringify(kept.reset) === JSON.stringify(rowIds(sourceDraft.originalOutputRows))
      && JSON.stringify(kept.shown) === JSON.stringify(Object.keys(source.output)) && !kept.catalogue,
      "a copy whose pricing failed lost its source's Output, brought back the deleted row or kept a source price", kept);
    // Row by row it still reads as its source's Output does; only a catalogue row says it has no match and holds no price.
    const reads = (row, unpricedCatalogue) => [row.source_basis_line_id, row.section, row.description, Number(row.quantity), row.unit,
      unpricedCatalogue ? "unmatched" : row.status, unpricedCatalogue ? "" : String(row.unit_price_override ?? "")];
    const wantedRows = sourceDraft.outputRows.map((row) => reads(row, row.pricing_authority?.variant === "catalog"));
    const keptRows = unpricedDraft.outputRows.map((row) => reads(row, false));
    assert(JSON.stringify(keptRows) === JSON.stringify(wantedRows), "a copy whose pricing failed changed a row", { source: wantedRows, copy: keptRows });
    result.pricingFailed = { copy: unpricedId, step: unpriced.step, notice: "not ready", download: unpricedDownload.title };

    // A quote that stopped at Quote Basis gives a copy at Quote Basis with the same decisions.
    await toDashboard(page);
    await run.buildToBasis(page);
    await run.tag(page, "spotlight", "Exclude");
    await idle(page);
    const basisSource = await quoteOnScreen(page);
    const basisSourceId = await page.evaluate(() => state.quoteSessionId);
    const basisCopyId = await duplicate(page, basisSourceId);
    // The source is read once the Dashboard has saved it; the copy never changes it.
    const basisDiffers = copiedQuoteStateDifferences(await run.record(basisSourceId), await run.record(basisCopyId));
    assert(!basisDiffers.length, "the saved state of the copy of a quote at Quote Basis differs from its source's", basisDiffers);
    await run.openDashboardQuote(page, basisCopyId);
    const basisCopy = await quoteOnScreen(page);
    assert(basisCopy.step === "basis" && JSON.stringify(basisCopy.tags) === JSON.stringify(basisSource.tags),
      "the copy of a quote at Quote Basis did not open there with the same decisions", { copy: basisCopy, source: basisSource });
    assert(copyNotices.at(-1) === "", "a copy without Output was said to be ready for Excel", copyNotices.at(-1));
    result.basis = { source: basisSourceId, copy: basisCopyId, step: basisCopy.step };
  },

  async reanalysed(page) {
    // A re-analysed quote, built as the quote that failed to copy on 17 Dec was: its company picked without Load (a new
    // quote, whose rows the server prices from Quote Basis), finished with its Output wording edited, then analysed again.
    await run.buildToBasis(page, { loadCompany: false });
    await toOutput(page);
    await typeInOutput(page, "carpet", "description", "Carpet tiles, charcoal, laid on the platform");
    const reId = await page.evaluate(() => state.quoteSessionId);
    await run.setScenario(reanalysis);
    await run.openPanel(page, "basis");
    const firstAnalysis = await page.evaluate(() => state.originalAnalysisSnapshot);
    await page.locator("#analyseAgainButton").click();
    await page.locator("#analysisConfirmStartButton").click();
    await page.waitForFunction((before) => JSON.stringify(state.originalAnalysisSnapshot) !== JSON.stringify(before) && !appIsBusy(),
      firstAnalysis, { timeout: 90000 });
    await run.basisReady(page);
    await idle(page);
    // Before its new Confirm: the copy is its source as saved, at Quote Basis with the new lines.
    const reBasis = await quoteOnScreen(page);
    const reBasisCopyId = await duplicate(page, reId);
    const reBasisDiffers = copiedQuoteStateDifferences(await run.record(reId), await run.record(reBasisCopyId));
    assert(!reBasisDiffers.length, "the copy of a re-analysed quote differs from its source", reBasisDiffers);
    await run.openDashboardQuote(page, reBasisCopyId);
    const reBasisCopy = await quoteOnScreen(page);
    assert(reBasisCopy.step === reBasis.step && JSON.stringify(reBasisCopy.tags) === JSON.stringify(reBasis.tags),
      "the copy of a re-analysed quote did not open where its source was, with the same lines", { copy: reBasisCopy, source: reBasis });
    // Its Output still shows the rows of before the new analysis, without their source's catalogue prices: neither a row nor
    // the subtotal holds one until the copy's own Confirm.
    const copied = await page.evaluate(() => ({
      prices: state.outputRows.filter((row) => row.price_mode === "Priced").map((row) => [row.source_basis_line_id, row.amount, row.pricing_authority?.variant]),
      subtotal: [...document.querySelectorAll("#matchSummary .stat-card")].find((item) => item.querySelector(".stat-card-label").textContent === "Subtotal")
        .querySelector(".stat-card-value").textContent }));
    assert(copied.prices.length && copied.prices.every(([, amount]) => !Number(amount)) && copied.subtotal === "SGD 0.00 + ???",
      "the copy of a re-analysed quote adds up its source's prices", copied);
    // After its new Confirm, a typed price on the new Custom line, new wording and an Excel: the copy is the finished quote.
    await toDashboard(page);
    await run.openDashboardQuote(page, reId);
    await run.openPanel(page, "basis");
    await toOutput(page);
    // The new line with no catalogue match gets its wording and price typed in Output.
    await typeInOutput(page, "edging-2", "description", "Curved lounge edging, oak inlay, 4 pieces");
    await typeInOutput(page, "edging-2", "unit_price_override", "125");
    await priceOpenRows(page);
    await downloadExcel(page, "reanalysed.xlsx");
    const reSource = await quoteOnScreen(page);
    assert(reSource.step === "output" && reSource.files[0] && "edging-2" in reSource.output && !("carpet" in reSource.output),
      "the re-analysed quote did not finish with its new lines", reSource);
    const reCopyId = await duplicate(page, reId);
    assert(copyNotices.at(-1) === COPIED_WITHOUT_FILES, "staff were not told the re-analysed copy has no Excel or PDF yet", copyNotices.at(-1));
    const reDiffers = copiedQuoteStateDifferences(await run.record(reId), await run.record(reCopyId));
    assert(!reDiffers.length, "the copy of a finished re-analysed quote differs from its source", reDiffers);
    // The comparison still reads each row's status: a row the copy labels "quantity-review" ("Quantity needs review")
    // is a difference; only the typed price's "manual-price" label is the copy's own.
    const relabelled = await run.record(reCopyId);
    const relabelledRow = relabelled.draft_state.outputRows.find((row) => row.status && row.status !== "manual-price");
    assert(relabelledRow, "the re-analysed copy has no row to relabel");
    relabelledRow.status = "quantity-review";
    assert(copiedQuoteStateDifferences(await run.record(reId), relabelled).some((difference) => difference.path.endsWith("].status")),
      "the copy comparison does not read a row's status", relabelledRow.source_basis_line_id);
    await run.openDashboardQuote(page, reCopyId);
    const reCopy = await quoteOnScreen(page);
    for (const key of ["step", "customer", "project", "company", "tags", "output"]) {
      assert(JSON.stringify(reCopy[key]) === JSON.stringify(reSource[key]), "the copy of a re-analysed quote differs from its source: " + key, { copy: reCopy[key], source: reSource[key] });
    }
    assert(!reCopy.files[0] && !reCopy.files[1] && !reCopy.outputErrors, "the re-analysed copy carries files or asks for prices", reCopy);
    result.reanalysed = { source: reId, basisCopy: reBasisCopyId, copy: reCopyId, rows: Object.keys(reCopy.output).length };

    // A server answer short of a row is refused: staff read what went wrong with its code, and nothing is saved.
    await toDashboard(page);
    const sessionsBefore = (await fs.readdir(path.join(run.dirs.data, "quote-sessions"))).length;
    const reRecord = JSON.stringify((await run.record(reId)).draft_state.outputRows);
    const dropRow = async (route) => {
      const answer = await route.fetch();
      const body = await answer.json();
      body.line_items = (body.line_items || []).slice(1);
      await route.fulfill({ response: answer, body: JSON.stringify(body) });
    };
    await page.route("**/api/line-items/normalize", dropRow);
    await page.locator(`#dashboardSessionsList [data-quote-session-id="${reId}"]`).click();
    await page.locator(`#dashboardSelectedSessionPanel [data-dashboard-panel-action="duplicate-session"]`).click();
    await page.waitForFunction(() => !appIsBusy() && !state.quoteSessionRestoreBusy && state.quoteSessionRestoreError, null, { timeout: 90000 });
    await page.unroute("**/api/line-items/normalize", dropRow);
    const refused = await page.locator("#dashboardSelectedSessionPanel").innerText();
    assert(/The copy was not saved: the server gave back only \d+ of the quote's \d+ rows/.test(refused) && refused.includes("Code: STATE_CONFLICT."),
      "a short answer was not refused in plain words with its code", refused.slice(0, 600));
    await page.waitForTimeout(2000);
    await idle(page);
    assert((await fs.readdir(path.join(run.dirs.data, "quote-sessions"))).length === sessionsBefore
      && JSON.stringify((await run.record(reId)).draft_state.outputRows) === reRecord, "a refused copy was saved or changed its source");
    result.refused = refused.match(/Code: [A-Z_]+\./)?.[0];
    // The page no longer holds the refused copy: a reload opens the Dashboard, not a quote nobody saved.
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 30000 });
    const reloaded = await page.evaluate(() => ({ view: state.activeAppView, quote: state.quoteSessionId, rows: state.lineItems.length }));
    assert(reloaded.view === "dashboard" && !reloaded.quote && !reloaded.rows, "a refused copy is still on the page after a reload", reloaded);
  },

  async later(page) {
    // A line the catalogue does not have is left to price later, and a catalogue line is re-worded and priced by hand.
    // Each copy keeps both as its source has them, on receipts the server issues for the copy itself.
    const rowOf = (draft, list, lineId) => (draft[list] || []).find((row) => row.source_basis_line_id === lineId) || {};
    const receipt = /^[0-9a-f]{64}$/;
    const laterOnScreen = () => page.evaluate(() => {
      const index = state.outputRows.findIndex((row) => row.source_basis_line_id === "edging");
      return { deferred: outputPricingIsDeferred(state.outputRows[index]), errors: outputRowsValid().errors,
        download: document.querySelector("#sideDownloadButton").getAttribute("aria-disabled") === "true" ? document.querySelector("#sideDownloadButton").title : "on" };
    });
    const copyMatches = async (sourceId, copyId, what) => {
      const differs = copiedQuoteStateDifferences(await run.record(sourceId), await run.record(copyId));
      assert(!differs.length, what + " differs from its source", differs);
    };
    await run.buildToBasis(page);
    const sourceId = await page.evaluate(() => state.quoteSessionId);
    await idle(page);

    // Copied before Confirm, with the line not ticked yet: the copy's own tick and Confirm leave it to price later.
    const earlyCopyId = await duplicate(page, sourceId);
    const sourceOffer = rowOf((await run.record(sourceId)).draft_state, "lineItems", "edging").unmatched_pricing_offer;
    const copyOffer = rowOf((await run.record(earlyCopyId)).draft_state, "lineItems", "edging").unmatched_pricing_offer;
    assert(receipt.test(sourceOffer || ""), "the source has no offer to price its line later", sourceOffer);
    assert(receipt.test(copyOffer || "") && copyOffer !== sourceOffer, "the copy has no price-later offer of its own", { copyOffer, sourceOffer });
    await copyMatches(sourceId, earlyCopyId, "the copy made before Confirm");
    await run.openDashboardQuote(page, earlyCopyId);
    await toOutput(page);
    const early = await laterOnScreen();
    assert(early.deferred && !early.errors.length && early.download === "on", "a copy made before Confirm asks for the price its source leaves for later", early);
    await downloadExcel(page, "early-copy.xlsx");

    // The finished source: the line left for later, the spotlight re-worded and priced by hand.
    await toDashboard(page);
    await run.openDashboardQuote(page, sourceId);
    await toOutput(page);
    await typeInOutput(page, "chair", "description", "Cafe chairs, white, by the counter");
    await typeInOutput(page, "chair", "unit_price_override", "Included");
    await typeInOutput(page, "spotlight", "description", "Warm white spotlights along the fascia");
    await typeInOutput(page, "spotlight", "unit_price_override", "41.5");
    const source = await quoteOnScreen(page);
    const sourceLater = await laterOnScreen();
    assert(sourceLater.deferred && !sourceLater.errors.length, "the source does not leave its line to price later", sourceLater);
    const copyId = await duplicate(page, sourceId);
    assert(copyNotices.at(-1) === COPIED_WITHOUT_FILES, "a copy with a line to price later was said not to be ready", copyNotices.at(-1));
    const sourceDraft = (await run.record(sourceId)).draft_state;
    const copyDraft = (await run.record(copyId)).draft_state;
    const reference = (draft) => ["pricing_keyword", "catalog_description", "pricing_reference_description", "catalog_unit_price"]
      .map((key) => rowOf(draft, "outputRows", "spotlight")[key]);
    assert(reference(sourceDraft).every(Boolean), "the source's re-worded row has no catalogue reference", reference(sourceDraft));
    assert(JSON.stringify(reference(copyDraft)) === JSON.stringify(reference(sourceDraft)), "the copy's re-worded row lost its catalogue reference",
      { copy: reference(copyDraft), source: reference(sourceDraft) });
    await copyMatches(sourceId, copyId, "the copy of a quote with a line to price later");
    await run.openDashboardQuote(page, copyId);
    const copy = await quoteOnScreen(page);
    const later = await laterOnScreen();
    assert(copy.step === "output" && JSON.stringify(copy.output) === JSON.stringify(source.output) && later.deferred && !later.errors.length && later.download === "on",
      "the copy asks for a price its source leaves for later", { copy: copy.output, source: source.output, later });
    await downloadExcel(page, "later-copy.xlsx");
    // A copy of the copy keeps it too, and its line can be priced without a new analysis.
    const secondId = await duplicate(page, copyId);
    await copyMatches(copyId, secondId, "the copy of a copy");
    await run.openDashboardQuote(page, secondId);
    assert((await laterOnScreen()).deferred, "a copy of a copy asks for the price");
    await typeInOutput(page, "edging", "unit_price_override", "125");
    const priced = await page.evaluate(() => effectiveOutputUnitPrice(state.outputRows.find((row) => row.source_basis_line_id === "edging")));
    assert(priced === 125 && !(await laterOnScreen()).errors.length, "the line left for later cannot be priced in the copy", priced);
    // A row re-worded but not priced yet keeps its words in a copy too, and still asks for its price there.
    await typeInOutput(page, "carpet", "description", "Carpet tiles, charcoal, laid on the platform");
    const unpricedSource = await quoteOnScreen(page);
    const thirdId = await duplicate(page, secondId);
    assert(copyNotices.at(-1) === COPIED_NOT_READY, "a copy with a row to price was said to be ready", copyNotices.at(-1));
    await run.openDashboardQuote(page, thirdId);
    const unpricedCopy = await quoteOnScreen(page);
    assert(JSON.stringify(unpricedCopy.output) === JSON.stringify(unpricedSource.output), "the copy lost the words of a row still to price",
      { copy: unpricedCopy.output, source: unpricedSource.output });
    assert(JSON.stringify((await run.record(sourceId)).draft_state.outputRows) === JSON.stringify(sourceDraft.outputRows), "a copy changed its source");
    result.later = { source: sourceId, earlyCopy: earlyCopyId, copy: copyId, copyOfCopy: secondId };
  },
};

try {
  await run.start(part === "later" ? withLaterLine : part.startsWith("rows") ? editedRows : scenario);
  const page = await run.signedInPage();
  await cases[part](page);
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
