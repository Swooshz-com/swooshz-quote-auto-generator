// Contract tests for the live-data end-to-end checks (#390 slice 2): the quote
// manifest, the paid-AI cap and the read-only guard of the walk.
// Run: node --test tests/test_live_e2e.mjs (CI: npm run playwright:rehearsal-check).
import { spawn } from "node:child_process";
import { once } from "node:events";
import fs from "node:fs/promises";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { startForCtrlC } from "./ctrl_c.mjs";
import { AI_CAP_MAX_USD, AiBudget, AiCapError, loadBudget, reportedUsd, saveBudget } from "../scripts/lib/ai-budget.mjs";
import { derivedReasons, ManifestError, REASON_CODES, targetsDocument, validateManifest, walkTargets } from "../scripts/lib/live-cases.mjs";
import { assertNoWriteAttempted, basisPageChecks, browserGuard, comparedFiles, compareWithPassA, DB_GUARD_MAX_AGE_MS, exportFacts, goneFromLive, loadRunInputs, needsDbGuard, parseArgs, requireCompared, readDbGuard, quoteSaveWaitMs, readPassAFiles, savedAck, saveStub, showAllSessions, UsageError } from "../scripts/rehearsal-check.mjs";
// The ids-first listing (#390 run 2, hold 3) through namespaces, so the rest of
// this file still loads where those exports do not exist.
import * as liveCases from "../scripts/lib/live-cases.mjs";
import * as rehearsalCheck from "../scripts/rehearsal-check.mjs";
import * as clickProbe from "../scripts/lib/basis-click-probe.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const script = path.join(root, "scripts", "rehearsal-check.mjs");
const committedManifest = path.join(root, "deploy", "rehearsal", "live-cases.json");
const credentials = {
  SQAG_REHEARSAL_LOGIN_EMAIL: "alpha-admin" + "@" + "example.test",
  SQAG_REHEARSAL_LOGIN_PASSWORD: "synthetic-browser-admin-password",
  SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL: "alpha-admin" + "@" + "example.test",
  SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD: "synthetic-browser-admin-password",
};
const env = { ...process.env, ...credentials };
const id = (digit) => `quote-${String(digit).repeat(24)}`;

// A passing set-service record (scripts/rehearsal_database_url.py): the copy service's
// database URL was written from a URL the production-branch guard passed.
async function guardFile(overrides = {}) {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "sqag-db-guard-"));
  const file = path.join(dir, "guard.json");
  await fs.writeFile(file, JSON.stringify({
    schema: "sqag-db-url-set/v1", status: "pass", service_name: "quote-rehearsal-copy", service_uuid: "fakeserviceuuid000001", key: "SQAG_DATABASE_URL",
    host: "ep-quiet-copy-a1b2c3.example.test", endpoint_id: "ep-quiet-copy-a1b2c3", branch_id: "br-quiet-copy-a1b2c3",
    branch_name: "rehearsal-copy-abc1234", neon_api: "checked", checked_at: new Date().toISOString(), reason: null, ...overrides,
  }));
  return file;
}

async function manifest(overrides = {}) {
  const base = JSON.parse(await fs.readFile(committedManifest, "utf8"));
  return { ...base, approval: { approved: true, approved_at: "2026-11-20", record: "issuecomment-1234567890" }, cases: [{ id: id(1), reasons: ["generated"] }], ...overrides };
}

test("the committed manifest is well formed, unapproved and holds no quote yet", async () => {
  const committed = JSON.parse(await fs.readFile(committedManifest, "utf8"));
  assert.deepEqual(validateManifest(committed, { requireApproval: false }), { ids: [], newest: 3, approved: false });
  assert.throws(() => validateManifest(committed), /not approved/);
});

test("the manifest refuses anything but opaque ids, fixed reasons and an approval record", async () => {
  const base = await manifest();
  assert.equal(validateManifest(base).ids[0], id(1));
  const refused = [
    { cases: [{ id: "quote-Synthetic Customer Name", reasons: ["generated"] }] },
    { cases: [{ id: id(1), reasons: ["generated"], note: "customer name" }] },
    { cases: [{ id: id(1), reasons: ["big stand for a customer"] }] },
    { cases: [{ id: id(1), reasons: [] }] },
    { cases: [{ id: id(1), reasons: ["generated", "generated"] }] },
    { cases: [{ id: id(1), reasons: ["generated"] }, { id: id(1), reasons: ["draft"] }] },
    { cases: Array.from({ length: 21 }, (_, index) => ({ id: `quote-${index.toString(16).padStart(24, "0")}`, reasons: ["draft"] })) },
    { approval: { approved: true, approved_at: "2026-11-20", record: "Owner said yes in chat" } },
    { approval: { approved: true, approved_at: "yesterday", record: "46b5c59" } },
    { approval: { approved: false, approved_at: null, record: "46b5c59" } },
    { approval: { approved: true, approved_at: "2026-11-20", record: "46b5c59", by: "owner name" } },
    { newest_own_quotes: 6 },
    { newest_own_quotes: 0, cases: [] },
    { reason_codes: { ...base.reason_codes, "customer-x": "free text" } },
    { extra: "free text" },
    { schema: "sqag-live-cases/v2" },
  ];
  for (const overrides of refused) {
    assert.throws(() => validateManifest({ ...base, ...overrides }), ManifestError, JSON.stringify(overrides).slice(0, 80));
  }
});

const SAVED_UNTIL = "2026-11-20T00:00:00.000Z";
const SAVED_LATER = "2026-11-21T00:00:00.000Z";

test("walk targets: manifest quotes first, then the newest owned quotes, ids only", () => {
  const own = [
    { session_id: id(2), updated_at: "2026-11-01" },
    { session_id: id(3), updated_at: "2026-11-19" },
    { session_id: id(1), updated_at: "2026-11-20" },
    { session_id: id(4), updated_at: "2026-11-18" },
  ];
  assert.deepEqual(walkTargets([id(1)], own, 2), [id(1), id(3), id(4)]);
  assert.deepEqual(walkTargets([], own, 0), []);
  const doc = targetsDocument([id(1)], [{ id: id(1), reasons: ["generated", "made-up"], sections: 2, lines: 5 }], hex(9), SAVED_UNTIL);
  assert.deepEqual(doc, { schema: "sqag-live-walk-targets/v1", copy: hex(9), saved_until: SAVED_UNTIL, quote_ids: [id(1)], candidates: [{ id: id(1), reasons: ["generated"], sections: 2, lines: 5 }] });
  assert.throws(() => targetsDocument(["quote-name"], []), ManifestError);
});

test("copy ids: the manifest quotes, then every owned quote newest first, up to the bucket copy's cap", async () => {
  const { copyTargets, MAX_COPY_QUOTES } = liveCases;
  assert.equal(typeof copyTargets, "function", "live-cases.mjs has no copyTargets");
  // The copy script takes at most this many ids; the two caps must stay equal.
  const copyScript = await fs.readFile(path.join(root, "scripts", "copy_live_objects_to_rehearsal.py"), "utf8");
  assert.equal(MAX_COPY_QUOTES, Number(/^MAX_QUOTES = ([0-9]+)$/m.exec(copyScript)[1]));
  const own = [
    { session_id: id(2), updated_at: "2026-11-01" },
    { session_id: id(3), updated_at: "2026-11-19" },
    { session_id: id(1), updated_at: "2026-11-20" },
    { session_id: "quote-Planted Name", updated_at: "2026-11-21" },
  ];
  assert.deepEqual(copyTargets([id(2)], own), [id(2), id(1), id(3)]);
  assert.deepEqual(copyTargets([], own), [id(1), id(3), id(2)]);
  const many = Array.from({ length: 60 }, (_, index) => ({ session_id: `quote-${index.toString(16).padStart(24, "0")}`, updated_at: `2026-11-${String(index % 28 + 1).padStart(2, "0")}T${String(index).padStart(2, "0")}` }));
  const capped = copyTargets([many[0].session_id], many);
  assert.equal(capped.length, MAX_COPY_QUOTES);
  assert.equal(capped[0], many[0].session_id);
  assert.equal(new Set(capped).size, MAX_COPY_QUOTES);
  // Every walk target is among the copied quotes, so Pass A finds each one's files.
  assert.ok(walkTargets([many[0].session_id], many, 5).every((target) => capped.includes(target)));
  assert.throws(() => targetsDocument(many.map((session) => session.session_id), []), ManifestError);
});

// A run with only what writeWalkTargets uses: its options and a step recorder.
function listingRun(file) {
  const steps = [];
  return {
    steps,
    options: { targetsOut: file },
    async step(name, action) {
      const entry = { name, status: "running" };
      steps.push(entry);
      try {
        entry.detail = await action();
        entry.status = "pass";
        return entry.detail;
      } catch (error) {
        entry.status = "fail";
        entry.error = error.message;
        throw error;
      }
    },
  };
}

test("on a fresh copy of live the ids go to the targets file before any quote is opened, and stay there when the readback fails", async () => {
  const { writeWalkTargets } = rehearsalCheck;
  assert.equal(typeof writeWalkTargets, "function", "rehearsal-check.mjs has no writeWalkTargets");
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "sqag-walk-targets-"));
  const file = path.join(dir, "walk-targets.json");
  const own = [1, 2, 3, 4, 5].map((digit) => ({ session_id: id(digit), updated_at: `2026-11-0${digit}` }));
  const opened = [];
  // The copy's answer before its files are copied (run 2: object_artifact_storage_unavailable).
  const missingFiles = async (quoteId) => {
    opened.push(quoteId);
    const onDisk = JSON.parse(await fs.readFile(file, "utf8"));
    assert.deepEqual(onDisk, { schema: "sqag-live-walk-targets/v1", saved_until: SAVED_UNTIL, quote_ids: [id(2), id(5), id(4), id(3), id(1)], candidates: [] }, "the ids were not written before the first readback");
    throw new Error("Quote readback returned HTTP 503.");
  };
  const first = listingRun(file);
  await assert.rejects(writeWalkTargets(first, [id(2)], own, SAVED_UNTIL, missingFiles), /HTTP 503\. .*copy_live_objects_to_rehearsal\.py.*--targets-only/);
  assert.deepEqual(opened, [id(2)]);
  assert.deepEqual(first.steps.map((entry) => [entry.name, entry.status]), [["copy ids file", "pass"], ["targets file", "fail"]]);
  assert.deepEqual(first.steps[0].detail, { quote_ids: 5, own_not_listed: 0 });
  assert.deepEqual(JSON.parse(await fs.readFile(file, "utf8")).quote_ids, [id(2), id(5), id(4), id(3), id(1)]);
  // After the copy, the same listing opens each quote and writes the candidates with their reasons.
  const copied = async (quoteId) => ({ session_id: quoteId, status: { quote_generated: quoteId === id(2) }, draft_state: { quoteBasisSections: [{ lines: [{}, {}] }] }, draft_files: [] });
  const second = listingRun(file);
  await writeWalkTargets(second, [id(2)], own, SAVED_UNTIL, copied);
  assert.deepEqual(second.steps.map((entry) => [entry.name, entry.status]), [["copy ids file", "pass"], ["targets file", "pass"]]);
  assert.deepEqual(second.steps[1].detail, { candidates: 5 });
  const listed = JSON.parse(await fs.readFile(file, "utf8"));
  assert.deepEqual(listed.quote_ids, [id(2), id(5), id(4), id(3), id(1)]);
  assert.deepEqual(listed.candidates.map((entry) => [entry.id, entry.reasons, entry.sections, entry.lines]), [
    [id(2), ["generated"], 1, 2], [id(5), ["draft"], 1, 2], [id(4), ["draft"], 1, 2], [id(3), ["draft"], 1, 2], [id(1), ["draft"], 1, 2],
  ]);
  // Listed again after a check or a test made a quote on the copy: that quote never came from live, so the first list stays.
  const kept = await fs.readFile(file, "utf8");
  const third = listingRun(file);
  await assert.rejects(writeWalkTargets(third, [id(2)], [...own, { session_id: id(6), updated_at: "2026-11-06" }], SAVED_UNTIL, copied), /1 quote\(s\) were made since: keep that file/);
  assert.equal(await fs.readFile(file, "utf8"), kept);
  // A quote the owner picks later is no such quote, and the list of another copy is written over.
  await writeWalkTargets(listingRun(file), [id(7)], own, SAVED_LATER, copied);
  const again = JSON.parse(await fs.readFile(file, "utf8"));
  assert.equal(again.quote_ids[0], id(7));
  // Listed again after somebody saved a quote of live on the copy: the first list's time stays, or that save would pass as live's own.
  assert.equal(again.saved_until, SAVED_UNTIL);
  const nextCopy = listingRun(file);
  nextCopy.options.copyId = hex(8);
  await writeWalkTargets(nextCopy, [], [{ session_id: id(6), updated_at: "2026-11-06" }], SAVED_LATER, copied);
  assert.deepEqual([JSON.parse(await fs.readFile(file, "utf8"))].map((document) => [document.copy, document.saved_until, document.quote_ids]), [[hex(8), SAVED_LATER, [id(6)]]]);
  // A Pass A that lists again under a new name keeps the time of the first list it was given.
  const secondPassA = listingRun(path.join(dir, "pass-a-targets-2.json"));
  secondPassA.options.liveList = again;
  await writeWalkTargets(secondPassA, [id(2)], own, SAVED_LATER, copied);
  assert.equal(JSON.parse(await fs.readFile(secondPassA.options.targetsOut, "utf8")).saved_until, SAVED_UNTIL);
  await fs.rm(secondPassA.options.targetsOut);
  // The listing writes nothing on disk but the targets file.
  assert.deepEqual(await fs.readdir(dir), ["walk-targets.json"]);
  await fs.rm(dir, { recursive: true, force: true });
});

test("the candidate list opens at most 30 quotes and reports the owned quotes past the copy's cap", async () => {
  const { writeWalkTargets, MAX_COPY_QUOTES } = { ...rehearsalCheck, ...liveCases };
  assert.equal(typeof writeWalkTargets, "function", "rehearsal-check.mjs has no writeWalkTargets");
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "sqag-walk-targets-"));
  const file = path.join(dir, "walk-targets.json");
  const own = Array.from({ length: 55 }, (_, index) => ({ session_id: `quote-${index.toString(16).padStart(24, "0")}`, updated_at: `2026-11-20T${String(index).padStart(4, "0")}` }));
  const opened = [];
  const run = listingRun(file);
  await writeWalkTargets(run, [], own, SAVED_UNTIL, async (quoteId) => { opened.push(quoteId); return { status: {} }; });
  assert.deepEqual(run.steps[0].detail, { quote_ids: MAX_COPY_QUOTES, own_not_listed: 55 - MAX_COPY_QUOTES });
  assert.equal(opened.length, 30);
  const listed = JSON.parse(await fs.readFile(file, "utf8"));
  assert.equal(listed.quote_ids.length, MAX_COPY_QUOTES);
  assert.deepEqual(opened, listed.quote_ids.slice(0, 30));
  assert.equal(listed.candidates.length, 30);
  await fs.rm(dir, { recursive: true, force: true });
});

test("candidate reasons are derived from counts and types, never text", () => {
  const detail = {
    status: { quote_generated: true }, created_at: "2026-01-01T00:00:00Z",
    draft_state: { quoteBasisSections: Array.from({ length: 8 }, () => ({ lines: Array.from({ length: 5 }, () => ({ text: "Planted Customer Line" })) })) },
    draft_files: [{ content_type: "application/pdf", name: "Planted Customer.pdf" }, { content_type: "image/png" }],
  };
  const derived = derivedReasons(detail, Date.parse("2026-11-20T00:00:00Z"));
  assert.deepEqual(derived, { reasons: ["generated", "many-sections", "large", "pdf-brief", "image-brief", "older"], sections: 8, lines: 40 });
  assert.ok(derived.reasons.every((code) => REASON_CODES.includes(code)));
  assert.ok(!JSON.stringify(derived).includes("Planted"));
});

test("the AI budget needs the owner's OK and never passes US$1", () => {
  assert.equal(AI_CAP_MAX_USD, 1);
  assert.throws(() => new AiBudget({ ok: false, capUsd: 1 }), AiCapError);
  assert.throws(() => new AiBudget({ ok: true, capUsd: 1.5 }), AiCapError);
  assert.throws(() => new AiBudget({ ok: true, capUsd: 0 }), AiCapError);
  const budget = new AiBudget({ ok: true, capUsd: 1 });
  budget.admit("first");
  budget.record("first", 0.06, "quote ai_spend");
  budget.record("pricing", 0.1, "fixed");
  assert.equal(budget.spentUsd, 0.16);
  budget.record("big", 0.7, "quote ai_spend");
  // 0.86 spent: a 0.25 reserve would pass the cap, so the next call is refused before it is sent.
  assert.throws(() => budget.admit("next"), /cap/);
  assert.throws(() => budget.record("over", 0.2, "quote ai_spend"), /over the US\$1 cap/);
  assert.equal(budget.summary().within_cap, false);
});

test("an unreported AI cost stops every later paid call", () => {
  const budget = new AiBudget({ ok: true, capUsd: 1 });
  assert.throws(() => budget.record("analysis", null, "quote ai_spend"), /did not report/);
  assert.throws(() => budget.admit("again"), /not reported/);
  // A run that ends while a paid call is out cannot say what it cost either. One with none out owes nothing.
  const stopped = new AiBudget({ ok: true, capUsd: 1 });
  stopped.admit("first");
  stopped.record("first", 0.06, "quote ai_spend");
  stopped.end();
  assert.equal(stopped.summary().within_cap, true);
  stopped.admit("second");
  stopped.end();
  stopped.end();
  assert.deepEqual([stopped.summary().within_cap, stopped.entries.map((entry) => [entry.label, entry.usd])], [false, [["first", 0.06], ["second", null]]]);
  for (const [total, usd] of [
    [{ status: "none", display: null }, 0], [{ status: "reported", display: "USD 0.05" }, 0.05],
    [{ status: "reported", display: "< USD 0.01" }, 0.01], [{ status: "reported", display: "USD 1,234.50" }, 1234.5],
    [{ status: "partial", display: "USD 0.05" }, null], [{ status: "unavailable", display: null }, null],
    [{ status: "reported", display: "free" }, null], [undefined, null],
  ]) assert.equal(reportedUsd(total), usd, JSON.stringify(total));
});

test("the first Ctrl+C lets a check end by itself, a second one ends it at once", { timeout: 30000 }, async () => {
  const code = `import { onCtrlC } from ${JSON.stringify(new URL("../scripts/lib/ctrl-c.mjs", import.meta.url).href)};
    onCtrlC(() => console.log("stopping")); setTimeout(() => {}, 20000); console.log("ready");`;
  const { child, ctrlC } = startForCtrlC(["--input-type=module", "-e", code], {});
  const said = [];
  child.stdout.setEncoding("utf8").on("data", (text) => {
    said.push(...text.trim().split(/\s+/));
    ctrlC();
  });
  const [exit] = await once(child, "exit");
  assert.deepEqual([said, exit], [["ready", "stopping"], 130]);
});

test("after Ctrl+C no step starts, and the step in hand fails at once, whatever it waits for", { timeout: 10000 }, async () => {
  for (const before of [true, false]) {
    const stop = new AbortController();
    const press = () => stop.abort(new Error("stopped by hand"));
    let asked = 0;
    // The app's health is the first thing a check asks for. Here no answer ever comes.
    const playwright = { request: { newContext: () => { asked += 1; press(); return new Promise(() => {}); } } };
    if (before) press();
    const result = await rehearsalCheck.runChecks({ profile: "reopen", baseUrl: "http://127.0.0.1:9", stop: stop.signal }, playwright);
    assert.deepEqual([asked, result.result, result.steps.map((entry) => [entry.name, entry.error])], [before ? 0 : 1, "fail", [["health", "stopped by hand"]]]);
  }
});

test("a refused analysis is named in the result, and no refusal passes", () => {
  const refused = (status, result) => rehearsalCheck.analysisFailure({ status, result })?.stepFacts;
  const reference = "ERR-2184A95F";
  assert.deepEqual(refused("blocked", { status: "blocked", error_code: "DESIGN_REQUIRED", reason_code: "no_quote_basis", error_reference: reference }), { ai_answer: "nothing_to_quote", error_reference: reference });
  assert.deepEqual(refused("blocked", { status: "blocked", error_code: "ANALYSIS_FAILED", error_reference: reference }), { ai_answer: "not_usable", error_reference: reference });
  assert.deepEqual(refused("completed", { status: "drafted", source: "local", ai_failed: true, error_reference: reference }), { ai_answer: "not_usable", error_reference: reference });
  assert.deepEqual(refused("degraded", { status: "drafted", source: "local" }), { ai_answer: "not_usable", error_reference: null });
  assert.deepEqual(refused("blocked", { status: "blocked", error_code: "PRICING_REFERENCE_UNAVAILABLE" }), { ai_answer: "not_an_ai_answer", error_reference: null });
  // Some failed jobs carry their error on the job itself; a reference that is not one is not repeated.
  assert.deepEqual(rehearsalCheck.analysisFailure({ status: "failed", error_code: "ANALYSIS_FAILED", error_reference: "Planted Customer" }).stepFacts, { ai_answer: "not_usable", error_reference: null });
  assert.equal(refused("completed", { status: "drafted", source: "ai" }), undefined);
});

test("an analysis is booked once, and a refused one keeps its answer when its cost is not reported", () => {
  const job = { status: "blocked", result: { reason_code: "no_quote_basis", error_reference: "ERR-2184A95F" } };
  const facts = { ai_answer: "nothing_to_quote", error_reference: "ERR-2184A95F" };
  const settled = (usd, answer) => {
    const budget = new AiBudget({ ok: true, capUsd: 1 });
    let error = null;
    try { rehearsalCheck.settleAnalysis(budget, usd, answer); } catch (thrown) { error = thrown; }
    assert.deepEqual(budget.entries, [{ label: "AI image analysis", usd, source: "quote ai_spend" }]);
    return error;
  };
  const costed = settled(0.06, { job });
  assert.deepEqual(costed.stepFacts, facts);
  assert.match(costed.message, /ended blocked: nothing_to_quote \(ERR-2184A95F\)/);
  const unreported = settled(null, { job });
  assert.ok(unreported instanceof AiCapError);
  assert.deepEqual(unreported.stepFacts, facts);
  assert.match(unreported.message, /did not report the AI cost.*nothing_to_quote/);
  // No answer came at all: the wait's own words stay, and it is not blamed on the AI.
  const late = settled(0, { error: new Error("Timed out waiting for the draft job result.") });
  assert.match(late.message, /^Timed out/);
  assert.deepEqual(late.stepFacts, { ai_answer: "not_an_ai_answer", error_reference: null });
  assert.equal(settled(0.06, { job: { status: "completed", result: { status: "drafted" } } }), null);
  assert.equal(settled(null, { job: { status: "completed", result: { status: "drafted" } } }).stepFacts, undefined);
});

test("one ledger caps the whole run across seed and verify", async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "sqag-ai-ledger-"));
  const ledger = path.join(dir, "ledger.json");
  try {
    const seed = await loadBudget(ledger, { ok: true, capUsd: 1 });
    seed.record("pricing reference enrichment", 0.1, "fixed");
    seed.record("earlier analysis", 0.7, "quote ai_spend");
    await saveBudget(ledger, seed);
    const verify = await loadBudget(ledger, { ok: true, capUsd: 1 });
    assert.equal(verify.spentUsd, 0.8);
    assert.throws(() => verify.admit("AI image analysis"), AiCapError);
    await assert.rejects(loadBudget(ledger, { ok: true, capUsd: 0.5 }), /differs/);
    await fs.writeFile(ledger, "not json");
    await assert.rejects(loadBudget(ledger, { ok: true, capUsd: 1 }), /not a ledger/);
  } finally {
    await fs.rm(dir, { recursive: true, force: true });
  }
});

test("paid-AI profiles refuse to start without the owner's OK flag", () => {
  const rehearsal = ["--base-url", "https://quote-rehearsal.example.test", "--result", "r.json", "--db-guard", "g.json"];
  const refused = [
    [["--profile", "seed"], /--ai-ok/],
    [["--profile", "verify", "--seed-file", "s.json"], /--ai-ok/],
    [["--profile", "seed", "--ai-ok"], /--ai-ledger/],
    [["--profile", "seed", "--ai-ok", "--ai-ledger", "l.json", "--ai-cap-usd", "2"], /at most 1/],
    [["--profile", "seed", "--ai-ok", "--ai-ledger", "l.json", "--ai-cap-usd", "0.5x"], /at most 1/],
    [["--profile", "reopen", "--seed-file", "s.json", "--ai-ok"], /only for paid AI/],
    [["--profile", "verify", "--seed-file", "s.json", "--no-ai", "--ai-ledger", "l.json"], /only for paid AI/],
    [["--profile", "seed", "--ai-ok", "--ai-ledger", "l.json", "--manifest", "m.json"], /live-readonly only/],
  ];
  for (const [args, message] of refused) assert.throws(() => parseArgs([...args, ...rehearsal], env), message, args.join(" "));
  assert.equal(parseArgs(["--profile", "verify", "--seed-file", "s.json", "--no-ai", ...rehearsal], env).noAi, true);
  assert.equal(parseArgs(["--profile", "seed", "--ai-ok", "--ai-ledger", "l.json", ...rehearsal], env).aiCapUsd, 1);
  assert.equal(parseArgs(["--profile", "seed", "--ai-ok", "--ai-ledger", "l.json", "--ai-cap-usd", "0.5", ...rehearsal], env).aiCapUsd, 0.5);
  const live = ["--profile", "live-readonly", "--base-url", "https://quote-internal.example.test", "--result", "r.json"];
  assert.throws(() => parseArgs([...live, "--targets-out", "t.json"], env), /needs --manifest/);
  assert.throws(() => parseArgs([...live, "--manifest", "m.json", "--targets-only"], env), /needs --targets-out/);
  assert.throws(() => parseArgs([...live, "--ai-ok"], env), UsageError);
});

test("live's sign-in goes only to a host that is not a rehearsal; the copy of live gets the run's login", () => {
  const split = {
    ...process.env,
    SQAG_REHEARSAL_LOGIN_EMAIL: "copy-operator" + "@" + "example.test",
    SQAG_REHEARSAL_LOGIN_PASSWORD: "synthetic-copy-run-password",
    SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL: "live-operator" + "@" + "example.test",
    SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD: "synthetic-live-password",
  };
  const walk = (host) => parseArgs(["--profile", "live-readonly", "--base-url", host, "--result", "r.json", "--db-guard", "g.json"], split).credentials.password;
  assert.equal(walk("https://quote-rehearsal-copy.example.test"), "synthetic-copy-run-password");
  assert.equal(walk("https://quote-internal.example.test"), "synthetic-live-password");
  const noLive = { ...split, SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL: "", SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD: "" };
  assert.equal(parseArgs(["--profile", "live-readonly", "--base-url", "https://quote-rehearsal-copy.example.test", "--result", "r.json", "--db-guard", "g.json"], noLive).credentials.password, "synthetic-copy-run-password");
});

test("the walk refuses an unapproved manifest unless it only lists candidates", async () => {
  const copy = ["--profile", "live-readonly", "--base-url", "https://quote-rehearsal-copy.example.test", "--result", "r.json", "--manifest", committedManifest, "--db-guard", await guardFile()];
  await assert.rejects(loadRunInputs(parseArgs(copy, env)), /not approved/);
  const listing = await loadRunInputs(parseArgs([...copy, "--targets-out", "t.json", "--targets-only"], env));
  assert.deepEqual(listing.manifestIds, { ids: [], newest: 3, approved: false });
});

test("live gets no download and no candidate list: those are for the copy of live only", () => {
  const on = (host, ...extra) => () => parseArgs(["--profile", "live-readonly", "--base-url", host, "--result", "r.json", "--manifest", committedManifest, "--db-guard", "g.json", ...extra], env);
  const live = "https://quote-internal.example.test";
  const copy = "https://quote-rehearsal-copy.example.test";
  assert.throws(on(live, "--download-files", "--live-quotes", "w.json"), /copy of live only/);
  assert.throws(on(live, "--targets-out", "t.json"), /copy of live only/);
  // The ids listing runs only with --targets-out, so Pass B on live never opens quotes for it or writes a targets file.
  assert.throws(on(live, "--targets-out", "t.json", "--targets-only"), /copy of live only/);
  assert.throws(on(live, "--expect-files", "a.json", "--targets-only"), /needs --targets-out/);
  assert.equal(on(copy, "--download-files", "--live-quotes", "w.json")().downloadFiles, true);
  // Without the copy's first list nobody can say which quotes came from live.
  assert.throws(on(copy, "--download-files"), /needs --live-quotes/);
  assert.throws(on(live, "--expect-files", "a.json", "--live-quotes", "w.json"), /Pass A only/);
  assert.equal(on(live, "--expect-files", "a.json")().expectFiles, "a.json");
  assert.throws(on(copy, "--download-files", "--expect-files", "a.json"), /not both/);
  assert.throws(() => parseArgs(["--profile", "live-readonly", "--base-url", copy, "--result", "r.json", "--download-files", "--live-quotes", "w.json", "--db-guard", "g.json"], env), /need --manifest/);
  assert.throws(() => parseArgs(["--profile", "reopen", "--seed-file", "s.json", "--base-url", copy, "--result", "r.json", "--download-files"], env), /live-readonly only/);
  // The click probe saves on every click, so it runs only in Pass A on the copy, never on live.
  assert.equal(on(copy, "--download-files", "--live-quotes", "w.json", "--click-budget")().clickBudget, true);
  assert.throws(on(copy, "--click-budget"), /Pass A only/);
  assert.throws(on(live, "--expect-files", "a.json", "--click-budget"), /Pass A only/);
  assert.throws(on(live, "--download-files", "--live-quotes", "w.json", "--click-budget"), /copy of live only/);
});

test("the click probe's saves are answered in the browser and never reach the copy", async () => {
  const readback = { session_id: id(1), updated_at: "t", draft_version: "a".repeat(64), draft_state: { secret: 1 }, draft_files: [{}],
    pricing_ledger: { revision: 4, rows: { "row-1": 2, "row-2": -1, "row-3": "x" } } };
  const body = { session_id: id(1), expected_draft_version: "a".repeat(64), draft_state: { quoteBasisSections: [] } };
  const ack = savedAck(readback, body);
  // The app accepts a save only with these (webapp/static/app.js saveCurrentQuoteSession).
  assert.equal(ack.status, "saved");
  assert.equal(ack.quote_session.session_id, id(1));
  assert.match(ack.quote_session.draft_version, /^[0-9a-f]{64}$/);
  assert.notEqual(ack.quote_session.draft_version, body.expected_draft_version);
  assert.deepEqual(ack.quote_session.pricing_ledger, { revision: 4, rows: { "row-1": 2 } });
  assert.ok(!("draft_state" in ack.quote_session) && !("draft_files" in ack.quote_session));
  // A tick or X's line save (#429) is acknowledged the same way.
  const lineBody = { session_id: id(1), expected_draft_version: "a".repeat(64), lines: [{ section_id: "s", id: "l", source_line_item_id: "", tag: "Exclude" }], line_items: [] };
  const lineAck = savedAck(readback, lineBody);
  assert.equal(lineAck.status, "saved");
  assert.notEqual(lineAck.quote_session.draft_version, lineBody.expected_draft_version);
  assert.deepEqual(lineAck.quote_session.pricing_ledger, ack.quote_session.pricing_ledger);

  const run = { baseUrl: "https://quote-rehearsal-copy.example.test" };
  const stubbed = [];
  const stub = saveStub(run, readback, stubbed);
  const route = (method, url, post = null) => {
    const calls = [];
    return {
      calls,
      request: () => ({ method: () => method, url: () => url, postDataJSON: () => post }),
      continue: async () => { calls.push(["continue"]); },
      abort: async () => { calls.push(["abort"]); },
      fulfill: async (response) => { calls.push(["fulfill", response.status, response.body ? JSON.parse(response.body).status : ""]); },
    };
  };
  const cases = [
    [["GET", run.baseUrl + "/api/quote-sessions"], ["continue"]],
    [["GET", "https://fonts.example.test/a.woff2"], ["continue"]],
    [["POST", run.baseUrl + "/api/quote-sessions", body], ["fulfill", 200, "saved"]],
    [["POST", run.baseUrl + "/api/quote-sessions/line-decisions", lineBody], ["fulfill", 200, "saved"]],
    [["POST", run.baseUrl + "/api/client-events", {}], ["fulfill", 204, ""]],
    [["DELETE", run.baseUrl + "/api/quote-sessions/" + id(1)], ["fulfill", 204, ""]],
    [["POST", "https://other.example.test/api/quote-sessions", body], ["abort"]],
  ];
  for (const [args, expected] of cases) {
    const fake = route(...args);
    await stub(fake);
    assert.deepEqual(fake.calls, [expected], args.slice(0, 2).join(" "));
  }
  assert.deepEqual(stubbed.map((entry) => entry.method), ["POST", "POST", "POST", "DELETE"]);
  assert.ok(stubbed.every((entry) => !entry.path.includes("1111111111")), "ids in stubbed paths are masked");
});

test("writing to a hosted database, or anything on the copy of live, needs a fresh passing production-branch guard", async () => {
  const args = (profile, host, ...extra) => ["--profile", profile, "--base-url", host, "--result", "r.json", ...extra];
  const seed = (host, ...extra) => args("seed", host, "--ai-ok", "--ai-ledger", "l.json", ...extra);
  const rehearsal = "https://quote-rehearsal.example.test";
  const copy = "https://quote-rehearsal-copy.example.test";
  const live = "https://quote-internal.example.test";
  // Refused before any request: the database behind the app may be live's.
  for (const argv of [seed(rehearsal), seed(copy), args("reopen", rehearsal, "--seed-file", "s.json"), args("verify", copy, "--seed-file", "s.json", "--no-ai"), args("live-readonly", copy)]) {
    assert.throws(() => parseArgs(argv, env), /rehearsal_database_url\.py set-service/, argv.join(" "));
  }
  // Live itself and the loopback CI server take no guard: live is read-only and has no rehearsal database.
  assert.equal(needsDbGuard(parseArgs(args("live-readonly", live), env)), false);
  assert.equal(needsDbGuard(parseArgs(args("seed", "http://127.0.0.1:8000", "--allow-loopback-http", "--ai-ok", "--ai-ledger", "l.json"), env)), false);
  // A passing, recent set-service record for this service is read; its service, host and branch name are kept for the result.
  const options = await loadRunInputs(parseArgs(seed(copy, "--db-guard", await guardFile()), env));
  assert.deepEqual(Object.keys(options.dbGuardResult), ["service_name", "host", "endpoint_id", "branch_name", "neon_api", "checked_at"]);
  assert.equal(options.dbGuardResult.branch_name, "rehearsal-copy-abc1234");
  const now = Date.now();
  const refusals = [
    [{ status: "refused", reason: "target is a recorded production endpoint" }, /not a passing set-service record/],
    [{ endpoint_id: undefined }, /names no database endpoint/],
    // A bare guard result proves nothing about what the service was given.
    [{ schema: "sqag-db-guard/v1" }, /not a passing set-service record/],
    [{ checked_at: new Date(now - DB_GUARD_MAX_AGE_MS - 60000).toISOString() }, /older than 12 hours/],
    [{ checked_at: null }, /older than 12 hours/],
    // The record of the other rehearsal service does not cover this app.
    [{ service_name: "quote-rehearsal" }, /another service/],
    [{ service_name: null }, /another service/],
    // A branch Neon's API did not confirm proves nothing about which database the URL names.
    [{ neon_api: "not_checked" }, /neon_api checked/],
    [{ neon_api: undefined }, /neon_api checked/],
    [{ neon_api: "CHECKED" }, /neon_api checked/],
  ];
  for (const [bad, message] of refusals) {
    await assert.rejects(readDbGuard(await guardFile(bad), copy, now), message, JSON.stringify(bad));
  }
  await assert.rejects(readDbGuard(path.join(os.tmpdir(), "no-such-guard.json"), copy), /unreadable/);
});

const hex = (digit) => String(digit).repeat(64);
const available = (digit, size) => ({ exists: true, stale: false, availability: "available", sha256: hex(digit), size_bytes: size });

test("an Excel-only quote (the default) is checked on its XLSX and never fails on the missing PDF", () => {
  // The readback shape of an XLSX-only generation: the PDF is not recorded.
  const excelOnly = { exports: { xlsx: available(1, 900), pdf: { filename: null, exists: false, missing: false, stale: false, availability: "not_recorded" } } };
  assert.deepEqual(exportFacts(excelOnly), {
    xlsx: { available: true, sha256: hex(1), size_bytes: 900 },
    pdf: { available: false, availability: "not_recorded" },
  });
  const stale = { exports: { xlsx: { ...available(1, 900), stale: true }, pdf: available(2, 50) } };
  assert.equal(exportFacts(stale).xlsx.available, false);
  // A file that is not offered keeps its recorded hash and size: two results can be compared without a file.
  assert.deepEqual(exportFacts(readbackOf(unoffered(1, 900))).xlsx, { available: false, availability: "unverified", sha256: hex(1), size_bytes: 900 });
  assert.equal(exportFacts(stale).pdf.available, true);
  assert.deepEqual(exportFacts({}), { xlsx: { available: false, availability: "not_recorded" }, pdf: { available: false, availability: "not_recorded" } });
});

// What the app answers for a saved quote (project_saved in webapp/server.py). The record of a file that is not offered stays
// in the answer.
const SAVED = "2026-11-20T01:00:00Z";
const offered = (n, size) => ({ exists: true, missing: false, stale: false, availability: "available", sha256: hex(n), size_bytes: size });
const unoffered = (n, size) => ({ ...offered(n, size), exists: null, missing: null, availability: "unverified" });
const notMade = { filename: null, exists: false, missing: false, stale: false, availability: "not_recorded" };
const readbackOf = (xlsx, pdf = notMade, { saved = SAVED, generated = true } = {}) => ({ updated_at: saved, status: { quote_generated: generated }, exports: { xlsx, pdf } });
const passAOf = (...copies) => new Map(copies.map((copy, index) => [id(index + 1), { updated_at: copy.updated_at, generated: copy.status.quote_generated, files: exportFacts(copy) }]));
const compared = (copy, live) => compareWithPassA(id(1), live, exportFacts(live), passAOf(copy)).pass_a;

test("Pass B compares live's recorded hashes with Pass A's, unless the quote changed after the copy", () => {
  const copy = readbackOf(offered(1, 900));
  assert.equal(compared(copy, copy), "same files");
  assert.equal(compared(readbackOf(offered(1, 900), offered(2, 40)), readbackOf(offered(1, 900), offered(2, 40))), "same files");
  for (const xlsx of [offered(9, 900), offered(1, 901), { ...offered(1, 900), stale: true }, { ...offered(1, 900), exists: false }, notMade]) {
    assert.throws(() => compared(copy, readbackOf(xlsx)), /xlsx file differs/, JSON.stringify(xlsx));
  }
  assert.throws(() => compared(copy, readbackOf(offered(1, 900), offered(2, 40))), /pdf file differs/);
  assert.equal(compared(copy, readbackOf(offered(9, 900), notMade, { saved: "2026-11-20T02:00:00Z" })), "changed since");
  assert.deepEqual(compareWithPassA(id(2), copy, exportFacts(copy), passAOf(copy)), { pass_a: "not walked" });
});

test("Pass B never calls a quote with no file on either side the same", () => {
  const draft = readbackOf(notMade, notMade, { generated: false });
  assert.equal(compared(draft, draft), "no file on either side");
  // A file on one side only is a difference, offered or only recorded.
  for (const file of [offered(1, 900), unoffered(1, 900)]) {
    assert.throws(() => compared(draft, readbackOf(file)), /xlsx file differs/);
    assert.throws(() => compared(readbackOf(file), draft), /xlsx file differs/);
  }
});

test("Pass B compares the record of a file that the copy did not offer, and stops when it is not Pass A's", () => {
  const files = readbackOf(offered(1, 900), offered(2, 40));
  const withdrawn = readbackOf(unoffered(1, 900), unoffered(2, 40));
  // Offered on the copy and not on live: a finished quote keeps its files whatever is saved in Settings (#167 row 12), so
  // nothing that staff did since explains it. The quote itself did not change.
  assert.throws(() => compared(files, withdrawn), /xlsx file differs/);
  // Withdrawn before the copy was taken, as every picked quote on live was on 28 Dec 2026: offered on neither side.
  assert.equal(compared(withdrawn, withdrawn), "same record");
  const edited = readbackOf({ ...offered(1, 900), stale: true }, { ...offered(2, 40), stale: true }, { generated: false });
  assert.equal(compared(edited, edited), "same record");
  // Withdrawn on the copy and offered on live.
  assert.equal(compared(withdrawn, files), "same record");
  // Only the Excel is offered on both sides: the PDF was compared by its record alone, so the files are not called the same.
  const excelOnly = readbackOf(offered(1, 900), unoffered(2, 40));
  assert.equal(compared(excelOnly, excelOnly), "same record");
  assert.throws(() => compared(excelOnly, readbackOf(offered(1, 900), unoffered(9, 40))), /pdf file differs/);
  for (const [name, live] of Object.entries({
    "another file is recorded": readbackOf(unoffered(9, 900), unoffered(2, 40)),
    "another size is recorded": readbackOf(unoffered(1, 900), unoffered(2, 41)),
    "a record is gone": readbackOf(unoffered(1, 900)),
    "the record holds no hash": readbackOf({ ...unoffered(1, 900), sha256: undefined }, unoffered(2, 40)),
    // The app calls the quote generated only while it finds a stored file that the quote names.
    "no stored file is found": readbackOf(unoffered(1, 900), unoffered(2, 40), { generated: false }),
  })) for (const copy of [files, withdrawn]) assert.throws(() => compared(copy, live), /file differs|no longer counts/, `${name}, ${copy === files ? "offered" : "withdrawn"} on the copy`);
  assert.throws(() => compared(files, readbackOf(offered(1, 900), unoffered(2, 40))), /pdf file differs/, "one file is offered and the other is not");
  assert.throws(() => compared(withdrawn, readbackOf(offered(9, 900), offered(2, 40))), /xlsx file differs/, "another file is offered");
});

test("a quote of the manifest or of Pass A that is missing from live's list goes on only when live says it is gone", async () => {
  const listed = [{ session_id: id(1) }];
  const answers = { [id(2)]: [404, { error: "Not found" }], [id(3)]: [200, { quote_session: { session_id: id(3) } }], [id(4)]: [503, { error_code: "RESULT_NOT_READY" }], [id(5)]: [404, "404 page not found"] };
  const run = (expectedFiles) => ({
    baseUrl: "https://app.example.test", options: { expectedFiles },
    api: { get: async (url) => {
      const [status, body] = answers[url.split("/").at(-1)];
      return { status: () => status, json: async () => { if (typeof body === "string") throw new SyntaxError("not JSON"); return body; } };
    } },
  });
  assert.deepEqual(await goneFromLive(run(new Map()), [id(1), id(2)], listed), [id(2)]);
  // Pass A also walks the newest quotes: one of them that is gone counts the same, and is named once.
  const walkedByA = (...numbers) => run(new Map(numbers.map((n) => [id(n), {}])));
  assert.deepEqual(await goneFromLive(walkedByA(1, 2), [id(1)], listed), [id(2)]);
  assert.deepEqual(await goneFromLive(walkedByA(1, 2), [id(1), id(2)], listed), [id(2)]);
  assert.deepEqual(await goneFromLive(walkedByA(1), [id(1)], listed), []);
  for (const n of [3, 4, 5]) {
    await assert.rejects(goneFromLive(run(new Map()), [id(1), id(n)], listed), /A quote of the manifest or of Pass A is not listed/, `quote ${n}`);
    await assert.rejects(goneFromLive(walkedByA(1, n), [id(1)], listed), /A quote of the manifest or of Pass A is not listed/, `quote ${n}, not picked`);
  }
  // Pass A walks the copy, where nobody may have deleted anything yet.
  await assert.rejects(goneFromLive(run(undefined), [id(1), id(2)], listed), /A quote of the manifest or of Pass A is not listed/);
});

test("Pass B names every picked quote it did not compare, with the reason, and counts both", () => {
  const walked = (quote, pass_a, status = "pass") => ({ name: "quote", status, detail: { id: quote, pass_a } });
  const targets = { name: "walk targets", status: "pass", detail: { gone: [id(6)] } };
  const steps = [targets, walked(id(1), "same files"), walked(id(2), "changed since"), walked(id(3), "no file on either side"), walked(id(4), "same record"), walked(id(8), "same files")];
  assert.deepEqual(comparedFiles([1, 2, 3, 4, 5, 6].map(id), { steps }), {
    compared: 2,
    compared_by_record: [id(4)],
    not_compared: [
      { id: id(2), reason: "changed since" }, { id: id(3), reason: "no file on either side" },
      { id: id(5), reason: "check not finished" }, { id: id(6), reason: "no longer on live" },
    ],
  });
  // A manifest that picks no quote is judged by the newest ones it walked, and by those that are gone.
  assert.deepEqual(comparedFiles([], { steps, targets: [id(8)] }), { compared: 1, compared_by_record: [], not_compared: [{ id: id(6), reason: "no longer on live" }] });
  assert.equal(comparedFiles([], { steps: [], targets: [] }).compared, 0);
});

test("Pass B names a quote that is gone from live though nobody picked it, and does not count it as a picked one", () => {
  const steps = [{ name: "walk targets", status: "pass", detail: { gone: [id(9)] } }, { name: "quote 1", status: "pass", detail: { id: id(1), pass_a: "same files" } }];
  const named = { compared: 1, compared_by_record: [], not_compared: [{ id: id(9), reason: "no longer on live" }] };
  assert.deepEqual(comparedFiles([id(1)], { steps, targets: [id(1)] }), named);
  assert.deepEqual(comparedFiles([], { steps, targets: [id(1)] }), named, "a manifest that picks no quote");
  assert.throws(() => requireCompared(named), (error) => /1 quote.* no longer on live/.test(error.message) && !/Nothing was compared/.test(error.message) && error.stepFacts === named);
});

test("Pass B ends as a pass only when it compared something and no picked quote is gone", () => {
  const facts = (pass_a, gone = []) => comparedFiles([id(1), id(2)], { steps: [
    { name: "walk targets", status: "pass", detail: { gone } }, { name: "quote 1", status: "pass", detail: { id: id(1), pass_a } },
    ...(gone.length ? [] : [{ name: "quote 2", status: "pass", detail: { id: id(2), pass_a: "changed since" } }]),
  ] });
  for (const pass_a of ["same files", "same record"]) {
    assert.equal(requireCompared(facts(pass_a)).compared, 1);
    // Deleted by staff or lost by the release: the app answers the same, so a person has to say which.
    assert.throws(() => requireCompared(facts(pass_a, [id(2)])), (error) => /1 quote.* no longer on live/.test(error.message) && error.stepFacts.not_compared[0].id === id(2), pass_a);
  }
  assert.throws(() => requireCompared(facts("no file on either side")), (error) => /Nothing was compared/.test(error.message) && error.stepFacts.compared === 0);
});

test("Pass B takes only a passing Pass A walk that downloaded the files", async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "sqag-pass-a-"));
  const write = async (body) => { const file = path.join(dir, "a.json"); await fs.writeFile(file, JSON.stringify(body)); return file; };
  const step = { name: "quote 1 reopens read-only", status: "pass", detail: { id: id(1), updated_at: "t", files: { xlsx: { available: true, sha256: hex(1), size_bytes: 9 } } } };
  const good = { schema: "sqag-rehearsal-check/v1", profile: "live-readonly", result: "pass", downloaded_files: true, comparison_format: rehearsalCheck.COMPARISON_FORMAT, saved_on_copy: [], steps: [step] };
  assert.deepEqual([...(await readPassAFiles(await write(good))).keys()], [id(1)]);
  for (const bad of [{ ...good, result: "fail" }, { ...good, downloaded_files: false }, { ...good, profile: "seed" }, { ...good, steps: [] }]) {
    await assert.rejects(readPassAFiles(await write(bad)), UsageError);
  }
  await assert.rejects(readPassAFiles(path.join(dir, "missing.json")), /unreadable/);
  // Scripts that keep other facts of a file: healthy quotes would read as changed files, and 8.5 would then ask for a rollback.
  const { comparison_format: _sign, ...older } = good;
  for (const other of [older, { ...good, comparison_format: rehearsalCheck.COMPARISON_FORMAT + 1 }, { ...good, comparison_format: String(rehearsalCheck.COMPARISON_FORMAT) }]) {
    await assert.rejects(readPassAFiles(await write(other)), (error) => error instanceof UsageError && /same scripts for both passes/.test(error.message));
  }
  // A later walk on the copy, after the UAT saved a quote there: live would read as "changed since", and a healthy release would go back.
  const { saved_on_copy: _saved, ...silent } = good;
  for (const later of [{ ...good, saved_on_copy: [id(1)] }, silent, { ...good, saved_on_copy: 0 }]) {
    await assert.rejects(readPassAFiles(await write(later)), (error) => error instanceof UsageError && /first passing Pass A.*Nothing was checked/.test(error.message));
  }

  // A picked quote that Pass A did not walk stops Pass B before any request.
  const manifest = path.join(dir, "cases.json");
  const picked = async (...ids) => {
    await fs.writeFile(manifest, JSON.stringify({ ...JSON.parse(await fs.readFile(new URL("../deploy/rehearsal/live-cases.json", import.meta.url), "utf8")), approval: { approved: true, approved_at: "2026-11-20", record: "issuecomment-1234567" }, cases: ids.map((quote) => ({ id: quote, reasons: ["generated"] })) }));
    return loadRunInputs({ profile: "live-readonly", manifest, expectFiles: await write(good) });
  };
  await picked(id(1));
  await assert.rejects(picked(id(1), id(2)), (error) => error instanceof UsageError && error.message.includes(id(2)) && !error.message.includes(id(1)));
});

test("a step that a refused save stopped names the answer as soon as the refusal, whatever its body does", async () => {
  const origin = "https://app.example.test";
  const saveAnswered = (status, type, json) => {
    const listeners = {}, page = { on: (name, listener) => { listeners[name] = listener; }, evaluate: async () => ({ busy: "", view: "quote", errors: 0 }) };
    const run = { baseUrl: origin, page, trace: { jobs: [], saves: [], normalizations: [], pending: [], refused: [], saveTimes: [], sequence: 0 } };
    rehearsalCheck.attachTrace(run, page);
    const request = { url: () => `${origin}/api/quote-sessions`, method: () => "POST", postDataJSON: () => ({ draft: 1 }) };
    listeners.request(request);
    listeners.response({ request: () => request, url: request.url, status: () => status, headers: () => ({ "content-type": type }), json });
    return run;
  };
  const never = () => new Promise(() => {});  // the headers are there, the body is still on its way
  for (const [status, type, json] of [[503, "application/json", never], [502, "text/html", async () => { throw new SyntaxError("not JSON"); }]]) {
    const reason = await rehearsalCheck.stepBlockReason(saveAnswered(status, type, json), 0);
    assert.match(reason, new RegExp(`Saves since the click: 1 sent, answers: ${status}\\..*Refused requests: POST /api/quote-sessions ${status}\\.`));
  }
  // The body still reaches the record once it is read.
  const saved = saveAnswered(200, "application/json", async () => ({ status: "saved" }));
  await Promise.all(saved.trace.pending);
  assert.deepEqual([saved.trace.saves, saved.trace.refused], [[{ sequence: 1, status: 200, payload: { draft: 1 }, body: { status: "saved" } }], []]);
});

test("a second Pass A on the same copy walks no quote made there, so Pass B misses only a quote that live lost", async () => {
  const base = ["--profile", "live-readonly", "--base-url", "https://quote-rehearsal-copy.example.test", "--result", "r.json", "--download-files"];
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "sqag-live-quotes-"));
  const [list, cases] = [path.join(dir, "walk-targets.json"), path.join(dir, "cases.json")];
  await fs.writeFile(cases, JSON.stringify({ ...JSON.parse(await fs.readFile(committedManifest, "utf8")), approval: { approved: true, approved_at: "2026-11-20", record: "issuecomment-1234567" }, cases: [{ id: id(1), reasons: ["generated"] }] }));
  const inputs = async (guard = {}) => loadRunInputs(parseArgs([...base, "--manifest", cases, "--live-quotes", list, "--db-guard", await guardFile(guard)], env));
  const write = async (ids, copy) => fs.writeFile(list, JSON.stringify(targetsDocument(ids, [], copy, SAVED_UNTIL)));
  const thisCopy = rehearsalCheck.copyIdentity({ dbGuardResult: { endpoint_id: "ep-quiet-copy-a1b2c3", branch_name: "rehearsal-copy-abc1234" } });
  await write([1, 2, 3, 4].map(id), thisCopy);
  const options = await inputs();
  // On the copy: the four quotes of live, then three that the seed, a check and the test there made, which are the newest.
  const own = [1, 2, 3, 4, 7, 8, 9].map((n) => ({ session_id: id(n), updated_at: `2026-11-0${n}` }));
  const walked = walkTargets(options.manifestIds.ids, rehearsalCheck.cameFromLive(options, own), options.manifestIds.newest);
  assert.deepEqual(walked, [id(1), id(4), id(3), id(2)]);
  const passB = (...onLive) => goneFromLive({ baseUrl: "https://app.example.test", options: { expectedFiles: new Map(walked.map((quote) => [quote, {}])) },
    api: { get: async () => ({ status: () => 404, json: async () => ({ error: "Not found" }) }) } }, options.manifestIds.ids, onLive.map((n) => ({ session_id: id(n) })));
  assert.deepEqual(await passB(1, 2, 3, 4), [], "a healthy live");
  assert.deepEqual(await passB(1, 2, 4), [id(3)], "live lost a quote nobody picked");
  // A quote of live that the UAT saved on the copy is walked, and named: it is no longer as live has it.
  const reads = (savedAt) => [{ id: id(1), updated_at: "2026-11-20T00:00:00.000900Z" }, { id: id(2), updated_at: "2026-11-20T00:00:00Z" }, { id: id(4), updated_at: savedAt }];
  assert.deepEqual(rehearsalCheck.savedOnCopy(reads("2026-11-04T10:00:00Z"), options.liveList), []);
  for (const savedAt of ["2026-11-20T00:00:00.001Z", "2026-11-25T15:02:54.309221Z", null, "no time"]) {
    assert.deepEqual(rehearsalCheck.savedOnCopy(reads(savedAt), options.liveList), [id(4)], String(savedAt));
  }
  assert.equal(rehearsalCheck.newestSave([...own, { session_id: id(5) }, { session_id: id(6), updated_at: "2026-11-20T00:00:00.000900Z" }]), SAVED_UNTIL);
  assert.equal(rehearsalCheck.newestSave([]), null);
  // Pass B on live takes every quote of the login, as before.
  assert.deepEqual(rehearsalCheck.cameFromLive({}, own), own);

  // The same database under its other address is the same copy: its first list is taken, and a later listing never writes over it.
  const pooled = await inputs({ host: "ep-quiet-copy-a1b2c3-pooler.example.test" });
  const first = await fs.readFile(list, "utf8");
  const relisted = listingRun(list);
  relisted.options.copyId = pooled.copyId;
  await assert.rejects(rehearsalCheck.writeWalkTargets(relisted, [id(1)], own, SAVED_LATER, async () => ({ status: {} })), /keep that file/);
  assert.equal(await fs.readFile(list, "utf8"), first);

  // No list, one of another copy or of older scripts, or one without a picked quote: nothing starts.
  const refused = (error) => error instanceof UsageError && /not a quote list of this copy/.test(error.message);
  await assert.rejects(inputs({ branch_name: "rehearsal-copy-def5678" }), refused);
  await assert.rejects(inputs({ endpoint_id: "ep-other-copy-a1b2c3" }), refused);
  for (const text of ["{", "null", JSON.stringify(targetsDocument([id(1)], [], undefined, SAVED_UNTIL)), JSON.stringify({ ...targetsDocument([id(1)], [], thisCopy, SAVED_UNTIL), quote_ids: ["a name"] }), JSON.stringify(targetsDocument([], [], thisCopy, SAVED_UNTIL)), JSON.stringify(targetsDocument([id(1)], [], thisCopy, null))]) {
    await fs.writeFile(list, text);
    await assert.rejects(inputs(), refused, text);
  }
  await write([id(2)], thisCopy);
  await assert.rejects(inputs(), (error) => error instanceof UsageError && error.message.includes(`lacks 1 picked quote(s): ${id(1)}`));
  await fs.rm(list);
  await assert.rejects(inputs(), refused);
});

test("the click check also starts on an app from before quotes opened without their pictures", async (t) => {
  const { picturesHere } = await import("../scripts/lib/basis-click-probe.mjs");
  t.after(() => { delete globalThis.draftFileContents; });
  const waits = async (contents) => {
    globalThis.draftFileContents = contents;
    let ready;
    await picturesHere({ waitForFunction: async (settled) => { ready = settled(); } });
    return !ready;
  };
  // There the pictures come with the quote, as in the release of 2 January 2027, so there is nothing to wait for.
  assert.equal(await waits({}), false);
  assert.equal(await waits({ picturesAreComing: () => true }), true);
  assert.equal(await waits({ picturesAreComing: () => false }), false);
});

function fakeRoute(method, url) {
  const calls = [];
  return {
    calls,
    request: () => ({ method: () => method, url: () => url }),
    continue: async () => { calls.push("continue"); },
    abort: async () => { calls.push("abort"); },
  };
}

test("the browser guard sends only reads and the sign-in form, and any refused write fails the walk", async () => {
  const run = { baseUrl: "https://quote-internal.example.test", readOnly: { writes: [], blocked: [] } };
  const guard = browserGuard(run);
  const cases = [
    ["GET", "/api/quote-sessions", "continue"], ["HEAD", "/static/app.js", "continue"], ["POST", "/login", "continue"],
    ["POST", "/api/quote-sessions", "abort"], ["PUT", "/api/x", "abort"], ["PATCH", "/api/x", "abort"],
    ["DELETE", "/api/quote-sessions/quote-aaaaaaaaaaaaaaaaaaaaaaaa", "abort"], ["POST", "/api/jobs", "abort"],
  ];
  for (const [method, pathname, expected] of cases) {
    const route = fakeRoute(method, run.baseUrl + pathname);
    await guard(route);
    assert.deepEqual(route.calls, [expected], `${method} ${pathname}`);
  }
  const otherOrigin = fakeRoute("POST", "https://other.example.test/login");
  await guard(otherOrigin);
  assert.deepEqual(otherOrigin.calls, ["abort"]);
  assert.equal(run.readOnly.blocked.length, 6);
  assert.ok(run.readOnly.blocked.every((entry) => !entry.path.includes("aaaaaaaaaaaaaaaa")), "ids in refused paths are masked");
  assert.throws(() => assertNoWriteAttempted(run.readOnly), /tried 6 writes/);
  assert.deepEqual(assertNoWriteAttempted({ writes: [{ method: "POST", path: "/login" }], blocked: [] }), { refused_writes: 0, sign_in_posts: 1 });
  assert.throws(() => assertNoWriteAttempted({ writes: [{ method: "POST", path: "/api/x" }], blocked: [] }), /other than the sign-in/);
});

function runScript(args) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [script, ...args], { cwd: root, env, windowsHide: true });
    let stderr = "";
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.once("error", reject);
    child.once("close", (code) => resolve({ code, stderr }));
  });
}

test("a new quote waits until the run's last quote save has left the app's save window", () => {
  assert.equal(quoteSaveWaitMs([], 1_000_000), 0);
  assert.equal(quoteSaveWaitMs([900_000], 1_000_000), 0);
  assert.equal(quoteSaveWaitMs([940_000, 990_000], 1_000_000), 50_000);
  assert.equal(quoteSaveWaitMs([1_000_000], 1_000_000), 60_000);
});

// A page whose page-size control sends the given requests when it changes.
function pagingPage(value, sends) {
  const listeners = new Set();
  return {
    selected: [],
    on(event, fn) { if (event === "request") listeners.add(fn); },
    off(event, fn) { if (event === "request") listeners.delete(fn); },
    waitForTimeout: async () => {},
    locator(selector) {
      assert.equal(selector, "#dashboardPageSizeSelect:enabled");
      const page = this;
      return {
        waitFor: async () => {},
        inputValue: async () => value,
        async selectOption(option) {
          page.selected.push(option);
          for (const method of sends) for (const fn of listeners) fn({ method: () => method });
        },
      };
    },
  };
}

test("showing all quotes on the dashboard fails the run if it sends anything but a read", async () => {
  const readOnly = pagingPage("5", ["GET"]);
  assert.equal(await showAllSessions(readOnly), true);
  assert.deepEqual(readOnly.selected, ["0"]);
  await assert.rejects(showAllSessions(pagingPage("5", ["GET", "POST"])), /1 request\(s\) that are not reads: POST/);
  const already = pagingPage("0", ["POST"]);
  assert.equal(await showAllSessions(already), false);
  assert.deepEqual(already.selected, []);
});

test("a refused AI OK or manifest exits before any request", async () => {
  const server = http.createServer((request, response) => { server.hits += 1; response.end("{}"); });
  server.hits = 0;
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const origin = `http://127.0.0.1:${server.address().port}`;
  try {
    const seed = await runScript(["--profile", "seed", "--base-url", origin, "--allow-loopback-http", "--result", path.join(os.tmpdir(), "unused.json")]);
    assert.equal(seed.code, 2);
    assert.match(seed.stderr, /--ai-ok/);
    const walk = await runScript(["--profile", "live-readonly", "--base-url", origin, "--allow-loopback-http", "--result", path.join(os.tmpdir(), "unused.json"), "--manifest", committedManifest]);
    assert.equal(walk.code, 2);
    assert.match(walk.stderr, /not approved/);
    assert.equal(server.hits, 0);
  } finally {
    server.close();
  }
});

// The page checks on markup shaped like the app's basis review surface
// (webapp/static/app.js; the same selectors scripts/playwright-basis-review-regressions.mjs uses).
test("the page checks catch a block without its own tick and X, an empty booth box and a missing quantity box", async () => {
  const { chromium } = await import("playwright");
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    const block = (section, actions, lines) => `<div class="basis-review-item"><div class="basis-section-heading"><h4>${section}</h4>${actions}</div><ul>${lines}</ul></div>`;
    const both = '<button data-basis-section-action="Include"></button><button data-basis-section-action="Exclude"></button>';
    const line = (section, index, box) => `<li><button data-basis-section="${section}" data-basis-line-index="${index}" data-basis-tag="Exclude"></button>${box ? '<button data-basis-quantity-edit>1 sqm</button>' : ""}</li>`;
    const render = async (surface, sections) => page.setContent(`<div id="basisReviewSurface">${surface}</div><script>
      window.state = { quoteBasisSections: ${JSON.stringify(sections)} };
      window.normalizeBasisTag = (tag) => (tag === "Exclude" ? "Exclude" : tag === "Confirm" ? "Confirm" : "Include");
    </script>`);
    const sections = [{ id: "s1", lines: [{ tag: "Include", quantity: "" }, { tag: "Include", quantity: 2 }, { tag: "Exclude", quantity: "" }] }, { id: "s2", lines: [{ tag: "Include" }] }];
    await render(block("s1", both, line("s1", 0, true) + line("s1", 1, false) + line("s1", 2, false)) + block("s2", both, line("s2", 0, true))
      + '<div class="basis-visual-display">Detected booth<br>Booth size 6m x 6m (36 sqm)</div>', sections);
    assert.deepEqual(await basisPageChecks(page), { blocks: 2, bad_blocks: 0, booth_boxes: 1, empty_booth_boxes: 0, blank_quantity_lines: 2, missing_quantity_boxes: 0 });
    await render(block("s1", '<button data-basis-section-action="Include"></button>', line("s1", 0, false) + line("s1", 1, false) + line("s1", 2, false))
      + block("s2", both + both, line("s2", 0, true)) + '<div class="basis-visual-display">Detected booth</div>', sections);
    assert.deepEqual(await basisPageChecks(page), { blocks: 2, bad_blocks: 2, booth_boxes: 1, empty_booth_boxes: 1, blank_quantity_lines: 2, missing_quantity_boxes: 1 });
    await page.setContent("<main></main>");
    assert.deepEqual(await basisPageChecks(page), { blocks: 0, bad_blocks: 0, booth_boxes: 0, empty_booth_boxes: 0, blank_quantity_lines: 0, missing_quantity_boxes: 0 });
  } finally {
    await browser.close();
  }
});

// The two largest real quotes' sizes and clicks on the copy of live (#390 hold 8), then the CI job's
// reopened quote with its real saves: character counts only. What their lines cost was not read then, so it is worked out
// from their number of lines: two flags on a line, and the entry of a line and its row in a line save.
const lineCosts = (lines) => ({ line_flags_bytes: lines * 48, row_marks_bytes: 0, line_request_bytes: lines * 280, price_check_bytes: 0, basis_flags_bytes: 0, restored_ticks_bytes: 0 });
const measuredQuotes = [
  { sizes: { quote_bytes: 145344, quote_as_text_bytes: 157700, browser_copy_bytes: 305149, restored_key_bytes: 157538, sections_bytes: 26872, basis_bytes: 7860, view_bytes: 668, ...lineCosts(54) }, clicks: [350222, 350686, 351609, 352076, 352073], idle: 27336, burst: [4, 1, 1431126] },
  { sizes: { quote_bytes: 209210, quote_as_text_bytes: 229500, browser_copy_bytes: 440527, restored_key_bytes: 229332, sections_bytes: 29071, basis_bytes: 8248, view_bytes: 668, ...lineCosts(41) }, clicks: [486763], idle: 29071, burst: [5, 0, 2435538] },
  { sizes: { quote_bytes: 224430, quote_as_text_bytes: 247640, browser_copy_bytes: 473873, restored_key_bytes: 247551, sections_bytes: 23372, basis_bytes: 3596, view_bytes: 668, ...lineCosts(60) }, clicks: [505105, 505158], idle: 23372, burst: [5, 0, 2526786], savingClicks: [2339189, 2342143, 2342829, 2343234] },
];
// `saves`: how many line saves (#429) the sample sent, or the saves themselves.
function judged(sample, saves, budget) {
  const posts = Array.isArray(saves) ? saves : Array.from({ length: saves }, () => ({ files: 0, lineSave: true, bytes: 600 }));
  saves = posts.length;
  const failures = [];
  const changing = sample.changingClicks ?? 1;
  const clicks = sample.clicks ?? 1;
  clickProbe.judgeClickCounts({
    group: "Review", action: "click", clicks, expectedClicks: clicks, changingClicks: changing, idleClicks: clicks - changing, ignoredClicks: 0,
    clickQuoteLocalStorageWrites: changing, quoteLocalStorageWrites: changing + saves, writers: [], indexedDbPuts: 0, basisRenders: 0, matchesFullRender: true,
    rebuiltRows: 0, keptRows: 40, serialisedBytes: 0, encodedBytes: 0, lateSaves: 0, ...sample,
  }, posts, budget, (ok, message) => { if (!ok) failures.push(message.replace(/^\w+:\w+ /, "")); });
  return failures;
}

test("the click budget follows the browser copy a click writes, and fails on a second copy of the quote", () => {
  const tooMuch = ["serialised too much data"];
  for (const { sizes, clicks, idle, burst, savingClicks = [] } of measuredQuotes) {
    const budget = clickProbe.quoteClickBudget(sizes);
    for (const serialisedBytes of clicks) {
      // The old budget followed the draft state, which is half of what one click writes on a reopened quote.
      assert.ok(serialisedBytes > Math.max(256 * 1024, Math.ceil(1.25 * sizes.quote_bytes)));
      assert.deepEqual(judged({ serialisedBytes }, 0, budget), [], "one copy of the quote");
      assert.deepEqual(judged({ serialisedBytes: serialisedBytes + sizes.browser_copy_bytes }, 0, budget), tooMuch, "a second browser copy");
      assert.deepEqual(judged({ serialisedBytes: serialisedBytes + sizes.quote_bytes }, 0, budget), tooMuch, "a second draft copy");
    }
    // A click with nothing to change writes nothing; it may not copy the quote either.
    assert.deepEqual(judged({ changingClicks: 0, serialisedBytes: idle }, 0, budget), []);
    assert.deepEqual(judged({ changingClicks: 0, serialisedBytes: idle + sizes.browser_copy_bytes }, 0, budget), tooMuch);
    // A burst: one copy for each click that changed something, however many clicks there were.
    const [changing, idleClicks, serialisedBytes] = burst;
    const fast = { clicks: changing + idleClicks, changingClicks: changing };
    assert.deepEqual(judged({ ...fast, serialisedBytes }, 0, budget), []);
    assert.deepEqual(judged({ ...fast, serialisedBytes: serialisedBytes + sizes.quote_bytes }, 0, budget), tooMuch);
    // Clicks with their real whole-quote save, before #429: within the whole-quote budget, but a tick or X now saves only its lines.
    const whole = [{ files: 0, lineSave: false, bytes: 1300000 }];
    for (const saving of savingClicks) {
      assert.deepEqual(judged({ serialisedBytes: saving }, whole, budget), ["saved the whole quote instead of only its lines"], "a whole-quote save");
      assert.deepEqual(judged({ serialisedBytes: saving + sizes.quote_bytes }, whole, budget), [...tooMuch, "saved the whole quote instead of only its lines"], "a seventh draft copy in a save");
    }
    // A click with its line save: the click and the browser copy the acknowledgement writes. A copy of the
    // draft in the save goes over, as do more saves than a burst may make and a line save carrying the quote.
    const lineSaving = clicks[0] + sizes.browser_copy_bytes;
    assert.deepEqual(judged({ serialisedBytes: lineSaving }, 1, budget), [], "one line save");
    assert.deepEqual(judged({ serialisedBytes: lineSaving + sizes.quote_bytes }, 1, budget), tooMuch, "a draft copy in a line save");
    assert.deepEqual(judged({ serialisedBytes: 2 * lineSaving - clicks[0] }, 2, budget), [...tooMuch, "saved the quote more than once"]);
    assert.deepEqual(judged({ serialisedBytes: lineSaving }, [{ files: 0, lineSave: true, bytes: sizes.quote_bytes }], budget), ["sent a line save larger than its lines need"]);
    // What the workspace view holds never adds to a budget.
    assert.deepEqual(clickProbe.quoteClickBudget({ ...sizes, view_bytes: 400000 }), budget);
  }
});

// The whole probe of made-up quotes on 26 Dec 2026 (#260 row 26), opened as Pass A opens a real one: characters only.
// Each click: its group and action, how many clicks changed the quote, what they and their save serialised, and the size
// of the save. `setAsideAt`: the tick that sets Output aside, with its whole-quote save; `after`: the quote's sizes then.
const probedQuotes = [
  { name: "3 lines, not confirmed",
    sizes: { quote_bytes: 14312, browser_copy_bytes: 31031, sections_bytes: 1065, basis_bytes: 357, line_flags_bytes: 188, row_marks_bytes: 48, line_request_bytes: 1015, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 66659, 454], ["Matched:line_tick", 1, 66788, 465], ["Matched:block_cross", 1, 66683, 454], ["Matched:block_tick", 1, 66788, 465],
      ["Matched:burst", 5, 202403, 1049],
    ] },
  { name: "2 list-priced rows in Output",
    sizes: { quote_bytes: 33729, browser_copy_bytes: 76408, sections_bytes: 2218, basis_bytes: 585, line_flags_bytes: 135, row_marks_bytes: 440, line_request_bytes: 2797, price_check_bytes: 1406 },
    setAsideAt: 5, after: { quote_bytes: 40009, browser_copy_bytes: 85545, sections_bytes: 2216, basis_bytes: 584, line_flags_bytes: 137, row_marks_bytes: 260, line_request_bytes: 2797, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 165051, 454], ["Matched:line_tick", 1, 165156, 465], ["Matched:block_cross", 1, 165289, 692], ["Matched:block_tick", 1, 165499, 714],
      ["Unmatched:line_cross", 0, 2218, 0], ["Unmatched:line_tick", 1, 412079, 40792], ["Unmatched:block_cross", 1, 177614, 535], ["Unmatched:block_tick", 1, 179459, 1729],
      ["Matched:burst", 5, 538324, 1019], ["Unmatched:burst", 5, 538089, 1291],
    ] },
  { name: "24 list-priced rows and 4 lines of its own X'd",
    sizes: { quote_bytes: 178674, browser_copy_bytes: 411651, sections_bytes: 11045, basis_bytes: 1884, line_flags_bytes: 619, row_marks_bytes: 1496, line_request_bytes: 8797, price_check_bytes: 9528 },
    setAsideAt: 5, after: { quote_bytes: 221073, browser_copy_bytes: 465971, sections_bytes: 11043, basis_bytes: 1883, line_flags_bytes: 621, row_marks_bytes: 1131, line_request_bytes: 8797, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 882048, 453], ["Matched:line_tick", 1, 882149, 463], ["Matched:block_cross", 1, 883245, 1647], ["Matched:block_tick", 1, 883866, 1710],
      ["Unmatched:line_cross", 0, 11045, 0], ["Unmatched:line_tick", 1, 2236194, 221856], ["Unmatched:block_cross", 1, 952488, 535], ["Unmatched:block_tick", 1, 954333, 1729],
      ["Matched:burst", 5, 2880355, 953], ["Unmatched:burst", 5, 2880085, 1291],
    ] },
  { name: "8 list-priced lines and 12 of its own, not confirmed",
    sizes: { quote_bytes: 62089, browser_copy_bytes: 132463, sections_bytes: 5465, basis_bytes: 1282, line_flags_bytes: 829, row_marks_bytes: 1416, line_request_bytes: 7461, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 277623, 453], ["Matched:line_tick", 1, 277748, 463], ["Matched:block_cross", 1, 277932, 690], ["Matched:block_tick", 1, 278166, 711],
      ["Unmatched:line_cross", 1, 278048, 534], ["Unmatched:line_tick", 1, 278295, 594], ["Unmatched:block_cross", 1, 282211, 4036], ["Unmatched:block_tick", 1, 285164, 4756],
      ["Unmatched:burst", 5, 853262, 1291],
    ] },
  { name: "8 list-priced rows, 12 lines of its own X'd",
    sizes: { quote_bytes: 87950, browser_copy_bytes: 199376, sections_bytes: 6027, basis_bytes: 1294, line_flags_bytes: 267, row_marks_bytes: 1416, line_request_bytes: 7461, price_check_bytes: 3632 },
    setAsideAt: 5, after: { quote_bytes: 105469, browser_copy_bytes: 223775, sections_bytes: 6025, basis_bytes: 1293, line_flags_bytes: 269, row_marks_bytes: 1237, line_request_bytes: 7461, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 426538, 453], ["Matched:line_tick", 1, 426639, 463], ["Matched:block_cross", 1, 426777, 691], ["Matched:block_tick", 1, 426983, 712],
      ["Unmatched:line_cross", 0, 6027, 0], ["Unmatched:line_tick", 1, 1076933, 106252], ["Unmatched:block_cross", 1, 460721, 535], ["Unmatched:block_tick", 1, 466888, 4757],
      ["Unmatched:burst", 5, 1398820, 1291],
    ] },
  { name: "90 lines in one block, not confirmed",
    sizes: { quote_bytes: 348464, browser_copy_bytes: 734835, sections_bytes: 33876, basis_bytes: 5419, line_flags_bytes: 4371, row_marks_bytes: 4664, line_request_bytes: 26717, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 1527326, 454], ["Matched:line_tick", 1, 1527456, 465], ["Matched:block_cross", 1, 1553143, 21796], ["Matched:block_tick", 1, 1564809, 22783],
      ["Unmatched:line_cross", 0, 36126, 0], ["Unmatched:line_tick", 1, 1542783, 594], ["Unmatched:block_cross", 1, 1542558, 534], ["Unmatched:block_tick", 1, 1544400, 1728],
      ["Matched:burst", 5, 4700714, 954], ["Unmatched:burst", 5, 4700449, 1291],
    ] },
  { name: "100 lines of its own ticked without a price",
    sizes: { quote_bytes: 360014, browser_copy_bytes: 841418, sections_bytes: 16795, basis_bytes: 3532, line_flags_bytes: 291, row_marks_bytes: 9644, line_request_bytes: 40637, price_check_bytes: 698 },
    setAsideAt: 4, after: { quote_bytes: 447150, browser_copy_bytes: 958435, sections_bytes: 16797, basis_bytes: 3533, line_flags_bytes: 289, row_marks_bytes: 9637, line_request_bytes: 40637, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 1718674, 520], ["Matched:line_tick", 1, 1718672, 520], ["Matched:block_cross", 1, 1718672, 520], ["Matched:block_tick", 1, 1718674, 520],
      ["Unmatched:line_cross", 1, 4540478, 447933], ["Unmatched:line_tick", 1, 1950161, 599], ["Unmatched:block_cross", 1, 1984371, 32597], ["Unmatched:block_tick", 1, 2006772, 38597],
      ["Unmatched:burst", 5, 5938023, 1303],
    ] },
  { name: "60 lines of 500 characters",
    sizes: { quote_bytes: 578245, browser_copy_bytes: 1287470, sections_bytes: 43192, basis_bytes: 33219, line_flags_bytes: 211, row_marks_bytes: 344, line_request_bytes: 17902, price_check_bytes: 78636 },
    setAsideAt: 9, after: { quote_bytes: 750643, browser_copy_bytes: 1540387, sections_bytes: 43190, basis_bytes: 33218, line_flags_bytes: 213, row_marks_bytes: 258, line_request_bytes: 17902, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 3067675, 520], ["Matched:line_tick", 1, 3067676, 520], ["Matched:block_cross", 1, 3067678, 521], ["Matched:block_tick", 1, 3067677, 521],
      ["Review:line_cross", 1, 3067643, 476], ["Review:line_tick", 1, 3067633, 474], ["Review:block_cross", 1, 3071164, 3867], ["Review:block_tick", 1, 3071023, 3839],
      ["Unmatched:line_cross", 0, 43192, 0], ["Unmatched:line_tick", 1, 7649603, 751426], ["Unmatched:block_cross", 1, 3258807, 535], ["Unmatched:block_tick", 1, 3260653, 1729],
      ["Review:burst", 5, 9864175, 992], ["Unmatched:burst", 5, 9863657, 1291],
    ] },
  { name: "100 list-priced rows",
    sizes: { quote_bytes: 677067, browser_copy_bytes: 1564748, sections_bytes: 40983, basis_bytes: 6178, line_flags_bytes: 2291, row_marks_bytes: 5144, line_request_bytes: 29542, price_check_bytes: 37536 },
    setAsideAt: 5, after: { quote_bytes: 844225, browser_copy_bytes: 1775351, sections_bytes: 40981, basis_bytes: 6177, line_flags_bytes: 2293, row_marks_bytes: 3937, line_request_bytes: 29542, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 3347390, 453], ["Matched:line_tick", 1, 3347493, 463], ["Matched:block_cross", 1, 3352887, 5949], ["Matched:block_tick", 1, 3355385, 6206],
      ["Unmatched:line_cross", 0, 40983, 0], ["Unmatched:line_tick", 1, 8512275, 845008], ["Unmatched:block_cross", 1, 3618365, 535], ["Unmatched:block_tick", 1, 3620208, 1729],
      ["Matched:burst", 5, 10937852, 953], ["Unmatched:burst", 5, 10937580, 1291],
    ] },
  { name: "60 catalogue lines of 500 characters",
    sizes: { quote_bytes: 1014616, browser_copy_bytes: 2225784, sections_bytes: 109468, basis_bytes: 32136, line_flags_bytes: 1411, row_marks_bytes: 344, line_request_bytes: 17785, price_check_bytes: 76600 },
    setAsideAt: 9, after: { quote_bytes: 1246951, browser_copy_bytes: 2536669, sections_bytes: 109466, basis_bytes: 32135, line_flags_bytes: 1413, row_marks_bytes: 258, line_request_bytes: 17785, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 4998103, 520], ["Matched:line_tick", 1, 4998101, 520], ["Matched:block_cross", 1, 4998100, 520], ["Matched:block_tick", 1, 4998102, 520],
      ["Review:line_cross", 1, 4998035, 453], ["Review:line_tick", 1, 4998037, 454], ["Review:block_cross", 1, 5012121, 14537], ["Review:block_tick", 1, 5012121, 14537],
      ["Unmatched:line_cross", 0, 109468, 0], ["Unmatched:line_tick", 1, 12619739, 1247734], ["Unmatched:block_cross", 1, 5313317, 535], ["Unmatched:block_tick", 1, 5315161, 1729],
      ["Review:burst", 5, 16160121, 928], ["Unmatched:burst", 5, 16159694, 1291],
    ] },
  { name: "24 list-priced rows, saved the old way",
    sizes: { quote_bytes: 171423, browser_copy_bytes: 396083, sections_bytes: 10346, basis_bytes: 1709, line_flags_bytes: 619, row_marks_bytes: 1152, line_request_bytes: 7285, price_check_bytes: 9528 },
    saved: { draft_bytes: 206044, rendered_rows_bytes: 34816 },
    clicks: [
      ["Matched:line_cross", 1, 849514, 453], ["Matched:line_tick", 1, 849616, 463], ["Matched:block_cross", 1, 850709, 1646], ["Matched:block_tick", 1, 851333, 1710],
      ["Matched:burst", 5, 2646272, 953],
    ] },
  { name: "54 lines like the largest real quote, not confirmed",
    sizes: { quote_bytes: 143359, browser_copy_bytes: 303442, sections_bytes: 13718, basis_bytes: 5713, line_flags_bytes: 1724, row_marks_bytes: 528, line_request_bytes: 14659, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 645556, 453], ["Matched:line_tick", 1, 645683, 463], ["Matched:block_cross", 1, 645870, 690], ["Matched:block_tick", 1, 646101, 711],
      ["Review:line_cross", 1, 645928, 481], ["Review:line_tick", 1, 645943, 479], ["Review:block_cross", 1, 648876, 2882], ["Review:block_tick", 1, 648991, 2862],
      ["Review:burst", 5, 1967423, 1010],
    ] },
  { name: "41 lines and 24 rows like the other largest, saved the old way",
    sizes: { quote_bytes: 231626, browser_copy_bytes: 517664, sections_bytes: 13462, basis_bytes: 3356, line_flags_bytes: 575, row_marks_bytes: 1314, line_request_bytes: 11599, price_check_bytes: 8800 },
    saved: { draft_bytes: 262557, rendered_rows_bytes: 32041 },
    setAsideAt: 9, after: { quote_bytes: 275216, browser_copy_bytes: 577143, sections_bytes: 13456, basis_bytes: 3353, line_flags_bytes: 581, row_marks_bytes: 1042, line_request_bytes: 11599, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 1099470, 454], ["Matched:line_tick", 1, 1099571, 464], ["Matched:block_cross", 1, 1100183, 1169], ["Matched:block_tick", 1, 1100598, 1211],
      ["Review:line_cross", 0, 13462, 0], ["Review:line_tick", 1, 1099857, 480], ["Review:block_cross", 1, 1099864, 482], ["Review:block_tick", 1, 1100108, 743],
      ["Unmatched:line_cross", 0, 13458, 0], ["Unmatched:line_tick", 1, 2793439, 275999], ["Unmatched:block_cross", 1, 1183127, 535], ["Unmatched:block_tick", 1, 1184431, 1351],
      ["Matched:burst", 5, 3576615, 951], ["Unmatched:burst", 5, 3576341, 1291],
    ] },
  // On 28 Dec 2026 (#260 row 28): healthy quotes the check failed until it counted a line's tag in the basis text, what ticks
  // wrote in the restore key, and the second look at a price whose words the row no longer has.
  { name: "245 lines in one block",
    sizes: { quote_bytes: 923565, browser_copy_bytes: 2133152, sections_bytes: 98048, basis_bytes: 11220, line_flags_bytes: 581, row_marks_bytes: 0, basis_flags_bytes: 245, restored_ticks_bytes: 834, line_request_bytes: 66185, price_check_bytes: 75232 },
    clicks: [
      ["Matched:line_cross", 1, 4712733, 520], ["Matched:line_tick", 1, 4712730, 520], ["Matched:block_cross", 1, 4712733, 520], ["Matched:block_tick", 1, 4712731, 520],
      ["Review:line_cross", 1, 4712701, 482], ["Review:line_tick", 1, 4712693, 480], ["Review:block_cross", 1, 10584278, 925084], ["Review:block_tick", 1, 10577422, 924349],
      ["Review:burst", 5, 14934958, 1011],
    ] },
  { name: "212 lines of its own in one block, ticked without a price",
    sizes: { quote_bytes: 747593, browser_copy_bytes: 1748134, sections_bytes: 34516, basis_bytes: 8313, line_flags_bytes: 515, row_marks_bytes: 19716, basis_flags_bytes: 212, restored_ticks_bytes: 21299, line_request_bytes: 81509, price_check_bytes: 698 },
    setAsideAt: 4, after: { quote_bytes: 933781, browser_copy_bytes: 1997751, sections_bytes: 34518, basis_bytes: 8314, line_flags_bytes: 513, row_marks_bytes: 19709, basis_flags_bytes: 211, restored_ticks_bytes: 21289, line_request_bytes: 81509, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 3569402, 520], ["Matched:line_tick", 1, 3569401, 520], ["Matched:block_cross", 1, 3569402, 520], ["Matched:block_tick", 1, 3569403, 520],
      ["Unmatched:line_cross", 1, 9473365, 934564], ["Unmatched:line_tick", 1, 4066084, 594], ["Unmatched:block_cross", 1, 9705513, 936675], ["Unmatched:block_tick", 1, 9865989, 954271],
      ["Unmatched:burst", 5, 12506334, 1291],
    ] },
  { name: "24 rows whose price was given for the bracketed words",
    sizes: { quote_bytes: 218637, browser_copy_bytes: 502347, sections_bytes: 14700, basis_bytes: 2444, line_flags_bytes: 635, row_marks_bytes: 2198, basis_flags_bytes: 8, restored_ticks_bytes: 3041, line_request_bytes: 13433, price_check_bytes: 20452 },
    setAsideAt: 8, after: { quote_bytes: 268552, browser_copy_bytes: 567619, sections_bytes: 14702, basis_bytes: 2445, line_flags_bytes: 633, row_marks_bytes: 1912, basis_flags_bytes: 7, restored_ticks_bytes: 2728, line_request_bytes: 13433, price_check_bytes: 0 },
    clicks: [
      ["Matched:line_cross", 1, 1113483, 454], ["Matched:line_tick", 1, 1113584, 464], ["Matched:block_cross", 1, 1114676, 1647], ["Matched:block_tick", 1, 1115298, 1710],
      ["Review:line_cross", 1, 1114080, 482], ["Review:line_tick", 1, 1114072, 480], ["Review:block_cross", 1, 1114081, 482], ["Review:block_tick", 1, 1114070, 480],
      ["Unmatched:line_cross", 1, 2723155, 269335], ["Unmatched:line_tick", 1, 1162539, 604], ["Unmatched:block_cross", 1, 1162317, 544], ["Unmatched:block_tick", 1, 1162537, 604],
      ["Matched:burst", 5, 3514943, 953], ["Unmatched:burst", 5, 3515870, 1378],
    ] },
].map((quote) => {
  // The quotes of 26 December were probed before these two sizes were read: without them their budgets are only tighter.
  const read = (sizes) => sizes && { basis_flags_bytes: 0, restored_ticks_bytes: 0, ...sizes };
  return { ...quote, sizes: read(quote.sizes), after: read(quote.after) };
});
const probedSamples = ({ sizes, setAsideAt = Infinity, after, clicks }) => clicks.map(([click, changing, recordedBytes, saved], index) => {
  const [group, action] = click.split(":");
  const outputSetAside = index === setAsideAt ? 1 : 0;
  // As probeOpenQuote judges them: the tick that sets Output aside is judged on the sizes after it.
  const held = index < setAsideAt ? sizes : after;
  // The page these were probed on still checked each priced Output row at every click that changed something (#445 row 87).
  const serialisedBytes = recordedBytes - changing * clickProbe.PRICE_CHECKS * held.price_check_bytes;
  return { click, held, outputSetAside, posts: saved ? [{ files: 0, lineSave: saved < held.quote_bytes / 2, bytes: saved }] : [],
    sample: { group, action, clicks: action === "burst" ? 5 : 1, changingClicks: changing, serialisedBytes, outputSetAside } };
});

test("every click of quotes of many shapes fits its budget, and one extra copy of the quote goes over", () => {
  const tooMuch = ["serialised too much data"];
  for (const quote of probedQuotes) {
    for (const { click, held, sample, posts } of probedSamples(quote)) {
      const budget = clickProbe.quoteClickBudget(held);
      const name = quote.name + ", " + click;
      assert.deepEqual(judged(sample, posts, budget), [], name);
      assert.deepEqual(judged({ ...sample, serialisedBytes: sample.serialisedBytes + held.quote_bytes }, posts, budget), tooMuch, name + ": one extra draft copy");
      assert.deepEqual(judged({ ...sample, serialisedBytes: sample.serialisedBytes + held.browser_copy_bytes }, posts, budget), tooMuch, name + ": one extra browser copy");
    }
  }
});

test("a click that checks the prices of Output's rows goes over, on a quote where some prices take a second look", () => {
  const { sizes, clicks } = probedQuotes.at(-1);
  const budget = clickProbe.quoteClickBudget(sizes);
  // As recorded: the page checked them for Output's hidden buttons then.
  for (const [click, changing, serialisedBytes, saved] of clicks.slice(0, 4)) {
    assert.deepEqual(judged({ changingClicks: changing, serialisedBytes }, [{ files: 0, lineSave: true, bytes: saved }], budget), ["serialised too much data"], click);
  }
});

test("only a click that sets Output aside may save the whole quote, and only once", () => {
  const wholeQuote = "saved the whole quote instead of only its lines";
  const setAside = probedQuotes.flatMap((quote) => probedSamples(quote).filter((entry) => entry.outputSetAside).map((entry) => ({ name: quote.name, ...entry })));
  assert.ok(setAside.length >= 3);
  for (const { name, held, sample, posts } of setAside) {
    const budget = clickProbe.quoteClickBudget(held);
    assert.deepEqual(judged({ ...sample, outputSetAside: 0 }, posts, budget), [wholeQuote], name + ": any other tick");
    assert.deepEqual(judged(sample, [...posts, ...posts], budget), ["saved the quote more than once"], name + ": two saves");
  }
});

// A quote saved by an older version also holds the rendered copy of its Output rows, which would leave room for a doubled draft.
test("the largest draft an opened quote may have leaves out the rendered Output rows an older version saved", () => {
  const rows = (count) => Array.from({ length: count }, (_, index) => ({ source_basis_line_id: "row-" + index, description: "Synthetic round table " + index }));
  const draft = { quoteDetails: { note: "x".repeat(4000) }, outputRows: rows(24), pricingMatches: [] };
  const size = JSON.stringify(draft).length;
  const limit = clickProbe.openedDraftLimit(draft);
  assert.ok(limit >= 1.7 * size && limit < 2 * size, String(limit));
  assert.equal(clickProbe.openedDraftLimit({ ...draft, pricingMatches: rows(200) }), limit);
  // Without Output rows the page still saves them.
  const waiting = { ...draft, outputRows: [], pricingMatches: rows(200) };
  assert.ok(clickProbe.openedDraftLimit(waiting) >= 1.7 * JSON.stringify(waiting).length);
  // The made-up quotes saved the old way: a second copy of the draft they open with goes over.
  for (const { name, saved, sizes } of probedQuotes.filter((quote) => quote.saved)) {
    const bare = { outputRows: [{}], pricingMatches: [], fill: "" };
    const old = { ...bare, fill: "x".repeat(saved.draft_bytes - saved.rendered_rows_bytes - JSON.stringify(bare).length), pricingMatches: ["y".repeat(saved.rendered_rows_bytes - 2)] };
    assert.equal(JSON.stringify(old).length, saved.draft_bytes, name);
    const oldLimit = clickProbe.openedDraftLimit(old);
    assert.ok(sizes.quote_bytes <= oldLimit && 2 * sizes.quote_bytes > oldLimit, name);
  }
});

test("a click that changed nothing must have had nothing to change, and a change must be written", () => {
  const budget = clickProbe.quoteClickBudget(measuredQuotes[0].sizes);
  const idle = { changingClicks: 0, serialisedBytes: 1 };
  const tooMany = "wrote the quote to browser storage more than once per click that changed it";
  const outside = "wrote the quote to browser storage outside the click and its save";
  const unwritten = "changed the quote without writing it to browser storage";
  assert.deepEqual(judged(idle, 0, budget), []);
  assert.deepEqual(judged({ ...idle, idleClicks: 0, ignoredClicks: 1 }, 0, budget), ["changed nothing although a line it acts on was not in that state yet"]);
  assert.deepEqual(judged({ ...idle, clickQuoteLocalStorageWrites: 1, quoteLocalStorageWrites: 1 }, 0, budget), [tooMany, outside]);
  assert.deepEqual(judged({ clickQuoteLocalStorageWrites: 0, quoteLocalStorageWrites: 0 }, 0, budget), [unwritten]);
  assert.deepEqual(judged({ clickQuoteLocalStorageWrites: 2, quoteLocalStorageWrites: 2 }, 0, budget), [tooMany, outside]);
  // A slow click's own write may come after the click phase; a save's acknowledgement never stands in for it.
  assert.deepEqual(judged({ clickQuoteLocalStorageWrites: 0 }, 1, budget), []);
  assert.deepEqual(judged({ clickQuoteLocalStorageWrites: 0, quoteLocalStorageWrites: 1 }, 1, budget), [unwritten]);
});

test("a quote save sent after the click window fails, whenever it is answered", () => {
  const budget = clickProbe.quoteClickBudget(measuredQuotes[2].sizes);
  assert.deepEqual(judged({}, 1, budget), []);
  assert.deepEqual(judged({ lateSaves: 1 }, 1, budget), ["sent a quote save after the 1500 ms click window"]);
});

test("every size a byte budget adds is bounded by something the page cannot raise", () => {
  const over = (sizes, limit) => {
    const failures = [];
    clickProbe.judgeQuoteSizes({ rendered_rows_bytes: 0, output_rows_bytes: 0, ...sizes }, limit, (ok, message) => { if (!ok) failures.push(message); });
    return failures;
  };
  const inDraft = "the draft is larger than the quote it was opened from allows";
  const inCopy = "the browser copy holds the quote more than once beside its restore key";
  const inKey = "the browser copy's restore key is larger than one copy of the quote";
  const inView = "the workspace view holds more than ids and dashboard choices";
  // The small seeded CI quote too: no allowance is as large as its draft.
  const small = { quote_bytes: 18570, quote_as_text_bytes: 20450, browser_copy_bytes: 39834, restored_key_bytes: 20344, sections_bytes: 505, basis_bytes: 122, view_bytes: 668, ...lineCosts(1) };
  for (const sizes of [...measuredQuotes.map((quote) => quote.sizes), small]) {
    const limit = Math.floor(1.75 * sizes.quote_bytes);
    const more = (name, amount) => ({ ...sizes, [name]: sizes[name] + amount });
    assert.deepEqual(over(sizes, limit), []);
    assert.deepEqual(over(more("browser_copy_bytes", sizes.quote_bytes), limit), [inCopy], "a second draft in the copy");
    assert.deepEqual(over(more("browser_copy_bytes", Math.ceil(0.24 * sizes.quote_bytes) + 8192), limit), [inCopy], "a quarter of a draft in the copy");
    assert.deepEqual(over(more("browser_copy_bytes", sizes.restored_key_bytes), limit), [inCopy], "a second restore key");
    assert.deepEqual(over({ ...more("browser_copy_bytes", sizes.restored_key_bytes), restored_key_bytes: 2 * sizes.restored_key_bytes }, limit), [inKey], "a key that holds the quote twice");
    assert.deepEqual(over({ ...more("view_bytes", sizes.restored_key_bytes) }, limit), [inView], "the restore key in the view");
    assert.deepEqual(over({ ...sizes, quote_bytes: 2 * sizes.quote_bytes, quote_as_text_bytes: 2 * sizes.quote_as_text_bytes, browser_copy_bytes: sizes.browser_copy_bytes + sizes.quote_bytes }, limit), [inDraft], "a second draft in the draft");
  }
  // The copy also keeps the rendered Output rows: counted in full, never more than the draft's own.
  const confirmed = { ...small, quote_bytes: 332153, quote_as_text_bytes: 368191, browser_copy_bytes: 749582, restored_key_bytes: 368092, rendered_rows_bytes: 47422, output_rows_bytes: 46000, ...lineCosts(60), price_check_bytes: 20000 };
  const inRows = "the browser copy's rendered Output rows are larger than the quote's Output rows";
  assert.deepEqual(over(confirmed, 420000), []);
  assert.deepEqual(over({ ...confirmed, rendered_rows_bytes: 0 }, 420000), [inCopy]);
  assert.deepEqual(over({ ...confirmed, browser_copy_bytes: 749582 + 332153 }, 420000), [inCopy], "a second draft in the copy");
  assert.deepEqual(over({ ...confirmed, browser_copy_bytes: 749582 + 332153, rendered_rows_bytes: 47422 + 332153 }, 420000), [inRows], "a second draft among the rendered rows");
  // Rows and lines cannot be counted up until their allowance hides a copy of the quote.
  const hides = "the allowances for rows and lines are as large as the quote";
  for (const name of ["line_flags_bytes", "row_marks_bytes", "basis_flags_bytes", "restored_ticks_bytes", "line_request_bytes", "price_check_bytes"]) assert.deepEqual(over({ ...small, [name]: small.quote_bytes }, small.quote_bytes), [hides], name);
  for (const { name, sizes, after } of probedQuotes) for (const held of [sizes, after ?? sizes]) assert.ok(clickProbe.rowAndLineAllowance(held) < held.quote_bytes, name);
  // A missing or unreadable limit fails; it never means no limit.
  for (const limit of [undefined, Number.NaN, 0]) assert.deepEqual(over(small, limit), [inDraft]);
});

// The lock facts on a page with the app's own names (webapp/static/app.js) and its strict compare.
test("the Customer step facts name every checkpoint difference and why the current checkpoint is unavailable", async () => {
  const { chromium } = await import("playwright");
  const source = await fs.readFile(path.join(root, "webapp", "static", "app.js"), "utf8");
  const cut = (from) => source.slice(source.indexOf(from), source.indexOf("\n}\n", source.indexOf(from)) + 3);
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    const digest = `sha256:${"a".repeat(64)}`;
    const facts = async (saved, current, reference = { digest_sha256: digest }) => {
      await page.setContent(`<button id="quoteBasisButton" class="is-locked"></button><script>
        window.isPlainObject = (value) => Boolean(value) && typeof value === "object" && !Array.isArray(value);
        ${cut("function quoteCommercialStrictDataEqual(")}
        window.state = { quoteSessionId: "quote-1", customerStepCheckpoint: ${saved}, customerStepCheckpointSaveBusy: false };
        window.PRICING_REFERENCE_DIGEST_RE = /^sha256:[a-f0-9]{64}$/;
        window.customerStepCheckpointWithAddedFieldDefaults = (value) => value;
        window.customerStepCheckpointForCurrent = () => (${current});
        window.safeQuoteSessionId = (value) => value;
        window.currentBrowserRecoveryScope = () => "scope";
        window.currentPricingReference = () => (${JSON.stringify(reference)});
        window.missingCustomerFields = () => [];
        window.quoteCommercialReviewRequired = () => false;
        window.pendingPricingReferenceSelectionChanged = () => false;
        window.stepUnfinishedReason = () => "Click Next in Customer to save this step before continuing.";
      </script>`);
      return rehearsalCheck.customerStepFacts(page);
    };
    const saved = '{ recoveryScope: "a", customer: { project: { title: "t" } } }';
    const copyOnly = await facts(saved, '{ recoveryScope: "b", customer: { project: { title: "t" } } }');
    assert.deepEqual([copyOnly.differs, copyOnly.copy_only], [["recoveryScope"], true]);
    // A field only the current checkpoint has locks the quote in the app even when its value is
    // undefined, at any level, so it is never the copy's own secret alone.
    for (const [current, field] of [
      ['{ recoveryScope: "b", customer: { project: { title: "t", added: undefined } } }', "customer.project.added"],
      ['{ recoveryScope: "b", added: undefined, customer: { project: { title: "t" } } }', "added"],
    ]) {
      const extra = await facts(saved, current);
      assert.deepEqual([extra.differs.includes(field), extra.copy_only], [true, false], `${field}: ${extra.differs}`);
    }
    // No current checkpoint because the reference's digest is malformed: the facts say so.
    const malformed = await facts(saved, "null", { digest_sha256: "sha256:bad" });
    assert.deepEqual([malformed.current_unavailable, malformed.copy_only], [["reference_digest"], false]);
    assert.deepEqual((await facts(saved, "null", null)).current_unavailable, ["pricing_reference"]);
    // Every fact's name survives scrub, so a failure message names it.
    for (const name of Object.keys(copyOnly)) assert.ok(rehearsalCheck.scrub(`facts {"${name}":true}`).includes(`"${name}"`), name);
  } finally {
    await browser.close();
  }
});
