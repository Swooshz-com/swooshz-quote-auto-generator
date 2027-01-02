// Signing in, the Dashboard and opening a quote wait only for what they need (#429 row 3). Answers of the server are held
// back and their order read, never seconds. Each part is a run of its own on database storage, as live keeps quotes.
// Synthetic data, mocked AI reply, loopback only, no paid AI.
import { signIn } from "./internal-password-browser-test.mjs";
import { DETAILS, DRAFT, FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { QuoteFlow } from "./lib/quote-flow-steps.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";
import { duplicateQuote, syntheticPdf } from "./lib/synthetic-quote-run.mjs";

const SESSION = "/api/session";
const PROFILES = "/api/profiles";
const LIST = "/api/quote-sessions";
const FLOOR = "sqm synthetic vinyl floor finish";
const WAIT = { timeout: 30000 };
const ANOTHER_PERSON = ["alpha-operator" + "@" + "example.test", "synthetic-browser-operator-password"];

// The page's GET requests for these paths: which were asked, in order, and their answers held back until let go. unsent:
// the paths whose question itself waits, so the server answers it as things are when it is let go. only: which of them.
class HeldAnswers {
  constructor(page, paths, { unsent = [], only = () => true } = {}) {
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
      if (route.request().method() !== "GET" || !this.waiting.has(pathname) || !only(route.request())) return route.fallback();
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

  // The first person's sign-in ran out with a quote open, so no sign-out cleared this browser. What they left is gone before
  // the page has the next person's profiles or list to show.
  await signOut(page);
  await signIn(page, run.server.baseUrl);
  await opened(page);
  await run.openDashboardQuote(page, id);
  await flow.idle();
  const left = () => page.evaluate((id) => Object.keys(localStorage).filter((key) => localStorage.getItem(key).includes(id)).length, id);
  checks.expect(await left() > 0, true, "the first person's open quote is not kept in this browser"); // so there is something to clear
  await page.context().clearCookies();
  const next = await new HeldAnswers(page, [PROFILES, LIST]).start();
  await signIn(page, run.server.baseUrl, ...ANOTHER_PERSON);
  await page.waitForFunction(() => typeof state !== "undefined" && state.staffEmail, null, WAIT);
  await page.waitForTimeout(500);
  checks.expect([await left(), next.answered], [0, []], "the first person's work is still here once the next one is known");
  await next.stop();
  await opened(page);
  checks.expect([await dashboard(page).then(({ quotes }) => quotes), await page.evaluate(() => state.quoteSessionId || ""), (await seen()).words], [0, "", false],
    "the next person sees what the first one left open");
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

// The Upload step's files: name by name whether a picture is drawn, and whether any is called unavailable or missing.
const pictures = (page) => page.evaluate(() => ({
  drawn: [...document.querySelectorAll("#fileList .file-item")].map((item) => Boolean(item.querySelector("img.file-thumb"))),
  unavailable: /unavailable|Not uploaded/.test(elements.fileList.textContent),
}));
const drawn = (page, count) => page.waitForFunction((count) => document.querySelectorAll("#fileList img.file-thumb").length === count, count, { timeout: 15000 }).catch(() => {});
const unsaved = (page) => page.evaluate(() => [draftFileContents.listIsOwed(), quoteHasUnsentChange(), currentQuoteSessionIsRestoredFromDashboard() && restoredQuoteSessionHasChanged()]);
const contents = (files) => files.map((file) => [file.session_file_key, file.data_url]);
// A quote with four pictures and a logo, left for the Dashboard. The read of its pictures' contents is held on opening it.
class PicturedQuote {
  static async make(checks) {
    const { page, flow, run } = checks;
    const more = [];
    // The server keeps a long name cut short.
    for (const width of [320, 330, 340]) more.push({ name: `synthetic-side-${width}${width === 340 ? "r".repeat(190) : ""}.png`, mimeType: "image/png", buffer: await run.png(page, width, 200) });
    await checks.priced(DETAILS, more);
    await flow.idle();
    const quote = new PicturedQuote();
    Object.assign(quote, { checks, id: await flow.quoteId() });
    quote.files = (await checks.quote(quote.id)).draft_files;
    await flow.toDashboard();
    await opened(page);
    return quote;
  }

  async open({ unsent = false, id = this.id } = {}) {
    const { page, run } = this.checks;
    const path = `${LIST}/${id}`;
    this.held = await new HeldAnswers(page, [path], { unsent: unsent ? [path] : [], only: (request) => !request.headers()["x-sqag-pictures"] }).start();
    const first = page.waitForResponse((response) => new URL(response.url()).pathname === path && response.request().headers()["x-sqag-pictures"] === "later", WAIT);
    await run.openDashboardQuote(page, id, { picturesFollow: true });
    return (await (await first).json()).quote_session;
  }

  // All the page keeps of the quote's files but their contents, and the draft it compares with the saved one.
  kept() {
    const facts = ({ data_url, ...file }) => Object.entries(file).sort(([a], [b]) => (a < b ? -1 : 1));
    return this.checks.page.evaluate(() => ({ images: state.images, logo: [state.headerLogo], held: draftFileContents.server.files, draft: quoteSessionDraftComparisonKey() }))
      .then(({ images, logo, held, draft }) => ({ images: images.map(facts), logo: logo.map(facts), held: held.map(facts), draft }));
  }

  // The quote opened with its pictures in the first answer, as before they followed.
  async openWhole() {
    const { page, run } = this.checks;
    const path = `**${LIST}/${this.id}`;
    const whole = (route) => { const { "x-sqag-pictures": later, ...headers } = route.request().headers(); return route.continue({ headers }); };
    await page.route(path, whole);
    await run.openDashboardQuote(page, this.id);
    await page.unroute(path, whole);
  }

  // What this page sends from now on: every save and every job.
  watch() {
    const sent = [];
    this.checks.page.on("request", (request) => {
      if (request.method() === "POST" && /\/api\/(jobs|quote-sessions)$/.test(new URL(request.url()).pathname)) sent.push(request.postDataJSON());
    });
    return sent;
  }
}

// A quote opens at once and its pictures follow. Meanwhile the Excel, a Re and an analysis go on without the contents,
// nothing is called unavailable, and nothing counts as changed.
async function pictured(checks) {
  const { page, flow } = checks;
  const quote = await PicturedQuote.make(checks);
  // Opened either way, the page keeps the same of the quote's files: at once, and once the pictures are here.
  const back = async () => { await flow.toDashboard(); await opened(page); };
  await quote.openWhole();
  const whole = await quote.kept();
  await back();
  await quote.open();
  const early = await quote.kept();
  checks.expect([early.images, early.logo, early.draft], [whole.images, whole.logo, whole.draft], "what the page keeps of the files while the pictures are on their way");
  await quote.held.stop();
  await drawn(page, 4);
  checks.expect(await quote.kept(), whole, "what the page keeps of the files once the pictures are here");
  await back();
  const first = await quote.open();
  checks.expect(first.draft_files.map((file) => [file.file_role, "data_url" in file]), [...Array(4).fill(["reference", false]), ["quote_company_logo", true]], "the first answer brings the pictures' contents");
  checks.expect([await pictures(page), await unsaved(page)], [{ drawn: [false, false, false, false], unavailable: false }, [false, false, false]], "the quote while its pictures are on their way");
  const sent = quote.watch();
  const byName = (type) => sent.filter((body) => body.type === type).map((body) => body.payload.images.map((image) => [Boolean(image.session_file_key), image.data_url || ""]));
  const named = [Array(4).fill([true, ""])];
  for (const panel of ["customer", "images", "output"]) await checks.run.openPanel(page, panel);
  await flow.idle();
  checks.expect(sent.length, 0, "going through the steps while the pictures are on their way saves the quote");
  await flow.excel();
  checks.expect(byName("generate"), named, "the Excel while the pictures are on their way");
  await flow.revise("vinyl", "Make it thicker", { text: "sqm synthetic vinyl floor finish, thicker", tag: null, quantity: 8, unit: "sqm" });
  // A Re names its pictures only, here or not (#429).
  checks.expect(sent.filter((body) => body.type === "basis_chat").map((body) => body.payload.images.map((image) => Object.keys(image))), [Array(4).fill(["name", "type"])], "a Re while the pictures are on their way");
  await flow.analyseAgain(DRAFT);
  checks.expect(byName("draft"), named, "an analysis while the pictures are on their way");
  checks.expect(sent.filter((body) => "draft_files" in body).length, 0, "a save while the pictures are on their way sends a file list");
  checks.expect((await pictures(page)).unavailable, false, "a picture on its way is called unavailable");
  await quote.held.stop();
  await drawn(page, 4);
  await flow.idle();
  checks.expect([await pictures(page), await unsaved(page)], [{ drawn: [true, true, true, true], unavailable: false }, [false, false, false]], "the quote once its pictures are here");
  checks.expect(await page.evaluate(() => state.images.map((image) => [image.session_file_key, image.data_url])), contents(quote.files.slice(0, 4)), "the pictures on the page");
  checks.expect(contents((await checks.quote(quote.id)).draft_files), contents(quote.files), "the server's files afterwards");
}

// What staff do while the pictures are on their way stays, and so do the pictures: a file added, one taken out, another
// quote opened, a picture taken out on another computer, and a read that fails.
async function changing(checks) {
  const { page, flow, run } = checks;
  await checks.priced({ customer: "Synthetic Other Pte Ltd", project: "Synthetic Hall", projectNumber: "SQ-OTHER" },
    [{ name: "synthetic-plans.pdf", mimeType: "application/pdf", buffer: syntheticPdf(96) }]);
  const other = await flow.quoteId();
  await flow.toDashboard();
  await opened(page);
  const quote = await PicturedQuote.make(checks);
  const saved = async () => (await checks.quote(quote.id)).draft_files;
  const back = async () => { await flow.idle(); await flow.toDashboard(); await opened(page); };

  await quote.open();
  await run.openPanel(page, "images");
  await page.locator("#imageInput").setInputFiles({ name: "synthetic-added.png", mimeType: "image/png", buffer: await run.png(page, 350, 200) });
  await page.locator("#fileList .file-item").nth(4).waitFor({ state: "visible" });
  checks.expect(await pictures(page), { drawn: [false, false, false, false, true], unavailable: false }, "a file added while the pictures are on their way");
  await quote.held.stop();
  await drawn(page, 5);
  await back();
  const five = await saved();
  checks.expect([five.length, contents(five).filter(([key]) => quote.files.some((file) => file.session_file_key === key))], [6, contents(quote.files)], "the files saved with one more");

  await quote.open();
  await run.openPanel(page, "images");
  await page.locator('#fileList [data-remove-image="1"]').click();
  await quote.held.stop();
  await drawn(page, 4);
  await back();
  checks.expect(contents(await saved()), contents(five.filter((file, index) => index !== 1)), "the files saved with one less");

  // Another quote is opened while the first one's pictures are on their way.
  await quote.open();
  await flow.toDashboard();
  await opened(page);
  await run.openDashboardQuote(page, other, { picturesFollow: true });
  await drawn(page, 1);
  const shown = () => page.evaluate(() => [state.quoteSessionId, elements.clientName.value, state.images.map((image) => [image.name, image.data_url.length])]);
  const before = await shown();
  await quote.held.stop();
  await page.waitForTimeout(1500);
  checks.expect([await shown(), await unsaved(page)], [before, [false, false, false]], "late pictures changed another quote");
  // And the first one again at once, before its earlier read ended.
  await flow.toDashboard();
  await opened(page);
  await quote.open();
  await flow.toDashboard();
  await opened(page);
  await run.openDashboardQuote(page, quote.id, { picturesFollow: true });
  checks.expect((await pictures(page)).unavailable, false, "a quote opened twice calls its pictures unavailable");
  await quote.held.stop();
  await drawn(page, 4);
  checks.expect((await pictures(page)).drawn, Array(4).fill(true), "the pictures of a quote opened twice");
  await back();

  // One taken out on another computer meanwhile is not this page's change.
  await quote.open({ unsent: true });
  const second = await flow.secondBrowser(quote.id);
  await run.openPanel(second.page, "images");
  await second.page.locator('#fileList [data-remove-image="0"]').click();
  await second.idle();
  await second.page.context().close();
  const sent = quote.watch();
  await quote.held.stop();
  await drawn(page, 3);
  await page.waitForTimeout(1500);
  checks.expect([await pictures(page), await unsaved(page), sent.length], [{ drawn: [false, true, true, true], unavailable: true }, [false, false, false], 0], "a picture taken out on another computer");
  await back();

  // The page limit counts the pages of a PDF that is on its way.
  await quote.open({ id: other });
  await run.openPanel(page, "images");
  await page.locator("#imageInput").setInputFiles({ name: "synthetic-one-more.pdf", mimeType: "application/pdf", buffer: syntheticPdf(1) });
  await page.waitForTimeout(500);
  await quote.held.stop();
  // One let in gives no message to wait for.
  await page.waitForFunction(() => !elements.stepMessagePopup.hidden || state.images.length > 2, null, { timeout: 60000 });
  if (await page.evaluate(() => state.images.length) !== 2) throw new Error("FAULT a PDF over the page limit was added");
  await checks.saidSomething(/PDF references can have up to 96 pages in total/, "a PDF over the page limit");
  await back();

  // Contents that cannot be read: today's words, and nothing of the quote is lost.
  const path = `**${LIST}/${quote.id}`;
  const fail = (route) => (route.request().method() === "GET" && !route.request().headers()["x-sqag-pictures"]
    ? route.fulfill({ status: 503, json: { status: "failed", errors: ["Synthetic"] } }) : route.fallback());
  const three = contents(await saved());
  await page.route(path, fail);
  await run.openDashboardQuote(page, quote.id, { picturesFollow: true });
  await page.waitForFunction(() => elements.fileList.textContent.includes("unavailable"), null, { timeout: 15000 }).catch(() => {});
  checks.expect([await pictures(page), await unsaved(page)], [{ drawn: [false, false, false], unavailable: true }, [false, false, false]], "pictures that cannot be read");
  await page.unroute(path, fail);
  await checks.changeProjectNumber();
  await flow.idle();
  await drawn(page, 3);
  checks.expect([(await pictures(page)).drawn, contents(await saved())], [[true, true, true], three], "the pictures after the next save");
}

const choose = (page, ...files) => page.locator("#imageInput").setInputFiles(files);
const pdfFile = (name, pages) => ({ name, mimeType: "application/pdf", buffer: syntheticPdf(pages) });
const pictureFile = async (checks, name, width) => ({ name, mimeType: "image/png", buffer: await checks.run.png(checks.page, width, 200) });
const follows = (request) => request.method() === "GET" && !request.headers()["x-sqag-pictures"];
const leave = async ({ page, flow }) => { await flow.idle(); await flow.toDashboard(); await opened(page); };
const comesTrue = (page, test, value) => page.waitForFunction(test, value, { timeout: 20000 }).then(() => true, () => false);

// Two files chosen one after the other while a PDF of the quote is on its way: places and pages count once it is here.
async function limits(checks) {
  const { page, flow, run } = checks;
  const names = () => page.evaluate(() => state.images.map((image) => image.name));
  const quoteOf = async (project, files) => {
    await checks.priced({ customer: `Synthetic ${project} Pte Ltd`, project: "Synthetic Hall", projectNumber: project }, files);
    await flow.idle();
    const quote = Object.assign(new PicturedQuote(), { checks, id: await flow.quoteId() });
    await leave(checks);
    await quote.open();
    await run.openPanel(page, "images");
    return quote;
  };
  // expected: the files the quote then has. words: what the page says of the one it turned away.
  const settle = async (quote, expected, words, message) => {
    await quote.held.stop();
    await comesTrue(page, () => !state.browserRecoveryFileOperations && !draftFileContents.unloaded().length);
    checks.expect([await names(), words.test(await checks.said())], [expected, true], message);
    await checks.closeMessage();
    await leave(checks);
    checks.expect((await checks.quote(quote.id)).draft_files.filter((file) => file.file_role === "reference").map((file) => file.name), expected, `saved: ${message}`);
  };

  const pages = await quoteOf("SQ-PAGES", [pdfFile("synthetic-one.pdf", 1)]);
  const before = await names();
  await choose(page, pdfFile("synthetic-sixty.pdf", 60));
  await choose(page, pdfFile("synthetic-seventy.pdf", 70));
  await page.waitForTimeout(500);
  await settle(pages, [...before, "synthetic-sixty.pdf"], /up to 96 pages in total/, "two PDFs of 60 and 70 pages chosen while a PDF is on its way");

  // An analysis asked for while a chosen PDF waits for those pictures waits too, and all the files go.
  await pages.open();
  await run.openPanel(page, "images");
  await choose(page, pdfFile("synthetic-three.pdf", 3));
  const sent = pages.watch();
  await run.openPanel(page, "basis");
  await page.locator("#analyseAgainButton").click();
  await page.waitForTimeout(500);
  const waiting = () => page.evaluate(() => [elements.dashboardLoadingTitle.textContent, elements.dashboardLoadingModal.hidden, elements.analysisConfirmModal.hidden]);
  checks.expect(await waiting(), ["A file is still being read.", false, true], "an analysis asked for while a chosen PDF waits");
  await pages.held.stop();
  await page.locator("#analysisConfirmStartButton").click();
  await comesTrue(page, () => state.activeJob);
  await flow.idle();
  checks.expect(sent.filter((body) => body.type === "draft").map((body) => body.payload.images.map((image) => image.name)), [[...before, "synthetic-sixty.pdf", "synthetic-three.pdf"]], "the files of that analysis");
  await leave(checks);

  const side = [];
  for (const width of [310, 320, 330, 340, 350]) side.push(await pictureFile(checks, `synthetic-p-${width}.png`, width));
  const places = await quoteOf("SQ-PLACES", [pdfFile("synthetic-one.pdf", 1), ...side]);
  const seven = await names();
  await choose(page, pdfFile("synthetic-added.pdf", 2));
  await choose(page, await pictureFile(checks, "synthetic-added.png", 360));
  await comesTrue(page, () => state.images.length === 8);
  checks.expect(seven.length, 7, "the files before");
  await settle(places, [...seven, "synthetic-added.png"], /1 file skipped because the maximum is 8/, "a PDF and then a picture for the one free place");
}

const NOT_COPIED = "4 files could not be copied, because the other quote no longer has them. Add them again. Code: NOT_FOUND.";

// A browser that never had the quote's pictures opens it, and they stay on their way until held stops.
async function openedWithoutPictures({ run }, { id }, address, unsent = [`${LIST}/${id}`]) {
  const fresh = await run.signedInPage({ address });
  await opened(fresh);
  let reads = 0;
  const held = await new HeldAnswers(fresh, [`${LIST}/${id}`], { only: (request) => follows(request) && (reads += 1) === 1, unsent }).start();
  await run.openDashboardQuote(fresh, id, { picturesFollow: true });
  return { fresh, held };
}

// The message over the page: its title and words, or nothing.
const notice = (page) => page.evaluate(() => (elements.excelGeneratingModal.hidden ? [] : [elements.excelGeneratingTitle.textContent, elements.excelGeneratingMessage.textContent]));
const copiedWithoutFiles = async (page, copy) => ["Saved as a new quote",
  `Your work is saved as a new quote, Ref ${await page.evaluate((id) => dashboardShortSessionReference({ session_id: id }), copy)}. The other quote was not changed. ${NOT_COPIED}`];

// A quote deleted on another computer before its pictures were here: its copy has what can still be had, and staff read
// what cannot. The same files chosen again are in the copy.
async function copied(checks) {
  const { page, run } = checks;
  const quote = await PicturedQuote.make(checks);
  const path = `${LIST}/${quote.id}`;
  const freshWithout = (address, unsent) => openedWithoutPictures(checks, quote, address, unsent);
  // A copy of a quote left while its pictures were on their way has them all, also once that late answer is here.
  const early = await freshWithout("203.0.113.73", []);
  await leave({ page: early.fresh, flow: new QuoteFlow(run, early.fresh) });
  const { id: whole } = await duplicateQuote(early.fresh, quote.id);
  const idle = () => new QuoteFlow(run, early.fresh).idle();
  const inCopy = async () => (await checks.quote(whole)).draft_files.map((file) => [file.name, file.file_role, file.data_url]);
  const all = quote.files.map((file) => [file.name, file.file_role, file.data_url]);
  await idle();
  const atOnce = await inCopy();
  await early.held.stop();
  await early.fresh.waitForTimeout(500);
  await idle();
  checks.expect([await early.fresh.evaluate(() => state.quoteSessionId) === whole, atOnce, await inCopy(), await unsaved(early.fresh)], [true, all, all, [false, false, false]],
    "the copy of a quote left while its pictures were on their way");
  await early.fresh.context().close();

  const { fresh, held } = await freshWithout("203.0.113.71"), beside = await freshWithout("203.0.113.72");
  await run.api(page, "DELETE", path);
  await held.stop();
  await beside.held.stop();
  await run.openPanel(fresh, "customer");
  await fresh.locator("#projectNumberEditor").fill("SQ-CHANGED");
  await fresh.locator("#projectNumberEditor").press("Tab");
  await fresh.getByRole("button", { name: "Save as a new quote" }).click();
  await comesTrue(fresh, () => elements.excelGeneratingTitle.textContent === "Saved as a new quote" && !elements.excelGeneratingModal.hidden);
  const message = await fresh.locator("#excelGeneratingMessage").textContent();
  const copy = await fresh.evaluate(() => state.quoteSessionId);
  const roles = async () => (await (await fresh.request.get(`${run.server.baseUrl}${LIST}/${copy}`)).json()).quote_session.draft_files.map((file) => file.file_role);
  checks.expect([copy !== quote.id, await roles()], [true, ["quote_company_logo"]], "the copy of a quote deleted before its pictures were here");
  if (!message.includes(NOT_COPIED)) throw new Error(`FAULT the copy lost its pictures without a word: ${message}`);
  await fresh.locator("#excelGeneratingCloseButton").click();
  await fresh.reload();
  await opened(fresh);
  checks.expect(await notice(fresh), [], "files that could not be copied are said again after a refresh");
  await run.openPanel(fresh, "images");
  await choose(fresh, await pictureFile(checks, "synthetic-side-320.png", 320));
  await comesTrue(fresh, () => !draftFileContents.listIsOwed() && state.images.some((image) => image.data_url));
  checks.expect([(await pictures(fresh)).drawn, await roles()], [[false, true, false, false], ["reference", "quote_company_logo"]], "a missing picture chosen again");
  await fresh.context().close();

  // The copy is made, and its last save is refused too: one message says both.
  const other = beside.fresh;
  await run.openPanel(other, "output");
  const price = await new QuoteFlow(run, other).openPriceEditor(FLOOR);
  await price.fill("33");
  await price.press("Enter");
  const save = other.getByRole("button", { name: "Save as a new quote" });
  await save.waitFor({ state: "visible", ...WAIT });
  let saves = 0;
  await other.route(`**${LIST}`, (route) => (route.request().method() === "POST" && (saves += 1) === 2 ? route.fulfill({ status: 500, json: { status: "failed", errors: ["Synthetic"] } }) : route.fallback()));
  await save.click();
  await comesTrue(other, () => !appIsBusy() && !state.quoteSessionRestoreBusy && !elements.excelGeneratingModal.hidden);
  const both = await other.evaluate(() => [elements.excelGeneratingTitle.textContent, elements.excelGeneratingMessage.textContent]);
  checks.expect([saves >= 2, both[0], /^Your work is in a new quote now, Ref [0-9A-Z-]{8}\. Its last save did not go through/.test(both[1]), both[1].endsWith(NOT_COPIED)], [true, "Quote not saved", true, true], `the copy's refused last save and its missing files are not said together (${both[1]})`);
  // The next save goes through: the files are still missing, so the box stays.
  await other.evaluate(() => queueQuoteSessionDraftStateSave({ sessionStateSaved: true, delay: 0 }));
  await comesTrue(other, () => !refusedQuoteSave.own().unsent && !quoteHasUnsentChange());
  checks.expect([saves >= 3, await other.evaluate(() => [elements.excelGeneratingModal.hidden, elements.excelGeneratingMessage.textContent])], [true, [false, both[1]]], "the box that names the missing files closed by itself");
  await other.context().close();
}

// A change is refused, as the quote was deleted, and the sign-in ends with the first save of its copy. Returns what tells the copy's id.
async function endsSignInWhileCopying({ run }, page) {
  await run.openPanel(page, "customer");
  await page.locator("#projectNumberEditor").fill("SQ-CHANGED");
  await page.locator("#projectNumberEditor").press("Tab");
  const save = page.getByRole("button", { name: "Save as a new quote" });
  await save.waitFor({ state: "visible", ...WAIT });
  let copy = "";
  await page.route(`**${LIST}`, async (sent) => {
    if (sent.request().method() !== "POST" || copy) return sent.fallback();
    copy = sent.request().postDataJSON().session_id;
    await run.api(page, "POST", "/logout");
    return sent.fallback();
  });
  await save.click();
  return () => copy;
}
const filesOf = async (checks, id) => (await checks.quote(id)).draft_files.map((file) => file.file_role);

// The sign-in ends while the copy of a deleted quote is saved: once the same person is back, the page says which quote their
// work is in and how many files it lacks, once. A copy that has all its files says nothing.
async function copiedSignedOut(checks) {
  const { page, run } = checks;
  const quote = await PicturedQuote.make(checks);
  const { fresh, held } = await openedWithoutPictures(checks, quote, "203.0.113.71");
  const whole = await run.signedInPage({ address: "203.0.113.72" });
  await opened(whole);
  await run.openDashboardQuote(whole, quote.id);
  await run.api(page, "DELETE", `${LIST}/${quote.id}`);
  await held.stop();
  // Returns the copy's id, with the same person signed in again.
  const signedOutWhileSaving = async (one) => {
    const copy = await endsSignInWhileCopying(checks, one);
    await one.waitForURL("**/login", WAIT);
    await signIn(one, run.server.baseUrl);
    await opened(one);
    await new QuoteFlow(run, one).idle();
    return copy();
  };

  const copy = await signedOutWhileSaving(fresh);
  const said = await notice(fresh);
  checks.expect([await fresh.evaluate(() => state.activeAppView), copy !== quote.id, await filesOf(checks, copy)], ["dashboard", true, ["quote_company_logo"]], "the copy whose save ended the sign-in");
  checks.expect(said, await copiedWithoutFiles(fresh, copy), "files that could not be copied are not said after a new sign-in");
  await fresh.screenshot({ path: `${run.runRoot}/not-copied.png` });
  if (said.length) await fresh.locator("#excelGeneratingCloseButton").click();
  await fresh.reload();
  await opened(fresh);
  checks.expect(await notice(fresh), [], "files that could not be copied are said again");
  await fresh.context().close();

  const second = await signedOutWhileSaving(whole);
  checks.expect([await notice(whole), (await filesOf(checks, second)).length], [[], quote.files.length], "a copy that has all its files says that some are missing");
  await whole.context().close();
}

// The connection fails while the pictures are on their way. Lost once, they are asked for again; and a file added meanwhile
// is saved without another step once they are here: after a read that ran into its limit, and after an Excel that failed.
async function lost(checks) {
  const { page, flow, run } = checks;
  const quote = await PicturedQuote.make(checks);
  const path = `**${LIST}/${quote.id}`;
  const unavailable = await watchUnavailable(page);
  // drop: which reads of the pictures get no answer (abort) or none for good (stall).
  const during = async (drop, work) => {
    let reads = 0;
    const route = (one) => {
      if (!follows(one.request())) return one.fallback();
      reads += 1;
      const how = drop(reads);
      return how === "lost" ? one.abort("connectionreset") : how === "never" ? undefined : one.fallback();
    };
    await page.route(path, route);
    await work();
    await page.unroute(path, route);
    return reads;
  };
  const allDrawn = (count) => comesTrue(page, (count) => document.querySelectorAll("#fileList img.file-thumb").length === count, count);
  const saved = async () => (await checks.quote(quote.id)).draft_files.length;
  const savedAlone = async (count) => { await comesTrue(page, () => !draftFileContents.listIsOwed()); await flow.idle(); return [await saved() === count, await unsaved(page)]; };

  const once = await during((read) => (read === 1 ? "lost" : ""), async () => {
    await run.openDashboardQuote(page, quote.id, { picturesFollow: true });
    checks.expect([await allDrawn(4), await unavailable()], [true, false], "one lost connection while the pictures are on their way");
  });
  checks.expect(once, 2, "how often the pictures were asked for");
  await leave(checks);

  // The limits of a read, made short here; the first read never gets an answer.
  const short = (on) => page.evaluate((on) => Object.assign(draftFileContents, on ? { readLimitMs: 4000, saveWaitMs: 1000 } : { readLimitMs: 60000, saveWaitMs: 8000 }), on);
  await short(true);
  await during((read) => (read === 1 ? "never" : ""), async () => {
    await run.openDashboardQuote(page, quote.id, { picturesFollow: true });
    await run.openPanel(page, "images");
    await choose(page, await pictureFile(checks, "synthetic-late.png", 350));
    await allDrawn(5);
    checks.expect(await savedAlone(6), [true, [false, false, false]], "a file added before a read that ran into its limit");
  });
  checks.expect(await page.locator("#excelGeneratingModal").isHidden(), true, "Quote not saved is said of a file that is saved");
  await leave(checks);

  // The pictures come while an Excel is made that then fails, so it saves nothing itself: the file added before is saved.
  const held = await quote.open().then(() => quote.held);
  await run.openPanel(page, "images");
  await choose(page, await pictureFile(checks, "synthetic-during.png", 360));
  await run.openPanel(page, "output");
  const started = page.waitForRequest((request) => request.method() === "POST" && new URL(request.url()).pathname === "/api/jobs", WAIT);
  let finish;
  const made = new Promise((resolve) => { finish = resolve; });
  const job = async (route) => { await made; return route.fulfill({ json: { job_id: new URL(route.request().url()).pathname.split("/").pop(), status: "failed", errors: ["Synthetic"], error_code: "EXPORT_FAILED" } }); };
  await page.route("**/api/jobs/*", job);
  await page.locator("#sideDownloadButton").click();
  await started;
  await held.stop();
  await comesTrue(page, () => !draftFileContents.unloaded().length);
  checks.expect(await page.evaluate(() => appIsBusy()), true, "the Excel is still being made");
  finish();
  await page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
  checks.expect(await savedAlone(7), [true, [false, false, false]], "a file added before an Excel that fails, its pictures here meanwhile");
  await short(false);
}

// A quote in another currency than its prices. At a rate of 1 nobody typed it says so on opening, before its pictures are
// here, once and until staff close it. Left with its rate empty it is not saved whole: a new sign-in opens it and says why.
async function currency(checks) {
  const { page, flow, run } = checks;
  // A price typed in the quote's currency would keep that currency.
  checks.priced = async (details, references) => {
    await run.buildToBasis(page, { details, references });
    await run.tickOpenLines(page);
    await flow.confirmPricing();
  };
  const quote = await PicturedQuote.make(checks);
  const choose = async (code) => { await run.openPanel(page, "images"); await page.locator("#quoteCurrency").selectOption(code); };
  await run.openDashboardQuote(page, quote.id);
  await choose("USD");
  await page.locator("#quoteExchangeRate").fill("1");
  await page.locator("#quoteExchangeRate").press("Tab");
  await page.locator("#sideNextButton").click();
  await page.waitForFunction(() => state.activeSidePanel === "basis" && !appIsBusy(), null, WAIT);
  await leave(checks);
  // As a quote saved before the page kept that staff typed the 1.
  const { draft_state: { rateOfOneMeant, ...draft }, ...now } = await checks.quote(quote.id);
  const before = await run.api(page, "POST", LIST, { session_id: quote.id, customer_summary: now.customer_summary, quote_company_profile: now.quote_company_profile, pricing_reference: now.pricing_reference,
    commercials: now.commercials, status: { quote_generated: false }, expected_draft_version: now.draft_version, draft_state: draft });
  checks.expect([rateOfOneMeant, before.status], [["SGD USD"], 200], "the quote as saved before");
  await page.evaluate(() => {
    window.messages = [];
    const popup = elements.stepMessagePopup;
    const note = () => { const words = popup.hidden ? "" : popup.querySelector("p").innerText; if (words !== window.messages.at(-1)) window.messages.push(words); };
    new MutationObserver(note).observe(popup, { subtree: true, childList: true, characterData: true, attributes: true });
  });
  await quote.open();
  const early = await checks.said();
  await quote.held.stop();
  await drawn(page, 4);
  await flow.idle();
  const said = await page.evaluate(() => window.messages.filter(Boolean));
  checks.expect([/^This quote is in USD at an exchange rate of 1: SGD /.test(early), said, await checks.said()], [true, [early], early], "the message about a rate of 1 while the pictures are on their way");
  await checks.closeMessage();

  await choose("THB");
  await flow.idle();
  await run.api(page, "POST", "/logout");
  await page.reload();
  await signIn(page, run.server.baseUrl);
  await opened(page);
  await page.waitForFunction(() => !appIsBusy(), null, WAIT);
  const { quoteDetails } = (await checks.quote(quote.id)).draft_state;
  checks.expect(await page.evaluate(() => [state.activeAppView, elements.quoteCurrency.value, elements.quoteExchangeRate.value, elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingMessage.textContent]),
    ["quote", "THB", "", "Quote could not be saved. Enter an exchange rate above 0 on the Upload step. Code: NEEDS_INPUT."], "a new sign-in drops a currency whose rate is still empty");
  checks.expect([quoteDetails.currency, quoteDetails.exchange_rate], ["USD", 1], "the saved quote took a rate nobody typed");
}

// Whether the Upload step ever called a file unavailable from now on.
async function watchUnavailable(page) {
  await page.evaluate(() => {
    window.everUnavailable = false;
    new MutationObserver(() => { if (/unavailable|Not uploaded/.test(elements.fileList.textContent)) window.everUnavailable = true; }).observe(elements.fileList, { childList: true, subtree: true });
  });
  return () => page.evaluate(() => window.everUnavailable);
}


// Windows with a quote deleted on another computer before its pictures were here, and those pictures.
async function windowsOfADeletedQuote(checks, count = 3) {
  const quote = await PicturedQuote.make(checks);
  const windows = [];
  for (const address of ["203.0.113.71", "203.0.113.72", "203.0.113.73", "203.0.113.74"].slice(0, count)) windows.push(await openedWithoutPictures(checks, quote, address));
  await checks.run.api(checks.page, "DELETE", `${LIST}/${quote.id}`);
  const pictures = quote.files.filter((file) => file.file_role === "reference")
    .map((file) => ({ name: file.name, mimeType: file.type, buffer: Buffer.from(file.data_url.split(",")[1], "base64") }));
  return { windows, pictures };
}

// Returns the copy's id, with the same person signed in again in another window. meanwhile: what staff do in this one first.
async function signedInBeside(checks, { fresh, held }, { atSave = (sent) => sent.fallback(), meanwhile = null } = {}) {
  const { page, run } = checks;
  await held.stop();
  await fresh.evaluate(() => {
    const { setItem } = Storage.prototype;
    window.roomAgain = () => { Storage.prototype.setItem = setItem; };
    Storage.prototype.setItem = function (key, value) {
      if (key.startsWith(QUOTE_SESSION_STORAGE_KEY)) throw new DOMException("Synthetic: no room", "QuotaExceededError");
      return setItem.call(this, key, value);
    };
  });
  const copy = await endsSignInWhileCopying(checks, fresh);
  await comesTrue(fresh, () => state.authenticationRecoveryRequested && !state.quoteSessionRestoreBusy);
  checks.expect([new URL(fresh.url()).pathname, await notice(fresh), (await run.api(page, "GET", `${LIST}/${copy()}`)).status], ["/", [], 404], "the window whose sign-in ended while it saved the copy");
  await fresh.route(`**${LIST}`, (sent) => (sent.request().method() === "POST" ? atSave(sent) : sent.fallback()));
  if (meanwhile) await meanwhile(fresh);
  else await fresh.evaluate(() => window.roomAgain());
  const beside = await fresh.context().newPage();
  await signIn(beside, run.server.baseUrl);
  await opened(beside);
  return copy();
}
// What the window says, one message after the other.
async function allSaid(one) {
  const said = [];
  for (let now = await notice(one); now.length && said.length < 4; now = await notice(one)) {
    said.push(now);
    await one.locator("#excelGeneratingCloseButton").click();
    await one.waitForTimeout(300);
  }
  return said;
}

// The same in a window that stays open, as the browser has no room for its copy of the quote: the same person signs in again
// in another one, and this one goes on, saves the new quote and then says how many files it lacks, once. With an answer to
// that save that cannot be used it does not say that the work is saved.
async function copiedStays(checks) {
  const { page, run } = checks;
  const { windows } = await windowsOfADeletedQuote(checks);
  const { fresh } = windows[0];
  const copy = await signedInBeside(checks, windows[0]);
  checks.expect(await comesTrue(fresh, () => !elements.excelGeneratingModal.hidden), true, "a window that stayed open does not say that files could not be copied");
  checks.expect([await allSaid(fresh), await filesOf(checks, copy)], [[await copiedWithoutFiles(fresh, copy)], ["quote_company_logo"]], "what a window that stayed open says of the new quote");
  await fresh.reload();
  await opened(fresh);
  checks.expect(await notice(fresh), [], "files that could not be copied are said again after a window went on");
  await fresh.context().close();

  const { fresh: refused } = windows[1];
  const unsaved = await signedInBeside(checks, windows[1], { atSave: (sent) => sent.fulfill({ json: { status: "saved" } }) });
  checks.expect(await comesTrue(refused, () => !state.authenticationRecoveryRequested && quoteSaveConflict.held() && !quoteSessionDraftSavePromise && !appIsBusy()), true, "the new quote can still be saved after an answer that does not name it");
  await refused.waitForTimeout(500);
  const said = await allSaid(refused);
  checks.expect([said.filter(([title]) => title !== "Quote not saved"), (await run.api(page, "GET", `${LIST}/${unsaved}`)).status], [[], 404], "a new quote that is not saved is called saved");
  await refused.reload();
  await opened(refused);
  const later = await allSaid(refused);
  const [[, notSaved = ""] = [], [, lacks = ""] = []] = later;
  checks.expect([later.map(([title]) => title), notSaved.startsWith("Quote could not be saved"), lacks.startsWith("Your work is in a new quote now"), lacks.endsWith(NOT_COPIED)], [["Quote not saved", "Quote not saved"], true, true, true],
    `after a refresh the page does not say first that the quote is not saved, then which files it lacks (${JSON.stringify(later)})`);
  await refused.context().close();

  // A size stood in a box left open, which the window closed to leave, and it still has no room: both are said, one after the other.
  const { fresh: both } = windows[2];
  const sized = await signedInBeside(checks, windows[2], { meanwhile: async (one) => {
    await run.openPanel(one, "basis");
    await one.locator("#basisReviewSurface [data-basis-quantity-edit]").first().click();
    await one.locator("#basisReviewSurface .basis-quantity-input").fill("3");
    // Nobody touches it for long enough, and the window hears of the sign-out, as from another one.
    await one.evaluate(() => {
      SignInElsewhere.LEFT_ALONE_MS = 0;
      SignInElsewhere.ASK_AGAIN_MS = SignInElsewhere.ASK_AGAIN_MS.map((ms) => ms / 10);
      void signInElsewhere.signedOut();
    });
    checks.expect(await comesTrue(one, () => entryNotKept?.text === "3" && !appIsBusy()), true, "the size is not kept to be told");
  } });
  checks.expect(await comesTrue(both, () => !elements.excelGeneratingModal.hidden && !quoteHasUnsentChange()), true, "a window with two things to say does not go on");
  checks.expect(await allSaid(both), [["Not saved", 'You were typing "3" when this page was left, and it was not saved. Enter it again. Code: NEEDS_INPUT.'], await copiedWithoutFiles(both, sized)],
    "what a window with two things to say tells");
  await both.context().close();
}
// The server fails as the window that stayed open saves the new quote, until works is called.
function failingServer() {
  let fails = true;
  return { works: () => { fails = false; }, atSave: (sent) => (fails ? sent.fulfill({ status: 503, json: { status: "failed", errors: ["Synthetic"] } }) : sent.fallback()) };
}
// The browser clears the quotes' files out of its store, as it may when the disk is full, and keeps the rest.
async function losesStoredFiles(one) {
  const left = await one.evaluate(async () => {
    const db = await openSessionFileDb();
    const changes = db.transaction(QUOTE_SESSION_FILE_STORE_NAME, "readwrite"), store = changes.objectStore(QUOTE_SESSION_FILE_STORE_NAME);
    store.clear();
    const count = store.count();
    await new Promise((resolve, reject) => { changes.oncomplete = resolve; changes.onerror = reject; });
    return count.result;
  });
  if (left !== 0) throw new Error(`the browser still has ${left} files`);
}
async function saysItIsNotSaved(one) {
  await comesTrue(one, () => !elements.excelGeneratingModal.hidden && !quoteSessionDraftSavePromise);
  const said = await allSaid(one);
  if (said.length !== 1 || !said[0][1].startsWith("Quote could not be saved")) throw new Error(`FAULT what a failed save of the new quote says: ${JSON.stringify(said)}`);
}

// That save failed and the page is opened again, or staff go to the Dashboard while it is on its way: the files are said as soon
// as the new quote is saved, also after another message, and once (#429 row 38).
async function copiedLater(checks) {
  const { run } = checks;
  const { windows } = await windowsOfADeletedQuote(checks);
  const openedAgain = async (one) => {
    await one.reload();
    await opened(one);
    await comesTrue(one, () => !appIsBusy() && !quoteHasUnsentChange());
    await comesTrue(one, () => !elements.excelGeneratingModal.hidden);
    return allSaid(one);
  };

  const first = failingServer(), { fresh: refreshed } = windows[0];
  const copy = await signedInBeside(checks, windows[0], first);
  await saysItIsNotSaved(refreshed);
  first.works();
  checks.expect([await openedAgain(refreshed), await filesOf(checks, copy)], [[await copiedWithoutFiles(refreshed, copy)], ["quote_company_logo"]], "what the page opened again after a failed save says");
  await refreshed.context().close();

  const second = failingServer(), { fresh: typed } = windows[1];
  const both = await signedInBeside(checks, windows[1], second);
  await saysItIsNotSaved(typed);
  await run.openPanel(typed, "basis");
  await typed.locator("#basisReviewSurface [data-basis-quantity-edit]").first().click();
  await typed.locator("#basisReviewSurface .basis-quantity-input").fill("3x");
  second.works();
  // The logo was copied. That the browser loses it too by then is not said to be the other quote's doing.
  await losesStoredFiles(typed);
  checks.expect(await openedAgain(typed), [["Not saved", 'You were typing "3x" when this page was left, and it was not saved. Enter it again. Code: NEEDS_INPUT.'], await copiedWithoutFiles(typed, both)],
    "what the page opened again says after another message");
  checks.expect([await typed.evaluate(() => draftFileContents.unloaded().length), await filesOf(checks, both)], [5, []], "a fifth file is not lost");
  await typed.context().close();

  const { fresh: leaving } = windows[2];
  let arrive;
  const free = new Promise((resolve) => { arrive = resolve; });
  const left = await signedInBeside(checks, windows[2], { atSave: async (sent) => { await free; return sent.fallback(); } });
  await comesTrue(leaving, () => Boolean(quoteSessionDraftSavePromise));
  await leaving.locator("#backToDashboardButton").click();
  await leaving.waitForTimeout(500);
  checks.expect(await notice(leaving).then(([title]) => title === "Saved as a new quote"), false, "a new quote is called saved while its save is on its way");
  arrive();
  await comesTrue(leaving, () => state.activeAppView === "dashboard" && !appIsBusy());
  await comesTrue(leaving, () => !elements.excelGeneratingModal.hidden);
  checks.expect([await leaving.evaluate(() => state.activeAppView), await allSaid(leaving)], ["dashboard", [await copiedWithoutFiles(leaving, left)]], "what the Dashboard says");
  await leaving.reload();
  await opened(leaving);
  checks.expect(await notice(leaving), [], "files said on the Dashboard are said again");
  // Nothing more is saved from the Dashboard, so there it waits for nothing: here the browser's copy does not tell that it is saved.
  await leaving.evaluate(() => {
    const key = tabRecordKey(QUOTE_SESSION_STORAGE_KEY);
    const { cleanAt, ...kept } = JSON.parse(localStorage.getItem(key));
    localStorage.setItem(key, JSON.stringify({ ...kept, filesNotCopied: { count: 4, sessionId: kept.quoteSessionId } }));
  });
  await leaving.reload();
  await opened(leaving);
  checks.expect([await leaving.evaluate(() => [state.activeAppView, quoteHasUnsentChange()]), await allSaid(leaving)], [["dashboard", true], [await copiedWithoutFiles(leaving, left)]],
    "what a page opened again on the Dashboard says");
  // Of a quote that is not the one on the page nothing is known.
  checks.expect(await leaving.evaluate(() => {
    filesNotCopied = { count: 2, sessionId: "quote-00000001" };
    sayFilesNotCopied();
    return [elements.excelGeneratingModal.hidden, waitingQuoteNotice.notices.length, filesNotCopied?.count];
  }), [true, 0, 2], "files of another quote are asked for");
  await leaving.context().close();
}

// Staff see the crosses and add the files again before the page could say it: only those still missing are asked for (#429 row 37).
async function copiedAddedBack(checks) {
  const { run } = checks;
  const { windows, pictures: lost } = await windowsOfADeletedQuote(checks, 4);
  const all = ["reference", "reference", "reference", "reference", "quote_company_logo"];
  const addsBack = async (one, files) => {
    await run.openPanel(one, "images");
    await choose(one, ...files);
    checks.expect(await comesTrue(one, (left) => draftFileContents.unloaded().length === left, lost.length - files.length), true, "the files added again");
  };
  const isSaved = (one) => comesTrue(one, () => !appIsBusy() && !quoteHasUnsentChange() && validQuoteDraftVersion(state.pricingDraftVersion));

  for (const [at, files, words, later] of [[0, lost.slice(1), "1 file could not be copied, because the other quote no longer has it. Add it again. Code: NOT_FOUND."], [1, lost, "", "quote"], [3, lost, "", "dashboard"]]) {
    const server = failingServer(), { fresh } = windows[at];
    const copy = await signedInBeside(checks, windows[at], server);
    await saysItIsNotSaved(fresh);
    server.works();
    await addsBack(fresh, files);
    await isSaved(fresh);
    await fresh.waitForTimeout(500);
    checks.expect([await allSaid(fresh), await filesOf(checks, copy)], [words ? [(await copiedWithoutFiles(fresh, copy)).map((text) => text.replace(NOT_COPIED, words))] : [], all.slice(lost.length - files.length)],
      `what is said once ${files.length} of ${lost.length} files were added again`);
    // The server holds them all from here on: also a browser that lost them, and a server that does not answer, ask for none.
    if (later) {
      if (later === "dashboard") {
        await fresh.locator("#backToDashboardButton").click();
        await comesTrue(fresh, () => state.activeAppView === "dashboard" && !appIsBusy());
      }
      await losesStoredFiles(fresh);
      await fresh.route(`**${LIST}/${copy}`, (sent) => (sent.request().method() === "GET" ? sent.abort("connectionreset") : sent.fallback()));
      await fresh.reload();
      await opened(fresh);
      await fresh.waitForTimeout(500);
      checks.expect([await fresh.evaluate(() => [state.activeAppView, draftFileContents.unloaded().length]), await allSaid(fresh), await filesOf(checks, copy)], [[later, 5], [], all],
        `what the ${later} says later, once the browser lost the files that were added again`);
    }
    await fresh.context().close();
  }

  const { fresh } = windows[2];
  const copy = await signedInBeside(checks, windows[2], { meanwhile: async (one) => { await one.evaluate(() => window.roomAgain()); await addsBack(one, lost); } });
  await isSaved(fresh);
  await fresh.waitForTimeout(500);
  checks.expect([await allSaid(fresh), await filesOf(checks, copy)], [[], all], "what is said of files added again while signed out");
  await fresh.reload();
  await opened(fresh);
  checks.expect(await notice(fresh), [], "files added again are asked for after a refresh");
  // That this quote has all its files says nothing of another one.
  checks.expect(await fresh.evaluate(() => {
    filesNotCopied = { count: 2, sessionId: "quote-00000001" };
    refusedQuoteSave.noteFiles();
    return [draftFileContents.listIsOwed(), filesNotCopied?.count];
  }), [false, 2], "the files of another quote are forgotten");
  await fresh.context().close();
}

await new FinishedQuoteChecks("fast-sign-in").runPart({ loading, asked, another, ended, waited, made, kept, again, pictured, changing, limits, copied, copiedSignedOut, copiedStays, copiedLater, copiedAddedBack, lost, currency });
