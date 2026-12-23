// Quotes with many rows, as staff see them (#445).
// kept: a quote of more than 200 rows keeps every row and price through Confirm, a reopen, Duplicate and the Excel of each.
// refused: a quote with more rows than one quote can hold is refused, and staff read why wherever they are: in the
//   background once, and at Confirm, Next, Back to Dashboard and Download Excel each time. Nothing is saved or made, no row
//   leaves the page, and the quote saves again without being reopened once it is within the limit. The server is the app's
//   own with its limit set below this quote's rows.
// Synthetic data, mocked AI reply, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const part = process.argv[2];
assert(["kept", "refused"].includes(part), "name a part: kept, refused", part);
const run = new SyntheticQuoteRun("long-quote-" + part);
const staff = new OutputStaff(run);
const { idle, toOutput, typeInOutput } = staff;
const result = {};
const LIMIT = 4;
const LINES = [
  ["Synthetic Floors", "sqm synthetic carpet tile", 36, "sqm"], ["Synthetic Rentals", "nos. synthetic cafe chair", 4, "nos"],
  ["Synthetic Rentals", "nos. synthetic round table", 2, "nos"], ["Synthetic Rentals", "nos. synthetic storage cabinet", 3, "nos"],
  ["Synthetic Lighting And AV", "nos. synthetic socket point", 5, "nos"],
].map(([section, text, quantity, unit], index) => ({ id: "line-" + index, section, text, quantity, unit,
  keyword: (section + "-" + text.replace(/^(?:sqm|nos\.) /, "")).toLowerCase().replace(/[^a-z0-9]+/g, "-") }));
const scenario = (lines) => ({ raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [...new Set(lines.map((line) => line.section))].map((title, index) => ({ id: "section-" + index, title,
    lines: lines.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => (
      { id, tag: "Include", text, quantity, unit, confidence_pct: 95, pricing_keyword: keyword })) })),
  line_items: lines.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} });
// The page adds two standard service rows to the lines of a new quote.
const ROWS = LINES.length + 2;
const WHY = `A quote can hold up to ${LIMIT} rows, counting lines left out on Quote Basis. This one has ${ROWS}. Split it into two quotes.`;

const words = async (locator) => (await locator.count() && await locator.isVisible() ? (await locator.innerText()).replace(/\s+/g, " ").trim() : "");
const said = (text, where) => {
  assert(text.includes(WHY) && text.includes("Code: NEEDS_INPUT."), where + " does not say why the quote is not saved", text);
  (result.said ||= {})[where] = text;
};
const closeDialog = async (page) => {
  await page.locator("#excelGeneratingCloseButton").click();
  await page.locator("#excelGeneratingModal").waitFor({ state: "hidden", timeout: 10000 });
};
const dialogSays = async (page, where) => {
  const dialog = page.locator("#excelGeneratingModal.is-open.is-ready");
  await dialog.waitFor({ state: "visible", timeout: 30000 }).catch(() => assert(false, where + " says nothing"));
  said(await words(dialog), where);
  assert(!await page.locator("#saveAsNewQuoteButton").isVisible() && !await page.locator("#reopenQuoteButton").isVisible(),
    where + " offers to copy or reopen a quote this page can still save");
  await closeDialog(page);
};
const popupSays = async (page, where) => {
  const popup = page.locator("#stepMessagePopup");
  await page.waitForFunction((why) => stepMessagePopup.isOpen() && stepMessagePopup.text.includes(why), WHY, { timeout: 30000 }).catch(() => {});
  said(await words(popup), where);
  await page.locator("#stepMessagePopupClose").click();
  await popup.waitFor({ state: "hidden", timeout: 10000 });
};
const rowsOnPage = (page) => page.evaluate(() => [state.lineItems.length, state.outputRows.length]);

// More rows than the 200 a saved quote used to be cut to.
const MANY = Array.from({ length: 210 }, (_, index) => ({ id: "many-" + index, section: "Synthetic Floors",
  text: `Synthetic carpet tile flooring across the full booth footprint, part ${index + 1}`, quantity: index + 1, unit: "sqm",
  keyword: "synthetic-floors-synthetic-carpet-tile" }));
async function kept() {
  await run.start(scenario(MANY));
  const page = await run.signedInPage();
  await run.buildToBasis(page);
  const sourceId = await page.evaluate(() => state.quoteSessionId);
  await page.locator('#basisReviewSurface [data-basis-section="section-0"][data-basis-section-action="Include"]').first().click();
  await idle(page);
  await toOutput(page);
  const whole = async (on, where) => {
    const { output } = await staff.quoteOnScreen(on);
    const wrong = MANY.filter(({ id, quantity }) => output[id]?.[1] !== "catalog" || output[id][2] !== 14.4 || output[id][3] !== quantity).map(({ id }) => id);
    assert(!wrong.length, where + " has lost rows or prices", { rows: Object.keys(output).length, wrong: wrong.length, first: wrong[0] });
  };
  const excelTotal = async (on, name) => {
    await staff.downloadExcel(on, name);
    const read = spawnSync(process.env.PYTHON || (process.platform === "win32" ? "python" : "python3"),
      [fileURLToPath(new URL("read_quote_files.py", import.meta.url)), "xlsx", path.join(run.runRoot, name)], { encoding: "utf8" });
    assert(read.status === 0, "the Excel cannot be read", read.stderr);
    const quantities = JSON.parse(read.stdout).rows.map((row) => Number(row.quantity)).filter((quantity) => quantity > 0);
    assert(MANY.every(({ quantity }) => quantities.includes(quantity)), name + " does not hold every row", quantities.length);
    return quantities.length;
  };
  await whole(page, "Output after Confirm");
  await staff.toDashboard(page);
  await run.openDashboardQuote(page, sourceId);
  await whole(page, "the reopened quote");
  const excelRows = await excelTotal(page, "long.xlsx");
  const copyId = await staff.duplicate(page, sourceId);
  await run.openDashboardQuote(page, copyId);
  await whole(page, "the copy");
  assert(await excelTotal(page, "long-copy.xlsx") === excelRows, "the copy's Excel has other rows than its source's");
  result.kept = { rows: await page.evaluate(() => state.outputRows.length), excelRows };
}

async function refused() {
  await run.start(scenario(LINES));
  const page = await run.signedInPage();
  const jobs = [];
  page.on("request", (request) => { if (request.method() === "POST" && /\/api\/(jobs|generate)$/.test(request.url())) jobs.push(request.url()); });
  await run.buildToBasis(page);
  const sessionId = await page.evaluate(() => state.quoteSessionId);
  const uploadStatus = await page.evaluate(() => elements.imageUploadStatus.textContent);
  // A line X'd, confirmed out and ticked back in: its Confirm asks the server for the price again.
  await toOutput(page);
  await run.openPanel(page, "basis");
  await run.tag(page, "line-2", "Exclude");
  await toOutput(page);
  await run.openPanel(page, "basis");
  await run.tag(page, "line-2", "Include");
  await idle(page);
  const waiting = await run.record(sessionId);

  // With one quote's rows over the limit that Confirm is refused: it stays on Quote Basis with every line.
  await run.rowLimit(LIMIT);
  await run.confirm(page);
  await popupSays(page, "Confirm");
  assert(await page.evaluate(() => state.activeSidePanel) === "basis", "Confirm went on with a quote that was not saved");
  await page.waitForTimeout(1500);
  assert(!await words(page.locator("#excelGeneratingModal.is-open")), "a save in the background says again what Confirm just said");
  assert(JSON.stringify((await run.record(sessionId)).draft_state) === JSON.stringify(waiting.draft_state), "a refused Confirm changed the saved quote");

  // Within the limit again, the same page confirms and saves: it was never told to reopen the quote.
  await run.rowLimit(null);
  await toOutput(page);
  const priced = (await staff.quoteOnScreen(page)).output;
  assert(LINES.every(({ id }) => priced[id]?.[1] === "catalog"), "a Confirm after the refusal lost a row or its price", priced);
  const saved = await run.record(sessionId);
  assert(saved.draft_state.outputRows.length === ROWS, "the quote is not saved whole", saved.draft_state.outputRows.length);

  // An edit saved in the background says it once, with every row still on the page.
  await run.rowLimit(LIMIT);
  await typeInOutput(page, "line-1", "quantity", "7");
  await dialogSays(page, "A save in the background");
  await typeInOutput(page, "line-1", "quantity", "8");
  await page.waitForTimeout(1000);
  assert(!await words(page.locator("#excelGeneratingModal.is-open")), "every edit opens the dialog again");
  assert(await page.evaluate(() => elements.imageUploadStatus.textContent) === uploadStatus, "the Upload step calls it a problem with the files");

  // Confirm on a priced quote keeps its new Output on the page and says there why it is not saved.
  await run.openPanel(page, "basis");
  await run.confirm(page);
  await page.waitForFunction(() => state.activeSidePanel === "output" && !appIsBusy(), null, { timeout: 60000 });
  said(await words(page.locator("#pricingReviewMessages")), "Output after Confirm");

  const before = jobs.length;
  await page.locator("#sideDownloadButton").click();
  await popupSays(page, "Download Excel");
  assert(jobs.length === before, "an Excel was started for a quote that was not saved", jobs);
  await run.openPanel(page, "customer");
  await page.locator("#sideNextButton").click();
  await dialogSays(page, "Next");
  await page.locator("#backToDashboardButton").click();
  await dialogSays(page, "Back to Dashboard");
  assert(await page.evaluate(() => state.activeAppView) === "quote", "Back to Dashboard left a quote that was not saved");
  assert(JSON.stringify(await rowsOnPage(page)) === JSON.stringify([ROWS, ROWS]), "a row left the page", await rowsOnPage(page));
  assert(JSON.stringify((await run.record(sessionId)).draft_state) === JSON.stringify(saved.draft_state), "a refused save changed the saved quote");

  // The limit is no longer in the way: the edit is saved, with nothing reopened.
  await run.rowLimit(null);
  await staff.toDashboard(page);
  const kept = (await run.record(sessionId)).draft_state.outputRows.find((row) => row.source_basis_line_id === "line-1");
  assert(Number(kept.quantity) === 8, "the edit made while the quote could not be saved is lost", kept);
}

try {
  await ({ kept, refused })[part]();
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
