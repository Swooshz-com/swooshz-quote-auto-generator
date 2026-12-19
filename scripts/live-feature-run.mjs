#!/usr/bin/env node
// Runs the feature checklist (docs/internal-uat.md) on live, or on the copy of live, with made-up items only, and takes
// every one of them away again. docs/internal-uat-coolify-deploy.md, steps 8.2 and 8.6, say when and with whose OK.
//
//   node scripts/live-feature-run.mjs run --ok <OK file> [--steps <file>] [--db-guard <record>]
//   node scripts/live-feature-run.mjs clean --run <list file>
//
// run    needs the owner's OK file and its recorded comment (scripts/lib/live-run-ok.mjs). --steps adds a release's own
//        steps: a module whose default export takes { step, must, NotRun } and returns a list of steps.
//        --db-guard is needed on the copy of live, as for scripts/rehearsal-check.mjs.
// clean  takes away what an earlier run left, from its list file. It needs no OK and can be run again.
//
// Sign-ins come from the environment only. The admin sign-in is the owner's saved one; the staff one is the test staff
// sign-in. Without the staff sign-in the staff lines are NOT RUN. Everything is written under _logs/live-run/<tag>/.
// Exit code: 0 all well, 1 something failed or is left behind, 2 the run did not start.
import { createHash, randomBytes } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { stripVTControlCharacters } from "node:util";
import { signIn } from "./internal-password-browser-test.mjs";
import { loadBudget } from "./lib/ai-budget.mjs";
import { RunAi } from "./lib/live-run-ai.mjs";
import { LiveRunBrowser } from "./lib/live-run-browser.mjs";
import { Checklist } from "./lib/live-run-checklist.mjs";
import { CleanUp, listAll } from "./lib/live-run-clean-up.mjs";
import { LiveRunGuard } from "./lib/live-run-guard.mjs";
import { RunItems } from "./lib/live-run-items.mjs";
import { readRecordedComment, ReleaseFiles, ReleaseOk } from "./lib/live-run-ok.mjs";
import { AppPage, must } from "./lib/live-run-page.mjs";
import { CORE_STEPS, DELETE_STEPS, NotRun, SIGN_OUT_STEPS, SIGNED_IN_STEPS, SIGNED_OUT_STEPS, step, StepKit } from "./lib/live-run-steps.mjs";
import { loginNames, readDbGuard, scrub, UsageError } from "./rehearsal-check.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const CHECKLIST = path.join(root, "docs", "internal-uat.md");
const LOOPBACK = new Set(["127.0.0.1", "localhost", "[::1]"]);
const RATE_LIMIT_MS = 61000;
const STAFF_LIVE = { email: "SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_EMAIL", password: "SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_PASSWORD" };
const STAFF_REHEARSAL = { email: "SQAG_REHEARSAL_STAFF_LOGIN_EMAIL", password: "SQAG_REHEARSAL_STAFF_LOGIN_PASSWORD" };
// Read from git before a run: none of these may differ from the release, or from what was merged since.
// This is every script the run loads.
export const RUN_FILES = ["scripts/live-feature-run.mjs", "scripts/internal-password-browser-test.mjs", "scripts/rehearsal-check.mjs", "scripts/synthetic-browser-boundary.mjs",
  ...["ai-budget", "artifact-checks", "basis-click-probe", "live-cases", "quote-flow-steps", "synthetic-quote-run"].map((name) => `scripts/lib/${name}.mjs`),
  ...["ai", "browser", "checklist", "clean-up", "guard", "items", "ok", "page", "steps"].map((name) => `scripts/lib/live-run-${name}.mjs`)];
const FLAGS = { run: ["--ok", "--steps", "--db-guard"], clean: ["--run"] };

export function parseArgs(argv, env = process.env) {
  const secrets = Object.entries(env).filter(([name, value]) => /^(SWOOSHZ_SQAG|SQAG_REHEARSAL)_.*LOGIN_(EMAIL|PASSWORD)$/.test(name) && value.length >= 4).map(([, value]) => value);
  if (argv.some((arg) => secrets.some((secret) => arg.includes(secret)))) throw new UsageError("a credential was passed as an argument; credentials come from the environment only");
  const [command, ...rest] = argv;
  if (!Object.hasOwn(FLAGS, command)) throw new UsageError("say run or clean");
  const options = { command, allowLoopbackHttp: false };
  for (let at = 0; at < rest.length; at += 1) {
    if (rest[at] === "--allow-loopback-http") options.allowLoopbackHttp = true;
    else if (FLAGS[command].includes(rest[at]) && rest[at + 1] && !rest[at + 1].startsWith("--")) {
      options[rest[at].slice(2).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = rest[at += 1];
    } else throw new UsageError("an argument is unknown, or has no value (not shown)");
  }
  const needed = command === "run" ? "ok" : "run";
  if (!options[needed]) throw new UsageError(`${command} needs --${needed}`);
  return options;
}

// The host comes from the OK or the list file, never from an argument.
function addressOf(host, { allowLoopbackHttp }) {
  const loopback = LOOPBACK.has(new URL(`https://${host}`).hostname);
  if (allowLoopbackHttp && !loopback) throw new UsageError("--allow-loopback-http is only for a test server on this machine");
  return `${allowLoopbackHttp ? "http" : "https"}://${host}`;
}

// The sign-ins for this host. Taken out of the environment, so nothing started later inherits them.
function takeLogins(env, baseUrl) {
  const names = { admin: loginNames("live-readonly", baseUrl), staff: new URL(baseUrl).hostname.includes("rehearsal") ? STAFF_REHEARSAL : STAFF_LIVE };
  const logins = {};
  for (const [seat, { email, password }] of Object.entries(names)) {
    if (env[email] && env[password]) logins[seat] = { email: env[email], password: env[password] };
    else if (env[email] || env[password]) throw new UsageError(`set both ${email} and ${password}, or neither`);
  }
  if (!logins.admin) throw new UsageError(`set ${names.admin.email} and ${names.admin.password}`);
  for (const { email, password } of [...Object.values(names), STAFF_LIVE, STAFF_REHEARSAL, loginNames("live-readonly", "https://live.invalid")]) {
    delete env[email];
    delete env[password];
  }
  return { logins, staffMissing: logins.staff ? "" : `the test staff sign-in is not set up (${names.staff.email})` };
}

// What may be written of a message: no sign-in and no page text. The first line only, and for a wait that ended the
// control it waited for.
export function withoutPrivate(value, logins) {
  const [first, ...rest] = stripVTControlCharacters(String(value?.message ?? value)).split("\n");
  let text = [first, rest.find((line) => /^\s*- waiting for (locator|getBy)/.test(line))?.trim()].filter(Boolean).join(" ");
  for (const { email, password } of logins) text = text.replaceAll(password, "<password>").replaceAll(email, "<email>");
  return scrub(text);
}

// One run or one clean-up: the browser, the signed-in pages and what is written about them.
class LiveFeatureRun {
  #logins;

  constructor({ guard, items, ai, browser, out, logins, staffMissing, wait, print }) {
    Object.assign(this, { guard, items, ai, browser, out, staffMissing, wait, print });
    this.#logins = logins;
    this.windows = {};
    this.pages = [];
  }

  say(value) { return withoutPrivate(value, Object.values(this.#logins)); }

  async openPage(seat) {
    const app = await AppPage.open(await this.browser.open(seat), this.out);
    this.pages.push(app);
    return app;
  }

  // Signs in, then has the guard check who that is before the window may write.
  async enter(app) {
    const { email, password } = this.#logins[app.window.record.seat.name];
    for (let attempt = 1; ; attempt += 1) {
      app.limited = false;
      try {
        await signIn(app.page, app.window.baseUrl, email, password);
        break;
      } catch {
        if (!app.limited || attempt === 2) throw new Error(`the ${app.window.record.seat.name} sign-in did not work`);
        await this.wait(RATE_LIMIT_MS);
      }
    }
    await this.guard.checkSignIn(app.window.record);
    return app;
  }

  async signIn(seat) { return this.enter(await this.openPage(seat)); }

  async takeAway() {
    for (const { window } of this.pages) for (const page of window.context.pages()) await page.close().catch(() => {});
    await this.guard.startCleanUp();
    const cleanUp = new CleanUp({ guard: this.guard, items: this.items, windows: this.windows, wait: this.wait });
    await cleanUp.run();
    const check = await cleanUp.check().catch((error) => ({ not_checked: this.say(error) }));
    this.guard.end();
    const left = cleanUp.left.map((item) => ({ ...item, reason: this.say(item.reason) }));
    const ok = !left.length && !check.not_checked && !check.missing_by_this_run.length && !check.still_there.length && check.default_template_same;
    for (const item of left) this.print(`Left behind: ${item.kind.replace("_", " ")} ${item.name ?? item.id} (${item.reason})`);
    if (!ok) this.print("Clean-up is not complete. Run it again with the clean command.");
    return { ok, removed: cleanUp.removed, left, ...check };
  }
}

// The steps, in order, and their results.
class StepRunner {
  constructor({ live, kit, checklist }) {
    Object.assign(this, { live, kit, checklist });
  }

  async all(steps) {
    for (const item of steps) for (const seat of item.seat === "each" ? ["admin", "staff"] : [item.seat]) await this.one(item, seat);
  }

  async one(item, seat, app = this.kit.seats[seat]) {
    const { live, checklist } = this;
    const notRun = (reason) => checklist.record(item, seat, { result: "NOT RUN", reason });
    if (!app) return notRun(live.staffMissing);
    if (this.#stopped) return notRun(`the run had stopped: ${live.say(this.#stopped)}`);
    if (item.usd && !live.ai.fits(item.usd)) return notRun(live.ai.budget ? "its paid AI calls would not fit under the cap" : "the OK allows no paid AI");
    const started = Date.now();
    for (let attempt = 1; ; attempt += 1) {
      app.limited = false;
      try {
        const saw = await item.run(this.kit, app);
        const seconds = Math.round((Date.now() - started) / 1000);
        live.print(`PASS     ${item.lines.join(" ")} (${seat}, ${seconds} s)  ${item.name}`);
        return checklist.record(item, seat, { result: "PASS", seconds, ...(saw ? { saw } : {}) });
      } catch (error) {
        if (error instanceof NotRun) {
          live.print(`NOT RUN  ${item.lines.join(" ")} (${seat})  ${item.name}: ${live.say(error)}`);
          return notRun(live.say(error));
        }
        if (app.limited && attempt === 1 && !this.#stopped) {
          await live.wait(RATE_LIMIT_MS);
          continue;
        }
        const reason = live.say(this.#stopped ?? error);
        live.print(`FAIL     ${item.lines.join(" ")} (${seat})  ${item.name}: ${reason}`);
        checklist.record(item, seat, { result: "FAIL", reason });
        return this.#recover(app);
      }
    }
  }

  // Once the run has ended, only signing out is left, whatever stopped it.
  get #stopped() { return this.live.guard.state === "ENDED" ? null : this.live.guard.stopReason; }

  // The next step starts from the run's quote, as the failed one would have left it.
  async #recover(app) {
    const { have } = this.kit;
    const id = app === this.kit.admin ? have.quote ?? have.draft : have.staffQuote;
    if (!this.#stopped && this.live.guard.state !== "ENDED" && id) await app.openQuote(id).catch(() => {});
  }
}

async function extraSteps(file) {
  if (!file) return { steps: [], used: null };
  const full = path.resolve(file);
  const make = (await import(pathToFileURL(full).href)).default;
  if (typeof make !== "function") throw new UsageError("--steps has no default export that makes steps");
  const sha256 = createHash("sha256").update(await fs.readFile(full)).digest("hex");
  return { steps: make({ step, must, NotRun }), used: { file: path.basename(full), sha256 } };
}

async function start({ guard, chromium, ...rest }) {
  const browser = await LiveRunBrowser.launch(chromium, guard);
  return new LiveFeatureRun({ guard, browser, ...rest });
}

const seatsOf = (logins) => Object.fromEntries(Object.entries(logins).map(([seat, { email }]) => [seat, { email }]));

async function run(options, { env, readComment, releaseFiles, chromium, logs, wait, print }) {
  const ok = await ReleaseOk.read(options.ok, { readComment });
  const baseUrl = addressOf(ok.host, options);
  const copy = new URL(baseUrl).hostname.includes("rehearsal");
  if (copy && !options.dbGuard) throw new UsageError("the copy of live needs --db-guard, the record that its database is not live's");
  const dbGuard = copy ? await readDbGuard(options.dbGuard, baseUrl) : null;
  const reviewed = await releaseFiles.requireReviewed(ok.release, RUN_FILES);
  const appHash = await releaseFiles.appHash(ok.release);
  const checklist = await Checklist.read(CHECKLIST);
  const extra = await extraSteps(options.steps);
  checklist.requireKnown([...SIGNED_OUT_STEPS, ...SIGNED_IN_STEPS, ...CORE_STEPS, ...extra.steps, ...DELETE_STEPS, ...SIGN_OUT_STEPS]);
  const { logins, staffMissing } = takeLogins(env, baseUrl);

  const tag = `${new Date().toISOString().slice(0, 10).replaceAll("-", "")}-${randomBytes(4).toString("hex")}`;
  const out = path.join(logs, tag);
  const list = path.join(out, "items.jsonl");
  const items = RunItems.create(list, { tag, host: ok.host, release: ok.release });
  const ledger = path.join(out, "ai-ledger.json");
  const ai = new RunAi({ ok, budget: ok.paidAi ? await loadBudget(ledger, { ok: true, capUsd: ok.aiCapUsd }) : null, file: ledger, wait });
  const guard = new LiveRunGuard({ baseUrl, ok, items, ai, seats: seatsOf(logins), appHash });
  const result = { schema: "sqag-live-run/v1", tag, host: ok.host, release: ok.release, ok_record: ok.record, run_files_as_in: reviewed, extra_steps: extra.used, db_guard: dbGuard, started_at: new Date().toISOString() };
  print(`Run ${tag} on ${ok.host}. If it stops half way: node scripts/live-feature-run.mjs clean --run ${path.relative(process.cwd(), list)}`);
  if (staffMissing) print(`Staff lines will be NOT RUN: ${staffMissing}.`);

  const live = await start({ guard, chromium, items, ai, out, logins, staffMissing, wait, print });
  const interrupt = () => guard.stop("stopped by hand");
  process.once("SIGINT", interrupt);
  try {
    const kit = new StepKit({ name: items.name, tag, sent: (route) => guard.sent[route] ?? 0, signIn: (seat) => live.signIn(seat) });
    const steps = new StepRunner({ live, kit, checklist });
    for (const seat of ["admin", "staff"]) {
      const app = logins[seat] ? await live.openPage(seat) : null;
      for (const item of SIGNED_OUT_STEPS) await steps.one(item, seat, app);
      if (!app) continue;
      await live.enter(app);
      live.windows[seat] = app.window;
      kit.seats[seat] = app;
    }
    const before = await listAll(live.windows);
    items.saveBefore(before.ids, before.defaultTemplate);
    guard.start();
    await steps.all([...SIGNED_IN_STEPS, ...CORE_STEPS, ...extra.steps, ...DELETE_STEPS]);
    result.errors = live.pages.flatMap((app) => app.errors);
    result.stopped = guard.stopReason && live.say(guard.stopReason);
    result.clean_up = await live.takeAway();
    for (const [seat, app] of Object.entries(kit.seats)) {
      const page = await AppPage.open(app.window, out);
      for (const item of SIGN_OUT_STEPS) await steps.one(item, seat, page);
    }
    if (staffMissing) for (const item of SIGN_OUT_STEPS) await steps.one(item, "staff", null);
  } catch (error) {
    result.stopped ??= live.say(error);
    print(`The run stopped: ${result.stopped}`);
    // Nothing was made before the list of earlier items was saved, so there is nothing to take away then.
    if (items.before && !result.clean_up) result.clean_up = await live.takeAway().catch((cause) => ({ ok: false, not_done: live.say(cause) }));
  } finally {
    process.off("SIGINT", interrupt);
    await live.browser.close();
    items.close();
  }
  result.stopped ??= guard.stopReason && live.say(guard.stopReason);
  const lines = checklist.results(staffMissing);
  const count = (wanted) => lines.filter((row) => row.result === wanted).length;
  Object.assign(result, {
    counts: { lines: checklist.lines.size, rows: lines.length, pass: count("PASS"), fail: count("FAIL"), not_run: count("NOT RUN") },
    ai: ai.budget?.summary() ?? { cap_usd: 0, spent_usd: 0 }, sent: guard.sent, refused: guard.refused.map((entry) => ({ ...entry, reason: live.say(entry.reason) })),
    finished_at: new Date().toISOString(),
  });
  const passed = !result.stopped && !result.errors?.length && result.clean_up?.ok === true && !result.counts.fail;
  await fs.writeFile(path.join(out, "result.json"), JSON.stringify({ result: passed ? "pass" : "fail", ...result, lines }, null, 2) + "\n");
  await fs.writeFile(path.join(out, "lines.md"), Checklist.table(lines));
  print(`${passed ? "PASS" : "FAIL"}: ${result.counts.pass} pass, ${result.counts.fail} fail, ${result.counts.not_run} not run. See ${path.relative(process.cwd(), path.join(out, "lines.md"))}`);
  return passed ? 0 : 1;
}

async function clean(options, { env, releaseFiles, chromium, wait, print }) {
  const items = RunItems.open(options.run);
  try {
    const { host, release } = items.header;
    const baseUrl = addressOf(host, options);
    await releaseFiles.requireReviewed(release, RUN_FILES);
    if (!items.before) {
      print("That run stopped before it made anything: there is nothing to take away.");
      return 0;
    }
    const { logins, staffMissing } = takeLogins(env, baseUrl);
    const ok = { host, paidAi: false, highQuality: false, aiCapUsd: 0, ends: 0 };
    const ai = new RunAi({ ok, wait });
    const guard = new LiveRunGuard({ baseUrl, ok, items, ai, seats: seatsOf(logins), appHash: null });
    const live = await start({ guard, chromium, items, ai, out: path.dirname(path.resolve(options.run)), logins, staffMissing, wait, print });
    try {
      for (const seat of Object.keys(logins)) live.windows[seat] = (await live.signIn(seat)).window;
      const done = await live.takeAway();
      await fs.writeFile(path.join(live.out, `clean-${Date.now()}.json`), JSON.stringify({ schema: "sqag-live-run-clean/v1", tag: items.tag, host, at: new Date().toISOString(), ...done, sent: guard.sent }, null, 2) + "\n");
      print(done.ok ? `PASS: ${done.removed.length} items taken away, nothing of the run is left.` : "FAIL: something of the run is left.");
      return done.ok ? 0 : 1;
    } catch (error) {
      print(`FAIL: ${live.say(error)}`);
      return 1;
    } finally {
      await live.browser.close();
    }
  } finally {
    items.close();
  }
}

// The parts that differ between the command and its tests are handed in: nothing in here knows about a test.
export async function liveFeatureRun(argv, { env = process.env, readComment = readRecordedComment, releaseFiles = new ReleaseFiles(root), chromium, logs = path.join(root, "_logs", "live-run"), wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms)), print = console.log } = {}) {
  try {
    const options = parseArgs(argv, env);
    const parts = { env, readComment, releaseFiles, chromium: chromium ?? (await import("playwright")).chromium, logs, wait, print };
    return await (options.command === "run" ? run : clean)(options, parts);
  } catch (error) {
    print(`Not started: ${scrub(String(error.message).split("\n")[0])}`);
    return 2;
  }
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) process.exitCode = await liveFeatureRun(process.argv.slice(2));
