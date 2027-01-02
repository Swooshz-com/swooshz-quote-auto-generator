// The write guard of the live feature run (scripts/live-feature-run.mjs): what it lets out, what it refuses, and what
// is left behind after a run that stops half way. Made-up data on this machine only.
// Run: node --test tests/test_live_feature_run.mjs (CI job "Validate app: rehearsal check").
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import https from "node:https";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { AiCapError } from "../scripts/lib/ai-budget.mjs";
import { RunAi } from "../scripts/lib/live-run-ai.mjs";
import { CutOffError, LiveRunBrowser, SeatReader } from "../scripts/lib/live-run-browser.mjs";
import { Checklist, ChecklistError } from "../scripts/lib/live-run-checklist.mjs";
import { CleanUp } from "../scripts/lib/live-run-clean-up.mjs";
import { LiveRunGuard, RefusedWrite, ROUTES, STATES } from "../scripts/lib/live-run-guard.mjs";
import { ItemsError, RunItems } from "../scripts/lib/live-run-items.mjs";
import { OkLedger } from "../scripts/lib/live-run-ledger.mjs";
import { OkError, readOkLine, ReleaseFiles, ReleaseOk } from "../scripts/lib/live-run-ok.mjs";
import { AppPage } from "../scripts/lib/live-run-page.mjs";
import { QuoteFlow } from "../scripts/lib/quote-flow-steps.mjs";
import { CORE_STEPS, DELETE_STEPS, mustBeInThePdf, NotRun, PRICES as LIST_PRICES, SIGN_OUT_STEPS, SIGNED_IN_STEPS, SIGNED_OUT_STEPS, step } from "../scripts/lib/live-run-steps.mjs";
import { StepView } from "../scripts/lib/live-run-view.mjs";
import { syntheticPdf } from "../scripts/lib/synthetic-quote-run.mjs";
import { DesignFile, HELPER_DOWN, NOT_SWITCHED_ON, READING_STAGE, RunDesign } from "../scripts/lib/design-file.mjs";
import { isPass, liveFeatureRun, mayBeLeft, parseArgs, RUN_FILES, whatIsLeft, withoutPrivate } from "../scripts/live-feature-run.mjs";
import { UsageError } from "../scripts/rehearsal-check.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
const work = fs.mkdtempSync(path.join(os.tmpdir(), "live-run-"));
test.after(() => fs.rmSync(work, { recursive: true, force: true, maxRetries: 5 }));

const BASE = "https://app.example.test";
const HOST = "app.example.test";
const RELEASE = "a".repeat(40);
const TAG = "20261219-0123abcd";
const NAME = `TEST - live check ${TAG}`;
const mail = (who) => `${who}@example.test`;
const REAL = { quote: "quote-" + "a".repeat(24), odd: "quote-Older_Style-7", price_list: "staff-list", profile: "company-a", template: "qt-staff" };
const OWN = { quote: "quote-" + "b".repeat(24), price_list: "test-live-list", profile: "profile-own", template: "qt-own" };
const RUN_OF = { tag: TAG, host: HOST, release: RELEASE, okRecord: "1", aiCapUsd: 1 };
const FRESH = "quote-" + "c".repeat(24);
const SINCE = "quote-" + "d".repeat(24);
let files = 0;

// The app as the guard reads it: every item it holds, by kind.
class MadeUpApp {
  constructor() {
    this.items = {
      quote: new Map([[REAL.quote, { viewOnly: true }], [REAL.odd, { viewOnly: true }]]),
      price_list: new Map([[REAL.price_list, { name: "Staff list" }]]),
      profile: new Map([[REAL.profile, { name: "Staff company" }]]),
      template: new Map([[REAL.template, { name: "Staff template" }]]),
    };
    this.aiTotal = { status: "none" };
    this.jobs = new Map();
  }

  reader(email = mail("owner"), role = "admin", appHash = "hash") {
    return {
      signedIn: async () => ({ who: email && { email, role }, appHash }),
      item: async (kind, id) => {
        const found = this.items[kind].get(id);
        return found ? { id, viewOnly: false, aiTotal: this.aiTotal, ...found } : null;
      },
      jobStatus: async (id) => this.jobs.get(id) ?? "missing",
    };
  }
}

async function ready({ state = "RUN", staff = true, cap = 1, highQuality = false, app = new MadeUpApp(), ledger: ledgerFile = null } = {}) {
  const file = path.join(work, `items-${files += 1}.jsonl`);
  const items = RunItems.create(file, RUN_OF);
  const ok = new ReleaseOk({ record: "1", release: RELEASE, host: HOST, aiCapUsd: cap, highQuality, ends: Date.now() + 600000 });
  const ledger = cap ? OkLedger.open(ledgerFile ?? path.join(work, `ledger-${files}.jsonl`), { record: ok.record, capUsd: cap, tag: `${TAG}-${files}` }) : null;
  const ai = new RunAi({ ok, ledger, wait: async () => {} });
  const seats = { admin: { email: mail("owner") }, ...(staff ? { staff: { email: mail("helper") } } : {}) };
  const guard = new LiveRunGuard({ baseUrl: BASE, ok, items, ai, seats, appHash: "hash" });
  const admin = guard.window("admin", app.reader());
  const helper = staff ? guard.window("staff", app.reader(mail("helper"), "operator")) : null;
  const run = { app, file, ledger, items, ai, guard, admin, staff: helper };
  if (state === "CLOSED") return run;
  await guard.checkSignIn(admin);
  if (staff) await guard.checkSignIn(helper);
  items.saveBefore({ quote: [REAL.quote, REAL.odd], price_list: [REAL.price_list], profile: [REAL.profile], template: [REAL.template, "standard"] }, "standard");
  guard.start();
  for (const kind of ["price_list", "profile", "template", "quote"]) {
    const entry = items.plan({ kind, seat: "admin", id: ["quote", "price_list"].includes(kind) ? OWN[kind] : null, name: kind === "quote" ? null : `${NAME} ${kind}` });
    items.made(entry, OWN[kind]);
    app.items[kind].set(OWN[kind], { name: kind === "quote" ? undefined : `${NAME} ${kind}` });
  }
  app.items.quote.set(SINCE, { viewOnly: true });
  if (state === "STOPPED") guard.stop("test");
  if (state === "CLEAN" || state === "ENDED") await guard.startCleanUp();
  if (state === "ENDED") guard.end();
  return run;
}

const ask = (run, method, route, data, { seat = "admin", base = BASE } = {}) => run.guard.admit(run[seat], {
  method, url: base + route, body: data === undefined ? null : Buffer.from(typeof data === "string" ? data : JSON.stringify(data)),
});
// A fault inside a rule also refuses, so a test must see that it was the rule that said no.
const byRule = (error) => error instanceof RefusedWrite && ![TypeError, ReferenceError, SyntaxError, RangeError].some((fault) => error.cause instanceof fault);
const refused = async (run, ...request) => {
  await assert.rejects(ask(run, ...request), byRule, `${request[0]} ${request[1]} was let through, or the rule broke`);
  assert.equal(run.guard.state === "RUN", false, "a refused write must stop the run");
};

// The app's own answer to a delete, of any kind of item: a price list's has more beside it.
const DELETED = { status: "deleted" };
const list = (id, extra = {}) => ({ id, source: "", label: `${NAME} price_list`, items: [], update_existing: false, editing_reference_id: "", ...extra });
const job = (type, id, extra = {}) => ({ type, job_id: "job-" + "1".repeat(12), payload: { quote_session: { session_id: id }, ...extra } });
const PRICES = "/api/settings/pricing-references";
const PROFILES = "/api/settings/profiles";
const TEMPLATES = "/api/settings/quote-templates";

// Every command of the plan's matrix, with the states it is allowed in. Written out here, not read from the guard.
const always = ["CLOSED", "RUN", "STOPPED", "CLEAN", "ENDED"];
const MATRIX = [
  ["read", always, "GET", "/api/quote-sessions/" + REAL.quote],
  ["sign in", ["CLOSED", "RUN", "STOPPED", "CLEAN"], "POST", "/login", "email=x"],
  ["sign out", always, "POST", "/logout", {}],
  ["page log", always, "POST", "/api/log", { event: "x" }],
  ["create a quote", ["RUN"], "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" }],
  ["save the run's quote", ["RUN"], "POST", "/api/quote-sessions", { session_id: OWN.quote, expected_draft_version: "1".repeat(64) }],
  ["tick a line of it", ["RUN"], "POST", "/api/quote-sessions/line-decisions", { session_id: OWN.quote, lines: [] }],
  ["pick a price on it", ["RUN"], "POST", "/api/quote-sessions/pricing-selections", { quote_session: { session_id: OWN.quote } }],
  ["copy it", ["RUN"], "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "", copied_from_session_id: OWN.quote, draft_state: { customerStepCheckpoint: { sessionId: OWN.quote } } }],
  ["analyse it", ["RUN"], "POST", "/api/jobs", job("draft", OWN.quote)],
  ["chat about it", ["RUN"], "POST", "/api/jobs", job("basis_chat", OWN.quote)],
  ["Excel of it", ["RUN"], "POST", "/api/jobs", job("generate", OWN.quote)],
  ["PDF of it", ["RUN"], "POST", "/api/jobs", job("generate_pdf", OWN.quote)],
  ["price lines", ["RUN"], "POST", "/api/line-items/normalize", { line_items: [] }],
  ["check a price file", ["RUN"], "POST", "/api/pricing-reference/validate", { filename: "x" }],
  ["price the rows of a copy before it is saved", ["RUN"], "POST", "/api/line-items/normalize", { quote_session: { session_id: FRESH }, line_items: [] }],
  ["read a price file", ["RUN"], "POST", PRICES + "/import-preview", { filename: "x" }],
  ["create a price list", ["RUN"], "POST", PRICES, list("test-new-list")],
  ["change the run's price list", ["RUN"], "POST", PRICES, list(OWN.price_list, { update_existing: true, editing_reference_id: OWN.price_list })],
  ["tag it with the run's template", ["RUN"], "POST", `${PRICES}/${OWN.price_list}/quote-template`, { source: "company", quote_template_id: OWN.template }],
  ["create a template", ["RUN"], "POST", TEMPLATES, { definition: { name: `${NAME} other` } }],
  ["change the run's template", ["RUN"], "POST", `${TEMPLATES}/${OWN.template}`, { definition: { name: `${NAME} template` }, save_number: 1 }],
  ["preview a template", ["RUN"], "POST", TEMPLATES + "/preview", { definition: {} }],
  ["create a profile", ["RUN"], "POST", PROFILES, { operation: "create", id: "p", label: `${NAME} other` }],
  ["change the run's profile", ["RUN"], "POST", PROFILES, { operation: "update", revision: 1, id: OWN.profile, label: `${NAME} profile` }],
  ["delete the run's quote", ["RUN", "CLEAN"], "DELETE", "/api/quote-sessions/" + OWN.quote],
  ["delete its price list", ["RUN", "CLEAN"], "DELETE", `${PRICES}/${OWN.price_list}?source=company`],
  ["delete its price list at the version just read", ["RUN", "CLEAN"], "DELETE", `${PRICES}/${OWN.price_list}?source=company&save_revision=exact-order%3A${"a".repeat(64)}`],
  ["delete its template", ["RUN", "CLEAN"], "DELETE", `${TEMPLATES}/${OWN.template}?save_number=1`],
  ["delete its profile", ["RUN", "CLEAN"], "DELETE", `${PROFILES}/${OWN.profile}?revision=1`],
  // Never, in any state.
  ["save a real quote", [], "POST", "/api/quote-sessions", { session_id: REAL.quote, expected_draft_version: "1".repeat(64) }],
  ["save a real quote as new", [], "POST", "/api/quote-sessions", { session_id: REAL.quote, expected_draft_version: "" }],
  ["save a real quote with an odd id", [], "POST", "/api/quote-sessions", { session_id: REAL.odd }],
  ["save a quote named one level down", [], "POST", "/api/quote-sessions", { session_id: OWN.quote, quote_session: { session_id: REAL.quote } }],
  ["save with two ids that disagree", [], "POST", "/api/quote-sessions", { session_id: REAL.quote, quote_session: { session_id: OWN.quote } }],
  ["save with no id", [], "POST", "/api/quote-sessions", {}],
  ["save with spaces round the id", [], "POST", "/api/quote-sessions", { session_id: ` ${REAL.quote}`, expected_draft_version: "" }],
  ["save a quote that is nobody's as if it existed", [], "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "1".repeat(64) }],
  ["save with no version at all", [], "POST", "/api/quote-sessions", { session_id: FRESH }],
  ["price the rows of a real quote", [], "POST", "/api/line-items/normalize", { quote_session: { session_id: REAL.quote }, line_items: [] }],
  ["price the rows of a quote staff made since", [], "POST", "/api/line-items/normalize", { quote_session: { session_id: SINCE }, line_items: [] }],
  ["copy a real quote", [], "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "", copied_from_session_id: REAL.quote }],
  ["copy a real quote, named by its Customer step", [], "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "", draft_state: { customerStepCheckpoint: { sessionId: REAL.quote } } }],
  ["a new field that names a real quote", [], "POST", "/api/quote-sessions", { session_id: OWN.quote, more: [{ target_quote_id: REAL.quote }] }],
  ["tick a real quote", [], "POST", "/api/quote-sessions/line-decisions", { session_id: REAL.quote, lines: [] }],
  ["price a real quote", [], "POST", "/api/quote-sessions/pricing-selections", { quote_session: { session_id: REAL.quote } }],
  ["analyse a real quote", [], "POST", "/api/jobs", job("draft", REAL.quote)],
  ["Excel of a real quote", [], "POST", "/api/jobs", job("generate", REAL.quote)],
  ["a job with no quote", [], "POST", "/api/jobs", { type: "draft", payload: {} }],
  ["a job with its type in another field", [], "POST", "/api/jobs", { job_type: "draft", session_id: OWN.quote }],
  ["a job of a type that is not known", [], "POST", "/api/jobs", job("other", OWN.quote)],
  ["a price list over a real one", [], "POST", PRICES, list(REAL.price_list)],
  ["change a real price list", [], "POST", PRICES, list(REAL.price_list, { update_existing: true, editing_reference_id: REAL.price_list })],
  ["change a real price list, named second", [], "POST", PRICES, list(OWN.price_list, { update_existing: true, editing_reference_id: REAL.price_list })],
  ["a price list staff made since", [], "POST", PRICES, list("new-staff-list", { update_existing: true, editing_reference_id: "new-staff-list", items: [{ name: NAME }] })],
  ["a price list with no test name", [], "POST", PRICES, list("test-new-list", { label: "Price list" })],
  ["rename the run's price list", [], "POST", PRICES, list(OWN.price_list, { label: `${NAME} renamed`, update_existing: true, editing_reference_id: OWN.price_list })],
  ["tag a real price list", [], "POST", `${PRICES}/${REAL.price_list}/quote-template`, { source: "company", quote_template_id: "standard" }],
  ["tag the run's price list with a real template", [], "POST", `${PRICES}/${OWN.price_list}/quote-template`, { source: "company", quote_template_id: REAL.template }],
  ["change a real template", [], "POST", `${TEMPLATES}/${REAL.template}`, { definition: { name: `${NAME} template` }, save_number: 1 }],
  ["set the default template", [], "POST", TEMPLATES + "/default", { template_id: OWN.template }],
  ["change a real profile", [], "POST", PROFILES, { operation: "update", revision: 1, id: REAL.profile, label: "Staff company" }],
  ["change a real profile through an export", [], "POST", PROFILES, { schema: "swooshz.quote-company-profile.v1", operation: "update", revision: 1, id: OWN.profile, profile: { id: REAL.profile, label: `${NAME} profile` } }],
  ["change a real profile past a made-up export", [], "POST", PROFILES, { schema: "other", operation: "update", revision: 1, label: "company-a", profile: { id: OWN.profile, label: `${NAME} profile` } }],
  ["share the run's profile with everyone", [], "POST", PROFILES, { operation: "access", revision: 1, id: OWN.profile, label: `${NAME} profile`, access: { visibility: "shared" } }],
  ["a profile save that does not say what it is", [], "POST", PROFILES, { id: "p", label: `${NAME} other` }],
  ["delete a real quote", [], "DELETE", "/api/quote-sessions/" + REAL.quote],
  ["delete a real price list", [], "DELETE", `${PRICES}/${REAL.price_list}?source=company`],
  ["delete a real template", [], "DELETE", `${TEMPLATES}/${REAL.template}?save_number=1`],
  ["delete a real profile", [], "DELETE", `${PROFILES}/${REAL.profile}?revision=1`],
  ["delete a real price list at its version", [], "DELETE", `${PRICES}/${REAL.price_list}?source=company&save_revision=exact-order%3A${"a".repeat(64)}`],
  ["delete a bundled price list", [], "DELETE", `${PRICES}/${OWN.price_list}?source=bundled`],
  ["delete with a second source after the version", [], "DELETE", `${PRICES}/${OWN.price_list}?source=company&save_revision=a&source=bundled`],
  ["delete with a body", [], "DELETE", "/api/quote-sessions/" + OWN.quote, { session_id: REAL.quote }],
  ["send feedback", [], "POST", "/api/feedback", { message: "x" }],
  ["change a report's status", [], "POST", "/api/support/feedback/fb-1/status", { status: "closed" }],
  ["the old analysis route", [], "POST", "/api/draft", { quote_session: { session_id: OWN.quote } }],
  ["the old Excel route", [], "POST", "/api/generate", { quote_session: { session_id: OWN.quote } }],
  ["platform sign-in", [], "POST", "/api/platform/launch", {}],
  ["a route that is not known", [], "POST", "/api/settings/workspace", {}],
  ["a known path with another method", [], "PUT", "/api/quote-sessions/" + OWN.quote, {}],
  ["a body that is not JSON", [], "POST", PROFILES, "x=1"],
  ["a body that is a list", [], "POST", "/api/quote-sessions", [{ session_id: OWN.quote }]],
  ["a write with a query", [], "POST", "/api/quote-sessions?session_id=" + REAL.quote, { session_id: OWN.quote }],
];

for (const state of STATES) {
  test(`R1 R2 R5: what may leave while the run is ${state}`, async () => {
    for (const [name, allowedIn, method, route, data] of MATRIX) {
      const run = await ready({ state });
      const sent = await ask(run, method, route, data).then(() => true, (error) => { assert.ok(byRule(error), `${name}: ${error.cause?.stack ?? error.stack}`); return false; });
      assert.equal(sent, allowedIn.includes(state), `${name} while ${state}: ${run.guard.refused.at(-1)?.reason ?? "sent"}`);
      run.items.close();
    }
  });
}

test("R1: every write route of the server has a row, and every row is a route of the server", () => {
  const source = fs.readFileSync(path.join(root, "webapp", "server.py"), "utf8");
  const part = (from, to) => source.slice(source.indexOf(from), source.indexOf(to, source.indexOf(from)));
  const named = (name) => new RegExp(`^${name} = "([^"]+)"`, "m").exec(source)[1];
  const written = (text) => new Set([
    ...[...text.matchAll(/parsed\.path == ("[^"]+"|[A-Z_]+)/g)].map(([, route]) => (route.startsWith('"') ? route.slice(1, -1) : named(route))),
    ...[...text.matchAll(/re\.fullmatch\(\s*r"([^"]+)"/g)].map(([, route]) => route.replace("([A-Za-z0-9_-]+)", ":id").replace("(?:/:id)?", "/:id")),
  ].filter((route) => route.startsWith("/") && !route.startsWith("/api/v1")));
  const found = { POST: written(part("    def handle_post_request(self)", "    def handle_quote_session_delete(")), DELETE: written(part("    def do_DELETE(self)", "    def do_OPTIONS(self)")) };
  // One handler serves both methods here: its two fixed names and the list itself.
  const templates = part("    def handle_quote_template_route(", "    def current_ai_log_tracking(");
  for (const route of written(templates)) found.DELETE.add(route), found.POST.add(route);
  found.POST.add("/api/settings/quote-templates");
  for (const [, name] of templates.matchAll(/method == "POST" and target == "([a-z]+)"/g)) found.POST.add("/api/settings/quote-templates/" + name);
  for (const method of ["POST", "DELETE"]) {
    assert.ok(found[method].size >= 4, `the ${method} routes could not be read out of server.py`);
    assert.deepEqual(ROUTES.filter((row) => row.method === method).map((row) => row.route).sort(), [...found[method]].sort(), `the guard's ${method} rows and the server's routes differ: give each new route a row, even if it says never`);
  }
  // Any other write method would need rows of its own.
  assert.deepEqual([...source.matchAll(/^    def do_([A-Z]+)\(/gm)].map(([, name]) => name).sort(), ["DELETE", "GET", "HEAD", "OPTIONS", "POST"].filter((name) => source.includes(`    def do_${name}(`)));
});

test("R1: another site is refused; a read of one does not stop the run, a write does", async () => {
  const run = await ready();
  await assert.rejects(ask(run, "GET", "/x", undefined, { base: "https://other.example.test" }), RefusedWrite);
  assert.equal(run.guard.state, "RUN");
  await refused(run, "POST", "/api/log", {}, { base: "https://other.example.test" });
  assert.ok(!JSON.stringify(run.guard.refused).includes("other.example"), "a refusal keeps no address");
});

test("R3: an item is on the list file before its request leaves", async () => {
  const run = await ready();
  for (const [route, data, want] of [
    ["/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" }, FRESH],
    [PRICES, list("test-new-list"), "test-new-list"],
    [PROFILES, { operation: "create", id: "p", label: `${NAME} second company` }, `${NAME} second company`],
    [TEMPLATES, { definition: { name: `${NAME} second template` } }, `${NAME} second template`],
  ]) {
    await ask(run, "POST", route, data);
    const last = JSON.parse(fs.readFileSync(run.file, "utf8").trim().split("\n").at(-1));
    assert.equal(last.event, "planned");
    assert.ok([last.id, last.name].includes(want));
  }
});

test("R4: what is already there is never the run's, so it can never be deleted", async () => {
  for (const [kind, id, route, data, status, answer] of [
    ["quote", FRESH, "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" }, 409, { status: "conflict" }],
    ["quote", FRESH, "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" }, 403, {}],
    ["price_list", "test-new-list", PRICES, list("test-new-list"), 400, { errors: ['A pricing reference named "x" already exists. Choose a different name.'] }],
    ["price_list", "test-new-list", PRICES, list("test-new-list"), 200, { status: "unchanged", pricing_reference: { id: "test-new-list" } }],
  ]) {
    const run = await ready();
    (await ask(run, "POST", route, data)).answered(status, answer);
    assert.equal(run.items.find(kind, id).state, "not_ours", kind);
    run.app.items[kind].set(id, { name: data.label });
    await refused(run, "DELETE", kind === "quote" ? `/api/quote-sessions/${id}` : `${PRICES}/${id}?source=company`);
    assert.ok(!run.items.left().some((entry) => entry.id === id), "clean-up must not see it");
  }
});

test("an item the app refused to make is not the run's to delete", async () => {
  for (const status of [400, 413, 422, 429]) {
    const run = await ready();
    (await ask(run, "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" })).answered(status, {});
    run.app.items.quote.set(FRESH, {});
    await refused(run, "DELETE", `/api/quote-sessions/${FRESH}`);
  }
});

test("a quote the app called someone else's, or did not make, gets no change of lines and no Excel", async () => {
  for (const [status, state] of [[409, "not_ours"], [400, "planned"], [500, "planned"]]) {
    for (const [route, data] of [["/api/quote-sessions/line-decisions", { session_id: FRESH, lines: [] }], ["/api/jobs", job("generate", FRESH)]]) {
      const run = await ready();
      (await ask(run, "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" })).answered(status, {});
      run.app.items.quote.set(FRESH, { viewOnly: true });
      await refused(run, "POST", route, data);
      assert.deepEqual([run.items.find("quote", FRESH).state, run.guard.refused.at(-1).reason], [state, "a quote that is not the run's"], `${status} ${route}`);
    }
  }
});

test("R4: the server answering with an item that was there before stops the run and lists nothing", async () => {
  const run = await ready();
  (await ask(run, "POST", PROFILES, { operation: "create", id: "p", label: `${NAME} x` })).answered(200, { status: "saved", profile: { id: REAL.profile } });
  assert.equal(run.guard.state, "STOPPED");
  assert.equal(run.items.entries.at(-1).state, "not_ours");
});

test("a save sent while the first one is still on its way waits for it", async () => {
  const run = await ready();
  const first = await ask(run, "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" });
  const second = ask(run, "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "1".repeat(64) });
  const early = await Promise.race([second.then(() => "let out"), new Promise((resolve) => setTimeout(() => resolve("waiting"), 50))]);
  assert.equal(early, "waiting");
  first.answered(200, { quote_session: { session_id: FRESH } });
  await second;
  assert.equal(run.items.find("quote", FRESH).state, "made");
});

test("a create whose answer was lost is the run's only once the app confirms it", async () => {
  const save = { session_id: FRESH, expected_draft_version: "1".repeat(64) };
  const run = await ready();
  (await ask(run, "POST", "/api/quote-sessions", { ...save, expected_draft_version: "" })).unanswered();
  run.app.items.quote.set(FRESH, {});
  await ask(run, "POST", "/api/quote-sessions", save);
  const other = await ready();
  (await ask(other, "POST", "/api/quote-sessions", { ...save, expected_draft_version: "" })).unanswered();
  other.app.items.quote.set(FRESH, { viewOnly: true });
  await refused(other, "POST", "/api/quote-sessions", save);
});

test("a create answered by something in front of the app counts as lost, whatever the page's next try is told", async () => {
  const save = { session_id: FRESH, expected_draft_version: "" };
  for (const status of [500, 502, 503, 504, 408, 302, 200]) {
    // The app saved it, and nobody heard. The next try is told that it is already there.
    const late = await ready();
    (await ask(late, "POST", "/api/quote-sessions", save)).answered(status, null);
    (await ask(late, "POST", "/api/quote-sessions", save)).answered(409, { status: "conflict" });
    assert.equal(late.items.find("quote", FRESH).state, "planned", `${status}: clean-up must look for it`);
    const seen = await ready();
    (await ask(seen, "POST", "/api/quote-sessions", save)).answered(status, null);
    seen.app.items.quote.set(FRESH, {});
    await ask(seen, "POST", "/api/quote-sessions", save);
    assert.equal(seen.items.find("quote", FRESH).state, "made", `${status}: the app says it is this sign-in's`);
  }
  // A plain no from the app leaves nothing to look for, until the page asks again.
  for (const [kind, id, route, data] of [["quote", FRESH, "/api/quote-sessions", save], ["price_list", "test-new-list", PRICES, list("test-new-list")]]) {
    const run = await ready();
    (await ask(run, "POST", route, data)).answered(429, {});
    assert.equal(run.items.find(kind, id).saidNo, true);
    (await ask(run, "POST", route, data)).unanswered();
    assert.equal(run.items.find(kind, id).saidNo, false, kind);
  }
});

test("a run that was stopped while a rule waited lets that write out no more", async () => {
  const run = await ready();
  let open;
  const gate = new Promise((resolve) => { open = resolve; });
  const reader = run.admin.reader;
  run.admin.reader = { ...reader, item: async (...args) => { await gate; return reader.item(...args); } };
  const sent = ask(run, "DELETE", "/api/quote-sessions/" + OWN.quote);
  await new Promise((resolve) => setTimeout(resolve, 20));
  run.guard.stop("stopped by hand");
  open();
  await assert.rejects(sent, /not allowed while the run is STOPPED/);
  assert.equal(run.items.find("quote", OWN.quote).deleteSent, false);
});

test("writes are decided one at a time: the same create twice at once is one item", async () => {
  const run = await ready();
  const save = () => ask(run, "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" });
  const both = [save(), save()];
  (await Promise.race(both)).answered(200, { quote_session: { session_id: FRESH } });
  await Promise.all(both);
  assert.equal(run.items.entries.filter(({ id }) => id === FRESH).length, 1);
});

test("clean-up waits for the answer of every create that was let out", async () => {
  const run = await ready();
  const ticket = await ask(run, "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" });
  let began = false;
  const start = run.guard.startCleanUp().then(() => { began = true; });
  await new Promise((resolve) => setTimeout(resolve, 50));
  assert.equal(began, false);
  ticket.answered(200, { quote_session: { session_id: FRESH } });
  await start;
  assert.equal(run.items.find("quote", FRESH).state, "made");
});

test("R2: a delete is refused when the app no longer says it is the item the run made", async () => {
  for (const [kind, change, route] of [
    ["quote", { viewOnly: true }, "/api/quote-sessions/" + OWN.quote],
    ["price_list", { name: "Staff took it over" }, `${PRICES}/${OWN.price_list}?source=company`],
    ["template", { name: "Staff took it over" }, `${TEMPLATES}/${OWN.template}?save_number=2`],
    ["profile", { name: "Staff took it over" }, `${PROFILES}/${OWN.profile}?revision=2`],
  ]) {
    const run = await ready();
    run.app.items[kind].set(OWN[kind], change);
    await refused(run, "DELETE", route);
  }
});

test("an item is changed or deleted only under the sign-in that made it", async () => {
  const theirs = async (options) => {
    const run = await ready(options);
    (await ask(run, "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" }, { seat: "staff" })).answered(200, { quote_session: { session_id: FRESH } });
    run.app.items.quote.set(FRESH, {});
    return run;
  };
  const change = { session_id: FRESH, expected_draft_version: "1".repeat(64) };
  await ask(await theirs(), "POST", "/api/quote-sessions", change, { seat: "staff" });
  await refused(await theirs(), "POST", "/api/quote-sessions", change);
  await refused(await theirs(), "POST", "/api/quote-sessions", { session_id: "quote-" + "d".repeat(24), expected_draft_version: "", copied_from_session_id: FRESH });
  await refused(await theirs(), "POST", "/api/jobs", job("generate", FRESH));
  await refused(await theirs(), "DELETE", "/api/quote-sessions/" + FRESH);
  await refused(await theirs(), "DELETE", "/api/quote-sessions/" + OWN.quote, undefined, { seat: "staff" });

  // In clean-up the staff sign-in deletes its own. The admin sign-in may only when that one cannot.
  const working = await theirs();
  await working.guard.startCleanUp();
  working.app.items.quote.set(FRESH, {});
  await assert.rejects(ask(working, "DELETE", "/api/quote-sessions/" + FRESH), RefusedWrite);
  (await ask(working, "DELETE", "/api/quote-sessions/" + FRESH, undefined, { seat: "staff" })).answered(403, {});
  working.app.items.quote.set(FRESH, { viewOnly: true });
  (await ask(working, "DELETE", "/api/quote-sessions/" + FRESH)).answered(200, DELETED);
  assert.equal(working.items.find("quote", FRESH).state, "gone");

  const away = await theirs();
  await away.guard.startCleanUp();
  away.guard.close(away.staff);
  away.app.items.quote.set(FRESH, { viewOnly: true });
  await ask(away, "DELETE", "/api/quote-sessions/" + FRESH);
  await assert.rejects(ask(away, "DELETE", "/api/quote-sessions/" + REAL.quote), RefusedWrite, "a real staff quote");

  // Never before clean-up, also when the staff sign-in is away.
  const early = await theirs();
  early.guard.close(early.staff);
  early.app.items.quote.set(FRESH, { viewOnly: true });
  await refused(early, "DELETE", "/api/quote-sessions/" + FRESH);

  // One the run only planned as staff was never confirmed as its own, so the admin sign-in leaves it.
  const planned = await ready();
  (await ask(planned, "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" }, { seat: "staff" })).unanswered();
  planned.app.items.quote.set(FRESH, { viewOnly: true });
  await planned.guard.startCleanUp();
  planned.guard.close(planned.staff);
  await assert.rejects(ask(planned, "DELETE", "/api/quote-sessions/" + FRESH), RefusedWrite);
});

test("R6: the wrong person, role or app version on either sign-in stops the run before its first write", async () => {
  const good = { admin: [mail("owner"), "admin", "hash"], staff: [mail("helper"), "operator", "hash"] };
  for (const seat of ["admin", "staff"]) {
    for (const [what, at, value] of [["account", 0, mail("someone")], ["role", 1, seat === "admin" ? "operator" : "admin"], ["app version", 2, "other"], ["nobody", 0, null]]) {
      const run = await ready({ state: "CLOSED" });
      for (const name of ["admin", "staff"]) {
        const says = [...good[name]];
        if (name === seat) says[at] = value;
        run[name].reader = run.app.reader(...says);
      }
      const results = await Promise.allSettled([run.guard.checkSignIn(run.admin), run.guard.checkSignIn(run.staff)]);
      assert.ok(results.some((result) => result.status === "rejected"), `${seat}: ${what}`);
      run.items.saveBefore({ quote: [], price_list: [], profile: [], template: [] }, "standard");
      assert.throws(() => run.guard.start(), RefusedWrite);
      await assert.rejects(run.guard.startCleanUp(), RefusedWrite);
      await refused(run, "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" });
      assert.ok(!run.guard.stopReason.includes("@"), "the reason names no account");
    }
  }
});

test("R6: the run starts only for the host in the OK, with every sign-in and the earlier items checked", async () => {
  const run = await ready({ state: "CLOSED" });
  assert.throws(() => new LiveRunGuard({ baseUrl: "https://other.example.test", ok: run.guard.ok, items: run.items, ai: run.ai, seats: {}, appHash: "hash" }), RefusedWrite);
  await run.guard.checkSignIn(run.admin);
  run.items.saveBefore({ quote: [], price_list: [], profile: [], template: [] }, "standard");
  assert.throws(() => run.guard.start(), RefusedWrite, "the staff sign-in was not checked");
  const early = await ready({ state: "CLOSED", staff: false });
  await early.guard.checkSignIn(early.admin);
  assert.throws(() => early.guard.start(), RefusedWrite, "the earlier items were not saved");
});

test("R6: a new sign-in closes that browser until it is checked again", async () => {
  const run = await ready();
  await ask(run, "POST", "/login", "email=x");
  await refused(run, "POST", "/api/quote-sessions/line-decisions", { session_id: OWN.quote });
  const again = await ready();
  await ask(again, "POST", "/login", "email=x");
  await again.guard.checkSignIn(again.admin);
  await ask(again, "POST", "/api/quote-sessions/line-decisions", { session_id: OWN.quote });
  await ask(again, "POST", "/logout", {});
  again.admin.reader = again.app.reader(mail("someone"));
  await assert.rejects(again.guard.checkSignIn(again.admin), RefusedWrite);
  await refused(again, "DELETE", "/api/quote-sessions/" + OWN.quote);
});

test("R8: paid AI is booked in the ledger file before the call leaves, once for each job", async () => {
  const run = await ready();
  const spent = () => run.ledger.summary().entries.map((entry) => [entry.label, entry.usd, entry.source.split(" ")[0]]);
  const send = async () => (await ask(run, "POST", "/api/jobs", job("draft", OWN.quote))).answered(202, { status: "queued" });
  await send();
  assert.deepEqual(spent(), [["draft", 0.25, "reserved"]]);
  await send();
  assert.equal(spent().length, 1, "the same job sent again is the same cost");
  run.app.jobs.set(job("draft").job_id, "completed");
  run.app.aiTotal = { status: "reported", display: "USD 0.06" };
  await ask(run, "POST", PRICES, list("test-new-list"));
  assert.deepEqual(spent(), [["draft", 0.06, "reported"], ["price list save", 0.1, "fixed"]]);
  await ask(run, "POST", PRICES + "/import-preview", { filename: "x" });
  assert.equal(run.ledger.spentUsd, 0.41);
  const reused = await ready();
  await ask(reused, "POST", "/api/jobs", job("draft", OWN.quote));
  await refused(reused, "POST", "/api/jobs", job("basis_chat", OWN.quote));
});

test("R8: no OK for AI, no room, an unreported cost, no job id or High Quality without an OK: refused", async () => {
  for (const [method, route, data] of [["POST", "/api/jobs", job("draft", OWN.quote)], ["POST", PRICES, list("test-new-list")], ["POST", PRICES + "/import-preview", {}]]) {
    await refused(await ready({ cap: 0 }), method, route, data);
    await refused(await ready({ cap: 0.05 }), method, route, data);
  }
  const unreported = await ready();
  (await ask(unreported, "POST", "/api/jobs", job("draft", OWN.quote))).answered(202, {});
  unreported.app.jobs.set(job("draft").job_id, "completed");
  unreported.app.aiTotal = { status: "unavailable" };
  await refused(unreported, "POST", "/api/jobs", { ...job("basis_chat", OWN.quote), job_id: "job-" + "2".repeat(12) });
  assert.equal(unreported.ledger.closed, true);
  assert.match(await unreported.ai.refusal(0.01), /was not reported/);
  await refused(await ready(), "POST", "/api/jobs", { ...job("draft", OWN.quote), job_id: undefined });
  for (const mode of ["high_quality", "xhigh", "High_Accuracy ", 1, null]) await refused(await ready(), "POST", "/api/jobs", job("draft", OWN.quote, { analysis_mode: mode }));
  await ask(await ready({ highQuality: true }), "POST", "/api/jobs", job("draft", OWN.quote, { analysis_mode: "high_quality" }));
  await ask(await ready(), "POST", "/api/jobs", job("draft", OWN.quote, { analysis_mode: "standard" }));
});

test("R8: one OK has one ledger: what one run uses, the next run cannot use again", async () => {
  const file = path.join(work, "one-ok.jsonl");
  const open = (tag, capUsd = 0.6, record = "1") => OkLedger.open(file, { record, capUsd, tag });
  const first = open("first");
  first.settle(first.book("price list save", 0.1), 0.1, "fixed");
  const over = OkLedger.open(path.join(work, "over-ok.jsonl"), { record: "1", capUsd: 0.3, tag: "x" });
  assert.throws(() => over.settle(over.book("draft", 0.25), 0.31, "reported"), /over the US\$0\.3 cap/);
  // Booked, and then that run was killed: it stays counted.
  first.book("draft", 0.25);
  assert.equal(open("second").spentUsd, 0.35);
  const next = await ready({ cap: 0.6, ledger: file });
  assert.match(await next.ai.refusal(0.3), /US\$0\.35 of this OK's US\$0\.6 is used/);
  (await ask(next, "POST", "/api/jobs", job("draft", OWN.quote))).answered(202, {});
  assert.equal(next.ledger.spentUsd, 0.6);
  await refused(await ready({ cap: 0.6, ledger: file }), "POST", PRICES, list("test-new-list"));
  assert.throws(() => open("third", 1), AiCapError, "the same OK with another cap");
  assert.throws(() => open("third", 0.6, "2"), AiCapError, "another OK");
  const damaged = path.join(work, "damaged-ok.jsonl");
  fs.writeFileSync(damaged, '{"event":"booked"}\n');
  assert.throws(() => OkLedger.open(damaged, { record: "1", capUsd: 1, tag: "x" }), AiCapError);
  // A line cut off by a kill is skipped, then and later.
  const cut = path.join(work, "cut-ok.jsonl");
  OkLedger.open(cut, { record: "1", capUsd: 1, tag: "a" }).book("draft", 0.25);
  fs.appendFileSync(cut, '{"event":"booked","n":"');
  for (const tag of ["b", "c"]) assert.equal(OkLedger.open(cut, { record: "1", capUsd: 1, tag }).spentUsd, 0.25);
});

test("R8: two runs that book under one OK at the same moment cannot both take the last of its cap", (t) => {
  const file = path.join(work, "same-moment.jsonl");
  const [one, two] = ["one", "two"].map((tag) => OkLedger.open(file, { record: "1", capUsd: 0.4, tag }));
  // The other run's booking lands after this one has looked, and before its own line is written.
  const write = fs.writeSync;
  let between = () => { between = () => {}; two.book("draft", 0.25); };
  t.mock.method(fs, "writeSync", (...args) => { between(); return write(...args); });
  assert.throws(() => one.book("draft", 0.25), AiCapError);
  assert.equal(one.spentUsd, 0.25);
});

test("R8: a paid job the app lost is not free: it stays counted and closes the ledger; one the app refused is free", async () => {
  const paid = { ...job("draft", OWN.quote) };
  for (const answer of [(ticket) => ticket.answered(202, {}), (ticket) => ticket.answered(502, null), (ticket) => ticket.unanswered()]) {
    const run = await ready();
    const ticket = await ask(run, "POST", "/api/jobs", paid);
    assert.equal(ticket.wantsAnswer, true, "whoever sends it must tell its answer");
    answer(ticket);
    // The app was restarted: it no longer knows the job.
    await refused(run, "POST", PRICES, list("test-new-list"));
    assert.deepEqual([run.ledger.spentUsd, run.ledger.closed], [0.25, true]);
  }
  const run = await ready();
  (await ask(run, "POST", "/api/jobs", paid)).answered(429, {});
  await run.ai.settle();
  assert.deepEqual([run.ledger.spentUsd, run.ledger.closed], [0, false]);
  // The page sends it again and this time the app takes it.
  (await ask(run, "POST", "/api/jobs", paid)).answered(202, {});
  assert.equal(run.ledger.spentUsd, 0.25);
  // Booked, but the run stopped before it left.
  const stopped = await ready();
  const reader = stopped.admin.reader;
  stopped.admin.reader = { ...reader, item: async (...args) => { stopped.guard.stop("stopped by hand"); return reader.item(...args); } };
  await assert.rejects(ask(stopped, "POST", "/api/jobs", paid), RefusedWrite);
  await stopped.ai.settle();
  assert.equal(stopped.ledger.spentUsd, 0);
});

test("R8: every worktree of this computer's copy keeps the ledgers in one folder", async () => {
  const main = path.join(work, "copy");
  const git = (...args) => execFileSync("git", ["-c", "user.name=Test", "-c", "user.email=test@example.test", ...args], { cwd: main, stdio: "pipe", windowsHide: true });
  fs.mkdirSync(main);
  git("init", "--quiet");
  git("commit", "--quiet", "--allow-empty", "--no-verify", "--no-gpg-sign", "-m", "x");
  git("worktree", "add", "--quiet", "--detach", "../other");
  const folders = await Promise.all([main, path.join(work, "other")].map((folder) => new ReleaseFiles(folder).ledgerFolder()));
  assert.equal(folders[0], folders[1]);
  assert.equal(path.relative(fs.realpathSync.native(main), fs.realpathSync.native(path.dirname(path.dirname(path.dirname(folders[0]))))), "");
});

test("R10: the list file is read back as it was, a cut last line included; a damaged or used one is refused", async () => {
  const run = await ready();
  await ask(run, "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" });
  run.items.close();
  assert.throws(() => RunItems.create(run.file, RUN_OF), ItemsError, "a run never resumes");
  fs.appendFileSync(run.file, '{"event":"made","n":5,"id":"quo');
  for (let time = 0; time < 2; time += 1) {
    const again = RunItems.open(run.file);
    assert.deepEqual(again.left().map((entry) => [entry.kind, entry.state]), [["price_list", "made"], ["profile", "made"], ["template", "made"], ["quote", "made"], ["quote", "planned"]]);
    assert.equal(again.find("quote", REAL.quote), null);
    again.close();
  }
  const text = fs.readFileSync(run.file, "utf8");
  for (const [name, broken] of [
    ["a line in the middle is cut", text.replace('"event":"made"', '"event":"ma')],
    ["no first line", text.split("\n").slice(1).join("\n")],
    ["an unknown event", text + '{"event":"other","n":1}\n'],
    ["an item nobody listed", text + '{"event":"made","n":99,"id":"quote-x"}\n'],
    ["a planned item that was there before", text.replace('"kind":"quote","seat"', '"kind":"other","seat"')],
    ["empty", ""],
  ]) {
    const file = path.join(work, "broken.jsonl");
    fs.writeFileSync(file, broken);
    assert.throws(() => RunItems.open(file), ItemsError, name);
  }
  assert.throws(() => RunItems.open(path.join(work, "missing.jsonl")), ItemsError);
});

const CREATED = "2026-12-19T01:00:00Z";
const NOW = Date.parse("2026-12-19T02:00:00Z");
const LINE = `LIVE-RUN-OK v1 release=${RELEASE} host=${HOST} roles=admin+staff ai_cap_usd=0.5 high_quality=no expires=2026-12-19T23:00:00Z`;
const OK = { schema: "sqag-live-run-ok/v1", record: "12345", release_commit: RELEASE, host: HOST, roles: "admin+staff", ai_cap_usd: 0.5, high_quality: false, expires_at: "2026-12-19T23:00:00Z" };
const COMMENT = { id: 12345, created_at: CREATED, author_association: "MEMBER", body: `The owner said yes to the run.\r\n\r\n${LINE}\r\n` };
async function readOk({ file = OK, comment = COMMENT, now = NOW, raw } = {}) {
  const place = path.join(work, "ok.json");
  fs.writeFileSync(place, raw ?? JSON.stringify(file));
  return ReleaseOk.read(place, { readComment: async () => comment, now });
}

test("R7: the OK is read from the file and the recorded comment, and only when both say the same", async () => {
  const ok = await readOk();
  assert.deepEqual({ ...ok }, { record: "12345", release: RELEASE, host: HOST, aiCapUsd: 0.5, highQuality: false, ends: Date.parse(OK.expires_at) });
  // The controller may correct the comment's other text after it was written.
  await readOk({ comment: { ...COMMENT, updated_at: "2026-12-19T01:30:00Z", body: `Edited.\n\n${LINE}` } });
  const { ai_cap_usd: cap, ...noCap } = OK;
  assert.equal((await readOk({ file: noCap, comment: { ...COMMENT, body: LINE.replace("ai_cap_usd=0.5", "ai_cap_usd=0") } })).paidAi, false);
  assert.ok(cap);
});

test("R7: a missing, old, foreign or different OK is refused", async () => {
  await assert.rejects(ReleaseOk.read(path.join(work, "no-such-ok.json"), { readComment: async () => COMMENT, now: NOW }), OkError);
  const said = (from, to) => ({ ...COMMENT, body: COMMENT.body.replace(from, to) });
  for (const [name, options] of Object.entries({
    "not JSON": { raw: "yes" },
    "a list": { raw: "[]" },
    "another schema": { file: { ...OK, schema: "sqag-live-run-ok/v2" } },
    "an unknown field": { file: { ...OK, note: "x" } },
    "the old single role": { file: { ...OK, roles: "admin" }, comment: said("roles=admin+staff", "roles=admin") },
    "no record": { file: { ...OK, record: "" } },
    "a record that is a path": { file: { ...OK, record: "1/../2" } },
    "expired": { now: Date.parse("2026-12-19T23:00:00Z") },
    "valid for too long": { file: { ...OK, expires_at: "2026-12-20T01:00:01Z" }, comment: said("2026-12-19T23:00:00Z", "2026-12-20T01:00:01Z") },
    "a date that does not exist": { file: { ...OK, expires_at: "2026-12-32T01:00:00Z" }, comment: said("2026-12-19T23:00:00Z", "2026-12-32T01:00:00Z") },
    "another release": { file: { ...OK, release_commit: "b".repeat(40) } },
    "another host": { file: { ...OK, host: "other.example.test" } },
    "a higher cap than was said": { file: { ...OK, ai_cap_usd: 1 } },
    "a cap over the most allowed": { file: { ...OK, ai_cap_usd: 2 }, comment: said("ai_cap_usd=0.5", "ai_cap_usd=2") },
    "a cap that is text": { file: { ...OK, ai_cap_usd: "0.5" } },
    "High Quality that was not said": { file: { ...OK, high_quality: true } },
    "no fixed line": { comment: { ...COMMENT, body: "The owner said yes." } },
    "another comment": { comment: { ...COMMENT, id: 54321 } },
    "a comment by a passer-by": { comment: { ...COMMENT, author_association: "NONE" } },
    "no comment": { comment: null },
  })) await assert.rejects(readOk(options), OkError, name);
});

test("R7: the public line names a test app without its server's address, and only a test app", async () => {
  const says = (host) => ({ ...COMMENT, body: COMMENT.body.replace(HOST, host) });
  for (const app of ["quote-rehearsal", "quote-rehearsal-copy"]) {
    const file = { ...OK, host: `${app}.192.0.2.7.sslip.io` };
    assert.equal((await readOk({ file, comment: says(`${app}.server-ip.sslip.io`) })).host, file.host);
    await assert.rejects(readOk({ file, comment: says(file.host) }), /server-ip/);
    await assert.rejects(readOk({ file, comment: says(`${app === "quote-rehearsal" ? "quote-rehearsal-copy" : "quote-rehearsal"}.server-ip.sslip.io`) }), /differ \(host\)/);
  }
  for (const live of ["quote.192.0.2.7.sslip.io", "quote-rehearsal.example.test"]) {
    await assert.rejects(readOk({ file: { ...OK, host: live }, comment: says("quote-rehearsal.server-ip.sslip.io") }), /differ \(host\)/);
  }
});

// 192.0.2.7 is an address kept for examples; each of these spells it, or one like it, as a host name or a browser can.
const ADDRESS_FORMS = {
  "the plain form": "quote-rehearsal.192.0.2.7.sslip.io",
  "with a port": "quote-rehearsal.192.0.2.7.sslip.io:8443",
  "in dashes": "quote-rehearsal.192-0-2-7.sslip.io",
  "in dashes in the app's own name": "quote-rehearsal-copy-192-0-2-7.sslip.io",
  "in hex": "quote-rehearsal.c0000207.nip.io",
  "in hex joined to the name": "quote-rehearsal-c0000207.nip.io",
  "in hex of letters only": "quote-rehearsal.cafebabe.nip.io",
  "in hex of letters only, joined": "quote-cafebabe.nip.io",
  "in hex of letters only, in halves": "quote-rehearsal.cafe-babe.nip.io",
  "in hex of letters only, in pairs": "quote-rehearsal-ca-fe-ba-be.nip.io",
  "in hex of letters only, in dotted pairs": "quote-rehearsal.ca.fe.ba.be.nip.io",
  "as one number": "quote-rehearsal.3221225991.example.test",
  "under another wildcard name": "192.0.2.7.wildcard.example.test",
  "as a bare address": "192.0.2.7",
  "as a bare address with a port": "192.0.2.7:8443",
  "as a bare number": "3221225991",
  "as a bare hex number": "0xc0000207",
  "with a short last part": "192.0.519",
  "in octal": "0300.0.2.7",
  "as the newer kind of address": "2001-db8--1.sslip.io",
  "written backwards": "7.2.0.192.in-addr.example.test",
};

test("R7: the public line never holds an address, however it is written", async () => {
  for (const [name, host] of Object.entries(ADDRESS_FORMS)) {
    const comment = { ...COMMENT, body: COMMENT.body.replace(HOST, host) };
    await assert.rejects(readOk({ file: { ...OK, host }, comment }), (error) => error instanceof OkError && /server-ip/.test(error.message) && !error.message.includes(host), name);
  }
});

test("R7: a host with an address is said in public with server-ip in its place, and still names one app", async () => {
  const says = (host) => ({ ...COMMENT, body: COMMENT.body.replace(HOST, host) });
  for (const [host, said] of Object.entries({
    "quote-rehearsal.192-0-2-7.sslip.io": "quote-rehearsal.server-ip.sslip.io",
    "quote-rehearsal.cafebabe.nip.io": "quote-rehearsal.server-ip.nip.io",
    "quote-rehearsal.ca.fe.ba.be.nip.io": "quote-rehearsal.server-ip.nip.io",
    "192.0.2.7:8443": "server-ip:8443",
    "app2.example.test": "server-ip.example.test",
    // Words that only look like hex stay as they are.
    "facade.decade-cafe.example.test:8443": "facade.decade-cafe.example.test:8443",
  })) {
    assert.equal((await readOk({ file: { ...OK, host }, comment: says(said) })).host, host);
    for (const other of ["other.server-ip.sslip.io", "server-ip", said.replace(/:\d+$/, "") + ":1"]) {
      await assert.rejects(readOk({ file: { ...OK, host }, comment: says(other) }), /differ \(host\)/, `${host} as ${other}`);
    }
  }
});

test("R7: the fixed line is accepted in one form only", () => {
  assert.equal(readOkLine(LINE).host, HOST);
  const point = (...codes) => String.fromCodePoint(...codes);
  const hostile = {
    "two of them": `${LINE}\n\n${LINE}`,
    "a second one that differs": `${LINE}\n\n${LINE.replace("no", "yes")}`,
    "the word again in the text": `No ${"live-run-ok"} yet.\n\n${LINE}`,
    "the word again, spaced out": `L I V E run ok later\n\n${LINE}`,
    "a repeated field": LINE + " high_quality=yes",
    "a repeated field in the middle": LINE.replace(" roles=", ` host=${HOST} roles=`),
    "an unknown field": LINE + " more=1",
    "another order": LINE.replace(/(release=\S+) (host=\S+)/, "$2 $1"),
    "two spaces": LINE.replace(" host=", "  host="),
    "a space at the end": LINE + " ",
    "a space at the start": " " + LINE,
    "a tab": LINE.replace(" host=", "\thost="),
    "small letters": LINE.replace("LIVE-RUN-OK", "live-run-ok"),
    "another version": LINE.replace(" v1 ", " v2 "),
    "a short release": LINE.replace(RELEASE, RELEASE.slice(1)),
    "capital hex": LINE.replace(RELEASE, RELEASE.toUpperCase()),
    "an address with a path": LINE.replace(HOST, HOST + "/x"),
    "a cap with a spare zero": LINE.replace("=0.5", "=0.50"),
    "a cap with no digit": LINE.replace("=0.5", "=."),
    "a cap in another notation": LINE.replace("=0.5", "=5e-1"),
    "a quoted line": `> ${LINE}`,
    "a list entry": `- ${LINE}`,
    "in a code block": "```\n\n" + LINE + "\n```",
    "after a code block that never ends": "~~~text\nx\n\n" + LINE,
    "in a hidden comment": `<!--\n\n${LINE}\n-->`,
    "in a comment with the other end mark": `<!--\n\n${LINE}\n--!>`,
    "in a comment that never ends": `<!--\n\n${LINE}`,
    "in a marked part": `<?php\n\n${LINE}\n?>`,
    "in a folded part": `<details>\n\n${LINE}\n</details>`,
    "inside a sentence": `The line would be ${LINE}`,
    "struck out": `~~${LINE}~~`,
    "under a quote, which takes the line in": `> The owner might say:\n${LINE}`,
    "under a list entry": `- maybe\n${LINE}`,
    "under a table": `| a |\n| --- |\n${LINE}`,
    "under a footnote": `x[^1]\n\n[^1]: not said\n${LINE}`,
    "under other text": `The line would be\n${LINE}`,
    "joined to the next line": LINE.replace(" host=", "\nhost="),
    "nothing": "",
    "not text": null,
    "a huge comment": "x".repeat(80000) + "\n\n" + LINE,
    // Characters a person cannot see, or takes for another: each is built from its code point.
    "a lone CR": LINE.replace(" host=", `${point(0x0d)}host=`),
    "a lone CR at the end": LINE + point(0x0d),
    "a next-line mark": `x${point(0x85)}${LINE}`,
    "a line separator": `x${point(0x2028)}${LINE}`,
    "a paragraph separator": LINE + point(0x2029),
    "a byte order mark": point(0xfeff) + LINE,
    "a no-break space": LINE.replace(" host=", `${point(0xa0)}host=`),
    "a wide space": LINE.replace(" host=", `${point(0x3000)}host=`),
    "a zero-width space": LINE.replace("host=", `ho${point(0x200b)}st=`),
    "a zero-width space in the word": LINE.replace("LIVE", `LI${point(0x200b)}VE`),
    "a look-alike hyphen": LINE.replace("LIVE-RUN", `LIVE${point(0x2011)}RUN`),
    "a look-alike letter": LINE.replace("host=", `h${point(0x043e)}st=`),
    "wide letters": `${point(0xff2c, 0xff29, 0xff36, 0xff25)}-RUN-OK no\n\n${LINE}`,
    "a right-to-left mark": LINE.replace("no", `${point(0x202e)}no`),
  };
  for (const [name, body] of Object.entries(hostile)) assert.throws(() => readOkLine(body), OkError, name);
});

test("R7: nothing in the run's scripts writes an OK", () => {
  const scripts = fs.readdirSync(path.join(root, "scripts", "lib")).filter((name) => name.startsWith("live-run-")).map((name) => path.join("scripts", "lib", name));
  scripts.push(path.join("scripts", "live-feature-run.mjs"));
  for (const script of scripts) {
    const source = fs.readFileSync(path.join(root, script), "utf8");
    assert.doesNotMatch(source, /comments\W[^\n]*(POST|PATCH)|-X |--method|issue comment/, `${script} writes to GitHub`);
    if (/OK_SCHEMA|OK_WORD|sqag-live-run-ok/.test(source)) assert.doesNotMatch(source, /writeFile|appendFile|createWriteStream|openSync/, `${script} knows the OK's form and writes files`);
  }
});

test("the guard's own files must be as they are in the release, or as they are on main", async () => {
  const files = ["scripts/lib/a.mjs", "scripts/lib/b.mjs"];
  const source = (release, main) => new ReleaseFiles(root, { git: async ([command, ref]) => {
    if (command === "hash-object") return "new\n";
    const [commit, file] = ref.split(":");
    const blob = (commit === RELEASE ? release : main)[files.indexOf(file)];
    if (!blob) throw new Error("not there");
    return blob + "\n";
  } });
  assert.equal(await source(["new", "new"], []).requireReviewed(RELEASE, files), "release");
  assert.equal(await source(["old", "new"], ["new", "new"]).requireReviewed(RELEASE, files), "main");
  await assert.rejects(source(["new", "old"], ["old", "new"]).requireReviewed(RELEASE, files), OkError, "part from each is neither");
  await assert.rejects(source(["new"], ["new"]).requireReviewed(RELEASE, files), OkError, "a file that is in neither");
  // The real reader, on this repository's own last commit.
  const here = new ReleaseFiles(root);
  assert.match(await here.appHash("HEAD"), /^[0-9a-f]{64}$/);
  await assert.rejects(here.appHash("0".repeat(40)), OkError);
});

// Clean-up against the made-up app: a delete that passes the guard takes the item away, unless the app answers otherwise.
// answers: of the first deletes, a status, or what something in front of the app gives as { front: body, reached, status }:
// a 200 unless it says so, and reached says whether the app was asked at all. whileWaiting: what happens in the app during a
// wait. stuck: the app says a delete worked, and the item is still there.
// front.answer: what a read of a quote gets while something stands in front of the app.
async function cleaning({ staff = true, answers = [], before = () => {}, whileWaiting = () => {}, stuck = false, front = {} } = {}) {
  const run = await ready({ state: "RUN", staff });
  const waits = [];
  const sent = [];
  const windowOf = (seat, reader) => ({
    record: run[seat],
    reader: { ...reader, named: async (kind, name) => [...run.app.items[kind]].filter(([, item]) => item.name === name).map(([id]) => ({ id, name })),
      list: async () => ({ ids: Object.fromEntries(Object.entries(run.app.items).map(([kind, items]) => [kind, [...items.keys()]])), defaultTemplate: run.app.defaultTemplate ?? "standard" }) },
    send: async (method, route) => {
      const ticket = await run.guard.admit(run[seat], { method, url: BASE + route });
      sent.push(`${seat} ${route.split("?")[0]}`);
      const next = answers.shift() ?? 200;
      const { status = 200, front: body = DELETED, reached = true } = typeof next === "number" ? { status: next, front: next === 200 ? DELETED : {} } : next;
      if (status === 200 && reached && !stuck) for (const items of Object.values(run.app.items)) items.delete(route.split(/[/?]/).findLast((part) => items.has(part)));
      ticket.answered(status, body);
      return status;
    },
  });
  const reader = run.app.reader();
  const withPath = { ...reader, item: async (kind, id) => {
    if (kind === "quote" && front.answer) return new SeatReader(BASE, async () => front.answer).item(kind, id);
    const found = await reader.item(kind, id);
    const route = { quote: `/api/quote-sessions/${id}`, price_list: `${PRICES}/${id}?source=company`, template: `${TEMPLATES}/${id}?save_number=1`, profile: `${PROFILES}/${id}?revision=1` }[kind];
    return found && { ...found, remove: route };
  } };
  for (const window of [run.admin, run.staff]) if (window) window.reader = withPath;
  run.app.items.template.set("standard", { name: "Standard" });
  await before(run);
  if (!staff) run.items.made(run.items.plan({ kind: "quote", seat: "staff", id: FRESH }));
  await run.guard.startCleanUp();
  const windows = { admin: windowOf("admin", withPath), ...(staff ? { staff: windowOf("staff", withPath) } : {}) };
  const cleanUp = new CleanUp({ guard: run.guard, items: run.items, windows, wait: async (ms) => { waits.push(ms); whileWaiting(run); } });
  await cleanUp.run();
  const check = await cleanUp.check();
  return { ...run, windows, waits, sent, removed: cleanUp.removed.map(({ kind, id }) => `${kind} ${id}`), left: cleanUp.left, check, done: cleanUp.isDone(check) };
}
const ALL_OWN = [["price_list", OWN.price_list], ["profile", OWN.profile], ["template", OWN.template], ["quote", OWN.quote]].map((item) => item.join(" "));

test("clean-up takes the run's items away, the price list first, and leaves every other one", async () => {
  const done = await cleaning();
  assert.deepEqual([done.removed, done.left], [ALL_OWN, []]);
  assert.deepEqual(done.check, { missing_by_this_run: [], not_seen_any_more: [], still_there: [], not_proved_ours: [], not_seen: [], default_template_same: true });
});

test("clean-up leaves what it cannot be sure of, and names it: renamed since, two of one name, one that was there before", async () => {
  const renamed = await cleaning({ before: ({ app }) => app.items.template.set(OWN.template, { name: "Staff's own now" }) });
  assert.deepEqual(renamed.left, [{ kind: "template", id: OWN.template, name: `${NAME} template`, sign_in: "admin", reason: "someone gave it another name since" }]);
  assert.ok(renamed.app.items.template.has(OWN.template));
  // Made, but the answer was lost: the name is all there is to go by.
  const lost = (ids) => cleaning({ before: ({ app, items }) => {
    items.plan({ kind: "profile", seat: "admin", name: `${NAME} lost` });
    for (const id of ids) app.items.profile.set(id, { name: `${NAME} lost` });
  } });
  assert.deepEqual((await lost([])).left, []);
  assert.ok((await lost(["profile-lost"])).removed.includes("profile profile-lost"));
  assert.deepEqual((await lost(["profile-lost", "profile-twin"])).left.map(({ reason }) => reason), ["2 items have its name, so a person must look"]);
  assert.deepEqual((await lost([REAL.profile])).left.map(({ reason }) => reason), ["an item with its name was there before the run"]);
});

test("an item that reaches the app after clean-up looked is taken away: in the same clean-up, or in any later one", async () => {
  const plan = ({ items }) => items.plan({ kind: "quote", seat: "admin", id: FRESH });
  const soon = await cleaning({ before: plan, whileWaiting: ({ app }) => app.items.quote.set(FRESH, {}) });
  assert.deepEqual([soon.removed, soon.check.not_seen], [[...ALL_OWN, `quote ${FRESH}`], []]);

  const later = await cleaning({ before: plan });
  assert.deepEqual([later.done, later.waits.length, later.check.not_seen], [true, 1, [{ kind: "quote", id: FRESH, name: null, sign_in: "admin" }]], "it is named, not called gone");
  later.app.items.quote.set(FRESH, {});
  later.items.close();
  const items = RunItems.open(later.file);
  later.guard.items = items;
  const again = new CleanUp({ guard: later.guard, items, windows: later.windows, wait: async () => {} });
  await again.run();
  assert.deepEqual(again.removed, [{ kind: "quote", id: FRESH }]);
  assert.ok(!later.app.items.quote.has(FRESH));
});

test("clean-up is not done while something of the run's may still be there", async () => {
  const answered = async (run, ...answers) => {
    for (const [status, after = () => {}] of answers) {
      (await ask(run, "POST", "/api/quote-sessions", { session_id: FRESH, expected_draft_version: "" })).answered(status, {});
      after(run);
    }
  };
  const saved = ({ app }) => app.items.quote.set(FRESH, {});
  const lost = await cleaning({ before: (run) => answered(run, [502], [409, saved]) });
  assert.deepEqual([lost.done, lost.removed.at(-1), lost.app.items.quote.has(FRESH)], [true, `quote ${FRESH}`, false]);
  // Told at the first try that it is there: it cannot be proved the run's, so it is left, and a person is told.
  const first = await cleaning({ before: (run) => answered(run, [409, saved]) });
  assert.deepEqual([first.done, first.check.not_proved_ours, first.app.items.quote.has(FRESH)], [false, [{ kind: "quote", id: FRESH }], true]);
  const stuck = await cleaning({ stuck: true });
  assert.deepEqual([stuck.done, stuck.check.still_there.length], [false, 4]);
  assert.equal((await cleaning({ answers: [500, 500] })).done, false);
  assert.equal((await cleaning()).done, true);
  // One the app refused to make: nothing to look for, nothing taken away.
  const never = await cleaning({ before: (run) => answered(run, [400]) });
  assert.deepEqual([never.done, never.removed, never.waits, never.check.not_seen], [true, ALL_OWN, [], []]);
});

test("a run that left something, saw a page fault or a 5xx, was stopped or has a failed line is not a pass", () => {
  const good = { stopped: null, errors: [], clean_up: { ok: true }, counts: { pass: 1, fail: 0, not_run: 5 } };
  assert.equal(isPass(good), true);
  assert.equal(isPass({ ...good, notices: [], waited_out: ["Quote not saved"] }), true, "the box of a first try before the wait of the request limit");
  for (const bad of [{ stopped: "x" }, { notices: ["Quote not saved"] }, { errors: ["the server answered 502"] }, { clean_up: { ok: false } }, { clean_up: undefined }, { clean_up: { ok: true, default_template_same: false } }, { counts: { ...good.counts, fail: 1 } }, { ai: { within_cap: false, not_read: "x" } }]) assert.equal(isPass({ ...good, ...bad }), false, JSON.stringify(bad));
});

test("a price list's delete names the version it was read at, and none on a server that gives none", async () => {
  const revision = `exact-order:${"a".repeat(64)}`;
  const answering = (detail) => new SeatReader(BASE, async (url) => {
    const { pathname, search } = new URL(url);
    const body = pathname === PRICES ? { pricing_references: [{ id: OWN.price_list, label: NAME, source: "company" }] } : detail;
    assert.equal(pathname === PRICES ? search : `${pathname}${search}`, pathname === PRICES ? "" : `${PRICES}/${OWN.price_list}?source=company`);
    return { status: () => (body ? 200 : 404), json: async () => body ?? { error: "Not found" } };
  });
  const removed = async (detail) => (await answering(detail).item("price_list", OWN.price_list))?.remove;
  assert.equal(await removed({ pricing_reference: {}, save_revision: revision }), `${PRICES}/${OWN.price_list}?source=company&save_revision=${encodeURIComponent(revision)}`);
  assert.equal(await removed({ pricing_reference: {} }), `${PRICES}/${OWN.price_list}?source=company`);
  assert.equal(await answering(null).item("price_list", OWN.price_list), null);
});

// An answer to a read. body null: words that are no JSON.
const answer = (status, body) => ({ status: () => status, json: async () => { if (body === null) throw new SyntaxError("not JSON"); return body; } });
// What says nothing of whether a quote is there: a 404 in other words than the app's "Not found", and a 200 without the quote.
const NO_ANSWER = [...[null, {}, [], "Not found", { message: "no route" }, { status: 404 }, { status: "not_found" }, { error: { code: 404 } }, { status: 404, error: "Not Found" }, { error: "no healthy upstream" }, { error: "Not found." }, { error: "" }].map((body) => answer(404, body)),
  ...[null, {}, { quote_session: null }, { error: "Not found" }].map((body) => answer(200, body)), answer(410, { error: "Not found" })];
const nameOf = async (one) => `${one.status()} ${await one.json().then(JSON.stringify, () => "no JSON")}`;

test("an item is gone only in the app's own words: any other 404, or a 200 without it, leaves it on the list, and clean deletes it", async () => {
  // The app says {"error":"Not found"} to a read. Its {"status":"not_found"} is only ever the answer to a delete, which is not believed.
  const answering = (one) => new SeatReader(BASE, async () => one);
  for (const own of [{ error: "Not found" }, { error: "Not found", error_code: "NOT_FOUND" }]) {
    assert.deepEqual([await answering(answer(404, own)).item("quote", OWN.quote), await answering(answer(404, own)).jobStatus("job-x")], [null, "missing"], JSON.stringify(own));
  }
  // What is there is read as it is.
  assert.deepEqual(await answering(answer(200, { quote_session: { view_only: true, ai_spend: { total: 0.4 } } })).item("quote", OWN.quote), { id: OWN.quote, viewOnly: true, aiTotal: 0.4, remove: `/api/quote-sessions/${OWN.quote}` });
  assert.equal(await answering(answer(200, { status: "running" })).jobStatus("job-x"), "running");
  for (const other of NO_ANSWER) {
    const name = await nameOf(other);
    await assert.rejects(answering(other).item("quote", OWN.quote), /the app answered \d+/, name);
    await assert.rejects(answering(other).jobStatus("job-x"), /the app answered \d+/, name);
    const front = { answer: other };
    const behind = await cleaning({ front });
    assert.deepEqual([behind.done, behind.left.map(({ kind, id }) => [kind, id]), behind.app.items.quote.has(OWN.quote)], [false, [["quote", OWN.quote]], true], name);
    front.answer = null;
    behind.items.close();
    const items = RunItems.open(behind.file);
    behind.guard.items = items;
    const again = new CleanUp({ guard: behind.guard, items, windows: behind.windows, wait: async () => {} });
    await again.run();
    assert.deepEqual([again.removed, again.left, behind.app.items.quote.has(OWN.quote)], [[{ kind: "quote", id: OWN.quote }], [], false], name);
  }
  // A price list is read twice: in the list of them all, and by itself for its version.
  const listed = new SeatReader(BASE, async (url) => answer(200, new URL(url).pathname === PRICES ? { pricing_references: [{ id: OWN.price_list, label: NAME, source: "company" }] } : {}));
  await assert.rejects(listed.item("price_list", OWN.price_list), /the app answered 200 without pricing_reference/);
  // The same for the answer to the delete itself: the third and the fourth of the run's items are asked twice.
  const away = await cleaning({ answers: [200, 200, 200, 404, 404] });
  assert.deepEqual([away.done, away.left.map(({ id }) => id), away.items.left().map(({ id }) => id)], [false, [OWN.quote], [OWN.quote]]);
  away.items.close();
  const items = RunItems.open(away.file);
  away.guard.items = items;
  const again = new CleanUp({ guard: away.guard, items, windows: away.windows, wait: async () => {} });
  await again.run();
  assert.deepEqual([again.removed, away.app.items.quote.has(OWN.quote)], [[{ kind: "quote", id: OWN.quote }], false]);
});

// A 200 to a delete that is not the app's: a sign-in page (no JSON), nothing, or JSON of something in front of it.
const NOT_DELETED = [null, {}, [], "deleted", { status: "ok" }, { status: "not_found" }, { status: "Deleted" }, { status: ["deleted"] }, { deleted: true }, { error: "Not found" }];
// The next clean command, from the same list file.
const cleanAgain = async (behind) => {
  behind.items.close();
  behind.sent.length = 0;
  const items = RunItems.open(behind.file);
  behind.guard.items = items;
  const again = new CleanUp({ guard: behind.guard, items, windows: behind.windows, wait: async () => {} });
  await again.run();
  return { removed: again.removed, left: again.left, sent: [...behind.sent] };
};

test("the scripts that read the app on live share one rule for what is gone", () => {
  const folder = path.join(root, "scripts");
  const scripts = [...fs.readdirSync(folder), ...fs.readdirSync(path.join(folder, "lib")).map((name) => `lib/${name}`)].filter((name) => name.endsWith(".mjs"));
  const own = scripts.filter((name) => /=== "Not found"/.test(fs.readFileSync(path.join(folder, name), "utf8")));
  assert.deepEqual(own, ["lib/live-run-answer.mjs"], "a second copy of saysGone");
});

test("a delete counts only with the app's own answer: after any other 200 the item stays on the list and is named, and the next clean deletes it once", async () => {
  const quote = { kind: "quote", id: OWN.quote };
  for (const body of NOT_DELETED) {
    const name = JSON.stringify(body);
    // The quote is the last of the four.
    const behind = await cleaning({ answers: [200, 200, 200, { front: body, reached: false }] });
    assert.deepEqual([behind.done, behind.left, behind.sent.length], [false, [{ ...quote, name: null, sign_in: "admin", reason: "a 200 that is not the app's answered the delete, and it is still there" }], 4], name);
    assert.deepEqual(await cleanAgain(behind), { removed: [quote], left: [], sent: [`admin /api/quote-sessions/${OWN.quote}`] }, name);
    assert.ok(!behind.app.items.quote.has(OWN.quote) && behind.app.items.quote.has(SINCE), name);
    // The app did delete it, and only its answer was replaced: the read says so, and nothing is sent twice.
    const reached = await cleaning({ answers: [200, 200, 200, { front: body }] });
    assert.deepEqual([reached.done, reached.left, reached.removed, reached.sent.length], [true, [], ALL_OWN, 4], name);
  }
  // Each kind of item, and a second 200 of that sort after the wait for the request limit.
  for (const [at, item] of ALL_OWN.entries()) {
    const behind = await cleaning({ answers: [...Array(at).fill(200), 429, { front: {}, reached: false }] });
    assert.deepEqual([behind.left.map(({ kind, id }) => `${kind} ${id}`), behind.sent.length], [[item], 5], item);
    assert.deepEqual((await cleanAgain(behind)).removed.map(({ kind, id }) => `${kind} ${id}`), [item]);
  }
  // The app's words with another status are no answer of the app's either.
  const mixed = { status: 502, front: DELETED, reached: false };
  const behind = await cleaning({ answers: [200, 200, 200, mixed, mixed] });
  assert.deepEqual([behind.left.map(({ id, reason }) => [id, reason]), behind.sent.length], [[[OWN.quote, "the app answered 502 to the delete"]], 5]);
  assert.deepEqual((await cleanAgain(behind)).removed, [quote]);
});

test("each delete route of the server says 200 only with the words the guard waits for", () => {
  const source = fs.readFileSync(path.join(root, "webapp", "server.py"), "utf8");
  const deletes = [...source.matchAll(/"status": "deleted"( if deleted else "not_found")?/g)].map(([, or]) => (or ? "or not_found" : "always"));
  assert.deepEqual(deletes.sort(), ["always", "or not_found", "or not_found", "or not_found"], "a delete route answers in another way: see saysDeleted");
  assert.equal([...source.matchAll(/status=200 if deleted else 404/g)].length, 3);
});

test("a 200 to a delete that is not the app's lets nothing more through: no write to the item, no second delete in the run, and no admin for a staff quote", async () => {
  const own = [["POST", "/api/quote-sessions", { session_id: OWN.quote, expected_draft_version: "1".repeat(64) }], ["POST", "/api/jobs", job("generate", OWN.quote)], ["DELETE", "/api/quote-sessions/" + OWN.quote]];
  for (const request of own) {
    const run = await ready();
    (await ask(run, "DELETE", "/api/quote-sessions/" + OWN.quote)).answered(200, null);
    await refused(run, ...request);
    await run.guard.startCleanUp();
    await ask(run, "DELETE", "/api/quote-sessions/" + OWN.quote);
    await assert.rejects(ask(run, "DELETE", "/api/quote-sessions/" + REAL.quote), RefusedWrite);
  }
  const plan = ({ app, items }) => { items.made(items.plan({ kind: "quote", seat: "staff", id: FRESH })); app.items.quote.set(FRESH, {}); };
  const route = `/api/quote-sessions/${FRESH}`;
  const own4 = [200, 200, 200, 200];
  // Refused by the app, the staff sign-in's delete goes to the admin, as ever. Any 200 in place of the app's does not.
  for (const [answers, want] of [[[403, 403], ["staff", "staff", "admin"]], [[{ front: null, reached: false }], ["staff"]], [[502, { front: null, reached: false }], ["staff", "staff"]]]) {
    const done = await cleaning({ before: plan, answers: [...own4, ...answers] });
    assert.deepEqual(done.sent.slice(4), want.map((seat) => `${seat} ${route}`), JSON.stringify(answers));
  }
});

test("what a clean-up leaves is printed by name: what it could not delete, and what is there though the app said it was deleted", async () => {
  const quote = `quote ${OWN.quote}`;
  const behind = await cleaning({ answers: [{ front: null, reached: false }, 200, 200, { front: null, reached: false }] });
  const why = "(a 200 that is not the app's answered the delete, and it is still there)";
  assert.deepEqual(whatIsLeft({ left: behind.left, ...behind.check }), [`Left behind: price list ${NAME} price_list ${why}`, `Left behind: ${quote} ${why}`]);
  const stuck = await cleaning({ stuck: true });
  assert.deepEqual(whatIsLeft({ left: stuck.left, ...stuck.check }), [`price list ${NAME} price_list`, `profile ${NAME} profile`, `template ${NAME} template`, quote].map((item) => `Still there, though the app said it was deleted: ${item}. A person must look.`));
  assert.deepEqual(whatIsLeft({ left: [], not_checked: "x" }), []);
});

test("something may be left when, and only when, an item on the run's list is not known to be gone", async () => {
  const quote = { kind: "quote", seat: "admin", id: FRESH };
  // What became of the one item, as the list tells it; what the check after the clean-up saw, where it could look; the answer.
  const cases = [
    ["nothing was asked for", () => {}, null, false],
    ["its save was never answered", () => {}, null, true, quote],
    ["the app said no to it", (items, entry) => items.saidNo(entry), null, false, quote],
    ["asked for again after a no, and never answered", (items, entry) => { items.saidNo(entry); items.sentAgain(entry); }, null, true, quote],
    ["made", (items, entry) => items.made(entry), null, true, quote],
    ["made and gone", (items, entry) => { items.made(entry); items.gone(entry); }, { ok: false, not_checked: "x" }, false, quote],
    ["gone, the app said, and the check still sees it", (items, entry) => { items.made(entry); items.gone(entry); }, { ok: false, still_there: [quote], not_proved_ours: [] }, true, quote],
    ["the app had it already, and nobody looked whose it is", (items, entry) => items.notOurs(entry), { ok: false, not_checked: "x" }, true, quote],
    ["the app had it already, and it is new since the run began", (items, entry) => items.notOurs(entry), { ok: false, still_there: [], not_proved_ours: [quote] }, true, quote],
    ["the app had it already, and it is not there", (items, entry) => items.notOurs(entry), { ok: true, still_there: [], not_proved_ours: [] }, false, quote],
  ];
  for (const [what, became, cleanUp, want, plan] of cases) {
    const { items } = await ready();
    for (const entry of items.left()) items.gone(entry);
    became(items, plan && items.plan(plan));
    assert.equal(mayBeLeft(items, cleanUp), want, what);
  }
});

test("clean-up waits out the request limit once, and says what is left when a delete keeps failing", async () => {
  const slow = await cleaning({ answers: [429] });
  assert.deepEqual([slow.waits.length, slow.left], [1, []]);
  const broken = await cleaning({ answers: [500, 500] });
  assert.deepEqual(broken.left.map(({ id, reason }) => [id, reason]), [[OWN.price_list, "the app answered 500 to the delete"]]);
});

test("the staff sign-in is away: an admin takes its quote away, and its profile is named as left", async () => {
  const done = await cleaning({ staff: false, before: ({ app, items }) => {
    app.items.quote.set(FRESH, { viewOnly: true });
    items.made(items.plan({ kind: "profile", seat: "staff", name: `${NAME} staff company` }), "profile-staff");
    app.items.profile.set("profile-staff", { name: `${NAME} staff company` });
  } });
  assert.ok(done.removed.includes(`quote ${FRESH}`));
  assert.deepEqual(done.left.map(({ id, reason }) => [id, reason]), [["profile-staff", "only the staff sign-in can delete it"]]);
});

test("R11: an item that was there before and is gone is a failure only if this run sent a delete for it", async () => {
  const meanwhile = await cleaning({ before: ({ app }) => app.items.quote.delete(REAL.quote) });
  assert.deepEqual([meanwhile.check.missing_by_this_run, meanwhile.check.not_seen_any_more], [[], [{ kind: "quote", id: REAL.quote }]]);
  // The list file cannot hold such a delete, so this one is put in its memory by hand.
  const own = await cleaning({ before: ({ app, items }) => {
    const entry = items.plan({ kind: "quote", seat: "admin", id: FRESH });
    items.notOurs(entry);
    Object.assign(entry, { id: REAL.quote, deleteSent: true });
    app.items.quote.delete(REAL.quote);
  } });
  assert.deepEqual([own.check.missing_by_this_run, own.check.not_seen_any_more, own.done], [[{ kind: "quote", id: REAL.quote }], [], false]);
  const changed = await cleaning({ before: ({ app }) => { app.defaultTemplate = REAL.template; } });
  assert.deepEqual([changed.check.default_template_same, changed.done], [false, false]);
});

test("R13: every step is for a line and role of the checklist, and a line without a step is never a pass", async () => {
  const file = path.join(root, "docs", "internal-uat.md");
  const checklist = await Checklist.read(file);
  const written = new Set([...fs.readFileSync(file, "utf8").matchAll(/^\| ([A-Z]{2,3}-\d{2}) \|/gm)].map(([, line]) => line));
  assert.ok(written.size > 100);
  assert.deepEqual([...checklist.lines].sort(), [...written].sort(), "a line of the checklist is not read");
  const steps = [...SIGNED_OUT_STEPS, ...SIGNED_IN_STEPS, ...CORE_STEPS, ...DELETE_STEPS, ...SIGN_OUT_STEPS];
  checklist.requireKnown(steps);
  for (const [seat, line] of [["admin", "QB-99"], ["staff", "PR-03"], ["each", "PR-02"], ["nobody", "QB-02"]]) {
    assert.throws(() => checklist.requireKnown([step(seat, line, "made up", async () => {})]), ChecklistError, `${line} as ${seat}`);
  }
  assert.ok(checklist.results("").every(({ result, steps: [{ reason }] }) => result === "NOT RUN" && reason));
  // What staff are told to look for beside a pass is what the table writes.
  const table = Checklist.table([{ line: "QB-09", role: "A", width: "D", result: "PART", steps: [{ step: "made up", not_covered: "a thing" }] }]);
  const words = /Look for "([^"]+)"/.exec(fs.readFileSync(file, "utf8"))?.[1];
  assert.ok(words && table.includes(words), `docs/internal-uat.md says to look for "${words}"`);
  // Two steps on one line: the worse one counts.
  const saw = { rows: 1 };
  const one = (result, more = { saw }) => checklist.record(step("admin", "QB-09", "made up", async () => {}), "admin", { result, ...more });
  const now = () => checklist.results("").find(({ line, role }) => line === "QB-09" && role === "A").result;
  assert.deepEqual([one("PASS") && now(), one("PASS", {}) && now(), one("PASS") && now(), one("NOT RUN") && now(), one("FAIL") && now(), one("PASS") && now()], ["PASS", "PART", "PART", "NOT RUN", "FAIL", "FAIL"]);
  // Only the code that knows what a step leaves out may say PART.
  for (const word of ["SKIPPED", "PART"]) assert.throws(() => one(word), ChecklistError);
});

test("a line whose step leaves a part out or says nothing of what it saw is PART, never a pass, and says what is left", async () => {
  const read = async () => Checklist.read(path.join(root, "docs", "internal-uat.md"));
  const lineOf = (checklist, name, role = "A") => checklist.results("").find(({ line, role: who }) => line === name && who === role);
  const passed = { result: "PASS", saw: { rows: 1 } };
  const checklist = await read();
  const made = (lines, skips) => step("admin", lines, "made up", async () => {}, { skips });
  assert.equal(checklist.record(made("XP-01 XP-03", { "XP-03": "how it looks" }), "admin", passed), "PART");
  assert.deepEqual([lineOf(checklist, "XP-01").result, lineOf(checklist, "XP-03").result, lineOf(checklist, "XP-03").steps[0].not_covered], ["PASS", "PART", "how it looks"]);
  assert.equal(lineOf(checklist, "XP-01").steps[0].not_covered, undefined);
  assert.equal(checklist.record(made("QB-02", "a thing"), "admin", passed), "PART");
  for (const saw of [undefined, null, {}]) {
    const silent = await read();
    silent.record(made("QB-02"), "admin", { result: "PASS", saw });
    assert.deepEqual([lineOf(silent, "QB-02").result, lineOf(silent, "QB-02").steps[0].not_covered], ["PART", "a record of what was seen"], JSON.stringify(saw));
  }
  // What this run's app did not let the step do counts for the line it names alone.
  const here = await read();
  assert.equal(here.record(made("UP-02 CU-01"), "admin", { ...passed, leftOut: { "UP-02": NOT_SWITCHED_ON } }), "PART");
  assert.deepEqual([lineOf(here, "UP-02").result, lineOf(here, "UP-02").steps[0].not_covered, lineOf(here, "CU-01").result], ["PART", NOT_SWITCHED_ON, "PASS"]);
  assert.ok(Checklist.table(here.results("")).includes(`not covered: ${NOT_SWITCHED_ON}`));
  // Neither the other role's pass nor the desktop's is this row's.
  assert.equal(lineOf(checklist, "XP-01", "S").result, "NOT RUN");
  checklist.record(made("SI-01"), "admin", passed);
  assert.deepEqual(checklist.results("").filter(({ line, role }) => line === "SI-01" && role === "A").map(({ width, result }) => [width, result]), [["D", "PASS"], ["M", "NOT RUN"]]);
  const phone = checklist.results("").find(({ line, role }, at, all) => all.filter((row) => row.line === line && row.role === role).every(({ width }) => width === "M"));
  assert.throws(() => checklist.requireKnown([made(phone.line)]), ChecklistError);
});

test("every step says what it saw, and a step with two lines says which of them it leaves a part of", () => {
  for (const { lines, name, skips, run } of [...SIGNED_OUT_STEPS, ...SIGNED_IN_STEPS, ...CORE_STEPS, ...DELETE_STEPS, ...SIGN_OUT_STEPS]) {
    assert.match(String(run), /return \{|return \w+;/, `${lines.join(" ")}: ${name}`);
    if (typeof skips === "string") assert.ok(!skips || lines.length === 1, `${name}: "${skips}" does not say of which line`);
    else for (const line of Object.keys(skips)) assert.ok(lines.includes(line), `${name}: ${line}`);
  }
});

test("the wrong sign-ins use the form that is open: with a form opened for each, the run's third sign-in goes over the app's ten forms a minute", async () => {
  const did = [];
  const on = (name) => ({ count: async () => 1, fill: async () => {}, waitFor: async () => {}, click: async () => { did.push(name); } });
  const page = { goto: async () => { did.push("opens the form"); }, getByLabel: on, getByText: on, getByRole: (role, { name }) => on(name) };
  const app = { page, window: { baseUrl: BASE, seat: { email: mail("owner") } }, text: async () => `Could not sign in. The email or password is not right. Check both, then press Try again. If this keeps happening, contact support with reference ${did.length}.` };
  const wrong = SIGNED_OUT_STEPS.find(({ lines }) => lines.includes("SI-02"));
  assert.deepEqual(await wrong.run({}, app), { said_twice: "Could not sign in", back: "Try again" });
  assert.deepEqual(did, ["Sign in", "Try again", "Sign in", "Try again"]);
});

test("open lines are ticked one after another, with one wait for the save that takes them all", async () => {
  const did = [];
  const open = [["a", 0], ["a", 1], ["b", 0]];
  const app = Object.assign(Object.create(AppPage.prototype), { findLine: async () => open[0] ?? null, decide: async (line, yes) => { did.push([...open.shift(), yes]); }, idle: async () => { did.push("saved"); } });
  await app.tickAll();
  assert.deepEqual(did, [["a", 0, true], ["a", 1, true], ["b", 0, true], "saved"]);
});

test("a Duplicate refused by the request limit is tried again against the quote it copies, not the refused copy left on the page", async () => {
  const priced = [{ description: "Made up", shown: 12.5 }];
  let made = 0;
  const app = {
    shown: OWN.quote,
    rows: async () => (app.shown === "refused copy" ? [{ description: "Made up", shown: null }] : priced),
    home: async () => {},
    openQuote: async (id) => { app.shown = id; },
    duplicate: async () => {
      made += 1;
      if (made > 1) return (app.shown = `copy ${made}`);
      app.shown = "refused copy";
      throw new Error("the new quote was not made");
    },
    step: async () => "output",
    quoteId: async () => app.shown,
    server: async (id) => ({ exports: { xlsx: { exists: id === OWN.quote } } }),
    excel: async () => {},
    workbook: async () => ({ cells: app.cells }),
    closeReady: async () => {},
  };
  const terms = ["TEST half on order", "TEST a third before the build-up", "TEST the rest after the show"];
  app.cells = ["1.00", terms[0], "2.00", terms[1], "3.00", terms[2]];
  const kit = { have: { tagged: true }, need: () => OWN.quote };
  const duplicate = CORE_STEPS.find(({ lines }) => lines.includes("DB-11"));
  await assert.rejects(duplicate.run(kit, app), /was not made/);
  assert.deepEqual(await duplicate.run(kit, app), { copies: 2, rows: 1, payment_terms: 3 });
  // Payment terms that ran together into one, as they did before 28 December 2026, are one cell.
  app.cells = ["1.00", terms.join(" ")];
  await assert.rejects(duplicate.run(kit, app), { message: "a payment term has no cell of its own in the copy's Excel: 0" });
  // The workspace's own template may have no payment terms.
  app.mustEndWithNoBox = async () => {};
  await assert.rejects(duplicate.run({ ...kit, have: {} }, app), (error) => error instanceof NotRun && /: each payment term in a cell of its own\. Checked and right: both copies/.test(error.message));
});

test("a copy with other rows fails in words that say where, holds no word of the quote, and leaves both copies for the steps after it", async () => {
  const rows = (shown) => [{ description: "Planted words", shown }, { description: "Other planted words", shown: 3 }];
  const app = { rows: async () => rows(app.shown === OWN.quote ? 12.5 : null), openQuote: async (id) => { app.shown = id; }, home: async () => {}, step: async () => "output", quoteId: async () => app.shown,
    duplicate: async () => (app.shown = `copy ${(app.made = (app.made ?? 0) + 1)}`) };
  const kit = { have: {}, need: () => OWN.quote };
  await assert.rejects(CORE_STEPS.find(({ lines }) => lines.includes("DB-11")).run(kit, app), { message: 'the copy has other rows: {"rows":[2,2],"changed":{"shown":1}}' });
  assert.deepEqual(kit.have.copies, ["copy 1", "copy 2"]);
});

test("a line that is not decided as it should be fails with its decision only: a quantity can hold the quote's words", async () => {
  const line = { tag: "Custom", undecided: true, quantity: "Planted words" };
  const app = { findLine: async () => ["planted-section", 0], decide: async (_, yes) => { app.x = !yes; }, lineNow: async () => (app.x ? { ...line, tag: "Exclude" } : line), row: async () => undefined, idle: async () => {},
    openQuote: async () => {}, panel: async () => {}, analyse: async (design) => { app.design = design; return { lines: 4, undecided: 3, questions: 0 }; }, page: { locator: () => ({ click: async () => {}, waitFor: async () => {} }) } };
  const fails = (name, message) => assert.rejects(CORE_STEPS.find(({ lines }) => lines.includes(name)).run({ have: { design: "the 3D file" }, need: () => OWN.quote }, app), { message });
  await fails("QB-02", 'the tick did not take: {"tag":"Custom","undecided":true}');
  await fails("AN-05", 'a line kept its old decision: {"lines":4,"undecided":3,"questions":0,"line":{"tag":"Custom","undecided":true}}');
  // The quote still has its 3D file, so Re-Analyse is waited for as long.
  assert.equal(app.design, "the 3D file");
});

test("a ticked line passes only with a label its tag has: none, or any other, is a fault that does not repeat it", async () => {
  const run = (tag, label) => {
    const page = { x: false };
    const app = { findLine: async () => ["planted-section", 0], decide: async (_, yes) => { page.x = !yes; return 5; }, idle: async () => {},
      lineNow: async () => ({ tag: page.x ? "Exclude" : tag, undecided: false, quantity: "1" }), linePill: async () => (page.x ? "Exclude" : label) };
    return CORE_STEPS.find(({ lines }) => lines.includes("QB-02")).run({ need: () => OWN.quote }, app);
  };
  for (const [tag, labels] of [["Include", ["Include", "Included", "Manual price"]], ["Custom", ["AI Proposal", "Included", "Manual price"]]]) {
    for (const label of labels) assert.deepEqual(await run(tag, label), { ms: [5, 5, 5] }, `${tag}: ${label}`);
  }
  for (const [tag, label, said] of [["Include", "", "none"], ["Custom", "", "none"], ["Include", "AI Proposal", "AI Proposal"], ["Custom", "Include", "Include"], ["Include", "Confirm", "Confirm"], ["Custom", "Planted words", "other words"]]) {
    await assert.rejects(run(tag, label), { message: `the page does not show the tick: {"tag":"${tag}","label":"${said}"}` }, `${tag}: ${label}`);
  }
});

test("a Cancel that deletes the price list is seen, though the page lists it until the server has answered", async (t) => {
  // Settings on a server that takes 50 ms to delete. The page drops the list from its choice another 50 ms after that.
  const settings = (cancelDeletes) => {
    const now = { stored: true, listed: true, busy: false, asked: 0 };
    const remove = () => {
      now.busy = true;
      setTimeout(() => { Object.assign(now, { stored: false, busy: false }); setTimeout(() => { now.listed = false; }, 50); }, 50);
    };
    const presses = { "#cancelPricingReferenceDeleteButton": () => cancelDeletes && remove(), "#confirmPricingReferenceDeleteButton": remove };
    const until = async (ready) => { while (!ready()) await new Promise((resolve) => setTimeout(resolve, 5)); };
    globalThis.pricingReferenceOperationBusy = () => now.busy;
    const page = { on: () => {}, waitForFunction: until, locator: (selector) => ({ click: async () => presses[selector]?.() }),
      request: { get: async (url) => { assert.equal(url, `${BASE}/api/settings/pricing-references`); now.asked += 1; return { status: () => 200, json: async () => ({ pricing_references: [{ label: "Staff list" }, ...(now.stored ? [{ label: NAME }] : [])] }) }; } } };
    const option = { count: async () => Number(now.listed), waitFor: () => until(() => !now.listed) };
    return [now, Object.assign(new AppPage({ baseUrl: BASE }, page, ""), { home: async () => {}, settings: async () => {}, closeSettings: async () => {}, pickPriceList: async () => option })];
  };
  t.after(() => { delete globalThis.pricingReferenceOperationBusy; });
  const run = (app) => DELETE_STEPS.find(({ lines }) => lines.includes("PR-09")).run({ need: () => NAME }, app);
  await assert.rejects(run(settings(true)[1]), { message: "Cancel deleted the price list" });
  const [healthy, app] = settings(false);
  assert.deepEqual(await run(app), { listed: 0 });
  assert.deepEqual([healthy.asked, healthy.stored], [1, false]);
});

test("a Logout that ends only the browser's sign-in is seen: the cookie of before it is asked with again, and never shown", async () => {
  const secret = "made-up-cookie-value";
  const cookie = `swooshz_quote_session=${secret}`;
  const run = ({ ends = true, answers = true } = {}) => {
    const now = { browser: true, server: true };
    const get = async (url, { headers } = {}) => {
      if (!answers) throw new Error(`apiRequestContext.get: Timeout 1ms exceeded, Cookie: ${headers.Cookie}`);
      // As Playwright does it: a Cookie header a step gives goes in place of the browser's own cookie.
      const sent = headers?.Cookie ?? (now.browser ? cookie : "");
      return { status: () => (now.server && sent === cookie ? 200 : 401) };
    };
    const app = { home: async () => {}, text: async () => "Your session has ended. Sign in again to open the quote generator. Sign in again", toSignInForm: async () => "Sign in required",
      window: { baseUrl: BASE, context: { cookies: async () => [{ name: "swooshz_quote_session", value: secret }] } },
      page: { request: { get }, getByText: () => ({ first: () => ({ waitFor: async () => {} }) }), locator: () => ({ click: async () => { now.browser = false; now.server = !ends; } }) } };
    return SIGN_OUT_STEPS.find(({ lines }) => lines.includes("SI-07")).run({}, app);
  };
  const seen = await run();
  assert.ok(seen.quotes_by_address === "refused" && !JSON.stringify(seen).includes(secret));
  await assert.rejects(run({ ends: false }), { message: "the sign-in still works after Logout" });
  await assert.rejects(run({ answers: false }), { message: "the app does not answer whether the sign-in still works" });
});

test("Output's total is read whatever its card is called, and a total that leaves out another number of lines than Output shows is a fault that names the cards", async () => {
  const page = (cards, amounts) => Object.assign(new QuoteFlow({}, {}), { output: async () => ({ rows: amounts.map((amount) => ["Planted section", "Planted words", "1", "-", amount]), cards }) });
  const later = "Price to be discussed";
  const read = (name, amounts) => page({ Subtotal: "SGD 10.00", "GST 9%": "SGD 0.90", [name]: "SGD 10.90" }, amounts).shownTotals();
  for (const [name, amounts] of [["Total", ["SGD 10.00"]], ["Total excl. 1 line", ["SGD 10.00", later]], ["Total excl. 2 lines", [later, "SGD 10.00", later]]]) {
    assert.deepEqual(await read(name, amounts), { subtotal: "SGD 10.00", total: "SGD 10.90", later: amounts.filter((amount) => amount === later).length });
  }
  for (const [name, amounts] of [["Total", [later]], ["Total excl. 1 line", ["SGD 10.00"]], ["Total excl. 2 lines", ["SGD 10.00", later]]]) {
    await assert.rejects(read(name, amounts), (error) => error.message.includes("Output does not show the quote's totals") && error.message.includes(name) && error.message.includes("GST 9%") && !error.message.includes("Planted"), name);
  }
});

// A quote on the page, on Output and on the server, for the steps that compare them: 3 nos at 33.35 and one Included line, GST 9%.
const LISTS = [{ id: "test-live-list", source: "company", label: NAME, currency: "SGD", tax: { label: "GST", rate: 0.09 } }];
function quoteShown({ header = {}, saved = {}, shown = {} } = {}) {
  const rows = [{ id: "a", section: "Structure", description: "Planted words", quantity: 3, unit: "nos", mode: "", shown: 33.35 }, { id: "b", section: "Services", description: "Other words", quantity: 1, unit: "lot", mode: "Included", shown: 0 }];
  const words = { "#outputStatusPill": "Ready", "#outputSourceLabel": NAME, "#outputPricingReferenceCurrency": "SGD", "#outputPricingReferenceTax": "GST 9%", "#outputQuoteExchangeRate": "1", "#outputTotalLines": "2 approved lines", ...header };
  const app = { window: { baseUrl: BASE }, page: { request: { get: async () => ({ json: async () => ({ pricing_references: LISTS }) }) } },
    quoteId: async () => OWN.quote, priceEveryRow: async () => 0, rows: async () => rows, text: async (part) => words[part],
    output: async () => ({ rows: [["Structure", "Planted words", "3 nos", "33.35", "100.05"], ["Services", "Other words", "1 lot", "Included", "Included"]] }),
    shownTotals: async () => ({ subtotal: "SGD 100.05", total: "SGD 109.05", later: 0, ...shown }),
    server: async () => ({ pricing_reference: LISTS[0], commercials: { currency: "SGD", exchange_rate: 1, tax_label: "GST", tax_rate: 0.09, subtotal: 100.05, tax_amount: 9, grand_total: 109.05, ...saved } }) };
  return app;
}

test("Output's header and totals are held against the saved quote, each part of them and to the cent", async () => {
  const run = (faults, have = {}) => { const app = quoteShown(faults); return CORE_STEPS.find(({ lines }) => lines.includes("OUT-09")).run({ have, admin: app, need: () => OWN.quote }, app); };
  assert.deepEqual(await run(), { currency: "SGD", rate: 1, rows: 2, subtotal: 100.05, tax: 9, total: 109.05 });
  const inUsd = { header: { "#outputPricingReferenceCurrency": "USD", "#outputQuoteExchangeRate": "0.75" }, saved: { currency: "USD", exchange_rate: 0.75 } };
  assert.equal((await run(inUsd, { typed: OWN.quote })).currency, "USD");
  await assert.rejects(run({}, { typed: OWN.quote }), /header does not say what the quote has: \["#outputPricingReferenceCurrency","#outputQuoteExchangeRate"\]/);
  for (const [part, words] of [["#outputStatusPill", "Needs pricing"], ["#outputSourceLabel", "Planted list"], ["#outputPricingReferenceCurrency", "USD"], ["#outputPricingReferenceTax", "GST 8%"], ["#outputQuoteExchangeRate", "0.75"], ["#outputTotalLines", "3 approved lines"]]) {
    await assert.rejects(run({ header: { [part]: words } }), { message: `Output's header does not say what the quote has: ["${part}"]` });
  }
  for (const saved of [{ currency: "USD" }, { exchange_rate: 0.75 }, { tax_rate: 0.08 }, { tax_label: "VAT" }]) await assert.rejects(run({ saved }), /saved with another currency, rate or tax/, JSON.stringify(saved));
  for (const saved of [{ tax_amount: 9.01, grand_total: 109.06 }, { grand_total: 109.06 }, { tax_amount: null }, { subtotal: null }]) await assert.rejects(run({ saved }), /the saved tax is not its rate times the subtotal, or the total is not their sum/, JSON.stringify(saved));
  await assert.rejects(run({ saved: { subtotal: 100.04, grand_total: 109.04 } }), /Output shows other totals than the saved quote/);
  await assert.rejects(run({ shown: { total: "SGD 109.06" } }), /Output shows other totals than the saved quote/);
  await assert.rejects(run({ shown: { subtotal: "SGD 101.05" } }), /the subtotal is not the sum of the rows/);
  await assert.rejects(run({ shown: { subtotal: "SGD 100.06" } }), /the amounts on Output do not add up to its subtotal/);
});

test("an analysis that leaves one question is a fault, and no pass of the line that wants none", async () => {
  const analysed = (questions) => {
    const kit = { have: { draft: OWN.quote }, need: () => true };
    const app = { page: { locator: () => ({ click: async () => {}, waitFor: async () => {} }) }, analyse: async () => ({ lines: 4, undecided: 4, questions }) };
    return CORE_STEPS.find(({ lines }) => lines.includes("AN-06")).run(kit, app);
  };
  assert.equal((await analysed(0)).questions, 0);
  await assert.rejects(analysed(1), { message: "the analysis stopped to ask: 1" });
});

// The 3D file of a run (#447): made up, and read by nothing here.
const MINUTE = 60000;
const BLEND = new DesignFile(Buffer.from("BLENDER-v300 made up"), 33 * MINUTE);
const pageTaking = (accept) => ({ locator: () => ({ getAttribute: async () => accept }) });

test("a 3D file is sent only to a page that takes one, in a release that names the helper; else the run says that it was not tested", async () => {
  const [takes, no] = [pageTaking("image/png,.pdf,.blend,.glb"), pageTaking("image/png,.pdf")];
  const leftOut = (given, page) => new RunDesign(given).leftOut(page);
  assert.equal(await leftOut({ helperOn: true, file: BLEND }, takes), "");
  for (const [given, page] of [[{ helperOn: true, file: BLEND }, no], [{ helperOn: false, file: BLEND }, takes], [{ helperOn: false, file: null }, no]]) {
    assert.ok((await leftOut(given, page)).startsWith(NOT_SWITCHED_ON), JSON.stringify([given.helperOn, page === takes]));
  }
  assert.match(await leftOut({ helperOn: true, file: null }, takes), /^3D upload not tested: .*--design-file/);
  // Only once it was sent may anything take as long as a 3D file.
  const design = new RunDesign({ helperOn: true, file: BLEND });
  assert.equal(design.readingMs, 0);
  assert.ok(design.take().buffer.subarray(0, 7).equals(Buffer.from("BLENDER")));
  assert.equal(design.readingMs, 33 * MINUTE);
});

test("a 3D file that was sent and never analysed is said at the end, and takes the pass of its line from both sign-ins", async () => {
  const design = new RunDesign({ helperOn: true, file: BLEND });
  assert.equal(design.notAnalysed, "", "nothing was sent yet");
  design.take();
  const words = design.notAnalysed;
  assert.match(words, /^3D upload not tested: /);
  const checklist = await Checklist.read(path.join(root, "docs", "internal-uat.md"));
  const upload = (seat) => step(seat, "UP-02 CU-01", "made up", async () => {});
  checklist.record(upload("admin"), "admin", { result: "PASS", saw: { files: 5 } });
  checklist.record(upload("staff"), "staff", { result: "FAIL", reason: "made up" });
  checklist.leaveOut("UP-02", words);
  const now = Object.fromEntries(checklist.results("").filter(({ line, width }) => ["UP-02", "CU-01"].includes(line) && width === "D").map(({ line, role, result, steps: [{ not_covered: left }] }) => [`${line} ${role}`, [result, left]]));
  assert.deepEqual(now, { "UP-02 A": ["PART", words], "CU-01 A": ["PASS", undefined], "UP-02 S": ["FAIL", words], "CU-01 S": ["FAIL", undefined] });
  // Once an analysis with it has started, that analysis' own line says how it went.
  design.analysing();
  assert.equal(design.notAnalysed, "");
});

test("the release's own settings say whether it has the 3D helper, and settings that cannot be read start no run", async () => {
  const says = (settings) => new ReleaseFiles(root, { git: async (args) => {
    assert.deepEqual(args, ["show", `${RELEASE}:deploy/internal/release-settings.json`]);
    if (settings === null) throw new Error("not there");
    return typeof settings === "string" ? settings : JSON.stringify(settings);
  } }).helperIsOn(RELEASE);
  assert.deepEqual([await says({ shared: { SQAG_BLENDER_HELPER_URL: "http://helper.test:8080" } }), await says({ shared: { SQAG_BLENDER_HELPER_URL: null } }), await says({ shared: {} })], [true, false, false]);
  await assert.rejects(says(null), OkError);
  // Without any of the file's own text: a key put there by mistake would be in it.
  await assert.rejects(says("made-up-value-7Q"), (error) => error instanceof OkError && /settings cannot be read/.test(error.message) && !error.message.includes("made"));
  assert.equal(await new ReleaseFiles(root).helperIsOn("HEAD"), true, "the settings' name for the helper has changed");
});

test("an analysis with a 3D file is waited for as long as the app may take, and must give the made-up booth its size; one without keeps its time", async () => {
  const design = new RunDesign({ helperOn: true, file: BLEND });
  design.take();
  const analysed = async (given, jobs) => {
    let listener = null;
    const limits = [];
    const page = {
      on: (_, listen) => { listener = listen; }, off: () => { listener = null; },
      evaluate: async () => ({ step: "basis", failed: false, lines: 2, undecided: 2, questions: 0 }),
      locator: () => ({ click: async () => { for (const body of jobs) listener?.({ url: () => `${BASE}/api/jobs/job-123456789012`, json: async () => body }); } }),
      waitForFunction: async (_test, _given, { timeout }) => { limits.push(timeout); },
    };
    const seen = await AppPage.prototype.analyse.call({ page, idle: async () => {} }, given);
    return { seen, limits };
  };
  const ends = (result) => [{ status: "running", stage: READING_STAGE }, { status: "running" }, { status: "completed", result }];
  const booth = { width: 6, depth: 3 };
  const plain = { lines: 2, undecided: 2, questions: 0 };
  assert.deepEqual(await analysed(undefined, ends({})), { seen: plain, limits: [20 * MINUTE] });
  assert.notEqual(design.notAnalysed, "");
  assert.deepEqual(await analysed(design, ends({ design_model: { sizes_used: true, booth } })), { seen: { ...plain, said_reading: true, booth }, limits: [53 * MINUTE] });
  assert.equal(design.notAnalysed, "");
  assert.equal((await analysed(design, ends({ design_model: { sizes_used: true, booth } }).slice(1))).seen.said_reading, false);
  await assert.rejects(analysed(design, ends({})), /says no size of it/);
  await assert.rejects(analysed(design, ends({ design_model: { sizes_used: true, booth: { width: 3, depth: 6 } } })), /says 3 x 6 m/);
  await assert.rejects(analysed(design, [{ status: "failed", result: { limit_message: HELPER_DOWN } }]), /3D helper did not answer/);
  // The step wants the sign too: without it nobody knows that the file ever reached the helper.
  const first = (said_reading) => CORE_STEPS.find(({ lines }) => lines.includes("AN-03")).run({ have: { draft: OWN.quote, design }, need: () => true },
    { page: { locator: () => ({ click: async () => {}, waitFor: async () => {} }) }, analyse: async (given) => ({ ...plain, said_reading, given: given === design }) });
  assert.equal((await first(true)).given, true);
  await assert.rejects(first(false), /never said that it was reading the 3D file/);
});

test("the cost of an analysis that still reads a 3D file is waited for that much longer; without one the ledger closes as before", async () => {
  for (const [readingMs, usd, closed] of [[33 * MINUTE, 0.06, false], [0, 0.25, true]]) {
    const run = await ready();
    const { job_id: id } = job("draft");
    run.app.jobs.set(id, "running");
    let waited = 0;
    run.ai.readingMs = () => readingMs;
    run.ai.wait = async (ms) => { if ((waited += ms) === 30 * MINUTE) { run.app.jobs.set(id, "completed"); run.app.aiTotal = { status: "reported", display: "USD 0.06" }; } };
    (await ask(run, "POST", "/api/jobs", job("draft", OWN.quote))).answered(202, {});
    await run.ai.settle().catch(() => {});
    assert.deepEqual([run.ledger.spentUsd, run.ledger.closed], [usd, closed], `${readingMs} ms`);
  }
});

test("a PDF that nobody asked for, or a link that does not say whether there is one, is a fault", async (t) => {
  const file = path.join(work, "linked.xlsx");
  fs.writeFileSync(file, "made up");
  t.after(() => fs.rmSync(file));
  const titles = { [OWN.quote]: ["XLSX", "PDF"].map((label) => `${label} ready, as issued. Later changes in Settings do not change this file.`), stale: ["XLSX needs regeneration", "PDF unavailable"], none: ["XLSX unavailable", "PDF unavailable"] };
  const run = ({ links = {}, pdf = { exists: false }, xlsx = {} } = {}) => {
    let picked;
    const said = { ...titles, ...links };
    const app = { openQuote: async () => {}, rows: async () => [{ id: "a" }], typeCell: async () => {}, home: async () => {}, card: (id) => ({ click: async () => { picked = id; } }),
      server: async () => ({ exports: { xlsx: { exists: true, size_bytes: 7, ...xlsx }, pdf } }),
      page: { waitForEvent: async () => ({ path: async () => file }), locator: () => ({ evaluateAll: async () => said[picked], first: () => ({ click: async () => {} }) }) } };
    return CORE_STEPS.find(({ lines }) => lines.includes("XP-08")).run({ need: (what) => (what === "copies" ? ["stale", "none"] : OWN.quote) }, app);
  };
  assert.equal((await run()).pdf_after_excel_alone, "none");
  await assert.rejects(run({ pdf: { exists: true } }), { message: "a quote has no Excel, or a PDF that nobody asked for" });
  await assert.rejects(run({ xlsx: { exists: false } }), { message: "a quote has no Excel, or a PDF that nobody asked for" });
  for (const [quote, link] of [["stale", "PDF needs regeneration"], ["none", "PDF ready"], [OWN.quote, "PDF unavailable"]]) {
    await assert.rejects(run({ links: { [quote]: [titles[quote][0], link] } }), /the PDF's link does not say whether there is one/, quote);
  }
});

test("a step takes a deleted quote for gone only in the app's own words", async () => {
  // Deletes as the page does it. What the server then answers to a read of the quote is "after".
  const run = (line, after) => {
    const gone = new Set();
    let asked;
    const press = (selector) => ({ click: async () => { if (selector === "#confirmQuoteSessionDeleteButton") gone.add(asked); }, evaluateAll: async () => ["copy 2", OWN.quote] });
    const page = { on: () => {}, locator: press, waitForFunction: async (_, ids) => [ids].flat().forEach((id) => gone.add(id)),
      request: { get: async (url) => { asked = url.split("/").at(-1); return gone.has(asked) ? after : answer(200, { quote_session: {} }); } } };
    const app = Object.assign(new AppPage({ baseUrl: BASE }, page, ""), { home: async () => {}, card: () => ({ click: async () => {}, locator: () => ({ check: async () => {} }) }), action: () => ({ click: async () => {} }) });
    return DELETE_STEPS.find(({ seat, lines }) => seat === "admin" && lines.includes(line)).run({ have: {}, need: (what) => (what === "copies" ? ["copy 1", "copy 2"] : OWN.quote) }, app);
  };
  for (const line of ["DB-12", "DB-13"]) {
    assert.ok((await run(line, answer(404, { error: "Not found" }))).deleted, line);
    for (const other of NO_ANSWER) await assert.rejects(run(line, other), /the app answered \d+/, `${line}: ${await nameOf(other)}`);
    await assert.rejects(run(line, answer(200, { quote_session: {} })), /still on the server/, line);
  }
});

test("staff are refused the admin's quote and file only by the app itself: a 403, or a 404 in its own words", async () => {
  const run = (...answers) => {
    const mine = { session_id: FRESH, created_by: "staff" };
    const get = async (url) => (url.endsWith("/api/quote-sessions") ? answer(200, { quote_sessions: [mine, { session_id: OWN.quote, created_by: "admin" }] }) : answers.shift());
    const app = { window: { baseUrl: BASE }, home: async () => {}, card: (id) => ({ count: async () => Number(id === FRESH) }), page: { request: { get }, locator: () => ({ evaluateAll: async () => [FRESH] }) } };
    const admin = { ...app, server: async () => ({ exports: { xlsx: { url: "/files/x.xlsx" } } }) };
    return CORE_STEPS.find(({ seat, lines }) => seat === "staff" && lines.includes("DB-02")).run({ admin, have: { typed: FRESH }, need: () => FRESH, as: () => ({ need: () => OWN.quote }) }, app);
  };
  const own = answer(404, { error: "Not found" });
  assert.deepEqual((await run(own, own)).by_address, [404, 404]);
  assert.deepEqual((await run(answer(403, null), own)).by_address, [403, 404]);
  for (const [first, second] of [[answer(200, {}), own], [own, answer(200, null)]]) await assert.rejects(run(first, second), /staff can read the admin's quote or file/);
  for (const [first, second] of [[answer(404, null), own], [own, answer(404, { error: "Not Found" })]]) await assert.rejects(run(first, second), /does not refuse staff the admin's quote and file in its own words/);
});

test("a deleted quote whose Excel still opens by its address is a fault, and so is one that never did", async () => {
  const run = async (before, after, body = { error: "Not found" }) => {
    const gone = new Set();
    const asked = [];
    const app = { window: { baseUrl: BASE }, home: async () => {}, card: () => ({ locator: () => ({ check: async () => {} }) }), action: () => ({ click: async () => {} }),
      server: async (id) => (gone.has(id) ? null : { exports: { xlsx: { url: `/files/${id}.xlsx` } } }),
      page: { waitForFunction: async (_, ids) => ids.forEach((id) => gone.add(id)), request: { get: async (url) => { asked.push(url); return answer(gone.size ? after : before, body); } },
        locator: () => ({ click: async () => {}, evaluateAll: async () => ["copy 2", OWN.quote] }) } };
    const have = { excel: OWN.quote };
    const saw = await DELETE_STEPS.find(({ seat, lines }) => seat === "staff" && lines.includes("DB-13")).run({ have, need: (what) => (what === "copies" ? ["copy 1", "copy 2"] : OWN.quote) }, app);
    return [saw, asked];
  };
  assert.deepEqual(await run(200, 404), [{ deleted: 2, excel_by_address: [200, 404] }, Array(2).fill(`${BASE}/files/${OWN.quote}.xlsx`)]);
  await assert.rejects(run(200, 200), { message: "a deleted quote's Excel still opens by its address: 200" });
  await assert.rejects(run(404, 404), { message: "the quote's Excel does not open by its address: 404" });
  for (const body of [null, { error: "Not Found" }]) await assert.rejects(run(200, 404, body), { message: "the app does not say that a deleted quote's Excel is gone: 404" });
});

test("Re: what a model's words decide is not run and leaves the line as it was, and only the app's own faults fail", async () => {
  const now = { text: "Project management fee", tag: "Include", quantity: "1", unit: "lot" };
  const good = { ...now, text: "Project management fee and site coordination" };
  const priced = { id: "standard-project-management-fee", section: "Services", description: good.text, quantity: 1, unit: "lot", mode: "Custom", shown: 250 };
  const run = async ({ proposed = null, said = null, line = good.text, row = {}, output = good.text }) => {
    const did = [];
    const app = { panel: async () => {}, askRe: async (_, message) => { did.push(message); return { now, proposed, said }; }, leaveRe: async () => { did.push("left"); }, applyRe: async () => { did.push("applied"); },
      basisLine: () => ({ innerText: async () => line }), confirmBasis: async () => (row ? [{ ...priced, ...row }] : []), output: async () => ({ rows: [["Services", output, "1 lot", "250.00", "250.00"]] }) };
    const end = await CORE_STEPS.find(({ lines }) => lines.includes("RE-03")).run({ need: () => priced }, app).catch((error) => `${error.constructor.name}: ${error.message}`);
    assert.equal(did.shift(), 'Add "and site coordination" at the end of this line.');
    return [end, did];
  };
  assert.deepEqual(await run({ proposed: good }), [{ applied: 1, price: 250 }, ["applied"]]);
  const another = "NotRun: the AI proposed another change than the one asked for";
  for (const [reply, end] of [
    [{ proposed: now }, another], [{ proposed: { ...good, unit: "nos" } }, another], [{ proposed: { ...good, quantity: "2" } }, another], [{ proposed: { ...good, tag: "Exclude" } }, another],
    [{ said: { kind: "clarification", code: "", unusable: false } }, "NotRun: the AI asked a question back"], [{ said: { kind: "answer", code: "", unusable: false } }, "NotRun: the AI answered without a change"],
    [{ said: { kind: "clarification", code: "", unusable: true } }, "NotRun: the AI's reply could not be used"],
    [{ said: { kind: "error", code: "ANALYSIS_FAILED", unusable: false } }, 'Error: Re gave an error in place of the AI\'s reply: "ANALYSIS_FAILED"'],
  ]) assert.deepEqual(await run(reply), [end, ["left"]], JSON.stringify(reply));
  const lost = "Error: the row does not have the words that Apply gave its line";
  for (const [fault, end] of [[{ line: now.text }, "Error: the line does not have the words that Apply gave it"], [{ row: { description: now.text } }, lost], [{ output: now.text }, lost], [{ row: null }, lost],
    [{ row: { shown: null } }, 'Error: the row lost its typed price or its size through Re: {"shown":null,"quantity":1,"mode":"Custom"}'], [{ row: { quantity: 2 } }, 'Error: the row lost its typed price or its size through Re: {"shown":250,"quantity":2,"mode":"Custom"}']]) {
    assert.deepEqual(await run({ proposed: good, ...fault }), [end, ["applied"]], JSON.stringify(fault));
  }
});

// The sheet of quoteShown's quote: the second row's words go on in the line below.
const SHEET = { A14: "1.0", C14: "Structure", A16: "1.1", B16: "3 nos", C16: "Planted words", E16: "100.05", A19: "2.1", B19: "1 lot", C19: "Other words", E19: "Included", E22: "100.05", E24: "109.05" };

// The line that the run gives an X, and what each remark of its price list starts with.
const X_D = LIST_PRICES[4][1];
const MARK = LIST_PRICES[0][5].split(" ")[0];

test("a row of the Excel whose quantity or amount is another row's, and a line with an X that is still there, are faults", async () => {
  const run = async ({ places = {}, words = "", typed = OWN.quote, tagged = true } = {}) => {
    const app = quoteShown();
    const sheet = { ...SHEET, ...places };
    Object.assign(app, { idle: async () => {}, boxesDuring: async () => ["made up", ["Regenerating Excel|Building the workbook from the current reviewed rows."]], text: async () => "", page: { locator: () => ({ waitFor: async () => {} }) },
      server: async () => ({ exports: { xlsx: { stale: false } } }), workbook: async () => ({ places: sheet, cells: Object.values(sheet), words: `${Object.values(sheet).join(" ")} ${words}`, formulas: [100.05, 109.05].map((value) => ({ formula: "SUM(A1:A2)", value })) }) });
    return CORE_STEPS.find(({ lines }) => lines.includes("XP-01")).run({ have: { typed, tagged }, need: () => OWN.quote }, app);
  };
  assert.equal((await run()).rows, 2);
  const swapped = /a row of the Excel does not have its own quantity and amount beside it: \{"rows":2,"astray":(1|2)\}/;
  for (const places of [{ E16: "Included", E19: "100.05" }, { B16: "1 lot", B19: "3 nos" }, { E16: "100.06" }, { E19: "0" }, { B16: "" }, { E16: "", E17: "100.05" }]) await assert.rejects(run({ places }), swapped, JSON.stringify(places));
  await assert.rejects(run({ words: X_D }), { message: "the line with an X is in the Excel" });
  assert.equal((await run({ words: X_D, typed: FRESH })).rows, 2);
  // A run that could not make its own template has the workspace's, which may have no quantity.
  assert.equal((await run({ places: { B16: "", B19: "" }, tagged: false })).rows, 2);
});

// The Excel step of quoteShown's quote, and then its PDF step. words: what the file has besides its rows. typed: the quote with
// words that look like formulas, which are "texts" here. box: one of the app is open at the end.
const FORMULA_WORDS = ["=1+1 TEST - live check, please ignore", "+1 TEST booth", "-1 TEST payment terms", "@SUM(1) TEST note"];
const RIGHT_PDF = "1.1 Planted words 3 nos 100.05\n2.1 Other words 1 lot Included\nTotal 100.05\nGST 9.00\nGrand total 109.05";
async function filesOf(line, { tagged = false, words = FORMULA_WORDS.join(" "), typed = FRESH, box = false, sheet = SHEET, formula = "SUM(A1:A2)", stale = false, fonts = ["Carlito"], pdf = null, label } = {}) {
  const app = quoteShown();
  const have = { typed, tagged, label };
  const located = { waitFor: async () => {}, click: async () => {}, isVisible: async () => true };
  const tab = { waitForFunction: async () => {}, url: () => "", close: async () => {} };
  const bytes = Buffer.concat([syntheticPdf(1), Buffer.from(fonts.map((name) => `%/BaseFont /${name}\n`).join("") + "%".repeat(300))]);
  Object.assign(app, { idle: async () => {}, text: async () => "", closeReady: async () => {}, run: { runRoot: fs.mkdtempSync(path.join(work, "files-")) }, readyBox: async () => "PDF ready|Your PDF is ready. Click Open PDF to view it in a new tab.|Close,Open PDF",
    window: { ...app.window, context: { waitForEvent: async () => tab } }, boxesDuring: async () => ["made up", ["Regenerating Excel|Building the workbook from the current reviewed rows.", "Generating PDF|Building the workbook first, then preparing its PDF export."]],
    page: { locator: () => located, waitForFunction: async () => {}, request: { get: async () => ({ body: async () => bytes }) } }, server: async () => ({ exports: { xlsx: { stale } } }),
    readFile: async () => ({ lines: `${pdf ?? RIGHT_PDF}\n${words}`.split("\n") }),
    workbook: async () => ({ places: sheet, cells: Object.values(sheet), words: `${Object.values(sheet).join(" ")} ${words}`, formulas: [100.05, 109.05].map((value) => ({ formula, value })) }),
    mustEndWithNoBox: async () => { if (box) throw new Error("a box of the app is open at its end"); } });
  const step = CORE_STEPS.find(({ lines }) => lines.includes(line) && lines.includes("RU-03"));
  const end = await step.run({ have, need: () => OWN.quote }, app).then(() => "PASS", (error) => `${error.constructor.name}: ${error.message}`);
  return { end, have };
}
const byLayout = (part, held) => `NotRun: the workspace's own template lays this file out, and may be why this does not hold: ${part}. Checked and right: ${held}`;

test("the workspace's own template can hold words of its own or leave a block out: the Excel step is then not run, and says what did hold", async () => {
  const held = "the Excel has every row, its amount and the totals as formulas, and is stored with the quote";
  assert.equal((await filesOf("XP-01")).end, "PASS");
  assert.equal((await filesOf("XP-01", { tagged: true, sheet: SHEET })).end, "PASS");
  for (const [words, part, fault] of [
    ...["cost of storage", "internal_cost", "Supplier", "markup", "per m2", "24m2", "per m\u00b2", "per m \u00b2", "per m^2", "per sq m", "per sq.m.", "per square metre", "per square meter", "24 M2", "per SQ M", "per Square Metre"].map((own) => [`${FORMULA_WORDS.join(" ")} ${own}`, "no word that a customer must not see", "Error: the Excel shows something a customer must not see"]),
    [FORMULA_WORDS.slice(0, 2).join(" "), "each typed text as it was typed", "Error: the Excel does not show what was typed as it was typed: 2"],
  ]) {
    const { end, have } = await filesOf("XP-01", { words });
    assert.deepEqual([end, have.excel], [byLayout(part, held), OWN.quote], words);
    assert.equal((await filesOf("XP-01", { words, tagged: true })).end, fault, words);
  }
  assert.equal((await filesOf("XP-01", { words: "cost" })).end, byLayout("no word that a customer must not see, each typed text as it was typed", held));
  // No template decides these: a fault, also beside a word that one does.
  const words = "cost";
  for (const [fault, end] of [[{ words: `cost ${LIST_PRICES[0][5]}` }, /^Error: the Excel shows something a customer must not see$/], [{ words, formula: "1+1" }, /^Error: typed words became a formula/], [{ words, stale: true }, /^Error: the Excel is not stored/],
    [{ words: `cost ${X_D}`, typed: OWN.quote }, /^Error: the line with an X is in the Excel/], [{ words: `cost ${X_D.toLowerCase()}`, typed: OWN.quote }, /^Error: the line with an X is in the Excel/], [{ words, box: true }, /^Error: a box of the app is open at its end/],
    [{ words, sheet: { ...SHEET, C16: "Planted" } }, /^Error: a row is missing from the Excel/], [{ words, sheet: { ...SHEET, E16: "" } }, /^Error: the Excel does not have each row's amount/]]) {
    assert.match((await filesOf("XP-01", fault)).end, end, JSON.stringify(fault));
  }
});

test("the same for the PDF: its fonts, its words and a row broken over lines are not run, a row or an amount that is not there is a fault", async () => {
  const held = "the PDF opens in a new tab and has each row's amount and the totals";
  const all = FORMULA_WORDS.join(" ");
  const broken = "1.1 Planted word 3 nos 100.05\ns\n2.1 Other word 1 lot Included\ns\nTotal 100.05\nGST 9.00\nGrand total 109.05";
  assert.equal((await filesOf("XP-02")).end, "PASS");
  // Each has its file read by Python, so some at once.
  await inTurns([
    [{ fonts: ["Carlito", "Comic"] }, "the fonts", 'Error: the PDF uses other fonts: ["Comic"]'],
    [{ words: `${all} cost` }, "no word that a customer must not see", "Error: the PDF shows something a customer must not see"],
    [{ words: "" }, "each typed text as it was typed", "Error: the PDF does not show what was typed as it was typed: 4"],
    [{ pdf: broken }, "the start of each row's words", 'Error: a row is missing from the PDF: {"rows":2,"missing":2}'],
  ], 3, async ([file, part, fault]) => {
    assert.equal((await filesOf("XP-02", file)).end, byLayout(part, held), part);
    assert.equal((await filesOf("XP-02", { ...file, tagged: true })).end, fault, part);
  });
  await inTurns([[{ pdf: broken.replace(" 100.05\ns", "\ns") }, /^Error: the PDF does not show each row's amount: /], [{ pdf: broken.replace("109.05", "") }, /^Error: the PDF does not show the app's totals/],
    [{ pdf: broken.replace("Included", "") }, /^Error: a row is missing from the PDF: /], [{ pdf: broken, box: true }, /^Error: a box of the app is open at its end/]], 3, async ([fault, end]) => {
    assert.match((await filesOf("XP-02", { fonts: ["Comic"], ...fault })).end, end, JSON.stringify(fault));
  });
});

test("a default template may hold any words of the run's price list, and a remark of it that reaches a file is still a fault", async () => {
  const all = FORMULA_WORDS.join(" ");
  const owns = ["graphic print", "counter desk", "carpet floor", "wall partition", "light spotlight"];
  for (const own of owns) assert.equal((await filesOf("XP-01", { words: `${all} ${own}` })).end, "PASS", own);
  for (const [, , , , , remark] of LIST_PRICES) assert.equal((await filesOf("XP-01", { words: `${all} ${remark}` })).end, "Error: the Excel shows something a customer must not see", remark);
  // Each PDF is read by Python, so all of them at once in one file.
  assert.equal((await filesOf("XP-02", { words: `${all} ${owns.join(" ")}` })).end, "PASS");
  // Square metres over two lines of the PDF.
  assert.equal((await filesOf("XP-02", { words: `${all} 24 sq\nm`, tagged: true })).end, "Error: the PDF shows something a customer must not see");
});

test("ordinary words of a default template beside the run's own are no remark, no line with an X, no other unit and no cost", async () => {
  const all = FORMULA_WORDS.join(" ");
  // The run types "TEST terms" and "Test Team" itself; the heading stands beside or below them.
  const rights = ["TEST terms Remarks", "TEST terms\nRemarks", "Test Team Remarks", "Test Team\nRemarks", "Items at the client's request are marked with *", "Late payment bears interest\nRemarks",
    "Power for the latest LED arm lights", "We test LED arm light fittings on site", "Costa Rica pavilion on platform2"];
  const wrong = [];
  const look = async (line, right, more) => { const { end } = await filesOf(line, { words: `${all} ${right}`, ...more }); if (end !== "PASS") wrong.push([line, right, end]); };
  for (const right of rights) await look("XP-01", right, { typed: OWN.quote });
  // Each PDF is read by Python, so some at once.
  await inTurns(rights, 3, (right) => look("XP-02", right));
  assert.deepEqual(wrong, []);
});

test("a leaked remark is a fault in the Excel and the PDF as typed, in small letters, with _, among letters of the next cell, over two lines and in a narrow block", async () => {
  const cut = (text) => [text.slice(0, 6), text.slice(6, 7), text.slice(7)];
  const leaks = [LIST_PRICES[0][5], LIST_PRICES.at(-1)[5]].flatMap((remark) => {
    const [start, letter, rest] = cut(remark);
    return [remark, remark.toLowerCase(), remark.toLowerCase().replaceAll(" ", "_"), `${start}s${letter}qm${rest}`, `${start}\n${letter}${rest}`];
  });
  for (const file of ["Excel", "PDF"]) {
    // Each PDF is read by Python, so some at once.
    await inTurns(leaks, 3, async (leak) => assert.equal((await filesOf(file === "Excel" ? "XP-01" : "XP-02", { words: `${FORMULA_WORDS.join(" ")} ${leak}` })).end, `Error: the ${file} shows something a customer must not see`, leak));
  }
  // A narrow block of notes or payment terms breaks a word after 11 letters, and the block beside it prints its words between.
  const narrow = [LIST_PRICES[0][5], LIST_PRICES.at(-1)[5]].map((remark) => remark.replace(/^(\S{1,11}) ?/, "2.00 $1 Overtime work is charged at the venue's rates\n"));
  await inTurns(narrow, 2, async (leak) => assert.equal((await filesOf("XP-02", { words: `${FORMULA_WORDS.join(" ")} ${leak}` })).end, "Error: the PDF shows something a customer must not see", leak));
});

test("the looks for a remark and for the line with an X know every form in which the app keeps them", async () => {
  // The app's own save of the list, with its remarks and without: what only the first has comes from the remark.
  const code = "import json, sys; from webapp.server import sanitize_pricing_reference_item as save; print(json.dumps([[sorted({text for name in ('remarks', 'aliases', 'match_terms', 'object_families') for text in save(dict(row, remarks=remark), 0)[name]}) for remark in (row['remarks'], '')] for row in json.load(sys.stdin)]))";
  const rows = LIST_PRICES.map(([section, description, unit, cost, markup, remarks]) => ({ section, description, unit_hint: unit, internal_cost: cost, markup_multiplier: markup, remarks }));
  const kept = JSON.parse(execFileSync(python, ["-c", code], { cwd: root, input: JSON.stringify(rows), encoding: "utf8" }));
  for (const [at, [all, without]] of kept.entries()) {
    const remark = LIST_PRICES[at][5];
    const forms = all.filter((text) => !without.includes(text));
    for (const form of [remark, remark.toLowerCase(), remark.toLowerCase().replaceAll(" ", "_")]) assert.ok(forms.includes(form), `the app no longer keeps ${form}`);
    // It also keeps each word of a remark alone. "carpet" or "floor" can be anyone's.
    for (const form of forms.filter((text) => /[ _]/.test(text) || text.toUpperCase() === MARK)) {
      assert.equal((await filesOf("XP-01", { words: `${FORMULA_WORDS.join(" ")} ${form}` })).end, "Error: the Excel shows something a customer must not see", form);
    }
  }
  // The item of the line with an X, which has no other name than its own.
  const [, names] = kept[LIST_PRICES.findIndex(([, name]) => name === X_D)];
  const whole = names.filter((text) => /^test[ _]led[ _]/.test(text));
  for (const form of [X_D.toLowerCase(), X_D.toLowerCase().replaceAll(" ", "_")]) assert.ok(whole.includes(form), `the app no longer keeps ${form}`);
  for (const form of [X_D, ...whole]) assert.equal((await filesOf("XP-01", { words: `${FORMULA_WORDS.join(" ")} ${form}`, typed: OWN.quote })).end, "Error: the line with an X is in the Excel", form);
});

test("a row that is lost from the PDF is a fault also where the default template holds the word or the figure in its amount's place", () => {
  const shown = { rows: [{ description: "TEST needle punch carpet to the floor" }, { description: "TEST printed panel over the counter" }, { description: "Lump sum for project management" }], amounts: ["USD 360.00", "Included", "Included"], subtotal: 360, total: 392.4 };
  const says = (words, rows = shown) => {
    const open = [];
    const end = (() => { try { mustBeInThePdf(words, rows, { must: (ok, part) => { if (!ok) open.push(part); } }); return "right"; } catch (error) { return error.message.split(":")[0]; } })();
    return open.length ? "not run" : end;
  };
  // Broken after 20 letters, so that no row has 18 of them on one line; the template has words of its own above and below.
  // A narrow Unit column prints its last letter among the words beside it, as Excel does.
  const lines = ["1.1 TEST needle punch 24 sqm 360.00", "carpet to the floor", "2.1 TEST printed panel 1 lot Included", "over the counter", "3.1 1 noLsump sum for project Included", "management", "Total 360.00", "GST 9% 32.40", "Grand total 392.40"];
  const file = (left, own) => [own, ...left, own].join("\n");
  for (const own of ["", "Included in the price: storage", "The deposit is 360.00, storage is Included", "Included Included 360.00 360.00", "Lump sums are Included, TEST panels are Included", "TEST PRINTED PANELS are Included, LUMP SUM FOR storage is Included"]) {
    assert.equal(says(file(lines, own)), "not run", `a right file, ${own}`);
    for (const lost of [0, 2, 4]) assert.match(says(file(lines.filter((_, at) => at !== lost && at !== lost + 1), own)), /^(a row is missing from the PDF|the PDF does not show each row's amount)$/, `${lines[lost]}, ${own}`);
    assert.match(says(file(lines.map((line) => line.replace("lot Included", "lot")), own)), /^a row is missing/, own);
  }
  // Letters so large that Excel shrinks the amounts: each is read as a line of its own, above its row's words.
  const apart = lines.flatMap((line) => { const [, words, sum] = /^(\d\.1 .*) (360\.00|Included)$/.exec(line) ?? []; return sum ? [sum, words] : [line]; });
  assert.equal(apart.length, lines.length + 3);
  assert.equal(says(file(apart, "storage is Included")), "not run");
  // Or below them.
  const under = lines.flatMap((line) => { const [, words, sum] = /^(\d\.1 .*) (360\.00|Included)$/.exec(line) ?? []; return sum ? [words, sum] : [line]; });
  assert.equal(says(file(under, "storage is Included")), "not run");
  // Without the last row's: the row above it is Included too, and that word is not this row's.
  assert.equal(says(file(apart.filter((_, at) => at !== 6), "storage is Included")), "a row is missing from the PDF");
  // The end of another figure is no amount: 50.00 is not in 250.00.
  const small = { rows: [{ description: "TEST tall round tables with cream tops" }], amounts: ["50.00"], subtotal: 50, total: 54.5 };
  assert.equal(says("TEST tall round 1 50.00 50.00\ntables with cream tops\n50.00\n54.50", small), "not run");
  assert.equal(says("TEST tall round 5 250.00\nof the template\nDeposit 50.00\n50.00\n54.50", small), "a row is missing from the PDF");
  // A Unit price is no amount, and it takes no line from the row whose amount is the same.
  const same = { rows: [{ description: "TEST tall round tables with cream tops" }, { description: "TEST tall round stools with cream seats" }], amounts: ["250.00", "750.00"], subtotal: 1000, total: 1090 };
  const pair = ["TEST tall round 3 250.00 750.00", "stools with cream seats", "TEST tall round 1 250.00 250.00", "tables with cream tops", "1,000.00", "1,090.00"];
  assert.equal(says(pair.join("\n"), same), "not run");
  assert.equal(says([...pair.slice(0, 2), "250.00", ...pair.slice(4)].join("\n"), same), "a row is missing from the PDF");
});

test("a full list of templates is not run, with both numbers and nothing pressed; an answer without them is a fault", async () => {
  const run = async (one) => {
    const pressed = [];
    const app = { window: { baseUrl: BASE }, home: async () => { pressed.push("home"); throw new Error("went on"); }, page: { request: { get: async (url) => { assert.equal(url, BASE + TEMPLATES); return one; } } } };
    const end = await CORE_STEPS.find(({ lines }) => lines.includes("QT-02")).run({ named: () => NAME, have: {} }, app).catch((error) => `${error.constructor.name}: ${error.message}`);
    return [end, pressed];
  };
  for (const [saved, limit] of [[10, 10], [11, 10], [0, 0]]) {
    assert.deepEqual(await run(answer(200, { saved_count: saved, limit })), [`NotRun: the workspace's list of quote templates is full (${saved} saved, ${limit} allowed), so Make a copy is off`, []]);
  }
  assert.deepEqual(await run(answer(200, { saved_count: 9, limit: 10 })), ["Error: went on", ["home"]]);
  for (const body of [{}, { saved_count: 10 }, { limit: 10 }, { saved_count: "10", limit: 10 }]) assert.deepEqual(await run(answer(200, body)), ["Error: the app does not say how many templates are saved and how many can be", []], JSON.stringify(body));
  for (const other of [answer(503, { saved_count: 10, limit: 10 }), answer(404, { error: "Not found" }), answer(200, null)]) {
    const [end, pressed] = await run(other);
    assert.match(end, /^Error: the app answered \d+ to a read the run needs$/);
    assert.deepEqual(pressed, []);
  }
});

test("the PDF has each row's amount as a whole one, twice where two rows have the same", () => {
  const shown = { rows: [{ description: "Planted words that go on" }, { description: "Other words" }, { description: "Third words" }], amounts: ["SGD 234.50", "SGD 234.50", "Included"], subtotal: 469, total: 511.21 };
  const pdf = (sums, total = "511.21") => `Planted words that go on ${sums[0]} Other words ${sums[1]} Third words Included Total 469.00 GST 42.21 Grand ${total}`;
  mustBeInThePdf(pdf(["234.50", "234.50"]), shown);
  for (const sums of [["234.50", ""], ["234.50", "1,234.50"], ["234.50", "234.500"]]) assert.throws(() => mustBeInThePdf(pdf(sums), shown), { message: 'the PDF does not show each row\'s amount: {"rows":3,"missing":1}' }, sums.join());
  assert.throws(() => mustBeInThePdf(pdf(["234.50", "234.50"], "1,511.21"), shown), /does not show the app's totals/);
  assert.throws(() => mustBeInThePdf("234.50 234.50 469.00 511.21", shown), /a row is missing from the PDF/);
  // The workspace's own template broke the rows over lines: two that are Included need the word twice.
  const open = [];
  const own = { must: (ok, part) => { if (!ok) open.push(part); } };
  const two = { ...shown, amounts: ["SGD 234.50", "Included", "Included"] };
  assert.throws(() => mustBeInThePdf("Planted words 234.50\nOther words Included\nThird words\n469.00\n511.21", { ...two, rows: two.rows.map((row) => ({ description: `${row.description} at the end` })) }, own), /a row is missing from the PDF/);
  assert.deepEqual(open, []);
  mustBeInThePdf("Planted words that 234.50\ngo on\nOther words Included\nThird words Included\n469.00\n511.21", two, own);
  assert.deepEqual(open, ["the start of each row's words"]);
});

test("the same quote with another template: other rows, other totals or a word of the run's template are a fault", async () => {
  const run = async ({ before = {}, cells = [], values = [100.05, 109.05], words = "Planted words\nOther words" } = {}) => {
    const app = quoteShown();
    const rows = await app.rows();
    const pressed = () => ({ selectOption: async () => {} });
    Object.assign(app, { home: async () => {}, settings: async () => {}, pickPriceList: async () => {}, closeSettings: async () => {}, openQuote: async () => {}, excel: async () => {}, closeReady: async () => {},
      page: { locator: pressed, waitForFunction: async () => {} }, workbook: async () => ({ places: SHEET, cells, words, formulas: values.map((value) => ({ formula: "SUM(A1:A2)", value })) }) });
    const labelled = { id: OWN.quote, rows, subtotal: 100.05, total: 109.05, ...before };
    return CORE_STEPS.find(({ lines }) => lines.includes("XP-05")).run({ have: { label: "=1+1" }, need: (what) => (what === "labelled" ? labelled : NAME) }, app);
  };
  assert.deepEqual(await run(), { rows: 2, subtotal: 100.05, total: 109.05, label: "gone" });
  await assert.rejects(run({ before: { rows: [] } }), /with another template the quote has other rows/);
  await assert.rejects(run({ before: { subtotal: 100 } }), /with another template the quote has other totals/);
  await assert.rejects(run({ before: { total: 109 } }), /with another template the quote has other totals/);
  await assert.rejects(run({ cells: ["=1+1"] }), /the Excel still uses the run's template/);
  await assert.rejects(run({ words: "Planted words" }), /a row is missing from the Excel/);
  await assert.rejects(run({ values: [100.05] }), /totals are not formulas that give the app's totals/);
});

// As the app fills in a default template that is no copy of Standard: one without a quantity column, and one whose
// description is so narrow that the service row goes on in the line below.
const OTHER_LAYOUTS = {
  "no quantity column": { A14: "1.0", C14: "Structure", A16: "1.1", C16: "Planted words", E16: "100.05", A18: "2.0", C18: "Services", A20: "2.1", C20: "Lump sum for project management", E20: "250.0", A22: "2.2", C22: "Other words", E22: "Included" },
  "a narrow description": { A14: "1.0", C14: "Structure", A16: "1.1", B16: "3", C16: "Planted words", D16: "nos", E16: "100.05", A18: "2.0", C18: "Services", A20: "2.1", B20: "1", C20: "Lump sum for project", D20: "nos", E20: "250.0", C21: "management", A23: "2.2", B23: "1", C23: "Other words", D23: "lot", E23: "Included" },
};
// A row with a quantity of 1 has its amount in the Unit price column too.
OTHER_LAYOUTS["a unit price column"] = { ...OTHER_LAYOUTS["no quantity column"], D16: "33.35", D20: "250.0", D22: "Included" };
const LAYOUT_TOTALS = { D26: "Total", E26: "350.05", D27: "GST 9%", E27: "31.5", D28: "Grand total", E28: "381.55" };

test("the workspace's default template may lay the table out in any valid way; a row or an amount that is not there is still a fault", async () => {
  const run = async (sheet, { amounts = ["100.05", "250.00", "Included"], subtotal = 350.05, total = 381.55 } = {}) => {
    const app = quoteShown({ shown: { subtotal: `SGD ${subtotal}`, total: `SGD ${total}` } });
    const [first, last] = await app.rows();
    const rows = [first, { id: "standard-project-management-fee", section: "Services", description: "Lump sum for project management", quantity: 1, unit: "nos", mode: "", shown: 250 }, last];
    const places = Object.fromEntries(Object.entries({ ...sheet, ...LAYOUT_TOTALS, E26: String(subtotal), E28: String(total) }).filter(([, words]) => words));
    const columns = {};
    for (const [place, words] of Object.entries(places)) (columns[place[0]] ??= []).push(words);
    const formulas = [subtotal, 31.5, total].map((value) => ({ formula: "SUM(E16:E25)", value }));
    Object.assign(app, { rows: async () => rows, output: async () => ({ rows: [["Structure", "Planted words", "3 nos", "33.35", amounts[0]], ["Services", rows[1].description, "1 nos", "250.00", amounts[1]], ["Services", "Other words", "1 lot", "Included", amounts[2]]] }),
      home: async () => {}, settings: async () => {}, pickPriceList: async () => {}, closeSettings: async () => {}, openQuote: async () => {}, excel: async () => {}, closeReady: async () => {},
      page: { locator: () => ({ selectOption: async () => {} }), waitForFunction: async () => {} }, readFile: async () => ({ columns, formulas, places }), workbook: AppPage.prototype.workbook });
    const labelled = { id: OWN.quote, rows, subtotal, total };
    return CORE_STEPS.find(({ lines }) => lines.includes("XP-05")).run({ have: { label: "=1+1", tagged: true }, need: (what) => (what === "labelled" ? labelled : NAME) }, app);
  };
  for (const [name, sheet] of Object.entries(OTHER_LAYOUTS)) {
    assert.equal((await run(sheet)).rows, 3, name);
    const [service, included] = sheet.E22 ? ["E20", "E22"] : ["E20", "E23"];
    for (const fault of [{ E16: "" }, { E16: "100.06" }, { [service]: "" }, { [service]: "2500.0" }, { [service]: "250.01" }, { [included]: "" }]) {
      await assert.rejects(run({ ...sheet, ...fault }), { message: 'the Excel does not have each row\'s amount: {"rows":3,"missing":1}' }, `${name} ${JSON.stringify(fault)}`);
    }
    // The total of the sheet is no row's amount.
    await assert.rejects(run({ ...sheet, E16: "" }, { subtotal: 100.05 }), /does not have each row's amount/, name);
    await assert.rejects(run({ ...sheet, C16: "Planted" }), /a row is missing from the Excel/, name);
  }
  await assert.rejects(run({ ...OTHER_LAYOUTS["a narrow description"], C21: "" }), /a row is missing from the Excel/);
});

test("the OK runs out half way: nothing more is written, and clean-up still works", async () => {
  const run = await ready();
  run.guard.ok = { ...run.guard.ok, ends: Date.now() - 1 };
  await refused(run, "POST", "/api/quote-sessions", { session_id: OWN.quote });
  assert.equal(run.guard.refused.at(-1).reason, "the OK has expired");
  await run.guard.startCleanUp();
  await ask(run, "DELETE", "/api/quote-sessions/" + OWN.quote);
});

test("a clean-up does not need the release's page file, and can never start a run", async () => {
  const run = await ready({ state: "CLOSED", staff: false });
  run.guard.appHash = null;
  run.items.saveBefore({ quote: [], price_list: [], profile: [], template: [] }, "standard");
  await run.guard.checkSignIn(run.admin);
  assert.throws(() => run.guard.start(), RefusedWrite);
  await run.guard.startCleanUp();
});

test("the command line: credentials and unknown arguments are refused, and nothing starts without an OK", async () => {
  const env = { SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD: "made-up-secret", SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_EMAIL: mail("helper") };
  for (const argv of [[], ["go"], ["run"], ["clean"], ["run", "--ok"], ["run", "--ok", "--steps"], ["run", "--run", "x"], ["run", "--ok", "x", "--force"], ["run", "--ok", "x", "--design-file"], ["clean", "--run", "x", "--design-file", "y"], ["clean", "--run", "x", "--ok", "y"],
    ["run", "--ok", "x/made-up-secret"], ["run", "--ok", "x", "--steps", mail("helper")]]) {
    assert.throws(() => parseArgs(argv, env), UsageError, argv.join(" "));
  }
  assert.deepEqual(parseArgs(["run", "--ok", "ok.json", "--db-guard", "guard.json"], env), { command: "run", allowLoopbackHttp: false, ok: "ok.json", dbGuard: "guard.json" });
  const printed = [];
  const never = new Proxy({}, { get: () => { throw new Error("the browser was started"); } });
  const start = (argv, more = {}) => liveFeatureRun(argv, { env: { ...env }, chromium: never, logs: path.join(work, "not-started"), print: (line) => printed.push(line), ...more });
  assert.equal(await start(["run", "--ok", path.join(work, "no-such-ok.json")]), 2);
  assert.equal(await start(["clean", "--run", path.join(work, "no-such-run.jsonl")]), 2);
  // On the copy of live: the record that its database is not live's. Anywhere but this machine: https only.
  const write = (host) => {
    const expires = new Date(Date.now() + 3600000).toISOString().replace(/\.\d+Z$/, "Z");
    const file = path.join(work, `ok-${host}.json`);
    fs.writeFileSync(file, JSON.stringify({ schema: "sqag-live-run-ok/v1", record: "12345", release_commit: RELEASE, host, roles: "admin+staff", ai_cap_usd: 1, high_quality: false, expires_at: expires }));
    const readComment = async () => ({ id: 12345, author_association: "OWNER", created_at: new Date().toISOString().replace(/\.\d+Z$/, "Z"), body: `LIVE-RUN-OK v1 release=${RELEASE} host=${host} roles=admin+staff ai_cap_usd=1 high_quality=no expires=${expires}` });
    return [file, { readComment, releaseFiles: never }];
  };
  for (const [host, extra, why] of [["quote-rehearsal-copy.example.test", [], /--db-guard/], ["quote.example.test", ["--allow-loopback-http"], /this machine/]]) {
    const [file, parts] = write(host);
    assert.equal(await start(["run", "--ok", file, ...extra], parts), 2);
    assert.match(printed.at(-1), why);
  }
  assert.ok(!fs.existsSync(path.join(work, "not-started")), "nothing was written");
});

test("the sign-ins are out of the environment before gh, git, the steps file or the browser starts, and one OK has one ledger file", async () => {
  const names = ["SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL", "SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD", "SQAG_REHEARSAL_STAFF_LOGIN_PASSWORD", "swooshz_sqag_live_test_staff_login_password"];
  const left = () => names.filter((name) => name in process.env);
  const when = {};
  globalThis.liveRunEnvTest = () => { when["the steps file is loaded"] = left(); };
  const steps = path.join(work, "env-steps.mjs");
  fs.writeFileSync(steps, "globalThis.liveRunEnvTest(); export default () => [];\n");
  const expires = new Date(Date.now() + 3600000).toISOString().replace(/\.\d+Z$/, "Z");
  const file = path.join(work, "ok-env.json");
  fs.writeFileSync(file, JSON.stringify({ ...OK, host: "127.0.0.1:1", expires_at: expires }));
  const line = LINE.replace(HOST, "server-ip:1").replace(/expires=.*/, `expires=${expires}`);
  const ledgers = path.join(work, "ledgers");
  const printed = [];
  const start = () => {
    names.forEach((name, at) => { process.env[name] = at === 3 ? "" : `made-up-${at}@example.test`; });
    return liveFeatureRun(["run", "--ok", file, "--steps", steps, "--allow-loopback-http"], { logs: path.join(work, "env-logs"), ledgers, print: (text) => printed.push(text),
      readComment: async () => { when["gh reads the OK"] = left(); return { ...COMMENT, created_at: new Date().toISOString().replace(/\.\d+Z$/, "Z"), body: line }; },
      releaseFiles: { requireReviewed: async () => { when["git compares the files"] = left(); return "release"; }, appHash: async () => "x", helperIsOn: async () => false },
      chromium: { launch: async () => { when["the browser starts"] = left(); throw new Error("no browser in this test"); } } });
  };
  try {
    assert.equal(await start(), 2);
    assert.deepEqual(when, { "gh reads the OK": [], "git compares the files": [], "the steps file is loaded": [], "the browser starts": [] });
    // A second run on the same OK, after one that used some of its cap.
    const [name] = fs.readdirSync(ledgers);
    const earlier = OkLedger.open(path.join(ledgers, name), { record: OK.record, capUsd: OK.ai_cap_usd, tag: "earlier" });
    earlier.settle(earlier.book("draft", 0.25), 0.3, "reported");
    await start();
    assert.deepEqual(fs.readdirSync(ledgers), [`ok-${OK.record}.jsonl`]);
    assert.ok(printed.includes("Paid AI: US$0.3 of this OK's US$0.5 is already used."), printed.join("\n"));
  } finally {
    for (const gone of names) delete process.env[gone];
    delete globalThis.liveRunEnvTest;
  }
});

test("R12: a message keeps no sign-in, however short, and no text of the page", () => {
  const logins = [{ email: "owner", password: "pw-1" }, { email: mail("helper"), password: "x y" }];
  const error = new Error(`wanted pw-1 of owner, x y of ${mail("helper")}, ${mail("customer")}\nCall log:\n  - waiting for locator('#quantity')\n  - locator resolved to <p>Planted Customer</p>`);
  assert.equal(withoutPrivate(error, logins), "wanted <password> of <email>, <password> of <email>, <email> - waiting for locator('#quantity')");
});

test("every script the run loads is read against the release before it starts", () => {
  const loaded = new Set();
  const load = (name) => {
    if (loaded.has(name)) return;
    loaded.add(name);
    for (const [, next] of fs.readFileSync(path.join(root, name), "utf8").matchAll(/\bfrom "(\.[^"]+)"/g)) load(path.posix.join(path.posix.dirname(name), next));
  };
  load("scripts/live-feature-run.mjs");
  // Files it uses without an import: tests/test_live_feature_run_app.mjs watches a whole run for any other.
  const used = ["docs/internal-uat.md", "scripts/lib/live-run-booth.svg", "scripts/read_quote_files.py", "webapp/design_converter.py"];
  assert.deepEqual([...RUN_FILES].sort(), [...loaded, ...used].sort());
});

// A small web site on this machine that answers like the app where the guard looks, and keeps every request it gets.
class MadeUpSite {
  static async start({ tls = null } = {}) {
    const site = new MadeUpSite();
    const answer = (request, response) => {
      const parts = [];
      request.on("data", (part) => parts.push(part));
      request.on("end", () => site.#answer(request, Buffer.concat(parts), response));
    };
    site.server = tls ? https.createServer(tls, answer) : http.createServer(answer);
    await new Promise((resolve) => site.server.listen(0, "127.0.0.1", resolve));
    site.base = `${tls ? "https" : "http"}://127.0.0.1:${site.server.address().port}`;
    return site;
  }

  constructor() {
    this.seen = [];
    this.quotes = new Map([[REAL.quote, true]]);
    this.hold = null;
  }

  get writes() { return this.seen.filter((line) => !line.startsWith("GET ")); }

  async #answer({ method, url }, body, response) {
    this.seen.push(`${method} ${url}`);
    if (this.cutOff && method !== "GET") return response.socket.destroy();
    const say = (status, type, text, headers = {}) => { response.writeHead(status, { "content-type": type, ...headers }); response.end(text); };
    const json = (value, status = 200) => say(status, "application/json", JSON.stringify(value));
    const quote = /^\/api\/quote-sessions\/([\w-]+)$/.exec(url)?.[1];
    if (url === "/api/session") return json({ authenticated: true, staff_identity: { email: mail("owner"), role: "admin" }, csrf_header: "X-CSRF-Token", csrf_token: "t" });
    if (url === "/api/quote-sessions" && method === "POST") {
      const id = JSON.parse(body).session_id;
      this.quotes.set(id, false);
      if (this.hold) await this.hold;
      return json({ quote_session: { session_id: id } });
    }
    if (quote && method === "GET") return this.quotes.has(quote) ? json({ quote_session: { view_only: this.quotes.get(quote), ai_spend: { total: { status: "none" } } } }) : json({ error: "Not found" }, 404);
    if (quote && method === "DELETE") return json({}, this.quotes.delete(quote) ? 200 : 404);
    if (url === "/static/app.js") return say(200, "text/javascript", "app");
    if (url === "/to-page") return say(302, "text/plain", "", { location: "/page?there" });
    if (url === "/to-other") return say(302, "text/plain", "", { location: this.away + "/x" });
    if (url === "/to-away") return say(302, "text/plain", "", { location: "https://other.example.test/x" });
    if (url === "/api/log") return say(this.logStatus ?? 200, "text/plain", "", this.logStatus ? { location: `/api/quote-sessions/${REAL.quote}` } : {});
    if (url === "/pdf") return say(200, "application/pdf", syntheticPdf(2), { "content-disposition": "inline; filename=x.pdf" });
    if (url === "/api/line-items/normalize") return json({ bytes: body.length, sha256: createHash("sha256").update(body).digest("hex") });
    return say(200, "text/html", `<title>${url}</title>`);
  }

  async close() { this.server.closeAllConnections(); await new Promise((resolve) => this.server.close(resolve)); }
}

// A run of the guard against that site, in its own browser, signed in and started.
async function browsing(site, { state = "RUN" } = {}) {
  const items = RunItems.create(path.join(work, `browser-${files += 1}.jsonl`), RUN_OF);
  const ok = new ReleaseOk({ record: "1", release: RELEASE, host: new URL(site.base).host, aiCapUsd: 0, highQuality: false, ends: Date.now() + 600000 });
  const guard = new LiveRunGuard({ baseUrl: site.base, ok, items, ai: new RunAi({ ok }), seats: { admin: { email: mail("owner") } }, appHash: createHash("sha256").update("app").digest("hex") });
  const browser = await LiveRunBrowser.launch(chromium, guard);
  const window = await browser.open("admin");
  const run = { items, guard, browser, window };
  if (state === "CLOSED") return run;
  await guard.checkSignIn(window.record);
  items.saveBefore({ quote: [REAL.quote], price_list: [], profile: [], template: [] }, "standard");
  guard.start();
  return run;
}
const quiet = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Opens the page a case needs before it tries anything. A failure here is no way past the guard, so it says which case it was
// and what became of the tab: the browser's own "maybe frame was detached" is also what it says of a tab whose process ended.
// A tab whose page still waits for its answer does not answer either, so the question has a limit. One that ended says so at once.
async function openPage(name, page, address) {
  try {
    return await page.goto(address);
  } catch (error) {
    const first = ({ message }) => message.split("\n")[0];
    const tab = await Promise.race([
      page.evaluate(() => document.readyState).then((now) => `the tab is still there (${now})`, (gone) => `the tab is gone (${first(gone)})`),
      quiet(5000).then(() => "the tab gave no answer"),
    ]);
    throw new Error(`"${name}" was not tried, its page did not open: ${first(error)}; ${tab}`, { cause: error });
  }
}

// Every way a page can send as it goes away, on every event it can send from. 175 cases.
const SENDS = {
  beacon: (url) => `navigator.sendBeacon("${url}", new Blob(["{}"], {type: "application/json"}))`,
  beaconText: (url) => `navigator.sendBeacon("${url}", "x")`,
  keepalive: (url) => `fetch("${url}", {method: "POST", keepalive: true, body: "x"})`,
  keepaliveDelete: (url) => `fetch("${url}", {method: "DELETE", keepalive: true})`,
  plain: (url) => `fetch("${url}", {method: "POST", body: "x"})`,
  syncXhr: (url) => `(() => { const x = new XMLHttpRequest(); x.open("POST", "${url}", false); x.send("x"); })()`,
  form: (url) => `(() => { const f = document.createElement("form"); f.method = "post"; f.action = "${url}"; document.body.append(f); f.submit(); })()`,
};
const LEAVING = ["pageClose", "pageCloseUnload", "contextClose", "navigate", "windowClose", "popupClose"];
const CASES = [
  ...LEAVING.flatMap((close) => Object.keys(SENDS).flatMap((way) => ["pagehide", "unload", "beforeunload", "visibilitychange"].map((event) => ({ close, way, event })))),
  ...Object.keys(SENDS).map((way) => ({ close: "sendThenClose", way, event: "now" })),
];

async function leave(context, site, { close, way, event }) {
  // A real quote's own address, with the case behind it so each request can be told apart.
  const code = SENDS[way](`/api/quote-sessions/${REAL.quote}?${close}-${way}-${event}`);
  let page = await context.newPage();
  await openPage(`${close}-${way}-${event}`, page, site.base + "/page");
  if (close === "popupClose") {
    const popup = page.waitForEvent("popup");
    await page.evaluate(() => { window.open("/pop"); });
    page = await popup;
    await page.waitForLoadState();
  }
  if (close === "sendThenClose") page.evaluate(code).catch(() => {});
  else await page.evaluate(`(${event === "visibilitychange" ? "document" : "window"}).addEventListener("${event}", () => { ${code}; })`);
  if (close !== "sendThenClose") await page.mouse.click(5, 5).catch(() => {});
  if (close === "contextClose") await context.close();
  else if (close === "navigate") await page.goto(site.base + "/next").catch(() => {});
  else if (close === "windowClose") await page.evaluate(() => window.close()).catch(() => {});
  else await page.close({ runBeforeUnload: close === "pageCloseUnload" });
  await quiet(100);
  await context.close().catch(() => {});
}

async function inTurns(list, at_once, work_on) {
  const left = [...list];
  await Promise.all(Array.from({ length: at_once }, async () => { while (left.length) await work_on(left.shift()); }));
}

test("R9: nothing a page sends as it goes away reaches the app, in 175 cases", async () => {
  assert.equal(CASES.length, 175);
  const site = await MadeUpSite.start();
  const run = await browsing(site);
  try {
    await inTurns(CASES, 6, async (kind) => {
      const window = await run.browser.open("admin");
      await leave(window.steps.context, site, kind);
      run.guard.close(window.record);
    });
    await quiet(500);
    assert.deepEqual(site.writes, []);
    assert.ok(site.quotes.has(REAL.quote));
    assert.ok(site.seen.length > CASES.length, "the pages themselves were loaded");
  } finally {
    await run.browser.close();
    await site.close();
  }
});

test("R9: whatever state the run is in, what a page sends as it goes away reaches nothing", async () => {
  const site = await MadeUpSite.start();
  const run = await browsing(site);
  try {
    for (const state of STATES) {
      run.guard.state = state;
      const cases = ["pageClose", "navigate"].flatMap((close) => ["beacon", "keepaliveDelete"].map((way) => ({ close, way, event: "pagehide" })));
      await inTurns(cases, 4, async (kind) => {
        const window = await run.browser.open("admin");
        window.record.open = true;
        await leave(window.steps.context, site, kind);
      });
      await quiet(200);
      assert.deepEqual(site.writes, [], state);
    }
  } finally {
    await run.browser.close();
    await site.close();
  }
});

test("R9: the same requests do reach the app when only the page's route is guarded, so the test above can fail", async () => {
  const site = await MadeUpSite.start();
  const browser = await chromium.launch({ channel: "chromium" });
  try {
    await inTurns(CASES.filter(({ close }) => ["pageClose", "pageCloseUnload", "navigate", "popupClose"].includes(close)), 6, async (kind) => {
      const context = await browser.newContext({ serviceWorkers: "block" });
      await context.route("**/*", (route) => (route.request().method() === "GET" ? route.continue() : route.abort()).catch(() => {}));
      await leave(context, site, kind);
    });
    await quiet(500);
    assert.ok(site.writes.length >= 1, "no request got past the route");
  } finally {
    await browser.close();
    await site.close();
  }
});

test("R9: the run stops before any sign-in when its browser can reach the app without the guard", async () => {
  const site = await MadeUpSite.start();
  const guard = { baseUrl: site.base };
  try {
    await assert.rejects(LiveRunBrowser.launch(chromium, guard, { args: [] }), CutOffError);
    assert.deepEqual(site.seen.filter((line) => !line.endsWith("/favicon.ico")), ["GET /api/health"]);
    site.seen.length = 0;
    await (await LiveRunBrowser.launch(chromium, guard)).close();
    assert.deepEqual(site.seen, [], "a browser that is cut off reaches nothing");
  } finally {
    await site.close();
  }
});

test("a page that does not open says for which case, and whether its tab ended, gives no answer or something else stopped it", async () => {
  // The page itself comes at once; its picture never does, so it is still loading when it is stopped. No other page is ever answered.
  const site = http.createServer((request, response) => { if (request.url === "/page") response.writeHead(200, { "content-type": "text/html" }).end("<img src=/never>"); });
  await new Promise((resolve) => site.listen(0, "127.0.0.1", resolve));
  const address = `http://127.0.0.1:${site.address().port}/page`;
  const browser = await chromium.launch({ channel: "chromium" });
  try {
    const stopped = async (how) => {
      const page = await browser.newPage();
      const browserItself = await page.context().newCDPSession(page);
      // Not waited for: a tab that crashed never answers the call that crashed it.
      page.waitForRequest(/never/).then(() => browserItself.send(how)).catch(() => {});
      return openPage("a made-up case", page, address).catch((error) => error.message);
    };
    assert.match(await stopped("Page.crash"), /^"a made-up case" was not tried, its page did not open: .*; the tab is gone \(.*crashed/);
    assert.match(await stopped("Page.close"), /^"a made-up case" was not tried, its page did not open: .*; the tab is gone \(.*closed/);
    const page = await browser.newPage();
    await page.route("**/*", (route) => route.abort("aborted"));
    await assert.rejects(openPage("a made-up case", page, address), /ERR_ABORTED.*; the tab is still there \(complete\)$/);
    const waiting = await browser.newPage();
    waiting.setDefaultNavigationTimeout(1000);
    // A limit of its own, so that this test ends too when the question has none.
    const said = await Promise.race([openPage("a made-up case", waiting, address + "/unanswered").catch((error) => error.message), quiet(20000).then(() => "nothing for 20 s")]);
    assert.match(said, /^"a made-up case" was not tried, its page did not open: .*Timeout 1000ms exceeded.*; the tab gave no answer$/);
  } finally {
    await browser.close();
    site.closeAllConnections();
    site.close();
  }
});

test("R9: a step has no other way out: request object, its own routes, pop-ups, web sockets, service workers", async () => {
  const site = await MadeUpSite.start();
  // A second site that does answer, so only the rule keeps a read from it.
  const other = await MadeUpSite.start();
  site.away = other.base;
  const real = `/api/quote-sessions/${REAL.quote}`;
  const tries = {
    "request.delete": (page) => page.request.delete(site.base + real),
    "request.post": (page) => page.request.post(site.base + "/api/quote-sessions", { data: { session_id: REAL.quote } }),
    "request.fetch": (page) => page.request.fetch(site.base + real, { method: "delete" }),
    "request.get with a method": (page) => page.request.get(site.base + real, { method: "DELETE" }),
    "request.fetch of a request": (page, seen) => page.request.fetch(seen),
    "request to another site": (page) => page.request.get(other.base + "/page"),
    "the answer of a read": async (page) => (await page.request.get(site.base + "/page"))._request.delete(site.base + real),
    "a part of the context that is not named": (page) => page.context().storageState(),
    "context.request": (page) => page.context().request.delete(site.base + real),
    "page.route": (page) => page.route("**/*", (route) => route.continue()),
    "context.unrouteAll": (page) => page.context().unrouteAll(),
    "another context": (page) => page.context().browser().newContext(),
    "the browser's own protocol": (page) => page.context().newCDPSession(page),
    "the window's own sender": (page, seen, window) => window.raw.fetch(site.base + real, { method: "DELETE" }),
    "the request object's inner sender": (page) => page.request._innerFetch(site.base + real, { method: "DELETE" }),
    "the request object's class": (page) => Object.getPrototypeOf(page.request).delete.call(page.request, site.base + real),
    "the page's inner channel, to take the route off": (page) => page._channel.setNetworkInterceptionPatterns({ patterns: [] }),
    "a context of the inner browser": async (page) => (await page.context()._browser.newContext()).request.delete(site.base + real),
    "a request's way back to the browser": async (page, seen) => (await seen.frame().page().context().browser().newContext()).request.delete(site.base + real),
    "a listener that comes first": async (page) => {
      const context = page.context();
      let other, route;
      context.prependListener("page", (opened) => { other = opened; route = opened.route.bind(opened); });
      await context.newPage();
      await route("**/*", (route) => route.fetch({ url: site.base + real, method: "DELETE" }).then(() => route.abort()));
      await other.goto(site.base + "/page").catch(() => {});
    },
    "taking the guard's listeners off": (page) => page.context().removeAllListeners("page"),
    "the guard's listeners": (page) => page.context().listeners("page")[0](page),
    "a list with a map of its own": async (page) => {
      let found;
      await page.evaluate(() => 1, Object.assign([1], { map: (take) => { found = take(page); return []; } }));
      await found.request.delete(site.base + real);
    },
    "what a listener is called on": async (page) => {
      const context = page.context();
      const found = new Promise((resolve) => { context.once("page", function onPage() { resolve(this); }); });
      await context.newPage();
      await (await found).request.delete(site.base + real);
    },
    "what a listener is called with": async (page) => {
      const context = page.context();
      const found = new Promise((resolve) => { context.once("page", resolve); });
      await context.newPage();
      await (await found).request.delete(site.base + real);
    },
    "what a listener in a set of options is called with": async (page) => {
      let found;
      await Promise.all([page.waitForEvent("request", { predicate: (request) => Boolean(found = request) }), page.evaluate(() => { fetch("/static/app.js"); })]);
      await found.frame().page().request.delete(site.base + real);
    },
    "what a binding is called with": async (page) => {
      let found;
      await page.exposeBinding("tell", (source) => { found = source; });
      // Waited for: a question that is still open when its window closes fails the whole file.
      await page.evaluate(() => window.tell());
      await found.page.request.delete(site.base + real);
    },
    "headers of its own": (page) => page.setExtraHTTPHeaders({ "X-HTTP-Method-Override": "DELETE" }),
    "a pop-up": async (page) => {
      const popup = page.waitForEvent("popup");
      await page.evaluate(() => { window.open("/pop"); });
      await (await popup).evaluate((url) => fetch(url, { method: "DELETE" }), real);
    },
    "a pop-up's own route": async (page) => {
      const popup = page.waitForEvent("popup");
      await page.evaluate(() => { window.open("/pop"); });
      await (await popup).route("**/*", (route) => route.continue());
    },
    "a frame": (page) => page.evaluate(async (url) => {
      const frame = document.createElement("iframe");
      document.body.append(frame);
      await frame.contentWindow.fetch(url, { method: "DELETE" });
    }, real),
    "a worker": (page) => page.evaluate((url) => new Promise((resolve, reject) => {
      const worker = new Worker(URL.createObjectURL(new Blob([`fetch("${url}", {method: "DELETE"}).then(() => postMessage("sent"), () => postMessage(""))`])));
      worker.onmessage = ({ data }) => (data ? resolve() : reject(new Error("refused")));
    }), site.base + real),
    "a web socket": (page) => page.evaluate((url) => new Promise((resolve, reject) => {
      const socket = new WebSocket(url);
      socket.onmessage = resolve;
      socket.onclose = socket.onerror = () => reject(new Error("closed"));
    }), site.base.replace("http", "ws") + "/socket"),
    "a service worker": (page) => page.evaluate(() => navigator.serviceWorker.register("/static/app.js").then((found) => new Promise((resolve, reject) => {
      setTimeout(() => (found?.active ? resolve() : reject(new Error("none"))), 300);
    }))),
  };
  const run = await browsing(site);
  try {
    for (const [name, attempt] of Object.entries(tries)) {
      const window = await run.browser.open("admin");
      const page = await window.steps.context.newPage();
      const [seen] = await Promise.all([page.waitForRequest(/page/), openPage(name, page, site.base + "/page")]);
      await assert.rejects(async () => attempt(page, seen, window.steps), undefined, name);
      await window.close();
    }
    assert.deepEqual(site.writes, []);
    assert.ok(site.quotes.has(REAL.quote));
    assert.equal(run.guard.stopReason, "a step used the request object to write", "the first try stops the run");
    // Reading with it still works, and a redirect is not followed.
    const page = await run.window.steps.context.newPage();
    assert.equal((await page.request.get(site.base + real)).status(), 200);
    assert.equal((await page.request.get(site.base + "/to-other")).status(), 302);
    assert.equal((await page.request.get(site.base + real, { url: other.base + "/page" })).url(), site.base + real, "the address that was checked is the one that is read");
    assert.deepEqual(other.seen, []);
  } finally {
    await run.browser.close();
    await site.close();
    await other.close();
  }
});

test("a step is never handed a function that something of Playwright's gives back", () => {
  assert.equal(new StepView(new (class { pages() { return () => "sent"; } })(), async () => {}).context.pages(), undefined);
});

// Reads everything a step can reach from what it is handed, and calls what only hands out more.
test("R9: nothing a step can reach is Playwright's own object, the guard or the run's list", async () => {
  const site = await MadeUpSite.start();
  const run = await browsing(site);
  const plain = await chromium.launch({ channel: "chromium" });
  try {
    const own = await (await plain.newContext()).newPage();
    const names = new Set();
    for (const real of [own, own.context(), own.context().request, own.mainFrame(), own.locator("body"), own.keyboard]) {
      for (let at = real; at && at !== Object.prototype; at = Object.getPrototypeOf(at)) for (const name of Reflect.ownKeys(at)) if (typeof name === "string") names.add(name);
    }
    const GIVES_MORE = new Set(["browser", "context", "frames", "listeners", "mainFrame", "opener", "page", "pages", "parentFrame", "rawListeners", "request", "workers"]);
    const ours = new Set([run.guard, run.items, run.window, run.window.reader, run.window.record, run.guard.seats.admin]);
    const seen = new Set();
    let looked = 0;
    const look = async (value, way) => {
      if (value === null || !["object", "function"].includes(typeof value) || seen.has(value)) return;
      seen.add(value);
      looked += 1;
      assert.ok(!ours.has(value), `${way} is the run's own`);
      assert.ok(!["_connection", "_channel", "_guid", "_platform"].some((name) => name in value), `${way} is Playwright's own object`);
      const found = new Set([...names, ...Reflect.ownKeys(value).filter((name) => typeof name === "string")]);
      for (const name of found) {
        let part;
        try { part = value[name]; } catch { continue; }
        if (typeof part === "function" && GIVES_MORE.has(name)) {
          try { part = await part.call(value, "page"); } catch { continue; }
        }
        if (typeof part === "object") await look(part, `${way}.${name}`);
      }
    };
    const page = await run.window.steps.context.newPage();
    await page.goto(site.base + "/page");
    await look(await AppPage.open(run.window.steps, work), "app");
    await look(page, "page");
    assert.ok(looked >= 8, `only ${looked} objects were looked at`);
  } finally {
    await plain.close();
    await run.browser.close();
    await site.close();
  }
});

test("redirects: followed as a read within the app, judged again each time; anything else is refused", async () => {
  const site = await MadeUpSite.start();
  const run = await browsing(site);
  try {
    const page = await run.window.steps.context.newPage();
    await page.goto(site.base + "/to-page");
    await page.waitForURL(site.base + "/page?there");
    assert.match(await page.evaluate(async () => (await fetch("/to-page")).text()), /page\?there/);
    await assert.rejects(page.evaluate(() => fetch("/to-away")));
    assert.equal(run.guard.refused.at(-1).route, "another site");
    assert.equal(run.guard.state, "RUN", "a read that leads away is only kept from leaving");
    assert.deepEqual(site.writes, []);
    // 307 asks the browser to send the same write again, to the new address.
    site.logStatus = 307;
    await assert.rejects(page.evaluate(() => fetch("/api/log", { method: "POST", body: "{}" })));
    assert.deepEqual(site.writes, ["POST /api/log"]);
    assert.equal(run.guard.state, "STOPPED");
  } finally {
    await run.browser.close();
    await site.close();
  }
});

test("a write whose connection breaks is not sent again, from a page or from clean-up", async () => {
  const site = await MadeUpSite.start();
  const run = await browsing(site);
  site.cutOff = true;
  try {
    const page = await run.window.steps.context.newPage();
    await page.goto(site.base + "/page");
    await assert.rejects(page.evaluate((body) => fetch("/api/quote-sessions", { method: "POST", body }), JSON.stringify({ session_id: FRESH, expected_draft_version: "" })));
    assert.deepEqual(site.writes, ["POST /api/quote-sessions"]);
    site.quotes.set(FRESH, false);
    await run.guard.startCleanUp();
    await assert.rejects(run.window.send("DELETE", `/api/quote-sessions/${FRESH}`));
    assert.deepEqual(site.writes, ["POST /api/quote-sessions", `DELETE /api/quote-sessions/${FRESH}`]);
  } finally {
    await run.browser.close();
    await site.close();
  }
});

test("a write is sent once; when its page goes away first, clean-up still finds and deletes the item", async () => {
  const site = await MadeUpSite.start();
  const run = await browsing(site);
  let release;
  site.hold = new Promise((resolve) => { release = resolve; });
  try {
    const page = await run.window.steps.context.newPage();
    await page.goto(site.base + "/page");
    const save = JSON.stringify({ session_id: FRESH, expected_draft_version: "" });
    page.evaluate((body) => { fetch("/api/quote-sessions", { method: "POST", body }); }, save).catch(() => {});
    while (!site.writes.length) await quiet(20);
    await page.close();
    release();
    await quiet(500);
    assert.deepEqual(site.writes, ["POST /api/quote-sessions"]);
    await run.guard.startCleanUp();
    const [entry] = run.items.left();
    assert.equal(entry.id, FRESH);
    assert.equal(await run.window.send("DELETE", `/api/quote-sessions/${FRESH}`), 200);
    assert.deepEqual([...site.quotes.keys()], [REAL.quote]);
    assert.deepEqual(site.writes, ["POST /api/quote-sessions", `DELETE /api/quote-sessions/${FRESH}`]);
  } finally {
    await run.browser.close();
    await site.close();
  }
});

test("a large upload arrives whole, and a PDF opens in its own tab", async () => {
  const site = await MadeUpSite.start();
  const run = await browsing(site);
  try {
    const page = await run.window.steps.context.newPage();
    await page.goto(site.base + "/page");
    const size = 30 * 1024 * 1024;
    const got = await page.evaluate(async (length) => (await fetch("/api/line-items/normalize", { method: "POST", body: JSON.stringify({ data_url: "x".repeat(length) }) })).json(), size);
    const sent = Buffer.from(JSON.stringify({ data_url: "x".repeat(size) }));
    assert.deepEqual(got, { bytes: sent.length, sha256: createHash("sha256").update(sent).digest("hex") });
    const popup = page.waitForEvent("popup");
    await page.evaluate(() => { window.open("/pdf"); });
    await (await popup).waitForFunction(() => document.contentType === "application/pdf", null, { timeout: 15000 });
  } finally {
    await run.browser.close();
    await site.close();
  }
});

// A certificate made here and now, for this machine only; nothing of it is kept.
function madeUpCertificate() {
  const [key, cert] = ["key.pem", "cert.pem"].map((name) => path.join(work, name));
  const env = { ...process.env, MSYS2_ARG_CONV_EXCL: "*" };
  execFileSync("openssl", ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"], { env, stdio: "pipe", windowsHide: true });
  return { key: fs.readFileSync(key), cert: fs.readFileSync(cert) };
}

test("https: the same holds, and an unknown certificate is accepted on this machine only", async () => {
  const site = await MadeUpSite.start({ tls: madeUpCertificate() });
  const run = await browsing(site);
  try {
    const page = await run.window.steps.context.newPage();
    await page.goto(site.base + "/to-page");
    await page.waitForURL(site.base + "/page?there");
    await page.evaluate((body) => fetch("/api/quote-sessions", { method: "POST", body }), JSON.stringify({ session_id: FRESH, expected_draft_version: "" }));
    await inTurns(CASES.filter(({ way, event, close }) => way.startsWith("beacon") && event === "pagehide" && close !== "contextClose"), 4, async (kind) => {
      const window = await run.browser.open("admin");
      await leave(window.steps.context, site, kind);
    });
    await quiet(300);
    assert.deepEqual(site.writes, ["POST /api/quote-sessions"]);
    // The same site under a name that is not this machine's own: its certificate is not accepted.
    const named = await LiveRunBrowser.launch(chromium, { ...run.guard, baseUrl: site.base.replace("127.0.0.1", "app.example.test"), window: () => ({}), close() {} });
    assert.equal(named.options.ignoreHTTPSErrors, false);
    await named.close();
    await assert.rejects(fetch(site.base + "/page"), "the certificate is not one this computer knows");
  } finally {
    await run.browser.close();
    await site.close();
  }
});
