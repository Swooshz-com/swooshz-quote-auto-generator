// No line leaves a copy of a quote, or asks for a price the next Confirm gives it, without a word (#445).
// waiting: lines X'd, confirmed out and ticked back in, not confirmed yet, are in a copy made then, in its Output and its
//   Excel; a line ticked in on a copy made while it was X'd is priced at its first Confirm; a Confirm on each copy gives
//   the Output its source's own Confirm gives.
// basis: a copy made at Quote Basis shows each line in the group its source does, until a decision or a Confirm changes it,
//   whatever the ids the AI gave its lines.
// deleted: so does a copy of a quote whose row was deleted in Output, at Output, at Quote Basis and after its Confirm, also
//   of a row staff had typed a price or another unit in, deleted after the copy was made.
// emptied: with every row deleted in Output, Confirm says that nothing is left; a line ticked back in or given another size
//   brings back its own row only, through to the Excel. After an Excel that failed, the next Confirm saves the quote.
// deletedAgain: a deletion counts from when it is made: on a reopened quote whose Quote Basis changed, also when no row is
//   left there, and for a row Reset Draft on Output put back after its line was X'd and ticked, with a refresh or a copy in
//   between. Only a line changed since comes back, by name.
// lost: after an answer that never came, or one that does not say the quote was saved, each later step gives the reason
//   the first dialog gave, also after a refresh; nothing is saved until the quote is reopened. Only a real change
//   elsewhere is called one.
// reset: after Reset Draft on Output, the next Confirm gives each row its catalogue price again.
// included: Included rows saved without their price record stop the Excel of a quote made without Load; Output names each
//   row and says what to choose until that row is put right, and then the Excel is made.
// again: a line X'd and confirmed out, turned into another item by Re, or whose row was deleted in Output, and put back by
//   Reset Draft on Quote Basis is priced by one Confirm and stays in its group, on a quote and on its copy.
// dropped: so is a line whose row was deleted in Output before the line was X'd, on a copy and on the quote itself, also
//   when the tab is closed once the X is saved.
// resized: so is such a line whose size or details staff changed while it is the same catalogue item, and it stays in its group
//   on a quote, on its copy and once that copy is confirmed; so is a line staff
//   picked a possible match for, and a line turned into another item or unit asks for its price.
// putBack: Reset Draft on Output gives a row whose price had ended its price again, for good: a new browser and the Excel
//   have it. Without an answer the row asks for its price. Nothing is asked when no row lost its price. A copy not
//   confirmed yet has every catalogue price again too, through to its Excel.
// many: a copy of a quote with more catalogue lines than one request may price shows them all in their source's group and
//   has them all priced.
// With Load and without. Synthetic data, mocked AI reply, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { spawnSync } from "node:child_process";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Parts, each on a server of its own: the app takes at most 30 quote saves a minute from one person.
const PARTS = ["waitingLoaded", "waitingUnloaded", "basisLoaded", "basisUnloaded", "deletedLoaded", "deletedUnloaded", "resetLoaded", "resetUnloaded", "includedUnloaded",
  "againLoaded", "againUnloaded", "droppedLoaded", "droppedUnloaded", "resizedLoaded", "resizedUnloaded", "putBackLoaded", "putBackUnloaded", "manyLoaded", "manyUnloaded", "emptiedLoaded", "emptiedUnloaded",
  "deletedAgainLoaded", "deletedAgainUnloaded", "lostLoaded", "lostUnloaded"];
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
const scenario = (lines) => ({ basis_chat_reply: true, raw: {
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
const deleteRow = async (page, id) => {
  await page.locator(`[data-output-delete-row="${await staff.outputIndex(page, id)}"]`).click();
  await page.locator("#confirmOutputDeleteButton").click();
};
const resetDraft = async (page, step) => {
  await page.locator(`#reset${step}Button`).click();
  await page.locator("#confirmResetDraftButton").click();
  await idle(page);
};
const basisGroups = async (page) => {
  await run.openPanel(page, "basis");
  return groups(page);
};
// The lines each request to the server asks a catalogue price for.
const PRICES = "/api/quote-sessions/pricing-selections";
const watchPrices = (page) => {
  const asked = [];
  page.on("request", (request) => {
    if (new URL(request.url()).pathname === PRICES) asked.push(request.postDataJSON().pricing_selections.map((entry) => entry.source_basis_line_id).sort());
  });
  return asked;
};
// Confirm once: these lines are asked for once, hold the catalogue's price and nobody is asked to type one.
const pricedByOneConfirm = async (page, ids, message) => {
  const asked = watchPrices(page);
  const confirmed = await confirmAgain(page);
  const wrong = ids.filter((id) => confirmed.rows[id]?.[5] !== "catalog" || asked.flat().filter((entry) => entry === id).length !== 1);
  assert(!wrong.length && !confirmed.asks.length, message, { wrong, asked, asks: confirmed.asks, rows: ids.map((id) => confirmed.rows[id]) });
  return confirmed;
};
const says = (page) => page.evaluate(() => [...document.querySelectorAll("#pricingReviewMessages .message")]
  .filter((message) => message.offsetParent).map((message) => message.textContent.trim()));
// Re gives a line these words (and size), and Apply: another item, or the same one with other details.
const reviseLine = async (page, id, text, quantity = null, unit = null) => {
  await run.openPanel(page, "basis");
  await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ tag: null, quantity, unit, text }));
  await page.locator(`#basisReviewSurface [data-basis-key="${id}"] [data-revise-line-index]`).first().click();
  await page.locator("#basisChatPrompt").fill(`Make it ${quantity ?? ""} ${unit ?? ""} ${text}`);
  await page.locator("#basisChatSendButton").click();
  await page.locator("#basisChatApplyButton:not([disabled])").click({ timeout: 30000 });
  await page.locator("#basisChatOverlay").waitFor({ state: "hidden", timeout: 15000 });
  await idle(page);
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
  await reviseLine(again, "table", "[ nos. synthetic round table ] - white colour");
  same(await groups(again), shown, "Re's change of a line's details moved it to another group on a copy");
  const { rows, asks } = await confirmAgain(again);
  assert(rows.chair[5] === "catalog" && rows.table[6] === 15 && !rows.plant && !rows.spotlight && asks.every((text) => !/different/.test(text)), "the copy is not priced by its Confirm", { rows, asks });
  await run.openPanel(again, "basis");
  same(await groups(again), shown, "Confirm moved lines to other groups than their source's");
  result.basis = shown;
}

async function deleted() {
  const { page, sourceId } = await build(PRICED_LINES);
  await toOutput(page);
  await typeInOutput(page, "cabinet", "unit_price_override", "88");
  await typeInOutput(page, "spotlight", "unit", "sets");
  await deleteRow(page, "chair");
  await idle(page);
  const finished = await basisGroups(page);
  assert(finished.chair === "Matched", "the line of a row deleted in Output is not under Matched", finished);
  const copyOfFinished = await onQuote(await duplicate(page, sourceId));
  same(await basisGroups(copyOfFinished), finished, "a copy of a finished quote shows the line of a deleted row in another group than its source");
  await run.openDashboardQuote(page, sourceId);
  const since = [];
  for (const one of [page, copyOfFinished]) {
    await run.openPanel(one, "output");
    for (const id of ["cabinet", "spotlight"]) await deleteRow(one, id);
    await idle(one);
    since.push(await basisGroups(one));
  }
  same(since[1], since[0], "the line of a row with a typed price or unit, deleted on a copy, is in another group than on the quote");
  await copyOfFinished.context().close();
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
  // The line of the deleted row gets another size: one Confirm gives the row back, sized and at its catalogue price, through to the Excel.
  await (await run.basisControl(page, "chair", "[data-basis-quantity-edit]")).click();
  const size = page.locator("#basisReviewSurface .basis-quantity-input").first();
  await size.fill("5");
  await size.press("Enter");
  await idle(page);
  const { rows: { chair } } = await confirmAgain(page);
  assert(chair && chair[1] === 5 && chair[5] === "catalog" && chair[6] > 0, "a changed line does not get its deleted row and price back at one Confirm", chair);
  const excel = await workbookText(page, "sized.xlsx");
  assert(excel.some(([words, quantity]) => words.includes("cafe chair") && Number(quantity) === 5), "the Excel misses the row that came back", excel);
  result.deleted = shown;
}

// Every row deleted in Output: they stay out until staff touch their line, through to the Excel.
async function emptied() {
  const { page } = await build(PRICED_LINES);
  await toOutput(page);
  const deleteEvery = async () => {
    for (const id of await page.evaluate(() => state.outputRows.map((row) => row.source_basis_line_id))) await deleteRow(page, id);
    await idle(page);
  };
  await deleteEvery();
  // Nothing changed since: there is nothing to confirm, and the page says what to do.
  await run.openPanel(page, "basis");
  const asked = watchPrices(page);
  await run.confirm(page, { goOn: false });
  const nothingLeft = page.getByText("Every row was deleted in Output, so there is nothing to confirm. To bring a row back, change its line on Quote Basis, or X the line and tick it again.");
  await nothingLeft.first().waitFor({ state: "visible", timeout: 15000 });
  await idle(page);
  same([asked, await page.evaluate(() => [state.outputRows.length, state.activeSidePanel])], [[], [0, "basis"]], "a Confirm with every row deleted did more than say so");
  // One line taken out and ticked back in: only its row is back.
  await tagAll(page, ["chair"], "Exclude");
  await tagAll(page, ["chair"]);
  same(await nothingLeft.count(), 0, "the page still says that nothing can be confirmed");
  const ticked = await pricedByOneConfirm(page, ["chair"], "the row of a line ticked back in has no catalogue price");
  same(Object.keys(ticked.rows), ["chair"], "rows staff deleted are back after one line was ticked again");
  const itemsOf = async (name) => (await workbookText(page, name)).filter(([, quantity]) => Number(quantity) > 0).map(([words, quantity]) => [words, Number(quantity)]);
  const first = await itemsOf("ticked.xlsx");
  assert(first.length === 1 && first[0][0].includes("cafe chair") && first[0][1] === 4, "the Excel does not hold only the row that came back", first);
  await deleteEvery();
  await run.openPanel(page, "basis");
  await (await run.basisControl(page, "chair", "[data-basis-quantity-edit]")).click();
  const size = page.locator("#basisReviewSurface .basis-quantity-input").first();
  await size.fill("5");
  await size.press("Enter");
  await idle(page);
  const sized = await confirmAgain(page);
  same(Object.entries(sized.rows).map(([id, row]) => [id, row[1], row[5]]), [["chair", 5, "catalog"]], "one line with another size brought back more than its own row, or it has no price");
  const second = await itemsOf("sized-only.xlsx");
  assert(second.length === 1 && second[0][0].includes("cafe chair") && second[0][1] === 5, "the Excel does not hold only the row whose line changed", second);
  // The next Excel ends in a failure after its run saved the quote: the quote was changed by this page only, so the next
  // Confirm saves it and nothing says that another tab did.
  await typeInOutput(page, "chair", "quantity", "6");
  const ended = [];
  await page.route("**/api/jobs/*", async (route) => {
    const response = await route.fetch();
    const job = await response.json();
    if (job.result?.quote_session) {
      ended.push(job.result.quote_session.draft_version);
      Object.assign(job, { status: "failed", result: { ...job.result, status: "failed" } });
    }
    await route.fulfill({ response, json: job });
  });
  await page.locator("#sideDownloadButton").click();
  await page.waitForFunction(() => !appIsBusy() && elements.resultStatus.textContent === "failed", null, { timeout: 60000 });
  await page.unroute("**/api/jobs/*");
  assert(ended.length && /^[0-9a-f]{64}$/.test(ended[0]), "the run did not save the quote before it failed", ended);
  await tagAll(page, ["table"], "Exclude");
  const after = await confirmAgain(page);
  same([Object.keys(after.rows), await page.evaluate(() => [quoteSaveConflict.held(), elements.excelGeneratingModal.classList.contains("is-open")])], [["chair"], [false, false]],
    "after a failed Excel the page takes its own change for one in another tab");
  result.emptied = { first, second };
}

const setSize = async (page, id, value) => {
  await run.openPanel(page, "basis");
  await (await run.basisControl(page, id, "[data-basis-quantity-edit]")).click();
  const size = page.locator("#basisReviewSurface .basis-quantity-input").first();
  await size.fill(String(value));
  await size.press("Enter");
  await idle(page);
};
const refresh = async (page) => {
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !state.quoteSessionRestoreBusy && !appIsBusy(), null, { timeout: 30000 });
  await idle(page);
};

async function deletedAgain() {
  const { page, sourceId } = await build(PRICED_LINES.slice(0, 4));
  await toOutput(page);
  const outputIds = () => page.evaluate(() => state.outputRows.map((row) => row.source_basis_line_id));
  const sizes = (rows) => Object.fromEntries(Object.entries(rows).filter(([id]) => !id.startsWith("standard-")).map(([id, row]) => [id, row[1]]));
  // Deleted, its line X'd and ticked, put back by Reset Draft on Output, refreshed, then deleted again: that one counts.
  const backByReset = async (on) => {
    await run.openPanel(on, "output");
    await deleteRow(on, "chair");
    await idle(on);
    await tagAll(on, ["chair"], "Exclude");
    await tagAll(on, ["chair"]);
    await run.openPanel(on, "output");
    await resetDraft(on, "Output");
  };
  await backByReset(page);
  const copy = await onQuote(await duplicate(page, sourceId));
  await run.openDashboardQuote(page, sourceId);
  for (const on of [page, copy]) {
    await run.openPanel(on, "output");
    await refresh(on);
    await run.openPanel(on, "output");
    await deleteRow(on, "chair");
    await idle(on);
    same(sizes((await confirmAgain(on)).rows), { carpet: 36, table: 2, cabinet: 3 }, "a row deleted again after Reset Draft is back" + (on === copy ? " on a copy" : ""));
  }
  await copy.context().close();
  await run.moveTo(page, `198.51.100.${++browsers}`);
  // A line X'd and ticked after its last deletion still brings its row back.
  await tagAll(page, ["chair"], "Exclude");
  await tagAll(page, ["chair"]);
  same(sizes((await confirmAgain(page)).rows), { carpet: 36, chair: 4, table: 2, cabinet: 3 }, "a line ticked again after its row was deleted does not bring it back");
  // Reopened with a size changed since Confirm, Output shows the rows of before: every one of them deleted there.
  await setSize(page, "carpet", 40);
  await staff.toDashboard(page);
  await run.openDashboardQuote(page, sourceId);
  await run.openPanel(page, "output");
  same((await outputIds()).filter((id) => !id.startsWith("standard-")).length, 4, "the reopened quote does not show its Output of before");
  for (const id of await outputIds()) await deleteRow(page, id);
  await idle(page);
  await refresh(page);
  const left = await confirmAgain(page);
  same([Object.entries(left.rows).map(([id, row]) => [id, row[1]]), (await says(page)).filter((text) => /Deleted row/.test(text)).length], [[["carpet", 40]], 1],
    "with every row of a reopened quote deleted, more than the changed line's row is back, or it is not named");
  const excel = (await workbookText(page, "deleted-again.xlsx")).filter(([, quantity]) => Number(quantity) > 0);
  assert(excel.length === 1 && excel[0][0].includes("carpet tile") && excel[0][1] === "40", "the Excel holds rows staff deleted", excel);
  await run.moveTo(page, `198.51.100.${++browsers}`);
  // On such a reopened quote with one row deleted and brought back by its line, a second deletion of it counts too.
  await tagAll(page, ["table"], "Exclude");
  await tagAll(page, ["table"]);
  await confirmAgain(page);
  await setSize(page, "carpet", 41);
  await staff.toDashboard(page);
  await run.openDashboardQuote(page, sourceId);
  await run.openPanel(page, "output");
  await deleteRow(page, "table");
  await idle(page);
  same(sizes((await confirmAgain(page)).rows), { carpet: 41 }, "a row deleted on a reopened quote is back");
  result.deletedAgain = { excel };
}

// What the page's "Quote not saved" dialog says once nothing runs.
const dialogSays = async (page) => {
  await page.waitForFunction(() => !appIsBusy() && !state.quoteSessionRestoreBusy && !elements.excelGeneratingModal.hidden, null, { timeout: 30000 });
  return page.evaluate(() => elements.excelGeneratingMessage.textContent);
};
const closeDialog = (page) => page.locator("#excelGeneratingCloseButton").click();
const DETAIL = /\/api\/quote-sessions\/[^/]+$/;

async function lost() {
  const { page, sourceId } = await build(PRICED_LINES);
  await toOutput(page);
  const logout = new LogoutPage(page);
  const saved = () => page.evaluate(async (id) => (await (await fetch("/api/quote-sessions/" + id)).json()).quote_session.draft_version, sourceId);
  // Each step that finds the quote held gives this reason, and none of them saves anything.
  const stepsSay = async (words, code, name) => {
    const wrong = [];
    const says = async (step, said = "") => {
      const text = said || await dialogSays(page);
      if (!text.includes(words) || !text.includes("Code: " + code) || (code !== "BASIS_STALE" && text.includes("another tab"))) wrong.push([step, text]);
    };
    await says("the first dialog");
    await closeDialog(page);
    const version = await saved();
    await run.openPanel(page, "images");
    await page.locator("#sideNextButton").click();
    await says("Next on Upload");
    await page.route(DETAIL, (route) => (route.request().method() === "GET" ? route.abort("connectionreset") : route.continue()));
    await page.locator("#reopenQuoteButton").click();
    await says("a Reopen that fails");
    await page.unroute(DETAIL);
    await closeDialog(page);
    await run.openPanel(page, "output");
    if (await page.evaluate(() => outputRowsValid().valid)) {
      await page.locator("#sideDownloadButton").click();
      await says("Download Excel");
      await closeDialog(page);
    }
    await run.openPanel(page, "basis");
    await page.locator("#sideNextButton").click();
    await says("Confirm");
    await closeDialog(page);
    await says("Logout", (await logout.press()).reason || "no question");
    await logout.cancel();
    await refresh(page);
    await says("a refresh");
    await page.unrouteAll();
    same([wrong, await saved()], [[], version], "a later step gives another reason, or saved the quote: " + name);
    await page.locator("#reopenQuoteButton").click();
    await page.waitForFunction(() => !quoteSaveConflict.held() && !state.quoteSessionRestoreBusy && !appIsBusy(), null, { timeout: 60000 });
    await idle(page);
  };
  // The request that gives Reset Draft's rows their prices gets no answer: Output says so, and the quote stays open for
  // changes, as the next save tells whether that one was this page's own (#209).
  await typeInOutput(page, "chair", "unit", "sets");
  await page.route("**" + PRICES, (route) => route.abort("connectionreset"));
  await resetDraft(page, "Output");
  await page.unroute("**" + PRICES);
  same([await page.evaluate(() => [quoteSaveConflict.held(), elements.excelGeneratingModal.hidden]), (await says(page))[0].replace(/ Reference: ERR-[0-9A-F]{8}\./, " Reference: ERR.")],
    [[false, true], "The prices of the rows Reset Draft put back were not given. The server did not answer. Press Reset Draft again. Reference: ERR. Code: CONNECTION_LOST."],
    "Reset Draft without an answer closes the quote for changes, or does not say what to press");
  const before = await saved();
  await typeInOutput(page, "chair", "unit", "sets");
  assert(await saved() !== before && !await page.evaluate(() => quoteSaveConflict.held()), "a change after an unanswered Reset Draft is not saved");
  // Its answer is one the page cannot read.
  await page.route("**" + PRICES, (route) => route.fulfill({ status: 200, contentType: "application/json", body: '{"status":"saved"}' }));
  await page.locator("#resetOutputButton").click();
  await page.locator("#confirmResetDraftButton").click();
  await stepsSay("The server did not answer, so this page cannot tell whether your last change was saved.", "INTERNAL_ERROR", "an answer the page cannot read");
  // A save is answered without the quote.
  await run.openPanel(page, "output");
  await page.route("**/api/quote-sessions", (route) => (route.request().method() === "POST" ? route.fulfill({ status: 200, contentType: "application/json", body: '{"status":"saved"}' }) : route.continue()));
  await typeInOutput(page, "table", "quantity", "6", { saved: false });
  await stepsSay("Quote could not be saved with a verified acknowledgement.", "RESULT_NOT_READY", "an answer without the quote");
  // Another tab did change the quote.
  const other = await onQuote(sourceId);
  await typeInOutput(other, "table", "quantity", "7");
  await run.openPanel(page, "output");
  await typeInOutput(page, "table", "quantity", "8", { saved: false });
  await stepsSay("This quote changed in another tab or session.", "BASIS_STALE", "a change elsewhere");
  same((await quoteOnScreen(page)).output.table[3], 7, "the other tab's change is not in the quote");
}

async function reset() {
  const { page, sourceId } = await build(PRICED_LINES);
  await toOutput(page);
  const first = await confirmAgain(page);
  for (const [id, unit] of [["chair", "sets"], ["table", "sqm"]]) await typeInOutput(page, id, "unit", unit);
  await confirmAgain(page);
  await resetDraft(page, "Output");
  same(await confirmAgain(page), first, "Confirm after Reset Draft on Output does not give the rows their prices back");
  result.reset = { source: sourceId, rows: Object.keys(first.rows).length };
}

async function included() {
  const { page } = await build(PRICED_LINES);
  await toOutput(page);
  for (const id of ["mural", "arch"]) await typeInOutput(page, id, "unit_price_override", "100", { saved: false });
  const old = ["chair", "table", "cabinet"];
  for (const id of old) await typeInOutput(page, id, "unit_price_override", "Included", { saved: false });
  await idle(page);
  // As the release before rows kept a price record saved them: still Included, with nothing to say so.
  await page.evaluate((ids) => {
    for (const list of ["outputRows", "originalOutputRows", "lineItems"]) {
      state[list] = state[list].map((row) => (ids.includes(row.source_basis_line_id) && row.price_mode === "Included"
        ? { ...row, pricing_authority: buildPricingAuthority("historical", row) } : row));
    }
    queueQuoteSessionDraftStateSave({ quoteGenerated: true });
  }, old);
  await idle(page);
  await page.locator("#sideDownloadButton").click();
  await page.waitForFunction(() => !appIsBusy() && elements.resultStatus.textContent === "Needs pricing review", null, { timeout: 90000 });
  await idle(page);
  const asks = async (...ids) => (await Promise.all(ids.map((id) => staff.outputIndex(page, id)))).sort((one, other) => one - other)
    .map((row) => `Row ${row + 1}: Unit price is required. Choose Included again or enter a price.`);
  const ready = () => page.evaluate(() => [elements.sideDownloadButton.disabled, matchSummaryStats(state.outputRows).needsManualInput]);
  const before = await ready();
  same(await says(page), await asks(...old), "the Excel stopped at Included rows and Output does not say which, or what to choose");
  await typeInOutput(page, "chair", "unit_price_override", "12");
  same(await says(page), await asks("table", "cabinet"), "a price for the first Included row takes the others' messages away");
  same(await ready(), before, "the messages changed the Excel button or the count of rows without a price");
  await deleteRow(page, "table");
  await idle(page);
  same(await says(page), await asks("cabinet"), "deleting an Included row takes the last one's message away");
  await typeInOutput(page, "cabinet", "unit_price_override", "Included");
  same(await says(page), [], "the message stays after Included is chosen again");
  const excel = await workbookText(page, "included.xlsx");
  same(excel.filter(([words]) => /cafe chair|storage cabinet/.test(words)).map(([, , amount]) => amount), [48, "Included"], "the Excel does not hold the rows as put right");
  result.included = { rows: old, excelRows: excel.length };
}

async function again() {
  const { page, sourceId } = await build(PRICED_LINES);
  const shown = await groups(page);
  await toOutput(page);
  // Out in both ways: X'd and confirmed out, and its row deleted in Output. The mural has no catalogue price.
  await deleteRow(page, "chair");
  await tagAll(page, ["spotlight", "mural"], "Exclude");
  await confirmAgain(page);
  await run.openPanel(page, "basis");
  await resetDraft(page, "QuoteBasis");
  same(await groups(page), shown, "Reset Draft on Quote Basis moved lines to other groups");
  const own = await pricedByOneConfirm(page, ["chair", "spotlight"], "Confirm after Reset Draft on Quote Basis asks staff for a price the catalogue has");
  assert(own.rows.mural[5] === "none", "a line without a catalogue price is not left to price later", own.rows.mural);
  // Once more, on another computer, with a line turned into another item and one X'd in between.
  await tagAll(page, ["table"], "Exclude");
  await reviseLine(page, "spotlight", "gilded floor lamp");
  await confirmAgain(page);
  await run.openPanel(page, "basis");
  await resetDraft(page, "QuoteBasis");
  await run.tag(page, "cabinet", "Exclude");
  await idle(page);
  const elsewhere = await onQuote(sourceId);
  same(await basisGroups(elsewhere), shown, "a line put back by Reset Draft is in another group once the quote is reopened");
  await tagAll(elsewhere, ["cabinet"]);
  same(await pricedByOneConfirm(elsewhere, ["table", "spotlight"], "Confirm on the reopened quote asks staff for a price the catalogue has"), own, "Confirm after Reset Draft does not give the quote its Output back");
  // A confirmed copy moves its lines no more than its source does.
  const copy = await onQuote(await duplicate(elsewhere, sourceId));
  await run.openPanel(copy, "output");
  await deleteRow(copy, "chair");
  same(await basisGroups(copy), shown, "deleting a row on a confirmed copy moved lines to other groups");
  await resetDraft(copy, "QuoteBasis");
  same(await groups(copy), shown, "Reset Draft on Quote Basis moved lines of a confirmed copy to other groups");
  same(await pricedByOneConfirm(copy, ["chair"], "Confirm on the copy asks staff for a price the catalogue has"), own, "Confirm after Reset Draft on a copy does not give what it gives on its source");
  result.again = { own: Object.keys(own.rows).length };
}

async function dropped() {
  const { page, sourceId } = await build(PRICED_LINES);
  await toOutput(page);
  const first = await confirmAgain(page);
  // The row is deleted, then its line X'd, and the tab closed once that is saved: the quote on the server has both.
  await deleteRow(page, "chair");
  await idle(page);
  await run.openPanel(page, "basis");
  await run.tag(page, "chair", "Exclude");
  await idle(page);
  await page.context().close();
  const other = await onQuote(sourceId);
  const shown = await basisGroups(other);
  const copy = await onQuote(await duplicate(other, sourceId));
  same(await basisGroups(copy), shown, "a copy shows an X'd line in another group than its source");
  await tagAll(copy, ["chair"]);
  same(await pricedByOneConfirm(copy, ["chair"], "Confirm on a copy asks staff for a price the catalogue has"), first, "a line ticked in on a copy does not come back as it was");
  const excel = await workbookText(copy, "dropped.xlsx");
  assert(excel.some(([words]) => words.includes("cafe chair")), "the copy's Excel misses the line ticked back in", excel);
  // The same steps on the copy itself.
  await deleteRow(copy, "table");
  await tagAll(copy, ["table"], "Exclude");
  await tagAll(copy, ["table"]);
  same(await pricedByOneConfirm(copy, ["table"], "Confirm asks staff for the price of a line X'd and ticked after its row was deleted"), first, "a line X'd and ticked after its row was deleted does not come back as it was");
  // Confirmed while the line is out, then ticked back in: it is priced as well, on the quote itself.
  await run.openDashboardQuote(other, sourceId);
  await confirmAgain(other);
  await tagAll(other, ["chair"]);
  same(await pricedByOneConfirm(other, ["chair"], "Confirm asks staff for the price of a line that was out for one Confirm after its row was deleted"), first, "a line out for one Confirm does not come back as it was");
  await deleteRow(other, "chair");
  await tagAll(other, ["chair"], "Exclude");
  // As a release before this one saved it: the X'd line has no row.
  await other.evaluate(() => {
    state.lineItems = state.lineItems.filter((row) => row.source_basis_line_id !== "chair");
    state.originalAnalysisSnapshot = { ...state.originalAnalysisSnapshot, copied_matches: [] };
    queueQuoteSessionDraftStateSave({ quoteGenerated: false });
  });
  await idle(other);
  const older = await onQuote(await duplicate(other, sourceId));
  await tagAll(older, ["chair"]);
  same(await pricedByOneConfirm(older, ["chair"], "Confirm on a copy of an older quote asks staff for a price the catalogue has"), first, "a line ticked in on a copy of an older quote does not come back as it was");
  result.dropped = { rows: Object.keys(first.rows).length };
}

async function resized() {
  const { page, sourceId } = await build([...PRICED_LINES,
    { id: "lamp", section: "Synthetic Lighting And AV", text: "ceiling spotlight fitting", quantity: 3, unit: "nos", keyword: "" }]);
  const SAME_ITEM = ["chair", "table", "cabinet"];
  const CATALOGUE = [...SAME_ITEM, "lamp"];
  // Now another item, and the same item in another unit: neither has a catalogue price, so staff type one.
  const TYPED = { spotlight: "30", carpet: "500" };
  const CHANGED = [...CATALOGUE, ...Object.keys(TYPED)];
  await (await run.basisControl(page, "chair", "[data-basis-quantity-edit]")).click();
  const size = page.locator("#basisReviewSurface .basis-quantity-input").first();
  await size.fill("6");
  await size.press("Enter");
  await idle(page);
  await (await run.basisControl(page, "lamp", "[data-basis-possible-match-index]")).click();
  await idle(page);
  await reviseLine(page, "table", "[ nos. synthetic round table ] - white colour");
  await reviseLine(page, "cabinet", "[ nos. synthetic storage cabinet ] - black colour", 5);
  await reviseLine(page, "spotlight", "gilded floor lamp");
  await reviseLine(page, "carpet", "[ sqm synthetic carpet tile ]", 1, "lot");
  await toOutput(page);
  // Output names exactly these rows, and takes a price typed for each.
  const typePrices = async (on, name) => {
    const asks = await says(on);
    const rows = await Promise.all(Object.keys(TYPED).map((id) => staff.outputIndex(on, id)));
    assert(asks.length === rows.length && rows.every((row) => asks.some((ask) => ask.startsWith(`Row ${row + 1}: `))), "Output does not name exactly the lines of another item or unit: " + name, { asks, rows });
    for (const [id, price] of Object.entries(TYPED)) await typeInOutput(on, id, "unit_price_override", price);
  };
  await typePrices(page, "first Confirm");
  const first = (await quoteOnScreen(page)).output;
  same([first.table[4], first.cabinet[4]], ["synthetic round table, white colour", "synthetic storage cabinet, black colour"], "Output does not say what Re changed");
  const reads = (output) => Object.fromEntries(CATALOGUE.map((id) => [id, output[id]]));
  same(CATALOGUE.map((id) => [first[id][3], first[id][1]]), [[6, "catalog"], [2, "catalog"], [5, "catalog"], [3, "catalog"]], "a changed line of the same item is not at its catalogue price");
  const shown = await basisGroups(page);
  const matched = (grouped) => SAME_ITEM.every((id) => grouped[id] === "Matched");
  assert(matched(shown), "a changed line of the same item is not under Matched", shown);
  await run.openPanel(page, "output");
  for (const id of CHANGED) await deleteRow(page, id);
  const deletedGroups = await basisGroups(page);
  assert(matched(deletedGroups) && Object.keys(TYPED).every((id) => deletedGroups[id] === "Review"), "deleting rows moved lines whose size or details staff changed to other groups", deletedGroups);
  await tagAll(page, CHANGED, "Exclude");
  same(await basisGroups(page), deletedGroups, "X moved lines whose size or details staff changed to other groups");
  await run.moveTo(page, `198.51.100.${++browsers}`);
  const copyId = await duplicate(page, sourceId);
  // One Confirm: the same item has its price again, the others ask staff, and the Excel is made.
  const back = async (on, name) => {
    await tagAll(on, [...CATALOGUE, "carpet"], "Include");
    await tagAll(on, ["spotlight"], "Custom");
    const asked = watchPrices(on);
    await run.openPanel(on, "basis");
    await toOutput(on);
    const { output } = await quoteOnScreen(on);
    same(reads(output), reads(first), "a line whose size, details or match staff changed does not come back as it was: " + name);
    assert(CATALOGUE.every((id) => asked.flat().filter((entry) => entry === id).length === 1), "one Confirm did not ask once for each price: " + name, asked);
    await typePrices(on, name);
    const excel = await workbookText(on, name + ".xlsx");
    assert(["cafe chair", "round table, white colour", "storage cabinet, black colour", "spotlight 3 inch"].every((words) => excel.some(([text]) => text.includes(words))), "the Excel misses a line put back: " + name, excel);
  };
  await run.openDashboardQuote(page, sourceId);
  await back(page, "resized-quote");
  const copy = await onQuote(copyId);
  same(await basisGroups(copy), deletedGroups, "a copy shows changed lines in other groups than its source");
  await back(copy, "resized-copy");
  // The copy has its own prices now.
  await run.moveTo(copy, `198.51.100.${++browsers}`);
  for (const id of CHANGED) await deleteRow(copy, id);
  same(await basisGroups(copy), deletedGroups, "deleting rows on a confirmed copy moved changed lines to other groups");
  await tagAll(copy, CHANGED, "Exclude");
  await back(copy, "resized-confirmed-copy");
  result.resized = reads(first);
}

async function putBack() {
  const { page, sourceId } = await build(PRICED_LINES);
  await toOutput(page);
  const outputOf = async (on) => (await quoteOnScreen(on)).output;
  const first = await outputOf(page);
  const asked = watchPrices(page);
  await typeInOutput(page, "spotlight", "quantity", "9");
  await resetDraft(page, "Output");
  same([asked, await outputOf(page)], [[], first], "Reset Draft on Output asked for prices no row had lost, or did not take a typed quantity back");
  // Prices end with a deleted row, with another unit (also once staff type the unit back) and stay beside a typed one.
  await deleteRow(page, "chair");
  await typeInOutput(page, "table", "unit", "sqm");
  await typeInOutput(page, "table", "unit", "nos");
  await typeInOutput(page, "table", "unit_price_override", "77");
  await typeInOutput(page, "cabinet", "unit_price_override", "88");
  await resetDraft(page, "Output");
  same(await outputOf(page), first, "Reset Draft on Output does not give the rows back as the last Confirm gave them");
  assert(asked.flat().filter((id) => id === "chair").length === 1 && asked.flat().filter((id) => id === "table").length === 1, "Reset Draft did not ask once for each price that had ended", asked);
  same(await says(page), [], "Output asks for a price the catalogue has");
  const other = await onQuote(sourceId);
  same(await outputOf(other), first, "the rows Reset Draft put back do not hold their prices once the quote is reopened");
  assert(Object.entries(await basisGroups(other)).every(([id, group]) => group === (["mural", "arch"].includes(id) ? "Unmatched" : "Matched")), "a row put back is not under its group", await groups(other));
  await run.openPanel(other, "output");
  const excel = await workbookText(other, "put-back.xlsx");
  assert(["cafe chair", "round table", "storage cabinet"].every((name) => excel.some(([words]) => words.includes(name))), "the Excel misses a row Reset Draft put back", excel);
  // While the price is on its way the page is busy: nothing typed, and the quote cannot be left.
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  await other.route("**" + PRICES, async (route) => { await held; await route.continue(); });
  await deleteRow(other, "chair");
  await idle(other);
  await other.locator("#resetOutputButton").click();
  const sent = other.waitForRequest((request) => new URL(request.url()).pathname === PRICES, { timeout: 30000 });
  await other.locator("#confirmResetDraftButton").click();
  await sent;
  const during = await other.evaluate(() => {
    document.querySelector('#pricingMatchesBody [data-output-edit-field="quantity"]')?.click();
    elements.backToDashboardButton.click();
    return [Boolean(document.querySelector("#pricingMatchesBody [data-output-editor-field]")), state.activeAppView, appIsBusy()];
  });
  release();
  await idle(other);
  same([during, await outputOf(other)], [[false, "quote", true], first], "Output could be changed or left while Reset Draft waited for a price");
  await other.unroute("**" + PRICES);
  // Too many requests in a short time: Output says to wait, and the same press gives the price after that.
  await other.route("**" + PRICES, (route) => route.fulfill({ status: 429, contentType: "application/json",
    body: JSON.stringify({ status: "blocked", errors: ["Too many requests. Please wait and try again."], error_code: "RATE_LIMITED" }) }));
  await deleteRow(other, "chair");
  await idle(other);
  await resetDraft(other, "Output");
  const NOT_GIVEN = "The prices of the rows Reset Draft put back were not given. ";
  const asksFor = async () => [`Row ${await staff.outputIndex(other, "chair") + 1}: Unit price is required.`];
  same(await says(other), [NOT_GIVEN + "Too many requests in a short time. Wait a minute, then press Reset Draft again. Code: RATE_LIMITED.", ...await asksFor()],
    "Output does not say to wait after too many requests");
  await other.unroute("**" + PRICES);
  await resetDraft(other, "Output");
  same([await outputOf(other), await says(other)], [first, []], "Reset Draft does not give the price after the wait");
  // No answer: the row is back and asks for its price, as after a Confirm that could not price it, and Output says what to press.
  await other.route("**" + PRICES, (route) => route.fulfill({ status: 503, contentType: "application/json", body: "{}" }));
  await deleteRow(other, "chair");
  await idle(other);
  await resetDraft(other, "Output");
  const row = await staff.outputIndex(other, "chair");
  assert(row >= 0 && (await outputOf(other)).chair[2] === null, "a row put back without an answer shows a price the server does not hold", (await outputOf(other)).chair);
  same(await says(other), [NOT_GIVEN + "The server did not answer. Press Reset Draft again. Code: INTERNAL_ERROR.", ...await asksFor()],
    "Output does not ask for the price of a row put back without an answer, or does not say what to press");
  // The page is refreshed before the answer: the page holds no price the server ended, and Reset Draft gives it again.
  const left = await onQuote(sourceId);
  await run.openPanel(left, "output");
  await left.route("**" + PRICES, () => {});
  const unanswered = left.waitForRequest((request) => new URL(request.url()).pathname === PRICES, { timeout: 30000 });
  await left.locator("#resetOutputButton").click();
  await left.locator("#confirmResetDraftButton").click();
  await unanswered;
  await left.unroute("**" + PRICES);
  await left.reload({ waitUntil: "domcontentloaded" });
  await left.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !state.quoteSessionRestoreBusy && !appIsBusy(), null, { timeout: 30000 });
  await idle(left);
  const refreshed = (await outputOf(left)).chair;
  assert(refreshed && refreshed[2] === null, "a page refreshed before the answer does not hold the row, or shows a price the server does not hold", refreshed);
  const last = await onQuote(sourceId);
  await run.openPanel(last, "output");
  await resetDraft(last, "Output");
  same([await outputOf(last), await says(last)], [first, []], "Reset Draft does not give the price after a page was refreshed before the answer");
  // A copy nobody confirmed yet: the rows it goes back to are its source's, whose prices are not its own.
  const own = await basisGroups(last);
  const copy = await onQuote(await duplicate(last, sourceId));
  await run.openPanel(copy, "output");
  const opened = await outputOf(copy);
  assert(["carpet", "chair", "table", "cabinet", "spotlight"].every((id) => opened[id][1] === "catalog" && opened[id][2] > 0), "the copy does not open with its catalogue prices", opened);
  await typeInOutput(copy, "chair", "unit", "sets");
  await resetDraft(copy, "Output");
  same([await outputOf(copy), await says(copy)], [opened, []], "Reset Draft on a copy does not give every catalogue row its price again");
  same(await basisGroups(copy), own, "Reset Draft on a copy moves a line to another group than its source's");
  await run.openPanel(copy, "output");
  const copied = await workbookText(copy, "copy-put-back.xlsx");
  assert(["cafe chair", "round table", "storage cabinet"].every((name) => copied.some(([words]) => words.includes(name))), "the copy's Excel misses a row", copied);
  result.putBack = { asked };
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
  await ({ waiting, basis, deleted, reset, included, again, dropped, resized, putBack, many, emptied, deletedAgain, lost })[part.replace(/(?:Unl|L)oaded$/, "")]();
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
