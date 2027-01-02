// The release's own checks with a 3D file (#447), against the real app on this computer: the rehearsal check's 3D case
// (scripts/rehearsal-check.mjs, profile design-file) and the 3D file of the live feature run (scripts/live-feature-run.mjs), with a stand-in 3D helper and AI (tests/design_file_harness.py). Made-up files only, nothing paid.
// Run: node --test tests/test_rehearsal_design_file.mjs (CI: npm run playwright:rehearsal-check, a leg at a time).
import { spawn, spawnSync } from "node:child_process";
import { once } from "node:events";
import { readFileSync } from "node:fs";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { Readable } from "node:stream";
import test, { describe } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { DesignFile, HELPER_DOWN, MADE_UP_BOOTH, MAX_DESIGN_BYTES, measuredBooth, NOT_SWITCHED_ON, READING_STAGE, readingMs } from "../scripts/lib/design-file.mjs";
import { signIn } from "../scripts/internal-password-browser-test.mjs";
import { CORE_STEPS, PRICES, step } from "../scripts/lib/live-run-steps.mjs";
import { OperatorSteps } from "../scripts/lib/operator-step.mjs";
import { chromium } from "playwright";
import { startForCtrlC } from "./ctrl_c.mjs";
import { ADMIN, ADMIN_ENV, outputOf, STAFF_ENV } from "./live_run_app.mjs";
import { drive } from "./live_run_driver.mjs";
import { analysisLimitMs, parseArgs, UsageError, waitForJob } from "../scripts/rehearsal-check.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const python = process.env.PYTHON || process.env.PYTHON_EXECUTABLE || (process.platform === "win32" ? "python" : "python3");
const env = { ...process.env, SQAG_REHEARSAL_LOGIN_EMAIL: "alpha-admin@example.test", SQAG_REHEARSAL_LOGIN_PASSWORD: "synthetic-browser-admin-password" };
const BLEND = Buffer.concat([Buffer.from("BLENDER-v300"), Buffer.alloc(64)]);
const MINUTE = 60000;

const exists = (file) => fs.access(file).then(() => true, () => false);

test("the limits, the booth's size and the app's words are the app's own", () => {
  const code = `import ast, json, pathlib
from webapp import design_converter, model_intake, server
made = ast.parse(pathlib.Path("tests/blender_helper/make_fixtures.py").read_text(encoding="utf-8"))
parts = next(ast.literal_eval(node.value) for node in made.body if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "PARTS")
print(json.dumps({"ms": design_converter.DEADLINE_SECONDS * 1000, "words": str(model_intake.IntakeRefused("converter_failed").message),
  "stage": server.READING_DESIGN_STAGE, "floor": parts[0][1], "largest": model_intake.STAFF_DESIGN_FORMATS["blend"].max_bytes}))`;
  const asked = spawnSync(python, ["-c", code], { cwd: root, encoding: "utf8", env: { ...process.env, SQAG_DISABLE_DOTENV: "1" } });
  assert.equal(asked.status, 0, asked.stderr);
  const app = JSON.parse(asked.stdout);
  assert.equal(readingMs(readFileSync(path.join(root, "webapp", "design_converter.py"), "utf8")), app.ms);
  assert.equal(HELPER_DOWN, app.words);
  assert.equal(READING_STAGE, app.stage);
  assert.equal(MAX_DESIGN_BYTES, app.largest);
  assert.deepEqual([MADE_UP_BOOTH.width, MADE_UP_BOOTH.depth], app.floor.slice(0, 2));
  assert.throws(() => readingMs("DEADLINE_SECONDS = 9.0\n"), /no longer says/);
});

test("a slow 3D file is waited for as long as the app waits, a slow picture is not", async (t) => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"] });
  const design = new DesignFile(BLEND, 33 * MINUTE);
  // An analysis whose answer comes after so many minutes, with the clock moved on until the wait is over.
  const endsAfter = async (minutes, limitMs) => {
    const polls = [{ status: "running" }];
    const run = { trace: { jobs: [{ type: "draft", status: 202, polls }] } };
    let ended = null;
    const waiting = waitForJob(run, "draft", 0, limitMs).then((job) => { ended = job.status; }, (error) => { ended = error.message; });
    for (let second = 0; ended === null && second < 60 * 60; second += 1) {
      if (second === Math.round(minutes * 60)) polls.push({ status: "completed" });
      t.mock.timers.tick(1000);
      await new Promise((resolve) => setImmediate(resolve));
    }
    await waiting;
    return ended;
  };
  assert.equal(await endsAfter(3.9, analysisLimitMs()), "completed");
  assert.match(await endsAfter(4.1, analysisLimitMs()), /^Timed out waiting for the draft job result/);
  assert.equal(await endsAfter(36, analysisLimitMs(design)), "completed");
  assert.match(await endsAfter(38, analysisLimitMs(design)), /^Timed out waiting for the draft job result/);
});

test("the 3D file is another one each time, and only an uncompressed .blend", () => {
  const design = new DesignFile(BLEND, 1);
  const [one, other] = [design.fresh().buffer, design.fresh().buffer];
  assert.ok(one.subarray(0, BLEND.length).equals(BLEND) && !one.equals(other));
  assert.throws(() => new DesignFile(Buffer.from("glTF"), 1), /not an uncompressed \.blend/);
  assert.throws(() => new DesignFile(Buffer.concat([BLEND, Buffer.alloc(MAX_DESIGN_BYTES - BLEND.length)]), 1), /larger than the app takes/);
});

test("another booth, or none, is no pass", () => {
  assert.deepEqual(measuredBooth({ sizes_used: true, booth: { width: 6.004, depth: 3 } }), { width: 6.004, depth: 3 });
  assert.throws(() => measuredBooth({ sizes_used: true, booth: { width: 3, depth: 6 } }), /says 3 x 6 m/);
  assert.throws(() => measuredBooth({ sizes_used: true, booth: { width: 6, depth: 4 } }), /says 6 x 4 m/);
  for (const model of [undefined, { sizes_used: false, booth: { width: 6, depth: 3 } }, { sizes_used: true, booth: null }]) {
    assert.throws(() => measuredBooth(model), /says no size of it/);
  }
});

test("the 3D case has its own flags, is paid and never runs on live", () => {
  const args = (...more) => ["--base-url", "https://quote-rehearsal.example.test", "--result", "r.json", "--db-guard", "g.json", ...more];
  const paid = ["--ai-ok", "--ai-ledger", "l.json"];
  const refused = (more, words, extra = {}) => assert.throws(() => parseArgs(args(...more), { ...env, ...extra }), (error) => error instanceof UsageError && words.test(error.message));
  refused(["--profile", "design-file", ...paid], /needs --design-file/);
  refused(["--profile", "design-file", "--design-file", "b.blend"], /--ai-ok/);
  refused(["--profile", "reopen", "--seed-file", "s.json", "--helper-off"], /for profile design-file only/);
  refused(["--profile", "seed", ...paid, "--design-file", "b.blend"], /for profile design-file only/);
  refused(["--profile", "design-file", "--design-file", "b.blend", ...paid], /refuses a live host/, { SQAG_REHEARSAL_LIVE_HOSTS: "quote-rehearsal.example.test" });
  assert.equal(parseArgs(args("--profile", "design-file", "--design-file", "b.blend", "--helper-off", ...paid), env).helperOff, true);
});

test("Enter or a file says that the operator is done, the end of the input does not", async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "sqag-operator-"));
  try {
    const steps = (input, limitMs = 20000) => new OperatorSteps(path.join(dir, "r.json"), { input, limitMs, say: () => {} });
    assert.deepEqual(await steps(Readable.from(["\n"])).wait("done", "Do it."), { said_by: "Enter" });
    await assert.rejects(steps(Readable.from([]), 600).wait("done", "Do it."), /^Error: Nobody said within .* that this was done: Do it\./);
    await steps(Readable.from([])).requireUnanswered(["done"]);
    await fs.writeFile(path.join(dir, "r.json.done"), "");
    assert.deepEqual(await steps(Readable.from([])).wait("done", "Do it."), { said_by: "file" });
    await assert.rejects(steps(Readable.from([])).requireUnanswered(["done"]), /from an earlier run/);
  } finally {
    await fs.rm(dir, { recursive: true, force: true });
  }
});

// The app with its stand-in helper and AI, and what a run of the check on it says.
class App {
  static async start() {
    const base = await fs.mkdtemp(path.join(os.tmpdir(), "sqag-design-file-"));
    const dirs = Object.fromEntries(["control", "data", "output", "tmp", "logs", "pricing", "results"].map((name) => [name, path.join(base, name)]));
    await Promise.all(Object.values(dirs).map((dir) => fs.mkdir(dir)));
    const child = spawn(python, [path.join(root, "tests", "design_file_harness.py"), dirs.control, root, dirs.data, dirs.output, dirs.tmp, dirs.logs, dirs.pricing], {
      cwd: root, windowsHide: true, stdio: ["ignore", "pipe", "pipe"], env: { ...process.env, PYTHONUNBUFFERED: "1", SQAG_DISABLE_DOTENV: "1" },
    });
    let stderr = "";
    child.stderr.on("data", (chunk) => { stderr = (stderr + chunk).slice(-4000); });
    const exited = once(child, "exit");
    const [line] = await Promise.race([once(child.stdout, "data"), exited.then(() => { throw new Error(`the app did not start: ${stderr}`); })]);
    await fs.writeFile(path.join(dirs.results, "booth.blend"), BLEND);
    return Object.assign(new App(), { base, dirs, child, exited, origin: String(line).trim() });
  }

  set(name, on) {
    const file = path.join(this.dirs.control, name);
    return on ? fs.writeFile(file, "") : fs.rm(file, { force: true });
  }

  // What reached the helper and the AI since the last look.
  async calls() {
    const file = path.join(this.dirs.control, "calls.txt");
    const words = await fs.readFile(file, "utf8").catch(() => "");
    await fs.rm(file, { force: true });
    return words.split("\n").filter(Boolean);
  }

  // onAsk: what the operator does when the check asks, by the name of the file that stands for Enter.
  // onCall: what the operator does once the helper has a file.
  async check(name, { flags = [], onAsk = {}, onCall = null } = {}) {
    const file = path.join(this.dirs.results, `${name}.json`);
    const { child, ctrlC: press } = startForCtrlC([path.join(root, "scripts", "rehearsal-check.mjs"), "--profile", "design-file", "--design-file", path.join(this.dirs.results, "booth.blend"),
      "--base-url", this.origin, "--allow-loopback-http", "--result", file, "--ai-ok", "--ai-ledger", path.join(this.dirs.results, `${name}-ledger.json`), ...flags], { cwd: root, env });
    let [stdout, stderr, limit] = ["", "", null];
    // One that Ctrl+C does not stop would wait for its operator for an hour.
    const ctrlC = () => {
      press();
      limit = setTimeout(() => child.kill("SIGKILL"), 60000);
    };
    const called = onCall && setInterval(async () => {
      if (!await exists(path.join(this.dirs.control, "calls.txt"))) return;
      clearInterval(called);
      onCall({ ctrlC });
    }, 100);
    const asked = new Set();
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => {
      stderr += chunk;
      for (const [step, act] of Object.entries(onAsk)) {
        if (asked.has(step) || !stderr.includes(`make the file ${file}.${step}`)) continue;
        asked.add(step);
        void act({ enter: () => child.stdin.write("\n"), makeFile: () => fs.writeFile(`${file}.${step}`, ""), ctrlC });
      }
    });
    const [code] = await once(child, "close");
    clearInterval(called);
    clearTimeout(limit);
    const result = await exists(file) ? JSON.parse(await fs.readFile(file, "utf8")) : null;
    const step = (wanted) => result.steps.find((entry) => entry.name === wanted);
    return { code, stderr, result, step, last: stdout.trim() ? JSON.parse(stdout.trim().split("\n").at(-1)) : null, asked: [...asked],
      failed: result?.steps.filter((entry) => entry.status === "fail").map((entry) => `${entry.name}: ${entry.error}`).join(" | ") || result?.error || stderr };
  }

  // Signed in as the admin: saves the one price list a live feature run finds here, and the page file the app serves.
  async readyForLiveRun() {
    const browser = await chromium.launch();
    try {
      const page = await browser.newPage();
      await signIn(page, this.origin, ADMIN.email, ADMIN.password);
      const items = PRICES.map(([section, description, unit, cost, markup]) => ({ section, description, unit_hint: unit, internal_cost: cost, markup_multiplier: markup }));
      const session = await (await page.request.get(`${this.origin}/api/session`)).json();
      const saved = await page.request.post(`${this.origin}/api/settings/pricing-references`, { headers: { [session.csrf_header]: session.csrf_token, Origin: this.origin }, data: { id: "planted-list", label: "Planted price list", tax: { label: "GST", rate: 0.09 }, currency: "SGD", items } });
      assert.equal(saved.status(), 200);
      this.pageFile = path.join(this.dirs.results, "app.js");
      await fs.writeFile(this.pageFile, await (await page.request.get(`${this.origin}/static/app.js`)).body());
    } finally {
      await browser.close();
    }
  }

  // The live feature run with the steps of these lines alone.
  async liveRun(lines, settings = {}, { more = [], ...parts } = {}) {
    const work = await fs.mkdtemp(path.join(this.dirs.results, "live-"));
    const printed = [];
    const given = { command: "run", baseUrl: this.origin, work, address: `198.51.100.${this.runs = (this.runs ?? 0) + 1}`, env: { ...ADMIN_ENV, ...STAFF_ENV },
      page: this.pageFile, designFile: path.join(this.dirs.results, "booth.blend"), ...settings };
    const code = await drive(given, (line) => printed.push(line), { ...parts, coreSteps: [...CORE_STEPS.filter(({ lines: own }) => own.some((line) => lines.includes(line))), ...more] });
    return { code, printed: printed.join("\n"), ...outputOf(given) };
  }

  async close() {
    if (this.child.exitCode === null) this.child.kill("SIGTERM");
    await this.exited;
    await fs.rm(this.base, { recursive: true, force: true });
  }
}

async function onApp(checks) {
  const app = await App.start();
  try {
    await checks(app);
  } finally {
    await app.close();
  }
}

// Starts the paid analysis of the run's quote and does not wait for it, as a run that is stopped there.
const startAndLeave = step("admin", "AN-03", "Start an analysis and leave it", async (kit, { page }) => {
  await page.locator("#sideNextButton").click();
  await page.locator("#analysisConfirmModal.is-open").waitFor();
  const taken = page.waitForResponse((answer) => answer.request().method() === "POST" && new URL(answer.url()).pathname === "/api/jobs");
  await page.locator("#analysisConfirmStartButton").click();
  kit.have.draft = null;
  return { status: (await taken).status() };
});

// Each on an app of its own, side by side: a quote after a run's first waits a minute for the app's own limit on saves.
describe("the check on the app", { concurrency: true }, () => {
  test("a .blend is refused unpaid with the helper off, and analysed with it on", { timeout: 600000 }, () => onApp(async (app) => {
    // The page of today takes no .blend: said, and no pass.
    await app.set("no-3d-upload", true);
    const without = await app.check("without");
    assert.equal(without.code, 3, without.failed);
    assert.deepEqual([without.result.result, without.last.not_tested], ["not_tested", [NOT_SWITCHED_ON]]);
    assert.deepEqual(await app.calls(), []);
    await app.set("no-3d-upload", false);

    const run = await app.check("helper-off", { flags: ["--helper-off"], onAsk: {
      "helper-stopped": async ({ makeFile }) => { await app.set("helper-stopped", true); await makeFile(); },
      "helper-started": async ({ enter }) => { await app.set("helper-stopped", false); enter(); },
    } });
    assert.equal(run.code, 0, run.failed);
    assert.deepEqual(run.result.steps.map((entry) => entry.name).slice(-6), ["pricing reference", "operator stops the 3D helper", "3D file refused without the helper",
      "AI image analysis without the helper", "operator starts the 3D helper", "AI analysis of a 3D file"]);
    const { basis_sections: sections, ...facts } = run.step("AI analysis of a 3D file").detail;
    assert.ok(sections > 0);
    // The picture beside it got its own 4 minutes, in a run that also has a 3D file.
    assert.deepEqual(facts, { ai_usd: 0.06, wait_limit_s: 37 * 60, booth: { width: 6, depth: 3 } });
    assert.equal(run.step("AI image analysis without the helper").detail.wait_limit_s, 4 * 60);
    // The pricing reference counts at its fixed amount, as in the seed.
    assert.deepEqual(run.result.ai_budget.entries.map((entry) => [entry.label, entry.usd]), [["pricing reference enrichment", 0.1], ["AI analysis of a 3D file", 0],
      ["AI image analysis", 0.06], ["AI analysis of a 3D file", 0.06]]);
    assert.deepEqual([run.last.helper_left_off, run.last.not_tested], [undefined, undefined]);
    assert.deepEqual(await app.calls(), ["ai", "helper", "ai"], "the refused analysis reached the AI, or the last one never reached the helper");
  }));

  test("the 3D case of every release asks the operator nothing, and one that Ctrl+C stops says what is left", { timeout: 300000 }, () => onApp(async (app) => {
    const nobody = { "helper-stopped": () => {}, "helper-started": () => {} };
    const plain = await app.check("plain", { onAsk: nobody });
    assert.equal(plain.code, 0, plain.failed);
    assert.deepEqual([plain.result.result, plain.asked, await app.calls()], ["pass", [], ["helper", "ai"]]);
    assert.deepEqual(plain.step("AI analysis of a 3D file").detail.booth, { width: 6, depth: 3 });

    // While it waits for the operator, who may have stopped the helper by then.
    const waiting = await app.check("waiting", { flags: ["--helper-off"], onAsk: { "helper-stopped": ({ ctrlC }) => ctrlC() } });
    assert.deepEqual([waiting.code, waiting.result?.result, waiting.last?.helper_left_off], [1, "fail", true], waiting.failed);
    assert.equal(waiting.step("operator stops the 3D helper").error, "stopped by hand");
    assert.match(waiting.stderr, /may still be stopped/);
    assert.deepEqual([waiting.result.ai_budget.within_cap, await app.calls()], [true, []], "it went on after Ctrl+C");

    // While the app reads the file: the analysis goes on there and its cost is not known here, so no more may be paid.
    await app.set("helper-busy", true);
    const reading = await app.check("reading", { onCall: ({ ctrlC }) => ctrlC() });
    await app.set("helper-busy", false);
    assert.deepEqual([reading.code, reading.step("AI analysis of a 3D file").error, reading.last.helper_left_off], [1, "stopped by hand", undefined], reading.failed);
    const ledger = JSON.parse(await fs.readFile(path.join(app.dirs.results, "reading-ledger.json"), "utf8"));
    assert.deepEqual([reading.result.ai_budget.within_cap, ledger.entries.map((entry) => entry.usd)], [false, [null]]);
  }));

  test("a helper that was not stopped fails the check, which names it as still to be started", { timeout: 300000 }, () => onApp(async (app) => {
    const flags = ["--helper-off"];
    const stillOn = await app.check("still-on", { flags, onAsk: { "helper-stopped": ({ makeFile }) => makeFile() } });
    assert.equal(stillOn.code, 1);
    assert.match(stillOn.step("3D file refused without the helper").error, /the helper still answered/);
    assert.deepEqual([stillOn.last.helper_left_off, stillOn.asked], [true, ["helper-stopped"]]);
    assert.match(stillOn.stderr, /may still be stopped/);
    assert.deepEqual(await app.calls(), ["helper", "ai"]);
    // The file of that run would now answer for a step nobody did.
    const stale = await app.check("still-on", { flags });
    assert.equal(stale.code, 2);
    assert.match(stale.stderr, /from an earlier run/);
    assert.deepEqual(await app.calls(), []);
    // The app keeps what it read of a file. The check's next file is another one, so the stopped helper shows. A second Enter
    // at the first question also answers the last one: the check must still say that nobody started the helper.
    await app.set("helper-stopped", true);
    const twice = await app.check("twice", { flags, onAsk: { "helper-stopped": ({ enter }) => { enter(); setTimeout(enter, 1000); } } });
    assert.equal(twice.code, 1);
    assert.equal(twice.step("operator starts the 3D helper").status, "pass");
    assert.deepEqual([twice.result.app_said, twice.step("AI analysis of a 3D file").status, twice.last.helper_left_off], [HELPER_DOWN, "fail", true]);
    assert.match(twice.stderr, /may still be stopped/);
    assert.deepEqual(await app.calls(), ["ai"]);
  }));

  test("the live feature run sends the .blend with its first quotes and takes it away again", { timeout: 300000 }, () => onApp(async (app) => {
    await app.readyForLiveRun();
    const lines = ["UP-02", "AN-02", "AN-03"];
    const sent = await app.liveRun(lines);
    assert.equal(sent.code, 0, sent.printed);
    for (const role of ["A", "S"]) assert.deepEqual([sent.row("UP-02", role).result, sent.row("UP-02", role).steps[0].saw.files], ["PASS", 5], sent.printed);
    const { said_reading: saidReading, booth } = sent.row("AN-03", "A").steps[0].saw;
    assert.deepEqual([saidReading, booth, sent.result.not_tested], [true, { width: 6, depth: 3 }, []]);
    // One paid analysis, as without the 3D file, and only the admin's.
    assert.deepEqual(sent.result.ai.entries.map((entry) => [entry.label, entry.usd]), [["draft", 0.06]]);
    assert.deepEqual(await app.calls(), ["helper", "ai"]);
    // By the run's own delete steps or its clean-up.
    const gone = ({ sent: writes, clean_up: cleanUp }) => [cleanUp.ok, writes["DELETE /api/quote-sessions/:id"], cleanUp.left, cleanUp.still_there, cleanUp.missing_by_this_run];
    assert.deepEqual(gone(sent.result), [true, 2, [], [], []]);

    // The helper does not answer: a fault that says so, unpaid, and the quotes go all the same.
    await app.set("helper-stopped", true);
    const down = await app.liveRun(lines);
    assert.equal(down.code, 1);
    assert.match(down.row("AN-03", "A").steps[0].reason, /3D helper did not answer/);
    assert.deepEqual([down.result.ai.spent_usd, gone(down.result), await app.calls()], [0, [true, 2, [], [], []], []]);

    // The page takes a .blend, but the release names no helper: nothing is sent, and the report says so.
    const unnamed = await app.liveRun(["UP-02"], { helperOn: false });
    assert.equal(unnamed.code, 0, unnamed.printed);
    for (const role of ["A", "S"]) {
      const { result, steps: [{ saw, not_covered: left }] } = unnamed.row("UP-02", role);
      assert.deepEqual([result, saw.files, left.startsWith(NOT_SWITCHED_ON)], ["PART", 4, true]);
    }
    assert.ok(unnamed.printed.includes(NOT_SWITCHED_ON));
    assert.deepEqual(await app.calls(), []);

    // An OK without paid AI: the file is sent, nothing ever reads it, and the report says that too.
    await app.set("helper-stopped", false);
    const unpaid = await app.liveRun(lines, { cap: 0 });
    assert.equal(unpaid.code, 0, unpaid.printed);
    const [words, ...others] = unpaid.result.not_tested;
    assert.match(words, /^3D upload not tested: /);
    assert.deepEqual([others, unpaid.printed.includes(words), unpaid.row("AN-03", "A").result], [[], true, "NOT RUN"]);
    for (const role of ["A", "S"]) assert.deepEqual([unpaid.row("UP-02", role).result, unpaid.row("UP-02", role).steps[0].not_covered], ["PART", words]);
    assert.deepEqual(await app.calls(), []);
  }));

  test("the live run's AI ledger waits for the cost of a 3D analysis for as long as the app may read the file", { timeout: 300000 }, () => onApp(async (app) => {
    await app.readyForLiveRun();
    await app.set("helper-busy", true);
    // The ledger asks every two seconds. Here that time passes at once, until the helper answers after six of those minutes.
    let waited = 0;
    const wait = async (ms) => {
      if (ms === 2000 && (waited += ms) === 6 * MINUTE) await app.set("helper-busy", false);
      await new Promise((resolve) => setTimeout(resolve, ms !== 2000 ? ms : waited < 6 * MINUTE ? 10 : 500));
    };
    const run = await app.liveRun(["UP-02"], {}, { wait, more: [startAndLeave] });
    assert.ok(waited >= 6 * MINUTE, run.printed);
    assert.deepEqual([run.result.ai.within_cap, run.result.ai.entries.map((entry) => [entry.label, entry.usd])], [true, [["draft", 0.06]]], run.printed);
    assert.equal(run.result.clean_up.ok, true);
  }));
});
