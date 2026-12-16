// Confirm is refused while any line is undecided, also on a quote that already has an Excel (#569): Re-Analyse puts
// the lines back to Confirm, and a Confirm with only some decided would leave the others out of Output and the next
// Excel. A finished quote still opens, moves between steps and generates as before, also an older one
// whose saved lines look undecided. Synthetic data, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import fs from "node:fs/promises";
import path from "node:path";

const run = new SyntheticQuoteRun("confirm-undecided-lines");
const REFUSAL = "Resolve all review lines before confirming quotation basis.";
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
const DOOR = "Storage room door with lock";
const lines = [
  { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile" },
  // Not in the pricing reference: staff type its price.
  { id: "door", section: "Synthetic Structures", text: DOOR, quantity: 1, unit: "nos", keyword: "" },
  { id: "spotlight", section: "Synthetic Lighting And AV", text: "nos. synthetic spotlight 6 inch", quantity: 8, unit: "nos", keyword: "synthetic-lighting-and-av-synthetic-spotlight-6-inch" },
];
const scenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: lines.map(({ id, section, text, quantity, unit, keyword }) => ({ id: slug(section), title: section,
    lines: [{ id, tag: "Include", text, quantity, unit, confidence_pct: 95, pricing_keyword: keyword }] })),
  line_items: lines.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} };
const result = {};

const same = (actual, expected, message) => assert(JSON.stringify(actual) === JSON.stringify(expected), message, { actual, expected });
const idle = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
// Output as staff read it: each row's words, quantity, unit price and amount.
const output = (page) => page.evaluate(() => [...document.querySelectorAll("#pricingMatchesBody tr[data-output-row]")]
  .map((row) => row.innerText.replace(/\s+/g, " ").trim()));
const undecided = (page) => page.evaluate(() => unresolvedConfirmLines().length);
const tickLine = async (page, lineId) => {
  await (await run.basisControl(page, lineId, '.basis-line-tag-button:is([data-basis-tag="Include"], [data-basis-tag="Custom"])')).click();
  await idle(page);
};
const decideEveryLine = async (page) => {
  await tickLine(page, "door");
  await run.tickOpenLines(page);
  await idle(page);
  assert(await undecided(page) === 0, "a line is still undecided");
};
const confirmToOutput = async (page) => {
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await idle(page);
};
const downloadExcel = async (page, name) => {
  const download = page.waitForEvent("download", { timeout: 120000 });
  await page.locator("#sideDownloadButton").click();
  await (await download).saveAs(path.join(run.runRoot, name));
  await idle(page);
};
// Presses Confirm as staff do; a greyed button still answers the press with its reason.
const pressConfirm = async (page) => {
  await page.locator("#sideNextButton").click({ force: true });
  await page.waitForFunction((refusal) => !appIsBusy() && (state.activeSidePanel === "output" || document.body.innerText.includes(refusal)), REFUSAL, { timeout: 60000 });
  await idle(page);
};
const checkRefused = async (page, message) => {
  assert(await undecided(page) > 0, message + ": no line is undecided");
  const before = await page.evaluate(() => JSON.stringify([state.outputRows, state.downloadFile]));
  await pressConfirm(page);
  const seen = { step: await page.evaluate(() => state.activeSidePanel), output: await output(page) };
  assert(seen.step === "basis", message + ": Confirm went through with undecided lines", seen);
  same(await page.evaluate(() => JSON.stringify([state.outputRows, state.downloadFile])), before, message + ": a refused Confirm changed the quote");
};
const toDashboard = async (page) => {
  await idle(page);
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
};

try {
  await run.start(scenario);
  let page = await run.signedInPage();

  // A finished quote with its Excel: three priced lines and the two standard service rows.
  await run.buildToBasis(page);
  await decideEveryLine(page);
  await confirmToOutput(page);
  const doorRow = await page.evaluate((words) => state.outputRows.findIndex((row) => row.description === words), DOOR);
  assert(doorRow >= 0, "Output has no row for the line outside the pricing reference");
  await page.locator(`tr[data-output-row="${doorRow}"] [data-output-edit-field="unit_price_override"][data-output-denomination="quote"]`).click();
  const editor = page.locator("[data-output-editor-field]").first();
  await editor.fill("380.50");
  await editor.press("Enter");
  await idle(page);
  await downloadExcel(page, "finished.xlsx");
  const quoteId = await page.evaluate(() => state.quoteSessionId);
  const finished = await output(page);
  assert(finished.length === 5 && finished.some((row) => row.includes("380.50")), "the quote did not finish with its five rows", finished);
  result.finished = finished;

  // Re-Analyse, decide the Floors block only, press Confirm: refused, with the Excel still on the quote.
  await run.openPanel(page, "basis");
  await page.evaluate(() => { window.snapshotBefore = state.originalAnalysisSnapshot; });
  await page.locator("#analyseAgainButton").click();
  await page.locator("#analysisConfirmStartButton").click();
  await page.waitForFunction(() => state.originalAnalysisSnapshot && state.originalAnalysisSnapshot !== window.snapshotBefore && !appIsBusy(), null, { timeout: 90000 });
  await run.basisReady(page);
  await idle(page);
  await page.locator('#basisReviewSurface [data-basis-section="synthetic-floors"][data-basis-section-action="Include"]').first().click();
  await idle(page);
  assert(await page.evaluate(() => Boolean(state.downloadFile)), "the quote lost its Excel before Confirm");
  await checkRefused(page, "after Re-Analyse");
  result.refusedAfterReAnalyse = { undecided: await undecided(page) };

  // Once every line is decided, Confirm goes through and Output holds every line again.
  await decideEveryLine(page);
  await confirmToOutput(page);
  same(await output(page), finished, "Output after Re-Analyse does not hold every decided line");
  await downloadExcel(page, "re-analysed.xlsx");
  await page.context().close();

  // The same finished quote as an older one may be saved: confirmed, with lines that look undecided.
  const record = await run.record(quoteId);
  const draft = record.draft_state;
  assert(draft.basisConfirmed === true && draft.outputRows.length === finished.length, "the finished quote was not saved as confirmed", draft.basisConfirmed);
  for (const section of draft.quoteBasisSections) {
    for (const line of section.lines) {
      if (line.id === "door") line.custom_confirmed = false;
      if (line.id !== "spotlight") continue;
      line.tag = "Confirm";
      draft.quoteBasis[section.id] = draft.quoteBasis[section.id].replace(/^Include:/, "Confirm:");
    }
  }
  await fs.writeFile(run.recordPath(quoteId), JSON.stringify(record, null, 2));
  await run.restartServer();
  page = await run.signedInPage();
  await run.openDashboardQuote(page, quoteId);
  const older = { step: await page.evaluate(() => state.activeSidePanel), undecided: await undecided(page), steps: [] };
  assert(older.step === "output" && older.undecided === 2, "the older quote did not open at Output with two lines that look undecided", older);
  same(await output(page), finished, "the older quote does not show its saved rows");
  for (const step of ["images", "customer", "quote_company", "basis", "output"]) {
    await run.openPanel(page, step);
    older.steps.push(step);
  }
  same(await output(page), finished, "moving between steps changed the older quote's rows");
  // Confirm would leave those two lines out of its Output, so it is refused and the saved rows stay.
  await run.openPanel(page, "basis");
  await checkRefused(page, "on the older quote");

  // Its copy opens at Customer and gets its prices from Confirm, so its undecided lines are decided first; then
  // Output holds every row.
  await toDashboard(page);
  await page.locator(`#dashboardSessionsList [data-quote-session-id="${quoteId}"]`).click();
  await page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="duplicate-session"]').click();
  await page.waitForFunction((id) => !appIsBusy() && !state.quoteSessionRestoreBusy && state.activeAppView === "dashboard"
    && state.dashboardActiveSessionId && state.dashboardActiveSessionId !== id, quoteId, { timeout: 90000 });
  await run.openDashboardQuote(page, await page.evaluate(() => state.dashboardActiveSessionId));
  assert(await page.evaluate(() => state.activeSidePanel) === "customer", "the older quote's copy did not open at Customer");
  for (const step of ["quote_company", "basis"]) {
    await page.locator("#sideNextButton").click();
    await page.waitForFunction((name) => state.activeSidePanel === name && !appIsBusy(), step, { timeout: 60000 });
    await idle(page);
  }
  await checkRefused(page, "on the older quote's copy");
  await decideEveryLine(page);
  await confirmToOutput(page);
  result.copy = await output(page);
  same(result.copy, finished, "the older quote's copy does not hold its source's rows and prices");

  // An Output edit and a new Excel on the older quote need no Confirm.
  await toDashboard(page);
  await run.openDashboardQuote(page, quoteId);
  const carpet = finished.findIndex((row) => row.includes("carpet"));
  await page.locator(`tr[data-output-row="${carpet}"] [data-output-edit-field="quantity"]`).click();
  const quantity = page.locator("[data-output-editor-field]").first();
  await quantity.fill("40");
  await quantity.press("Enter");
  await idle(page);
  await downloadExcel(page, "older.xlsx");
  older.edited = await output(page);
  assert(older.edited.length === finished.length && older.edited[carpet].includes("576.00"), "the older quote was not edited and generated with every row", older.edited);
  result.older = older;
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
