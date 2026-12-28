// Signing in, the Dashboard and opening a quote wait only for what they need (#429 row 3). Answers of the server are held
// back and their order read, never seconds. Each part is a run of its own on database storage, as live keeps quotes.
// Synthetic data, mocked AI reply, loopback only, no paid AI.
import { signIn } from "./internal-password-browser-test.mjs";
import { FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";

const LIST = "/api/quote-sessions";
const WAIT = { timeout: 30000 };

// The page's GET requests for these paths: which were asked, in order, and their answers held back until let go.
class HeldAnswers {
  constructor(page, paths) {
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

  async until(done, message) {
    const end = Date.now() + 15000;
    while (!done(this)) {
      if (Date.now() > end) throw new Error(`${message}: asked ${this.asked.join(" ") || "nothing"}`);
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
  }
}

// The Dashboard as staff see it: the three tiles, the line under Quote List, the empty card and the quotes' names.
const dashboard = (page) => page.evaluate(() => ({
  tiles: ["#dashboardTotalSessions", "#dashboardGeneratedSessions", "#dashboardExportedSessions"].map((id) => document.querySelector(id).textContent),
  line: document.querySelector("#dashboardSessionCount").textContent,
  emptyCard: !document.querySelector("#dashboardEmptyState").hidden,
  quotes: document.querySelectorAll("#dashboardSessionsList [data-quote-session-id]").length,
}));
const LOADING = { tiles: ["-", "-", "-"], line: "Loading quote sessions...", emptyCard: false, quotes: 0 };

// While the list loads nobody reads that there are no quotes; an empty workspace says so once the list is there.
async function loading(checks) {
  const { page, flow } = checks;
  const ready = () => page.waitForFunction(() => !state.isBooting && !state.quoteSessionDashboardBusy, null, WAIT);
  const markup = await (await page.request.get(checks.run.server.baseUrl + "/")).text();
  await LogoutPage.booted(page);
  await new LogoutPage(page).press();
  const held = await new HeldAnswers(page, [LIST]).start();
  await signIn(page, checks.run.server.baseUrl);
  await held.until(() => held.asked.length, "the list was not asked");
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
  await back.until(() => back.asked.length, "Back to Dashboard did not ask for the list");
  checks.expect(await dashboard(page), LOADING, "Back to Dashboard while its list loads");
  await back.stop();
  await ready();
  checks.expect(await dashboard(page), { tiles: ["1", "0", "0"], line: "Showing 1-1 of 1 session.", emptyCard: false, quotes: 1 }, "the Dashboard with its list");

  // A search typed while the list loads draws the Dashboard again.
  const again = await new HeldAnswers(page, [LIST]).start();
  await page.reload();
  await again.until(() => again.asked.length, "a refresh did not ask for the list");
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

await new FinishedQuoteChecks("fast-sign-in").runPart({ loading });
