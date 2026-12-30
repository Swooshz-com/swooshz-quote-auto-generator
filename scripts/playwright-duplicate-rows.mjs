// Duplicate rows (#446 S3) in the real UI: a fake AI reply lists one module twice. Both lines stay, each shows
// 50% AI confidence, and the Quote Basis card's Analysis Findings list says it may be a duplicate; a line that only
// shares the module but says where it stands is not flagged. The note survives reopening, a refresh while the
// analysis runs and Re-analyse, each time once. It follows its lines: X, typed quantities, a size applied from Known
// details and Reset Draft change, remove or bring back the note, and the saved draft never holds its wording.
// A Re-analyse the AI fails leaves the note as it was, still following its lines (PR 631 G2 L3). Re (words, then unit), a
// chosen possible match and a size that makes two lines alike change the notes too, and Re-analyse sends their wording.
// Synthetic data, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import fs from "node:fs/promises";
import path from "node:path";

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

// A third quote (PR 631 G2 L2): stools for Re, lanterns worded with the same words as a reference in another order, so it
// is only offered as a possible match, and two carpets that only the Known details size makes alike.
const LANTERN = { id: "synthetic-rentals-synthetic-lantern", section: "Synthetic Rentals", description: "nos. synthetic lantern, tall paper",
  unit_hint: "nos", sale_unit_price: 14 };
const FOLLOW_LINES = [
  ...["dup-stool-a", "dup-stool-b"].map((id) => ({ id, text: "nos. woven synthetic stool", quantity: 2, unit: "nos", keyword: "", section: "Synthetic Furniture" })),
  ...["dup-lantern-a", "dup-lantern-b"].map((id) => ({ id, text: "nos. tall paper synthetic lantern", quantity: 3, unit: "nos", keyword: "", section: "Synthetic Rentals" })),
  ...[36, 93].map((quantity) => ({ ...LINES[0], id: "dup-floor-" + quantity, text: "sqm synthetic carpet tile", quantity })),
];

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
// The notes shown now start with these words, in this order, and the saved draft holds no note wording to go stale. Once a
// Known details size is applied, one more note comes last: the carpets it resized, as this script has no other line in sqm.
const RESIZED = /^(This line was|These lines were) read as the whole floor and set to the booth's 93 sqm, .*"\[? ?sqm synthetic carpet tile/;
const follows = async (page, stage, expected, sized = false) => {
  await saved(page);
  const all = await notes(page);
  const shown = sized ? all.slice(0, -1) : all;
  assert(!sized || RESIZED.test(all.at(-1) || ""), stage + ": the lines the size changed are not named last", all);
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
  const shown = await notes(page);
  // Read in the page as it is sent: Playwright does not give a request body this large.
  await page.evaluate(() => {
    const send = window.fetch;
    window.fetch = (url, options) => {
      if (String(url).endsWith("/api/jobs") && options?.method === "POST") {
        window.sentFindings = JSON.parse(options.body).payload.analysis_findings;
        window.fetch = send;
      }
      return send(url, options);
    };
  });
  await again.click();
  // The analysis is asked again with the notes as staff read them, never bare line ids (PR 631 G2 L2).
  const findings = await (await page.waitForFunction(() => window.sentFindings, null, { timeout: 30000 })).jsonValue();
  assert(shown.length > 0 && JSON.stringify(findings.map(({ text, confidence_pct: percent }) => (percent ? `${text} (${percent}%)` : text))) === JSON.stringify(shown),
    "Re-analyse did not send the notes as shown", { shown, findings });
  await page.waitForFunction(() => appIsBusy(), null, { timeout: 20000 }).catch(() => {});
};
// Re on one line: the reply keeps whatever it leaves out, and staff apply it.
const revise = async (page, lineId, message, replacement) => {
  await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ tag: null, quantity: null, unit: null, ...replacement }));
  const [section, index] = await page.evaluate((id) => state.quoteBasisSections.flatMap((item) => (
    (item.lines || []).flatMap((line, at) => (line.id === id ? [[item.id, at]] : []))))[0], lineId);
  await page.locator(`#basisReviewSurface [data-revise-section="${section}"][data-revise-line-index="${index}"]`).first().click();
  await page.locator("#basisChatPrompt").fill(message);
  await page.locator("#basisChatSendButton").click();
  await page.locator("#basisChatApplyButton:not([disabled])").click({ timeout: 30000 });
  await page.locator("#basisChatOverlay").waitFor({ state: "hidden", timeout: 15000 });
};
const resetDraft = async (page) => {
  await page.locator("#resetQuoteBasisButton").click();
  await page.locator("#confirmResetDraftButton").click();
  await page.locator("#resetDraftConfirmModal").waitFor({ state: "hidden", timeout: 10000 });
};
// Each browser is its own client: every change is saved, and the server takes 30 saves a minute from one (#209).
let browsers = 0;
const nextBrowser = () => run.signedInPage({ address: `198.51.100.${browsers += 1}` });
const reopenElsewhere = async (page) => {
  await saved(page);
  const sessionId = await page.evaluate(() => state.quoteSessionId);
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 20000 });
  await page.context().close();
  const other = await nextBrowser();
  await run.openDashboardQuote(other, sessionId);
  await run.openPanel(other, "basis");
  return other;
};

try {
  await run.start({ ...scenarioOf(LINES), basis_chat_reply: true }, { catalogueItems: [LANTERN] });
  let page = await nextBrowser();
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
  page = await nextBrowser();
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
  await follows(page, "Known details size applied", [carpet(2, "93 sqm"), bench], true);
  page = await reopenElsewhere(page);
  await tickBack(page, "dup-view-c");
  await follows(page, "priced line ticked back in after reopening", [carpet(3, "93 sqm"), bench], true);
  await run.tag(page, "dup-bench-a", "Exclude");
  await resetDraft(page);
  await follows(page, "reset after the size applied", [carpet(3, "93 sqm"), bench], true);
  await page.context().close();

  // Re, a chosen match and an applied size (PR 631 G2 L2).
  await run.setScenario({ ...scenarioOf(FOLLOW_LINES, STAFF_SIZE), basis_chat_reply: true });
  page = await nextBrowser();
  await run.buildToBasis(page, { knownDetails: "Booth is 93 sqm" });
  const stool = (words) => [2, words, "2 nos"];
  const lantern = [2, "tall paper synthetic lantern", "3 nos"];
  await follows(page, "carpets of two sizes", [stool("woven synthetic stool"), lantern]);
  await revise(page, "dup-stool-a", "It is blue", { text: "nos. woven synthetic stool, blue" });
  await follows(page, "Re changed one line's words", [lantern]);
  await revise(page, "dup-stool-b", "It is blue", { text: "nos. woven synthetic stool, blue" });
  await follows(page, "Re changed both lines' words alike", [stool("stool, blue"), lantern]);
  await revise(page, "dup-stool-a", "Price it per set", { text: "nos. woven synthetic stool, blue", unit: "sets" });
  await follows(page, "Re changed one line's unit", [lantern]);
  const choose = async (lineId) => (await run.basisControl(page, lineId, "[data-basis-possible-match-index]")).click();
  await choose("dup-lantern-a");
  await follows(page, "a possible match chosen on one line", []);
  await choose("dup-lantern-b");
  const chosen = [2, "[ nos. synthetic lantern, tall paper ]", "3 nos"];
  await follows(page, "the same match chosen on both", [chosen]);
  // The size makes the two carpets alike: the note is the new draft's own, not one the first analysis made.
  await page.locator('#basisReviewSurface [data-known-details-size="apply"]').click();
  await follows(page, "a size made two lines alike", [carpet(2, "93 sqm"), chosen], true);
  await resetDraft(page);
  await follows(page, "reset after a size made two lines alike", [carpet(2, "93 sqm"), stool("woven synthetic stool"), lantern], true);

  // The server's note on reference rows left out of the analysis is plain text beside the duplicate notes. The mock AI
  // replaces the step that makes it (tests/test_pricing_catalog_prompt.py), so the finished job is given one here.
  const leftOut = "2 rows of the pricing reference were left out of this analysis";
  const withLeftOut = async (route) => {
    const job = await (await route.fetch()).json();
    job.result?.analysis_findings?.unshift({ id: "pricing-reference-rows-left-out", text: leftOut });
    await route.fulfill({ json: job });
  };
  await page.route(jobStatus, withLeftOut);
  await analyseAgain(page);
  await run.basisReady(page);
  await saved(page);
  await page.unroute(jobStatus, withLeftOut);
  page = await reopenElsewhere(page);
  const beside = await notes(page);
  assert(beside.length === 5 && beside[0] === leftOut && beside.slice(1, 4).every((note) => note.startsWith("Possible duplicate: 2 lines"))
    && RESIZED.test(beside[4]),
    "the note on rows left out is not shown as plain text beside the duplicate notes after reopening", beside);
  run.finish({ note: analysed.findings[0], confidence: analysed.confidence, lifecycle });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
