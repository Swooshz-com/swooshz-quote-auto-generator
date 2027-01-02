// A finished quote in a browser check (#250): made, changed and left as staff do, with every fault of a run collected so one
// does not hide the next. Each part of a script is a run of its own on database storage, as live keeps quotes.
// Synthetic data, mocked AI reply, loopback only, no paid AI.
import { spawnSync } from "node:child_process";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { QuoteFlow, cannedDraft, same } from "./quote-flow-steps.mjs";
import { SyntheticQuoteRun, assert } from "./synthetic-quote-run.mjs";

export const DETAILS = { customer: "Synthetic Customer Pte Ltd", project: "Synthetic Booth", projectNumber: "SQ-KEPT" };
// Quotes as the release's own page and server finished and stored them, with their price list and company profile.
const RELEASE_QUOTES = "finished-quotes-9dfb600.json";
const loadRows = `import base64, json, sqlite3, sys
kept = json.load(open(sys.argv[1], encoding="utf-8"))
with sqlite3.connect(sys.argv[2]) as database:
    for table, rows in kept["tables"].items():
        for row in rows:
            values = [base64.b64decode(value["base64"]) if isinstance(value, dict) else value for value in row.values()]
            database.execute(f"insert or replace into {table} ({', '.join(row)}) values ({', '.join('?' * len(row))})", values)
database.close()
print(json.dumps(kept["quotes"]))`;
export const DRAFT = cannedDraft([
  { id: "vinyl", section: "Synthetic Floors", text: "sqm synthetic vinyl floor finish", quantity: 8, unit: "sqm", keyword: "synthetic-floors-synthetic-vinyl-floor-finish" },
  { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile" },
  { id: "chair", section: "Synthetic Rentals", text: "nos. synthetic cafe chair", quantity: 4, unit: "nos", keyword: "synthetic-rentals-synthetic-cafe-chair" },
]);

export class FinishedQuoteChecks {
  constructor(name) {
    this.run = new SyntheticQuoteRun(name);
    this.faults = [];
    this.cost = 20;
  }

  get page() {
    return this.flow.page;
  }

  expect(actual, expected, message) {
    try { same(actual, expected, message); } catch (error) { this.faults.push(error.message.slice(0, 400)); }
  }

  async quote(id) {
    return (await this.run.api(this.page, "GET", `/api/quote-sessions/${id}`)).body.quote_session;
  }

  // The step message popup's words, or "" while it is closed.
  said() {
    return this.page.evaluate(() => (elements.stepMessagePopup.hidden ? "" : elements.stepMessagePopup.querySelector("p").innerText));
  }

  async closeMessage() {
    if (await this.said()) await this.page.locator("#stepMessagePopupClose").click();
  }

  async saidSomething(words, message) {
    await this.page.waitForFunction(() => !appIsBusy() && !elements.stepMessagePopup.hidden, null, { timeout: 60000 });
    const text = await this.said();
    if (!words.test(text)) this.faults.push(`${message}: ${text}`);
    await this.closeMessage();
    return text;
  }

  notBusy() {
    return this.page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
  }

  // A quote with its total and its Excel: one row at its catalogue price, one at a typed price, one Included.
  async finished(details = DETAILS) {
    await this.priced(details);
    await this.flow.excel();
    await this.page.waitForTimeout(1500); // the save after an Excel is made a moment later
    await this.flow.idle();
    const id = await this.flow.quoteId();
    const { commercials, status, exports, draft_state: { downloadFile } } = await this.quote(id);
    assert(commercials.grand_total > 0 && status.quote_generated && exports.xlsx.exists && downloadFile?.url, "the quote is not finished", { commercials, status, downloadFile });
    return id;
  }

  // references: files beside the render.
  async priced(details = DETAILS, references = []) {
    await this.run.buildToBasis(this.page, { details, references });
    await this.run.tickOpenLines(this.page);
    await this.flow.confirmPricing();
    await this.flow.typePrice("sqm synthetic vinyl floor finish", "11");
    await this.flow.setIncluded("nos. synthetic cafe chair");
  }

  // Returns a check that the server still has the quote as it is now: its total, Generated and its draft.
  async keeps(id, { files = false } = {}) {
    const before = await this.quote(id);
    assert(before.commercials.grand_total > 0 && before.status.quote_generated, "the quote was not finished before", before.status);
    return async (how) => {
      await this.page.waitForTimeout(1200);
      const now = await this.quote(id);
      this.expect([now.commercials.grand_total, now.status.quote_generated, now.status.draft_modified, now.draft_version, now.quote_company_profile],
        [before.commercials.grand_total, true, false, before.draft_version, before.quote_company_profile], `${how} changed the finished quote`);
      if (files) this.expect(now.exports.xlsx, before.exports.xlsx, `${how} took the Excel away`);
    };
  }

  async open(id, panel = "") {
    await this.run.openDashboardQuote(this.page, id);
    if (panel) await this.run.openPanel(this.page, panel);
  }

  changeReference() {
    return this.flow.changeReference({ cost: this.cost += 1 });
  }

  // The price list that quotes take their prices from is deleted. Returns what puts it there again, or as another one.
  async deleteReference() {
    const route = "/api/settings/pricing-references";
    const one = `${route}/synthetic-reference?source=company`;
    const { body: { pricing_reference: { id, label, tax, currency, items }, save_revision: revision } } = await this.run.api(this.page, "GET", one);
    const gone = await this.run.api(this.page, "DELETE", `${one}&save_revision=${encodeURIComponent(revision)}`, {});
    assert(gone.status === 200, "the pricing reference was not deleted", gone);
    return async (as = id) => {
      const saved = await this.run.api(this.page, "POST", route, { id: as, label, tax, currency, items });
      assert(saved.status === 200, "the pricing reference was not put back", saved);
    };
  }

  // Presses a button that makes a file, and does this while the server holds that run with its Excel made.
  async whileMaking(button, during) {
    const hold = path.join(this.run.runRoot, "hold-excel");
    await fs.writeFile(hold, "");
    await this.page.locator(button).click();
    for (const until = Date.now() + 180000; !(await fs.readFile(hold, "utf8")).includes("waiting");) {
      assert(Date.now() < until, "the run did not make its file");
      await this.page.waitForTimeout(50);
    }
    await during();
    await fs.rm(hold);
  }

  async reanalyse() {
    await this.run.openPanel(this.page, "basis");
    await this.page.locator("#analyseAgainButton").click();
    await this.page.locator("#analysisConfirmStartButton").click();
  }

  // Does this while every POST to the route is lost.
  async dropped(route, during) {
    const drop = (request) => (request.request().method() === "POST" ? request.abort() : request.fallback());
    await this.page.route(route, drop);
    await during();
    await this.page.unroute(route, drop);
  }

  // Upload is the one step that is open while a quote's prices need a review.
  async changeKnownDetails() {
    await this.run.openPanel(this.page, "images");
    await this.page.locator("#knownDetails").fill("Changed synthetic details");
    await this.page.locator("#knownDetails").press("Tab");
  }

  async changeProjectNumber() {
    await this.run.openPanel(this.page, "customer");
    await this.page.locator("#projectNumberEditor").fill("SQ-CHANGED");
    await this.page.locator("#projectNumberEditor").press("Tab");
  }

  // A company profile that an admin can delete, chosen by the quotes of this run.
  async makeProfile() {
    const layout = await fs.readFile(path.join(this.run.dirs.profiles, "synthetic-exhibition-fixture-template", "quotation-layout.xlsx"));
    const { status, body } = await this.run.api(this.page, "POST", "/api/settings/profiles", { operation: "create", id: "short-life", label: "Short Life", defaults: {},
      pack: { quotation_layout: { filename: "quotation-layout.xlsx", data_url: "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64," + layout.toString("base64") } } });
    assert(status === 200, "the profile was not saved", body);
    this.run.companyPreset = "company:" + body.profile.id;
    this.profile = body.profile;
    await this.flow.refresh();
  }

  async deleteProfile() {
    const { id, revision = 0 } = this.profile;
    const { status, body } = await this.run.api(this.page, "DELETE", `/api/settings/profiles/${id}?source=company&revision=${revision}`, { revision });
    assert(status === 200, "the profile was not deleted", body);
  }

  // Puts the release's own quotes in this run's database, and returns their ids by the Sort by they were finished with.
  async releaseQuotes() {
    const [database] = (await fs.readdir(this.run.dirs.temp)).filter((name) => name.endsWith(".sqlite3"));
    const { status, stdout, stderr } = spawnSync(process.env.PYTHON || (process.platform === "win32" ? "python" : "python3"),
      ["-c", loadRows, fileURLToPath(new URL(`../../tests/fixtures/${RELEASE_QUOTES}`, import.meta.url)), path.join(this.run.dirs.temp, database)],
      { windowsHide: true, encoding: "utf8" });
    assert(status === 0, "the release's quotes were not loaded", stderr);
    await this.flow.refresh();
    return JSON.parse(stdout);
  }

  // Runs the part named on the command line. draft: what the AI answers.
  async runPart(parts, draft = DRAFT) {
    const { run } = this;
    try {
      const part = parts[process.argv[2]];
      assert(part, "no such part", process.argv[2]);
      await run.start({ ...draft, basis_chat_reply: true }, { storage: "sqlite" });
      await run.seedDatabase();
      this.flow = new QuoteFlow(run, await run.signedInPage({ address: "203.0.113.70" }));
      const started = Date.now();
      await part(this);
      assert(!this.faults.length, `${this.faults.length} faults`);
      run.finish({ part: process.argv[2], seconds: Math.round((Date.now() - started) / 1000) });
    } catch (error) {
      // Each fault found, also when a later step then could not go on.
      for (const fault of this.faults) console.error(`FAULT ${fault.slice(0, 300)}`);
      run.fail(error);
    } finally {
      await run.close();
    }
  }
}
