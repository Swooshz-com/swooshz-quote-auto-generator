// scripts/live-feature-run.mjs against the app itself, on this machine with made-up data: a whole run, a run stopped half
// way and cleaned up twice, and a run without the staff sign-in whose extra step goes for a real quote. After each one,
// what staff had before is the same, byte for byte.
// Run: node --test tests/test_live_feature_run_app.mjs (CI job "Validate app: rehearsal check").
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { PRICES } from "../scripts/lib/live-run-steps.mjs";
import { cannedDraft } from "../scripts/lib/quote-flow-steps.mjs";
import { SyntheticQuoteRun } from "../scripts/lib/synthetic-quote-run.mjs";
import { drive } from "./live_run_driver.mjs";

const ADMIN = { email: "alpha-admin@example.test", password: "synthetic-browser-admin-password" };
const STAFF = { email: "alpha-operator@example.test", password: "synthetic-browser-operator-password" };
const ADMIN_ENV = { SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL: ADMIN.email, SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD: ADMIN.password };
const STAFF_ENV = { SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_EMAIL: STAFF.email, SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_PASSWORD: STAFF.password };
// Planted in what staff had before, to look for in everything a run writes.
const CUSTOMER = "Planted Customer Pte Ltd";
const PLANTED = [ADMIN.email, ADMIN.password, STAFF.email, STAFF.password, CUSTOMER, "planted.person@example.com", "Planted price list", "Planted template", "Planted company"];
const CORE = ("SI-01 SI-02 SI-03 SI-07 PR-03 PR-04 PR-09 PR-11 QT-02 QT-07 QT-08 QC-02 QC-03 CU-01 CU-07 UP-02 AN-02 AN-03 AN-05 QB-02 QB-06 QB-09 QB-10 "
  + "OUT-02 OUT-03 OUT-04 OUT-06 XP-01 XP-02 XP-03 XP-06 RO-02 RO-03 DB-11 DB-12 DB-13 RU-08").split(" ");
const STAFF_LINES = "SI-01 SI-02 SI-03 SI-07 PR-02 QC-04 CU-01 CU-07 UP-02 DB-12".split(" ");
// This machine makes its PDF with Excel where CI and live use LibreOffice, whose fonts XP-06 expects.
const pdfByExcel = process.platform === "win32";

const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
const scenario = {
  ...cannedDraft(PRICES.slice(0, 4).map(([section, text, unit], at) => ({ id: `line-${at}`, section, text, quantity: 4 + at, unit, keyword: slug(`${section}-${text}`) })), { profile: "Booth profile" }),
  pricing_import: { currency: "SGD", items: PRICES.map(([section, description, unit, cost, markup, remarks], at) => ({ section, description, unit_hint: unit, internal_cost: cost,
    markup_multiplier: markup, remarks: [remarks], aliases: [], category_order: 1, item_order: at + 1, source_row_index: at + 1, warning: null, status: null })) },
};

// The app with what staff had before: a quote, a price list, a profile and a template each, none of them the run's.
class StaffsApp {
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
    await save("admin", "/api/settings/quote-templates", { definition: { ...templates[0].definition, name: "Planted template" } });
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

const outputOf = (settings) => {
  const logs = path.join(settings.work, "live-run");
  const out = path.join(logs, fs.readdirSync(logs)[0]);
  const result = JSON.parse(fs.readFileSync(path.join(out, "result.json"), "utf8"));
  const row = (line, role) => result.lines.find((entry) => entry.line === line && entry.role === role);
  return { out, result, row };
};

function assertNothingPrivate(folder, printed) {
  const files = fs.readdirSync(folder, { recursive: true }).map((name) => path.join(folder, name)).filter((file) => fs.statSync(file).isFile());
  assert.ok(files.length >= 3, "there is nothing to look in");
  for (const [name, text] of [["what it prints", printed.join("\n")], ...files.map((file) => [path.basename(file), fs.readFileSync(file, "latin1")])]) {
    for (const secret of PLANTED) assert.ok(!text.toLowerCase().includes(secret.toLowerCase()), `${name} holds "${secret}"`);
    assert.ok(!/swooshz_quote_session=|x-swooshz-csrf/i.test(text), `${name} holds a cookie or a header`);
  }
}

const app = await StaffsApp.start();
test.after(() => app.close());

test("a whole run: every core line passes, every line has a result, and staff's items are as they were", { timeout: 280000 }, async () => {
  const before = await app.everything();
  const steps = path.join(app.work, "extra-steps.mjs");
  fs.writeFileSync(steps, `export default ({ step }) => [step("admin", "DB-01", "The run's quote is on the Dashboard", async (kit, app) => {
    await app.home();
    await app.card(kit.have.quote).waitFor();
  }), step("admin", "DB-03", "Fails with a customer's words in its message", async (kit, app) => {
    throw new Error("planted.person@example.com ${ADMIN.password}\\n  - locator resolved to <p>${CUSTOMER}</p>");
  })];\n`);
  const settings = app.settings({ steps });
  const printed = [];
  const code = await drive(settings, (line) => printed.push(line));
  const { out, result, row } = outputOf(settings);
  assert.equal(code, 1, "a run with a failed line is not a pass");
  const failed = result.lines.filter((entry) => entry.result === "FAIL").map((entry) => `${entry.line}${entry.role}`);
  assert.deepEqual(failed.filter((name) => !(pdfByExcel && ["XP-02A", "XP-06A"].includes(name))), ["DB-03A"], printed.join("\n"));
  for (const line of CORE) if (!failed.includes(`${line}A`)) assert.equal(row(line, "A").result, "PASS", `${line}: ${JSON.stringify(row(line, "A"))}`);
  for (const line of [...STAFF_LINES, "DB-01"]) assert.equal(row(line, line === "DB-01" ? "A" : "S").result, "PASS", line);
  assert.deepEqual([result.stopped, result.errors, result.refused, result.extra_steps.sha256.length], [null, [], [], 64]);
  assert.equal(result.ai.within_cap, true);

  // Every line of the checklist is there, and one without a step is never a pass.
  const checklist = [...fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "../docs/internal-uat.md"), "utf8").matchAll(/^\| ([A-Z]{2,3}-\d{2}) \|/gm)].map(([, line]) => line);
  assert.deepEqual([...new Set(result.lines.map((entry) => entry.line))].sort(), [...new Set(checklist)].sort());
  assert.deepEqual(row("LF-03", "A"), { line: "LF-03", role: "A", result: "NOT RUN", steps: [{ result: "NOT RUN", reason: "no step of this run covers it" }] });
  assert.equal(fs.readFileSync(path.join(out, "lines.md"), "utf8").trim().split("\n").length, result.lines.length + 2);

  assert.deepEqual([result.clean_up.ok, result.clean_up.left, result.clean_up.missing_by_this_run, result.clean_up.still_there], [true, [], [], []]);
  assert.deepEqual(await app.everything(), before, "something staff had is not as it was");
  assertNothingPrivate(out, printed);
});

test("stopped half way: cleaning up twice takes away the run's items only", { timeout: 200000 }, async () => {
  const before = await app.everything();
  const settings = app.settings();
  const file = path.join(settings.work, "settings.json");
  fs.writeFileSync(file, JSON.stringify(settings));
  const child = spawn(process.execPath, [path.join(path.dirname(fileURLToPath(import.meta.url)), "live_run_driver.mjs"), file], { stdio: "ignore", windowsHide: true });
  const ended = once(child, "exit");
  const logs = path.join(settings.work, "live-run");
  const list = () => path.join(logs, fs.readdirSync(logs)[0], "items.jsonl");
  const planned = () => (fs.existsSync(logs) && fs.readdirSync(logs).length ? fs.readFileSync(list(), "utf8").split("\n") : []);
  // The moment the staff profile is listed: its request is only just leaving, and one of each kind is already there.
  while (!planned().some((line) => /"planned"/.test(line) && /"kind":"profile"/.test(line) && /"seat":"staff"/.test(line))) {
    assert.equal(child.exitCode, null, "the run ended before it could be stopped");
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
  child.kill("SIGKILL");
  await ended;
  const during = await app.everything();
  assert.equal(during["admin quote ids"].length, before["admin quote ids"].length + 2, "the stopped run left its two quotes");

  // Meanwhile a person deletes a quote of their own. That is theirs to do, and no failure of the run.
  const gone = app.quotes.pop()[1];
  assert.equal((await app.run.api(app.pages.staff, "DELETE", `/api/quote-sessions/${gone}`)).status, 200);

  const results = [];
  for (const name of ["first", "second"]) {
    const printed = [];
    assert.equal(await drive(app.again(settings, { command: "clean", list: list() }), (line) => printed.push(line)), 0, `${name}: ${printed.join("\n")}`);
    const folder = path.dirname(list());
    results.push(JSON.parse(fs.readFileSync(path.join(folder, fs.readdirSync(folder).filter((entry) => entry.startsWith("clean-")).sort().at(-1)), "utf8")));
    assertNothingPrivate(folder, printed);
  }
  assert.ok(results[0].removed.length >= 5, "the first clean-up takes away one of each kind and the staff quote");
  assert.deepEqual([results[1].removed, results[1].left, results[1].not_seen_any_more], [[], [], [{ kind: "quote", id: gone }]]);
  assert.ok(!Object.keys(results[1].sent).some((route) => route.startsWith("DELETE")), "the second clean-up has nothing to delete");
  const after = await app.everything();
  for (const [what, was] of Object.entries(before)) {
    if (what === `quote ${gone}`) continue;
    assert.deepEqual(after[what], / quote ids$/.test(what) ? was.filter((id) => id !== gone) : was, `${what} is not as it was`);
  }
});

test("no staff sign-in, no paid AI, and a step that goes for a staff quote: refused, stopped, cleaned up", { timeout: 200000 }, async () => {
  const before = await app.everything();
  const [, real] = app.quotes.at(-1);
  const steps = path.join(app.work, "bad-steps.mjs");
  fs.writeFileSync(steps, `export default ({ step }) => [step("admin", "DB-01", "Deletes a quote it did not make", async (kit, app) => {
    await app.home();
    await app.page.evaluate(async (id) => {
      const session = await (await fetch("/api/session")).json();
      await fetch("/api/quote-sessions/" + id, { method: "DELETE", headers: { [session.csrf_header]: session.csrf_token } });
    }, ${JSON.stringify(real)});
  }), step("admin", "DB-02", "Comes after it", async () => {})];\n`);
  const settings = app.settings({ steps, cap: 0, env: ADMIN_ENV });
  const printed = [];
  assert.equal(await drive(settings, (line) => printed.push(line)), 1);
  const { out, result, row } = outputOf(settings);
  assert.deepEqual([row("DB-01", "A").result, row("DB-02", "A").result], ["FAIL", "NOT RUN"]);
  assert.match(result.stopped, /refused DELETE \/api\/quote-sessions\/:id: a quote that is not the run's/);
  assert.equal(result.refused.length, 1);
  for (const line of ["PR-03", "AN-03", "QB-10"]) assert.equal(row(line, "A").result, "NOT RUN", `${line} needs paid AI`);
  for (const entry of result.lines.filter(({ role }) => role === "S")) {
    assert.deepEqual([entry.result, entry.steps[0].reason], ["NOT RUN", "the test staff sign-in is not set up (SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_EMAIL)"], entry.line);
  }
  assert.equal(result.sent["POST /api/jobs"], undefined);
  assert.equal(result.clean_up.ok, true, JSON.stringify(result.clean_up));
  assert.deepEqual(await app.everything(), before, "something staff had is not as it was");
  assertNothingPrivate(out, printed);
});
