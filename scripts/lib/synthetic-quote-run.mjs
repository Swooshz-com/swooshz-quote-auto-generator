// Shared setup for browser checks that build a quote in the real UI against the owner-UAT mock harness
// (tests/owner_uat_mock_harness.py): a deterministic AI reply, synthetic files, loopback only, no paid AI.
import { signIn } from "../internal-password-browser-test.mjs";
import { picturesHere } from "./basis-click-probe.mjs";
import { SyntheticBrowserBoundary, freshBrowserRun } from "../synthetic-browser-boundary.mjs";
import { spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const sourceRoot = fileURLToPath(new URL("../..", import.meta.url));
const { chromium } = createRequire(path.join(sourceRoot, "package.json"))("playwright");
const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
const fixtureId = "synthetic-exhibition-fixture-pricing";
const profileId = "synthetic-exhibition-fixture-template";

export const assert = (ok, message, detail) => {
  if (!ok) throw new Error(message + (detail === undefined ? "" : ": " + JSON.stringify(detail)));
};

// Stops a server spawnServer started, or one that already ended, and returns how it ended. It gets graceMs to stop on its
// own (database mode drops its database first), then is killed.
async function stopServer(server, graceMs = 30000) {
  server.stopping = true;
  const { child } = server;
  if (child.exitCode === null && child.signalCode === null) child.kill();
  const timer = setTimeout(() => child.kill("SIGKILL"), graceMs);
  const end = await server.ended;
  clearTimeout(timer);
  return end;
}

// A real, minimal PDF of blank pages.
export function syntheticPdf(pages) {
  const kids = Array.from({ length: pages }, (_, index) => `${index + 3} 0 R`).join(" ");
  const objects = ["<</Type/Catalog/Pages 2 0 R>>", `<</Type/Pages/Count ${pages}/Kids[${kids}]>>`,
    ...Array(pages).fill("<</Type/Page/Parent 2 0 R/MediaBox[0 0 72 72]>>")];
  let body = "%PDF-1.4\n";
  const rows = objects.map((object, index) => {
    const row = `${String(body.length).padStart(10, "0")} 00000 n \n`;
    body += `${index + 1} 0 obj\n${object}\nendobj\n`;
    return row;
  });
  return Buffer.from(`${body}xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${rows.join("")}`
    + `trailer\n<</Size ${objects.length + 1}/Root 1 0 R>>\nstartxref\n${body.length}\n%%EOF\n`, "latin1");
}

// What hovering the Dashboard's link of a current file says.
export const asIssued = (label) => `${label} ready, as issued. Later changes in Settings do not change this file.`;

// The Dashboard, from a quote that is open, as a copy is once it is made.
export async function leaveOpenQuote(page) {
  if (!await page.locator("#backToDashboardButton").isVisible()) return;
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
}

// Duplicate Quote in the Dashboard's Selected session panel, until the copy is made and the page is free again. Returns the
// copy's id, where the page is then (view, step), what its message popup says, and why there is no copy (error).
export async function duplicateQuote(page, sourceId, { timeout = 90000 } = {}) {
  await leaveOpenQuote(page);
  await page.locator(`#dashboardSessionsList [data-quote-session-id="${sourceId}"]`).first().click();
  await page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="duplicate-session"]').click();
  await page.waitForFunction((id) => !appIsBusy() && !state.quoteSessionRestoreBusy && (state.quoteSessionRestoreError
    || (state.dashboardActiveSessionId && state.dashboardActiveSessionId !== id)), sourceId, { timeout });
  return page.evaluate(() => ({ id: state.dashboardActiveSessionId, view: elements.quoteFlowPanel.classList.contains("is-active") ? "quote" : "dashboard", step: state.activeSidePanel,
    said: stepMessagePopup.isOpen() ? stepMessagePopup.text : "", error: state.quoteSessionRestoreError }));
}

// The quote saves each browser sends, by client and by save route; the server takes 30 a minute on each route from one
// person at one client (POST_RATE_LIMITS and rate_limit_client_id in webapp/server.py). A run's total bounds its busiest
// minute however fast the run goes. A browser with no address is the loopback client, shared by every such browser.
export class QuoteSaveCounter {
  static LIMIT = 30;

  constructor() {
    this.sent = new Map();
  }

  static route(method, url) {
    if (["GET", "HEAD", "OPTIONS"].includes(method)) return "";
    const { pathname } = new URL(url);
    if (["/api/quote-sessions", "/api/quote-sessions/pricing-selections", "/api/quote-sessions/line-decisions"].includes(pathname)) return pathname;
    return /^\/api\/quote-sessions\/[A-Za-z0-9_-]+$/.test(pathname) ? "/api/quote-sessions/:id" : "";
  }

  count(address, method, url) {
    const route = QuoteSaveCounter.route(method, url);
    if (!route) return;
    const key = (address || "loopback") + " " + route;
    this.sent.set(key, (this.sent.get(key) || 0) + 1);
  }

  totals() {
    return Object.fromEntries(this.sent);
  }

  most() {
    return Math.max(0, ...this.sent.values());
  }

  // Why the app would refuse a save if the whole run took less than a minute, or "".
  tooMany() {
    const [who, count] = [...this.sent].find(([, sent]) => sent > QuoteSaveCounter.LIMIT) || [];
    return who ? `${count} saves from one browser (${who}): the app takes ${QuoteSaveCounter.LIMIT} a minute. Move steps to a scenario of their own, or to a browser at another address.` : "";
  }
}

// The app's refusals (a status of 400 and up from /api/) that a run's browsers got, with the server's own reasons: a run
// that fails must say why. Equal ones count as one. text() holds the last few, short enough to be printed twice.
export class RefusedAnswers {
  static SHOWN = 5;
  static LINE = 260;
  static READ_MS = 2000;

  constructor() {
    this.seen = [];
    this.reading = new Set();
  }

  // answer: a Playwright response. The refusal is listed at once; its reasons follow when they are read.
  note(method, answer) {
    const status = answer.status();
    const { pathname } = new URL(answer.url());
    if (status < 400 || !pathname.startsWith("/api/")) return;
    const refusal = { what: `${method} ${pathname} ${status}`, why: "(its answer was not read)" };
    this.seen.push(refusal);
    const read = answer.json().then(({ reason_code, error_code, errors }) => { refusal.why = JSON.stringify({ reason_code, error_code, errors }); })
      .catch(() => {}).finally(() => this.reading.delete(read));
    this.reading.add(read);
  }

  // Ends when every reason is read, or after READ_MS: an answer may never end.
  async read() {
    let timer;
    await Promise.race([Promise.all(this.reading), new Promise((resolve) => { timer = setTimeout(resolve, RefusedAnswers.READ_MS); })]);
    clearTimeout(timer);
  }

  text() {
    const counts = new Map();
    for (const { what, why } of this.seen) {
      const line = `${what} ${why}`;
      const before = counts.get(line) ?? 0;
      counts.delete(line);
      counts.set(line, before + 1);
    }
    if (!counts.size) return "";
    const last = [...counts].slice(-RefusedAnswers.SHOWN);
    const left = counts.size - last.length;
    return [`Refused answers of the app${left ? ` (${left} earlier ones left out)` : ""}:`,
      ...last.map(([line, count]) => `  ${count > 1 ? count + "x " : ""}${line.slice(0, RefusedAnswers.LINE)}`)].join("\n");
  }
}

export class SyntheticQuoteRun {
  constructor(name) {
    this.name = name;
    this.server = null;
    this.browser = null;
    this.serverErr = "";
    this.pageErrors = [];
    this.saves = new QuoteSaveCounter();
    this.refused = new RefusedAnswers();
    this.clients = new WeakMap();
    this.later = new WeakMap(); // what buildToBasis was told of the steps after Confirm
  }

  // storage "sqlite" keeps quotes with their owners in a database, as live does; "database" is live's own modes on the
  // disposable PostgreSQL service, which close() drops. catalogueItems adds synthetic items to the catalogue this run
  // prices from.
  async start(scenario, { storage = "file", catalogueItems = [] } = {}) {
    this.storage = storage;
    for (const key of Object.keys(process.env)) {
      if (/(API_KEY|TOKEN|SECRET|CREDENTIAL)/i.test(key)) process.env[key] = "";
    }
    this.runRoot = await freshBrowserRun(process.env.SQAG_OWNER_UAT_EVIDENCE_ROOT || path.join(sourceRoot, "_logs/browser", this.name), "run-");
    this.dirs = Object.fromEntries(["data", "output", "temp", "pricing", "profiles", "logs"].map((dir) => [dir, path.join(this.runRoot, dir)]));
    await Promise.all(Object.values(this.dirs).map((dir) => fs.mkdir(dir, { recursive: true })));
    this.scenarioPath = path.join(this.runRoot, "scenario.json");
    await this.setScenario(scenario);
    const fixtureDir = path.join(this.dirs.pricing, fixtureId);
    await fs.cp(path.join(sourceRoot, "tests/fixtures/quote-generator/pricing-references", fixtureId), fixtureDir, { recursive: true });
    if (catalogueItems.length) {
      const cataloguePath = path.join(fixtureDir, "pricing-catalog.json");
      const catalogue = JSON.parse(await fs.readFile(cataloguePath, "utf8"));
      catalogue.items.push(...catalogueItems);
      await fs.writeFile(cataloguePath, JSON.stringify(catalogue, null, 2));
    }
    await fs.cp(path.join(sourceRoot, "tests/fixtures/quote-generator/profiles", profileId), path.join(this.dirs.profiles, profileId), { recursive: true });
    // The server rewrites the catalogue as the app keeps one, before it serves; a later restart leaves it as it is by then.
    await this.startServer(["--canonical-catalogue", path.join(fixtureDir, "pricing-catalog.json")]);
    this.browser = await chromium.launch({ headless: true });
  }

  // A second pricing reference with the same items, for a run on file storage, where the server saves none. Pages opened from
  // here on list it.
  async addPricingReference(label) {
    const id = "synthetic-second-fixture-pricing", dir = path.join(this.dirs.pricing, id);
    await fs.cp(path.join(this.dirs.pricing, fixtureId), dir, { recursive: true });
    const file = path.join(dir, "reference.json");
    await fs.writeFile(file, JSON.stringify({ ...JSON.parse(await fs.readFile(file, "utf8")), id, label }, null, 2));
  }

  // The canned AI reply; the server reads it at every analysis, so a later one can answer a re-analysis.
  async setScenario(scenario) {
    await fs.writeFile(this.scenarioPath, JSON.stringify(scenario, null, 2));
  }

  async startServer(options = []) {
    const { data, output, temp, logs, pricing, profiles } = this.dirs;
    await this.spawnServer(python, [path.join(sourceRoot, "tests/owner_uat_mock_harness.py"), sourceRoot, data, output, temp, logs, pricing, profiles, this.scenarioPath, "--storage", this.storage, ...options]);
  }

  // Starts a test server and waits for the address it prints. One that exits, cannot start or is not ready in readyMs is
  // stopped and fails the run at once, never left running until the job's time limit. One that stops later, before the
  // run ends, closes the browser, so whatever the run is waiting for fails at once too.
  async spawnServer(command, args, readyMs = 30000) {
    const child = spawn(command, args, {
      cwd: sourceRoot, windowsHide: true, stdio: ["ignore", "pipe", "pipe"],
      env: { ...process.env, SQAG_DISABLE_DOTENV: "1", PYTHONUNBUFFERED: "1" },
    });
    child.stderr.on("data", (chunk) => { this.serverErr = (this.serverErr + chunk).slice(-100000); });
    // How it ended: its exit code, the signal that stopped it, or why it could not start.
    const ended = new Promise((resolve) => {
      child.once("exit", (code, signal) => resolve(signal || code));
      child.once("error", (error) => resolve("not started: " + (error.code || error.message)));
    });
    const server = { child, ended, stopping: false };
    let baseUrl;
    try {
      baseUrl = await new Promise((resolve, reject) => {
        let buffer = "";
        const timer = setTimeout(() => reject(new Error(`server not ready in ${readyMs / 1000} s: ` + this.serverErr.slice(-800))), readyMs);
        child.stdout.on("data", (chunk) => {
          buffer += chunk;
          const match = buffer.match(/^(http:\/\/127\.0\.0\.1:\d+)$/m);
          if (match) { clearTimeout(timer); resolve(match[1]); }
        });
        ended.then((end) => { clearTimeout(timer); reject(new Error("server exited " + end + ": " + this.serverErr.slice(-800))); });
      });
    } catch (error) {
      await stopServer(server);
      throw error;
    }
    ended.then((end) => {
      if (server.stopping) return;
      this.serverStopped = `the server stopped (${end}) before the run ended`;
      this.browser?.close().catch(() => {});
    });
    // The same object the watcher reads, so a stop the run asks for (stopServer sets stopping) is never taken for a failure.
    this.server = Object.assign(server, { baseUrl, boundary: new SyntheticBrowserBoundary(baseUrl) });
  }

  // A write as the signed-in user of this page, through the app's own API.
  async api(page, method, route, data) {
    const session = await (await page.request.get(this.server.baseUrl + "/api/session")).json();
    const response = await page.request.fetch(this.server.baseUrl + route, {
      method, data, headers: { [session.csrf_header]: session.csrf_token, Origin: this.server.baseUrl },
    });
    this.refused.note(method, response);
    return { status: response.status(), body: await response.json().catch(() => ({})) };
  }

  // Database storage has no bundled packs: an admin saves the pricing reference and the company profile, with these defaults.
  async seedDatabase({ defaults = {} } = {}) {
    const page = await this.signedInPage();
    const catalog = JSON.parse(await fs.readFile(path.join(this.dirs.pricing, fixtureId, "pricing-catalog.json"), "utf8"));
    const reference = await this.api(page, "POST", "/api/settings/pricing-references", {
      id: "synthetic-reference", label: "Synthetic Reference", tax: { label: "GST", rate: 0.09 }, currency: "SGD", items: catalog.items,
    });
    assert(reference.status === 200, "the pricing reference was not saved", reference);
    const layout = await fs.readFile(path.join(this.dirs.profiles, profileId, "quotation-layout.xlsx"));
    const profile = await this.api(page, "POST", "/api/settings/profiles", {
      operation: "create", id: "synthetic-profile", label: "Synthetic Profile", defaults,
      pack: { quotation_layout: { filename: "quotation-layout.xlsx", data_url: "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64," + layout.toString("base64") } },
    });
    assert(profile.status === 200, "the company profile was not saved", profile);
    const shared = await this.api(page, "POST", "/api/settings/profiles", {
      operation: "access", id: profile.body.profile.id, revision: profile.body.profile.revision, access: { version: 1, owner_user_id: null, visibility: "shared" },
    });
    assert(shared.status === 200, "the company profile was not shared", shared);
    this.companyPreset = "company:" + profile.body.profile.id;
    await page.context().close();
  }

  // A statement on the database this run's server uses, as support or another sign-in would: [its rows, how many it changed].
  async database(statement, parameters) {
    const name = (await fs.readdir(this.dirs.temp)).find((file) => /^browser-harness-\d+\.sqlite3$/.test(file));
    const code = "import json,sqlite3,sys; c=sqlite3.connect(sys.argv[1], timeout=20); r=c.execute(sys.argv[2], json.loads(sys.argv[3])); rows=r.fetchall(); c.commit(); print(json.dumps([rows, r.rowcount]))";
    const done = spawnSync(python, ["-c", code, path.join(this.dirs.temp, name), statement, JSON.stringify(parameters)], { encoding: "utf8", windowsHide: true });
    assert(done.status === 0, "the synthetic database refused a statement", done.stderr);
    return JSON.parse(done.stdout);
  }

  // While true, the server saves quotes as it did before PDFs had a page limit.
  beforePdfPageLimit(on) {
    return this.asBefore("pdf-page-limit", on);
  }

  // Quotes as they were saved before half a cent rounded up, for as long as this is true and in this page for good.
  async beforeExactCents(on, page) {
    await this.asBefore("exact-cents", on);
    await page?.evaluate(() => {
      const exact = roundCommercialCents;
      roundCommercialCents = (value, multiplier = 1) => exact(Number(value) * Number(multiplier));
    });
  }

  // Quotes as they were saved while a line at an exchange rate was converted whole (#334), on the server for as long as this
  // is true and in this page for good: the page then goes on as one left open since before the update.
  async beforeConvertedLines(on, page) {
    await this.asBefore("converted-lines", on);
    await page?.evaluate(() => {
      convertedLineAmount = ({ rate, basisAmount, saved = null }) => numberOrNull(basisAmount) === null ? null
        : roundCommercialCents(numberOrNull(basisAmount), rate, saved);
    });
  }

  // Quotes as they were saved while a colon before a number became a space ("22 00"), on the server for as long as this is
  // true and in this page for good (#334).
  async beforeKeptColons(on, page) {
    await this.asBefore("kept-colons", on);
    await page?.evaluate(() => {
      const kept = cleanCustomerQuoteLineText;
      cleanCustomerQuoteLineText = (value) => kept(kept(value).replace(/:\s*(?=[0-9])/g, " "));
    });
  }

  async asBefore(change, on) {
    const flag = path.join(this.runRoot, "before-" + change);
    await (on ? fs.writeFile(flag, "") : fs.rm(flag));
  }

  // The app restarts on the same data, which also starts its per-minute request limits afresh.
  async restartServer() {
    this.server.boundary.assertClean();
    assert(!this.serverStopped, this.serverStopped);
    await stopServer(this.server);
    this.saves = new QuoteSaveCounter();
    await this.startServer();
  }

  // A fresh browser, as on another computer. An address makes it its own client for the per-minute request limits. device is
  // the browser of a phone or a tablet, in Playwright's own words (viewport, hasTouch, isMobile).
  async signedInPage({ operator = false, address = "", device = {} } = {}) {
    const context = await this.server.boundary.newContext(this.browser, { viewport: { width: 1280, height: 900 }, acceptDownloads: true, ...device,
      ...(address ? { extraHTTPHeaders: { "X-Forwarded-For": address } } : {}) });
    const page = await context.newPage();
    page.on("pageerror", (error) => this.pageErrors.push(error.message));
    const client = { address };
    this.clients.set(page, client);
    context.on("request", (request) => this.saves.count(client.address, request.method(), request.url()));
    context.on("response", (response) => this.refused.note(response.request().method(), response));
    // A script that closes its page while a failure passes through would lose the reasons still being read.
    const close = context.close.bind(context);
    context.close = async (...options) => { await this.refused.read(); await close(...options); };
    await signIn(page, this.server.baseUrl, ...(operator ? ["alpha-operator" + "@" + "example.test", "synthetic-browser-operator-password"] : []));
    return page;
  }

  // The same browser from another address, as a new client for the per-minute request limits: for a run that makes more
  // changes in a minute than staff can.
  async moveTo(page, address) {
    this.clients.get(page).address = address;
    await page.context().setExtraHTTPHeaders({ "X-Forwarded-For": address });
  }

  async png(page, width, height) {
    const base64 = await page.evaluate(({ width, height }) => {
      const canvas = document.createElement("canvas"); canvas.width = width; canvas.height = height;
      const context = canvas.getContext("2d"); const image = context.createImageData(width, height);
      let seed = 7; for (let i = 0; i < image.data.length; i++) { seed = (seed * 1103515245 + 12345) & 0x7fffffff; image.data[i] = i % 4 === 3 ? 255 : seed >> 23; }
      context.putImageData(image, 0, 0); return canvas.toDataURL("image/png").split(",")[1];
    }, { width, height });
    return Buffer.from(base64, "base64");
  }

  // A company logo, remembered as the only picture the customer's files may hold.
  async logoPicture(page, width, height) {
    const picture = await this.png(page, width, height);
    this.logo = { sha256: createHash("sha256").update(picture).digest("hex"), width, height };
    return picture;
  }

  // Next, until staff can type on the step it opens: the step shows a moment before the window over it closes, and no key
  // reaches it until then.
  async nextStep(page, panel) {
    await page.locator("#sideNextButton").click();
    await page.locator(panel).waitFor({ state: "visible" });
    await page.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
  }

  // Dashboard to Quote Basis, as staff do it. startAnalysis false stops at the analysis confirmation, before it starts.
  // atUpload runs with the files and Known details in, before Upload's own Next (Start Analysis): the prices stand there.
  // The rest is for finishDetails, which confirm() goes on with: loadCompany false picks the company in the list without
  // pressing Load, as staff may: the quote stays a new quote (not one with its own commercial terms), which the server prices
  // by rebuilding Output from Quote Basis. details: what a customer's files must repeat, for a check that reads them:
  // { customer, project, projectNumber, date, terms, notes }; terms and notes are lists, left empty without it. atCustomer
  // runs with Customer filled in, before its Next, and atCompany with Quote Company filled in.
  async buildToBasis(page, { knownDetails = "", startAnalysis = true, references = [], atUpload = async () => {}, ...later } = {}) {
    this.later.set(page, later);
    await page.locator("#newQuoteButton").click();
    await page.locator("#imageIntake").waitFor({ state: "visible" });
    await page.locator("#imageInput").setInputFiles([{ name: this.name + "-render.png", mimeType: "image/png", buffer: await this.png(page, 800, 600) }, ...references]);
    await page.locator("#fileList .file-item").nth(references.length).waitFor({ state: "visible" });
    if (knownDetails) await page.locator("#knownDetails").fill(knownDetails);
    await atUpload();
    await page.locator("#sideNextButton").click();
    await page.locator("#analysisConfirmStartButton").waitFor({ state: "visible", timeout: 30000 });
    if (!startAnalysis) return;
    await page.locator("#analysisConfirmStartButton").click();
    await this.basisReady(page);
  }

  // From Customer, where Confirm lands, to Output: fills in what the quote still misses. toOutput false stops with Quote
  // Company filled in.
  async finishDetails(page, { toOutput = true } = {}) {
    const { loadCompany = true, details = {}, atCustomer = async () => {}, atCompany = async () => {} } = this.later.get(page) || {};
    await page.locator("#customerDetailsPanel").waitFor({ state: "visible", timeout: 60000 });
    await page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
    if (await page.evaluate(() => missingCustomerFields().length)) {
      const customer = [["#clientNameEditor", details.customer || "Synthetic Customer"], ["#clientAttentionEditor", "Synthetic Reviewer"], ["#clientTitleEditor", "Synthetic Lead"],
        ["#clientAddressEditor", "Synthetic address"], ["#projectTitleEditor", details.project || "Synthetic Project"], ["#showName", "Synthetic Show"],
        ["#projectNumberEditor", details.projectNumber || "SQ-" + Date.now().toString(36).toUpperCase()]];
      for (const [selector, value] of customer) await page.locator(selector).fill(value);
      await page.locator("#quoteDate").fill(details.date || new Date().toISOString().slice(0, 10));
      await atCustomer();
    }
    await this.nextStep(page, "#quoteCompanyPanel");
    if (await page.evaluate(() => missingQuoteCompanyFields().length)) await this.fillCompany(page, { loadCompany, details, atCompany });
    if (toOutput) await this.nextStep(page, "#outputSidePanel");
  }

  async fillCompany(page, { loadCompany = true, details = {}, atCompany = async () => {} } = {}) {
    const preset = this.companyPreset
      || await page.locator("#presetSelect option").evaluateAll((options, id) => options.map((option) => option.value).find((value) => value.startsWith("profile:" + id + ":")), profileId);
    await page.locator("#presetSelect").selectOption(preset);
    if (loadCompany) {
      await page.locator("#loadPresetButton").click();
      await page.locator("#confirmProfileLoadButton").click();
    }
    const logo = await this.logoPicture(page, 240, 96);
    await page.locator("#headerLogoInput").setInputFiles({ name: this.name + "-logo.png", mimeType: "image/png", buffer: logo });
    const company = [["#headerDetailsEditor", "Synthetic Quote Company | Singapore"], ["#quoteCompanyNameEditor", "Synthetic Quote Company"],
      ["#companySignatoryEditor", "Synthetic Signatory"], ["#companyTitleEditor", "Synthetic Title"]];
    for (const [selector, value] of company) await page.locator(selector).fill(value);
    if (details.terms) await page.locator("#paymentTermsEditor").fill(details.terms.join("\n"));
    if (details.notes) await page.locator("#standardNotesEditor").fill(details.notes.join("\n"));
    // Without Load the profile's own wording is not filled in: staff type what is still empty.
    const unloaded = loadCompany ? [] : [["#acceptanceTextEditor", "Synthetic acceptance"], ["#companyDateLabelEditor", "Date:"],
      ["#personLabelEditor", "Name:"], ["#stampLabelEditor", "Company stamp"], ["#dateLabelEditor", "Date:"]];
    for (const [selector, value] of unloaded) {
      if (await page.locator(selector).evaluate((element) => !String(element.value ?? element.innerText ?? "").trim())) await page.locator(selector).fill(value);
    }
    await atCompany();
  }

  async basisReady(page) {
    await page.locator("#quoteBasisPanel").waitFor({ state: "visible", timeout: 90000 });
    await page.waitForFunction(() => state.quoteBasisSections.flatMap((section) => section.lines || []).length > 0 && !appIsBusy(), null, { timeout: 90000 });
  }

  // A line's own control: "Include" ticks it, "Exclude" X's it.
  async basisControl(page, lineId, selector) {
    const target = await page.evaluate((id) => {
      for (const section of state.quoteBasisSections) {
        const index = (section.lines || []).findIndex((line) => line.id === id);
        if (index >= 0) return [section.id, index];
      }
      return null;
    }, lineId);
    assert(target, "basis line missing", lineId);
    return page.locator(`#basisReviewSurface ${selector}[data-basis-section="${target[0]}"][data-basis-line-index="${target[1]}"]`).first();
  }

  async tag(page, lineId, tag) {
    await (await this.basisControl(page, lineId, `[data-basis-tag="${tag}"]`)).click();
    await page.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
  }

  // Tick every line still waiting for review.
  async tickOpenLines(page) {
    const ticks = ':is([data-basis-tag="Include"], [data-basis-tag="Custom"])';
    for (let round = 0; round < 24; round++) {
      const target = await page.evaluate((ticks) => {
        for (const section of state.quoteBasisSections) {
          const index = (section.lines || []).findIndex((line, i) => normalizeBasisTag(line.tag) === "Confirm"
            && document.querySelector(`#basisReviewSurface .basis-line-tag-button[data-basis-section="${section.id}"][data-basis-line-index="${i}"]${ticks}`));
          if (index >= 0) return [section.id, index];
        }
        return null;
      }, ticks);
      if (!target) return;
      await page.locator(`#basisReviewSurface .basis-line-tag-button[data-basis-section="${target[0]}"][data-basis-line-index="${target[1]}"]${ticks}`).first().click();
      await page.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
    }
  }

  // Confirm Quotation Basis, which lands on Customer, and on to Output unless goOn is false.
  async confirm(page, { goOn = true } = {}) {
    const reason = await page.evaluate(() => basisConfirmBlockReason());
    assert(reason === "", "the basis cannot be confirmed", reason);
    await page.locator("#sideNextButton").click();
    if (goOn) await this.finishDetails(page);
  }

  // Until the quote is whole; picturesFollow: as soon as staff can work on it, its pictures still on their way.
  async openDashboardQuote(page, sessionId, { picturesFollow = false } = {}) {
    await leaveOpenQuote(page);
    const card = page.locator(`#dashboardSessionsList [data-quote-session-id="${sessionId}"]`);
    await card.waitFor({ state: "visible", timeout: 20000 });
    await card.click();
    await page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="modify-session"]').click();
    await page.locator("#panel-analysis.is-active").waitFor({ state: "visible", timeout: 30000 });
    await page.waitForFunction(() => !state.isBooting && !state.quoteSessionRestoreBusy && !appIsBusy(), null, { timeout: 30000 });
    if (!picturesFollow) await picturesHere(page);
  }

  async openPanel(page, panel) {
    await page.locator(`button[data-side-panel="${panel}"]`).first().click();
    await page.waitForFunction((name) => state.activeSidePanel === name && !appIsBusy(), panel, { timeout: 30000 });
  }

  recordPath(sessionId) {
    return path.join(this.dirs.data, "quote-sessions", sessionId, "quote-session.json");
  }

  async record(sessionId) {
    return JSON.parse(await fs.readFile(this.recordPath(sessionId), "utf8"));
  }

  finish(result) {
    assert(!this.serverStopped, this.serverStopped);
    assert(!this.pageErrors.length, "page errors", this.pageErrors);
    this.server.boundary.assertClean();
    result.status = "PASS";
    console.log(JSON.stringify(result, null, 2));
  }

  // A run often fails the moment it is refused, while the reason is still being read. close() waits for what is told then.
  fail(error) {
    process.exitCode = 1;
    if (!this.refused.reading.size) this.#tell(error);
    else this.telling = Promise.all([this.telling, this.refused.read()]).then(() => this.#tell(error));
  }

  // The refused answers come first and last: the tests that start a run print the first 4,000 or the last 2,000 characters.
  #tell(error) {
    const refused = this.refused.text();
    if (refused) console.error(refused);
    if (this.serverStopped) console.error(this.name + ": " + this.serverStopped);
    console.error(error?.stack || String(error));
    console.error(this.serverErr.slice(-2000));
    if (refused) console.error(refused);
  }

  async close() {
    await this.telling;
    if (this.browser) await this.browser.close().catch(() => {});
    if (!this.server) return;
    const { child } = this.server;
    const stoppedEarly = this.serverStopped || (child.exitCode !== null || child.signalCode !== null ? "the server stopped before the run ended" : "");
    const end = await stopServer(this.server);
    if (stoppedEarly) this.fail(new Error(this.name + ": " + stoppedEarly + " (" + end + ")"));
    // Database mode drops its database and roles as it stops; leaving them behind is a failure.
    else if (this.storage === "database" && end !== 0) this.fail(new Error(this.name + ": the server did not drop its database and stop cleanly (exit " + end + ")"));
    await this.telling;
  }
}
