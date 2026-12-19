// Duplicate rows (#446 S3) in the real UI: a fake AI reply lists one module twice. Both lines stay, each shows
// 50% AI confidence, and the Quote Basis card's Analysis Findings list says it may be a duplicate; a line that only
// shares the module but says where it stands is not flagged. The note survives reopening, a refresh while the
// analysis runs and Re-analyse, each time once. It follows its lines: X, typed quantities, a size applied from Known
// details and Reset Draft change, remove or bring back the note, and the saved draft never holds its wording.
// A Re-analyse the AI fails leaves the note as it was, still following its lines (PR 631 G2 L3).
// Synthetic data, loopback only, no paid AI.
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
const scenarioOf = (lines, project) => ({ raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6, ...project },
  quote_basis_sections: [...new Set(lines.map((line) => line.section))].map((title) => ({ id: slug(title), title,
    lines: lines.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => (
      { id, tag: "Confirm", text, quantity, unit, confidence_pct: 90, ...(keyword ? { pricing_keyword: keyword } : {}) })) })),
  line_items: lines.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} });
// A second quote: a Known details size the AI read, a priced carpet three times, and one unlisted bench worded two ways.
const SIZED_LINES = [
  ...["dup-view-a", "dup-view-b", "dup-view-c"].map((id) => ({ ...LINES[0], id, text: "sqm synthetic carpet tile" })),
  { id: "dup-bench-a", text: "nos. curved synthetic bench - white", quantity: 2, unit: "nos", keyword: "", section: "Synthetic Furniture" },
  { id: "dup-bench-b", text: "nos. curved synthetic bench, White", quantity: 2, unit: "nos", keyword: "", section: "Synthetic Furniture" },
];
const STAFF_SIZE = { staff_booth_size: { booth_width: null, booth_depth: null, booth_area_sqm: 93, stated: "clear" } };

const notes = (page) => page.evaluate(() => [...document.querySelectorAll("#basisReviewSurface .analysis-findings-card li")]
  .map((item) => item.innerText.trim()));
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

const saved = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
const lifecycle = {};
// The notes shown now start with these words, in this order, and the saved draft holds no note wording to go stale.
const follows = async (page, stage, expected) => {
  await saved(page);
  const shown = await notes(page);
  lifecycle[stage] = shown.map((note) => note.slice(0, note.indexOf(" If they are one item")));
  assert(shown.length === expected.length && expected.every(([count, words, measure], index) => (
    shown[index].startsWith(`Possible duplicate: ${count} lines read "`) && shown[index].includes(words) && shown[index].includes(`(${measure} each).`))),
  stage + ": the duplicate notes do not follow their lines", shown);
  const draft = (await run.record(await page.evaluate(() => state.quoteSessionId))).draft_state;
  assert(!JSON.stringify(draft).includes("Possible duplicate"), stage + ": the saved draft holds a note's wording", draft.analysisFindings);
};
const tickBack = async (page, lineId) => (
  (await run.basisControl(page, lineId, ':is([data-basis-tag="Include"], [data-basis-tag="Custom"])')).click());
const typeQuantity = async (page, lineId, value) => {
  await (await run.basisControl(page, lineId, "[data-basis-quantity-edit]")).click();
  const input = page.locator("#basisReviewSurface .basis-quantity-input");
  await input.fill(value);
  await input.press("Enter");
  await input.waitFor({ state: "detached", timeout: 10000 });
};
const analyseAgain = async (page) => {
  await page.locator("#analyseAgainButton").click();
  const again = page.locator("#analysisConfirmStartButton");
  await again.waitFor({ state: "visible", timeout: 10000 });
  await again.click();
  await page.waitForFunction(() => appIsBusy(), null, { timeout: 20000 }).catch(() => {});
};
const resetDraft = async (page) => {
  await page.locator("#resetQuoteBasisButton").click();
  await page.locator("#confirmResetDraftButton").click();
  await page.locator("#resetDraftConfirmModal").waitFor({ state: "hidden", timeout: 10000 });
};
const reopenElsewhere = async (page) => {
  await saved(page);
  const sessionId = await page.evaluate(() => state.quoteSessionId);
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 20000 });
  await page.context().close();
  const other = await run.signedInPage();
  await run.openDashboardQuote(other, sessionId);
  await run.openPanel(other, "basis");
  return other;
};

try {
  await run.start(scenarioOf(LINES));
  let page = await run.signedInPage();
  await run.buildToBasis(page);
  const analysed = await seen(page);
  check("analysed", analysed);
  page = await reopenElsewhere(page);
  check("reopened in another browser", await seen(page));
  await analyseAgain(page);
  await run.basisReady(page);
  check("analysed again", await seen(page));

  // The finished job answers as the server's own starter draft does when the AI fails, which the mock AI never gives. Its
  // findings are the starter draft's, not this quote's.
  const jobStatus = (url) => /^\/api\/jobs\/[^/]+$/.test(url.pathname);
  const refused = async (route) => {
    const job = await (await route.fetch()).json();
    if (job.result) Object.assign(job.result, { source: "local", ai_failed: true, error_reference: "ERR-0000ABCD", analysis_findings: [{ text: "Synthetic starter draft finding", confidence_pct: 40 }] });
    await route.fulfill({ json: job });
  };
  await page.route(jobStatus, refused);
  await analyseAgain(page);
  await page.locator("#stepMessagePopup").getByText("Reference: ERR-0000ABCD.").waitFor({ state: "visible", timeout: 60000 });
  await saved(page);
  await page.unroute(jobStatus, refused);
  check("a Re-analyse that failed", await seen(page));
  await page.locator("#stepMessagePopupClose").click();

  // The note follows its lines (PR 534 G2 L1).
  const carpet = (count, measure) => [count, "carpet tile", measure];
  await run.tag(page, "dup-view-b", "Exclude");
  await follows(page, "one of two excluded", []);
  page = await reopenElsewhere(page);
  await follows(page, "reopened with one excluded", []);
  await tickBack(page, "dup-view-b");
  await follows(page, "ticked back in", [carpet(2, "36 sqm")]);
  await typeQuantity(page, "dup-view-a", "40");
  await follows(page, "one quantity changed", []);
  await typeQuantity(page, "dup-view-b", "40");
  await follows(page, "both quantities changed alike", [carpet(2, "40 sqm")]);
  await run.tag(page, "dup-view-b", "Exclude");
  await resetDraft(page);
  await follows(page, "reset to the original analysis", [carpet(2, "36 sqm")]);
  check("reset to the original analysis", await seen(page));
  await page.context().close();

  // The page is refreshed before the finished analysis reaches it, then a Known details size is applied.
  await run.setScenario(scenarioOf(SIZED_LINES, STAFF_SIZE));
  page = await run.signedInPage();
  await run.buildToBasis(page, { knownDetails: "Booth is 93 sqm", startAnalysis: false });
  const held = (url) => /^\/api\/jobs\/[^/]+$/.test(url.pathname);
  await page.route(held, () => {});
  await page.locator("#analysisConfirmStartButton").click();
  await page.waitForFunction(() => state.activeJob?.type === "draft" && state.activeJob.id, null, { timeout: 30000 });
  await page.waitForFunction(() => !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
  await page.unroute(held);
  await page.reload();
  await run.basisReady(page);
  const bench = [2, "curved synthetic bench", "2 nos"];
  await follows(page, "refreshed while the analysis ran", [carpet(3, "36 sqm"), bench]);
  await run.tag(page, "dup-view-c", "Exclude");
  await follows(page, "one of three excluded", [carpet(2, "36 sqm"), bench]);
  await page.locator('#basisReviewSurface [data-known-details-size="apply"]').click();
  await follows(page, "Known details size applied", [carpet(2, "93 sqm"), bench]);
  page = await reopenElsewhere(page);
  await tickBack(page, "dup-view-c");
  await follows(page, "priced line ticked back in after reopening", [carpet(3, "93 sqm"), bench]);
  await run.tag(page, "dup-bench-a", "Exclude");
  await resetDraft(page);
  await follows(page, "reset after the size applied", [carpet(3, "93 sqm"), bench]);
  run.finish({ note: analysed.findings[0], confidence: analysed.confidence, lifecycle });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
