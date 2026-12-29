// Duplicate Quote opens the copy at once (#445): at the step where Modify quote opens it, from the page's own copy, with its
// files sent once. What staff read when the copy's last save fails, when the page is refreshed before the copy is finished,
// when its company profile is gone, and when other work was open. Synthetic data, no paid AI.
import { FinishedQuoteChecks, DETAILS } from "./lib/finished-quote.mjs";
import { QuoteFlow } from "./lib/quote-flow-steps.mjs";
import { duplicateQuote, assert } from "./lib/synthetic-quote-run.mjs";

const NO_FILES = "Quote copied. The copy has the same Output but no Excel or PDF yet: on the Output step, press Download Excel or View PDF to make them.";
const NOT_READY = "Quote copied, but the copy is not ready for Excel or PDF yet: do what Output asks first (such as a price for each row that needs one), then press Download Excel or View PDF.";
const NEEDS_PROFILE = "Quote copied, but its company profile is not in your list: choose one on the Quote Company step (no need to press Load), then press Download Excel or View PDF on the Output step.";
const LEAVES_OUT = "Some changes to the quote you copied are not saved, so the copy does not have them.";
const NOT_SAVED = "The quote is copied and open here, but its last save did not go through: the saved copy may not have its catalogue prices yet. Press Dashboard to save it again.";
const SAVES = "**/api/quote-sessions";
const PRICES = "**/api/quote-sessions/pricing-selections";
let addresses = 0;

// The quote on the page: the step, what each step shows, and the draft a save would send.
const onPage = (page) => page.evaluate(() => {
  const draft = JSON.parse(quoteSessionDraftComparisonKey());
  return { quote: state.quoteSessionId, step: state.activeSidePanel, stage: state.workflowStage, draft,
    shown: Object.fromEntries(["#pricingMatchesBody", "#matchSummary", "#basisReviewSurface", "#fileList"].map((box) => [box, document.querySelector(box).innerHTML.replace(/<span>(Edited draft|Needs review)<\/span>/, "")])),
    download: document.querySelector("#sideDownloadButton").title, files: sessionFileRecordsFromDraft().map((file) => [file.session_file_key, file.data_url.length]) };
});
// Where two pages differ: the path of each value, and the values. A saved row comes back without its empty values and
// output_unit_locked (webapp/server.py drops them), and the Quote Basis card names its draft by the step open before it.
const differences = (one, other, at = "") => {
  if (at.endsWith("/output_unit_locked") || (one ?? "") === (other ?? "")) return [];
  if (Object(one) !== one || Object(other) !== other) return [[at, one, other]];
  return [...new Set([...Object.keys(one), ...Object.keys(other)])].flatMap((key) => differences(one[key], other[key], `${at}/${key}`));
};
const dialog = (page) => page.evaluate(() => (elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingMessage.textContent));
const catalogue = (rows) => rows.filter((row) => row.pricing_authority?.variant === "catalog" && row.price_mode === "Priced").length;
const idle = (checks) => checks.flow.idle();
// Another client for the request limits: one person may save 30 times a minute.
const nextAddress = ({ run, page }) => run.moveTo(page, `203.0.113.${100 + (addresses += 1)}`);

// The copy is on the page at Output with its prices, and the server holds the same.
const checkFinished = async (checks, id, prices, how) => {
  const { step, draft } = await onPage(checks.page);
  const saved = (await checks.quote(id)).draft_state;
  checks.expect([await checks.page.evaluate(() => state.activeAppView), step, catalogue(draft.outputRows), catalogue(saved.outputRows), saved.basisConfirmed, saved.workflowStage],
    ["quote", "output", prices, prices, true, "completed"], `${how}: the copy is not finished on the page and on the server`);
};
const sourceQuote = async (checks) => {
  const id = await checks.finished();
  await checks.flow.toDashboard();
  await nextAddress(checks);
  return { id, prices: catalogue((await checks.quote(id)).draft_state.outputRows) };
};

// Six requests at most, the files in one of them, and the copy on the page as Modify quote opens it.
async function opened(checks) {
  const { page, run, flow } = checks;
  const picture = async (name, width) => ({ name, mimeType: "image/png", buffer: await run.png(page, width, 300) });
  await run.buildToBasis(page, { details: DETAILS, references: [await picture("side.png", 400), await picture("back.png", 420)] });
  await run.tickOpenLines(page);
  await flow.confirmPricing();
  await run.openPanel(page, "customer");
  await page.locator("#headerLogoInput").setInputFiles(await picture("logo.png", 300));
  await idle(checks);
  await flow.toDashboard();
  const [id] = await page.evaluate(() => state.quoteSessions.map((session) => session.session_id));
  const files = (quote) => quote.draft_files.map((file) => [file.name, file.file_role, file.data_url]);
  const source = await checks.quote(id);
  assert(files(source).length === 4, "the source does not hold its four files", files(source).map(([name]) => name));
  await nextAddress(checks);

  const sent = [];
  const note = (request) => {
    const { pathname } = new URL(request.url());
    if (!/^\/api\/(quote-sessions|line-items|profiles)/.test(pathname)) return;
    const entry = { path: pathname, method: request.method(), at: Date.now() };
    if (entry.method === "POST") entry.files = request.postDataJSON().draft_files?.length ?? "none";
    sent.push(entry);
    request.response().then(() => { entry.answered = Date.now(); }, () => {});
  };
  // The quote's answer is held a moment: the profiles are asked for without waiting for it.
  const slowly = async (route) => { await new Promise((resolve) => setTimeout(resolve, 700)); await route.fallback(); };
  await page.route(`**/api/quote-sessions/${id}`, slowly);
  page.on("request", note);
  const copy = await duplicateQuote(page, id);
  await idle(checks);
  page.off("request", note);
  await page.unroute(`**/api/quote-sessions/${id}`, slowly);
  const saves = sent.filter((entry) => entry.method === "POST" && entry.path === "/api/quote-sessions");
  checks.expect([copy.view, copy.step, copy.said], ["quote", "output", NO_FILES], "the copy did not open at Output with its note");
  checks.expect(saves.map((entry) => entry.files), [4, "none"], "the files were not sent once, with the copy's first save");
  checks.expect(sent.map((entry) => entry.method + " " + entry.path.replace(id, "source")).sort(), ["GET /api/profiles", "GET /api/quote-sessions/source",
    "POST /api/line-items/normalize", "POST /api/quote-sessions", "POST /api/quote-sessions", "POST /api/quote-sessions/pricing-selections"], "the copy asked the server for something else");
  const [read, profiles] = ["/api/quote-sessions/" + id, "/api/profiles"].map((path) => sent.find((entry) => entry.path === path));
  checks.expect(profiles?.at < read?.answered, true, "the profiles were read only after the quote");
  checks.expect(files(await checks.quote(copy.id)), files(source), "the stored copy does not hold every file of its source");

  // Nothing is left to save, and Modify quote shows the same.
  const first = await onPage(page);
  const again = await flow.savesOf(() => flow.toDashboard());
  checks.expect(again, [], "an opened copy with nothing changed was saved again");
  await run.openDashboardQuote(page, copy.id);
  const modified = await onPage(page);
  checks.expect(differences(first, modified), [], "the copy was opened otherwise than Modify quote opens it");
  await flow.excel();

  // A quote left at Quote Basis: its copy opens there, with no note.
  await flow.toDashboard();
  await nextAddress(checks);
  await run.buildToBasis(page, { details: DETAILS });
  const basisId = await flow.quoteId();
  await flow.toDashboard();
  const basisCopy = await duplicateQuote(page, basisId);
  checks.expect([basisCopy.view, basisCopy.step, basisCopy.said, basisCopy.id === basisId], ["quote", "basis", "", false], "the copy of a quote at Quote Basis did not open there");
  const basisFirst = await onPage(page);
  await flow.toDashboard();
  await run.openDashboardQuote(page, basisCopy.id);
  const basisModified = await onPage(page);
  checks.expect(differences(basisFirst, basisModified), [], "the copy at Quote Basis was opened otherwise than Modify quote opens it");
}

// The copy's last save fails: the page shows its own copy with the prices, says so, and does not lose them.
async function unsaved(checks) {
  const { page, flow } = checks;
  const source = await sourceQuote(checks);
  const faults = {
    "the server failed": (route) => route.fulfill({ status: 500, contentType: "application/json", body: '{"status":"failed","errors":["Synthetic"]}' }),
    "no connection": (route) => route.abort("connectionfailed"),
    "too many requests": (route) => route.fulfill({ status: 429, contentType: "application/json", body: '{"status":"failed","errors":["Synthetic"]}' }),
    // It reached the server, and only its answer was lost.
    "an answer that was lost": async (route) => { await route.fetch(); await route.abort("connectionfailed"); },
  };
  for (const [how, fault] of Object.entries(faults)) {
    let saves = 0;
    const second = (route) => (route.request().method() === "POST" && (saves += 1) > 1 ? fault(route) : route.fallback());
    await page.route(SAVES, second);
    const copy = await duplicateQuote(page, source.id);
    const said = await dialog(page);
    const shown = await onPage(page);
    checks.expect([copy.view, shown.step, catalogue(shown.draft.outputRows), said.startsWith(NOT_SAVED), /Code: [A-Z_]+\.$/.test(said)], ["quote", "output", source.prices, true, true],
      `${how}: the page does not show its own copy and say what was not saved (${said})`);
    checks.expect(copy.said, NO_FILES, `${how}: the copy's note is missing`);
    if (how !== "an answer that was lost") checks.expect(catalogue((await checks.quote(copy.id)).draft_state.outputRows), 0, `${how}: the last save arrived after all`);
    await page.unroute(SAVES, second);
    if (how === "the server failed") {
      // A refresh keeps the work and saves it.
      await flow.refresh();
      await idle(checks);
      await checkFinished(checks, copy.id, source.prices, `${how}, after a refresh`);
      await flow.toDashboard();
    } else {
      if (said) await page.locator("#excelGeneratingCloseButton").click();
      if (await page.evaluate(() => state.activeAppView) === "quote") await flow.toDashboard();
      await checks.run.openDashboardQuote(page, copy.id);
      await checkFinished(checks, copy.id, source.prices, `${how}, after Back to Dashboard`);
      await flow.toDashboard();
    }
    await nextAddress(checks);
  }
}

// The page is refreshed after the copy's first save: the copy is finished then, or says what it lacks.
async function refreshed(checks) {
  const { page, flow, run } = checks;
  const source = await sourceQuote(checks);
  const count = () => page.evaluate(() => state.quoteSessions.length);
  // Presses Duplicate Quote and refreshes the page when this request is on its way, which never arrives. Returns what it held.
  const refreshAt = async (route, isIt, onceRefreshed = async () => {}) => {
    let reached;
    const request = new Promise((resolve) => { reached = resolve; });
    let held = false;
    const hold = async (on) => {
      if (held || !isIt(on.request())) return on.fallback();
      held = true;
      reached({ ...on.request().postDataJSON() });
      return undefined; // left without an answer: the page goes
    };
    await page.route(route, hold);
    await page.locator(`#dashboardSessionsList [data-quote-session-id="${source.id}"]`).click();
    await page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="duplicate-session"]').click();
    const body = await request;
    await onceRefreshed(body);
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy() && !state.quoteSessionRestoreBusy, null, { timeout: 60000 });
    await idle(checks);
    await page.unroute(route, hold);
    return body.quote_session?.session_id || body.session_id;
  };
  const isPost = (request) => request.method() === "POST";
  let saves = 0;
  const isLast = (request) => isPost(request) && (saves += 1) === 2;
  const leave = async () => {
    if (await dialog(page)) await page.locator("#excelGeneratingCloseButton").click();
    if (await page.evaluate(() => state.activeAppView) === "quote") await flow.toDashboard();
    await nextAddress(checks);
  };

  const before = await count();
  const atPrices = await refreshAt(PRICES, isPost);
  checks.expect(await checks.said(), NO_FILES, "refreshed before the copy's prices: its note is missing");
  await checkFinished(checks, atPrices, source.prices, "refreshed before the copy's prices");
  await leave();
  checks.expect(await count(), before + 1, "a refreshed copy was made twice");

  const atLast = await refreshAt(SAVES, isLast);
  await checkFinished(checks, atLast, source.prices, "refreshed before the last save");
  await leave();

  // Meanwhile staff open the copy in another tab, change a line on Quote Basis and do not confirm it yet: that stays theirs to
  // confirm, at Quote Basis, and the copy gets no prices for the line as it was.
  const lineOf = (draft) => draft.quoteBasisSections.flatMap((section) => section.lines).find((line) => line.id === "carpet");
  const basisChanges = {
    "a quantity": [(tab) => tab.typeQuantity("carpet", "50"), ["Include", 50]],
    "an X": [(tab) => tab.decideLine("carpet", "Exclude"), ["Exclude", 36]],
  };
  for (const [what, [change, expected]] of Object.entries(basisChanges)) {
    const changed = await refreshAt(PRICES, isPost, async ({ quote_session: { session_id: id } }) => {
      const tab = new QuoteFlow(run, await page.context().newPage());
      await tab.page.goto(run.server.baseUrl + "/", { waitUntil: "domcontentloaded" });
      await tab.loaded();
      await run.openDashboardQuote(tab.page, id);
      await run.openPanel(tab.page, "basis");
      await change(tab);
      await tab.toDashboard();
      await tab.page.close();
    });
    const seen = await onPage(page), saved = (await checks.quote(changed)).draft_state;
    checks.expect([seen.quote, seen.step, ...[seen.draft, saved].map((draft) => [draft.basisConfirmed, lineOf(draft).tag, Number(lineOf(draft).quantity), catalogue(draft.outputRows)])],
      [changed, "basis", [false, ...expected, 0], [false, ...expected, 0]], `${what} changed on Quote Basis in another tab was confirmed by the refresh`);
    await leave();
    // The list shows five quotes: the source stays among them.
    await run.api(page, "DELETE", `/api/quote-sessions/${changed}`);
    await flow.refresh();
  }

  // The last save, sent before the refresh, gets to the server while the page goes on with the copy.
  saves = 0;
  let late;
  const overtaken = async (route) => {
    if (late) { const body = late; late = null; checks.expect((await run.api(page, "POST", "/api/quote-sessions", body)).status, 200, "the late save was refused"); }
    await route.fallback();
  };
  const atLate = await refreshAt(SAVES, isLast, async (body) => { late = body; await page.route(PRICES, overtaken); });
  await page.unroute(PRICES, overtaken);
  checks.expect(late, null, "the refreshed page did not ask for the copy's prices");
  checks.expect(await dialog(page), "", "the copy's own late save was taken for another person's");
  await checkFinished(checks, atLate, source.prices, "the last save arrived after the refresh");
  await leave();

  // Without prices after the refresh either, the copy opens and says what it lacks.
  const refuse = (route) => route.fulfill({ status: 500, contentType: "application/json", body: '{"status":"failed","errors":["Synthetic"]}' });
  const unpriced = await refreshAt(PRICES, isPost, () => page.route(PRICES, refuse));
  await page.unroute(PRICES, refuse);
  checks.expect([(await onPage(page)).quote, await page.evaluate(() => state.activeAppView), await checks.said()], [unpriced, "quote", NOT_READY], "a copy without its prices does not open or does not say so");
  await leave();

  // Its source was deleted meanwhile.
  const orphan = await refreshAt(PRICES, isPost, async () => { await run.api(page, "DELETE", `/api/quote-sessions/${source.id}`); });
  checks.expect([(await onPage(page)).quote, await page.evaluate(() => state.activeAppView), await checks.said()], [orphan, "quote", NOT_READY], "the copy of a quote deleted meanwhile does not open or does not say what it lacks");
}

// A company profile that is gone, a change left in another tab, and another quote that was open with a change just typed.
async function beside(checks) {
  const { page, flow, run } = checks;
  const company = run.companyPreset;
  await checks.makeProfile();
  const source = await sourceQuote(checks);
  await checks.deleteProfile();
  await flow.refresh();
  const copy = await duplicateQuote(page, source.id);
  checks.expect([copy.view, copy.step, copy.said], ["quote", "output", NEEDS_PROFILE], "a copy whose company profile is gone does not open or does not say so");
  await flow.toDashboard();
  await nextAddress(checks);

  // The other tab cannot reach the server, so its change stays there.
  const tab = await page.context().newPage();
  await tab.goto(run.server.baseUrl + "/", { waitUntil: "domcontentloaded" });
  await tab.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 30000 });
  await run.openDashboardQuote(tab, source.id);
  await run.openPanel(tab, "customer");
  await tab.route(SAVES, (route) => (route.request().method() === "POST" ? route.abort() : route.fallback()));
  await tab.locator("#showName").fill("Synthetic change in another tab");
  await tab.locator("#showName").press("Tab");
  await tab.waitForTimeout(1500);

  // Another quote is open here, with a change typed as staff leave it.
  run.companyPreset = company;
  await run.buildToBasis(page, { details: { ...DETAILS, customer: "Synthetic Other Customer" } });
  const other = await flow.quoteId();
  await run.openPanel(page, "customer");
  await page.locator("#showName").fill("Synthetic typed last");
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  await nextAddress(checks);
  const second = await duplicateQuote(page, source.id);
  checks.expect([second.view, second.step, second.said.startsWith(LEAVES_OUT), second.said.endsWith(NEEDS_PROFILE)], ["quote", "output", true, true], `the copy's notes did not reach staff together (${second.said})`);
  checks.expect((await checks.quote(other)).customer_summary.show_name, "Synthetic typed last", "the change typed in the quote that was open is lost");
  checks.expect((await onPage(page)).quote, second.id, "another quote is on the page");
}

await new FinishedQuoteChecks("copy-opens").runPart({ opened, unsaved, refreshed, beside });
