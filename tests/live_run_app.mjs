// The app on this machine with what staff had before a live feature run, all made up, for the tests of such a run
// (tests/test_live_feature_run_app.mjs and tests/test_live_feature_run_stops.mjs).
import assert from "node:assert/strict";
import { once } from "node:events";
import fs from "node:fs";
import path from "node:path";
import { PRICES } from "../scripts/lib/live-run-steps.mjs";
import { cannedDraft } from "../scripts/lib/quote-flow-steps.mjs";
import { SyntheticQuoteRun } from "../scripts/lib/synthetic-quote-run.mjs";

export const ADMIN = { email: "alpha-admin@example.test", password: "synthetic-browser-admin-password" };
const STAFF = { email: "alpha-operator@example.test", password: "synthetic-browser-operator-password" };
export const ADMIN_ENV = { SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL: ADMIN.email, SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD: ADMIN.password };
export const STAFF_ENV = { SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_EMAIL: STAFF.email, SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_PASSWORD: STAFF.password };
// Planted in what staff had before, to look for in everything a run writes.
export const CUSTOMER = "Planted Customer Pte Ltd";
const PLANTED = [ADMIN.email, ADMIN.password, STAFF.email, STAFF.password, CUSTOMER, "planted.person@example.com", "Planted price list", "Planted template", "Planted company"];
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
// The shape of a real analysis of a booth: lines of the price list, most in the analysis's own words and one near enough to
// need a typed price; lines the list does not have, which go to the customer as "Price to be discussed"; the booth's size.
const ANALYSED = [
  [0, " to the whole floor", 24], [2, " - rear wall, 5.6 m wide \u00d7 2.4 m high, painted in the brand's two colours", 13.44], [3, "", 1], [4, " over the counter", 5],
].map(([at, words, quantity]) => ({ section: PRICES[at][0], text: PRICES[at][1] + words, quantity, unit: PRICES[at][2], keyword: slug(`${PRICES[at][0]}-${PRICES[at][1]}`) }));
const NOT_LISTED = [
  ["Structure", "Slatted timber screen beside the pantry, 1.35 m wide \u00d7 2.4 m high", 3.24, "sqm"],
  ["Furniture", "Second counter with a cream top for the bar area at the open corner", 3, "nos"], ["Services", "Transport of the booth to the hall and back", 1, "lot"],
].map(([section, text, quantity, unit]) => ({ section, text, quantity, unit }));
const scenario = {
  ...cannedDraft([...ANALYSED, ...NOT_LISTED].map((line, at) => ({ id: `line-${at}`, ...line })), { project: { booth_width: 6, booth_depth: 4 }, profile: "Booth footprint 6m x 4m, two open sides" }),
  // What the 3D helper reads in the run's made-up .blend (scripts/lib/design-file.mjs MADE_UP_BOOTH), long enough to be seen.
  design: { seconds: 3, size: [6, 3, 2.55], parts: [["comp__1__floor", [0, 0, 0], [6, 3, 0.05]], ["comp__2__back_wall", [0, 2.9, 0.05], [6, 3, 2.55]]] },
  pricing_import: { currency: "SGD", items: PRICES.map(([section, description, unit, cost, markup, remarks], at) => ({ section, description, unit_hint: unit, internal_cost: cost,
    markup_multiplier: markup, remarks: [remarks], aliases: [], category_order: 1, item_order: at + 1, source_row_index: at + 1, warning: null, status: null })) },
};

// The app with what staff had before: a quote, a price list, a profile and a template each, none of them the run's.
export class StaffsApp {
  static async start() {
    const run = new SyntheticQuoteRun("live-feature-run");
    try {
      await run.start(scenario, { storage: "sqlite" });
      return await StaffsApp.#fill(run);
    } catch (error) {
      await run.close();
      throw error;
    }
  }

  static async #fill(run) {
    const app = new StaffsApp(run);
    await run.seedDatabase();
    app.pages = { admin: await run.signedInPage(), staff: await run.signedInPage({ operator: true }) };
    const save = async (seat, route, data) => {
      const { status, body } = await run.api(app.pages[seat], "POST", route, data);
      assert.ok(status === 200, `${route} answered ${status}: ${JSON.stringify(body).slice(0, 300)}`);
      return body;
    };
    for (const [seat, id] of [["admin", "quote-" + "a".repeat(24)], ["staff", "quote-" + "b".repeat(24)], ["staff", "quote-" + "c".repeat(24)]]) {
      const draft = { quoteSessionId: id, workflowStage: "customer", customer: { client_name: CUSTOMER, email: "planted.person@example.com" } };
      await save(seat, "/api/quote-sessions", { expected_draft_version: "", quote_session: { session_id: id, draft_state: draft } });
      app.quotes.push([seat, id]);
    }
    await save("admin", "/api/settings/pricing-references", { id: "planted-list", label: "Planted price list", tax: { label: "GST", rate: 0.09 }, currency: "SGD",
      items: [scenario.pricing_import.items[0]] });
    const { templates } = await (await app.pages.admin.request.get(`${run.server.baseUrl}/api/settings/quote-templates`)).json();
    // Their default template is no copy of Standard: it has a unit column in place of a quantity, and a description so narrow
    // that the service row "Lump sum for project management" takes two lines.
    const definition = { ...structuredClone(templates[0].definition), name: "Planted template" };
    [definition.grid.columns[2].width, definition.page.first_page_rows, definition.page.page_rows] = [32, 42, 42];
    const table = definition.blocks.find(({ type }) => type === "item_table");
    table.columns = table.columns.filter(({ key }) => key !== "quantity");
    table.columns.find(({ key }) => key === "description").span = 1;
    table.columns.push({ key: "unit", label: "Unit", col: 4, span: 1, align: "center" });
    const { template: { id } } = await save("admin", "/api/settings/quote-templates", { definition });
    const { templates: saved } = await (await app.pages.admin.request.get(`${run.server.baseUrl}/api/settings/quote-templates`)).json();
    await save("admin", "/api/settings/quote-templates/default", { template_id: id, save_number: saved.find((template) => template.id === id).save_number });
    for (const seat of ["admin", "staff"]) await save(seat, "/api/settings/profiles", { operation: "create", id: `planted-${seat}`, label: "Planted company", defaults: { company: { name: CUSTOMER } } });
    return app;
  }

  constructor(run) {
    this.run = run;
    this.quotes = [];
    this.clients = 0;
    this.work = path.join(run.runRoot, "work");
    fs.mkdirSync(this.work, { recursive: true });
  }

  // Saves copies of Standard until the workspace holds as many templates as it may. Returns what takes them away again.
  async fillTemplates() {
    const { admin } = this.pages;
    const route = "/api/settings/quote-templates";
    const list = async () => (await admin.request.get(this.run.server.baseUrl + route)).json();
    const write = async (...request) => {
      const { status, body } = await this.run.api(admin, ...request);
      assert.equal(status, 200, `${request[0]} ${request[1]}: ${JSON.stringify(body).slice(0, 300)}`);
      return body;
    };
    const { templates: [standard], saved_count: saved, limit } = await list();
    const made = [];
    for (let at = saved; at < limit; at += 1) made.push((await write("POST", route, { definition: { ...standard.definition, name: `Planted template ${at + 1}` } })).template.id);
    return async () => { for (const { id, save_number: save } of (await list()).templates) if (made.includes(id)) await write("DELETE", `${route}/${id}?save_number=${save}`); };
  }

  // Everything either person can see, as the server sends it.
  async everything() {
    const read = async (seat, route) => {
      const response = await this.pages[seat].request.get(this.run.server.baseUrl + route);
      assert.equal(response.status(), 200, route);
      return response.text();
    };
    const seen = {};
    for (const [seat, id] of this.quotes) seen[`quote ${id}`] = await read(seat, `/api/quote-sessions/${id}`);
    for (const seat of ["admin", "staff"]) {
      seen[`${seat} quote ids`] = JSON.parse(await read(seat, "/api/quote-sessions")).quote_sessions.map((quote) => quote.session_id).sort();
      seen[`${seat} profiles`] = JSON.parse(await read(seat, "/api/settings/profiles")).company_profiles;
    }
    seen["price lists"] = JSON.parse(await read("admin", "/api/settings/pricing-references")).pricing_references;
    seen.templates = await read("admin", "/api/settings/quote-templates");
    return seen;
  }

  // Each run and clean-up is its own client for the server's per-minute request limits.
  #address() { return `198.51.100.${this.clients += 1}`; }

  again(settings, extra) { return { ...settings, address: this.#address(), ...extra }; }

  settings(extra) {
    const work = fs.mkdtempSync(path.join(this.work, "run-"));
    return { command: "run", baseUrl: this.run.server.baseUrl, work, address: this.#address(), env: { ...ADMIN_ENV, ...STAFF_ENV }, ...extra };
  }

  async close() { await this.run.close(); }
}

// For a steps file: runs a step of the run once for each fault, on a page that has it from the Dashboard on, and returns what
// the step says of each. faults: { name: a function that changes the app's page }.
export async function saysOf({ run }, kit, app, faults) {
  const said = {};
  for (const [name, plant] of Object.entries(faults)) {
    app.home = async () => { await Object.getPrototypeOf(app).home.call(app); await app.page.evaluate(plant); };
    said[name] = await run(kit, app).then(() => "nothing", (error) => error.message.split(":")[0]);
  }
  delete app.home;
  return said;
}

// The lines of the list a run is still writing: none until its folder and the list in it are both there.
export function linesSoFar(logs) {
  const [tag] = fs.existsSync(logs) ? fs.readdirSync(logs) : [];
  const list = tag && path.join(logs, tag, "items.jsonl");
  return list && fs.existsSync(list) ? fs.readFileSync(list, "utf8").split("\n") : [];
}

// Stops a run's process the moment "reached" says so, and also when the wait for it fails or takes longer than limitMs: a
// run left going would change what the next test looks at. A test's own time limit stops no run, so limitMs is shorter.
// stop: how it is stopped at that moment, where that is not at once.
export async function stopWhen(child, reached, limitMs, stop = null) {
  assert.ok(limitMs > 0, "the wait for a run needs a limit");
  const ended = once(child, "exit");
  const until = performance.now() + limitMs;
  try {
    while (!reached()) {
      assert.ok(performance.now() < until, `the moment to stop the run was not reached in ${limitMs / 1000} s`);
      assert.deepEqual([child.exitCode, child.signalCode], [null, null], "the run ended before it could be stopped");
      await new Promise((resolve) => setTimeout(resolve, 5));
    }
    if (stop) {
      stop();
      await Promise.race([ended, new Promise((resolve) => setTimeout(resolve, limitMs).unref())]);
    }
  } finally {
    child.kill("SIGKILL");
    await ended;
  }
}

export const outputOf = (settings) => {
  const logs = path.join(settings.work, "live-run");
  const out = path.join(logs, fs.readdirSync(logs)[0]);
  const result = JSON.parse(fs.readFileSync(path.join(out, "result.json"), "utf8"));
  const row = (line, role) => result.lines.find((entry) => entry.line === line && entry.role === role);
  return { out, result, row };
};

// In the run's own folder and in its OK's AI ledger.
export function assertNothingPrivate(folder, { work }, printed) {
  const files = [folder, path.join(work, "ledgers")].filter((place) => fs.existsSync(place))
    .flatMap((place) => fs.readdirSync(place, { recursive: true }).map((name) => path.join(place, name))).filter((file) => fs.statSync(file).isFile());
  assert.ok(files.length >= 3, "there is nothing to look in");
  for (const [name, text] of [["what it prints", printed.join("\n")], ...files.map((file) => [path.basename(file), fs.readFileSync(file, "latin1")])]) {
    for (const secret of PLANTED) assert.ok(!text.toLowerCase().includes(secret.toLowerCase()), `${name} holds "${secret}"`);
    assert.ok(!/swooshz_quote_session=|x-swooshz-csrf/i.test(text), `${name} holds a cookie or a header`);
  }
}
