// Acceptance tests for scripts/rehearsal-check.mjs against a loopback synthetic server.
// Run: node --test tests/test_rehearsal_check.mjs (CI: npm run playwright:rehearsal-check, a leg at a time).
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs/promises";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import test, { describe } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { checkBaseUrl, copyIdentity, parseArgs, PRICING_SAVE_TIMEOUT_MS, readOnlyRequestContext, ReadOnlyViolation, scrub, showAllSessions, syntheticImages, UsageError } from "../scripts/rehearsal-check.mjs";
import { targetsDocument } from "../scripts/lib/live-cases.mjs";
import { signIn } from "../scripts/internal-password-browser-test.mjs";
import { chosenWalks, walks, WALKS_AT_ONCE } from "../scripts/lib/rehearsal-legs.mjs";

// Read here, not in the describe below: node passes a file whose describe throws, and a wrong name would run no walk.
const chosen = chosenWalks(process.env.SQAG_REHEARSAL_WALKS);
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const python = process.env.PYTHON || process.env.PYTHON_EXECUTABLE || (process.platform === "win32" ? "python" : "python3");
const script = path.join(root, "scripts", "rehearsal-check.mjs");
const syntheticEmail = "alpha-admin" + "@" + "example.test";
const syntheticPassword = "synthetic-browser-admin-password";
// The harness has one synthetic admin, so both sign-ins use it here.
const credentials = {
  SQAG_REHEARSAL_LOGIN_EMAIL: syntheticEmail,
  SQAG_REHEARSAL_LOGIN_PASSWORD: syntheticPassword,
  SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL: syntheticEmail,
  SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD: syntheticPassword,
};
const env = (extra = {}) => ({ ...process.env, ...credentials, ...extra });

function run(args, extraEnv = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [script, ...args], { cwd: root, env: env(extraEnv), windowsHide: true });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.once("error", reject);
    child.once("close", (code) => resolve({ code, stdout, stderr }));
  });
}

async function countingServer() {
  const server = http.createServer((request, response) => {
    server.hits += 1;
    response.end("{}");
  });
  server.hits = 0;
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  return { server, origin: `http://127.0.0.1:${server.address().port}` };
}

test("base URL rules", () => {
  const live = { SQAG_REHEARSAL_LIVE_HOSTS: "quote-internal.example.test" };
  assert.throws(() => checkBaseUrl("http://quote-rehearsal.example.test", "seed", false, live), UsageError);
  assert.throws(() => checkBaseUrl("http://127.0.0.1:9", "seed", false, live), /https/);
  assert.throws(() => checkBaseUrl("https://127.0.0.1:9", "seed", false, live), /allow-loopback-http/);
  assert.throws(() => checkBaseUrl("https://quote-rehearsal.example.test", "seed", true, live), /loopback/);
  assert.throws(() => checkBaseUrl("https://u:p@quote-rehearsal.example.test", "seed", false, live), /credentials/);
  assert.throws(() => checkBaseUrl("https://quote-rehearsal.example.test/app", "seed", false, live), /origin/);
  assert.throws(() => checkBaseUrl("https://quote-internal.example.test", "verify", false, live), /live host/);
  assert.throws(() => checkBaseUrl("https://quote-other.example.test", "reopen", false, live), /rehearsal/);
  assert.equal(checkBaseUrl("https://quote-internal.example.test", "live-readonly", false, live), "https://quote-internal.example.test");
  assert.equal(checkBaseUrl("https://quote-rehearsal.example.test", "seed", false, live), "https://quote-rehearsal.example.test");
  assert.equal(checkBaseUrl("http://127.0.0.1:9", "seed", true, live), "http://127.0.0.1:9");
});

test("credentials are refused as arguments and never echoed", () => {
  const base = ["--profile", "live-readonly", "--base-url", "https://quote-internal.example.test", "--result", "r.json"];
  for (const extra of [
    ["--password", "x"], ["--email=someone"], ["--login-user", "x"],
    ["--result", credentials.SQAG_REHEARSAL_LOGIN_PASSWORD], [credentials.SQAG_REHEARSAL_LOGIN_PASSWORD],
  ]) {
    assert.throws(() => parseArgs([...base, ...extra], env()), (error) => {
      assert.ok(error instanceof UsageError);
      assert.ok(!error.message.includes(credentials.SQAG_REHEARSAL_LOGIN_PASSWORD));
      return true;
    }, extra.join(" "));
  }
  assert.throws(() => parseArgs([...base, "positional-value"], env()), /not shown/);
  assert.throws(() => parseArgs(base, env({ SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL: "" })), /SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL/);
  const seedArgs = ["--profile", "seed", "--base-url", "https://quote-rehearsal.example.test", "--result", "r.json", "--ai-ok", "--ai-ledger", "l.json", "--db-guard", "g.json"];
  assert.throws(() => parseArgs(seedArgs, env({ SQAG_REHEARSAL_LOGIN_EMAIL: "" })), /SQAG_REHEARSAL_LOGIN_EMAIL/);
  // Rehearsal logins never reach live: live-readonly reads only the live sign-in names.
  const rehearsalOnly = { ...process.env, SQAG_REHEARSAL_LOGIN_EMAIL: syntheticEmail, SQAG_REHEARSAL_LOGIN_PASSWORD: syntheticPassword };
  delete rehearsalOnly.SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL;
  delete rehearsalOnly.SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD;
  assert.throws(() => parseArgs(base, rehearsalOnly), /SWOOSHZ_SQAG_LIVE_READONLY_LOGIN/);
  assert.equal(parseArgs(seedArgs, rehearsalOnly).credentials.email, syntheticEmail);
  assert.throws(() => parseArgs(["--profile", "verify", "--base-url", "https://quote-rehearsal.example.test", "--result", "r.json"], env()), /seed-file/);
});

test("scrub removes URLs, emails and tokens", () => {
  const text = scrub("failed at https://host.example.test/x for someone" + "@" + "example.test token " + "a".repeat(40));
  assert.ok(!text.includes("host.example.test") && !text.includes("example.test") && !text.includes("a".repeat(40)));
});

test("an http base URL or an argv credential exits before any request", async () => {
  const { server, origin } = await countingServer();
  try {
    const plain = await run(["--profile", "seed", "--base-url", origin, "--result", path.join(os.tmpdir(), "unused.json")]);
    assert.equal(plain.code, 2);
    const leaked = await run(["--profile", "live-readonly", "--base-url", origin, "--allow-loopback-http", "--result", "r.json", "--password", credentials.SQAG_REHEARSAL_LOGIN_PASSWORD]);
    assert.equal(leaked.code, 2);
    assert.ok(!leaked.stderr.includes(credentials.SQAG_REHEARSAL_LOGIN_PASSWORD) && !leaked.stdout.includes(credentials.SQAG_REHEARSAL_LOGIN_PASSWORD));
    assert.equal(server.hits, 0);
  } finally {
    server.close();
  }
});

test("live-readonly API contexts refuse every write before it is sent", async () => {
  const { server, origin } = await countingServer();
  const { request } = await import("playwright");
  const blocked = [];
  const api = readOnlyRequestContext(await request.newContext(), blocked, origin);
  try {
    const attempts = [
      () => api.post(`${origin}/api/settings/pricing-references`, { data: {} }),
      () => api.put(`${origin}/api/x`),
      () => api.patch(`${origin}/api/x`),
      () => api.delete(`${origin}/api/x`),
      () => api.fetch(`${origin}/api/x`, { method: "POST" }),
      () => api.get(`${origin}/api/x`, { method: "DELETE" }),
    ];
    for (const attempt of attempts) await assert.rejects(attempt, ReadOnlyViolation);
    assert.equal(server.hits, 0);
    assert.deepEqual(blocked.map((entry) => entry.method), ["POST", "PUT", "PATCH", "DELETE", "POST", "DELETE"]);
    assert.ok(blocked.every((entry) => entry.channel === "api" && !entry.path.includes("127.0.0.1")));
    assert.equal((await api.get(`${origin}/api/health`)).status(), 200);
    assert.equal((await api.fetch(`${origin}/api/health`)).status(), 200);
    assert.equal(server.hits, 2);
  } finally {
    await api.dispose();
    server.close();
  }
});

// A logging reverse proxy in front of the harness: what the server actually received.
// With failReadbacks set it answers each quote readback as a fresh copy of live
// did before its files were copied (#390 run 2, hold 3), without reaching the app.
// With addedCode set it serves app.js with that code at its end.
// holdSaves: how long the answer of the next quote save from each step waits, as on a slow server ({ step: ms }). The page
// also saves by itself, so a save is picked by the step it holds, not by its number. refuseSaves: every quote save gets 503.
// The app limits sign-ins by client, and a walk on a fast computer makes more of them in a minute than one client may. So the
// proxy names the client of each sign-in, as live's own gateway does, and another one after every sign-in that succeeded.
// Every other request keeps one client, so that the limits a walk checks stay in force.
// Every browser copy of the quote is serialised twice (#390 hold 8).
const SECOND_COPY_FAULT = `
;(() => { const real = saveSessionState; saveSessionState = function (...values) { real.apply(this, values); JSON.stringify(buildSessionSnapshot()); }; })();
`;
// A slow browser: the save due 650 ms after a new logo goes out when only the last field is left, whose words are the
// app's own. It holds the whole quote, so Next has nothing more to send.
const AUTOSAVE_WHILE_TYPING = `
;document.querySelector("#stampLabelEditor").addEventListener("input", async () => {
  const last = document.querySelector("#dateLabelEditor");
  last.style.visibility = "hidden";
  while (!state.headerLogo) await new Promise((resolve) => setTimeout(resolve, 20));
  clearQuoteSessionDraftSaveTimer();
  await saveQuoteSessionDraftState();
  last.style.visibility = "";
});
`;
const QUOTE_READBACK = /^\/api\/quote-sessions\/quote-[0-9a-f]{24}$/;
// The app gives one client this many sign-in forms a minute, and takes as many sign-ins.
const SIGN_INS_A_MINUTE = 10;
async function loggingProxy(upstream) {
  const target = new URL(upstream);
  const log = [];
  const state = { failReadbacks: false, addedCode: "", signedIn: 0, holdSaves: {}, refuseSaves: false };
  const proxy = http.createServer((request, response) => {
    const route = request.url.split("?")[0];
    log.push(`${request.method} ${route}`);
    if (state.failReadbacks && request.method === "GET" && QUOTE_READBACK.test(route)) {
      response.writeHead(503, { "content-type": "application/json" });
      response.end(JSON.stringify({ status: "error", errors: ["object_artifact_storage_unavailable"] }));
      return;
    }
    const isSave = request.method === "POST" && route === "/api/quote-sessions";
    if (isSave && state.refuseSaves) {
      request.resume();
      response.writeHead(503, { "content-type": "application/json" });
      response.end(JSON.stringify({ status: "error", errors: ["unavailable"] }));
      return;
    }
    const sent = [];
    if (isSave) request.on("data", (part) => { sent.push(part); });
    // How long the answer to this request waits: read once the whole request has come in.
    const held = () => {
      if (!isSave || !Object.keys(state.holdSaves).length) return 0;
      const from = JSON.parse(Buffer.concat(sent).toString("utf8")).draft_state?.firstUnfinishedStep;
      const ms = state.holdSaves[from] ?? 0;
      delete state.holdSaves[from];
      return ms;
    };
    const faulty = state.addedCode && route.endsWith("/app.js");
    const headers = { ...request.headers, ...(faulty ? { "accept-encoding": "identity", "if-none-match": "" } : {}), ...(route === "/login" ? { "x-forwarded-for": `198.51.100.${state.signedIn + 1}` } : {}) };
    const forward = http.request({ host: target.hostname, port: target.port, method: request.method, path: request.url, headers }, (reply) => {
      if (request.method === "POST" && route === "/login" && reply.statusCode < 400) state.signedIn += 1;
      if (!faulty) {
        setTimeout(() => {
          response.writeHead(reply.statusCode, reply.headers);
          reply.pipe(response);
        }, held());
        return;
      }
      const parts = [];
      reply.on("data", (part) => { parts.push(part); });
      reply.on("end", () => {
        const body = Buffer.concat([...parts, Buffer.from(state.addedCode)]);
        response.writeHead(reply.statusCode, { ...reply.headers, "content-length": String(body.length) });
        response.end(body);
      });
    });
    forward.on("error", () => { response.statusCode = 502; response.end(); });
    request.pipe(forward);
  });
  await new Promise((resolve) => proxy.listen(0, "127.0.0.1", resolve));
  return { proxy, log, state, origin: `http://127.0.0.1:${proxy.address().port}` };
}

// The test databases and app roles on the disposable PostgreSQL service, so a
// run can prove the harness removed what it created.
function postgresLeftovers() {
  const code = [
    "import os, psycopg",
    "url = 'postgresql://%s@%s:%s/postgres' % (os.environ['SQAG_TEST_POSTGRES_USER'], os.environ['SQAG_TEST_POSTGRES_HOST'], os.environ['SQAG_TEST_POSTGRES_PORT'])",
    "with psycopg.connect(url) as c:",
    "    dbs = [r[0] for r in c.execute(\"select datname from pg_catalog.pg_database where datname like 'sqag_ci_database_mode_%'\")]",
    "    roles = [r[0] for r in c.execute(\"select rolname from pg_catalog.pg_roles where rolname in ('sqag_runtime', 'sqag_migrator', 'sqag_maintenance')\")]",
    "print(' '.join(sorted(dbs)) + '|' + ' '.join(sorted(roles)))",
  ].join("\n");
  const probe = spawnSync(python, ["-c", code], { cwd: root, encoding: "utf8" });
  assert.equal(probe.status, 0, `PostgreSQL probe failed: ${probe.stderr}`);
  const [dbs, roles] = probe.stdout.trim().split("|");
  return { databases: dbs.split(" ").filter(Boolean), roles: roles.split(" ").filter(Boolean) };
}

// Python code run on the harness's database (the one test database the run created), as `c`; what it prints is the answer.
function inHarnessDatabase(lines, ...args) {
  const code = [
    "import os, sys, json, psycopg",
    "base = 'postgresql://%s@%s:%s/' % (os.environ['SQAG_TEST_POSTGRES_USER'], os.environ['SQAG_TEST_POSTGRES_HOST'], os.environ['SQAG_TEST_POSTGRES_PORT'])",
    "with psycopg.connect(base + 'postgres') as c:",
    "    dbs = [r[0] for r in c.execute(\"select datname from pg_catalog.pg_database where datname like 'sqag_ci_database_mode_%'\")]",
    "assert len(dbs) == 1, dbs",
    "with psycopg.connect(base + dbs[0]) as c:",
    ...lines.map((line) => "    " + line),
  ].join("\n");
  const probe = spawnSync(python, ["-c", code, ...args], { cwd: root, encoding: "utf8" });
  assert.equal(probe.status, 0, `PostgreSQL probe failed: ${probe.stderr}`);
  return JSON.parse(probe.stdout.trim());
}

// Row counts of every app table, so a walk can prove it wrote nothing, telemetry
// included.
function tableRowCounts() {
  return inHarnessDatabase([
    "tables = [r[0] for r in c.execute(\"select tablename from pg_catalog.pg_tables where schemaname = 'public' and tablename like 'sqag_%' order by tablename\")]",
    "print(json.dumps({t: c.execute('select count(*) from public.\"%s\"' % t).fetchone()[0] for t in tables}))",
  ]);
}

// A release that can no longer read one stored quote: its row is still there, its record cut short.
function makeQuoteUnreadable(sessionId) {
  const rows = inHarnessDatabase(["print(c.execute('update public.sqag_quote_sessions set metadata_json = left(metadata_json, -40) where session_id = %s', (sys.argv[1],)).rowcount)"], sessionId);
  assert.equal(rows, 1, "the quote's row was not found");
}

// What scripts/live_rollback.py makes of a Pass B result of the host it walked: whether it keeps the new version.
function rollbackKeeps({ file, parsed }) {
  const code = "import sys, json; from pathlib import Path; from scripts.live_rollback import utc_time, walk_passed; print(json.dumps(walk_passed(Path(sys.argv[1]), sys.argv[2], utc_time('2026-01-01T00:00:00Z', 'the switch'))))";
  const decided = spawnSync(python, ["-c", code, file, parsed.walked_origin_sha256], { cwd: root, encoding: "utf8" });
  assert.equal(decided.status, 0, decided.stderr);
  return JSON.parse(decided.stdout)[0];
}

// Serves the harness's rows as a copy service would (its own session secret) or as itself.
// Sent to the harness directly, not through the logging proxy.
async function harnessSessionSecret(origin, copy) {
  const response = await fetch(`${origin}/__harness/session-secret`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ copy }) });
  assert.equal(response.status, 200, `harness session-secret switch failed: ${response.status}`);
}

// What staff change below, and where the page has it.
// The show name: the saved Customer checkpoint no longer matches its inputs (as in scripts/playwright-older-quote-reopen.mjs step 4).
const SHOW_NAME = { step: "customer", field: "#showName", saved: "show_name" };
// Known details, on Upload: the one step that is open while a quote's prices need a review.
const KNOWN_DETAILS = { step: "images", field: "#knownDetails", saved: "known_details" };

// A staff edit of one field of the quote, autosaved but without pressing Next.
async function changeWithoutNext(origin, sessionId, { step, field, saved: savedAs }) {
  const { chromium } = await import("playwright");
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    await signIn(page, origin);
    // The quote may be past the dashboard's first page (two seeds in database mode).
    await showAllSessions(page);
    const card = page.locator(`#dashboardSessionsList [data-quote-session-id="${sessionId}"]`);
    await card.waitFor({ state: "visible", timeout: 30000 });
    await card.click();
    await page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="modify-session"]').click();
    await page.locator("#panel-analysis.is-active").waitFor({ state: "visible", timeout: 30000 });
    await page.waitForFunction(() => !state.isBooting && !state.quoteSessionRestoreBusy && !appIsBusy(), null, { timeout: 30000 });
    await page.locator(`button[data-side-panel="${step}"]`).click();
    await page.locator(field).waitFor({ state: "visible" });
    const value = "Changed by the test";
    const saved = page.waitForResponse((item) => {
      if (new URL(item.url()).pathname !== "/api/quote-sessions" || item.request().method() !== "POST" || item.status() !== 200) return false;
      try { return item.request().postDataJSON()?.draft_state?.quoteDetails?.project?.[savedAs] === value; } catch { return false; }
    }, { timeout: 30000 });
    await page.locator(field).fill(value);
    await saved;
    await page.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
  } finally {
    await browser.close();
  }
}

// Staff at work on live between the copy and Pass B: an admin saves the pricing reference again, which takes no file away
// from the quotes finished with it (#167 row 12), and somebody deletes a quote.
async function staffWorkSinceTheCopy(origin, referenceId, deletedQuote) {
  const { chromium } = await import("playwright");
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    await signIn(page, origin);
    const answers = await page.evaluate(async ([reference, quote]) => {
      const session = await (await fetch("/api/session")).json();
      const send = (method, url, body) => fetch(url, { method, headers: { "content-type": "application/json", [session.csrf_header]: session.csrf_token }, body: body && JSON.stringify(body) });
      const route = "/api/settings/pricing-references";
      const { pricing_reference: saved, save_revision } = await (await fetch(`${route}/${reference}`)).json();
      const again = await send("POST", route, { id: saved.id, source: saved.source, label: saved.label, tax: saved.tax, currency: saved.currency,
        items: saved.items.map(({ sale_unit_price, ...item }) => ({ ...item, internal_cost: 99 })), update_existing: true, editing_reference_id: saved.id, save_revision });
      return [again.status, (await send("DELETE", `/api/quote-sessions/${quote}`)).status];
    }, [referenceId, deletedQuote]);
    assert.deepEqual(answers, [200, 200], "the staff changes were not saved");
  } finally {
    await browser.close();
  }
}

async function startHarness(dirs, storage) {
  // The harness takes the repository root first, then its data folders.
  const child = spawn(python, [path.join(root, "tests", "internal_password_browser_harness.py"), root, dirs.data, dirs.output, dirs.tmp, dirs.logs, dirs.pricing, "--storage", storage], {
    cwd: root, windowsHide: true, stdio: ["ignore", "pipe", "pipe"],
    env: { ...process.env, PYTHONUNBUFFERED: "1", SQAG_DISABLE_DOTENV: "1" },
  });
  let stderr = "";
  child.stderr.on("data", (chunk) => { stderr = (stderr + chunk).slice(-4000); });
  const exited = new Promise((resolve) => child.once("exit", (code, signal) => resolve({ code, signal })));
  const origin = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("harness did not start: " + stderr)), 60000);
    let buffer = "";
    child.stdout.on("data", (chunk) => {
      buffer += chunk;
      const match = buffer.match(/http:\/\/127\.0\.0\.1:\d+/);
      if (match) { clearTimeout(timer); resolve(match[0]); }
    });
    child.once("exit", (code) => { clearTimeout(timer); reject(new Error(`harness exited ${code}: ${stderr}`)); });
  });
  // Stops the harness and waits, so a database-mode run has dropped its database.
  const stop = async () => {
    if (child.exitCode === null && child.signalCode === null) child.kill("SIGTERM");
    return exited;
  };
  return { child, origin, stop, stderr: () => stderr };
}

// Every profile in order, against one harness. `storage` is the harness's
// storage mode: file (the old CI shape) or database (live's modes).
async function runAllProfiles(t, storage) {
  const base = await fs.mkdtemp(path.join(os.tmpdir(), "sqag-rehearsal-test-"));
  const dirs = Object.fromEntries(["data", "output", "tmp", "logs", "pricing", "results"].map((name) => [name, path.join(base, name)]));
  await Promise.all(Object.values(dirs).map((dir) => fs.mkdir(dir, { recursive: true })));
  const before = storage === "database" ? postgresLeftovers() : null;
  const harness = await startHarness(dirs, storage);
  const front = await loggingProxy(harness.origin);
  const aiFlags = ["--ai-ok", "--ai-ledger", path.join(dirs.results, "ai-ledger.json")];
  const storageFlags = storage === "file" ? ["--file-storage"] : [];
  let stopped = false;
  try {
    const result = async (profile, extra = [], name = profile, { code = 0 } = {}) => {
      const file = path.join(dirs.results, `${name}.json`);
      const outcome = await run(["--profile", profile, "--base-url", front.origin, "--allow-loopback-http", ...storageFlags, "--result", file, ...extra]);
      const text = await fs.readFile(file, "utf8");
      for (const value of Object.values(credentials)) assert.ok(!text.includes(value), `${profile} result holds a credential`);
      assert.ok(!text.includes("Rehearsal Synthetic"), `${name} result holds quote text`);
      assert.ok(!/https?:\/\//.test(text), `${profile} result holds a URL`);
      const parsed = JSON.parse(text);
      const failed = parsed.steps.filter((step) => step.status === "fail").map((step) => `${step.name}: ${step.error}`);
      assert.equal(outcome.code, code, `${storage} ${profile} exit ${outcome.code}: ${failed.join(" | ") || parsed.error || outcome.stderr}`);
      assert.equal(parsed.result, code === 0 ? "pass" : "fail");
      const scan = spawnSync(python, [path.join(root, "scripts", "scan_sensitive_fixtures.py"), "--root", root, "--path", file, "--fail-on-review"], { cwd: root, encoding: "utf8" });
      assert.equal(scan.status, 0, `${profile} result has sensitive-fixture findings: ${scan.stdout}`);
      return { parsed, file, last: outcome.stdout.trim().split("\n").at(-1) };
    };
    const step = (parsed, name) => parsed.steps.find((entry) => entry.name === name);
    // live-readonly runs first, on an empty app, so any write it made would land.
    const live = await result("live-readonly");
    assert.deepEqual(live.parsed.write_requests, [{ method: "POST", path: "/login" }]);
    assert.deepEqual(front.log.filter((line) => !/^(GET|HEAD) /.test(line)), ["POST /login"], "live-readonly sent a write to the server");
    front.log.length = 0;
    if (storage === "file") {
      front.state.addedCode = AUTOSAVE_WHILE_TYPING;
      // The saves behind the first quote's two Next presses, as slow as on CI's run 50603363045 (20 Dec 2026).
      front.state.holdSaves = { quote_company: 33000, output: 17000 };
    }
    const seed = await result("seed", aiFlags);
    front.state.addedCode = "";
    assert.deepEqual(front.state.holdSaves, {}, "a save behind Next was not held back");
    assert.ok(front.log.some((line) => line === "POST /api/settings/pricing-references"), "seed did not save the pricing reference");
    // The new pricing reference's AI enrichment is counted against the run's US$1 cap.
    assert.deepEqual(seed.parsed.ai_budget, { cap_usd: 1, spent_usd: 0.1, within_cap: true, entries: [{ label: "pricing reference enrichment", usd: 0.1, source: "fixed amount, cost not reported per quote" }] });
    assert.ok(seed.parsed.seed.published_session_id && seed.parsed.seed.draft_session_id && seed.parsed.seed.pricing_reference_id);
    // The app's quote-save rate limit is real on the rehearsal too: the seed paces its quotes and is never refused.
    assert.deepEqual(seed.parsed.refused_requests.filter((line) => line.endsWith(" 429")), [], "the seed met the app's rate limit");
    assert.ok(Number.isInteger(seed.parsed.quote_saves) && seed.parsed.quote_saves > 0, JSON.stringify(seed.parsed.quote_saves));
    if (storage === "database") {
      // Database mode refuses generation without a saved company profile.
      assert.ok(front.log.some((line) => line === "POST /api/settings/profiles"), "seed did not save the company profile");
      assert.match(String(seed.parsed.seed.company_profile_id), /^[A-Za-z0-9_-]+$/);
      assert.equal(step(seed.parsed, "company profile").status, "pass");
      // A rerun on the same database reuses the profile and pricing reference (the d07c910 rehearsal needed two seeds).
      const again = await result("seed", aiFlags, "seed-again");
      assert.deepEqual(step(again.parsed, "company profile").detail, { company_profile_id: seed.parsed.seed.company_profile_id, reused: true });
      assert.equal(step(again.parsed, "pricing reference").detail.reused, true);
      assert.equal(again.parsed.ai_budget.spent_usd, 0.1, "a reused pricing reference must not count again");
      assert.deepEqual(again.parsed.refused_requests.filter((line) => line.endsWith(" 429")), [], "the second seed met the app's rate limit");
    } else {
      assert.equal(seed.parsed.seed.company_profile_id, null);
      assert.equal(step(seed.parsed, "company profile").status, "skipped");
      // A save the app refuses ends the step at once, and the step says so: it does not wait as for a slow answer.
      front.state.refuseSaves = true;
      const started = Date.now();
      const refused = await result("seed", aiFlags, "seed-refused", { code: 1 });
      front.state.refuseSaves = false;
      const { error } = refused.parsed.steps.find((entry) => entry.status === "fail");
      assert.match(error, /#sideNextButton did not lead to #analysisConfirmModal:not\(\[hidden\]\) \(refused\)\. Saves since the click: 1 sent, answers: 503\./);
      assert.ok(Date.now() - started < 60000, "a refused save was waited for");
    }
    assert.ok(seed.parsed.seed.excel_only_session_id && /^[0-9a-f]{64}$/.test(seed.parsed.seed.excel_only_xlsx_sha256), "seed made no Excel-only quote");
    // The live-data walk (Pass A and Pass B) on the seeded quotes, read-only on every channel.
    const manifestFile = path.join(dirs.results, "live-cases.json");
    const committed = JSON.parse(await fs.readFile(path.join(root, "deploy", "rehearsal", "live-cases.json"), "utf8"));
    await fs.writeFile(manifestFile, JSON.stringify({
      ...committed,
      approval: { approved: true, approved_at: "2026-11-20", record: "0000000" },
      cases: [
        { id: seed.parsed.seed.published_session_id, reasons: ["generated"] },
        { id: seed.parsed.seed.excel_only_session_id, reasons: ["generated"] },
        { id: seed.parsed.seed.draft_session_id, reasons: ["draft"] },
      ],
    }));
    const manifestIds = [seed.parsed.seed.published_session_id, seed.parsed.seed.excel_only_session_id, seed.parsed.seed.draft_session_id];
    // Listing on a fresh copy of live: the quote ids go to the targets file from
    // the quote list alone, before any quote is opened, because opening one loads
    // its files and those reach the copy's bucket only when the copy runs on that
    // file. Every readback fails here, as on the copy in run 2; the ids stay.
    const listFile = path.join(dirs.results, "walk-targets.json");
    const listing = ["--manifest", manifestFile, "--targets-out", listFile, "--targets-only"];
    front.log.length = 0;
    front.state.failReadbacks = true;
    const idsOnly = await result("live-readonly", listing, "list-ids", { code: 1 });
    front.state.failReadbacks = false;
    assert.deepEqual(front.log.filter((line) => !/^(GET|HEAD) /.test(line)), ["POST /login"], "the ids listing sent a write to the server");
    const readbackFailed = step(idsOnly.parsed, "targets file");
    assert.equal(readbackFailed?.status, "fail", "the listing did not reach the quote readbacks");
    const idsText = await fs.readFile(listFile, "utf8").catch(() => assert.fail(`no ids file after the failed readback (${readbackFailed.error})`));
    assert.match(readbackFailed.error, /HTTP 503\. .*copy_live_objects_to_rehearsal\.py/);
    const own = step(idsOnly.parsed, "quote list matches the dashboard").detail.own;
    assert.ok(own >= 3, `the harness lists ${own} owned quotes`);
    assert.deepEqual(step(idsOnly.parsed, "copy ids file")?.detail, { quote_ids: Math.min(own, 50), own_not_listed: Math.max(0, own - 50) });
    const ids = JSON.parse(idsText);
    assert.deepEqual(ids.quote_ids.slice(0, 3), manifestIds);
    assert.equal(ids.quote_ids.length, Math.min(own, 50));
    assert.deepEqual(ids.candidates, []);
    // After the copy, the same command opens the listed quotes and writes the candidates with their reasons.
    front.log.length = 0;
    const listed = await result("live-readonly", listing, "list-candidates");
    assert.deepEqual(front.log.filter((line) => !/^(GET|HEAD) /.test(line)), ["POST /login"], "the candidate listing sent a write to the server");
    const candidates = JSON.parse(await fs.readFile(listFile, "utf8"));
    assert.deepEqual(candidates.quote_ids, ids.quote_ids);
    assert.equal(step(listed.parsed, "targets file").detail.candidates, Math.min(ids.quote_ids.length, 30));
    assert.deepEqual(candidates.candidates.map((entry) => entry.id), ids.quote_ids.slice(0, 30));
    assert.deepEqual(candidates.candidates.slice(0, 3).map((entry) => entry.reasons[0]), ["generated", "generated", "draft"]);
    assert.ok(!JSON.stringify(candidates).includes("Rehearsal Synthetic"), "the targets file holds quote text");
    // Pass A (the copy of live): downloads each available file and checks it against its record.
    front.log.length = 0;
    const targetsFile = path.join(dirs.results, "targets.json");
    const countsBeforeA = storage === "database" ? tableRowCounts() : null;
    // Pass A runs on the copy service, which has its own generated session secret over
    // the same rows (#390 run 2, hold 5), so no saved Customer checkpoint matches there.
    await harnessSessionSecret(harness.origin, true);
    const passA = await result("live-readonly", ["--manifest", manifestFile, "--targets-out", targetsFile, "--download-files", "--live-quotes", listFile, "--click-budget"], "pass-a");
    await harnessSessionSecret(harness.origin, false);
    assert.deepEqual(front.log.filter((line) => !/^(GET|HEAD) /.test(line)), ["POST /login"], "Pass A sent a write to the server");
    assert.equal(step(passA.parsed, "no write attempted").status, "pass");
    assert.equal(passA.parsed.downloaded_files, true);
    if (storage === "database") {
      // Two seeds leave more quotes than one dashboard page, so the walk must find quotes past the first page.
      const pageSize = Number(/const DASHBOARD_DEFAULT_PAGE_SIZE = ([0-9]+);/.exec(await fs.readFile(path.join(root, "webapp", "static", "app.js"), "utf8"))[1]);
      assert.ok(step(passA.parsed, "quote list matches the dashboard").detail.quotes > pageSize, "database mode seeded no more quotes than one dashboard page");
      assert.ok(passA.parsed.dashboard_all_sessions > 0, "Pass A never showed all quotes on the dashboard");
    }
    const published = step(passA.parsed, "quote 1 reopens read-only").detail;
    assert.equal(published.id, seed.parsed.seed.published_session_id);
    assert.equal(published.generated, true);
    assert.deepEqual([published.files.xlsx.sha256, published.files.xlsx.downloaded], [seed.parsed.seed.published_exports.xlsx_sha256, true]);
    assert.deepEqual([published.files.pdf.sha256, published.files.pdf.downloaded], [seed.parsed.seed.published_exports.pdf_sha256, true]);
    assert.ok(published.bad_blocks === 0 && published.empty_booth_boxes === 0 && published.missing_quantity_boxes === 0, JSON.stringify(published));
    // The Excel-only quote (the app's default output) passes on its XLSX; its missing PDF is recorded, not failed.
    const excelOnly = step(passA.parsed, "quote 2 reopens read-only").detail;
    assert.equal(excelOnly.id, seed.parsed.seed.excel_only_session_id);
    assert.deepEqual([excelOnly.generated, excelOnly.files.xlsx.sha256, excelOnly.files.pdf.available], [true, seed.parsed.seed.excel_only_xlsx_sha256, false]);
    assert.equal(step(passA.parsed, "quote 3 reopens read-only").detail.generated, false);
    // The click probe ran on the largest manifest quotes; its saves were answered in the browser, never sent.
    const clickSteps = passA.parsed.steps.filter((entry) => /^click budget on quote [0-9]+$/.test(entry.name));
    assert.ok(clickSteps.length >= 1 && clickSteps.every((entry) => entry.status === "pass"), JSON.stringify(clickSteps));
    const probed = clickSteps[0].detail;
    assert.ok([seed.parsed.seed.published_session_id, seed.parsed.seed.excel_only_session_id].includes(probed.id));
    assert.ok(probed.samples.length >= 4 && probed.samples.every((sample) => sample.clicks === 1 && sample.indexed_db_puts === 0 && sample.rebuilt_rows === 0), JSON.stringify(probed.samples));
    // On the copy Quote Basis opens; Quote Company and Output wait for Next in Customer, and the probe records why (field
    // names only).
    const copyLock = { basis_locked: false, customer_next: true, saved_checkpoint: true, differs: ["recoveryScope"], current_unavailable: [], reference_pending: false, save_busy: false, copy_only: true };
    for (const entry of clickSteps) assert.deepEqual(entry.detail.customer_step, copyLock);
    // Every walked quote's step is recorded, not only the probed ones'. The draft has no Customer details yet.
    assert.deepEqual(published.customer_step, copyLock);
    assert.deepEqual(step(passA.parsed, "quote 2 reopens read-only").detail.customer_step, copyLock);
    const draftStep = step(passA.parsed, "quote 3 reopens read-only").detail.customer_step;
    assert.deepEqual([draftStep.customer_next, draftStep.saved_checkpoint, draftStep.current_unavailable], [false, false, ["customer_details"]], JSON.stringify(draftStep));
    // A reopened quote's browser copy holds the draft and its restore key; the budgets come from those sizes.
    for (const { detail } of clickSteps) {
      assert.deepEqual([detail.failures, detail.page_errors], [[], []]);
      // The draft the probe found is the one the server holds, give or take what opening fills in.
      assert.ok(detail.saved_quote_bytes > 0 && detail.quote_bytes <= detail.draft_limit && detail.draft_limit < 2 * detail.saved_quote_bytes, JSON.stringify(detail));
      assert.ok(detail.restored_key_bytes > detail.quote_bytes && detail.browser_copy_bytes > detail.quote_bytes + detail.restored_key_bytes, JSON.stringify(detail));
      assert.ok(detail.budget.serialisedBytesPerClick > detail.browser_copy_bytes && detail.budget.serialisedBytesPerClick < 2 * detail.browser_copy_bytes, JSON.stringify(detail.budget));
      assert.ok(detail.samples.every((sample) => sample.clicks_that_changed + sample.clicks_with_nothing_to_change === 1 && sample.quote_local_storage_writes >= sample.clicks_that_changed), JSON.stringify(detail.samples));
    }
    // Whatever the clicks saved was answered in the browser: the proxy check above saw only the sign-in.
    assert.ok(Number.isInteger(probed.stubbed_saves) && Number.isInteger(probed.stubbed_other), JSON.stringify(probed));
    const targets = JSON.parse(await fs.readFile(targetsFile, "utf8"));
    // Pass A lists the same copy ids as the listing whose files were copied.
    assert.deepEqual(targets.quote_ids, ids.quote_ids);
    assert.ok(targets.quote_ids.every((id) => /^quote-[0-9a-f]{24}$/.test(id)));
    assert.ok(!JSON.stringify(targets).includes("Rehearsal Synthetic"), "the targets file holds quote text");
    if (countsBeforeA) {
      // Downloads write telemetry rows, which is why only Pass A on the copy downloads.
      assert.ok(tableRowCounts().sqag_telemetry_events > countsBeforeA.sqag_telemetry_events, "the row count did not see Pass A's download telemetry");
    }
    // Nothing was saved on the copy after its first list, so Pass B takes this result.
    assert.deepEqual(passA.parsed.saved_on_copy, []);
    // Pass B (live): no download, no candidate list; live's recorded hashes must equal Pass A's.
    front.log.length = 0;
    const countsBeforeB = storage === "database" ? tableRowCounts() : null;
    const passB = await result("live-readonly", ["--manifest", manifestFile, "--expect-files", passA.file], "pass-b");
    assert.deepEqual(front.log.filter((line) => !/^(GET|HEAD) /.test(line)), ["POST /login"], "Pass B sent a write to the server");
    assert.deepEqual(front.log.filter((line) => line.includes("/download/")), [], "Pass B downloaded a file on live");
    assert.equal(passB.parsed.downloaded_files, false);
    assert.equal(passB.parsed.compared_with_pass_a, true);
    // Pass B also showed all quotes on the dashboard, and the proxy check above saw no write from it.
    assert.ok(passB.parsed.dashboard_all_sessions > 0, "Pass B never showed all quotes on the dashboard");
    for (const n of [1, 2]) assert.equal(step(passB.parsed, `quote ${n} reopens read-only`).detail.pass_a, "same files");
    // The draft has no file on either side, so it is named and never counted as compared.
    const oneNotCompared = { compared: 2, compared_by_record: [], not_compared: [{ id: seed.parsed.seed.draft_session_id, reason: "no file on either side" }] };
    assert.deepEqual(step(passB.parsed, "files compared with Pass A").detail, oneNotCompared);
    assert.deepEqual(JSON.parse(passB.last), { profile: "live-readonly", result: "pass", steps: passB.parsed.steps.length, ...oneNotCompared });
    if (countsBeforeB) assert.deepEqual(tableRowCounts(), countsBeforeB, "Pass B wrote rows to the database (telemetry included)");
    const asset = path.join(dirs.results, "app.js");
    const verify = await result("verify", ["--seed-file", seed.file, "--no-ai", "--asset-out", asset]);
    const served = step(verify.parsed, "served app.js").detail;
    assert.deepEqual(verify.parsed.refused_requests.filter((line) => line.endsWith(" 429")), [], "verify met the app's rate limit");
    const source = await fs.readFile(path.join(root, "webapp", "static", "app.js"));
    assert.deepEqual(await fs.readFile(asset), source);
    assert.equal(served.app_js_bytes, source.length);
    assert.ok(verify.parsed.steps.some((entry) => entry.name === "AI image analysis" && entry.status === "skipped"));
    assert.equal(step(verify.parsed, "company profile present").status, storage === "database" ? "pass" : "skipped");
    const fonts = step(verify.parsed, "new quote: check XLSX, PDF and fonts").detail.pdf_fonts;
    assert.ok(fonts.length > 0);
    await result("reopen", ["--seed-file", seed.file]);
    // A quote whose Customer step was changed after its last Next (show name, saved without Next)
    // has its Output locked on live too. On the copy that lock is more than the copy's own secret, so the click
    // probe must fail with its facts. The other quote is probed all the
    // same; the app serialises each browser copy twice there, which must fail every click that changes
    // the quote, however small it is. Runs last: it changes the quote.
    const changed = seed.parsed.seed.excel_only_session_id;
    await changeWithoutNext(front.origin, changed, SHOW_NAME);
    await fs.writeFile(manifestFile, JSON.stringify({
      ...committed,
      approval: { approved: true, approved_at: "2026-11-20", record: "0000000" },
      newest_own_quotes: 0,
      cases: [{ id: changed, reasons: ["generated"] }, { id: seed.parsed.seed.published_session_id, reasons: ["generated"] }],
    }));
    front.log.length = 0;
    front.state.addedCode = SECOND_COPY_FAULT;
    await harnessSessionSecret(harness.origin, true);
    const lockedA = await result("live-readonly", ["--manifest", manifestFile, "--download-files", "--live-quotes", listFile, "--click-budget"], "pass-a-changed-customer", { code: 1 });
    await harnessSessionSecret(harness.origin, false);
    front.state.addedCode = "";
    assert.deepEqual(front.log.filter((line) => !/^(GET|HEAD) /.test(line)), ["POST /login"], "the failed probe sent a write to the server");
    assert.deepEqual(lockedA.parsed.saved_on_copy, [changed], "a quote saved on the copy after its first list");
    const failedSteps = lockedA.parsed.steps.filter((entry) => /^click budget on quote [0-9]+$/.test(entry.name));
    assert.deepEqual(failedSteps.map((entry) => entry.status), ["fail", "fail"], "both quotes are probed and fail");
    const lockedStep = failedSteps.find((entry) => entry.detail?.id === changed);
    assert.ok(lockedStep, JSON.stringify(failedSteps));
    assert.match(lockedStep.error, /locked beyond what the copy's own session key causes/);
    assert.match(lockedStep.error, /"differs":\["customer\.project\.show_name","recoveryScope"\]/);
    assert.match(lockedStep.error, /"reference_pending":false/);
    assert.match(lockedStep.error, /"copy_only":false/);
    assert.ok(!JSON.stringify(lockedStep).includes("Changed by the test"), "the failure holds the changed value");
    // A failed step keeps its facts: the lock's, and for the other quote its sizes, samples and every failure, uncut.
    assert.deepEqual(lockedStep.detail.customer_step, { ...copyLock, differs: ["customer.project.show_name", "recoveryScope"], copy_only: false });
    assert.deepEqual(lockedA.parsed.steps.find((entry) => entry.detail?.id === changed && /reopens/.test(entry.name)).detail.customer_step.copy_only, false);
    const doubled = failedSteps.find((entry) => entry !== lockedStep);
    assert.equal(doubled.detail.id, seed.parsed.seed.published_session_id);
    assert.deepEqual(doubled.detail.customer_step, copyLock);
    assert.ok(doubled.detail.quote_bytes > 0 && doubled.detail.budget.serialisedBytesPerClick > 0 && doubled.detail.samples.length >= 4, JSON.stringify(doubled.detail));
    const changing = [...doubled.detail.samples, ...doubled.detail.bursts].filter((sample) => sample.clicks_that_changed > 0);
    assert.ok(changing.length >= 2, JSON.stringify(doubled.detail.samples));
    assert.deepEqual(doubled.detail.failures.map((line) => line.replace(/: .*$/, "")), changing.map((sample) => `${sample.group}:${sample.action} serialised too much data`), JSON.stringify(doubled.detail));
    assert.ok(doubled.detail.failures.every((line) => /"serialised":[0-9]+,"allowed":[0-9]+/.test(line)), JSON.stringify(doubled.detail.failures));
    assert.ok(Number.isInteger(doubled.detail.stubbed_saves), JSON.stringify(doubled.detail));
    // Pass B again after staff worked on live: a quote whose pricing reference changed, one saved since and one deleted. The
    // first has the same files, the others are named. It goes on to the end, but a run that misses a picked quote is no pass.
    const pick = async (...picked) => fs.writeFile(manifestFile, JSON.stringify({ ...JSON.parse(await fs.readFile(manifestFile, "utf8")), newest_own_quotes: 0, cases: picked.map((id) => ({ id, reasons: ["generated"] })) }));
    const passBOf = async (expected, name, facts, { code = 0 } = {}) => {
      front.log.length = 0;
      const outcome = await result("live-readonly", ["--manifest", manifestFile, "--expect-files", expected.file], name, { code });
      assert.deepEqual(front.log.filter((line) => !/^(GET|HEAD) /.test(line)), ["POST /login"], `${name} sent a write to the server`);
      assert.deepEqual(outcome.parsed.steps.filter((entry) => entry.status !== "pass").map((entry) => entry.name), code ? ["files compared with Pass A"] : []);
      assert.deepEqual(step(outcome.parsed, "files compared with Pass A").detail, facts);
      assert.deepEqual(JSON.parse(outcome.last), { profile: "live-readonly", result: code ? "fail" : "pass", steps: outcome.parsed.steps.length, ...facts });
      assert.equal(rollbackKeeps(outcome), code === 0, `${name}: live_rollback.py decided otherwise`);
    };
    await staffWorkSinceTheCopy(harness.origin, seed.parsed.seed.pricing_reference_id, seed.parsed.seed.draft_session_id);
    await pick(...manifestIds);
    await passBOf(passA, "pass-b-later", {
      compared: 1,
      compared_by_record: [],
      not_compared: [{ id: manifestIds[1], reason: "changed since" }, { id: manifestIds[2], reason: "no longer on live" }],
    }, { code: 1 });
    // A copy taken when every picked quote's files were withdrawn already, as on live on 28 Dec 2026: healthy, by their records.
    const both = manifestIds.slice(0, 2);
    await changeWithoutNext(front.origin, both[0], KNOWN_DETAILS); // the show name of the other one was changed above
    await pick(...both);
    await fs.writeFile(listFile, JSON.stringify(targetsDocument(ids.quote_ids, [], copyIdentity({ baseUrl: front.origin }), new Date().toISOString())));
    // It also takes the newest quote, but never the one that verify made here after the copy's first list.
    await fs.writeFile(manifestFile, JSON.stringify({ ...JSON.parse(await fs.readFile(manifestFile, "utf8")), newest_own_quotes: 1 }));
    const withdrawnA = await result("live-readonly", ["--manifest", manifestFile, "--download-files", "--live-quotes", listFile], "pass-a-withdrawn");
    assert.ok(step(withdrawnA.parsed, "walk targets").detail.not_from_live >= 1, "verify made no quote on the copy");
    assert.deepEqual(withdrawnA.parsed.targets.filter((quote) => !ids.quote_ids.includes(quote)), [], "Pass A walked a quote made on the copy");
    await pick(...both);
    await passBOf(withdrawnA, "pass-b-withdrawn", { compared: 2, compared_by_record: both, not_compared: [] });
    // One of them is still stored, but the app cannot read it: it answers as for a deleted quote, and that is never a pass.
    // With file storage, which live does not use, one such record already stops the quote list.
    if (storage === "database") {
      makeQuoteUnreadable(both[1]);
      await passBOf(withdrawnA, "pass-b-lost", { compared: 1, compared_by_record: [both[0]], not_compared: [{ id: both[1], reason: "no longer on live" }] }, { code: 1 });
      // The same when nobody picked it: Pass A walked it, so it is named all the same.
      await pick(both[0]);
      await passBOf(withdrawnA, "pass-b-lost-not-picked", { compared: 1, compared_by_record: [both[0]], not_compared: [{ id: both[1], reason: "no longer on live" }] }, { code: 1 });
    }
    const exit = await harness.stop();
    stopped = true;
    assert.equal(exit.code, storage === "database" ? 0 : null, `harness did not stop cleanly: ${harness.stderr()}`);
    if (before) assert.deepEqual(postgresLeftovers(), before, "the harness left a test database or app role behind");
  } finally {
    front.proxy.close();
    if (!stopped) await harness.stop();
    await fs.rm(base, { recursive: true, force: true });
  }
}

// In the leg of the file walk only: once is enough.
if (chosen.includes("file")) test("a walk signs in more often than the app's limit in one minute, and a sign-in page without its form says so at once", { timeout: 120000 }, async () => {
  const { chromium } = await import("playwright");
  const base = await fs.mkdtemp(path.join(os.tmpdir(), "sqag-rehearsal-sign-in-"));
  const dirs = Object.fromEntries(["data", "output", "tmp", "logs", "pricing"].map((name) => [name, path.join(base, name)]));
  await Promise.all(Object.values(dirs).map((dir) => fs.mkdir(dir, { recursive: true })));
  const harness = await startHarness(dirs, "file");
  const front = await loggingProxy(harness.origin);
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(10000);
    const started = Date.now();
    for (let n = 1; n <= SIGN_INS_A_MINUTE + 2; n += 1) await signIn(page, front.origin).catch((error) => assert.fail(`sign-in ${n}: ${error.message}`));
    assert.ok(Date.now() - started < 60000, "too slow to show anything about one minute");
    // Forms asked for with no sign-in done still count for one client: the app's limit is there, as it is on live.
    for (let form = 1; form <= SIGN_INS_A_MINUTE; form += 1) assert.equal((await fetch(`${front.origin}/login`)).status, 200);
    await assert.rejects(signIn(page, front.origin), { message: 'The sign-in page has no form: it answered HTTP 429, "Could not sign in".' });
    // The proxy's own empty answer when the app does not answer it.
    await harness.stop();
    await assert.rejects(signIn(page, front.origin), { message: 'The sign-in page has no form: it answered HTTP 502, "no heading".' });
  } finally {
    await browser.close();
    front.proxy.close();
    await harness.stop();
    await fs.rm(base, { recursive: true, force: true });
  }
});

// A CI leg runs some of the walks (scripts/lib/rehearsal-legs.mjs), and each has its time there.
const known = [];
describe("the walks on a local synthetic server", { concurrency: WALKS_AT_ONCE }, () => {
  const walk = (name, ...rest) => {
    known.push(name);
    if (chosen.includes(name)) test(...rest);
  };
  walk("file", "seed, verify, reopen and live-readonly pass against a local file-storage server", { timeout: 600000 }, (t) => runAllProfiles(t, "file"));

  // Live runs database storage, so CI runs the same profiles in that mode on its
  // disposable PostgreSQL service. Without one (a laptop), the test is skipped,
  // except under CI, where a missing service is a failure.
  const postgresConfigured = ["SQAG_TEST_POSTGRES_HOST", "SQAG_TEST_POSTGRES_PORT", "SQAG_TEST_POSTGRES_USER"].every((name) => process.env[name]);
  walk("database", "seed, verify, reopen and live-readonly pass against a local database-storage server", {
    timeout: 600000,
    skip: !postgresConfigured && process.env.CI !== "true" ? "no disposable PostgreSQL service (SQAG_TEST_POSTGRES_*)" : false,
  }, (t) => {
    assert.ok(postgresConfigured, "CI must provide the disposable PostgreSQL service for the database-mode run");
    return runAllProfiles(t, "database");
  });

  // A quote another staff member made opens view only for the walk's login (#209): Pass A reads and
  // downloads it, records it as view only and probes only a quote the login can edit. SQLite keeps the
  // quotes with their owners as live does, without a PostgreSQL service.
  walk("view-only", "Pass A records a quote of another login as view only and probes an editable one", { timeout: 600000 }, async () => {
    const base = await fs.mkdtemp(path.join(os.tmpdir(), "sqag-rehearsal-view-only-"));
    const dirs = Object.fromEntries(["data", "output", "tmp", "logs", "pricing", "results"].map((name) => [name, path.join(base, name)]));
    await Promise.all(Object.values(dirs).map((dir) => fs.mkdir(dir, { recursive: true })));
    const harness = await startHarness(dirs, "sqlite");
    const front = await loggingProxy(harness.origin);
    try {
      const result = async (profile, extra, name, code = 0, login = {}) => {
        const file = path.join(dirs.results, `${name}.json`);
        const outcome = await run(["--profile", profile, "--base-url", front.origin, "--allow-loopback-http", "--result", file, ...extra], login);
        const parsed = JSON.parse(await fs.readFile(file, "utf8"));
        const failed = parsed.steps.filter((entry) => entry.status === "fail").map((entry) => `${entry.name}: ${entry.error}`);
        assert.equal(outcome.code, code, `${name} exit ${outcome.code}: ${failed.join(" | ") || parsed.error || outcome.stderr}`);
        return parsed;
      };
      const seedArgs = (name) => ["--ai-ok", "--ai-ledger", path.join(dirs.results, `${name}-ai-ledger.json`)];
      const own = (await result("seed", seedArgs("admin"), "seed")).seed;
      // The operator seeds quotes of their own on the same app: generated ones are open to the admin, view only.
      const operator = { SQAG_REHEARSAL_LOGIN_EMAIL: "alpha-operator" + "@" + "example.test", SQAG_REHEARSAL_LOGIN_PASSWORD: "synthetic-browser-operator-password" };
      const others = (await result("seed", seedArgs("operator"), "seed-operator", 0, operator)).seed;
      const manifestFile = path.join(dirs.results, "live-cases.json");
      const committed = JSON.parse(await fs.readFile(path.join(root, "deploy", "rehearsal", "live-cases.json"), "utf8"));
      await fs.writeFile(manifestFile, JSON.stringify({
        ...committed,
        approval: { approved: true, approved_at: "2026-11-20", record: "0000000" },
        newest_own_quotes: 0,
        cases: [{ id: others.published_session_id, reasons: ["generated"] }, { id: own.published_session_id, reasons: ["generated"] }],
      }));
      front.log.length = 0;
      await harnessSessionSecret(harness.origin, true);
      const listFile = path.join(dirs.results, "walk-targets.json");
      await fs.writeFile(listFile, JSON.stringify(targetsDocument([others.published_session_id, own.published_session_id], [], copyIdentity({ baseUrl: front.origin }), new Date().toISOString())));
      const passA = await result("live-readonly", ["--manifest", manifestFile, "--download-files", "--live-quotes", listFile, "--click-budget"], "pass-a");
      await harnessSessionSecret(harness.origin, false);
      assert.deepEqual(front.log.filter((line) => !/^(GET|HEAD) /.test(line)), ["POST /login"], "Pass A sent a write to the server");
      const step = (name) => passA.steps.find((entry) => entry.name === name);
      const viewed = step("quote 1 reopens read-only").detail;
      assert.deepEqual([viewed.id, viewed.view_only, viewed.customer_step, viewed.files.xlsx.downloaded], [others.published_session_id, true, undefined, true]);
      assert.equal(step("quote 2 reopens read-only").detail.view_only, undefined);
      assert.deepEqual(step("click budget leaves view-only quotes")?.detail, { view_only: 1 });
      const probed = passA.steps.filter((entry) => /^click budget on quote [0-9]+$/.test(entry.name));
      assert.deepEqual(probed.map((entry) => [entry.status, entry.detail.id]), [["pass", own.published_session_id]]);
      assert.ok(probed[0].detail.samples.length >= 4, JSON.stringify(probed[0].detail.samples));
    } finally {
      front.proxy.close();
      await harness.stop();
      await fs.rm(base, { recursive: true, force: true });
    }
  });
});

test("the picture sent for analysis is the whole drawn booth", async () => {
  // Plain coloured rectangles let the AI answer "nothing to quote" (ERR-2184A95F, the e9d17fa rehearsal), which looked like a fault.
  const { chromium } = await import("playwright");
  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext();
    const { render } = await syntheticImages(context);
    const page = await context.newPage();
    const drawing = await fs.readFile(path.join(root, "scripts", "lib", "live-run-booth.svg"), "utf8");
    // Both pictures at the same small size: how far apart their colours are, on average, out of 255.
    const { width, height, apart } = await page.evaluate(async ([png, svg]) => {
      const pixels = async (source) => {
        const image = Object.assign(new Image(), { src: source });
        await image.decode();
        const canvas = Object.assign(document.createElement("canvas"), { width: 160, height: 112 });
        const drawn = canvas.getContext("2d");
        drawn.drawImage(image, 0, 0, 160, 112);
        return { width: image.naturalWidth, height: image.naturalHeight, data: drawn.getImageData(0, 0, 160, 112).data };
      };
      const sent = await pixels(`data:image/png;base64,${png}`);
      const booth = await pixels(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`);
      const total = sent.data.reduce((sum, value, index) => sum + Math.abs(value - booth.data[index]), 0);
      return { width: sent.width, height: sent.height, apart: total / sent.data.length };
    }, [render.toString("base64"), drawing]);
    assert.deepEqual([width, height], [1600, 1120]);
    assert.ok(apart < 4, `the picture differs from the drawing by ${apart.toFixed(1)}`);
  } finally {
    await browser.close();
  }
});

test("the pricing-reference save waits up to 120 s for AI enrichment", () => {
  // The d07c910 rehearsal's save took about 36 s; the old 30 s limit failed it.
  assert.equal(PRICING_SAVE_TIMEOUT_MS, 120000);
});

test("--file-storage is refused outside a loopback test server", () => {
  const args = ["--profile", "seed", "--base-url", "https://quote-rehearsal.example.test", "--result", "r.json", "--file-storage"];
  assert.throws(() => parseArgs(args, env()), /loopback/);
});

test("every listed walk has its test here", () => {
  assert.deepEqual([...known].sort(), Object.keys(walks).sort());
});
