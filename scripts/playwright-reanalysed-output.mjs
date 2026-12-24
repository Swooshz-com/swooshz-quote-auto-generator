// A re-analysed quote opened again shows the Output of before the new analysis until its new Confirm (#209 rows 27 and
// 32). Whatever staff do there, those rows never become the quote's lines again: what they typed goes on the line it was
// typed for, and what was typed for another item is named in the message. Synthetic data, no paid AI.
// Run one part: node scripts/playwright-reanalysed-output.mjs typed|decided. "decided" also copies the quote, before it is decided.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { QuoteFlow, cannedDraft, same } from "./lib/quote-flow-steps.mjs";
import { SavedChanges } from "./lib/saved-changes.mjs";
import fs from "node:fs/promises";

const part = process.argv[2] === "decided" ? "decided" : "typed";
const run = new SyntheticQuoteRun("reanalysed-output-" + part);
const staff = new OutputStaff(run);
const changes = new SavedChanges(run);
const LATER = "Price to be discussed";
// first: the price typed in the first Output. now: what the second analysis says instead (null: the line is gone).
// then: what staff do in the older Output, then reopen and Confirm. want: [words, quantity, price] in the new Output, null
// for no row. named: what the message says was replaced. late: decided on Quote Basis only after the older Output.
const custom = (id, text, quantity, unit, rest) => ({ id, section: "Bespoke Works", text, quantity, unit, ...rest });
const catalogue = (id, text, quantity, unit, keyword, rest) => ({ id, section: "Synthetic Rentals", text, quantity, unit, keyword: "synthetic-rentals-" + keyword, ...rest });
const LINES = part === "typed" ? [
    catalogue("cabinet", "nos. synthetic storage cabinet", 3, "nos", "synthetic-storage-cabinet", { now: { quantity: 5 }, want: ["nos. synthetic storage cabinet", 5, 21.6] }),
    catalogue("chair", "nos. synthetic cafe chair", 4, "nos", "synthetic-cafe-chair", { then: [["quantity", "9"]], want: ["nos. synthetic cafe chair", 9, 6] }),
    catalogue("table", "nos. synthetic round table", 2, "nos", "synthetic-round-table", { first: "12", now: { quantity: 4 }, reference: true, want: ["nos. synthetic round table", 4, 15] }),
    custom("counter", "Reception counter with timber top", 2, "nos", { first: "450", now: { quantity: 3 }, then: [["unit_price_override", "500"]], want: ["Reception counter with timber top", 3, 500] }),
    custom("rail", "Brass handrail", 3, "nos", { first: "70", then: [["quantity", "5"]], want: ["Brass handrail", 5, 70] }),
    custom("plinth", "Mirrored plinth", 2, "nos", { first: "30", then: [["unit_price_override", "Included"]], want: ["Mirrored plinth", 2, "Included"] }),
    custom("panel", "Cork message wall", 1, "nos", { first: "40", then: [["description", "Cork wall, framed in oak"], ["unit_price_override", "60"]], want: ["Cork wall, framed in oak", 1, 60] }),
    custom("shelf", "Bamboo archway", 1, "nos", { first: "20", remove: true, want: null }),
    // The same id, another item: neither a price nor a size nor a deletion of the older one is the new one's.
    custom("stand", "Brochure stand", 1, "nos", { first: "80", now: { text: "Lockable glass showcase" }, then: [["unit_price_override", "95"]], want: ["Lockable glass showcase", 1, LATER], named: "Unit price" }),
    custom("bench", "Curved lounge edging", 2, "nos", { first: "25", now: { text: "Folding stool" }, then: [["quantity", "7"]], want: ["Folding stool", 2, LATER], named: "Quantity" }),
    custom("sign", "Carved timber sign", 1, "nos", { first: "35", now: { text: "Neon slogan" }, remove: true, want: ["Neon slogan", 1, LATER], named: "Deleted row" }),
    custom("banner", "Velvet backdrop drape", 6, "sqm", { first: "10", now: null, then: [["quantity", "8"]], want: null }),
  ] : [
    catalogue("cabinet", "nos. synthetic storage cabinet", 3, "nos", "synthetic-storage-cabinet", { now: { quantity: 5 }, want: ["nos. synthetic storage cabinet", 5, 21.6] }),
    custom("counter", "Reception counter with timber top", 2, "nos", { first: "450", now: { quantity: 3 }, want: ["Reception counter with timber top", 3, 450] }),
    custom("stand", "Brochure stand", 1, "nos", { first: "80", now: { text: "Lockable glass showcase" }, want: ["Lockable glass showcase", 1, LATER] }),
    custom("mural", "Hand painted mural", 2, "nos", { want: ["Hand painted mural", 2, LATER] }),
    custom("arch", "Scented hedge arch", 1, "nos", { now: { text: "Woven rope ceiling" }, late: true, want: ["Woven rope ceiling", 1, LATER] }),
    custom("banner", "Velvet backdrop drape", 6, "sqm", { first: "10", now: null, want: null }),
  ];
const second = LINES.filter((line) => line.now !== null).map((line) => ({ ...line, ...line.now }));
const NEW_LINES = Object.fromEntries(second.map(({ id, text, quantity }) => [id, [text, quantity]]));
const wantedRows = (changed = {}) => Object.fromEntries(LINES.map(({ id, want }) => [id, id in changed ? changed[id] : want]));

const own = (rows) => rows.filter((row) => LINES.some((line) => line.id === row.source_basis_line_id));
const savedLines = async (id) => Object.fromEntries(own((await run.record(id)).draft_state.lineItems)
  .map((row) => [row.source_basis_line_id, [row.description, Number(row.quantity)]]));
const pageLines = async (page) => Object.fromEntries(own(await page.evaluate(() => state.lineItems))
  .map((row) => [row.source_basis_line_id, [row.description, Number(row.quantity)]]));
const sorted = (map) => Object.entries(map).filter(([, value]) => value).sort(([a], [b]) => a.localeCompare(b));
const checkLines = async (page, id, stage) => {
  same(sorted(await pageLines(page)), sorted(NEW_LINES), stage + ": the older Output became the quote's lines on the page");
  same(sorted(await savedLines(id)), sorted(NEW_LINES), stage + ": the older Output was saved as the quote's lines");
};
const checkOutput = async (page, stage, wanted) => {
  const { output } = await staff.quoteOnScreen(page);
  const rows = Object.fromEntries(LINES.map(({ id }) => [id, output[id]]).filter(([, row]) => row)
    .map(([id, [mode, , price, quantity, words, , , , later]]) => [id, [words, quantity, later ? LATER : mode === "Included" ? mode : price]]));
  same(sorted(rows), sorted(wanted), stage + ": Output does not hold the quote's new lines");
};
// The made file, as the customer reads it.
const checkExcel = async (page, stage, wanted) => {
  const flow = new QuoteFlow(run, page);
  const { rows } = await flow.readFile("xlsx", await flow.excel());
  const texts = new Set(LINES.flatMap(({ text, now, want }) => [text, now?.text, want?.[0]]).filter(Boolean));
  const read = rows.map((row) => [row.description.join(" "), Number(row.quantity), row.amount]).filter(([words]) => texts.has(words));
  const amounts = Object.values(wanted).filter(Boolean).map(([words, quantity, price]) => [words, quantity, typeof price === "number" ? quantity * price : price]);
  const byWords = (list) => [...list].sort(([a], [b]) => a.localeCompare(b));
  same(byWords(read), byWords(amounts), stage + ": the Excel file does not hold the quote's new lines");
};
const deleteRow = async (page, id) => {
  await page.locator(`[data-output-delete-row="${await staff.outputIndex(page, id)}"]`).click();
  await page.locator("#confirmOutputDeleteButton").click();
  await staff.idle(page);
};
const referencePrice = async (page, id) => {
  const index = await staff.outputIndex(page, id);
  await page.locator(`#pricingMatchesBody tr[data-output-row="${index}"] [data-output-edit-field="unit_price_override"]`).first().click();
  await page.locator(`#pricingMatchesBody tr[data-output-row="${index}"]`).getByRole("button", { name: /reference price/i }).click();
  await page.waitForFunction((row) => !appIsBusy() && state.outputRows[row].pricing_authority?.variant === "catalog", index, { timeout: 30000 });
  await staff.idle(page);
};
let addresses = 0;
const openOlderOutput = async (id) => {
  const page = await run.signedInPage({ address: `198.51.100.${++addresses}` });
  await run.openDashboardQuote(page, id);
  await run.openPanel(page, "output");
  return page;
};

// A finished quote, analysed again and left at Quote Basis with every line decided but the late ones.
async function reanalysedQuote() {
  const page = await run.signedInPage();
  await run.buildToBasis(page);
  await staff.toOutput(page);
  for (const { id, first: price } of LINES) if (price) await staff.typeInOutput(page, id, "unit_price_override", price, { saved: false });
  await staff.idle(page);
  const flow = new QuoteFlow(run, page);
  await flow.analyseAgain(cannedDraft(second));
  // One tick after another, as staff make them: the page saves them together.
  for (const { id, late } of second) if (!late) await (await run.basisControl(page, id, '.basis-line-tag-button:is([data-basis-tag="Include"], [data-basis-tag="Custom"])')).click();
  await staff.idle(page);
  const id = await flow.quoteId();
  await staff.toDashboard(page);
  await page.context().close();
  same(sorted(await savedLines(id)), sorted(NEW_LINES), "the re-analysed quote was not saved with its new lines");
  return id;
}

// Duplicate, and Save as a new quote, of a quote whose older Output was typed in.
async function copied(id) {
  const saved = await fs.readFile(run.recordPath(id), "utf8");
  const priced = { counter: ["Reception counter with timber top", 3, 500] };
  const checkCopy = async (on, copyId, stage) => {
    await checkLines(on, copyId, stage);
    await run.openPanel(on, "basis");
    await staff.toOutput(on);
    await checkOutput(on, stage, wantedRows(priced));
    await checkExcel(on, stage, wantedRows(priced));
    await on.context().close();
  };
  let page = await openOlderOutput(id);
  await staff.typeInOutput(page, "counter", "unit_price_override", "500");
  const copyId = await staff.duplicate(page, id);
  await run.openDashboardQuote(page, copyId);
  await checkCopy(page, copyId, "Duplicate");
  assert(staff.copyNotices.at(-1) === "", "the copy of a quote waiting for Confirm was said to have an Output", staff.copyNotices.at(-1));

  await fs.writeFile(run.recordPath(id), saved);
  page = await openOlderOutput(id);
  const other = await openOlderOutput(id);
  await staff.typeInOutput(other, "cabinet", "quantity", "6");
  await other.context().close();
  await staff.typeInOutput(page, "counter", "unit_price_override", "500", { saved: false });
  await page.locator("#saveAsNewQuoteButton").click({ timeout: 60000 });
  await page.waitForFunction((source) => document.querySelector("#excelGeneratingTitle")?.innerText.trim() === "Saved as a new quote"
    && state.quoteSessionId && state.quoteSessionId !== source && !appIsBusy(), id, { timeout: 90000 });
  await page.locator("#excelGeneratingCloseButton").click();
  await staff.idle(page);
  await checkCopy(page, await page.evaluate(() => state.quoteSessionId), "Save as a new quote");
  await fs.writeFile(run.recordPath(id), saved);
}

const parts = {
  // Every kind of change in the older Output, one after another, as staff may make them before they see it is the older one.
  async typed(id) {
    let page = await openOlderOutput(id);
    for (const line of LINES) {
      for (const [field, value] of line.then || []) await staff.typeInOutput(page, line.id, field, value, { saved: false });
    }
    await staff.idle(page);
    for (const line of LINES) if (line.remove) await deleteRow(page, line.id);
    await checkLines(page, id, "typed in the older Output");
    for (const line of LINES) if (line.reference) await referencePrice(page, line.id);
    await checkLines(page, id, "a reference price taken in the older Output");
    page = await changes.inNewTab(page, id, "output");
    await checkLines(page, id, "opened again");
    await run.openPanel(page, "basis");
    await staff.toOutput(page);
    await checkOutput(page, "after Confirm", wantedRows());
    const said = await page.evaluate(() => document.querySelector("#pricingReviewMessages").innerText.replace(/\s+/g, " ").trim());
    const named = LINES.filter((line) => line.named);
    assert(named.every((line) => said.includes(`"${line.want[0]}" (${line.named})`)) && (said.match(/" \(/g) || []).length === named.length,
      "Output does not name exactly what was replaced", said);
    await checkExcel(page, "after Confirm", wantedRows());
  },

  async decided(id) {
    await copied(id);
    // Download Excel sends staff to Quote Basis. The price-later lines are decided there again, one of them twice.
    let page = await openOlderOutput(id);
    await page.locator("#sideDownloadButton").click();
    await page.waitForFunction(() => !appIsBusy() && state.activeSidePanel === "basis", null, { timeout: 30000 });
    await staff.idle(page);
    await checkLines(page, id, "Download Excel pressed in the older Output");
    const flow = new QuoteFlow(run, page);
    for (const [line, decision] of [["arch", "Include"], ["mural", "Exclude"], ["mural", "Include"]]) await flow.decideLine(line, decision);
    await checkLines(page, id, "price-later lines decided again");
    await staff.toOutput(page);
    await checkOutput(page, "price-later lines decided again", wantedRows());
    await checkExcel(page, "price-later lines decided again", wantedRows());

    // Reset Draft on Quote Basis: the finished Output, reworded since, is then the older one.
    await staff.typeInOutput(page, "counter", "description", "Counter, oiled oak");
    await staff.typeInOutput(page, "counter", "unit_price_override", "450");
    await run.openPanel(page, "basis");
    await page.locator("#resetQuoteBasisButton").click();
    await page.locator("#confirmResetDraftButton").click();
    await staff.idle(page);
    await staff.toDashboard(page);
    await page.context().close();
    page = await openOlderOutput(id);
    await staff.typeInOutput(page, "cabinet", "quantity", "8");
    await checkLines(page, id, "typed after Reset Draft");
    await run.openPanel(page, "basis");
    await staff.toOutput(page);
    await checkOutput(page, "typed after Reset Draft", wantedRows({ cabinet: ["nos. synthetic storage cabinet", 8, 21.6], counter: ["Counter, oiled oak", 3, 450] }));
  },
};

try {
  await run.start(cannedDraft(LINES));
  await parts[part](await reanalysedQuote());
  run.finish({ part });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
