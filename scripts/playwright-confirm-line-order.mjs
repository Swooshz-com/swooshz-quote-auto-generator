// Confirm goes to the first undecided line as staff read Quote Basis, top to bottom (#569): through Matched, then
// Review, then Unmatched, also when a section's lines are split between them. A successful Re-Analyse returns every
// line to Confirm, the two standard service rows included; one that fails changes nothing, and one picked up after a
// refresh ends as it does on an open page. Synthetic data, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("confirm-line-order");
const REFUSAL = "Rows need a decision. Resolve all review lines before confirming quotation basis. Code: NEEDS_INPUT.";
const PM = "standard-project-management-fee";
const WASTE = "standard-waste-disposal";
const FLOORS = "Synthetic Floors", STRUCTURES = "Synthetic Structures", LIGHTING = "Synthetic Lighting And AV";
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
// Each split section starts with a line the card shows further down, so the sections' own order is never the card's.
const lines = [
  { id: "edging", section: FLOORS, text: "Curved lounge edging with inlay", quantity: 4, unit: "nos", keyword: "" },
  { id: "finish", section: FLOORS, text: "Lounge surround to be advised", quantity: null, unit: "", keyword: "" },
  { id: "carpet", section: FLOORS, text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile" },
  { id: "door", section: STRUCTURES, text: "Storage room door with lock", quantity: 1, unit: "nos", keyword: "" },
  { id: "rail", section: STRUCTURES, text: "m length synthetic wall rail", quantity: 12, unit: "m", keyword: "synthetic-structures-synthetic-wall-rail" },
  { id: "spotlight", section: LIGHTING, text: "nos. synthetic spotlight 6 inch", quantity: 8, unit: "nos", keyword: "synthetic-lighting-and-av-synthetic-spotlight-6-inch" },
];
const AS_SHOWN = {
  Matched: ["carpet", "rail", "spotlight", PM, WASTE],
  Review: ["finish", "door"],
  Unmatched: ["edging"],
};
const TOP_TO_BOTTOM = Object.values(AS_SHOWN).flat();
const draft = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [FLOORS, STRUCTURES, LIGHTING].map((title) => ({ id: slug(title), title,
    lines: lines.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => (
      { id, tag: "Include", text, quantity, unit, confidence_pct: 95, pricing_keyword: keyword })) })),
  line_items: lines.map(({ id, section, text, quantity, unit, keyword }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
} };
const onlyAQuestion = { raw: { ...draft.raw, quote_basis_sections: [], line_items: [],
  blocking_clarification_questions: [{ id: "size", question: "Which size is the booth?", answer_type: "text", choices: [], reason: "" }] } };
const result = { visited: {} };

const same = (actual, expected, message) => assert(JSON.stringify(actual) === JSON.stringify(expected), message, { actual, expected });
const idle = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
// The card as it is on screen: each group's lines from top to bottom, with the badge each shows.
const card = (page) => page.evaluate(() => Object.fromEntries([...document.querySelectorAll("#basisReviewSurface .basis-review-grid")]
  .map((group) => [group.getAttribute("aria-label"), [...group.querySelectorAll(".basis-line-row")]
    .sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top)
    .map((row) => [row.dataset.basisKey, row.querySelector(".basis-line-pill").innerText.trim()])])));
// Project management fee, then Waste disposal: the decision on the line and the one that is saved.
const standardTags = (page) => page.evaluate((ids) => {
  const shown = state.quoteBasisSections.flatMap((section) => section.lines || []);
  return ids.map((id) => [normalizeBasisTag(shown.find((line) => line.id === id)?.tag), standardServiceDecisionsForSave().standardServiceRows[id]]);
}, [PM, WASTE]);
const UNDECIDED = [["Confirm", "Confirm"], ["Confirm", "Confirm"]];
const DECIDED = [["Include", "Include"], ["Exclude", "Exclude"]];
const checkAllUndecided = async (page, when) => {
  const shown = await card(page);
  same(Object.fromEntries(Object.entries(shown).map(([group, rows]) => [group, rows.map(([id]) => id)])), AS_SHOWN,
    when + ": the card does not show the lines in the groups this check needs");
  same(Object.values(shown).flat().filter(([, badge]) => !["Confirm", "AI Confirm"].includes(badge)), [], when + ": a line is already decided");
  same(await standardTags(page), UNDECIDED, when + ": a standard service row is already decided");
};
// Presses Confirm and returns the line it marks, once that line has scrolled into view.
const pressConfirm = async (page) => {
  await page.evaluate(() => {
    window.markedLines = [];
    window.markedLinesObserver?.disconnect();
    window.markedLinesObserver = new MutationObserver((changes) => changes.forEach(({ target }) => {
      if (target.matches(".basis-line-row.is-attention")) window.markedLines.push(target.dataset.basisKey);
    }));
    window.markedLinesObserver.observe(document.querySelector("#basisReviewSurface"), { subtree: true, attributes: true, attributeFilter: ["class"] });
  });
  await page.locator("#sideNextButton").click({ force: true }); // greyed, but it answers a press
  await page.waitForFunction(() => window.markedLines.length > 0, null, { timeout: 30000 });
  const marked = [...new Set(await page.evaluate(() => window.markedLines))];
  assert(marked.length === 1, "one Confirm marked several lines", marked);
  await page.waitForFunction((id) => {
    const box = document.querySelector(`#basisReviewSurface .basis-line-row[data-basis-key="${id}"]`).getBoundingClientRect();
    return box.top >= 0 && box.bottom <= window.innerHeight;
  }, marked[0], { timeout: 30000 });
  same((await page.locator("#stepMessagePopup").innerText()).replace(/\s+/g, " ").trim(), REFUSAL, "Confirm does not say why it stopped");
  assert(await page.evaluate(() => state.activeSidePanel === "basis"), "Confirm left Quote Basis with lines undecided");
  return marked[0];
};
const decide = async (page, id) => {
  // A line with no quantity is left out; the others go in.
  const choice = id === "finish" ? '[data-basis-tag="Exclude"]' : '[data-basis-tag="Include"], [data-basis-tag="Custom"]';
  await (await run.basisControl(page, id, `.basis-line-tag-button:is(${choice})`)).click();
  await page.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
};
// Presses Confirm, decides the line it went to and goes on until every line is decided.
const walk = async (page, expected, when) => {
  const visited = [];
  for (const id of expected) {
    visited.push(await pressConfirm(page));
    // Pressed again with nothing decided, it goes to the same line.
    if (id === expected[0]) visited.push(await pressConfirm(page));
    if (visited.at(-1) !== id) break;
    await decide(page, id);
  }
  same(visited, [expected[0], ...expected], when + ": Confirm did not go to each first undecided line from top to bottom");
  result.visited[when] = visited;
};
const confirmToOutput = async (page) => {
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await idle(page);
};
const startReAnalyse = async (page) => {
  await run.openPanel(page, "basis");
  await page.evaluate(() => { window.snapshotBefore = state.originalAnalysisSnapshot; });
  await page.locator("#analyseAgainButton").click();
  await page.locator("#analysisConfirmStartButton").click();
};
const reload = async (page) => {
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !state.quoteSessionRestoreBusy, null, { timeout: 60000 });
};

try {
  await run.start(draft);
  let page = await run.signedInPage();

  // A new quote: every press goes to the next line down, then Confirm goes through.
  await run.buildToBasis(page);
  await idle(page);
  await checkAllUndecided(page, "new quote");
  await walk(page, TOP_TO_BOTTOM, "new quote");
  await confirmToOutput(page);

  // Re-Analyse puts every line back to Confirm. Lines decided out of order are passed; the rest come top to bottom.
  await startReAnalyse(page);
  await page.waitForFunction(() => state.originalAnalysisSnapshot !== window.snapshotBefore && !appIsBusy(), null, { timeout: 90000 });
  await run.basisReady(page);
  await idle(page);
  await checkAllUndecided(page, "after Re-Analyse");
  for (const id of ["spotlight", "carpet", "finish"]) await decide(page, id);
  await walk(page, ["rail", PM, WASTE, "door", "edging"], "after Re-Analyse");
  await run.tag(page, WASTE, "Exclude");
  await confirmToOutput(page);

  // A copy keeps the decisions of the quote it came from.
  const quoteId = await page.evaluate(() => state.quoteSessionId);
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  await page.locator(`#dashboardSessionsList [data-quote-session-id="${quoteId}"]`).click();
  await page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="duplicate-session"]').click();
  await page.waitForFunction((id) => !appIsBusy() && !state.quoteSessionRestoreBusy && state.activeAppView === "dashboard"
    && state.dashboardActiveSessionId && state.dashboardActiveSessionId !== id, quoteId, { timeout: 90000 });
  await run.openDashboardQuote(page, await page.evaluate(() => state.dashboardActiveSessionId));
  same(await standardTags(page), DECIDED, "the copy does not hold its source's decisions on the standard service rows");
  await page.context().close();

  // An analysis that fails, or comes back with only a question, changes no decision: not on the page, not after a refresh.
  page = await run.signedInPage();
  await run.openDashboardQuote(page, quoteId);
  same(await standardTags(page), DECIDED, "Modify did not reopen the decisions on the standard service rows");
  for (const [name, reply] of Object.entries({ "failed analysis": { raw: { not: "an analysis" } }, "only a question": onlyAQuestion })) {
    const before = await page.evaluate(() => JSON.stringify(state.quoteBasisSections));
    await run.openPanel(page, "basis");
    const cardBefore = await card(page);
    await run.setScenario(reply);
    await startReAnalyse(page);
    await page.waitForFunction(() => state.isAnalysisRunning, null, { timeout: 30000 });
    await page.waitForFunction(() => !appIsBusy() && !document.querySelector("#stepMessagePopup").hidden, null, { timeout: 90000 });
    await idle(page);
    // The card shows the quote's lines again without a refresh (#209).
    same(await card(page), cardBefore, `${name}: the card does not show the quote as it was`);
    for (const where of ["on the page", "after a refresh"]) {
      if (where === "after a refresh") await reload(page);
      same(await standardTags(page), DECIDED, `${name}, ${where}: the standard service rows lost their decisions`);
      same(await page.evaluate(() => JSON.stringify(state.quoteBasisSections)), before, `${name}, ${where}: the lines changed`);
    }
    result[name] = "decisions kept";
  }

  // The page is refreshed while the analysis runs: picked up again, it ends as it does on an open page.
  await run.setScenario(draft);
  let stillRunning = true;
  await page.route(/\/api\/jobs\/job-/, async (route) => {
    const response = await route.fetch();
    if (!stillRunning) return route.fulfill({ response });
    return route.fulfill({ response, json: { ...await response.json(), status: "running", result: null } });
  });
  const polled = page.waitForResponse(/\/api\/jobs\/job-/, { timeout: 60000 });
  await startReAnalyse(page);
  await polled;
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => typeof state !== "undefined" && state.isAnalysisRunning && state.activeJob?.type === "draft", null, { timeout: 60000 });
  stillRunning = false;
  await page.waitForFunction(() => state.workflowStage === "basis_review" && !appIsBusy(), null, { timeout: 90000 });
  await idle(page);
  await checkAllUndecided(page, "refreshed during Re-Analyse");
  await walk(page, TOP_TO_BOTTOM, "refreshed during Re-Analyse");
  await confirmToOutput(page);
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
