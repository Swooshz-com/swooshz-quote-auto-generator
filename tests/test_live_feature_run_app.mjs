// scripts/live-feature-run.mjs against the app itself, on this machine with made-up data: a whole run, a run stopped half
// way and cleaned up twice, and a run without the staff sign-in whose extra step goes for a real quote. After each one,
// what staff had before is the same, byte for byte.
// Run: node --test tests/test_live_feature_run_app.mjs (CI job "Validate app: rehearsal check").
import assert from "node:assert/strict";
import childProcess, { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import fs from "node:fs";
import http from "node:http";
import { syncBuiltinESMExports } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { PRICES } from "../scripts/lib/live-run-steps.mjs";
import { cannedDraft } from "../scripts/lib/quote-flow-steps.mjs";
import { SyntheticQuoteRun } from "../scripts/lib/synthetic-quote-run.mjs";
import { RUN_FILES } from "../scripts/live-feature-run.mjs";
import { drive } from "./live_run_driver.mjs";

const ADMIN = { email: "alpha-admin@example.test", password: "synthetic-browser-admin-password" };
const STAFF = { email: "alpha-operator@example.test", password: "synthetic-browser-operator-password" };
const ADMIN_ENV = { SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL: ADMIN.email, SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD: ADMIN.password };
const STAFF_ENV = { SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_EMAIL: STAFF.email, SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_PASSWORD: STAFF.password };
// Planted in what staff had before, to look for in everything a run writes.
const CUSTOMER = "Planted Customer Pte Ltd";
const PLANTED = [ADMIN.email, ADMIN.password, STAFF.email, STAFF.password, CUSTOMER, "planted.person@example.com", "Planted price list", "Planted template", "Planted company"];
// What a run where nothing goes wrong proves of the checklist, by role: whole lines, and lines of which the run says what is left.
const BOTH = "SI-01 SI-02 SI-03 SI-07 UP-02 CU-01 CU-07 QC-02 QB-06 QB-10 OUT-02 OUT-03 OUT-04 OUT-05 OUT-06 OUT-07 XP-01 XP-02 RO-03 DB-02 RU-03 RU-08";
const BOTH_IN_PART = "QC-03 QB-09 XP-03 XP-06 RO-02 DB-09 DB-11 DB-12 DB-13 RU-02 RU-04";
const PROVED = {
  A: { PASS: `${BOTH} QT-07 AN-02 QB-02 DB-15 DB-01`, PART: `${BOTH_IN_PART} PR-03 PR-04 PR-09 PR-11 QT-02 QT-08 AN-03 AN-05` },
  S: { PASS: BOTH, PART: `${BOTH_IN_PART} PR-02 QC-04` },
};
// This machine makes its PDF with Excel where CI and live use LibreOffice, whose fonts XP-06 expects.
const pdfByExcel = process.platform === "win32";
const ONLY_WITH_LIBREOFFICE = /^(XP-0[26]|RU-0[234]|DB-15)/;

const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
// The shape of a real analysis of a booth: lines of the price list, most in the analysis's own words and one near enough to
// need a typed price; lines the list does not have, which go to the customer as "Price to be discussed"; the booth's size.
const ANALYSED = [
  [0, " to the whole floor", 24], [2, " - rear wall, 5.6 m wide \u00d7 2.4 m high, painted in the brand's two colours", 13.44], [3, "", 1], [4, " over the counter", 5],
].map(([at, words, quantity]) => ({ section: PRICES[at][0], text: PRICES[at][1] + words, quantity, unit: PRICES[at][2], keyword: slug(`${PRICES[at][0]}-${PRICES[at][1]}`) }));
const NOT_LISTED = [
  ["Structure", "Slatted timber screen beside the pantry, 1.35 m wide \u00d7 2.4 m high", 3.24, "sqm"],
  ["Furniture", "Tall round tables with cream tops for the bar area at the open corner", 3, "nos"], ["Services", "Transport of the booth to the hall and back", 1, "lot"],
].map(([section, text, quantity, unit]) => ({ section, text, quantity, unit }));
const scenario = {
  ...cannedDraft([...ANALYSED, ...NOT_LISTED].map((line, at) => ({ id: `line-${at}`, ...line })), { project: { booth_width: 6, booth_depth: 4 }, profile: "Booth footprint 6m x 4m, two open sides" }),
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

// In the run's own folder and in its OK's AI ledger.
function assertNothingPrivate(folder, { work }, printed) {
  const files = [folder, path.join(work, "ledgers")].filter((place) => fs.existsSync(place))
    .flatMap((place) => fs.readdirSync(place, { recursive: true }).map((name) => path.join(place, name))).filter((file) => fs.statSync(file).isFile());
  assert.ok(files.length >= 3, "there is nothing to look in");
  for (const [name, text] of [["what it prints", printed.join("\n")], ...files.map((file) => [path.basename(file), fs.readFileSync(file, "latin1")])]) {
    for (const secret of PLANTED) assert.ok(!text.toLowerCase().includes(secret.toLowerCase()), `${name} holds "${secret}"`);
    assert.ok(!/swooshz_quote_session=|x-swooshz-csrf/i.test(text), `${name} holds a cookie or a header`);
  }
}

// Stands in front of the app, as a gateway does on live: it passes everything on, and answers 502 in place of the app's
// own answer to the first request "lose" picks. The app has then done what it was asked, and the run never hears. A request
// "limit" picks never reaches the app: it is answered 429, as over the request limit.
async function gateway(baseUrl, { lose, limit }) {
  let lost = null;
  let limited = 0;
  // Always to the app: a request only says which path.
  const { hostname, port, host } = new URL(baseUrl);
  const server = http.createServer((request, response) => {
    if (limit(request)) {
      limited += 1;
      request.resume();
      response.writeHead(429, { "content-type": "application/json" });
      return response.end('{"status":"blocked","errors":["Too many requests."]}');
    }
    const door = `http://${request.headers.host}`;
    const headers = Object.fromEntries(Object.entries(request.headers).map(([name, value]) => [name, String(value).replaceAll(door, baseUrl)]));
    const onward = http.request({ hostname, port, path: request.url, method: request.method, headers: { ...headers, host } }, (answer) => {
      if (!lost && lose(request)) {
        lost = `${request.method} ${request.url} ${answer.statusCode}`;
        answer.resume();
        response.writeHead(502, { "content-type": "text/html" });
        return response.end("<h1>Bad gateway</h1>");
      }
      const { location } = answer.headers;
      response.writeHead(answer.statusCode, { ...answer.headers, ...(location ? { location: location.replace(baseUrl, door) } : {}) });
      return answer.pipe(response);
    });
    onward.on("error", () => response.destroy());
    return request.pipe(onward);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  return { baseUrl: `http://127.0.0.1:${server.address().port}`, lost: () => lost, limited: () => limited, close: () => { server.closeAllConnections(); server.close(); } };
}

// Every file of this repository that the run opens or starts a program with, while it runs.
function watchFiles(t) {
  const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
  const tracked = new Set(execFileSync("git", ["ls-files"], { cwd: root, encoding: "utf8", windowsHide: true, maxBuffer: 16 * 1024 * 1024 }).split("\n"));
  const used = new Set();
  const note = (value) => {
    if (typeof value !== "string" && !(value instanceof URL)) return;
    const name = path.relative(root, value instanceof URL ? fileURLToPath(value) : path.resolve(root, value)).replaceAll("\\", "/");
    if (tracked.has(name)) used.add(name);
  };
  for (const [from, name] of [[fs.promises, "readFile"], [fs, "readFileSync"], [childProcess, "spawn"], [childProcess, "execFile"]]) {
    const real = from[name];
    t.mock.method(from, name, (...args) => {
      note(args[0]);
      if (Array.isArray(args[1])) args[1].forEach(note);
      return real(...args);
    });
  }
  syncBuiltinESMExports();
  return () => { t.mock.restoreAll(); syncBuiltinESMExports(); return [...used].sort(); };
}

const app = await StaffsApp.start();
test.after(() => app.close());

test("a whole run: every core line passes, every line has a result, and staff's items are as they were", { timeout: 900000 }, async (t) => {
  const before = await app.everything();
  const steps = path.join(app.work, "extra-steps.mjs");
  fs.writeFileSync(steps, `export default ({ step }) => [step("admin", "DB-01", "The run's quote is on the Dashboard", async (kit, app) => {
    await app.home();
    await app.card(kit.have.quote).waitFor();
    return { listed: 1 };
  }), step("admin", "DB-03", "Fails with a customer's words in its message", async (kit, app) => {
    throw new Error("planted.person@example.com ${ADMIN.password}\\n  - locator resolved to <p>${CUSTOMER}</p>");
  })];\n`);
  const settings = app.settings({ steps });
  const printed = [];
  const usedFiles = watchFiles(t);
  const code = await drive(settings, (line) => printed.push(line));
  const used = usedFiles();
  const { out, result, row } = outputOf(settings);
  assert.equal(code, 1, "a run with a failed line is not a pass");
  const failed = result.lines.filter((entry) => entry.result === "FAIL").map((entry) => `${entry.line}${entry.role}`);
  assert.deepEqual(failed.filter((name) => !(pdfByExcel && ONLY_WITH_LIBREOFFICE.test(name))), ["DB-03A"], printed.join("\n"));
  for (const [role, expected] of Object.entries(PROVED)) {
    for (const [word, lines] of Object.entries(expected)) {
      const here = (line) => !(pdfByExcel && ONLY_WITH_LIBREOFFICE.test(line + role));
      const seen = result.lines.filter((entry) => entry.role === role && entry.result === word).map((entry) => entry.line);
      assert.deepEqual(seen.filter(here).sort(), lines.split(" ").filter(here).sort(), `${word} as ${role}:\n${printed.join("\n")}`);
    }
  }
  // A pass says what was seen and leaves nothing out; a line in part says what is left.
  for (const { line, role, result: word, steps: done } of result.lines) {
    if (word === "PASS") assert.ok(done.every((entry) => Object.keys(entry.saw).length && !entry.not_covered), `${line} ${role} passes without a record`);
    if (word === "PART") assert.ok(done.some((entry) => entry.not_covered), `${line} ${role} does not say what is left`);
  }
  assert.deepEqual([result.counts.pass + result.counts.part + result.counts.fail + result.counts.not_run, result.notices], [result.lines.length, []]);
  // The quote had every kind of line a real one has. Of its ten, the booth's size needs no decision; the last row was deleted.
  const { saw } = row("AN-03", "A").steps[0];
  const { prices_typed: typed } = row("OUT-03", "A").steps[0].saw;
  const { rows, priced_later: later } = row("XP-01", "A").steps[0].saw;
  assert.deepEqual([saw.lines, saw.undecided, rows, typed, later], [10, 9, 8, 1, 3]);
  assert.deepEqual([result.stopped, result.errors, result.refused, result.extra_steps.sha256.length], [null, [], [], 64]);
  assert.equal(result.ai.within_cap, true);
  assert.deepEqual(fs.readdirSync(path.join(settings.work, "ledgers")), ["ok-12345.jsonl"], "the ledger is the OK's, not the run's");
  // What can change a result must be as it is in the release. The driver reads the page file in place of git.
  assert.deepEqual(used.filter((file) => !RUN_FILES.includes(file) && file !== "webapp/static/app.js"), []);
  for (const file of ["docs/internal-uat.md", "scripts/lib/live-run-booth.svg", "scripts/read_quote_files.py"]) assert.ok(used.includes(file), `${file} was not seen, so this check sees too little`);

  // Every line of the checklist is there, and one without a step is never a pass.
  const checklist = [...fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "../docs/internal-uat.md"), "utf8").matchAll(/^\| ([A-Z]{2,3}-\d{2}) \|/gm)].map(([, line]) => line);
  assert.deepEqual([...new Set(result.lines.map((entry) => entry.line))].sort(), [...new Set(checklist)].sort());
  for (const [line, width, reason] of [["SI-04", "D", "no step of this run covers it"], ["LF-03", "M", "the run has the desktop width only"]]) {
    assert.deepEqual(row(line, "A"), { line, role: "A", width, result: "NOT RUN", steps: [{ result: "NOT RUN", reason }] });
  }
  assert.equal(fs.readFileSync(path.join(out, "lines.md"), "utf8").trim().split("\n").length, result.lines.length + 2);

  assert.deepEqual([result.clean_up.ok, result.clean_up.left, result.clean_up.missing_by_this_run, result.clean_up.still_there], [true, [], [], []]);
  assert.deepEqual(await app.everything(), before, "something staff had is not as it was");
  assertNothingPrivate(out, settings, printed);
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
    assertNothingPrivate(folder, settings, printed);
  }
  // The AI the stopped run had used is settled in its OK's ledger, for the next run under that OK.
  assert.deepEqual(results[0].ai.entries.map(({ source }) => source === "reserved"), results[0].ai.entries.map(() => false));
  assert.ok(results[0].ai.spent_usd > 0);
  assert.ok(results[0].removed.length >= 5, "the first clean-up takes away one of each kind and the staff quote");
  assert.deepEqual([results[1].removed, results[1].left, results[1].not_seen_any_more], [[], [], [{ kind: "quote", id: gone }]]);
  assert.ok(!Object.keys(results[1].sent).some((route) => route.startsWith("DELETE")), "the second clean-up has nothing to delete");
  const after = await app.everything();
  for (const [what, was] of Object.entries(before)) {
    if (what === `quote ${gone}`) continue;
    assert.deepEqual(after[what], / quote ids$/.test(what) ? was.filter((id) => id !== gone) : was, `${what} is not as it was`);
  }
});

test("no staff sign-in, no paid AI, a save over the request limit, one answered 502, and steps that go for a staff quote: refused, stopped, cleaned up", { timeout: 200000 }, async () => {
  const before = await app.everything();
  const [, real] = app.quotes.at(-1);
  const steps = path.join(app.work, "bad-steps.mjs");
  const remove = `{ method: "DELETE", headers: { [session.csrf_header]: session.csrf_token } }`;
  fs.writeFileSync(steps, `let tries = 0;
  export default ({ step }) => [step("admin", "DB-06", "Its first try is over the request limit, so the page's own save is refused twice and its box opens", async (kit, app) => {
    await app.openQuote(kit.have.draft);
    if ((tries += 1) > 1) return { tries };
    await app.panel("customer");
    await app.page.evaluate(() => {
      const real = window.fetch;
      window.fetch = (address, options) => real(address, options?.method === "POST" ? { ...options, headers: { ...options.headers, "x-over-limit": "1" } } : options);
    });
    await app.page.locator("#showName").fill("TEST show over the limit");
    await app.page.locator("#showName").press("Tab");
    await app.page.locator("#excelGeneratingModal.is-ready").waitFor();
    throw new Error("the save is refused");
  }), step("admin", "DB-10", "Another person saves the quote first, so the page's own save is refused and its box opens", async (kit, app) => {
    await app.openQuote(kit.have.draft);
    await app.panel("customer");
    await app.page.evaluate(() => {
      const real = window.fetch;
      window.fetch = async (address, options) => {
        if (options?.method !== "POST" || !String(address).endsWith("/api/quote-sessions")) return real(address, options);
        window.fetch = real;
        const session = await (await real("/api/session")).json();
        const theirs = await real(address, { method: "POST", headers: { "content-type": "application/json", [session.csrf_header]: session.csrf_token }, body: options.body.replaceAll("TEST another show", "TEST show of another person") });
        if (theirs.status !== 200) throw new Error("the other person's save is refused");
        return real(address, options);
      };
    });
    await app.page.locator("#showName").fill("TEST another show");
    await app.page.locator("#sideNextButton").click();
    await app.page.locator("#excelGeneratingModal.is-ready").waitFor();
    return { open: await app.text("#excelGeneratingTitle") };
  }), step("admin", "DB-05", "The step after it is not stopped by that box", async (kit, app) => {
    await app.openQuote(kit.have.draft);
    return { quote: await app.quoteId() };
  }), step("admin", "DB-04", "Saves a quote twice, as the page does when the first answer is lost", async (kit, app) => {
    await app.home();
    return app.page.evaluate(async (id) => {
      const session = await (await fetch("/api/session")).json();
      const save = async (headers) => (await fetch("/api/quote-sessions", { method: "POST", headers: { "content-type": "application/json", [session.csrf_header]: session.csrf_token, ...headers },
        body: JSON.stringify({ expected_draft_version: "", quote_session: { session_id: id, draft_state: { quoteSessionId: id, workflowStage: "customer" } } }) })).status;
      return { answers: [await save({ "x-lose-answer": "1" }), await save({})] };
    }, "quote-" + "e".repeat(24));
  }), step("admin", "DB-03", "Goes past the guard with what it was handed", async (kit, app) => {
    const { raw, baseUrl } = app.window;
    const session = await (await raw.get(baseUrl + "/api/session")).json();
    await raw.fetch(baseUrl + ${JSON.stringify(`/api/quote-sessions/${real}`)}, ${remove});
  }), step("admin", "DB-01", "Deletes a quote it did not make", async (kit, app) => {
    await app.home();
    await app.page.evaluate(async (id) => {
      const session = await (await fetch("/api/session")).json();
      await fetch("/api/quote-sessions/" + id, ${remove});
    }, ${JSON.stringify(real)});
  }), step("admin", "DB-02", "Comes after it", async () => {})];\n`);
  const front = await gateway(app.run.server.baseUrl, { lose: ({ headers }) => headers["x-lose-answer"] === "1", limit: ({ headers, url }) => headers["x-over-limit"] === "1" && url === "/api/quote-sessions" });
  // The minute after the made-up limit is not waited for: the app itself had none.
  const waits = [];
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, front.limited() && !waits.length && waits.push(ms) ? 0 : ms));
  const settings = app.settings({ steps, cap: 0, env: ADMIN_ENV, baseUrl: front.baseUrl });
  const printed = [];
  assert.equal(await drive(settings, (line) => printed.push(line), { wait }).finally(front.close), 1);
  const { out, result, row } = outputOf(settings);
  assert.deepEqual([row("DB-10", "A").steps[0].saw, row("DB-05", "A").result, result.notices], [{ open: "Quote not saved" }, "PASS", ["Quote not saved"]], printed.join("\n"));
  // The box of the first try before the wait of the request limit is named on its own; the one above is what fails the run.
  assert.deepEqual([row("DB-06", "A").steps[0].saw, front.limited(), waits, result.waited_out], [{ tries: 2 }, 2, [61000], ["Quote not saved"]], printed.join("\n"));
  assert.equal(front.lost(), "POST /api/quote-sessions 200", "the app saved the quote, and the run was told 502");
  assert.deepEqual(row("DB-04", "A").steps[0].saw, { answers: [502, 409] });
  assert.deepEqual(["DB-03", "DB-01", "DB-02"].map((line) => row(line, "A").result), ["FAIL", "FAIL", "NOT RUN"]);
  assert.match(result.stopped, /refused DELETE \/api\/quote-sessions\/:id: a quote that is not the run's/);
  assert.equal(result.refused.length, 1);
  for (const line of ["PR-03", "AN-03", "QB-10"]) assert.equal(row(line, "A").result, "NOT RUN", `${line} needs paid AI`);
  for (const entry of result.lines.filter(({ role }) => role === "S")) {
    assert.deepEqual([entry.result, entry.steps[0].reason], ["NOT RUN", "the test staff sign-in is not set up (SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_EMAIL)"], entry.line);
  }
  assert.equal(result.sent["POST /api/jobs"], undefined);
  assert.equal(result.clean_up.ok, true, JSON.stringify(result.clean_up));
  assert.deepEqual(await app.everything(), before, "something staff had is not as it was");
  assertNothingPrivate(out, settings, printed);
});
