// scripts/live-feature-run.mjs against the app itself, on this machine with made-up data: a whole run. After it, what staff
// had before is the same, byte for byte. tests/test_live_feature_run_stops.mjs has the runs that are stopped or refused.
// Run: node --test tests/test_live_feature_run_app.mjs (CI job "Validate app: rehearsal check").
import assert from "node:assert/strict";
import childProcess, { execFileSync } from "node:child_process";
import fs from "node:fs";
import { syncBuiltinESMExports } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { NOT_SWITCHED_ON } from "../scripts/lib/design-file.mjs";
import { RUN_FILES } from "../scripts/live-feature-run.mjs";
import { ADMIN, assertNothingPrivate, CUSTOMER, outputOf, StaffsApp } from "./live_run_app.mjs";
import { drive } from "./live_run_driver.mjs";

// What a run where nothing goes wrong proves of the checklist, by role: whole lines, and lines of which the run says what is left.
const BOTH = "SI-01 SI-02 SI-03 SI-07 CU-01 CU-07 QC-02 QB-06 QB-10 OUT-02 OUT-03 OUT-04 OUT-05 OUT-06 OUT-07 OUT-09 XP-01 XP-02 XP-08 RO-03 DB-02 RU-03 RU-05 RU-07 RU-08";
const BOTH_IN_PART = "UP-02 QC-03 QB-09 OUT-01 XP-03 XP-06 RO-02 DB-09 DB-11 DB-12 DB-13 RU-02 RU-04";
const PROVED = {
  A: { PASS: `${BOTH} QT-07 AN-02 QB-02 DB-15 PR-08 RE-03 RE-02 DB-01 DB-05 DB-06`, PART: `${BOTH_IN_PART} PR-03 PR-04 PR-09 PR-11 QT-02 QT-08 AN-03 AN-05 AN-06 XP-05` },
  S: { PASS: BOTH, PART: `${BOTH_IN_PART} PR-02 QC-04` },
};
// This machine makes its PDF with Excel where CI and live use LibreOffice, whose fonts XP-06 expects.
const pdfByExcel = process.platform === "win32";
const ONLY_WITH_LIBREOFFICE = /^(XP-0[26]|RU-0[234]|DB-15)/;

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
  const from = (file) => JSON.stringify(new URL(file, import.meta.url).href);
  fs.writeFileSync(steps, `import { CORE_STEPS } from ${from("../scripts/lib/live-run-steps.mjs")};
  import { saysOf } from ${from("live_run_app.mjs")};
  import fs from "node:fs";
  export default ({ step }) => [step("admin", "DB-05", "Staff's quote on a Dashboard with a fault", (kit, app) => saysOf(CORE_STEPS.find(({ seat, lines }) => seat === "admin" && lines.includes("DB-02")), kit, app, {
    maker: () => { dashboardSessionCreatorText = () => ${JSON.stringify(ADMIN.email)}; },
    list: () => { document.querySelector("#dashboardSessionsList [data-quote-session-id]").remove(); },
  })), step("admin", "RE-02", "Re gives another answer than the one asked for: the step is not run, and Re is closed with the line as it was", async (kit, app) => {
    const said = [];
    for (const reply of [{ question: "TEST: which site?" }, { text: "Project management fee and site coordination", tag: null, quantity: null, unit: "lot" }]) {
      fs.writeFileSync(${JSON.stringify(path.join(app.run.runRoot, "basis-chat-reply.json"))}, JSON.stringify(reply));
      await app.openQuote(kit.have.quote);
      const before = await app.rows();
      await CORE_STEPS.find(({ lines }) => lines.includes("RE-03")).run(kit, app).then(() => said.push("nothing"), (error) => said.push(error.constructor.name + ": " + error.message));
      said.push((await app.page.locator("#basisChatOverlay").isHidden()) && JSON.stringify(await app.rows()) === JSON.stringify(before));
    }
    return { said };
  }), step("admin", "DB-06", "A PDF that the server refuses ends its step at once", async (kit, app) => {
    // The copy has no PDF yet.
    await app.openQuote(kit.have.copies[0]);
    await app.page.evaluate(() => {
      const real = window.fetch;
      window.fetch = async (address, options) => (options?.method === "POST" && String(address).endsWith("/api/jobs") ? new Response('{"status":"blocked","errors":["Too many requests."]}', { status: 429, headers: { "content-type": "application/json" } }) : real(address, options));
    });
    const started = Date.now();
    const said = await CORE_STEPS.find(({ lines }) => lines.includes("XP-02")).run(kit, app).catch((error) => error.message);
    return { said, soon: Date.now() - started < 90000 };
  }), step("admin", "DB-01", "The run's quote is on the Dashboard", async (kit, app) => {
    await app.home();
    await app.card(kit.have.quote).waitFor();
    return { listed: 1 };
  }), step("admin", "DB-03", "Fails with a customer's words in its message", async (kit, app) => {
    throw new Error("planted.person@example.com ${ADMIN.password}\\n  - locator resolved to <p>${CUSTOMER}</p>");
  })];\n`);
  const designFile = path.join(app.work, "booth.blend");
  fs.writeFileSync(designFile, "BLENDER-v300 made up");
  const settings = app.settings({ steps, designFile });
  // What the made-up AI answers in Re.
  fs.writeFileSync(path.join(app.run.runRoot, "basis-chat-reply.json"), JSON.stringify({ text: "Project management fee and site coordination", tag: null, quantity: null, unit: null }));
  const printed = [];
  const usedFiles = watchFiles(t);
  const started = performance.now();
  const [timed, waited] = [[], []];
  const note = (line) => timed.push(`${((performance.now() - started) / 1000).toFixed(1)} s  ${line}`);
  const code = await drive(settings, (line) => { printed.push(line); note(line); }, { wait: (ms) => { waited.push(ms); note(`waits ${ms} ms`); return new Promise((resolve) => setTimeout(resolve, ms)); } });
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
  assert.deepEqual(row("RE-02", "A").steps[0].saw, { said: ["NotRun: the AI asked a question back", true, "NotRun: the AI proposed another change than the one asked for", true] });
  assert.deepEqual(row("DB-06", "A").steps[0].saw, { said: "the app made no PDF", soon: true });
  assert.deepEqual(row("DB-05", "A").steps[0].saw, { maker: "the Dashboard does not say who made the quote", list: "an admin's Dashboard does not list every quote" });
  assert.deepEqual(result.waited_out, [], "the run went over the request limit by its own saves");
  // A whole minute is waited only after the app refused something. The wait before a step that saves is shorter.
  assert.deepEqual(waited.filter((ms) => ms >= 61000), [], "the run went over a request limit, such as that of the sign-in form");
  // The quote had every kind of line a real one has. Of its ten, the booth's size needs no decision; the last row was deleted.
  const { saw } = row("AN-03", "A").steps[0];
  const { prices_typed: typed } = row("OUT-03", "A").steps[0].saw;
  const { rows, priced_later: later } = row("XP-01", "A").steps[0].saw;
  assert.deepEqual([saw.lines, saw.undecided, rows, typed, later], [10, 9, 8, 1, 2]);
  assert.deepEqual([result.stopped, result.errors, result.refused, result.extra_steps.sha256.length], [null, [], [], 64]);
  assert.equal(result.ai.within_cap, true);
  // The page of this version takes no 3D file: said for both sign-ins and at the end, never a silent pass (#447).
  for (const role of ["A", "S"]) assert.match(row("UP-02", role).steps[0].not_covered, new RegExp(`^${NOT_SWITCHED_ON}`));
  assert.deepEqual([result.not_tested.length, printed.includes(`${result.not_tested[0]}.`)], [1, true]);
  assert.deepEqual(fs.readdirSync(path.join(settings.work, "ledgers")), ["ok-12345.jsonl"], "the ledger is the OK's, not the run's");
  // What can change a result must be as it is in the release. The driver reads the page file in place of git.
  assert.deepEqual(used.filter((file) => !RUN_FILES.includes(file) && file !== "webapp/static/app.js"), []);
  for (const file of ["docs/internal-uat.md", "scripts/lib/live-run-booth.svg", "scripts/read_quote_files.py", "webapp/design_converter.py"]) assert.ok(used.includes(file), `${file} was not seen, so this check sees too little`);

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
  for (const line of timed) t.diagnostic(line);
});
