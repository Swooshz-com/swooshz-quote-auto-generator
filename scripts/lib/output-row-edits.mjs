// Output as staff use it, for browser checks of what they edit there (#445): a quote with every kind of Output row, each
// changed in another way, and the steps staff take on a quote (type in Output, confirm, duplicate, download).
// Synthetic data, no paid AI.
import { assert, duplicateQuote } from "./synthetic-quote-run.mjs";
import path from "node:path";

const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
// Every kind of Output row by every field staff can change there. Each line gets one of these edits, typed in order.
export const OUTPUT_EDITS = {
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
// "hand" is a Custom line staff priced by hand before the edit, "typed" a catalogue line they typed a price for before it,
// "later" one the catalogue does not have whose price is left for later. The first catalogue line says more than its
// catalogue item, as an analysis may write it.
const CATALOGUE_ITEMS = [["Synthetic Rentals", "nos. synthetic round table"], ["Synthetic Rentals", "nos. synthetic cafe chair"],
  ["Synthetic Rentals", "nos. synthetic storage cabinet"], ["Synthetic Rentals", "lot synthetic plant set"],
  ["Synthetic Structures", "nos. synthetic rigging point"], ["Synthetic Structures", "m length synthetic wall rail"],
  ["Synthetic Graphics", "sqm synthetic hanging banner"], ["Synthetic Graphics", "nos. synthetic counter decal"],
  ["Synthetic Lighting And AV", "nos. synthetic spotlight 6 inch"], ["Synthetic Lighting And AV", "nos. synthetic socket point"],
  ["Synthetic Floors", "sqm synthetic carpet tile"], ["Synthetic Floors", "sqm synthetic raised deck panel"]];
const TYPED_ITEMS = { words: ["Synthetic Floors", "sqm synthetic vinyl floor finish"], countedWords: ["Synthetic Graphics", "sqm synthetic printed wall graphic"],
  section: ["Synthetic Graphics", "nos. synthetic printed system panel"], unit: ["Synthetic Lighting And AV", "nos. synthetic spotlight 3 inch"] };
const OWN_WORDS = ["Curved lounge edging", "Hand painted mural", "Scented hedge arch", "Woven rope ceiling", "Cork message wall", "Mirrored plinth",
  "Velvet backdrop drape", "Bamboo archway", "Neon slogan", "Pebble garden", "Origami mobile", "Copper rain curtain"];
const catalogueLine = (id, edit, [section, text], quantity) => {
  const [, unit, item] = text.match(/^(sqm|nos\.|lot|m length) (.+)$/);
  return { id, edit, section, text, quantity, unit: unit.replace(".", ""), keyword: slug(section) + "-" + slug(item) };
};
export const editedLines = Object.keys(OUTPUT_EDITS).flatMap((edit, index) => {
  const line = catalogueLine("catalogue-" + edit, edit, CATALOGUE_ITEMS[index], 4 + index);
  return [
    index ? line : { ...line, text: line.text + ", white top" },
    ...(TYPED_ITEMS[edit] ? [{ ...catalogueLine("typed-" + edit, edit, TYPED_ITEMS[edit], 5 + index), hand: true }] : []),
    ...["hand", "later"].map((kind, at) => ({ id: kind + "-" + edit, edit, hand: kind === "hand", section: "Bespoke Works",
      text: OWN_WORDS[index] + (at ? " with inlay" : " with trim"), quantity: 3 + index, unit: "nos", keyword: "" })),
  ];
});
// The price typed first stays at new words and in a new section; at a new unit its row asks again (#430 row 8).
export const PRICE_TYPED_FIRST = "30";
export const priceAfterEdit = (output) => Object.fromEntries(editedLines.filter((line) => line.hand && ["words", "countedWords", "section", "unit"].includes(line.edit))
  .map(({ id, edit }) => [id, edit === "unit" ? null : Number(PRICE_TYPED_FIRST)]).filter(([id, price]) => output[id]?.[2] !== price)
  .map(([id, price]) => [id, { expected: price, row: output[id] }]));
export const editedRows = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [...new Set(editedLines.map((line) => line.section))].map((title) => ({ id: slug(title), title,
    lines: editedLines.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => (
      { id, tag: "Include", text, quantity, unit, confidence_pct: keyword ? 95 : 90, pricing_keyword: keyword })) })),
  line_items: editedLines.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} };

export class OutputStaff {
  constructor(run) {
    this.run = run;
    // What the page said after each Duplicate.
    this.copyNotices = [];
  }

  idle = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
  toDashboard = async (page) => {
    await this.idle(page);
    await page.locator("#backToDashboardButton").click();
    await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  };
  // What staff see of a quote: the step it opens at, its customer and company, its Quote Basis decisions and its Output.
  quoteOnScreen = (page) => page.evaluate(() => {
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
  duplicate = async (page, sourceId) => {
    await this.toDashboard(page);
    const copy = await duplicateQuote(page, sourceId);
    assert(!copy.error && copy.view === "quote", "Duplicate failed, or the copy did not open", copy);
    this.copyNotices.push(copy.said);
    return copy.id;
  };
  // Every line still waiting for a decision gets its tick (Include, or Custom for a line with no catalogue match), one
  // after another without waiting for each to be saved, as staff tick. The ticks are saved together.
  decideAll = async (page) => {
    const ticks = "#basisReviewSurface .basis-line-tag-button:is([data-basis-tag='Include'], [data-basis-tag='Custom'])";
    for (let round = 0; round < 60 && (await page.evaluate(() => unresolvedConfirmLines().length)) > 0; round += 1) {
      const index = await page.evaluate((selector) => [...document.querySelectorAll(selector)].findIndex((button) => {
        const line = state.quoteBasisSections.find((section) => section.id === button.dataset.basisSection)?.lines?.[Number(button.dataset.basisLineIndex)];
        return line && (normalizeBasisTag(line.tag) === "Confirm" || isPendingAiProposalLine(line));
      }), ticks);
      assert(index >= 0, "a line waiting for a decision has no tick");
      await page.locator(ticks).nth(index).click();
      await page.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
    }
    await this.idle(page);
  };
  toOutput = async (page) => {
    await this.decideAll(page);
    await this.run.confirm(page);
    await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 }).catch(async (error) => {
      throw new Error("Confirm did not open Output: " + JSON.stringify(await page.evaluate(() => ({ popup: stepMessagePopup.text, busy: appIsBusy(), step: state.activeSidePanel }))), { cause: error });
    });
    await this.idle(page);
  };
  outputIndex = (page, lineId) => page.evaluate((id) => state.outputRows.findIndex((row) => row.source_basis_line_id === id), lineId);
  // Staff type in an Output cell; leaving the cell keeps what they typed. saved false goes on before the quote is saved, as
  // staff do, so a run of edits is one save.
  typeInOutput = async (page, lineId, field, value, { saved = true } = {}) => {
    const index = await this.outputIndex(page, lineId);
    assert(index >= 0, "Output has no row for " + lineId);
    await page.locator(`#pricingMatchesBody tr[data-output-row="${index}"] [data-output-edit-field="${field}"]`).first().click();
    const editor = page.locator("#pricingMatchesBody [data-output-editor-field]").first();
    await editor.waitFor({ state: "visible", timeout: 15000 });
    await editor.fill(value);
    await editor.press(field === "description" ? "Tab" : "Enter");
    await page.waitForFunction(() => !document.querySelector("#pricingMatchesBody [data-output-editor-field]"), null, { timeout: 15000 });
    if (saved) await this.idle(page);
  };
  // Each row still without a price gets one typed in, as Output asks, one after another: they are saved together.
  priceOpenRows = async (page) => {
    for (let round = 0; round < 20; round += 1) {
      const open = await page.evaluate(() => state.outputRows.find((row) => row.price_mode !== "Included" && !outputPricingIsDeferred(row)
        && effectiveOutputUnitPrice(row) === null)?.source_basis_line_id || "");
      if (!open) return this.idle(page);
      await this.typeInOutput(page, open, "unit_price_override", "10", { saved: false });
    }
    assert(false, "Output still asks for prices");
  };
  downloadExcel = async (page, name) => {
    const download = page.waitForEvent("download", { timeout: 90000 });
    await page.locator("#sideDownloadButton").click();
    try { await (await download).saveAs(path.join(this.run.runRoot, name)); }
    catch (error) {
      await page.screenshot({ path: path.join(this.run.runRoot, name + ".png") });
      console.error("Excel was not downloaded:", JSON.stringify(await page.evaluate(() => ({ editor: Boolean(document.querySelector("[data-output-editor-field]")), popup: stepMessagePopup.text, errors: state.outputErrors, busy: appIsBusy(),
        box: document.querySelector("#excelGeneratingModal")?.innerText.trim(), file: state.downloadFile?.name || "", stage: state.workflowStage, button: document.querySelector("#sideDownloadButton").title }))));
      throw error;
    }
    await this.idle(page);
  };
}
