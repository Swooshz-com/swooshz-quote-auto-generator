// No line leaves a copy of a quote, or asks for a price the next Confirm gives it, without a word (#445).
// waiting: lines X'd, confirmed out and ticked back in, not confirmed yet, are in a copy made then, in its Output and its
//   Excel; a line ticked in on a copy made while it was X'd is priced at its first Confirm; a Confirm on each copy gives
//   the Output its source's own Confirm gives.
// basis: a copy made at Quote Basis shows each line in the group its source does, until a decision or a Confirm changes it,
//   whatever the ids the AI gave its lines.
// deleted: so does a copy of a quote whose row was deleted in Output, at Output, at Quote Basis and after its Confirm.
// reset: after Reset Draft on Output, the next Confirm gives each row its catalogue price again.
// included: an Included row saved without its price record stops the Excel of a quote made without Load; Output names the
//   row and says what to choose, and choosing it makes the Excel.
// many: a copy of a quote with more catalogue lines than one request may price shows them all in their source's group and
//   has them all priced.
// With Load and without. Synthetic data, mocked AI reply, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Parts, each on a server of its own: the app takes at most 30 quote saves a minute from one person.
const PARTS = ["waitingLoaded", "waitingUnloaded", "basisLoaded", "basisUnloaded", "deletedLoaded", "deletedUnloaded", "resetLoaded", "resetUnloaded", "includedUnloaded", "manyLoaded", "manyUnloaded"];
const part = process.argv[2];
assert(PARTS.includes(part), "name a part: " + PARTS.join(", "), part);
const loadCompany = part.endsWith("Loaded");
const run = new SyntheticQuoteRun("copied-lines-" + part);
const staff = new OutputStaff(run);
const { downloadExcel, duplicate, idle, quoteOnScreen, toOutput, typeInOutput } = staff;
const result = {};

const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
const withKeyword = (line) => ({ ...line, keyword: line.custom ? "" : slug(line.section) + "-" + slug(line.text.replace(/^(?:sqm|nos\.|lot) /, "")) });
const LINES = [
  { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm" },
  { id: "chair", section: "Synthetic Rentals", text: "nos. synthetic cafe chair", quantity: 4, unit: "nos" },
  { id: "table", section: "Synthetic Rentals", text: "nos. synthetic round table", quantity: 2, unit: "nos" },
  { id: "cabinet", section: "Synthetic Rentals", text: "nos. synthetic storage cabinet", quantity: 3, unit: "nos" },
  { id: "plant", section: "Synthetic Rentals", text: "lot synthetic plant set", quantity: "", unit: "lot" },
  { id: "spotlight", section: "Synthetic Lighting And AV", text: "nos. synthetic spotlight 6 inch", quantity: 8, unit: "nos" },
  { id: "mural", section: "Bespoke Works", text: "Hand painted mural", quantity: 2, unit: "nos", custom: true },
  { id: "arch", section: "Bespoke Works", text: "Scented hedge arch", quantity: 3, unit: "nos", custom: true },
].map(withKeyword);
// The AI names its lines, and nothing limits the names: one reads like a secret, two are alike in their first 80 characters.
const LONG_NAME = "booth-front-graphics-panel-for-the-reception-counter-facing-the-main-entrance-aisle-of-the-hall";
const NAMED_LINES = [
  { id: "reception-secretary-desk", section: "Synthetic Graphics", text: "nos. synthetic counter decal", quantity: 6, unit: "nos" },
  { id: LONG_NAME + "-left", section: "Synthetic Graphics", text: "sqm synthetic hanging banner", quantity: 6, unit: "sqm" },
  { id: LONG_NAME + "-right", section: "Synthetic Lighting And AV", text: "nos. synthetic socket point", quantity: 5, unit: "nos" },
].map(withKeyword);
const PRICED_LINES = LINES.filter((line) => line.quantity);
const scenario = (lines) => ({ raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [...new Set(lines.map((line) => line.section))].map((title) => ({ id: slug(title), title,
    lines: lines.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => (
      { id, tag: "Include", text, quantity, unit, confidence_pct: 95, pricing_keyword: keyword })) })),
  line_items: lines.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} });

const tagAll = async (page, ids, tag) => {
  await run.openPanel(page, "basis");
  for (const id of ids) await run.tag(page, id, tag || (LINES.find((line) => line.id === id).custom ? "Custom" : "Include"));
  await idle(page);
};
const confirmAgain = async (page) => {
  await run.openPanel(page, "basis");
  await toOutput(page);
  return page.evaluate(() => ({
    rows: Object.fromEntries(state.outputRows.map((row) => [row.source_basis_line_id, [row.description, Number(row.quantity), row.unit,
      row.section, row.price_mode, row.pricing_authority?.variant || "", effectiveOutputUnitPrice(row)]])),
    asks: state.outputErrors,
  }));
};
// The Quote Basis group each line is shown under, as staff read it.
const groups = (page) => page.evaluate(() => Object.fromEntries(basisGroupsAsShown(state.quoteBasisSections)
  .flatMap(({ group, sections }) => sections.flatMap((section) => section.reviewLineEntries.map(({ line }) => [line.id, group]))).sort()));
const same = (actual, expected, message) => assert(JSON.stringify(actual) === JSON.stringify(expected), message, { expected, actual });
// A fresh browser on its own address, so its saves count apart from the others' (30 a minute from one client).
let browsers = 0;
const onQuote = async (sessionId) => {
  const page = await run.signedInPage({ address: `198.51.100.${++browsers}` });
  await run.openDashboardQuote(page, sessionId);
  return page;
};
const workbookText = async (page, name) => {
  await downloadExcel(page, name);
  const read = spawnSync(process.env.PYTHON || (process.platform === "win32" ? "python" : "python3"),
    [fileURLToPath(new URL("read_quote_files.py", import.meta.url)), "xlsx", path.join(run.runRoot, name)], { encoding: "utf8" });
  assert(read.status === 0, "the Excel cannot be read", read.stderr);
  return JSON.parse(read.stdout).rows.map((row) => [(row.description || []).join(" "), String(row.quantity), row.amount]);
};
const build = async (lines, options) => {
  await run.start(scenario(lines), options);
  const page = await run.signedInPage();
  await run.buildToBasis(page, { loadCompany });
  return { page, sourceId: await page.evaluate(() => state.quoteSessionId) };
};

async function waiting() {
  const { page, sourceId } = await build(PRICED_LINES);
  await toOutput(page);
  await typeInOutput(page, "table", "quantity", "5");
  await typeInOutput(page, "mural", "unit_price_override", "500");
  await typeInOutput(page, "arch", "unit_price_override", "80");
  // X'd, ticked back in and given a new size before any Confirm: Output still holds the row at its old size.
  await run.openPanel(page, "basis");
  await run.tag(page, "spotlight", "Exclude");
  await idle(page);
  await run.tag(page, "spotlight", "Include");
  await (await run.basisControl(page, "spotlight", "[data-basis-quantity-edit]")).click();
  const size = page.locator("#basisReviewSurface .basis-quantity-input").first();
  await size.fill("11");
  await size.press("Enter");
  const madeBefore = await duplicate(page, sourceId);
  await run.openDashboardQuote(page, sourceId);
  const resized = await confirmAgain(page);
  assert(resized.rows.spotlight[1] === 11 && resized.rows.spotlight[6] === 14.3, "the source's Confirm does not price the line at its new size", resized.rows.spotlight);
  const before = await onQuote(madeBefore);
  same(await confirmAgain(before), resized, "Confirm on a copy made before any Confirm of the tick does not give what it gives on its source");
  await before.context().close();
  const out = ["chair", "table", "cabinet", "mural"];
  await tagAll(page, out, "Exclude");
  const without = await confirmAgain(page);
  assert(out.every((id) => !without.rows[id]), "a line X'd and confirmed is still in Output", Object.keys(without.rows));
  const madeWhileOut = await duplicate(page, sourceId);
  await run.openDashboardQuote(page, sourceId);
  await tagAll(page, out);
  const madeWhileWaiting = await duplicate(page, sourceId);
  await run.openDashboardQuote(page, sourceId);
  const own = await confirmAgain(page);
  assert(out.every((id) => own.rows[id]) && !own.asks.length, "the source's own Confirm does not bring every line back", own);
  // Each copy's Confirm gives what its source's gave, and its Excel holds every row.
  const copy = await onQuote(madeWhileWaiting);
  same(await confirmAgain(copy), own, "Confirm on a copy made while lines waited does not give what it gives on its source");
  const excel = await workbookText(copy, "waiting.xlsx");
  const missing = PRICED_LINES.filter((line) => !excel.some(([words]) => words.includes(line.text.replace(/^(?:sqm|nos\.) /, "")))).map((line) => line.id);
  assert(!missing.length, "the copy's Excel misses lines ticked back in", { missing, excel });
  const earlier = await onQuote(madeWhileOut);
  same((await confirmAgain(earlier)).rows, without.rows, "Confirm on a copy made while the lines were X'd changed its Output");
  await tagAll(earlier, out);
  same(await confirmAgain(earlier), own, "lines ticked in on a copy made while they were X'd do not come back as on its source");
  result.waiting = { out, rows: Object.keys(own.rows).length, excelRows: excel.length };
}

async function basis() {
  const { page, sourceId } = await build([...LINES, ...NAMED_LINES]);
  await run.tag(page, "spotlight", "Exclude");
  await run.tag(page, "chair", "Include");
  await idle(page);
  const shown = await groups(page);
  assert(shown.chair === "Matched" && shown.table === "Matched" && shown.spotlight === "Matched" && shown.plant === "Review" && shown.mural === "Unmatched"
    && NAMED_LINES.every(({ id }) => shown[id] === "Matched"),
    "the quote does not show its lines under Matched, Review and Unmatched", shown);
  const copyId = await duplicate(page, sourceId);
  const copy = await onQuote(copyId);
  same(await groups(copy), shown, "a copy not confirmed yet shows its lines in other groups than its source");
  await idle(copy);
  const again = await onQuote(await duplicate(copy, copyId));
  same(await groups(again), shown, "a copy of the copy shows its lines in other groups than the first");
  await tagAll(again, ["plant"], "Exclude");
  same(await groups(again), shown, "an X moved a line to another group");
  const { rows, asks } = await confirmAgain(again);
  assert(rows.chair[5] === "catalog" && rows.table[6] === 15 && !rows.plant && !rows.spotlight && asks.every((text) => !/different/.test(text)), "the copy is not priced by its Confirm", { rows, asks });
  await run.openPanel(again, "basis");
  same(await groups(again), shown, "Confirm moved lines to other groups than their source's");
  result.basis = shown;
}

async function deleted() {
  const { page, sourceId } = await build(PRICED_LINES);
  await toOutput(page);
  await page.locator(`[data-output-delete-row="${await staff.outputIndex(page, "chair")}"]`).click();
  await page.locator("#confirmOutputDeleteButton").click();
  await idle(page);
  const basisGroups = async (on) => {
    await run.openPanel(on, "basis");
    return groups(on);
  };
  const finished = await basisGroups(page);
  assert(finished.chair === "Matched", "the line of a row deleted in Output is not under Matched", finished);
  const copyOfFinished = await onQuote(await duplicate(page, sourceId));
  same(await basisGroups(copyOfFinished), finished, "a copy of a finished quote shows the line of a deleted row in another group than its source");
  await copyOfFinished.context().close();
  await run.openDashboardQuote(page, sourceId);
  await tagAll(page, ["table"], "Exclude");
  const shown = await groups(page);
  const copyId = await duplicate(page, sourceId);
  const copy = await onQuote(copyId);
  same(await basisGroups(copy), shown, "a copy shows the line of a deleted row in another group than its source");
  await run.openDashboardQuote(page, sourceId);
  const own = await confirmAgain(page);
  assert(!own.rows.chair && !own.rows.table, "a row deleted in Output or a line X'd is back in Output", Object.keys(own.rows));
  same(await confirmAgain(copy), own, "Confirm on the copy does not give what it gives on its source");
  same(await basisGroups(copy), await basisGroups(page), "Confirm moved the line of a deleted row to another group than its source's");
  result.deleted = shown;
}

async function reset() {
  const { page, sourceId } = await build(PRICED_LINES);
  await toOutput(page);
  const first = await confirmAgain(page);
  for (const [id, unit] of [["chair", "sets"], ["table", "sqm"]]) await typeInOutput(page, id, "unit", unit);
  await confirmAgain(page);
  await page.locator("#resetOutputButton").click();
  await page.locator("#confirmResetDraftButton").click();
  await idle(page);
  same(await confirmAgain(page), first, "Confirm after Reset Draft on Output does not give the rows their prices back");
  result.reset = { source: sourceId, rows: Object.keys(first.rows).length };
}

async function included() {
  const { page } = await build(PRICED_LINES);
  await toOutput(page);
  for (const id of ["mural", "arch"]) await typeInOutput(page, id, "unit_price_override", "100");
  await typeInOutput(page, "chair", "unit_price_override", "Included");
  // As the release before rows kept a price record saved it: still Included, with nothing to say so.
  await page.evaluate(() => {
    for (const list of ["outputRows", "originalOutputRows", "lineItems"]) {
      state[list] = state[list].map((row) => (row.source_basis_line_id === "chair" && row.price_mode === "Included"
        ? { ...row, pricing_authority: buildPricingAuthority("historical", row) } : row));
    }
    queueQuoteSessionDraftStateSave({ quoteGenerated: true });
  });
  await idle(page);
  const says = () => page.evaluate(() => [...document.querySelectorAll("#pricingReviewMessages .message")]
    .filter((message) => message.offsetParent).map((message) => message.textContent.trim()));
  await page.locator("#sideDownloadButton").click();
  await page.waitForFunction(() => !appIsBusy() && elements.resultStatus.textContent === "Needs pricing review", null, { timeout: 90000 });
  await idle(page);
  const row = await staff.outputIndex(page, "chair");
  same(await says(), [`Row ${row + 1}: Unit price is required. Choose Included again or enter a price.`], "the Excel stopped at an Included row and Output does not say which, or what to choose");
  await typeInOutput(page, "chair", "unit_price_override", "Included");
  same(await says(), [], "the message stays after Included is chosen again");
  const excel = await workbookText(page, "included.xlsx");
  same(excel.filter(([words]) => words.includes("cafe chair")).map(([, , amount]) => amount), ["Included"], "the Excel does not hold the row as Included");
  result.included = { row: row + 1, excelRows: excel.length };
}

const MANY = Array.from({ length: 130 }, (_, index) => ({ id: "many-" + index, section: "Synthetic Fittings", text: `nos. synthetic fitting ${index}`, quantity: 2, unit: "nos",
  keyword: "synthetic-fittings-synthetic-fitting-" + index }));
async function many() {
  const { page, sourceId } = await build(MANY, { catalogueItems: MANY.map(({ keyword, section, text }, index) => (
    { id: keyword, section, description: text, unit_hint: "nos", default_quantity: 1, sale_unit_price: 10 + index, internal_cost: 10 + index,
      gst_multiplier: 1, markup_multiplier: 1, remarks: [], aliases: [], extra_values: [], match_terms: [], object_families: [],
      category_order: 90, item_order: index + 1, default_quote_amount: 10 + index })) });
  await page.locator('#basisReviewSurface [data-basis-section="synthetic-fittings"][data-basis-section-action="Include"]').first().click();
  await idle(page);
  const shown = await groups(page);
  assert(MANY.every(({ id }) => shown[id] === "Matched"), "the quote does not show its catalogue lines under Matched", shown);
  const unconfirmedId = await duplicate(page, sourceId);
  await run.openDashboardQuote(page, sourceId);
  await toOutput(page);
  const own = (await quoteOnScreen(page)).output;
  const priced = (output) => MANY.filter((line, index) => output[line.id]?.[1] === "catalog" && output[line.id][2] === 10 + index).length;
  assert(priced(own) === MANY.length, "the quote itself is not priced", priced(own));
  const copyId = await duplicate(page, sourceId);
  const copy = await onQuote(copyId);
  const opened = await quoteOnScreen(copy);
  assert(priced(opened.output) === MANY.length && opened.step === "output", "a copy asks for prices the catalogue has", { priced: priced(opened.output), of: MANY.length, step: opened.step });
  assert(!/not ready/.test(staff.copyNotices.at(-1)), "the copy is said not to be ready", staff.copyNotices.at(-1));
  const unconfirmed = await onQuote(unconfirmedId);
  const moved = Object.entries(await groups(unconfirmed)).filter(([id, group]) => group !== shown[id]);
  assert(!moved.length, "a copy shows lines in other groups than its source", moved);
  await toOutput(unconfirmed);
  const confirmed = (await quoteOnScreen(unconfirmed)).output;
  assert(priced(confirmed) === MANY.length, "the first Confirm on a copy asks for prices the catalogue has", priced(confirmed));
  result.many = { lines: MANY.length, priced: priced(opened.output) };
}

try {
  await ({ waiting, basis, deleted, reset, included, many })[part.replace(/(?:Unl|L)oaded$/, "")]();
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
