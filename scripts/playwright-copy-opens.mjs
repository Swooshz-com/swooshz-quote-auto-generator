// Duplicate Quote opens the copy at once (#445): at the step where Modify quote opens it, from the page's own copy, with its
// files sent once. What staff read when the copy's last save fails, when the page is refreshed before the copy is finished,
// when its company profile is gone, when other work was open, and when the sign-in ends first. The same for Save as a new
// quote, whose last save fails. Synthetic data, no paid AI.
import { FinishedQuoteChecks, DETAILS } from "./lib/finished-quote.mjs";
import { QuoteFlow } from "./lib/quote-flow-steps.mjs";
import { duplicateQuote, assert } from "./lib/synthetic-quote-run.mjs";
import { signIn } from "./internal-password-browser-test.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";

const NO_FILES = "Quote copied. The copy has the same Output but no Excel or PDF yet: on the Output step, press Download Excel or View PDF to make them.";
const NOT_READY = "Quote copied, but the copy is not ready for Excel or PDF yet: do what Output asks first (such as a price for each row that needs one), then press Download Excel or View PDF.";
const NEEDS_PROFILE = "Quote copied, but its company profile is not in your list: choose one on the Quote Company step (no need to press Load), then press Download Excel or View PDF on the Output step.";
const LEAVES_OUT = "Some changes to the quote you copied are not saved, so the copy does not have them.";
const NOT_SAVED = "The quote is copied and open here, but its last save did not go through: the saved copy may not have its catalogue prices yet. Press Dashboard to save it again.";
const NEW_QUOTE = (id) => `Your work is in a new quote now, Ref ${id.slice(0, 8).toUpperCase()}. `;
const NEW_NOT_SAVED = "Its last save did not go through: the saved quote may not have its catalogue prices yet. Press Dashboard to save it again. The other quote was not changed.";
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

const isPost = (request) => request.method() === "POST";
const pressDuplicate = async (page, id) => {
  await page.locator(`#dashboardSessionsList [data-quote-session-id="${id}"]`).click();
  await page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="duplicate-session"]').click();
};
// Holds the first request that isIt, for good: the page it came from goes. Resolves to its body once it is on its way.
const holdRequest = async (page, route, isIt) => {
  let reached;
  const body = new Promise((resolve) => { reached = resolve; });
  let held = false;
  const hold = async (on) => {
    if (held || !isIt(on.request())) return on.fallback();
    held = true;
    reached({ ...on.request().postDataJSON() });
    return undefined;
  };
  await page.route(route, hold);
  return { body, release: () => page.unroute(route, hold) };
};
const settled = async (checks) => {
  await checks.page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy() && !state.quoteSessionRestoreBusy, null, { timeout: 60000 });
  await idle(checks);
};
// Presses Duplicate Quote and refreshes the page when this request is on its way, which never arrives. Returns the copy's id.
const refreshAt = async (checks, sourceId, route, isIt, onceRefreshed = async () => {}) => {
  const { page } = checks;
  const request = await holdRequest(page, route, isIt);
  await pressDuplicate(page, sourceId);
  const body = await request.body;
  await onceRefreshed(body);
  await page.reload({ waitUntil: "domcontentloaded" });
  await settled(checks);
  await request.release();
  return body.quote_session?.session_id || body.session_id;
};
const leave = async (checks) => {
  if (await dialog(checks.page)) await checks.page.locator("#excelGeneratingCloseButton").click();
  if (await checks.page.evaluate(() => state.activeAppView) === "quote") await checks.flow.toDashboard();
  await nextAddress(checks);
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

// How a save fails.
const refusal = (status) => (route) => route.fulfill({ status, contentType: "application/json", body: '{"status":"failed","errors":["Synthetic"]}' });
const FAULTS = {
  "the server failed": refusal(500),
  "no connection": (route) => route.abort("connectionfailed"),
  "too many requests": refusal(429),
  // It reached the server, and only its answer was lost.
  "an answer that was lost": async (route) => { await route.fetch(); await route.abort("connectionfailed"); },
};

// The copy's last save fails: the page shows its own copy with the prices, says so, and does not lose them.
async function unsaved(checks) {
  const { page, flow } = checks;
  const source = await sourceQuote(checks);
  for (const [how, fault] of Object.entries(FAULTS)) {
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
  let saves = 0;
  const isLast = (request) => isPost(request) && (saves += 1) === 2;

  const before = await count();
  const atPrices = await refreshAt(checks, source.id, PRICES, isPost);
  checks.expect(await checks.said(), NO_FILES, "refreshed before the copy's prices: its note is missing");
  await checkFinished(checks, atPrices, source.prices, "refreshed before the copy's prices");
  await leave(checks);
  checks.expect(await count(), before + 1, "a refreshed copy was made twice");

  const atLast = await refreshAt(checks, source.id, SAVES, isLast);
  await checkFinished(checks, atLast, source.prices, "refreshed before the last save");
  await leave(checks);

  // Meanwhile staff open the copy in another tab, change a line on Quote Basis and do not confirm it yet: that stays theirs to
  // confirm, at Quote Basis, and the copy gets no prices for the line as it was.
  const lineOf = (draft) => draft.quoteBasisSections.flatMap((section) => section.lines).find((line) => line.id === "carpet");
  const basisChanges = {
    "a quantity": [(tab) => tab.typeQuantity("carpet", "50"), ["Include", 50]],
    "an X": [(tab) => tab.decideLine("carpet", "Exclude"), ["Exclude", 36]],
  };
  for (const [what, [change, expected]] of Object.entries(basisChanges)) {
    const changed = await refreshAt(checks, source.id, PRICES, isPost, async ({ quote_session: { session_id: id } }) => {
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
    checks.expect(await checks.said(), "", `${what} changed on Quote Basis in another tab: Confirm comes first, and the copy's note names another step`);
    await leave(checks);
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
  const atLate = await refreshAt(checks, source.id, SAVES, isLast, async (body) => { late = body; await page.route(PRICES, overtaken); });
  await page.unroute(PRICES, overtaken);
  checks.expect(late, null, "the refreshed page did not ask for the copy's prices");
  checks.expect(await dialog(page), "", "the copy's own late save was taken for another person's");
  await checkFinished(checks, atLate, source.prices, "the last save arrived after the refresh");
  await leave(checks);

  // Without prices after the refresh either, the copy opens and says what it lacks.
  const refuse = (route) => route.fulfill({ status: 500, contentType: "application/json", body: '{"status":"failed","errors":["Synthetic"]}' });
  const unpriced = await refreshAt(checks, source.id, PRICES, isPost, () => page.route(PRICES, refuse));
  await page.unroute(PRICES, refuse);
  checks.expect([(await onPage(page)).quote, await page.evaluate(() => state.activeAppView), await checks.said()], [unpriced, "quote", NOT_READY], "a copy without its prices does not open or does not say so");
  await leave(checks);

  // Its source was deleted meanwhile.
  const orphan = await refreshAt(checks, source.id, PRICES, isPost, async () => { await run.api(page, "DELETE", `/api/quote-sessions/${source.id}`); });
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

// The page is refreshed while the copy's first save is on its way, and that save gets to the server first: before the page
// is there again, or while it makes the copy again.
async function overtaken(checks) {
  const { page, run, flow } = checks;
  const source = await sourceQuote(checks);
  const before = await page.evaluate(() => state.quoteSessions.length);
  const NORMALIZE = "**/api/line-items/normalize";
  let late = null;
  const arrive = async () => {
    const body = late;
    late = null;
    checks.expect((await run.api(page, "POST", "/api/quote-sessions", body)).status, 200, "the copy's own first save was refused");
  };
  const meanwhile = async (route) => { if (late) await arrive(); await route.fallback(); };
  const again = await refreshAt(checks, source.id, SAVES, isPost, async (body) => { late = body; await page.route(NORMALIZE, meanwhile); });
  await page.unroute(NORMALIZE, meanwhile);
  checks.expect(late, null, "the refreshed page did not make the copy again");
  checks.expect([await dialog(page), await checks.said()], ["", NO_FILES], "the copy's own first save was taken for another person's");
  await checkFinished(checks, again, source.prices, "the first save arrived while the copy was made again");
  await leave(checks);
  checks.expect(await page.evaluate(() => state.quoteSessions.length), before + 1, "the copy was made twice");

  // The same copy, changed on Quote Basis in another tab before this page saves it: that change stays for staff to confirm.
  const changeIt = async (route) => {
    if (late) {
      const { session_id: id } = late;
      await arrive();
      const tab = new QuoteFlow(run, await page.context().newPage());
      await tab.page.goto(run.server.baseUrl + "/", { waitUntil: "domcontentloaded" });
      await tab.loaded();
      await run.openDashboardQuote(tab.page, id);
      await run.openPanel(tab.page, "basis");
      await tab.typeQuantity("carpet", "50");
      await tab.toDashboard();
      await tab.page.close();
    }
    await route.fallback();
  };
  const changed = await refreshAt(checks, source.id, SAVES, isPost, async (body) => { late = body; await page.route(NORMALIZE, changeIt); });
  await page.unroute(NORMALIZE, changeIt);
  const seen = await onPage(page), saved = (await checks.quote(changed)).draft_state;
  const carpet = (draft) => Number(draft.quoteBasisSections.flatMap((section) => section.lines).find((line) => line.id === "carpet").quantity);
  checks.expect([seen.quote, seen.step, ...[seen.draft, saved].map((draft) => [draft.basisConfirmed, carpet(draft), catalogue(draft.outputRows)])],
    [changed, "basis", [false, 50, 0], [false, 50, 0]], "a quantity changed in another tab was confirmed, priced or dropped");
  await leave(checks);

  // A quote with a Quote Basis change of its own that waits for Confirm: its copy has no note, refreshed or not.
  await run.openDashboardQuote(page, source.id);
  await run.openPanel(page, "basis");
  await flow.typeQuantity("carpet", "40");
  await flow.toDashboard();
  const plain = await duplicateQuote(page, source.id);
  checks.expect([plain.view, plain.step, plain.said], ["quote", "basis", ""], "the copy of a quote that waits for Confirm");
  await leave(checks);
  const refreshedCopy = await refreshAt(checks, source.id, SAVES, isPost, async (body) => { late = body; await arrive(); });
  checks.expect([(await onPage(page)).quote, (await onPage(page)).step, await checks.said()], [refreshedCopy, "basis", ""], "the refreshed copy of a quote that waits for Confirm");
}

// Every copy this page saves, by its number, once each.
const copiesSavedBy = (page) => {
  const copies = [];
  page.on("request", (request) => {
    if (!isPost(request) || new URL(request.url()).pathname !== "/api/quote-sessions") return;
    const { session_id: id } = request.postDataJSON();
    if (!copies.includes(id)) copies.push(id);
  });
  return copies;
};
// press, and the sign-in ends at the first request that isIt. Resolves on the sign-in page.
const endAt = async (page, path, isIt, press) => {
  let done = false;
  const watch = async (route) => {
    if (done || !isIt(route.request())) return route.fallback();
    done = true;
    await page.context().clearCookies();
    return route.fulfill({ status: 401, contentType: "application/json", body: '{"status":"auth_required","errors":["Sign in required."]}' });
  };
  await page.route(path, watch);
  await press();
  await page.waitForURL("**/login", { timeout: 60000 });
  await page.unroute(path, watch);
};
// The Dashboard actions this browser would take up again.
const kept = (page) => page.evaluate(() => Object.values(localStorage).filter((value) => value.includes('"sourceSessionId"')).map((value) => JSON.parse(value).type));

// The sign-in ends while the copy is made. The same person signs in again: the copy they asked for is finished and opens.
async function signedOut(checks) {
  const { page, run } = checks;
  const source = await sourceQuote(checks);
  const count = () => page.evaluate(() => state.quoteSessions.length);
  const quotes = await count();
  const copies = copiesSavedBy(page);
  const press = () => pressDuplicate(page, source.id);
  const reads = `**/api/quote-sessions/${source.id}`;
  let saves = 0;
  const finishedOnce = async (when) => {
    checks.expect(copies.length, 1, `the sign-in ended ${when}: the copy was made under more than one number`);
    const [copy] = copies;
    checks.expect([(await onPage(page)).quote, await dialog(page), await checks.said()], [copy, "", NO_FILES], `the sign-in ended ${when}: the copy does not open or has no note`);
    await checkFinished(checks, copy, source.prices, `the sign-in ended ${when}`);
    checks.expect(await kept(page), [], `the sign-in ended ${when}: the finished copy would be made again`);
    // The new sign-in is this page's now: a refresh stays on the copy.
    await checks.flow.refresh();
    await settled(checks);
    checks.expect(await page.evaluate(() => [state.activeAppView, state.quoteSessionId]), ["quote", copy], `the sign-in ended ${when}: a refresh leaves the copy`);
    await leave(checks);
    checks.expect(await count(), quotes + 1, `the sign-in ended ${when}: the copy was not made once`);
    // The list shows five quotes: the source stays among them.
    await run.api(page, "DELETE", `/api/quote-sessions/${copy}`);
    await checks.flow.refresh();
    copies.length = 0;
  };
  const moments = {
    "at its source": [reads, () => true],
    "at its prices": [PRICES, isPost],
    "at its first save": [SAVES, isPost],
    "at its last save": [SAVES, (request) => isPost(request) && (saves += 1) === 2],
  };
  for (const [when, [path, isIt]] of Object.entries(moments)) {
    await endAt(page, path, isIt, press);
    await signIn(page, run.server.baseUrl);
    await settled(checks);
    await finishedOnce(when);
  }

  // It ends again while the page finishes the copy.
  await endAt(page, PRICES, isPost, press);
  await endAt(page, PRICES, isPost, () => signIn(page, run.server.baseUrl));
  await signIn(page, run.server.baseUrl);
  await settled(checks);
  await finishedOnce("a second time");

  // Its source is gone meanwhile: the page says so, once.
  const notFound = (route) => route.fulfill({ status: 404, contentType: "application/json", body: '{"error":"Not found","error_code":"NOT_FOUND"}' });
  await endAt(page, SAVES, isPost, press);
  copies.length = 0;
  await page.route(reads, notFound);
  await signIn(page, run.server.baseUrl);
  await settled(checks);
  const said = await checks.said();
  checks.expect([await page.evaluate(() => state.activeAppView), await kept(page), / Code: NOT_FOUND\.$/.test(said)], ["dashboard", [], true], `a copy whose source is gone does not say so (${said})`);
  await page.unroute(reads, notFound);
  await checks.flow.refresh();
  await settled(checks);
  checks.expect([copies, await checks.said(), await page.evaluate(() => state.dashboardOperation)], [[], "", null], "a copy whose source is gone was taken up again");
}

// A copy is taken up again, after a new sign-in or a refresh, and its first save fails once. One the server has is finished.
// Any other ends as a refused Duplicate Quote does: the reason stays on the Dashboard, once, and nothing of the copy is saved
// later without its prices.
async function refusedAgain(checks) {
  const { page, run, flow } = checks;
  const source = await sourceQuote(checks);
  const count = () => page.evaluate(() => state.quoteSessions.length);
  const quotes = await count();
  const copies = copiesSavedBy(page);
  const press = () => pressDuplicate(page, source.id);
  const faults = { ...FAULTS, "an answer that was cut off": async (route) => { await route.fetch(); await route.fulfill({ status: 200, contentType: "application/json", body: '{"status":' }); } };
  const ways = [...Object.keys(faults).map((how) => [how, "a new sign-in"]), ["the server failed", "a refresh"]];
  for (const [how, after] of ways) {
    let saves = 0;
    const once = (route) => (isPost(route.request()) && (saves += 1) === 1 ? faults[how](route) : route.fallback());
    if (after === "a refresh") {
      const lost = await holdRequest(page, SAVES, isPost);
      await press();
      await lost.body;
      await page.route(SAVES, once);
      await page.reload({ waitUntil: "domcontentloaded" });
    } else {
      await endAt(page, SAVES, isPost, press);
      await page.route(SAVES, once);
      await signIn(page, run.server.baseUrl);
    }
    await settled(checks);
    const at = `${how}, after ${after}`;
    if (how.startsWith("an answer")) {
      const [copy] = copies;
      checks.expect([copies.length, (await onPage(page)).quote, await dialog(page), await checks.said()], [1, copy, "", NO_FILES], `${at}: the copy the server has does not open or has no note`);
      await checkFinished(checks, copy, source.prices, at);
      await page.unroute(SAVES, once);
      await leave(checks);
      checks.expect(await count(), quotes + 1, `${at}: the copy was not made once`);
      await run.api(page, "DELETE", `/api/quote-sessions/${copy}`);
      await flow.refresh();
    } else {
      const seen = async () => [await page.locator("#quoteDashboardPanel").isVisible(), await page.evaluate(() => [state.activeAppView, state.quoteSessionId || "", Boolean(quoteSessionDraftSaveTimer)]),
        await kept(page), await dialog(page), / Code: [A-Z_]+\.$/.test(await checks.said())];
      const expected = [true, ["dashboard", "", false], [], "", true];
      checks.expect(await seen(), expected, `${at}: the page does not say why there is no copy (${await checks.said()})`);
      await page.waitForTimeout(2000);
      checks.expect([await seen(), saves], [expected, 1], `${at}: the page saved the copy later, or its message went`);
      await page.unroute(SAVES, once);
      await flow.refresh();
      await settled(checks);
      checks.expect([await count(), await checks.said()], [quotes, ""], `${at}: a refresh brought the copy back`);
    }
    await nextAddress(checks);
    copies.length = 0;
  }

  // An ordinary Duplicate Quote that is refused says why in the quote's panel and in the popup: on a phone the panel is out of
  // sight. Pressed again, the copy is whole.
  let saves = 0;
  const first = (route) => (isPost(route.request()) && (saves += 1) === 1 ? faults["the server failed"](route) : route.fallback());
  await page.route(SAVES, first);
  const refused = await duplicateQuote(page, source.id);
  checks.expect([/ Code: INTERNAL_ERROR\.$/.test(refused.error), await page.locator("#dashboardSelectedSessionPanel").getByText(refused.error).count(), refused.said, await dialog(page)], [true, 1, refused.error, ""],
    `a refused Duplicate Quote does not say why (${refused.said})`);
  await page.unroute(SAVES, first);
  await flow.refresh();
  await settled(checks);
  await leave(checks);
  const copy = await duplicateQuote(page, source.id);
  checks.expect([copy.view, copy.step, copy.said], ["quote", "output", NO_FILES], "Duplicate Quote pressed again");
  await checkFinished(checks, copy.id, source.prices, "Duplicate Quote pressed again");
}

// The sign-in ends while the copy is made, and the copy is not to go on: the page asks nothing for it and shows nothing of it.
async function notResumed(checks) {
  const { page, run, flow } = checks;
  const source = await sourceQuote(checks);
  const reads = `**/api/quote-sessions/${source.id}`;
  const copies = copiesSavedBy(page);
  const press = () => pressDuplicate(page, source.id);
  const endAtPrices = async () => {
    await endAt(page, PRICES, isPost, press);
    checks.expect(await kept(page), ["duplicate"], "the copy is not kept for the next sign-in");
    return copies.pop();
  };
  const stopped = async (when, copy) => {
    await settled(checks);
    checks.expect([await page.evaluate(() => [state.activeAppView, state.dashboardOperation]), copies, await kept(page), await dialog(page)],
      [["dashboard", null], [], [], ""], `${when}: the copy went on`);
    checks.expect(catalogue((await checks.quote(copy)).draft_state.outputRows), 0, `${when}: the copy got its prices`);
    await run.api(page, "DELETE", `/api/quote-sessions/${copy}`);
    await flow.refresh();
    await nextAddress(checks);
    copies.length = 0;
  };

  const late = await endAtPrices();
  await page.evaluate(() => {
    const [key, value] = Object.entries(localStorage).find(([, text]) => text.includes('"sourceSessionId"'));
    localStorage.setItem(key, JSON.stringify({ ...JSON.parse(value), startedAt: new Date(Date.now() - 16 * 60000).toISOString() }));
  });
  await signIn(page, run.server.baseUrl);
  await stopped("16 minutes later", late);

  // Logout before this page is there again: in another window, then in this one, whose pricing references cannot be read.
  const elsewhere = await endAtPrices();
  const other = await page.context().newPage();
  await signIn(other, run.server.baseUrl);
  await LogoutPage.booted(other);
  const there = new LogoutPage(other);
  if (!(await there.press()).signedOut) await there.anyway();
  checks.expect(await kept(other), [], "Logout in another window leaves the copy to be made");
  await other.close();
  await signIn(page, run.server.baseUrl);
  await stopped("Logout in another window", elsewhere);

  const own = await endAtPrices();
  const refuse = (route) => route.fulfill({ status: 500, contentType: "application/json", body: "{}" });
  await page.route("**/api/profiles", refuse);
  await signIn(page, run.server.baseUrl);
  await page.waitForFunction(() => typeof state !== "undefined" && elements.dashboardLoadingTitle.textContent === "Workspace unavailable", null, { timeout: 60000 });
  // Voice control and screen readers press it behind that window too.
  await page.locator("#topbarLogoutLink").evaluate((link) => link.click());
  await page.waitForFunction(() => location.pathname === "/signed-out" || (typeof elements !== "undefined" && !elements.resetDraftConfirmModal.hidden), null, { timeout: 40000 });
  if (new URL(page.url()).pathname !== "/signed-out") await new LogoutPage(page).anyway();
  checks.expect(await kept(page), [], "Logout leaves the copy to be made");
  await page.unroute("**/api/profiles", refuse);
  await signIn(page, run.server.baseUrl);
  await stopped("Logout in this window", own);

  // Modify quote is no copy: a new sign-in shows the Dashboard, as before.
  await endAt(page, reads, () => true, async () => {
    await page.locator(`#dashboardSessionsList [data-quote-session-id="${source.id}"]`).click();
    await page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="modify-session"]').click();
  });
  checks.expect(await kept(page), [], "a quote being opened is kept for the next sign-in");
  await signIn(page, run.server.baseUrl);
  await settled(checks);
  checks.expect(await page.evaluate(() => [state.activeAppView, state.dashboardOperation]), ["dashboard", null], "Modify quote went on after a new sign-in");

  // Another person signs in on this computer: nothing of the copy goes on under their name.
  const theirs = await endAtPrices();
  const asked = [];
  page.on("request", (request) => { if (request.url().includes(theirs) || request.url().includes(source.id)) asked.push(request.url()); });
  await signIn(page, run.server.baseUrl, "alpha-operator" + "@" + "example.test", "synthetic-browser-operator-password");
  await settled(checks);
  checks.expect([await page.evaluate(() => [state.activeAppView, state.quoteSessionId || "", state.dashboardOperation]), copies, asked, await kept(page), await dialog(page)],
    [["dashboard", "", null], [], [], [], ""], "the copy went on for another person");
}

// Another quote was left for the Dashboard with an answer of the AI that waits for staff, and the sign-in ends while a copy
// is made: that answer comes back, and the copy does not cover it.
async function heldBack(checks) {
  const { page, run, flow } = checks;
  const source = await sourceQuote(checks);
  await run.buildToBasis(page, { details: { ...DETAILS, customer: "Synthetic Other Customer" } });
  const quote = await flow.quoteId();
  await flow.askAbout("carpet", "Make it 48 sqm", { text: "sqm synthetic carpet tile", tag: null, quantity: 48, unit: null });
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  await nextAddress(checks);
  const copies = copiesSavedBy(page);
  await endAt(page, `**/api/quote-sessions/${source.id}`, () => true, () => pressDuplicate(page, source.id));
  await signIn(page, run.server.baseUrl);
  await settled(checks);
  checks.expect([await page.evaluate(() => [state.quoteSessionId, state.dashboardOperation, basisChatReplyWaits(state.basisChat, state.activeJob)]), copies.filter((id) => id !== quote), await kept(page)],
    [[quote, null, true], [], []], "the copy covered the answer that waits for staff");
}

// Save as a new quote, and only its last save fails: Output shows the prices the page holds, and staff read which quote they are on.
async function newQuote(checks) {
  const { page, flow, run } = checks;
  const source = await sourceQuote(checks);
  // Another tab changes the quote while it is open here with a change of its own.
  await run.openDashboardQuote(page, source.id);
  await run.openPanel(page, "output");
  const tab = new QuoteFlow(run, await page.context().newPage());
  await tab.page.goto(run.server.baseUrl + "/", { waitUntil: "domcontentloaded" });
  await tab.loaded();
  await run.openDashboardQuote(tab.page, source.id);
  await run.openPanel(tab.page, "output");
  await tab.typePrice("sqm synthetic vinyl floor finish", "12");
  await tab.toDashboard();
  await tab.page.close();
  const other = JSON.stringify((await checks.quote(source.id)).draft_state);
  await flow.typePrice("sqm synthetic vinyl floor finish", "13").catch(() => {});
  await page.waitForFunction(() => !elements.excelGeneratingModal.hidden && !elements.saveAsNewQuoteButton.hidden, null, { timeout: 30000 });
  await nextAddress(checks);

  let saves = 0;
  const second = (route) => (isPost(route.request()) && (saves += 1) > 1 ? route.abort("connectionfailed") : route.fallback());
  await page.route(SAVES, second);
  await page.locator("#saveAsNewQuoteButton").click();
  await page.waitForFunction((id) => !elements.excelGeneratingModal.hidden && !elements.excelGeneratingCloseButton.hidden && state.quoteSessionId !== id && !appIsBusy(), source.id, { timeout: 60000 });
  const said = await dialog(page);
  const shown = await onPage(page);
  // What Output draws, against the prices the page holds.
  const output = async () => (await page.locator("#matchSummary").textContent()).replace(/\s+/g, " ").trim();
  const rows = await page.locator("#pricingMatchesBody").innerText();
  checks.expect([shown.step, catalogue(shown.draft.outputRows), rows.includes("???"), (await output()).includes("???"), rows.includes("518.40"), rows.includes("104.00")],
    ["output", source.prices, false, false, true, true], "Output does not show the prices the page holds");
  checks.expect([said.startsWith(NEW_QUOTE(shown.quote) + NEW_NOT_SAVED), /Code: [A-Z_]+\.$/.test(said)], [true, true], `the message does not name the new quote (${said})`);
  checks.expect(catalogue((await checks.quote(shown.quote)).draft_state.outputRows), 0, "the last save arrived after all");
  await page.unroute(SAVES, second);

  // As the message says, Dashboard saves it: nothing is lost, and the other quote is as the other tab left it.
  const drawn = await output();
  await page.locator("#excelGeneratingCloseButton").click();
  await flow.toDashboard();
  await run.openDashboardQuote(page, shown.quote);
  await checkFinished(checks, shown.quote, source.prices, "the new quote, after Back to Dashboard");
  checks.expect(await output(), drawn, "the new quote shows other totals once it is saved");
  checks.expect(JSON.stringify((await checks.quote(source.id)).draft_state), other, "the other quote was changed");

  // The last save got to the server and its answer was cut off: the page cannot save again, and still names the new quote.
  const first = shown.quote;
  await flow.toDashboard();
  await run.openDashboardQuote(page, first);
  await run.openPanel(page, "output");
  const stale = (route) => (isPost(route.request()) ? route.fulfill({ status: 200, contentType: "application/json", body: '{"status":' }) : route.fallback());
  await page.route(SAVES, stale);
  await flow.typePrice("sqm synthetic vinyl floor finish", "14").catch(() => {});
  await page.waitForFunction(() => !elements.excelGeneratingModal.hidden && !elements.saveAsNewQuoteButton.hidden, null, { timeout: 30000 });
  await page.unroute(SAVES, stale);
  await nextAddress(checks);
  saves = 0;
  const cutOff = async (route) => {
    if (!isPost(route.request()) || (saves += 1) < 2) return route.fallback();
    await route.fetch();
    return route.fulfill({ status: 200, contentType: "application/json", body: '{"status":' });
  };
  await page.route(SAVES, cutOff);
  await page.locator("#saveAsNewQuoteButton").click();
  await page.waitForFunction((id) => !elements.excelGeneratingModal.hidden && !elements.excelGeneratingCloseButton.hidden && state.quoteSessionId !== id && !appIsBusy(), first, { timeout: 60000 });
  await page.unroute(SAVES, cutOff);
  const cut = await onPage(page);
  const cutSaid = await dialog(page);
  checks.expect([cut.step, catalogue(cut.draft.outputRows), (await output()).includes("???"), cutSaid.startsWith(NEW_QUOTE(cut.quote)), await page.locator("#reopenQuoteButton").isVisible()],
    ["output", source.prices, false, true, true], `an answer that was cut off: the page does not show its prices, name the new quote and offer Reopen (${cutSaid})`);
  await page.locator("#reopenQuoteButton").click();
  await settled(checks);
  await checkFinished(checks, cut.quote, source.prices, "an answer that was cut off, after Reopen");
}

await new FinishedQuoteChecks("copy-opens").runPart({ opened, unsaved, refreshed, overtaken, signedOut, refusedAgain, notResumed, heldBack, newQuote, beside });
