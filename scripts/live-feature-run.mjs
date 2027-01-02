#!/usr/bin/env node
// Runs the feature checklist (docs/internal-uat.md) on live, or on the copy of live, with made-up items only, and takes
// every one of them away again. docs/internal-uat-coolify-deploy.md, steps 8.2 and 8.6, say when and with whose OK.
//
//   node scripts/live-feature-run.mjs run --ok <OK file> [--design-file <made-up booth.blend>] [--steps <file>] [--db-guard <record>]
//   node scripts/live-feature-run.mjs clean --run <list file>
//
// run    needs the owner's OK file and its recorded comment (scripts/lib/live-run-ok.mjs). --steps adds a release's own
//        steps: a module whose default export takes { step, must, NotRun } and returns a list of steps.
//        --design-file is the models/booth.blend of the 3D helper's build. It goes on the first quote of each
//        sign-in, and the admin's is analysed with it, when the page takes 3D files and the release's settings name the
//        helper. Else the result says "3D upload not switched on: not tested", and that line is no pass.
//        --db-guard is needed on the copy of live, as for scripts/rehearsal-check.mjs.
//        Started straight, Ctrl+C stops it after the step in hand, and it then takes its items away as at its end. Started
//        through `toolkit env run` on Windows, Ctrl+C ends it at once, and only clean takes them away.
// clean  takes away what an earlier run left, from its list file. It needs no OK and can be run again.
//
// All runs and clean-ups of one OK share one AI ledger, in _logs/live-run/ai-ledgers/ of this computer's main checkout.
// Sign-ins come from the environment only. The admin sign-in is the owner's saved one; the staff one is the test staff
// sign-in. Without the staff sign-in the staff lines are NOT RUN. Everything is written under _logs/live-run/<tag>/.
// Exit code of run: 0 all well, 1 it ran and something failed, is left behind or could not be written down, 2 it did not
// start. Of clean: 0 nothing of the run is there, 1 something is left, or that could not be checked or written down, 2 it
// did not start.
import { createHash, randomBytes } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { stripVTControlCharacters } from "node:util";
import { signIn } from "./internal-password-browser-test.mjs";
import { onCtrlC } from "./lib/ctrl-c.mjs";
import { DESIGN_LINE, DesignFile, RunDesign } from "./lib/design-file.mjs";
import { RunAi } from "./lib/live-run-ai.mjs";
import { LiveRunBrowser } from "./lib/live-run-browser.mjs";
import { Checklist } from "./lib/live-run-checklist.mjs";
import { CleanUp, listAll } from "./lib/live-run-clean-up.mjs";
import { LiveRunGuard } from "./lib/live-run-guard.mjs";
import { RunItems } from "./lib/live-run-items.mjs";
import { OkLedger } from "./lib/live-run-ledger.mjs";
import { readRecordedComment, ReleaseFiles, ReleaseOk } from "./lib/live-run-ok.mjs";
import { AppPage, must } from "./lib/live-run-page.mjs";
import { CORE_STEPS, DELETE_STEPS, NotRun, SIGN_OUT_STEPS, SIGNED_IN_STEPS, SIGNED_OUT_STEPS, step, StepKit } from "./lib/live-run-steps.mjs";
import { loginNames, readDbGuard, scrub, UsageError } from "./rehearsal-check.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const CHECKLIST = path.join(root, "docs", "internal-uat.md");
const LOOPBACK = new Set(["127.0.0.1", "localhost", "[::1]"]);
const RATE_LIMIT_MS = 61000;
// The app lets one person save a quote 30 times a minute. A step makes up to 9 saves, so it starts when the run, with both
// its sign-ins, made at most this many in the last minute: else its own haste gets it refused.
const SAVES_BEFORE_A_STEP = 21;
const STAFF_LIVE = { email: "SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_EMAIL", password: "SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_PASSWORD" };
const STAFF_REHEARSAL = { email: "SQAG_REHEARSAL_STAFF_LOGIN_EMAIL", password: "SQAG_REHEARSAL_STAFF_LOGIN_PASSWORD" };
// Read from git before a run: none of these may differ from the release, or from what was merged since.
// This is every script the run loads or starts, the checklist that says which lines there are, and the drawing it uploads.
export const RUN_FILES = ["docs/internal-uat.md", "scripts/lib/live-run-booth.svg", "scripts/read_quote_files.py", "webapp/design_converter.py", "scripts/live-feature-run.mjs", "scripts/internal-password-browser-test.mjs", "scripts/rehearsal-check.mjs", "scripts/synthetic-browser-boundary.mjs",
  ...["ai-budget", "artifact-checks", "basis-click-probe", "ctrl-c", "design-file", "drawn-booth", "live-cases", "operator-step", "quote-flow-steps", "synthetic-quote-run"].map((name) => `scripts/lib/${name}.mjs`),
  ...["ai", "answer", "browser", "checklist", "clean-up", "guard", "items", "ledger", "ok", "page", "steps", "view"].map((name) => `scripts/lib/live-run-${name}.mjs`)];
// Every sign-in a script of this repository takes. Windows does not tell capitals from small letters in these names.
const SIGN_IN_NAME = /^(SWOOSHZ_SQAG|SQAG_REHEARSAL)_.*LOGIN_(EMAIL|PASSWORD)$/i;
const FLAGS = { run: ["--ok", "--design-file", "--steps", "--db-guard"], clean: ["--run"] };

export function parseArgs(argv, env = process.env) {
  const secrets = Object.entries(env).filter(([name, value]) => SIGN_IN_NAME.test(name) && value.length >= 4).map(([, value]) => value);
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

// Takes every sign-in out of the environment, before git, gh, the browser or a steps file starts and could inherit one.
function takeSignIns(env) {
  const taken = {};
  for (const name of Object.keys(env).filter((key) => SIGN_IN_NAME.test(key))) {
    taken[name.toUpperCase()] = env[name];
    delete env[name];
  }
  return taken;
}

// The sign-ins for this host, of those taken, and the names they came by.
function loginsFor(taken, baseUrl) {
  const names = { admin: loginNames("live-readonly", baseUrl), staff: new URL(baseUrl).hostname.includes("rehearsal") ? STAFF_REHEARSAL : STAFF_LIVE };
  const logins = {};
  const signInNames = [];
  for (const [seat, { email, password }] of Object.entries(names)) {
    if (taken[email] && taken[password]) {
      logins[seat] = { email: taken[email], password: taken[password] };
      signInNames.push(email, password);
    } else if (taken[email] || taken[password]) throw new UsageError(`set both ${email} and ${password}, or neither`);
  }
  if (!logins.admin) throw new UsageError(`set ${names.admin.email} and ${names.admin.password}`);
  return { logins, signInNames, staffMissing: logins.staff ? "" : `the test staff sign-in is not set up (${names.staff.email})` };
}

// What may be written of a message: no sign-in and no page text. The first line only, and for a wait that ended the
// control it waited for.
export function withoutPrivate(value, logins) {
  const [first, ...rest] = stripVTControlCharacters(String(value?.message ?? value)).split("\n");
  let text = [first, rest.find((line) => /^\s*- waiting for (locator|getBy)/.test(line))?.trim()].filter(Boolean).join(" ");
  for (const { email, password } of logins) text = text.replaceAll(password, "<password>").replaceAll(email, "<email>");
  return scrub(text);
}

// What a clean-up tells of the items it did not see gone, each by its made-up name, or by its id where it has none.
export function whatIsLeft({ left, still_there: stillThere = [], not_proved_ours: notProved = [], not_seen: notSeen = [] }) {
  const named = ({ kind, id, name }) => `${kind.replace("_", " ")} ${name ?? id}`;
  return [
    ...left.map((item) => `Left behind: ${named(item)} (${item.reason})`),
    ...stillThere.map((item) => `Still there, though the app said it was deleted: ${named(item)}. A person must look.`),
    ...notProved.map((item) => `New since the run began, and it may be the run's: ${named(item)}. A person must look.`),
    ...notSeen.map((item) => `Not there, but its save was never answered: ${named(item)}. Run the clean command later to look again.`),
  ];
}

const stoppedLine = ({ stopped }) => `The run stopped: ${stopped}`;

// The app's faults for the screen: each kind, and how often. What a page threw can hold anyone's text, its name included, so
// that stays in the result file.
function faultsOf(errors) {
  const times = new Map();
  for (const error of errors) {
    const kind = error.startsWith("page error") ? "an error in its page" : error;
    times.set(kind, (times.get(kind) ?? 0) + 1);
  }
  return [...times].map(([kind, count]) => `${kind} (${count === 1 ? "once" : `${count} times`})`).join(", ");
}

const cleanLineFor = (list, { allowLoopbackHttp }) => `node scripts/live-feature-run.mjs clean --run "${path.relative(process.cwd(), path.resolve(list))}"${allowLoopbackHttp ? " --allow-loopback-http" : ""}`;

// Whether an item on the run's list is not known to be gone. One the app said no to was never made; a save that was never
// answered may still have made its item. cleanUp: what takeAway() told, or nothing where it did not start. Where its check
// could look, that says more than the list: an item said to be gone can be there, and one that was there already can be the
// run's.
export function mayBeLeft(items, cleanUp) {
  const { still_there: stillThere, not_proved_ours: notProved } = cleanUp ?? {};
  if (stillThere?.length || notProved?.length) return true;
  return items.entries.some(({ state, saidNo }) => (state === "not_ours" ? !notProved : state !== "gone" && !saidNo));
}

// The last thing a run or a clean-up says, when something of the run may be left.
function sayIfLeft(print, items, cleanUp, cleanLine) {
  if (mayBeLeft(items, cleanUp)) print(`Clean-up is not complete: what run ${items.tag} made is still on the app, or may be. Run this, started as the run was: ${cleanLine}`);
}

// One run or one clean-up: the browser, the signed-in pages and what is written about them.
class LiveFeatureRun {
  #logins;
  // What steps are not given: each page's own signed-in browser.
  #windowOf = new Map();

  constructor({ guard, items, ai, browser, out, logins, staffMissing, wait, print }) {
    Object.assign(this, { guard, items, ai, browser, out, staffMissing, wait, print });
    this.#logins = logins;
    this.windows = {};
    this.pages = [];
    // What the app of this run did not let its steps do, in words.
    this.leftOut = new Set();
  }

  say(value) { return withoutPrivate(value, Object.values(this.#logins)); }

  async openPage(seat) {
    const window = await this.browser.open(seat);
    const app = await AppPage.open(window.steps, this.out);
    this.#windowOf.set(app, window);
    this.pages.push(app);
    return app;
  }

  windowOf(app) { return this.#windowOf.get(app); }

  // One more page of a browser that is signed in already.
  async openBeside(app) {
    const page = await AppPage.open(app.window, this.out);
    this.pages.push(page);
    return page;
  }

  // Every fault of the app so far, of its pages and of the run's own requests. Whole only once the browser is closed.
  get errors() { return [...this.pages, ...this.#windowOf.values()].flatMap(({ errors }) => errors); }

  // Signs in, then has the guard check who that is before the window may write.
  async enter(app) {
    const window = this.windowOf(app);
    const seat = window.record.seat.name;
    const { email, password } = this.#logins[seat];
    for (let attempt = 1; ; attempt += 1) {
      app.limited = false;
      try {
        await signIn(app.page, window.baseUrl, email, password);
        break;
      } catch {
        if (!app.limited || attempt === 2) throw new Error(`the ${seat} sign-in did not work`);
        await this.wait(RATE_LIMIT_MS);
      }
    }
    await this.guard.checkSignIn(window.record);
    return app;
  }

  async signIn(seat) { return this.enter(await this.openPage(seat)); }

  async takeAway() {
    for (const window of this.#windowOf.values()) await window.closePages();
    await this.guard.startCleanUp();
    // Before the quotes go: what their AI calls cost can be read only while they are there.
    await this.ai.settle().catch(() => {});
    const paid = this.ai.summary();
    if (paid.within_cap === false) this.print(`Paid AI: ${paid.not_read ?? "a cost was not reported, or the total is over the OK's cap"}. No more paid AI may run under this OK.`);
    const cleanUp = new CleanUp({ guard: this.guard, items: this.items, windows: this.windows, wait: this.wait });
    await cleanUp.run();
    const check = await cleanUp.check().catch((error) => ({ not_checked: this.say(error) }));
    if (check.default_template_same === false) check.default_template_now = await listAll(this.windows).then((now) => now.defaultTemplate, () => "another one");
    this.guard.end();
    const left = cleanUp.left.map((item) => ({ ...item, reason: this.say(item.reason) }));
    // Another default template is nothing of the run's that could be taken away. isPass() judges it, for a run.
    const ok = cleanUp.isDone({ ...check, default_template_same: true });
    for (const line of whatIsLeft({ left, ...check })) this.print(line);
    if (check.not_checked) this.print(`The app could not be looked through after the clean-up: ${check.not_checked}.`);
    if (check.default_template_now) this.print(`The workspace's default template was ${this.items.before.defaultTemplate} before the run, and is ${check.default_template_now} now. The run did not set it: it never may. Ask the admins who did.`);
    return { ok, removed: cleanUp.removed, left, ...check };
  }
}

// The steps, in order, and their results.
class StepRunner {
  constructor({ live, kit, checklist }) {
    Object.assign(this, { live, kit, checklist });
  }

  async #roomToSave() {
    const oldest = this.live.guard.quoteSaves.at(-1 - SAVES_BEFORE_A_STEP) ?? 0;
    const wait = oldest + RATE_LIMIT_MS - Date.now();
    if (wait > 0) await this.live.wait(wait);
  }

  async all(steps) {
    for (const item of steps) for (const seat of item.seat === "each" ? ["admin", "staff"] : [item.seat]) await this.one(item, seat);
  }

  async one(item, seat, app = this.kit.seats[seat]) {
    const { live, checklist } = this;
    const kit = this.kit.as(seat);
    const notRun = (reason) => checklist.record(item, seat, { result: "NOT RUN", reason });
    if (!app) return notRun(live.staffMissing);
    if (this.#stopped) return notRun(`the run had stopped: ${live.say(this.#stopped)}`);
    const noAi = item.usd ? await live.ai.refusal(item.usd) : "";
    if (noAi) return notRun(noAi);
    await this.#roomToSave();
    const started = Date.now();
    for (let attempt = 1; ; attempt += 1) {
      app.limited = false;
      const boxes = app.notices.length;
      try {
        const { left_out: leftOut, ...saw } = await item.run(kit, app) ?? {};
        // Its last save can still be refused.
        await app.mustEndWithNoBox();
        const seconds = Math.round((Date.now() - started) / 1000);
        const result = checklist.record(item, seat, { result: "PASS", seconds, leftOut, saw });
        for (const words of Object.values(leftOut ?? {})) live.leftOut.add(words);
        return live.print(`${result.padEnd(8)} ${item.lines.join(" ")} (${seat}, ${seconds} s)  ${item.name}`);
      } catch (error) {
        if (error instanceof NotRun) {
          live.print(`NOT RUN  ${item.lines.join(" ")} (${seat})  ${item.name}: ${live.say(error)}`);
          return notRun(live.say(error));
        }
        if (app.limited && attempt === 1 && !this.#stopped) {
          await live.wait(RATE_LIMIT_MS);
          await app.closeWaitedOut(boxes).catch(() => {});
          continue;
        }
        const reason = live.say(this.#stopped ?? error);
        live.print(`FAIL     ${item.lines.join(" ")} (${seat})  ${item.name}: ${reason}`);
        checklist.record(item, seat, { result: "FAIL", reason });
        return this.#recover(kit, app);
      }
    }
  }

  // Once the run has ended, only signing out is left, whatever stopped it.
  get #stopped() { return this.live.guard.state === "ENDED" ? null : this.live.guard.stopReason; }

  // The next step starts from the run's quote, as the failed one would have left it.
  async #recover({ have }, app) {
    const id = have.quote ?? have.draft;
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

// What a run must have done to count as a pass. A line that was not run, or run only in part, is told, and is no failure.
// A box of the app such as "Quote not saved" is one: the steps after it went on, but the app lost a save. Only the box of a
// first try that the request limit refused is none: that step waited a minute and was done again (waited_out).
// Nor is a run a pass when the OK's AI ledger can no longer be read: nobody can then say what was spent under that OK.
// Nor when the workspace's default template is another one: the run never sets it, but cannot tell a person from a fault.
export const isPass = ({ stopped, errors, notices, clean_up: cleanUp, counts, ai }) => !stopped && !errors?.length && !notices?.length && cleanUp?.ok === true && cleanUp.default_template_same !== false && counts.fail === 0 && !ai?.not_read;

const seatsOf = (logins) => Object.fromEntries(Object.entries(logins).map(([seat, { email }]) => [seat, { email }]));

async function run(options, { taken, readComment, releaseFiles, chromium, logs, ledgers, coreSteps, wait, print }) {
  const ok = await ReleaseOk.read(options.ok, { readComment });
  const baseUrl = addressOf(ok.host, options);
  const copy = new URL(baseUrl).hostname.includes("rehearsal");
  if (copy && !options.dbGuard) throw new UsageError("the copy of live needs --db-guard, the record that its database is not live's");
  const dbGuard = copy ? await readDbGuard(options.dbGuard, baseUrl) : null;
  const reviewed = await releaseFiles.requireReviewed(ok.release, RUN_FILES);
  const appHash = await releaseFiles.appHash(ok.release);
  const design = new RunDesign({ helperOn: await releaseFiles.helperIsOn(ok.release), file: options.designFile ? await DesignFile.read(options.designFile) : null });
  const checklist = await Checklist.read(CHECKLIST);
  const extra = await extraSteps(options.steps);
  checklist.requireKnown([...SIGNED_OUT_STEPS, ...SIGNED_IN_STEPS, ...coreSteps, ...extra.steps, ...DELETE_STEPS, ...SIGN_OUT_STEPS]);
  const { logins, signInNames, staffMissing } = loginsFor(taken, baseUrl);

  const tag = `${new Date().toISOString().slice(0, 10).replaceAll("-", "")}-${randomBytes(4).toString("hex")}`;
  const out = path.join(logs, tag);
  const list = path.join(out, "items.jsonl");
  const ledger = ok.paidAi ? OkLedger.open(OkLedger.file(ledgers ?? await releaseFiles.ledgerFolder(), ok.record), { record: ok.record, capUsd: ok.aiCapUsd, tag }) : null;
  const items = RunItems.create(list, { tag, host: ok.host, release: ok.release, okRecord: ok.record, aiCapUsd: ok.aiCapUsd });
  const ai = new RunAi({ ok, ledger, readingMs: () => design.readingMs, wait });
  const guard = new LiveRunGuard({ baseUrl, ok, items, ai, seats: seatsOf(logins), appHash });
  const result = { schema: "sqag-live-run/v1", tag, host: ok.host, release: ok.release, ok_record: ok.record, run_files_as_in: reviewed, extra_steps: extra.used, db_guard: dbGuard, started_at: new Date().toISOString(), stopped: null };
  // It can be ended at any moment without another word, so the way to clean up is on the screen before anything is made.
  const cleanLine = cleanLineFor(list, options);
  const ifEnded = `If this window is back at its prompt before the run has said how many lines pass, what it made is still on the app. Then run this, started as this run was: ${cleanLine}`;
  print(`Run ${tag} on ${ok.host}. ${ifEnded} If anything is left at its end, the run says so last.`);
  print(`The clean line needs the same sign-ins: ${signInNames.join(", ")}.`);
  if (ledger) print(`Paid AI: US$${ledger.spentUsd} of this OK's US$${ledger.capUsd} is already used.${ledger.closed ? " One cost was not reported, so no more of it may be used." : ""}`);
  if (staffMissing) print(`Staff lines will be NOT RUN: ${staffMissing}.`);

  const live = await start({ guard, chromium, items, ai, out, logins, staffMissing, wait, print });
  // Why the run stopped, in the same words for the screen, result.json and lines.md. Said once, as soon as it is known. What
  // stopped the run comes before what it then ran into.
  const sayIfStopped = (error = null) => {
    const cause = guard.stopReason ?? error;
    if (result.stopped || !cause) return;
    result.stopped = live.say(cause);
    print(stoppedLine(result));
  };
  const stopListening = onCtrlC(() => {
    print(`Stopped by hand. Wait until the run says how many lines pass: it takes its items away before that. Ctrl+C again ends it at once. ${ifEnded}`);
    guard.stop("stopped by hand");
  });
  try {
    const kit = new StepKit({ name: items.name, tag, sent: (route) => guard.sent[route] ?? 0, signIn: (seat) => live.signIn(seat), design });
    const steps = new StepRunner({ live, kit, checklist });
    for (const seat of ["admin", "staff"]) {
      const app = logins[seat] ? await live.openPage(seat) : null;
      for (const item of SIGNED_OUT_STEPS) await steps.one(item, seat, app);
      if (!app) continue;
      await live.enter(app);
      live.windows[seat] = live.windowOf(app);
      kit.seats[seat] = app;
    }
    const before = await listAll(live.windows);
    items.saveBefore(before.ids, before.defaultTemplate);
    guard.start();
    await steps.all([...SIGNED_IN_STEPS, ...coreSteps, ...extra.steps, ...DELETE_STEPS]);
    for (const app of live.pages) if (!app.page.isClosed()) await app.noteBox();
    sayIfStopped();
    result.clean_up = await live.takeAway();
    for (const [seat, app] of Object.entries(kit.seats)) {
      const page = await live.openBeside(app);
      for (const item of SIGN_OUT_STEPS) await steps.one(item, seat, page);
    }
    if (staffMissing) for (const item of SIGN_OUT_STEPS) await steps.one(item, "staff", null);
  } catch (error) {
    sayIfStopped(error);
    // Nothing was made before the list of earlier items was saved, so there is nothing to take away then.
    if (items.before && !result.clean_up) result.clean_up = await live.takeAway().catch((cause) => ({ ok: false, not_done: live.say(cause) }));
  } finally {
    stopListening();
    await live.browser.close();
    items.close();
  }
  // The clean-up and the last Logout can stop the run too, and have faults of the app.
  sayIfStopped();
  const titles = (boxes) => [...new Set(boxes.map(({ title }) => title))];
  result.errors = live.errors;
  result.notices = titles(live.pages.flatMap((app) => app.notices));
  result.waited_out = titles(live.pages.flatMap((app) => app.waitedOut));
  if (design.notAnalysed) {
    checklist.leaveOut(DESIGN_LINE, design.notAnalysed);
    live.leftOut.add(design.notAnalysed);
  }
  const lines = checklist.results(staffMissing);
  const count = (wanted) => lines.filter((row) => row.result === wanted).length;
  Object.assign(result, {
    counts: { lines: checklist.lines.size, rows: lines.length, pass: count("PASS"), part: count("PART"), fail: count("FAIL"), not_run: count("NOT RUN") },
    ai: ai.summary(), sent: guard.sent, refused: guard.refused.map((entry) => ({ ...entry, reason: live.say(entry.reason) })),
    finished_at: new Date().toISOString(),
  });
  const passed = isPass(result);
  result.not_tested = [...live.leftOut];
  for (const words of result.not_tested) print(`${words}.`);
  if (result.notices?.length) print(`The app had these boxes open, so a save was lost: ${result.notices.join(", ")}.`);
  if (result.waited_out?.length) print(`Closed after the wait for the request limit, and the step done again: ${result.waited_out.join(", ")}.`);
  const shown = (file) => path.relative(process.cwd(), file);
  // The run has ended by now, so a disk that takes no more must not make it look as if it never began. Without its result it
  // is no pass. The result itself comes last, so that it is there only when all is.
  const files = { lines: path.join(out, "lines.md"), result: path.join(out, "result.json") };
  const written = { lines: false, result: false };
  try {
    await fs.writeFile(files.lines, (result.stopped ? `${stoppedLine(result)}\n\n` : "") + Checklist.table(lines));
    written.lines = true;
    await fs.writeFile(files.result, JSON.stringify({ result: passed ? "pass" : "fail", ...result, lines }, null, 2) + "\n");
    written.result = true;
  } catch (error) {
    print(`The run did run, but its result could not be written in ${shown(out)} (${error.code ?? live.say(error)}). ${written.lines ? "Only lines.md is there: the rest is on this screen and nowhere else." : "What is on this screen is all there is of it."}`);
  }
  if (result.errors?.length) print(`The app had faults, and each is a failure of its own: ${faultsOf(result.errors)}.${written.result ? ` See errors in ${shown(files.result)}` : ""}`);
  const well = passed && written.result;
  print(`${well ? "PASS" : "FAIL"}: ${result.counts.pass} lines pass, ${result.counts.part} only in part, ${result.counts.fail} fail, ${result.counts.not_run} not run.${written.lines ? ` See ${shown(files.lines)}` : ""}`);
  sayIfLeft(print, items, result.clean_up, cleanLine);
  return well ? 0 : 1;
}

// The AI ledger of an earlier run's OK. Items are taken away also when it cannot be read.
async function ledgerOf({ okRecord, aiCapUsd, tag }, { ledgers, releaseFiles, print }) {
  if (!aiCapUsd) return null;
  try {
    return OkLedger.find(OkLedger.file(ledgers ?? await releaseFiles.ledgerFolder(), okRecord), { tag });
  } catch (error) {
    print(`AI ledger: ${error.message}. What that run's AI cost is not settled.`);
    return null;
  }
}

async function clean(options, { taken, releaseFiles, chromium, ledgers, wait, print }) {
  const items = RunItems.open(options.run);
  try {
    const { host, release } = items.header;
    const baseUrl = addressOf(host, options);
    await releaseFiles.requireReviewed(release, RUN_FILES);
    if (!items.before) {
      print("That run stopped before it made anything: there is nothing to take away.");
      return 0;
    }
    const { logins, staffMissing } = loginsFor(taken, baseUrl);
    const ok = { host, paidAi: false, highQuality: false, aiCapUsd: 0, ends: 0 };
    const ledger = await ledgerOf(items.header, { ledgers, releaseFiles, print });
    let live = null;
    const ai = new RunAi({ ok, ledger, readerOf: (seat) => live?.windows[seat]?.reader, wait });
    const guard = new LiveRunGuard({ baseUrl, ok, items, ai, seats: seatsOf(logins), appHash: null });
    let done = null;
    live = await start({ guard, chromium, items, ai, out: path.dirname(path.resolve(options.run)), logins, staffMissing, wait, print });
    try {
      for (const seat of Object.keys(logins)) live.windows[seat] = live.windowOf(await live.signIn(seat));
      done = await live.takeAway();
      await fs.writeFile(path.join(live.out, `clean-${Date.now()}.json`), JSON.stringify({ schema: "sqag-live-run-clean/v1", tag: items.tag, host, at: new Date().toISOString(), ...done, ...(ledger ? { ai: ai.summary() } : {}), sent: guard.sent }, null, 2) + "\n");
      print(!done.ok ? "FAIL: something of the run is left, or could not be checked."
        : `PASS: ${done.removed.length} items taken away, ${done.not_seen.length ? `nothing else of the run is there now, but ${done.not_seen.length} may still appear.` : "nothing of the run is left."}`);
      return done.ok ? 0 : 1;
    } catch (error) {
      print(`FAIL: ${live.say(error)}`);
      return 1;
    } finally {
      sayIfLeft(print, items, done, cleanLineFor(options.run, options));
      await live.browser.close();
    }
  } finally {
    items.close();
  }
}

// The parts that differ between the command and its tests are handed in: nothing in here knows about a test.
export async function liveFeatureRun(argv, { env = process.env, readComment = readRecordedComment, releaseFiles = new ReleaseFiles(root), chromium, logs = path.join(root, "_logs", "live-run"), ledgers = null, coreSteps = CORE_STEPS, wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms)), print = console.log } = {}) {
  try {
    const options = parseArgs(argv, env);
    const taken = takeSignIns(env);
    const parts = { taken, readComment, releaseFiles, chromium: chromium ?? (await import("playwright")).chromium, logs, ledgers, coreSteps, wait, print };
    return await (options.command === "run" ? run : clean)(options, parts);
  } catch (error) {
    print(`Not started: ${scrub(String(error.message).split("\n")[0])}`);
    return 2;
  }
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) process.exitCode = await liveFeatureRun(process.argv.slice(2));
