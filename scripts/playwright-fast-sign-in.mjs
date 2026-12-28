// Signing in, the Dashboard and opening a quote wait only for what they need (#429 row 3). Answers of the server are held
// back and their order read, never seconds. Each part is a run of its own on database storage, as live keeps quotes.
// Synthetic data, mocked AI reply, loopback only, no paid AI.
import { signIn } from "./internal-password-browser-test.mjs";
import { FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";

const SESSION = "/api/session";
const PROFILES = "/api/profiles";
const LIST = "/api/quote-sessions";
const FLOOR = "sqm synthetic vinyl floor finish";
const WAIT = { timeout: 30000 };
const ANOTHER_PERSON = ["alpha-operator" + "@" + "example.test", "synthetic-browser-operator-password"];

// The page's GET requests for these paths: which were asked, in order, and their answers held back until let go. unsent:
// the paths whose question itself waits, so the server answers it as things are when it is let go.
class HeldAnswers {
  constructor(page, paths, { unsent = [] } = {}) {
    this.page = page;
    this.asked = [];
    this.answered = [];
    this.waiting = new Map(paths.map((path) => {
      let release;
      const free = new Promise((resolve) => { release = resolve; });
      return [path, { free, release }];
    }));
    this.route = async (route) => {
      const { pathname } = new URL(route.request().url());
      if (route.request().method() !== "GET" || !this.waiting.has(pathname)) return route.fallback();
      this.asked.push(pathname);
      if (unsent.includes(pathname)) await this.waiting.get(pathname).free;
      const response = await route.fetch().catch(() => null);
      await this.waiting.get(pathname).free;
      this.answered.push(pathname);
      return (response ? route.fulfill({ response }) : route.abort()).catch(() => {}); // the page may be gone by now
    };
  }

  async start() {
    await this.page.route("**/api/**", this.route);
    return this;
  }

  letGo(...paths) {
    (paths.length ? paths : [...this.waiting.keys()]).forEach((path) => this.waiting.get(path).release());
  }

  async stop() {
    this.letGo();
    await this.page.unroute("**/api/**", this.route);
  }

  // Whether it came to this; the seconds only end a page that never does.
  async until(done, seconds = 15) {
    const end = Date.now() + seconds * 1000;
    while (!done(this) && Date.now() < end) await new Promise((resolve) => setTimeout(resolve, 25));
    return done(this);
  }
}

// The Dashboard as staff see it: the three tiles, the line under Quote List, the empty card and the quotes' names.
const dashboard = (page) => page.evaluate(() => ({
  tiles: ["#dashboardTotalSessions", "#dashboardGeneratedSessions", "#dashboardExportedSessions"].map((id) => document.querySelector(id).textContent),
  line: document.querySelector("#dashboardSessionCount").textContent,
  emptyCard: !document.querySelector("#dashboardEmptyState").hidden,
  quotes: document.querySelectorAll("#dashboardSessionsList [data-quote-session-id]").length,
}));
const opened = (page) => page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !state.quoteSessionDashboardBusy, null, WAIT);
const logouts = new WeakMap(); // one for each window
const signOut = async (page) => {
  await LogoutPage.booted(page);
  if (!logouts.has(page)) logouts.set(page, new LogoutPage(page));
  return logouts.get(page).press();
};
// Notes in every page of this browser whether the words were ever on it, or a message was.
async function watchFor(page, words) {
  await page.addInitScript((words) => {
    window.everShown = { words: false, message: "" };
    new MutationObserver(() => {
      if (document.body?.textContent.includes(words)) window.everShown.words = true;
      const popup = document.querySelector("#stepMessagePopup");
      if (popup && !popup.hidden) window.everShown.message = popup.textContent.trim();
    }).observe(document, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["hidden"] });
  }, words);
  return () => page.evaluate(() => window.everShown);
}
const LOADING = { tiles: ["-", "-", "-"], line: "Loading quote sessions...", emptyCard: false, quotes: 0 };

// While the list loads nobody reads that there are no quotes; an empty workspace says so once the list is there.
async function loading(checks) {
  const { page, flow } = checks;
  const ready = () => opened(page);
  const markup = await (await page.request.get(checks.run.server.baseUrl + "/")).text();
  await signOut(page);
  const held = await new HeldAnswers(page, [LIST]).start();
  await signIn(page, checks.run.server.baseUrl);
  await held.until(() => held.asked.length);
  await page.waitForFunction(() => typeof elements !== "undefined", null, WAIT);
  checks.expect(await dashboard(page), LOADING, "the Dashboard of an empty workspace while its list loads");
  await held.stop();
  await ready();
  checks.expect(await dashboard(page), { tiles: ["0", "0", "0"], line: "No saved sessions in this local runtime.", emptyCard: true, quotes: 0 }, "an empty workspace");
  // The page before its script runs says the same.
  checks.expect([/id="dashboardSessionCount"[^>]*>Loading quote sessions\.\.\.</.test(markup), (markup.match(/<strong id="dashboard\w+Sessions">-</g) || []).length], [true, 3], "the page before its script");

  await checks.priced();
  await flow.idle();
  const back = await new HeldAnswers(page, [LIST]).start();
  await page.locator("#backToDashboardButton").click();
  await back.until(() => back.asked.length);
  checks.expect(await dashboard(page), LOADING, "Back to Dashboard while its list loads");
  await back.stop();
  await ready();
  checks.expect(await dashboard(page), { tiles: ["1", "0", "0"], line: "Showing 1-1 of 1 session.", emptyCard: false, quotes: 1 }, "the Dashboard with its list");

  // A search typed while the list loads draws the Dashboard again.
  const again = await new HeldAnswers(page, [LIST]).start();
  await page.reload();
  await again.until(() => again.asked.length);
  await page.waitForFunction(() => typeof elements !== "undefined", null, WAIT);
  await page.evaluate(() => { elements.dashboardSearchInput.value = "synthetic"; elements.dashboardSearchInput.dispatchEvent(new Event("input", { bubbles: true })); });
  checks.expect(await dashboard(page), LOADING, "the Dashboard drawn again while its list loads");
  await again.stop();
  await ready();

  // A list that cannot be read is said as before, and nothing goes on saying that it loads.
  const fail = (route) => (route.request().method() === "GET" ? route.fulfill({ status: 500, json: { status: "failed", errors: ["Synthetic"] } }) : route.fallback());
  await page.route(`**${LIST}`, fail);
  await page.reload();
  await ready();
  checks.expect(await dashboard(page), { tiles: ["0", "0", "0"], line: "Sessions could not be loaded.", emptyCard: false, quotes: 0 }, "a list that cannot be read");
  await page.unroute(`**${LIST}`, fail);
}

// The page asks who is signed in, for the profiles and for the list at once, and each of them once. A refresh on a quote
// needs no list.
async function asked(checks) {
  const { page, flow } = checks;
  const all = [SESSION, PROFILES, LIST];
  await signOut(page);
  const held = await new HeldAnswers(page, all).start();
  await signIn(page, checks.run.server.baseUrl);
  await held.until(() => held.asked.length >= 3);
  checks.expect([[...held.asked].sort(), held.answered], [[...all].sort(), []], "what a sign-in asks before the first answer");
  // The two others say nothing before it is known who is signed in.
  held.letGo(PROFILES, LIST);
  await held.until(() => held.answered.length >= 2);
  await page.waitForTimeout(300);
  checks.expect([await dashboard(page), await page.evaluate(() => [state.browserRecoveryScope, state.profiles.length, state.quoteSessions.length])],
    [LOADING, ["", 0, 0]], "the page before the session's answer");
  held.letGo(SESSION);
  await opened(page);
  checks.expect([...held.asked].sort(), [...all].sort(), "a sign-in asks something twice");
  await held.stop();

  await checks.priced();
  await flow.idle();
  const refresh = await new HeldAnswers(page, all).start();
  refresh.letGo();
  await flow.refresh();
  await flow.idle();
  checks.expect([...refresh.asked].sort(), [PROFILES, SESSION], "a refresh on a quote");
  await refresh.stop();
}

// Another person signs in while this window's questions are on their way: the first person's answers are thrown away.
async function another(checks) {
  const { page, flow, run } = checks;
  await checks.priced({ customer: "Synthetic First Person Pte Ltd", project: "Synthetic Booth", projectNumber: "SQ-FIRST" });
  const id = await flow.quoteId();
  await flow.toDashboard();
  await opened(page);
  const seen = await watchFor(page, "Synthetic First Person");
  const held = await new HeldAnswers(page, [SESSION, PROFILES, LIST], { unsent: [SESSION] }).start();
  held.letGo(PROFILES, LIST);
  await page.reload();
  await page.waitForFunction(() => typeof browserTabRecovery !== "undefined", null, WAIT);
  await held.until(() => held.answered.length >= 2, 5);
  // This window does not hear of it, as one the browser had put to sleep.
  await page.evaluate(() => { browserTabRecovery.onSignOut = () => {}; browserTabRecovery.onSignIn = () => {}; });
  const other = await page.context().newPage();
  await other.goto(run.server.baseUrl);
  await signOut(other);
  await signIn(other, run.server.baseUrl, ...ANOTHER_PERSON);
  await opened(other);
  await held.stop();
  await opened(page);
  const after = await page.evaluate((id) => ({ email: state.staffEmail, quotes: state.quoteSessions.length, quote: state.quoteSessionId || "",
    stored: Object.keys(localStorage).filter((key) => localStorage.getItem(key).includes(id)) }), id);
  checks.expect([after, (await seen()).words], [{ email: ANOTHER_PERSON[0], quotes: 0, quote: "", stored: [] }, false], "another person's sign-in shows or keeps the first person's work");

  // And one after the other in the same window.
  await signOut(page);
  await signIn(page, run.server.baseUrl);
  await opened(page);
  checks.expect((await dashboard(page)).quotes, 1, "the first person's list"); // so there is something to show
  await signOut(page);
  await signIn(page, run.server.baseUrl, ...ANOTHER_PERSON);
  await opened(page);
  checks.expect([(await dashboard(page)).quotes, (await seen()).words], [0, false], "the next person at this computer sees the first one's quotes");
}

// The session has ended: the page moves to the sign-in once, on the session's answer alone, with no message over it.
async function ended(checks) {
  const { page, run } = checks;
  const seen = await watchFor(page, "Synthetic");
  await opened(page);
  const moves = [];
  page.on("framenavigated", (frame) => { if (frame === page.mainFrame()) moves.push(new URL(frame.url()).pathname); });
  const held = await new HeldAnswers(page, [SESSION, PROFILES, LIST], { unsent: [SESSION, PROFILES, LIST] }).start();
  await page.reload();
  await held.until(() => held.asked.length >= 3, 5);
  await run.api(page, "POST", "/logout");
  held.letGo(PROFILES, LIST);
  await held.until(() => held.answered.length >= 2, 5);
  await page.waitForTimeout(500);
  checks.expect([moves, (await seen()).message], [["/"], ""], "the page before the session's answer");
  held.letGo(SESSION);
  await page.waitForURL("**/login", WAIT);
  await page.waitForTimeout(500);
  checks.expect(moves, ["/", "/login"], "an ended session moves to the sign-in once");
}

// An early list that waited too long for the session's answer is asked for again.
async function waited(checks) {
  const { page, flow, run } = checks;
  await checks.priced();
  const id = await flow.quoteId();
  await flow.toDashboard();
  await opened(page);
  const held = await new HeldAnswers(page, [SESSION, LIST]).start();
  held.letGo(LIST);
  await page.reload();
  await held.until(() => held.answered.length, 5);
  const { status } = await run.api(page, "DELETE", `/api/quote-sessions/${id}`);
  checks.expect(status, 200, "the quote was not deleted meanwhile");
  await page.waitForTimeout(5200);
  await held.stop();
  await opened(page);
  checks.expect((await dashboard(page)).quotes, 0, "the Dashboard shows a list from before");
}

// A refresh while an Excel is made: the Dashboard then has the new file.
async function made(checks) {
  const { page, flow } = checks;
  await checks.priced();
  await flow.idle();
  await page.locator("#sideDownloadButton").click();
  await page.waitForFunction(() => state.activeJob?.type === "generate" && state.activeJob.phase === "running", null, WAIT);
  await flow.refresh();
  await flow.idle();
  await page.locator("#excelGeneratingCloseButton").click(); // the file is ready
  await flow.toDashboard();
  await opened(page);
  checks.expect((await dashboard(page)).tiles, ["1", "1", "1"], "the Dashboard after a refresh during an Excel");
}

// The quote this page keeps, saved whole: the Dashboard opens without asking the server for it, so no late answer about it can
// change what staff do next. Opening it reads it first.
async function kept(checks) {
  const { page, flow, run } = checks;
  await checks.priced();
  const first = await flow.quoteId();
  await flow.toDashboard();
  await opened(page);
  await checks.priced({ customer: "Synthetic Second Pte Ltd", project: "Synthetic Hall", projectNumber: "SQ-SECOND" });
  const second = await flow.quoteId();
  await flow.toDashboard();
  await opened(page);
  const held = await new HeldAnswers(page, [`${LIST}/${second}`]).start();
  const customer = () => page.evaluate(() => [state.quoteSessionId, elements.clientName.value]);
  // A page that waits for the kept quote is let go in the end, so that what comes after is still checked.
  const refresh = async (how) => {
    await page.reload();
    const free = await opened(page).then(() => true, () => false);
    checks.expect([free, free && (await dashboard(page)).quotes], [true, 2], `the Dashboard waits for the kept quote ${how}`);
  };
  await refresh("after a refresh");
  await page.locator("#newQuoteButton").click();
  await page.locator("#imageIntake").waitFor({ state: "visible", ...WAIT });
  await page.locator("#knownDetails").fill("Synthetic new quote words");
  held.letGo();
  await page.waitForTimeout(1500);
  checks.expect(await page.evaluate(() => [state.activeAppView, state.quoteSessionId || "", elements.knownDetails.value, elements.clientName.value]),
    ["quote", "", "Synthetic new quote words", ""], "a late answer about the kept quote changed a new quote");
  await held.stop();

  // The same with Modify on another quote.
  await page.evaluate(() => { elements.knownDetails.value = ""; });
  await page.locator("#backToDashboardButton").click();
  await opened(page);
  await run.openDashboardQuote(page, second);
  await flow.toDashboard();
  await opened(page);
  const again = await new HeldAnswers(page, [`${LIST}/${second}`]).start();
  await refresh("before another is opened");
  await run.openDashboardQuote(page, first);
  again.letGo();
  await page.waitForTimeout(1500);
  checks.expect(await customer(), [first, "Synthetic Customer Pte Ltd"], "a late answer about the kept quote changed another quote");
  await again.stop();

  // Changed on another computer meanwhile: the Dashboard does not wait, and opening it waits for the newer one.
  await flow.toDashboard();
  await opened(page);
  const other = await flow.secondBrowser(first);
  await other.typePrice(FLOOR, "44");
  await other.idle();
  await other.page.context().close();
  const newer = await new HeldAnswers(page, [`${LIST}/${first}`]).start();
  await page.reload();
  await opened(page);
  const opening = run.openDashboardQuote(page, first);
  await newer.until(() => newer.asked.length);
  await page.waitForTimeout(500);
  checks.expect(await page.evaluate(() => [state.activeAppView, state.quoteSessionRestoreBusy]), ["dashboard", true], "opening the kept quote does not wait for the server");
  await newer.stop();
  await opening;
  checks.expect(await page.evaluate((floor) => state.outputRows.find((row) => row.description === floor).effective_unit_price, FLOOR), 44, "the kept quote opens without a change made elsewhere");
}

// Signing in again with a quote left open. With nothing unsaved the Dashboard opens without that quote's answer; with a
// change the server never had, the quote is compared and saved first, as before.
async function again(checks) {
  const { page, flow, run } = checks;
  await checks.priced();
  await flow.idle();
  const id = await flow.quoteId();
  const endSession = async () => {
    await run.api(page, "POST", "/logout");
    await page.reload(); // the server's own page asks to sign in
  };
  await endSession();
  const held = await new HeldAnswers(page, [`${LIST}/${id}`]).start();
  await signIn(page, run.server.baseUrl);
  const free = await opened(page).then(() => true, () => false);
  checks.expect([free, held.asked, (await dashboard(page)).quotes, await page.evaluate(() => state.activeAppView)], [true, [], 1, "dashboard"],
    "a new sign-in waits for the quote left open, though all of it is saved");
  await held.stop();

  await run.openDashboardQuote(page, id);
  await run.openPanel(page, "output");
  const fail = (route) => (route.request().method() === "POST" ? route.abort() : route.fallback());
  await page.route(`**${LIST}`, fail);
  const editor = await flow.openPriceEditor(FLOOR);
  await editor.fill("33");
  await editor.press("Enter");
  await page.waitForTimeout(900);
  await endSession();
  await page.unroute(`**${LIST}`, fail);
  await signIn(page, run.server.baseUrl);
  await opened(page);
  await flow.idle();
  checks.expect([(await checks.quote(id)).draft_state.outputRows.find((row) => row.description === FLOOR).effective_unit_price, await page.evaluate(() => state.activeAppView)],
    [33, "dashboard"], "a change that was not saved before the sign-in ended is lost");
}

await new FinishedQuoteChecks("fast-sign-in").runPart({ loading, asked, another, ended, waited, made, kept, again });
