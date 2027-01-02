// Confirm is refused while any line is undecided, also on a quote that already has an Excel (#569): Re-Analyse puts
// the lines back to Confirm, and a Confirm with only some decided would leave the others out of Output and the next
// Excel. A finished quote still opens, moves between steps, duplicates and generates as before. An older one whose saved
// lines look undecided does too, and it and its copy open at Quote Basis, where those lines are (#334). The server refuses such a Confirm too (#334), so a page opened before an update,
// which lacks the page's own check, cannot drop a line. Synthetic data, loopback only, no paid AI.
// A line whose words hold a tag twice is read once: the card, its count, Output and the Excel agree on it, and X and the tick change it (#334).
// Run one part: node scripts/playwright-confirm-undecided-lines.mjs reanalysed|older|unfinished.
import { SyntheticQuoteRun, assert, duplicateQuote } from "./lib/synthetic-quote-run.mjs";
import { QuoteFlow } from "./lib/quote-flow-steps.mjs";
import fs from "node:fs/promises";
import path from "node:path";

const part = ["reanalysed", "older", "unfinished"].find((name) => name === process.argv[2]);
assert(part, "say which part to run: reanalysed, older or unfinished");
const run = new SyntheticQuoteRun("confirm-undecided-lines-" + part);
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
  await page.waitForFunction((refusal) => !appIsBusy() && (state.activeSidePanel !== "basis" || document.body.innerText.includes(refusal)), REFUSAL, { timeout: 60000 });
  await idle(page);
};
// The step message as staff see it: its words, and whether it is on screen and not covered.
const saidOnScreen = (page) => page.evaluate(() => {
  const box = document.querySelector("#stepMessagePopup");
  const rect = box.getBoundingClientRect();
  return { step: state.activeSidePanel, text: box.querySelector("#stepMessagePopupMessages").innerText.replace(/\s+/g, " ").trim(),
    onScreen: box.checkVisibility({ opacityProperty: true, visibilityProperty: true }) && rect.top >= 0 && rect.left >= 0
      && rect.bottom <= innerHeight && rect.right <= innerWidth
      && box.contains(document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2)) };
});
const SAID = { step: "basis", text: "Rows need a decision. " + REFUSAL + " Code: NEEDS_INPUT.", onScreen: true };
// Refused by the page's own check, with the reason on screen on the first press and on the second one straight after
// it (PR 571 G2 L1), and the quote unchanged.
const checkRefused = async (page, message) => {
  assert(await undecided(page) > 0, message + ": no line is undecided");
  const before = await page.evaluate(() => JSON.stringify([state.outputRows, state.downloadFile]));
  for (const press of ["first", "second"]) {
    await pressConfirm(page);
    const seen = { step: await page.evaluate(() => state.activeSidePanel), output: await output(page) };
    assert(seen.step === "basis", message + ": Confirm went through with undecided lines on the " + press + " press", seen);
    same(await saidOnScreen(page), SAID, message + ": the " + press + " press does not say why on screen");
  }
  same(await page.evaluate(() => JSON.stringify([state.outputRows, state.downloadFile])), before, message + ": a refused Confirm changed the quote");
};
// A page whose own check lets every Confirm through, so the server decides. One opened "before the update" it does not know
// the server's reason either: it shows its message for a quote it can no longer save to.
const pageWithoutItsCheck = async ({ beforeTheUpdate }) => {
  const change = (source, from, to) => {
    assert(source.includes(from), "app.js no longer holds " + from);
    return source.replaceAll(from, to);
  };
  const check = "function basisConfirmBlockReason(sections = state.quoteBasisSections) {";
  let source = change(await fs.readFile("webapp/static/app.js", "utf8"), check, check + ' if (!quoteCommercialReviewRequired()) return "";');
  if (beforeTheUpdate) source = change(source, "basis_undecided", "not_known_yet");
  const page = await run.signedInPage();
  await page.route(/\/static\/app\.js/, (route) => route.fulfill({ contentType: "text/javascript", body: source }));
  await page.reload();
  await page.locator("#newQuoteButton").waitFor({ state: "visible", timeout: 30000 });
  return page;
};
const SAVE = "/api/quote-sessions";
const PRICES = "/api/quote-sessions/pricing-selections";
// The saved quote to the byte; asking for a ticked line's price saves the work first, so there without the save's stamps.
const savedQuote = async (quoteId, refusedCall) => {
  if (refusedCall === SAVE) return fs.readFile(run.recordPath(quoteId), "utf8");
  const { updated_at, draft_state: { savedAt, outputRevision, ...draft }, ...record } = await run.record(quoteId);
  return { ...record, draft };
};
// Presses Confirm on such a page and returns the text it then shows; the call that is refused must be the one the case
// is about, and it must leave the saved quote as it was.
const confirmRefusedByServer = async (page, quoteId, message, refusedCall = SAVE) => {
  await run.openPanel(page, "basis");
  await idle(page);
  assert(await undecided(page) > 0, message + ": no line is undecided");
  const saved = await savedQuote(quoteId, refusedCall);
  const answer = page.waitForResponse((response) => response.request().method() === "POST" && response.status() === 409, { timeout: 60000 });
  await page.locator("#sideNextButton").click({ force: true });
  const refused = await answer;
  const body = await refused.json();
  await page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
  same(new URL(refused.url()).pathname, refusedCall, message + ": another call was refused");
  same(body.errors, [REFUSAL], message + ": the server gave another reason");
  same(await savedQuote(quoteId, refusedCall), saved, message + ": a refused Confirm changed the saved quote");
  return page.evaluate(() => document.body.innerText);
};
// A page that knows the server's reason says it on screen with its code on every press, the third after the X.
const saysWhyOnEveryPress = async (page, quoteId, message, refusedCall = SAVE) => {
  for (const press of ["first", "second", "third, after the X"]) {
    if (press.startsWith("third")) await page.locator("#stepMessagePopupClose").click();
    await confirmRefusedByServer(page, quoteId, message, refusedCall);
    same(await saidOnScreen(page), SAID, message + ": the " + press + " press does not say why on screen");
  }
};
const toDashboard = async (page) => {
  await idle(page);
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
};

// A finished quote with its Excel: three priced lines and the two standard service rows.
async function finishedQuote() {
  const page = await run.signedInPage();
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
  return { page, quoteId, finished };
}

async function reanalysed() {
  let { page, quoteId, finished } = await finishedQuote();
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
  await page.context().close();

  // The same quote in a page opened before the update: the server refuses, nothing is saved and staff are told to
  // reopen it.
  page = await pageWithoutItsCheck({ beforeTheUpdate: true });
  await run.openDashboardQuote(page, quoteId);
  assert((await confirmRefusedByServer(page, quoteId, "before the update")).includes("Quote not saved"), "a page opened before the update did not stop");
  await page.context().close();
  // A page that knows the reason says it and can go on: the same page then decides the lines and confirms.
  page = await pageWithoutItsCheck({ beforeTheUpdate: false });
  await run.openDashboardQuote(page, quoteId);
  await saysWhyOnEveryPress(page, quoteId, "after the update");
  assert(!(await page.evaluate(() => document.body.innerText)).includes("Quote not saved"), "the page that knows the reason asked to reopen the quote");

  // Once every line is decided, Confirm goes through and Output holds every line again.
  await decideEveryLine(page);
  await confirmToOutput(page);
  same(await output(page), finished, "Output after Re-Analyse does not hold every decided line");
  await downloadExcel(page, "re-analysed.xlsx");
}

// A finished quote as an older one may be saved: confirmed, with lines that look undecided.
async function older() {
  let { page, quoteId, finished } = await finishedQuote();
  await page.context().close();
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
  const asSaved = await fs.readFile(run.recordPath(quoteId), "utf8");
  await run.restartServer();
  page = await run.signedInPage();
  await run.openDashboardQuote(page, quoteId);
  const seen = { step: await page.evaluate(() => state.activeSidePanel), undecided: await undecided(page), steps: [] };
  assert(seen.step === "basis" && seen.undecided === 2, "the older quote did not open at Quote Basis with two lines that look undecided", seen);
  assert(await page.evaluate(() => Boolean(state.downloadFile)), "the older quote lost its Excel");
  // Output is one press away. A refresh keeps the step staff are on.
  await run.openPanel(page, "output");
  same(await output(page), finished, "the older quote does not show its saved rows");
  for (const step of ["output", "basis"]) {
    await run.openPanel(page, step);
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && state.activeAppView === "quote" && !appIsBusy(), null, { timeout: 30000 });
    assert(await page.evaluate(() => state.activeSidePanel) === step, "a refresh moved the older quote from " + step);
  }
  for (const step of ["images", "basis", "customer", "quote_company", "output"]) {
    await run.openPanel(page, step);
    seen.steps.push(step);
  }
  same(await output(page), finished, "moving between steps changed the older quote's rows");
  await idle(page);
  same(await fs.readFile(run.recordPath(quoteId), "utf8"), asSaved, "opening the older quote and reading its steps changed what is saved");
  // Confirm would leave those two lines out of its Output, so it is refused and the saved rows stay.
  await run.openPanel(page, "basis");
  await checkRefused(page, "on the older quote");
  // Nor can a page without the check replace its saved Output with fewer rows.
  // A page that stays open after the refusal saves the quote as not confirmed, so the saved quote is put back for the next steps.
  const confirmed = await fs.readFile(run.recordPath(quoteId));
  for (const beforeTheUpdate of [true, false]) {
    const other = await pageWithoutItsCheck({ beforeTheUpdate });
    await run.openDashboardQuote(other, quoteId);
    if (beforeTheUpdate) {
      const shown = await confirmRefusedByServer(other, quoteId, "on the older quote, before the update");
      assert(shown.includes("Quote not saved"), "the refusal was not shown on the older quote", shown.slice(0, 2000));
    } else await saysWhyOnEveryPress(other, quoteId, "on the older quote, after the update");
    await other.context().close();
  }
  await fs.writeFile(run.recordPath(quoteId), confirmed);

  // Its copy opens by itself, at Quote Basis too, and has every row in Output: the decided ones priced for the copy, the undecided
  // catalogue one asking for its price.
  await toDashboard(page);
  const copy = await duplicateQuote(page, quoteId);
  assert(copy.view === "quote" && copy.step === "basis" && await undecided(page) === 2, "the older quote's copy did not open at Quote Basis", copy);
  await run.openDashboardQuote(page, copy.id);
  assert(await page.evaluate(() => state.activeSidePanel) === "basis" && await undecided(page) === 2, "Modify quote did not open the copy at Quote Basis");
  await run.openPanel(page, "output");
  result.copy = await output(page);
  const spotlight = finished.findIndex((row) => row.includes("spotlight"));
  same(result.copy.filter((_, index) => index !== spotlight), finished.filter((_, index) => index !== spotlight), "the older quote's copy does not hold its source's rows and prices");
  assert(result.copy[spotlight].includes("spotlight") && result.copy[spotlight].includes("???"), "the copy's undecided line does not ask for its price", result.copy);

  // An Output edit and a new Excel on the older quote need no Confirm.
  await toDashboard(page);
  await run.openDashboardQuote(page, quoteId);
  await run.openPanel(page, "output");
  const carpet = finished.findIndex((row) => row.includes("carpet"));
  await page.locator(`tr[data-output-row="${carpet}"] [data-output-edit-field="quantity"]`).click();
  const quantity = page.locator("[data-output-editor-field]").first();
  await quantity.fill("40");
  await quantity.press("Enter");
  await idle(page);
  await downloadExcel(page, "older.xlsx");
  seen.edited = await output(page);
  assert(seen.edited.length === finished.length && seen.edited[carpet].includes("576.00"), "the older quote was not edited and generated with every row", seen.edited);
  result.older = seen;
  await page.context().close();
}

async function unfinished() {
  // An old quote saved as plain text, without sections, with a rare line break (U+2028) inside a ticked line: the page
  // shows nothing to decide, so the server takes the Confirm too (#334).
  let page = await run.signedInPage();
  await run.buildToBasis(page);
  await toDashboard(page);
  const textId = await page.evaluate(() => state.quoteSessionId);
  await page.context().close();
  const text = await run.record(textId);
  text.draft_state.quoteBasisSections = [];
  text.draft_state.quoteBasis = { platform: "Include: sqm synthetic carpet tile\u2028Confirm: with its edge trim" };
  await fs.writeFile(run.recordPath(textId), JSON.stringify(text, null, 2));
  await run.restartServer();
  page = await run.signedInPage();
  await run.openDashboardQuote(page, textId);
  result.text = await page.evaluate(() => ({ step: state.activeSidePanel, undecided: unresolvedConfirmLines(),
    sections: state.quoteBasisSections.length, blocked: basisConfirmBlockReason() }));
  same(result.text, { step: "basis", undecided: [], sections: 0, blocked: "" }, "the quote saved as text does not open with nothing to decide");
  await confirmToOutput(page);
  result.text.output = await output(page);
  assert((await run.record(textId)).draft_state.basisConfirmed === true, "the Confirm of the quote saved as text was not saved");
  await page.context().close();

  // The finished quote saved as text, with words that start with a tag themselves: it opens where Confirm's own reading of
  // the line says, at Output with nothing to decide and at Quote Basis with a line that waits.
  result.taggedWords = [];
  for (const [platform, step, waiting] of [["Include: Extra: power socket", "output", 0], ["Custom: Include: spare lamp", "basis", 1]]) {
    const tagged = await run.record(textId);
    tagged.draft_state.quoteBasisSections = [];
    tagged.draft_state.quoteBasis = { platform };
    await fs.writeFile(run.recordPath(textId), JSON.stringify(tagged, null, 2));
    await run.restartServer();
    page = await run.signedInPage();
    await run.openDashboardQuote(page, textId);
    const seen = { platform, step: await page.evaluate(() => state.activeSidePanel), waiting: await undecided(page) };
    result.taggedWords.push(seen);
    same(seen, { platform, step, waiting }, "a quote saved as text opens at the wrong step when a line's words start with a tag");
    await page.context().close();
  }

  // A new quote that was never confirmed, with a line saved as left out and then ticked back in: Confirm asks for that
  // line's price first, and it is that call the server refuses.
  page = await pageWithoutItsCheck({ beforeTheUpdate: false });
  await run.buildToBasis(page);
  await run.tag(page, "carpet", "Exclude");
  await run.openPanel(page, "images");
  await idle(page);
  await run.openPanel(page, "basis");
  await run.tag(page, "carpet", "Include");
  await saysWhyOnEveryPress(page, await page.evaluate(() => state.quoteSessionId), "asking for prices", PRICES);
  await page.context().close();
  await tagged();
}

// Saved lines whose words hold a tag twice: the first tag is the decision, the rest are the line's words. The two ticked
// ones get their rows in Output and in the Excel, the one left out gets none.
async function tagged() {
  let page = await run.signedInPage();
  await run.buildToBasis(page);
  await decideEveryLine(page);
  await toDashboard(page);
  const quoteId = await page.evaluate(() => state.quoteSessionId);
  await page.context().close();
  const record = await run.record(quoteId);
  const words = { carpet: "Include: Note: sqm synthetic carpet tile", door: "Include: Extra: " + DOOR, spotlight: "Exclude: Include: nos. synthetic spotlight 6 inch" };
  for (const line of record.draft_state.quoteBasisSections.flatMap((section) => section.lines)) {
    if (words[line.id]) Object.assign(line, { tag: "Include", text: words[line.id], custom_pricing: false, custom_confirmed: false });
  }
  record.draft_state.quoteBasis = {};
  await fs.writeFile(run.recordPath(quoteId), JSON.stringify(record, null, 2));
  await run.restartServer();
  page = await run.signedInPage();
  await run.openDashboardQuote(page, quoteId);
  await run.openPanel(page, "basis");
  const card = await page.evaluate(() => ({
    counts: [...document.querySelectorAll("#basisReviewSurface .pricing-reference-line-count")].map((count) => count.innerText.replace(/\s+/g, " ").trim()),
    lines: Object.fromEntries(basisSections().flatMap((section) => section.lines).map((line) => [line.id, [line.tag, line.text]])),
  }));
  result.tagged = { card };
  same([card.lines.door, card.lines.spotlight], [["Include", "Extra: " + DOOR], ["Exclude", "Include: nos. synthetic spotlight 6 inch"]], "the lines are not read by their first tag");
  same(card.counts, ["5 review lines", "4 output lines"], "the card does not count the lines it shows");
  await confirmToOutput(page);
  const rowIds = await page.evaluate(() => state.outputRows.map((row) => row.source_basis_line_id));
  result.tagged.rows = await output(page);
  same(rowIds.filter((id) => words[id]), ["carpet", "door"], "Output does not hold a row for the ticked lines alone");
  assert(rowIds.length === 4 && result.tagged.rows.some((row) => row.includes(DOOR)), "Output does not show the rows the card counted", result.tagged.rows);
  const flow = new QuoteFlow(run, page);
  await page.locator(`tr[data-output-row="${rowIds.indexOf("door")}"] [data-output-edit-field="unit_price_override"][data-output-denomination="quote"]`).click();
  const editor = page.locator("[data-output-editor-field]").first();
  await editor.fill("380.50");
  await editor.press("Enter");
  await idle(page);
  await flow.checkExcelIsOutput(await flow.excel());

  // X and the tick decide such a line too, and still do after a reload: its words are saved without the tag.
  await run.openPanel(page, "basis");
  await (await run.basisControl(page, "carpet", '.basis-line-tag-button[data-basis-tag="Exclude"]')).click();
  await idle(page);
  await tickLine(page, "spotlight");
  await page.context().close();
  page = await run.signedInPage();
  await run.openDashboardQuote(page, quoteId);
  await run.openPanel(page, "basis");
  result.tagged.pressed = await page.evaluate(() => Object.fromEntries(basisSections().flatMap((section) => section.lines).map((line) => [line.id, [line.tag, line.text]])));
  same([result.tagged.pressed.carpet, result.tagged.pressed.spotlight], [["Exclude", "Note: sqm synthetic carpet tile"], ["Include", "nos. synthetic spotlight 6 inch"]],
    "X or the tick did not last on a line whose words start with a tag");
  await confirmToOutput(page);
  same((await page.evaluate(() => state.outputRows.map((row) => row.source_basis_line_id))).filter((id) => words[id]).sort(), ["door", "spotlight"],
    "Output does not follow X and the tick");
  await page.context().close();
}

try {
  await run.start(scenario);
  await { reanalysed, older, unfinished }[part]();
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
