// Duplicate rows (#446 S3) in the real UI: a fake AI reply lists one module twice. Both lines stay, each shows
// 50% AI confidence, and the Quote Basis card's Analysis Findings list says it may be a duplicate; a line that only
// shares the module but says where it stands is not flagged. The note survives reopening and Re-analyse shows it
// once. Synthetic data, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("duplicate-rows");
const CARPET = "synthetic-floors-synthetic-carpet-tile";
const SPOT = "synthetic-lighting-and-av-synthetic-spotlight-6-inch";
const LINES = [
  { id: "dup-view-a", text: "sqm synthetic carpet tile - grey, whole floor", quantity: 36, unit: "sqm", keyword: CARPET, section: "Synthetic Floors" },
  { id: "dup-view-b", text: "sqm synthetic carpet tile - grey, whole floor", quantity: 36, unit: "sqm", keyword: CARPET, section: "Synthetic Floors" },
  { id: "dup-spot-left", text: "nos. synthetic spotlight 6 inch - left wall", quantity: 4, unit: "nos", keyword: SPOT, section: "Synthetic Lighting And AV" },
  { id: "dup-spot-right", text: "nos. synthetic spotlight 6 inch - right wall", quantity: 4, unit: "nos", keyword: SPOT, section: "Synthetic Lighting And AV" },
];
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
const scenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [...new Set(LINES.map((line) => line.section))].map((title) => ({ id: slug(title), title,
    lines: LINES.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => (
      { id, tag: "Confirm", text, quantity, unit, confidence_pct: 90, pricing_keyword: keyword })) })),
  line_items: LINES.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} };

// What staff see: the Analysis Findings list and each line's AI confidence pill.
const seen = (page) => page.evaluate((ids) => ({
  findings: [...document.querySelectorAll("#basisReviewSurface .analysis-findings-card li")].map((item) => item.innerText.trim()),
  heading: document.querySelector("#basisReviewSurface .analysis-findings-card h4")?.innerText.trim() || "",
  confidence: Object.fromEntries(ids.map((id) => [id,
    document.querySelector(`#basisReviewSurface li[data-basis-key="${id}"] .basis-confidence-pill`)?.innerText.trim() || ""])),
  // The page adds its two standard service rows (#363) once each, beside the analysis rows.
  rows: state.lineItems.map((row) => row.source_basis_line_id).filter((id) => !id.startsWith("standard-")).sort(),
  standard: state.lineItems.map((row) => row.source_basis_line_id).filter((id) => id.startsWith("standard-")).sort(),
}), LINES.map((line) => line.id));

const check = (stage, view) => {
  assert(view.heading === "Analysis Findings", stage + ": the Analysis Findings list is not shown", view);
  assert(view.findings.length === 1, stage + ": expected one duplicate note", view.findings);
  const [note] = view.findings;
  assert(note.startsWith("Possible duplicate: 2 lines read") && note.includes("(36 sqm each)")
    && note.includes("exclude all but one") && note.endsWith("(50%)"), stage + ": the duplicate note does not read as expected", note);
  assert(view.confidence["dup-view-a"] === "50%" && view.confidence["dup-view-b"] === "50%",
    stage + ": the duplicated lines do not show 50% confidence", view.confidence);
  assert(view.confidence["dup-spot-left"] === "90%" && view.confidence["dup-spot-right"] === "90%",
    stage + ": lines that say where they stand were flagged", view.confidence);
  assert(JSON.stringify(view.rows) === JSON.stringify(LINES.map((line) => line.id).sort()),
    stage + ": a row was merged, dropped or added", view.rows);
  assert(JSON.stringify(view.standard) === JSON.stringify(["standard-project-management-fee", "standard-waste-disposal"]),
    stage + ": the standard service rows are not there once each", view.standard);
};

try {
  await run.start(scenario);
  let page = await run.signedInPage();
  await run.buildToBasis(page);
  const analysed = await seen(page);
  check("analysed", analysed);
  const sessionId = await page.evaluate(() => state.quoteSessionId);
  await page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 20000 });
  await page.context().close();
  page = await run.signedInPage();
  await run.openDashboardQuote(page, sessionId);
  await run.openPanel(page, "basis");
  check("reopened in another browser", await seen(page));
  await page.locator("#analyseAgainButton").click();
  const again = page.locator("#analysisConfirmStartButton");
  await again.waitFor({ state: "visible", timeout: 10000 });
  await again.click();
  await page.waitForFunction(() => appIsBusy(), null, { timeout: 20000 }).catch(() => {});
  await run.basisReady(page);
  check("analysed again", await seen(page));
  run.finish({ note: analysed.findings[0], confidence: analysed.confidence });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
