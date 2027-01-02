// scripts/live-feature-run.mjs against the app itself, on this machine with made-up data: a run stopped half way and cleaned
// up twice, a run without the staff sign-in whose extra steps meet the request limit, a lost answer and a staff quote, and
// runs that cannot take their items away themselves, or cannot say how they went.
// After each one, what staff had before is the same, byte for byte.
// Run: node --test tests/test_live_feature_run_stops.mjs (CI job "Validate app: rehearsal check").
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { startForCtrlC } from "./ctrl_c.mjs";
import { ADMIN_ENV, assertNothingPrivate, CUSTOMER, linesSoFar, outputOf, STAFF_ENV, StaffsApp, stopWhen } from "./live_run_app.mjs";
import { drive } from "./live_run_driver.mjs";
import { CORE_STEPS, step } from "../scripts/lib/live-run-steps.mjs";

// Stands in front of the app, as a gateway does on live: it passes everything on, and answers 502 in place of the app's
// own answer to the first request "lose" picks. The app has then done what it was asked, and the run never hears. A request
// "limit" picks never reaches the app: it is answered 429, as over the request limit. One "down" picks is answered 502,
// or the status it gives, without the app. What "adds" gives is put at the end of the app's page file, which is then another version's.
async function gateway(baseUrl, { lose = () => false, limit = () => false, down = () => false, adds = () => "" }) {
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
    const away = down(request);
    if (away) {
      request.resume();
      response.writeHead(away === true ? 502 : away, { "content-type": "text/html" });
      return response.end("<h1>Bad gateway</h1>");
    }
    const other = request.url.split("?")[0] === "/static/app.js" && adds();
    if (other) delete request.headers["accept-encoding"];
    const door = `http://${request.headers.host}`;
    const headers = Object.fromEntries(Object.entries(request.headers).map(([name, value]) => [name, String(value).replaceAll(door, baseUrl)]));
    const onward = http.request({ hostname, port, path: request.url, method: request.method, headers: { ...headers, host } }, (answer) => {
      if (!lost && lose(request)) {
        lost = `${request.method} ${request.url} ${answer.statusCode}`;
        answer.resume();
        response.writeHead(502, { "content-type": "text/html" });
        return response.end("<h1>Bad gateway</h1>");
      }
      if (other && answer.statusCode === 200) {
        const { "content-length": _, ...rest } = answer.headers;
        response.writeHead(200, rest);
        answer.on("data", (part) => response.write(part)).on("end", () => response.end(`\n${other}\n`));
        return answer;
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

test("a run's list is read from its first moment on, and a run whose wait fails is stopped all the same", async (t) => {
  const work = fs.mkdtempSync(path.join(os.tmpdir(), "sqag-run-list-"));
  t.after(() => fs.rmSync(work, { recursive: true, force: true }));
  const logs = path.join(work, "live-run");
  assert.deepEqual(linesSoFar(logs), [], "no folder of runs yet");
  fs.mkdirSync(logs);
  assert.deepEqual(linesSoFar(logs), [], "no run yet");
  fs.mkdirSync(path.join(logs, "20261230-0a0b0c0d"));
  assert.deepEqual(linesSoFar(logs), [], "the run's folder is there before its list");
  fs.writeFileSync(path.join(logs, "20261230-0a0b0c0d", "items.jsonl"), "one\ntwo\n");
  assert.deepEqual(linesSoFar(logs), ["one", "two", ""]);

  const child = spawn(process.execPath, ["-e", "setTimeout(() => {}, 10000)"], { stdio: "ignore", windowsHide: true });
  await assert.rejects(stopWhen(child, () => { throw new Error("the list cannot be read"); }, 5000), /the list cannot be read/);
  assert.equal(child.signalCode, "SIGKILL", "the run still goes on beside the next test");
});

test("a run that hangs is stopped when the wait for it is over, before the test's own time is", { timeout: 60000 }, async (t) => {
  const child = spawn(process.execPath, ["-e", "setInterval(() => {}, 1000)"], { stdio: "ignore", windowsHide: true });
  t.after(() => child.kill("SIGKILL"));
  await assert.rejects(stopWhen(child, () => false, 500), /not reached in 0\.5 s/);
  assert.equal(child.signalCode, "SIGKILL", "the run still goes on beside the next test");
});

const STOPPED_RUN_TEST_MS = 200000;
// Leaves the test time to fail by itself.
const STOP_WAIT_MS = STOPPED_RUN_TEST_MS - 50000;
const app = await StaffsApp.start();
test.after(() => app.close());

// What a stopped run has on the screen to clean up with: the list file its command names, once the words beside it are all
// there. A person may have nothing else when the window is back at its prompt.
function cleanLineIn(printed) {
  const [, list] = printed.match(/node scripts\/live-feature-run\.mjs clean --run "([^"]+)" --allow-loopback-http/) ?? [];
  assert.ok(list, `no clean command in: ${printed}`);
  assert.match(printed, /still on the app/);
  assert.match(printed, /how many lines pass/);
  return path.resolve(list);
}

// The one sentence for items that may still be there, with the whole line that takes them away: once, and the last thing on
// the screen.
const LEFT = "Clean-up is not complete";
function saysLeftLast(printed, out) {
  const list = path.join(out, "items.jsonl");
  const last = printed.at(-1);
  assert.equal(last, `${LEFT}: what run ${path.basename(out)} made is still on the app, or may be. Run this, started as the run was: node scripts/live-feature-run.mjs clean --run "${path.relative(process.cwd(), list)}" --allow-loopback-http`, printed.join("\n"));
  assert.equal(printed.join("\n").split(LEFT).length, 2, `said twice: ${printed.join("\n")}`);
  return path.resolve(last.match(/--run "([^"]+)"/)[1]);
}
// The steps up to the run's first quote. After them a template and a quote of the run are on the app.
const UP_TO_A_QUOTE = CORE_STEPS.slice(0, 1 + CORE_STEPS.findIndex(({ seat, lines }) => seat !== "staff" && lines.includes("UP-02")));
const isFirstQuote = (line) => /^(PASS|PART) +UP-02 .*\(admin/.test(line);
const COUNTED = /^FAIL: \d+ lines pass, /;

test("live gets another version during the run: the screen ends with what is left and the line that takes it away, and so does a clean-up that breaks off", { timeout: 200000 }, async (t) => {
  const before = await app.everything();
  let newer = true;
  let cutAfterDelete = false;
  let deletes = 0;
  const front = await gateway(app.run.server.baseUrl, { adds: () => newer && "// another version", down: ({ method }) => cutAfterDelete && (method === "DELETE" ? (deletes += 1) > 1 : deletes > 0) });
  t.after(front.close);

  // Another version from the start: nothing was made, so nothing is said to be left.
  const never = [];
  assert.equal(await drive(app.settings({ cap: 0, baseUrl: front.baseUrl }), (line) => never.push(line), { coreSteps: [] }), 1);
  assert.ok(never.includes("The run stopped: the admin sign-in is another version of the app than the release"), never.join("\n"));
  assert.ok(COUNTED.test(never.at(-1)) && !never.join("\n").includes(LEFT), never.join("\n"));

  newer = false;
  const settings = app.settings({ cap: 0, baseUrl: front.baseUrl });
  const again = step("admin", "DB-01", "Signs in once more in another browser", async (kit) => { await kit.signIn("admin"); });
  const printed = [];
  assert.equal(await drive(settings, (line) => { printed.push(line); newer ||= isFirstQuote(line); }, { coreSteps: [...UP_TO_A_QUOTE, again] }), 1);
  const { out, result } = outputOf(settings);
  assert.deepEqual([result.stopped, result.clean_up.ok], ["the admin sign-in is another version of the app than the release", false]);
  const list = saysLeftLast(printed, out);
  assert.match(printed.at(-2), COUNTED);
  const during = await app.everything();
  assert.equal(during["admin quote ids"].length, before["admin quote ids"].length + 1, "the run left its quote");
  assertNothingPrivate(out, settings, printed);

  const clean = async (more = {}) => {
    const said = [];
    const code = await drive(app.again(settings, { command: "clean", list, ...more }), (line) => said.push(line));
    return { code, said };
  };
  // Broken off before it took anything away: the admin sign-in given is a staff one.
  const refused = await clean({ env: Object.fromEntries(Object.keys(ADMIN_ENV).map((name, at) => [name, Object.values(STAFF_ENV)[at]])) });
  assert.deepEqual([refused.code, refused.said.at(-2)], [1, "FAIL: the admin sign-in is another role than the one in the OK"], refused.said.join("\n"));
  saysLeftLast(refused.said, out);
  // Broken off half way: the app is gone after the first delete.
  cutAfterDelete = true;
  const half = await clean();
  assert.deepEqual([half.code, half.said.at(-2)], [1, "FAIL: something of the run is left, or could not be checked."], half.said.join("\n"));
  saysLeftLast(half.said, out);
  cutAfterDelete = false;
  const whole = await clean();
  assert.deepEqual([whole.code, whole.said.at(-1)], [0, "PASS: 1 items taken away, nothing of the run is left."], whole.said.join("\n"));
  assert.ok(!whole.said.join("\n").includes(LEFT), whole.said.join("\n"));
  assert.deepEqual(await app.everything(), before, "something of the run is left");
});

test("the run's own clean-up breaks off half way: the screen ends with what is left and the line that takes it away", { timeout: 200000 }, async (t) => {
  const before = await app.everything();
  let deletes = 0;
  let back = false;
  const front = await gateway(app.run.server.baseUrl, { down: ({ method }) => !back && (method === "DELETE" ? (deletes += 1) > 1 : deletes > 0) });
  t.after(front.close);
  const settings = app.settings({ cap: 0, baseUrl: front.baseUrl });
  const printed = [];
  const code = await drive(settings, (line) => {
    printed.push(line);
    // Stopped by hand there, so that the first delete is the clean-up's.
    if (isFirstQuote(line)) process.listeners("SIGINT").at(-1)();
    // The clean-up has given up by then, and the run still signs out.
    back ||= line.startsWith("Left behind: ");
  }, { coreSteps: UP_TO_A_QUOTE });
  const { out, result } = outputOf(settings);
  assert.deepEqual([code, result.stopped, result.clean_up.ok, result.clean_up.removed?.length, result.clean_up.left?.length], [1, "stopped by hand", false, 1, 1], printed.join("\n"));
  const list = saysLeftLast(printed, out);
  assert.match(printed.at(-2), COUNTED);
  const said = [];
  assert.equal(await drive(app.again(settings, { command: "clean", list }), (line) => said.push(line)), 0, said.join("\n"));
  assert.deepEqual(await app.everything(), before, "something of the run is left");
});

// A step that saves a quote of the run as its page does, and says what the app answered.
const savesQuote = (headers = {}) => step("admin", "DB-04", "Saves a quote", async (kit, page) => {
  await page.home();
  return page.page.evaluate(async (headers) => {
    const id = "quote-" + "d".repeat(24);
    const session = await (await fetch("/api/session")).json();
    const { status } = await fetch("/api/quote-sessions", { method: "POST", headers: { "content-type": "application/json", [session.csrf_header]: session.csrf_token, ...headers },
      body: JSON.stringify({ expected_draft_version: "", quote_session: { session_id: id, draft_state: { quoteSessionId: id, workflowStage: "customer" } } }) });
    return { status };
  }, headers);
});
// What else happens while the run is at work.
const meanwhile = (what) => step("admin", "DB-01", "Something happens meanwhile", async () => { await what(); });
const cleanUpOf = async (settings, out) => {
  const said = [];
  const code = await drive(app.again(settings, { command: "clean", list: path.join(out, "items.jsonl") }), (line) => said.push(line), { wait: soon });
  return { code, said };
};
// None of these runs meets the request limit, and no save of theirs comes late.
const soon = (ms) => new Promise((resolve) => setTimeout(resolve, Math.min(ms, 500)));

test("the app is gone before the run made anything: the run fails and says why, and not that something is left", { timeout: 200000 }, async (t) => {
  const before = await app.everything();
  let off = false;
  const front = await gateway(app.run.server.baseUrl, { down: () => off });
  t.after(front.close);
  const settings = app.settings({ cap: 0, baseUrl: front.baseUrl });
  const printed = [];
  const code = await drive(settings, (line) => {
    printed.push(line);
    // The clean-up has given up by then, and the run still signs out.
    if (line.startsWith("The app could not be looked through after the clean-up: ")) off = false;
  }, { coreSteps: [meanwhile(() => { off = true; })], wait: soon });
  const { result } = outputOf(settings);
  assert.deepEqual([code, result.clean_up.ok, result.clean_up.left, Boolean(result.clean_up.not_checked)], [1, false, [], true], printed.join("\n"));
  assert.ok(COUNTED.test(printed.at(-1)) && !printed.join("\n").includes(LEFT), printed.join("\n"));
  assert.ok(printed.includes(`The app could not be looked through after the clean-up: ${result.clean_up.not_checked}.`), printed.join("\n"));
  assert.deepEqual(await app.everything(), before);
});

test("a person sets another default template during the run: a line of its own says so, the run is no pass, and nothing is said to be left", { timeout: 200000 }, async (t) => {
  const before = await app.everything();
  const setDefault = async (id) => assert.equal((await app.run.api(app.pages.admin, "POST", "/api/settings/quote-templates/default", { template_id: id })).status, 200);
  const was = JSON.parse(before.templates).default_template_id;
  assert.notEqual(was, "standard");
  t.after(() => setDefault(was));
  const settings = app.settings({ cap: 0 });
  const printed = [];
  const code = await drive(settings, (line) => printed.push(line), { coreSteps: [savesQuote(), meanwhile(() => setDefault("standard"))], wait: soon });
  const { out, result } = outputOf(settings);
  const line = `The workspace's default template was ${was} before the run, and is standard now. The run did not set it: it never may. Ask the admins who did.`;
  assert.equal(printed.filter((text) => text === line).length, 1, printed.join("\n"));
  assert.deepEqual([code, result.result, result.counts.fail, result.clean_up.ok, result.clean_up.removed.length, result.clean_up.default_template_same, result.clean_up.default_template_now], [1, "fail", 0, true, 1, false, "standard"], printed.join("\n"));
  assert.ok(COUNTED.test(printed.at(-1)) && !printed.join("\n").includes(LEFT), printed.join("\n"));
  // The clean command only says whether something of the run is left.
  const { code: cleaned, said } = await cleanUpOf(settings, out);
  assert.deepEqual([cleaned, said], [0, [line, "PASS: 0 items taken away, nothing of the run is left."]]);
  assertNothingPrivate(out, settings, [...printed, ...said]);
  await setDefault(was);
  assert.deepEqual(await app.everything(), before, "something of the run is left");
});

test("faults of the app beside another default template: the screen names them too, by kind and number only", { timeout: 200000 }, async (t) => {
  const before = await app.everything();
  const setDefault = async (id) => assert.equal((await app.run.api(app.pages.admin, "POST", "/api/settings/quote-templates/default", { template_id: id })).status, 200);
  const was = JSON.parse(before.templates).default_template_id;
  t.after(() => setDefault(was));
  const front = await gateway(app.run.server.baseUrl, { down: ({ headers }) => headers["x-fault"] === "1" });
  t.after(front.close);
  // Neither fails its step. What a page throws can hold any text, and Playwright then gives that as the error's name.
  const faults = step("admin", "DB-04", "The app has faults that fail no step", async (kit, page) => {
    await page.home();
    await page.page.evaluate(async (customer) => {
      for (const thrown of [new TypeError("x"), `${customer}: x`]) setTimeout(() => { throw thrown; });
      await fetch("/api/session", { headers: { "x-fault": "1" } });
    }, CUSTOMER);
    await setDefault("standard");
  });
  const settings = app.settings({ cap: 0, baseUrl: front.baseUrl });
  const printed = [];
  const code = await drive(settings, (line) => printed.push(line), { coreSteps: [faults], wait: soon });
  const { out, result } = outputOf(settings);
  assert.deepEqual([code, result.result, result.stopped, result.notices, result.counts.fail, result.clean_up.default_template_same, result.errors.length], [1, "fail", null, [], 0, false, 3], printed.join("\n"));
  const named = printed.find((line) => line.startsWith("The app had faults")) ?? "";
  assert.match(named, /^The app had faults, and each is a failure of its own: /, printed.join("\n"));
  assert.ok(named.includes("an error in its page (2 times)") && named.includes("the server answered 502 (once)"), named);
  assert.ok(named.endsWith(` See errors in ${path.relative(process.cwd(), path.join(out, "result.json"))}`), named);
  assert.ok(!printed.join("\n").includes(CUSTOMER), named);
});

// One write that the run's guard refuses, sent by the page beside what it is there for.
const REFUSED_WRITE = 'fetch("/api/quote-sessions/not-there/share", { method: "POST", body: "{}" }).catch(() => {});';
const REFUSED = /^refused POST [^:]+: ./;

test("the guard stops the run while every step ends well: the screen, result.json and lines.md say so, with the same reason", { timeout: 200000 }, async (t) => {
  const before = await app.everything();
  const inStep = step("admin", "DB-04", "A write is refused behind a step that ends well", async (kit, page) => { await page.home(); await page.page.evaluate(REFUSED_WRITE); return { page: "Dashboard" }; });
  // In a step, and on the page of the last Logout, when the clean-up is over.
  for (const atLogout of [false, true]) {
    let cleaned = false;
    const front = await gateway(app.run.server.baseUrl, { down: ({ method }) => { cleaned ||= method === "DELETE"; return false; }, adds: () => atLogout && cleaned && REFUSED_WRITE });
    t.after(front.close);
    const settings = app.settings({ cap: 0, baseUrl: front.baseUrl, env: { ...ADMIN_ENV } });
    const printed = [];
    const code = await drive(settings, (line) => printed.push(line), { coreSteps: atLogout ? [savesQuote()] : [savesQuote(), inStep], wait: soon });
    const { out, result } = outputOf(settings);
    assert.match(result.stopped ?? "", REFUSED, printed.join("\n"));
    assert.deepEqual([code, result.result, result.errors, result.counts.fail, result.clean_up.ok, result.clean_up.removed.length], [1, "fail", [], 0, true, 1], printed.join("\n"));
    const why = `The run stopped: ${result.stopped}`;
    assert.equal(printed.filter((line) => line === why).length, 1, printed.join("\n"));
    assert.equal(fs.readFileSync(path.join(out, "lines.md"), "utf8").split("\n")[0], why);
    assert.ok(COUNTED.test(printed.at(-1)), printed.join("\n"));
    assertNothingPrivate(out, settings, printed);
    assert.deepEqual(await app.everything(), before, "something of the run is left");
  }
});

test("faults of the app after the last step, in the clean-up and at the last Logout: each is in errors, the screen names it, and the run is no pass", { timeout: 200000 }, async (t) => {
  const before = await app.everything();
  // None fails a step: the clean-up's second delete does it, and the page of Logout goes on without its news.
  let deletes = 0;
  const front = await gateway(app.run.server.baseUrl, {
    down: ({ method, url }) => (method === "DELETE" ? (deletes += 1) === 1 && 503 : deletes > 0 && url.startsWith("/api/whats-new")),
    adds: () => deletes > 0 && 'setTimeout(() => { throw new TypeError("x"); });',
  });
  t.after(front.close);
  const settings = app.settings({ cap: 0, baseUrl: front.baseUrl, env: { ...ADMIN_ENV } });
  const printed = [];
  const code = await drive(settings, (line) => printed.push(line), { coreSteps: [savesQuote()], wait: soon });
  const { out, result } = outputOf(settings);
  assert.deepEqual([[...new Set(result.errors)].sort(), code, result.result], [["page error TypeError", "the server answered 502", "the server answered 503"], 1, "fail"], printed.join("\n"));
  assert.deepEqual([result.stopped, result.notices, result.counts.fail, result.clean_up.ok, result.clean_up.removed.length], [null, [], 0, true, 1], printed.join("\n"));
  const line = printed.find((text) => text.startsWith("The app had faults")) ?? "";
  for (const words of ["an error in its page (", "the server answered 502 (", "the server answered 503 (once)"]) assert.ok(line.includes(words), printed.join("\n"));
  assert.ok(line.endsWith(` See errors in ${path.relative(process.cwd(), path.join(out, "result.json"))}`), line);
  assert.deepEqual(await app.everything(), before, "something of the run is left");
});

test("a save that was never answered: the run and every clean-up after it end with the sentence, since it may still appear", { timeout: 200000 }, async (t) => {
  const before = await app.everything();
  const front = await gateway(app.run.server.baseUrl, { down: ({ headers }) => headers["x-no-answer"] === "1" });
  t.after(front.close);
  const settings = app.settings({ cap: 0, baseUrl: front.baseUrl });
  const printed = [];
  await drive(settings, (line) => printed.push(line), { coreSteps: [savesQuote({ "x-no-answer": "1" })], wait: soon });
  const { out, result, row } = outputOf(settings);
  assert.deepEqual([row("DB-04", "A").steps[0].saw, result.clean_up.ok, result.clean_up.left, result.clean_up.not_seen.length], [{ status: 502 }, true, [], 1], printed.join("\n"));
  saysLeftLast(printed, out);
  const { code, said } = await cleanUpOf(settings, out);
  assert.deepEqual([code, said.at(-2)], [0, "PASS: 0 items taken away, nothing else of the run is there now, but 1 may still appear."], said.join("\n"));
  saysLeftLast(said, out);
  assert.deepEqual(await app.everything(), before);
});

test("the result cannot be written: the run says that it ran, and ends with the line that takes its items away when some are left", { timeout: 200000 }, async (t) => {
  const before = await app.everything();
  let off = false;
  const front = await gateway(app.run.server.baseUrl, { down: () => off });
  t.after(front.close);
  for (const isLeft of [true, false]) {
    const settings = app.settings({ cap: 0, baseUrl: front.baseUrl });
    const logs = path.join(settings.work, "live-run");
    // A folder is where the file must go: the result's only, or that of both files.
    const block = meanwhile(() => { for (const name of isLeft ? ["result.json"] : ["result.json", "lines.md"]) fs.mkdirSync(path.join(logs, fs.readdirSync(logs)[0], name)); off = isLeft; });
    const printed = [];
    const code = await drive(settings, (line) => { printed.push(line); if (line.startsWith("Left behind: ")) off = false; }, { coreSteps: [savesQuote(), block], wait: soon });
    const out = path.join(logs, fs.readdirSync(logs)[0]);
    assert.equal(code, 1, printed.join("\n"));
    assert.ok(!printed.join("\n").includes("Not started"), printed.join("\n"));
    const counted = printed.findIndex((line) => COUNTED.test(line));
    const where = path.relative(process.cwd(), out);
    const lines = path.join(where, "lines.md");
    // The app was away during the clean-up of the first one: that is named too, and not as in a file that is not there.
    if (isLeft) assert.match(printed[counted - 1], /^The app had faults, and each is a failure of its own: the server answered 502 \((once|\d+ times)\)\.$/);
    assert.equal(printed[counted - (isLeft ? 2 : 1)], `The run did run, but its result could not be written in ${where} (EISDIR). ${isLeft ? "Only lines.md is there: the rest is on this screen and nowhere else." : "What is on this screen is all there is of it."}`, printed.join("\n"));
    assert.equal(printed[counted].endsWith(` not run. See ${lines}`), isLeft, "it names a file that is not there, or not the one that is");
    if (isLeft) assert.match(fs.readFileSync(lines, "utf8"), /DB-04/);
    if (isLeft) {
      saysLeftLast(printed, out);
      const { code: cleaned, said } = await cleanUpOf(settings, out);
      assert.deepEqual([cleaned, said], [0, ["PASS: 1 items taken away, nothing of the run is left."]]);
    } else assert.ok(counted === printed.length - 1 && !printed.join("\n").includes(LEFT), printed.join("\n"));
    assert.deepEqual(await app.everything(), before, "something of the run is left");
  }
});

test("stopped half way: cleaning up twice takes away the run's items only", { timeout: STOPPED_RUN_TEST_MS }, async () => {
  const before = await app.everything();
  const settings = app.settings();
  const file = path.join(settings.work, "settings.json");
  fs.writeFileSync(file, JSON.stringify(settings));
  const child = spawn(process.execPath, [path.join(path.dirname(fileURLToPath(import.meta.url)), "live_run_driver.mjs"), file], { stdio: ["ignore", "pipe", "ignore"], windowsHide: true });
  let screen = "";
  child.stdout.setEncoding("utf8").on("data", (text) => { screen += text; });
  const logs = path.join(settings.work, "live-run");
  const list = () => cleanLineIn(screen);
  // The moment the first company profile is listed: its request is only just leaving, and one of each other kind is already there.
  await stopWhen(child, () => linesSoFar(logs).some((line) => /"planned"/.test(line) && /"kind":"profile"/.test(line)), STOP_WAIT_MS);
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
  assert.deepEqual(results[0].removed.map(({ kind }) => kind).filter((kind) => kind !== "profile").sort(), ["price_list", "quote", "quote", "template"], "the first clean-up takes away one of each kind and the staff quote");
  assert.deepEqual([results[1].removed, results[1].left, results[1].not_seen_any_more], [[], [], [{ kind: "quote", id: gone }]]);
  assert.ok(!Object.keys(results[1].sent).some((route) => route.startsWith("DELETE")), "the second clean-up has nothing to delete");
  const after = await app.everything();
  for (const [what, was] of Object.entries(before)) {
    if (what === `quote ${gone}`) continue;
    assert.deepEqual(after[what], / quote ids$/.test(what) ? was.filter((id) => id !== gone) : was, `${what} is not as it was`);
  }
});

test("Ctrl+C half way: the run ends by its own clean-up, and nothing of it is left", { timeout: STOPPED_RUN_TEST_MS }, async () => {
  const before = await app.everything();
  const settings = app.settings();
  const file = path.join(settings.work, "settings.json");
  fs.writeFileSync(file, JSON.stringify(settings));
  const { child, ctrlC } = startForCtrlC([path.join(path.dirname(fileURLToPath(import.meta.url)), "live_run_driver.mjs"), file], {});
  let screen = "";
  child.stdout.setEncoding("utf8").on("data", (text) => { screen += text; });
  child.stderr.resume();
  const logs = path.join(settings.work, "live-run");
  // Its first quote is there, beside its price list.
  const quoteMade = () => {
    const lines = linesSoFar(logs);
    const planned = lines.findIndex((line) => /"planned"/.test(line) && /"kind":"quote"/.test(line));
    return planned >= 0 && lines.slice(planned).some((line) => /"made"/.test(line));
  };
  await stopWhen(child, quoteMade, STOP_WAIT_MS / 2, ctrlC);
  assert.deepEqual(await app.everything(), before, "something of the stopped run is left");
  assert.equal(child.exitCode, 1);
  const { result } = outputOf(settings);
  assert.deepEqual([result.stopped, result.result, result.clean_up.ok, result.clean_up.left], ["stopped by hand", "fail", true, []]);
  assert.ok(result.clean_up.removed.some(({ kind }) => kind === "quote"), "there was no quote to take away");
  assert.ok(!screen.includes(LEFT), screen);
  // Something else can end the run right after the press, as toolkit env run does on Windows: what it says at once must do then.
  const said = screen.split("\n").find((line) => line.startsWith("Stopped by hand."));
  assert.equal(cleanLineIn(said), path.join(logs, fs.readdirSync(logs)[0], "items.jsonl"));
});

test("Ctrl+C while the run signs in: it ends as stopped by hand, and the clean line was there before anything was made", { timeout: STOPPED_RUN_TEST_MS }, async () => {
  const before = await app.everything();
  const settings = app.settings();
  const printed = [];
  const code = await drive(settings, (line) => {
    printed.push(line);
    // The run's own answer to the signal, and not the test runner's.
    if (/^(PASS|PART) /.test(line) && !printed.some((text) => text.startsWith("Stopped by hand."))) process.listeners("SIGINT").at(-1)();
  });
  const { out, result } = outputOf(settings);
  assert.deepEqual([code, result.result, result.stopped, result.clean_up.ok, result.clean_up.removed], [1, "fail", "stopped by hand", true, []]);
  assert.ok(printed.includes("The run stopped: stopped by hand"), printed.join("\n"));
  const made = printed.findIndex((line) => /^(PASS|PART|FAIL|NOT RUN) /.test(line));
  const first = printed.slice(0, made).join("\n");
  assert.equal(cleanLineIn(first), path.join(out, "items.jsonl"));
  for (const name of Object.keys(settings.env)) assert.ok(first.includes(name), `the clean line needs ${name}, and nothing says so`);
  assertNothingPrivate(out, settings, printed);
  assert.deepEqual(await app.everything(), before);
});

test("no staff sign-in, no paid AI, a save over the request limit, one answered 502, and steps that go for a staff quote: refused, stopped, cleaned up", { timeout: 200000 }, async () => {
  const before = await app.everything();
  const [, real] = app.quotes.at(-1);
  const steps = path.join(app.work, "bad-steps.mjs");
  const remove = `{ method: "DELETE", headers: { [session.csrf_header]: session.csrf_token } }`;
  const from = (file) => JSON.stringify(new URL(file, import.meta.url).href);
  fs.writeFileSync(steps, `import { CORE_STEPS } from ${from("../scripts/lib/live-run-steps.mjs")};
  import { saysOf } from ${from("live_run_app.mjs")};
  let tries = 0;
  export default ({ step }) => [step("admin", "CU-03", "A new quote on a page with a fault", async (kit, app) => {
    const stepOf = (line) => CORE_STEPS.find(({ seat, lines }) => seat === "admin" && lines.includes(line));
    const said = await saysOf(stepOf("UP-02"), kit, app, {
      "UP-02": () => { const real = renderFiles; renderFiles = () => { real(); document.querySelectorAll("#fileList strong").forEach((name) => { name.textContent = ""; }); }; },
      "CU-01": () => { selectedPricingReferenceTaxText = () => "GST 0%"; },
    });
    // Customer opens after Confirm: the quote gets a line of its own, with no AI, and is confirmed.
    await stepOf("UP-02").run(kit, app);
    kit.have.decided = await app.giveBasis([{ id: "test-line", section: "Furniture", text: "TEST literature stand", quantity: 2, unit: "nos" }]);
    await app.tickAll();
    await app.confirmBasis({ toOutput: false });
    await app.page.evaluate(() => { const real = collectQuoteDetails; collectQuoteDetails = () => ({ ...real(), quote_date: "" }); });
    said["CU-07"] = await stepOf("CU-07").run(kit, app).then(() => "nothing", (error) => error.message.split(":")[0]);
    return said;
  }), step("admin", "DB-06", "Its first try is over the request limit, so the page's own save is refused twice and its box opens", async (kit, app) => {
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
    return { tries };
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
  // Each fault of the page fails the line it is a fault of.
  assert.deepEqual(row("CU-03", "A").steps[0].saw, { "UP-02": "not every file is listed by its name with a remove button", "CU-01": "Reference basis does not show the price list's currency and tax", "CU-07": "the Customer step is not saved on the server" }, printed.join("\n"));
  // A step that ends with that box open is no pass, whatever it saw.
  assert.deepEqual([row("DB-10", "A").steps[0].reason, row("DB-05", "A").result, result.notices], ['a box of the app is open at its end: "Quote not saved"', "PASS", ["Quote not saved"]], printed.join("\n"));
  // The box a first try ends with is that try's, not the next step's: after the wait of the request limit the step is done
  // again, and its box is named on its own. The one above is what fails the run.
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

test("the OK's AI ledger can no longer be read: the run stops, says so, and still takes its items away", { timeout: 200000 }, async () => {
  const before = await app.everything();
  const settings = app.settings();
  const printed = [];
  let made = 0;
  const code = await drive(settings, (line) => {
    printed.push(line);
    // The run's first quote is there, and nothing has been paid for on it yet.
    if (/^PART +UP-02 .*\(admin/.test(line)) { fs.appendFileSync(path.join(settings.work, "ledgers", "ok-12345.jsonl"), "junk\n"); made += 1; }
  });
  assert.equal(made, 1);
  assert.deepEqual(await app.everything(), before, "something of the run is left");
  assert.equal(code, 1, "a run that started never says it did not");
  const { result } = outputOf(settings);
  assert.match(result.stopped, /the AI ledger of this OK cannot be read/);
  assert.deepEqual([result.clean_up.ok, result.clean_up.left, result.ai], [true, [], { within_cap: false, not_read: "the AI ledger of this OK cannot be read" }]);
});

test("the AI ledger breaks after the last paid step, on a full list of templates: all is taken away, the run is no pass, and clean says so too", { timeout: 200000 }, async (t) => {
  t.after(await app.fillTemplates());
  const before = await app.everything();
  // Less than any paid step may cost, so none runs and the run is short. The OK still has its ledger.
  const settings = app.settings({ cap: 0.2, env: ADMIN_ENV });
  const printed = [];
  let made = 0;
  const code = await drive(settings, (line) => {
    printed.push(line);
    // The first step after the last one that asks the ledger.
    if (/^PART +DB-12 .*\(admin/.test(line)) { fs.appendFileSync(path.join(settings.work, "ledgers", "ok-12345.jsonl"), "junk\n"); made += 1; }
  });
  assert.equal(made, 1, printed.join("\n"));
  assert.deepEqual(await app.everything(), before, "something of the run is left");
  const { out, result, row } = outputOf(settings);
  // Nobody can save one more template there. That is no fault of the app, and none of the lines that need one.
  assert.deepEqual(row("QT-02", "A").steps, [{ step: "Copy the Standard template; a name is needed", result: "NOT RUN", reason: "the workspace's list of quote templates is full (10 saved, 10 allowed), so Make a copy is off" }]);
  assert.deepEqual([code, result.result, result.stopped, result.counts.fail, result.clean_up.ok, result.ai.not_read], [1, "fail", null, 0, true, "the AI ledger of this OK cannot be read"], printed.join("\n"));
  assert.ok(printed.includes("Paid AI: the AI ledger of this OK cannot be read. No more paid AI may run under this OK."), "the run does not say why it is no pass");
  // Clean only says whether something is left. It names the ledger beside that.
  const said = [];
  assert.equal(await drive(app.again(settings, { command: "clean", list: path.join(out, "items.jsonl") }), (line) => said.push(line)), 0, said.join("\n"));
  assert.ok(said.some((line) => line.startsWith("AI ledger: the AI ledger of this OK cannot be read.")), said.join("\n"));
});
