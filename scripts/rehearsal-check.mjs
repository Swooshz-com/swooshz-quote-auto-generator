#!/usr/bin/env node
// Remote checks for the internal redeploy rehearsal and the live read-only check.
// Run order and setup: docs/internal-uat-coolify-deploy.md, "Internal redeployment flow".
//
//   node scripts/rehearsal-check.mjs --profile seed|verify|reopen|design-file|live-readonly
//        --base-url https://<host> --result <file.json>
//        [--seed-file <seed result.json>] [--asset-out <app.js file>] [--no-ai]
//        [--design-file <made-up booth.blend> [--helper-off]]
//        [--ai-ok --ai-ledger <run ledger.json> [--ai-cap-usd 1]]
//        [--manifest deploy/rehearsal/live-cases.json [--targets-out <file.json> [--targets-only]]
//         [--download-files --live-quotes <targets file> [--click-budget] | --expect-files <Pass A result.json>]]
//        [--db-guard <rehearsal_database_url.py set-service record.json>]
//        [--allow-loopback-http [--file-storage]]
//
// Database guard: a writing profile (seed, verify, reopen, design-file) on any non-loopback
// host, and every run on the copy of live (a host that says rehearsal-copy),
// needs --db-guard: the record of scripts/rehearsal_database_url.py set-service
// for the service under test (the first label of --base-url), passed and at most
// 12 hours old. That script is the only way the doc sets a rehearsal service's
// SQAG_DATABASE_URL: it runs the production-branch guard
// (scripts/neon_branch_guard.py) on the very URL it writes to Coolify and
// refuses live's endpoint or any endpoint but the guarded branch's. This check
// cannot see the database behind the app; it relies on the URL having been set
// only that way, never by hand. The record's service, host and branch name go
// into the result.
//
// Paid AI (seed's pricing-reference enrichment, verify's image analysis) needs
// --ai-ok and a ledger file shared by every check in the run; the run stops
// before a call that could pass the cap (at most US$1, scripts/lib/ai-budget.mjs).
// verify --no-ai needs neither.
//
// design-file sends a made-up .blend as staff do: added on Upload of a new quote, saved and analysed (one paid analysis). It
// fails unless the app said that it was reading the 3D file and gives the booth the size it has. --design-file is the
// models/booth.blend of the helper's build. The analysis has as long as the app gives its 3D helper, on top of the time of
// an analysis of a picture; an analysis without a 3D file keeps its own limit. When the page takes no 3D files, the result is
// "not_tested", never a pass, and the exit code is 3.
// --helper-off first does the same without the helper: a .blend must be refused in the app's own words, unpaid, and a picture
// analysed (a second paid analysis). Stopping and starting the helper stays the operator's: the script says when, and goes on
// at Enter or at the file it names. A run that ends before its last analysis passed says helper_left_off. Live has no such
// case: like every writing profile, this one refuses a live host.
// Started straight, Ctrl+C fails the step in hand and the check still writes its result and says what is left; a second one
// ends it at once. Started through `toolkit env run` on Windows, as live-readonly on live is, the first one ends it at once,
// with no result.
// live-readonly with --manifest is the live-data walk (Pass A on the copy of
// live, Pass B on live): it reopens the manifest quotes and the newest quotes
// the login owns, checks their files, blocks, booth box and quantity boxes,
// and fails if anything tried to write. --targets-out writes the targets file:
// first the copy ids (the manifest quotes and every other quote the login owns,
// at most 50, from the quote list alone), then the manifest candidates, which
// open each listed quote. On a fresh copy of live that opening fails until the
// bucket copy has run on the ids file, so the run order is: --targets-only,
// copy, --targets-only again (docs/internal-uat-coolify-deploy.md, step 8.1).
// --targets-only stops after the targets file. That first list, made before
// anything writes to the copy, says which quotes came from live: Pass A takes it
// as --live-quotes and walks no other quote, so one that a check or a test made
// on the copy is never looked for on live. A list of another copy is refused.
// Its result names each walked quote that was saved on the copy since that list
// (saved_on_copy): Pass B refuses such a result, as live never had that save.
// Downloads write a telemetry row on the server, so only Pass A (a rehearsal
// host) may pass --download-files: it fetches each available export and checks
// its bytes against the recorded hash. Pass B on live downloads nothing: it
// compares each quote's recorded export hashes with Pass A's (--expect-files).
// Its last line says how many picked quotes it compared, names those of them
// compared by their record alone (their files are not offered), and names each
// one it did not compare, with the reason. A file or a record that differs stops
// it; it fails at its end when a quote that Pass A walked, picked or not, is no
// longer on live, or when it compared nothing. Both passes need the same
// scripts: a Pass A result of others is refused before the walk. --targets-out
// and --download-files are refused on any host that does not say rehearsal.
// --click-budget (Pass A only) runs the Quote Basis click probe
// (scripts/lib/basis-click-probe.mjs, the CI click-budget job's) on the largest
// manifest quotes, in a separate browser where every save is answered locally
// and counted, so the copy stays unchanged. Exact counts fail the walk;
// timings are recorded only. Every quote is probed even when one fails, and a
// failed step keeps its facts. Never on live: a click there would save.
//
// Credentials come from the environment only, never arguments:
//   SQAG_REHEARSAL_LOGIN_EMAIL, SQAG_REHEARSAL_LOGIN_PASSWORD: the rehearsal app's
//     sign-in for seed, verify and reopen (the rehearsal host has no proxy auth,
//     so the app's sign-in is its access control), and for live-readonly on a
//     rehearsal host (Pass A on the copy of live, with the copy's run login)
//   SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL, SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD:
//     the operator's live sign-in for live-readonly on any other host, fed from the laptop credential
//     store with `toolkit env run`, so rehearsal logins never reach live
//   SQAG_REHEARSAL_LIVE_HOSTS (comma-separated hosts that writing profiles refuse)
// live-readonly is read-only on every channel the script opens: the browser
// context and every API request context allow only GET and HEAD (plus the
// browser's sign-in form POST), and anything else is refused and recorded.
// A loopback host skips the "must say rehearsal" rule and needs
// --allow-loopback-http, so never tunnel a live app to localhost.
// Rehearsal and live run database storage, where generation needs a saved
// company profile, so seed saves one and every new quote selects it.
// --file-storage (loopback test servers only) is for a file-storage server,
// which cannot save company profile layouts and does not need one.
// The result file holds metadata only: step status, timings, opaque ids and hashes.
import { signIn } from "./internal-password-browser-test.mjs";
import { pdfFontNames, unexpectedPdfFonts, validatePdf, validateXlsx } from "./lib/artifact-checks.mjs";
import { AI_CAP_MAX_USD, AI_PRICING_ENRICHMENT_USD, AiCapError, loadBudget, reportedUsd, saveBudget } from "./lib/ai-budget.mjs";
import { copyTargets, derivedReasons, listedOnCopy, ManifestError, MAX_CANDIDATES, targetsDocument, validateManifest, walkTargets } from "./lib/live-cases.mjs";
import { DesignFile, DesignFileError, HELPER_DOWN, measuredBooth, NOT_SWITCHED_ON, pageTakesDesigns, READING_STAGE } from "./lib/design-file.mjs";
import { onCtrlC } from "./lib/ctrl-c.mjs";
import { showDrawnBooth } from "./lib/drawn-booth.mjs";
import { saysGone } from "./lib/live-run-answer.mjs";
import { OperatorError, OperatorSteps } from "./lib/operator-step.mjs";
import { LINE_SAVE_ROUTE, WHOLE_QUOTE_SAVE_ROUTE, openedDraftLimit, probeOpenQuote, quoteSavePost } from "./lib/basis-click-probe.mjs";
import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const fixtureDir = path.join(root, "tests", "fixtures", "quote-generator", "pricing-references", "synthetic-exhibition-fixture-pricing");
const layoutFixture = path.join(root, "tests", "fixtures", "quote-generator", "profiles", "synthetic-exhibition-fixture-template", "quotation-layout.xlsx");
const RESULT_SCHEMA = "sqag-rehearsal-check/v1";
// What a walk keeps of each file for the comparison of Pass B with Pass A. Raise it when exportFacts or the comparison
// changes. A result without it was made by older scripts, some of which kept no hash of a file that is not offered.
export const COMPARISON_FORMAT = 1;
const PROFILES = ["seed", "verify", "reopen", "design-file", "live-readonly"];
const VALUE_FLAGS = new Set(["--profile", "--base-url", "--result", "--seed-file", "--asset-out", "--manifest", "--targets-out", "--ai-ledger", "--ai-cap-usd", "--expect-files", "--live-quotes", "--db-guard", "--design-file"]);
const BOOLEAN_FLAGS = new Map([
  ["--no-ai", "noAi"], ["--allow-loopback-http", "allowLoopbackHttp"], ["--file-storage", "fileStorage"],
  ["--ai-ok", "aiOk"], ["--targets-only", "targetsOnly"], ["--download-files", "downloadFiles"], ["--click-budget", "clickBudget"], ["--helper-off", "helperOff"],
]);
const REHEARSAL_LOGIN_ENV = { email: "SQAG_REHEARSAL_LOGIN_EMAIL", password: "SQAG_REHEARSAL_LOGIN_PASSWORD" };
const LIVE_LOGIN_ENV = { email: "SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL", password: "SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD" };
const CREDENTIAL_ENV = [...Object.values(REHEARSAL_LOGIN_ENV), ...Object.values(LIVE_LOGIN_ENV)];
const READ_METHODS = new Set(["GET", "HEAD"]);
const WRITE_HELPERS = ["post", "put", "patch", "delete"];
const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "[::1]"]);
const PACK_ID = "rehearsal-synthetic-pricing";
const PACK_LABEL = "Rehearsal Synthetic Pricing";
// Database storage mode refuses generation without a saved company profile that
// carries a quotation layout, so the seed saves one and every new quote selects it.
// The server assigns a new profile its id, so the seed finds it again by label.
const COMPANY_PROFILE_ID = "rehearsal-synthetic-company"; // requested id; database mode assigns its own
const COMPANY_PROFILE_LABEL = "Rehearsal Synthetic Company";
const COMPANY_PROFILE_PREFIX = "company:";
const XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
const CUSTOMER = "Rehearsal Synthetic Customer";
const PROJECT = "Rehearsal Synthetic Exhibition";
const COMPANY = "Rehearsal Synthetic Fabrication";
const SIGNATORY = "Rehearsal Signatory";
const STAMP_LABEL = "Company stamp";
// The app limits quote saves per client over a rolling window (the server's
// RATE_LIMIT_WINDOW_SECONDS, sent back as Retry-After). One quote's whole flow
// fits in a window, so a run starts another quote only once its own earlier
// saves have left the window, and never meets the limit.
const QUOTE_SAVE_WINDOW_MS = 60000;
const TERMINAL = ["completed", "degraded", "needs_review", "blocked", "failed"];
const AI_DRAFT_TIMEOUT_MS = 240000;
const IMAGE_ANALYSIS = "AI image analysis";
const DESIGN_ANALYSIS = "AI analysis of a 3D file";
const HELPER_STEPS = { stopped: "helper-stopped", started: "helper-started" };
const GENERATION_TIMEOUT_MS = 120000;
const SAVE_TIMEOUT_MS = 30000;
// How long a step of the page may wait for the app's answer to its save before it counts as stuck. A slow server still
// answers: one of CI's took more than 30 s (run 50603363045, 20 Dec 2026).
const STEP_SAVE_TIMEOUT_MS = 120000;
// The pricing-reference save runs AI enrichment on a real server (about 36 s
// on the d07c910 rehearsal), so it gets a longer limit than other saves.
export const PRICING_SAVE_TIMEOUT_MS = 120000;

export class UsageError extends Error {}
export class ReadOnlyViolation extends Error {}

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

// Error text in the result never carries URLs, emails or long tokens.
function scrubText(value) {
  return String(value?.message || value || "unknown error")
    .replace(/[a-z][a-z0-9+.-]*:\/\/\S+/gi, "<url>")
    .replace(/\S+@\S+/g, "<email>")
    .replace(/[A-Za-z0-9+/=_-]{32,}/g, "<token>")
    .replace(/[\r\n]+/g, " ");
}

export function scrub(value) {
  return scrubText(value).slice(0, 400);
}

export function parseArgs(argv, env = process.env) {
  const credentialValues = CREDENTIAL_ENV.map((name) => env[name]).filter((value) => typeof value === "string" && value.length >= 4);
  const options = { noAi: false, allowLoopbackHttp: false, fileStorage: false, aiOk: false, targetsOnly: false };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = String(argv[index]);
    if (credentialValues.some((value) => arg.includes(value))) {
      throw new UsageError("a credential was passed as an argument; credentials come from the environment only");
    }
    const equals = arg.startsWith("--") ? arg.indexOf("=") : -1;
    const flag = equals > 0 ? arg.slice(0, equals) : arg;
    if (BOOLEAN_FLAGS.has(flag) && equals < 0) {
      options[BOOLEAN_FLAGS.get(flag)] = true;
    } else if (VALUE_FLAGS.has(flag)) {
      const value = equals > 0 ? arg.slice(equals + 1) : argv[++index];
      if (typeof value !== "string" || !value || value.startsWith("--")) throw new UsageError(`${flag} needs a value`);
      if (credentialValues.some((secret) => value.includes(secret))) {
        throw new UsageError("a credential was passed as an argument; credentials come from the environment only");
      }
      options[flag.slice(2).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = value;
    } else if (/pass|secret|token|user|email|login|auth|cred/i.test(flag)) {
      throw new UsageError("credentials come from the environment only, never arguments");
    } else {
      throw new UsageError("unknown argument (not shown)");
    }
  }
  if (!PROFILES.includes(options.profile)) throw new UsageError(`--profile must be one of ${PROFILES.join(", ")}`);
  if (!options.baseUrl) throw new UsageError("--base-url is required");
  if (!options.result) throw new UsageError("--result is required");
  if (["verify", "reopen"].includes(options.profile) && !options.seedFile) throw new UsageError(`--seed-file is required for ${options.profile}`);
  if (options.fileStorage && !options.allowLoopbackHttp) throw new UsageError("--file-storage is only for a loopback test server");
  checkWalkFlags(options);
  checkDesignFlags(options);
  checkAiFlags(options);
  options.baseUrl = checkBaseUrl(options.baseUrl, options.profile, options.allowLoopbackHttp, env);
  checkWalkHost(options);
  if (needsDbGuard(options) && !options.dbGuard) {
    throw new UsageError("this run writes to a rehearsal database: set the service's database URL with scripts/rehearsal_database_url.py set-service and pass --db-guard <its record>");
  }
  options.credentials = readCredentials(env, loginNames(options.profile, options.baseUrl));
  return options;
}

// Credentials follow the host: the live sign-in only ever goes to a host that
// does not say rehearsal, so Pass A's walk on the copy of live (a rehearsal
// host) signs in with the copy's run-only login, never live's password.
export function loginNames(profile, baseUrl) {
  if (profile !== "live-readonly") return REHEARSAL_LOGIN_ENV;
  return new URL(baseUrl).hostname.toLowerCase().includes("rehearsal") ? REHEARSAL_LOGIN_ENV : LIVE_LOGIN_ENV;
}

function checkWalkFlags(options) {
  const walk = options.profile === "live-readonly";
  if (!walk && (options.manifest || options.targetsOut || options.targetsOnly)) {
    throw new UsageError("--manifest, --targets-out and --targets-only are for live-readonly only");
  }
  if (!walk && (options.downloadFiles || options.expectFiles)) {
    throw new UsageError("--download-files and --expect-files are for live-readonly only");
  }
  if (options.targetsOut && !options.manifest) throw new UsageError("--targets-out needs --manifest");
  if (options.targetsOnly && !options.targetsOut) throw new UsageError("--targets-only needs --targets-out");
  if ((options.downloadFiles || options.expectFiles) && !options.manifest) throw new UsageError("--download-files and --expect-files need --manifest");
  if (options.downloadFiles && options.expectFiles) throw new UsageError("use --download-files (Pass A) or --expect-files (Pass B), not both");
  if (options.downloadFiles && !options.liveQuotes) {
    throw new UsageError("--download-files needs --live-quotes <targets file>: the copy's first list (--targets-only) says which quotes came from live");
  }
  if (options.liveQuotes && !options.downloadFiles) throw new UsageError("--live-quotes is for Pass A only (live-readonly with --download-files)");
  if (options.clickBudget && !(walk && options.downloadFiles)) {
    throw new UsageError("--click-budget is for Pass A only (live-readonly with --download-files on the copy of live)");
  }
}

function checkDesignFlags(options) {
  if (options.profile === "design-file") {
    if (!options.designFile) throw new UsageError("profile design-file needs --design-file <the made-up booth.blend>");
  } else if (options.designFile || options.helperOff) {
    throw new UsageError("--design-file and --helper-off are for profile design-file only");
  }
}

// Writes on the server (telemetry rows for downloads, full quote reads for the
// candidate list) are only for the copy of live or a loopback test server.
function checkWalkHost(options) {
  if (!(options.downloadFiles || options.targetsOut)) return;
  const host = new URL(options.baseUrl).hostname.toLowerCase();
  if (!(LOOPBACK_HOSTS.has(host) || host.includes("rehearsal"))) {
    throw new UsageError("--download-files and --targets-out are for the copy of live only (a host that says rehearsal)");
  }
}

// Writing to a hosted database, or anything on the copy of live, needs the record
// that the service's database URL was set from the guarded branch.
export function needsDbGuard(options) {
  const host = new URL(options.baseUrl).hostname.toLowerCase();
  if (LOOPBACK_HOSTS.has(host)) return false;
  return options.profile !== "live-readonly" || host.includes("rehearsal-copy");
}

export const DB_GUARD_MAX_AGE_MS = 12 * 60 * 60 * 1000;

// --db-guard is the record of scripts/rehearsal_database_url.py set-service: the
// service's SQAG_DATABASE_URL was written from a URL the production-branch guard
// passed, and that service is the app under test (its host's first label).
export async function readDbGuard(file, baseUrl, now = Date.now()) {
  let record;
  try {
    record = JSON.parse(await fs.readFile(file, "utf8"));
  } catch {
    throw new UsageError("--db-guard is unreadable");
  }
  if (record?.schema !== "sqag-db-url-set/v1" || record.status !== "pass") {
    throw new UsageError("--db-guard is not a passing set-service record: the database may be live's, so nothing was sent");
  }
  const checked = Date.parse(String(record.checked_at || ""));
  if (!Number.isFinite(checked) || checked > now + 60000 || now - checked > DB_GUARD_MAX_AGE_MS) {
    throw new UsageError("--db-guard is older than 12 hours or undated: run the guard and set-service again");
  }
  const service = new URL(baseUrl).hostname.toLowerCase().split(".")[0];
  if (!record.service_name || record.service_name !== service) {
    throw new UsageError("--db-guard is for another service than --base-url");
  }
  if (typeof record.endpoint_id !== "string" || !record.endpoint_id) {
    throw new UsageError("--db-guard names no database endpoint: run the guard and set-service again");
  }
  if (record.neon_api !== "checked") {
    throw new UsageError("--db-guard does not say neon_api checked (Neon's API did not confirm the branch): run the guard with the Neon key and set-service again");
  }
  return { service_name: record.service_name, host: String(record.host || ""), endpoint_id: record.endpoint_id, branch_name: record.branch_name ?? null, neon_api: String(record.neon_api || ""), checked_at: record.checked_at };
}

// Paid AI runs only with the owner's OK and a run ledger, refused before any request.
export function aiNeeded(options) {
  return ["seed", "design-file"].includes(options.profile) || (options.profile === "verify" && !options.noAi);
}

function checkAiFlags(options) {
  const needed = aiNeeded(options);
  if (!needed) {
    if (options.aiOk || options.aiLedger || options.aiCapUsd) {
      throw new UsageError(`--ai-ok, --ai-ledger and --ai-cap-usd are only for paid AI runs (seed, design-file, verify without --no-ai)`);
    }
    return;
  }
  if (!options.aiOk) throw new UsageError(`profile ${options.profile} can make paid AI calls: add --ai-ok (the owner's OK) and --ai-ledger${options.profile === "verify" ? ", or use --no-ai" : ""}`);
  if (!options.aiLedger) throw new UsageError("--ai-ok needs --ai-ledger <file> shared by every check in the run");
  const cap = options.aiCapUsd === undefined ? AI_CAP_MAX_USD : Number(options.aiCapUsd);
  if (!/^[0-9]+(\.[0-9]{1,2})?$/.test(String(options.aiCapUsd ?? cap)) || !(cap > 0) || cap > AI_CAP_MAX_USD) {
    throw new UsageError(`--ai-cap-usd must be above 0 and at most ${AI_CAP_MAX_USD}`);
  }
  options.aiCapUsd = cap;
}

export function checkBaseUrl(raw, profile, allowLoopbackHttp, env = process.env) {
  let url;
  try {
    url = new URL(raw);
  } catch {
    throw new UsageError("--base-url is not a URL");
  }
  if (url.username || url.password) throw new UsageError("--base-url must not carry credentials");
  if (url.pathname !== "/" || url.search || url.hash) throw new UsageError("--base-url must be an origin with no path");
  const host = url.hostname.toLowerCase();
  const loopback = LOOPBACK_HOSTS.has(host);
  if (allowLoopbackHttp && !loopback) throw new UsageError("--allow-loopback-http is only for a loopback test server");
  if (url.protocol === "http:") {
    if (!allowLoopbackHttp) throw new UsageError("--base-url must use https");
  } else if (url.protocol !== "https:") {
    throw new UsageError("--base-url must use https");
  }
  if (profile !== "live-readonly") {
    if (loopback && !allowLoopbackHttp) {
      throw new UsageError(`profile ${profile} writes data, so a loopback host needs --allow-loopback-http (local test servers only)`);
    }
    const denied = String(env.SQAG_REHEARSAL_LIVE_HOSTS || "").split(",").map((item) => item.trim().toLowerCase()).filter(Boolean);
    if (denied.includes(host)) throw new UsageError(`profile ${profile} writes data and refuses a live host`);
    if (!loopback && !host.includes("rehearsal")) {
      throw new UsageError(`profile ${profile} writes data, so its host name must say rehearsal`);
    }
  }
  return url.origin;
}

function readCredentials(env, names) {
  const email = String(env[names.email] || "");
  const password = String(env[names.password] || "");
  if (!email || !password) throw new UsageError(`set ${names.email} and ${names.password}`);
  return { email, password };
}

function blockedPath(raw, baseUrl) {
  try {
    const url = new URL(String(raw), baseUrl);
    return url.origin === baseUrl ? url.pathname.replace(/[A-Za-z0-9_-]{16,}/g, "<id>") : "<other origin>";
  } catch {
    return "<unparsed>";
  }
}

function requestTarget(urlOrRequest) {
  if (typeof urlOrRequest === "string") return { url: urlOrRequest, method: "" };
  return { url: urlOrRequest?.url?.() ?? "", method: String(urlOrRequest?.method?.() ?? "") };
}

// Wraps a Playwright API request context so only GET and HEAD reach the server.
// Every other method throws ReadOnlyViolation before any request is sent and is
// recorded in `blocked` (method and scrubbed path only).
export function readOnlyRequestContext(api, blocked, baseUrl) {
  const refuse = (method, raw) => {
    blocked.push({ channel: "api", method, path: blockedPath(raw, baseUrl) });
    throw new ReadOnlyViolation(`live-readonly refused a ${method} request`);
  };
  return new Proxy(api, {
    get(target, property) {
      if (WRITE_HELPERS.includes(property)) {
        return async (url) => refuse(property.toUpperCase(), url);
      }
      if (property === "get" || property === "head") {
        const expected = property.toUpperCase();
        return async (url, options = {}) => {
          const method = String(options?.method || expected).toUpperCase();
          if (method !== expected) return refuse(method, url);
          return target[property](url, options);
        };
      }
      if (property === "fetch") {
        return async (urlOrRequest, options = {}) => {
          const requested = requestTarget(urlOrRequest);
          const method = String(options?.method || requested.method || "GET").toUpperCase();
          if (!READ_METHODS.has(method)) return refuse(method, requested.url);
          return target.fetch(urlOrRequest, options);
        };
      }
      const value = Reflect.get(target, property, target);
      return typeof value === "function" ? value.bind(target) : value;
    },
  });
}

// In live-readonly every request context the run opens comes through here.
function guardedPlaywright(playwright, run) {
  const request = {
    newContext: async (options) => readOnlyRequestContext(await playwright.request.newContext(options), run.readOnly.blocked, run.baseUrl),
  };
  return new Proxy(playwright, {
    get(target, property) {
      if (property === "request") return request;
      return Reflect.get(target, property, target);
    },
  });
}

function sha256(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}

async function waitUntil(predicate, label, timeoutMs = 20000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const value = await predicate();
    if (value) return value;
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  throw new Error(`Timed out waiting for ${label}.`);
}

const NO_PAID_AI = Object.freeze({
  admit(label) { throw new AiCapError(`${label}: this check has no AI ledger, so it makes no paid AI call`); },
  record(label) { throw new AiCapError(`${label}: this check has no AI ledger, so it makes no paid AI call`); },
});

class Run {
  constructor(options) {
    this.options = options;
    this.baseUrl = options.baseUrl;
    this.result = {
      schema: RESULT_SCHEMA, profile: options.profile, result: "running",
      no_ai: options.noAi, started_at: new Date().toISOString(), steps: [],
      // The production-branch guard's verdict on this app's database (host and branch name only).
      db_guard: options.dbGuardResult ?? null,
    };
    // refused: method, route shape and HTTP code of each refused app request (no ids, no bodies).
    // saveTimes: when this run sent each quote save, for the save-window pacing.
    this.trace = { jobs: [], saves: [], normalizations: [], pending: [], refused: [], saveTimes: [], sequence: 0 };
    this.result.refused_requests = this.trace.refused;
    this.result.quote_save_waits_ms = [];
    // How often the dashboard was switched to "All sessions" to find a quote.
    this.result.dashboard_all_sessions = 0;
    // Paid AI goes through the run's capped ledger; a check without one refuses any paid call.
    this.budget = options.budget ?? NO_PAID_AI;
    // Ctrl+C: the step in hand fails at once, whatever it waits for, and no other one starts.
    this.stopped = new Promise((_, fail) => options.stop?.addEventListener("abort", () => fail(options.stop.reason), { once: true }));
    this.stopped.catch(() => {});
    this.readOnly = null;
    if (options.profile === "live-readonly") {
      // Attached before the first step so a failed run still shows what was tried.
      this.readOnly = { writes: [], blocked: [] };
      this.result.write_requests = this.readOnly.writes;
      this.result.blocked_requests = this.readOnly.blocked;
      // Which app was walked (a hash, never the URL) and how, so the rollback
      // can refuse a result from the copy or from another run.
      this.result.walked_origin_sha256 = sha256(options.baseUrl);
      this.result.downloaded_files = options.downloadFiles === true;
      this.result.compared_with_pass_a = Boolean(options.expectFiles);
      this.result.comparison_format = COMPARISON_FORMAT;
    }
  }

  async step(name, action) {
    const started = Date.now();
    const entry = { name, status: "running" };
    this.result.steps.push(entry);
    try {
      this.options.stop?.throwIfAborted();
      const detail = await Promise.race([action(), this.stopped]);
      entry.status = "pass";
      if (detail !== undefined) entry.detail = detail;
      return detail;
    } catch (error) {
      entry.status = "fail";
      entry.error = scrub(error);
      // A step that fails with facts (the click probe) keeps them: the message is cut, they are not.
      if (error?.stepFacts) entry.detail = error.stepFacts;
      throw error;
    } finally {
      entry.ms = Date.now() - started;
    }
  }

  skip(name, reason) {
    this.result.steps.push({ name, status: "skipped", reason });
  }
}

async function loadFixture() {
  const reference = JSON.parse(await fs.readFile(path.join(fixtureDir, "reference.json"), "utf8"));
  const catalog = JSON.parse(await fs.readFile(path.join(fixtureDir, "pricing-catalog.json"), "utf8"));
  const usable = (catalog.items || []).filter((item) => {
    const price = Number(item.sale_unit_price ?? item.default_quote_amount);
    return item?.id && item.description && item.section && item.unit_hint && Number.isFinite(price) && price > 0;
  });
  const first = usable.find((item) => item.unit_hint === "sqm") || usable[0];
  const second = usable.find((item) => item.id !== first?.id && item.section !== first?.section) || usable.find((item) => item.id !== first?.id);
  assert(first && second, "Synthetic pricing fixture has fewer than two usable items.");
  return { reference, catalog, items: [first, second].map((item) => ({ ...item, price: Number(item.sale_unit_price ?? item.default_quote_amount) })) };
}

export function attachTrace(run, page) {
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.origin === run.baseUrl && url.pathname === "/api/quote-sessions" && request.method() === "POST") {
      request.__rehearsalSequence = ++run.trace.sequence;
      run.trace.saveTimes.push(Date.now());
    }
  });
  page.on("response", (response) => {
    const task = (async () => {
      const request = response.request();
      const url = new URL(response.url());
      if (url.origin === run.baseUrl && response.status() >= 400 && run.trace.refused.length < 20) {
        run.trace.refused.push(`${request.method()} ${url.pathname.replace(/[A-Za-z0-9_-]{16,}/g, ":id")} ${response.status()}`);
      }
      if (url.origin !== run.baseUrl) return;
      let payload = null;
      try { payload = request.postDataJSON(); } catch { payload = null; }
      // Written down at the same moment as a refusal, before the body is read: stepBlockReason names both.
      const save = url.pathname === "/api/quote-sessions" && request.method() === "POST"
        ? { sequence: request.__rehearsalSequence || 0, status: response.status(), payload, body: null } : null;
      if (save) run.trace.saves.push(save);
      if (!(response.headers()["content-type"] || "").includes("application/json")) return;
      if (save) {
        save.body = await response.json();
      } else if (["/api/line-items/normalize", "/api/quote-sessions/pricing-selections"].includes(url.pathname) && request.method() === "POST") {
        run.trace.normalizations.push({ status: response.status(), body: await response.json() });
      } else if (url.pathname === "/api/jobs" && request.method() === "POST") {
        run.trace.jobs.push({ type: payload?.type || "", accepted: await response.json(), status: response.status(), polls: [] });
      } else {
        const match = url.pathname.match(/^\/api\/jobs\/([A-Za-z0-9_-]+)$/);
        if (match && request.method() === "GET") {
          const job = [...run.trace.jobs].reverse().find((item) => item.accepted?.job_id === match[1]);
          if (job) job.polls.push(await response.json());
        }
      }
    })();
    run.trace.pending.push(task);
    task.catch(() => {});
  });
}

async function getJson(api, url, label) {
  const response = await api.get(url);
  assert(response.ok(), `${label} returned HTTP ${response.status()}.`);
  return response.json();
}

async function csrfFor(run) {
  const session = await getJson(run.api, `${run.baseUrl}/api/session`, "Session");
  assert(session.authenticated === true, "The app session is not authenticated.");
  assert(session.csrf_header && session.csrf_token, "The app session has no CSRF token.");
  return { [session.csrf_header]: session.csrf_token, Origin: run.baseUrl };
}

async function postJson(run, route, data, label, timeout = SAVE_TIMEOUT_MS) {
  if (route === "/api/quote-sessions") run.trace.saveTimes.push(Date.now());
  const response = await run.api.post(`${run.baseUrl}${route}`, { data, headers: await csrfFor(run), timeout });
  const body = await response.json().catch(() => ({}));
  assert(response.ok(), `${label} returned HTTP ${response.status()} (${scrub(body.errors?.[0] || body.status || "rejected")}).`);
  return body;
}

async function quoteSession(run, sessionId) {
  const body = await getJson(run.api, `${run.baseUrl}/api/quote-sessions/${encodeURIComponent(sessionId)}`, "Quote readback");
  assert(body.quote_session?.session_id === sessionId, "Quote readback returned a different quote.");
  return body.quote_session;
}

async function download(run, record, kind) {
  assert(record?.exists === true && record?.stale === false, `Current ${kind} export is missing or stale.`);
  const response = await run.api.get(new URL(record.url, run.baseUrl).toString());
  assert(response.status() === 200, `${kind} download returned HTTP ${response.status()}.`);
  const bytes = Buffer.from(await response.body());
  const digest = sha256(bytes);
  assert(bytes.length > 0 && Number(record.size_bytes) === bytes.length, `${kind} size differs from its saved record.`);
  assert(String(record.sha256 || "").toLowerCase() === digest, `${kind} digest differs from its saved record.`);
  const file = path.join(run.workDir, `${kind}-${digest.slice(0, 12)}.${kind}`);
  await fs.writeFile(file, bytes);
  return { file, sha256: digest, bytes: bytes.length };
}

async function makePng(context, svg) {
  const page = await context.newPage();
  try {
    await page.setContent(svg, { waitUntil: "domcontentloaded" });
    return await page.locator("svg").screenshot({ type: "png" });
  } finally {
    await page.close();
  }
}

export async function syntheticImages(context) {
  const page = await context.newPage();
  await showDrawnBooth(page);
  const render = await page.screenshot({ type: "png" });
  await page.close();
  const logo = await makePng(context, `<svg xmlns="http://www.w3.org/2000/svg" width="240" height="96" viewBox="0 0 240 96"><rect width="240" height="96" rx="12" fill="#19392f"/><path d="M24 65V31h12l16 20 16-20h12v34H68V48L52 67 36 48v17z" fill="#e1c07a"/></svg>`);
  return { render, logo };
}

async function signInBrowser(run) {
  run.page = await run.context.newPage();
  attachTrace(run, run.page);
  await signIn(run.page, run.baseUrl, run.options.credentials.email, run.options.credentials.password);
  const state = await run.context.storageState();
  run.api = await run.playwright.request.newContext({ storageState: state });
  const session = await getJson(run.api, `${run.baseUrl}/api/session`, "Session after sign-in");
  assert(session.authenticated === true, "Sign-in did not authenticate the session.");
  assert(session.permissions?.canGenerateQuote === true, "The signed-in account cannot generate quotes.");
  return { can_manage_pricing: session.permissions?.canManagePricingReferences === true };
}

async function seedPricingPack(run, fixture) {
  const profiles = await getJson(run.api, `${run.baseUrl}/api/profiles`, "Profiles");
  const existing = (profiles.pricing_references || []).find((item) => item.label === PACK_LABEL);
  if (existing) return { pricing_reference_id: existing.id, reused: true };
  // A new pricing reference runs AI enrichment on a server with an AI key.
  run.budget.admit("pricing reference enrichment", AI_PRICING_ENRICHMENT_USD);
  run.budget.record("pricing reference enrichment", AI_PRICING_ENRICHMENT_USD, "fixed amount, cost not reported per quote");
  const body = await postJson(run, "/api/settings/pricing-references", {
    id: PACK_ID, source: "", label: PACK_LABEL,
    description: "Synthetic rehearsal-only pricing reference.",
    tax: fixture.reference.tax, currency: fixture.reference.currency,
    items: fixture.catalog.items, update_existing: false, editing_reference_id: "",
  }, "Pricing reference save", PRICING_SAVE_TIMEOUT_MS);
  assert(body.pricing_reference?.id, "Pricing reference save returned no id.");
  return { pricing_reference_id: body.pricing_reference.id, reused: false };
}

// The profiles list's company entries, never a text search of the whole response.
function companyProfileEntry(profiles, match) {
  return (profiles.company_profiles || []).find((item) => item?.source === "company" && item.id && match(item));
}

async function seedCompanyProfile(run) {
  const profiles = await getJson(run.api, `${run.baseUrl}/api/profiles`, "Profiles");
  const existing = companyProfileEntry(profiles, (item) => item.label === COMPANY_PROFILE_LABEL);
  if (existing) {
    run.companyProfileId = existing.id;
    return { company_profile_id: existing.id, reused: true };
  }
  const layout = await fs.readFile(layoutFixture);
  const body = await postJson(run, "/api/settings/profiles", {
    operation: "create", id: COMPANY_PROFILE_ID, label: COMPANY_PROFILE_LABEL,
    description: "Synthetic rehearsal-only company profile.", defaults: {},
    pack: { quotation_layout: { filename: "quotation-layout.xlsx", data_url: `data:${XLSX_MIME};base64,${layout.toString("base64")}` } },
  }, "Company profile save");
  const savedId = body.profile?.id;
  assert(savedId, "Company profile save returned no id.");
  const after = await getJson(run.api, `${run.baseUrl}/api/profiles`, "Profiles");
  assert(companyProfileEntry(after, (item) => item.id === savedId && item.label === COMPANY_PROFILE_LABEL), "The saved company profile is not in the profiles list.");
  run.companyProfileId = savedId;
  return { company_profile_id: savedId, reused: false };
}

async function openDashboard(run) {
  await run.page.goto(`${run.baseUrl}/`, { waitUntil: "domcontentloaded", timeout: 30000 });
  await run.page.locator("#newQuoteButton").waitFor({ state: "visible", timeout: 30000 });
}

// How long to wait before starting another quote: until this run's last quote
// save has left the app's save window (0 when it already has, or none was sent).
export function quoteSaveWaitMs(saveTimes, now) {
  const last = saveTimes.at(-1);
  return Number.isFinite(last) ? Math.max(0, last + QUOTE_SAVE_WINDOW_MS - now) : 0;
}

// A press that saves the quote before the page goes on to the panel `there`. The page counts as busy ("Output is being prepared.")
// until the app has answered the save, also while the next step is shown already, so the press is over only then. The app's own
// "Quote not saved" box fails it at once; the limit is for an answer that never comes.
async function pressAndSave(run, button, there) {
  const { page } = run;
  const before = run.trace.sequence;
  await page.locator(button).click();
  const end = await page.waitForFunction((panel) => !appIsBusy() && (document.querySelector("#excelGeneratingModal.is-ready") ? "refused"
    : document.querySelector(panel) && "there"), there, { timeout: STEP_SAVE_TIMEOUT_MS }).then((value) => value.jsonValue(), () => "stuck");
  if (end !== "there") throw new Error(`${button} did not lead to ${there} (${end}). ${await stepBlockReason(run, before)}`);
}

// A new quote with this file on Upload and its pricing reference, saved, with the app asking whether to start its analysis.
// Returns where the run's saves stood before it.
async function newQuoteAtStart(run, file) {
  const wait = quoteSaveWaitMs(run.trace.saveTimes, Date.now());
  if (wait > 0) {
    run.result.quote_save_waits_ms.push(wait);
    await new Promise((resolve) => setTimeout(resolve, wait));
  }
  await freshPage(run);
  const page = run.page;
  const start = run.trace.sequence;
  await openDashboard(run);
  await page.locator("#newQuoteButton").click();
  await page.locator("#imageIntake").waitFor({ state: "visible", timeout: 15000 });
  await page.locator("#imageInput").setInputFiles(file);
  await page.locator("#fileList .file-item").filter({ hasText: file.name }).waitFor({ state: "visible", timeout: 15000 });
  await page.locator("#profileSelect").selectOption({ label: PACK_LABEL });
  // Start Analysis saves the new quote and then asks.
  await pressAndSave(run, "#sideNextButton", "#analysisConfirmModal:not([hidden])");
  return start;
}

// The quote a save of this run since `start` made: any of them counts.
async function savedSince(run, start) {
  const saved = await waitUntil(() => [...run.trace.saves].reverse().find((item) => item.sequence > start && item.status === 200
    && item.body?.quote_session?.session_id), "the new quote's save", 30000);
  return saved.body.quote_session.session_id;
}

// A new quote left on Upload: its booth render and its pricing reference.
async function createQuoteDraft(run, images) {
  const start = await newQuoteAtStart(run, { name: "rehearsal-booth-render.png", mimeType: "image/png", buffer: images.render });
  const page = run.page;
  // Cancel starts nothing, so no AI is called.
  await page.locator("#analysisConfirmCancelButton").click();
  await pressAndSave(run, "#topbarBrandButton", "#quoteDashboardPanel.is-active");
  // The page opens the dashboard only once the whole quote is saved, and the server says what it holds.
  const sessionId = await savedSince(run, start);
  assert((await quoteSession(run, sessionId)).draft_files?.length === 1, "The new quote lost its booth render.");
  return sessionId;
}

// Customer and Quote Company, which open once Quote Basis is confirmed, up to Output.
async function finishDetails(run, sessionId, images, projectNumber) {
  const page = run.page;
  for (const [selector, value] of [
    ["#clientNameEditor", CUSTOMER], ["#clientAttentionEditor", "Rehearsal Review Team"],
    ["#clientTitleEditor", "Synthetic Project Lead"], ["#clientAddressEditor", "Synthetic address"],
    ["#projectTitleEditor", PROJECT], ["#showName", "Rehearsal Synthetic Show"],
    ["#projectNumberEditor", projectNumber],
  ]) await page.locator(selector).fill(value);
  await page.locator("#quoteDate").fill(new Date().toISOString().slice(0, 10));
  await pressAndSave(run, "#sideNextButton", "#quoteCompanyPanel.is-active");
  const companyOption = run.options.fileStorage ? "" : `${COMPANY_PROFILE_PREFIX}${run.companyProfileId}`;
  if (companyOption) {
    assert(run.companyProfileId, "No seeded company profile to select.");
    const option = page.locator(`#presetSelect option[value="${companyOption}"]`);
    await option.waitFor({ state: "attached", timeout: 15000 }).catch(() => {
      throw new Error("The seeded company profile is not offered on Quote Company.");
    });
    await page.locator("#presetSelect").selectOption(companyOption);
  }
  await page.locator("#headerLogoInput").setInputFiles({ name: "rehearsal-logo.png", mimeType: "image/png", buffer: images.logo });
  for (const [selector, value] of [
    ["#headerDetailsEditor", "Rehearsal Synthetic | Singapore"], ["#quoteCompanyNameEditor", COMPANY],
    ["#acceptanceTextEditor", "Synthetic approval for testing"], ["#companySignatoryEditor", SIGNATORY],
    ["#companyTitleEditor", "Project Manager"], ["#companyDateLabelEditor", "Date:"],
    ["#personLabelEditor", "Name:"], ["#stampLabelEditor", STAMP_LABEL], ["#dateLabelEditor", "Date:"],
  ]) await page.locator(selector).fill(value);
  await pressAndSave(run, "#sideNextButton", "#outputSidePanel.is-active");
  const readback = await quoteSession(run, sessionId);
  assert(readback.customer_summary?.customer_name === CUSTOMER, "The new quote lost its customer details.");
  const { company = {}, signature = {}, quote_text: words = {} } = readback.draft_state?.quoteDetails || {};
  assert(company.name === COMPANY && signature.company_signatory === SIGNATORY && words.stamp_label === STAMP_LABEL,
    "The new quote lost its company details.");
  assert(!companyOption || readback.quote_company_profile?.id === companyOption, "The new quote lost its company profile.");
}

// Why the page did not go on: codes and counts only, never quote text.
export async function stepBlockReason(run, before) {
  const saves = run.trace.saves.filter((item) => item.sequence > before).map((item) => item.status);
  const app = await run.page.evaluate(() => ({
    busy: appBusyTitle(), view: state.activeAppView,
    errors: document.querySelectorAll("#stepMessagePopup.is-error:not([hidden]) #stepMessagePopupMessages p").length,
  })).catch(() => ({}));
  return `Saves since the click: ${run.trace.sequence - before} sent, answers: ${saves.join(", ") || "none"}. App busy: ${app.busy || "no"}; view: ${app.view || "unknown"}; error messages: ${app.errors ?? "unknown"}. Refused requests: ${run.trace.refused.join("; ") || "none"}.`;
}

// The same deterministic basis the alpha smoke uses: two catalogue lines, no AI.
async function seedBasis(run, sessionId, fixture) {
  const signature = await run.page.evaluate(() => referenceFilesDependencySignature());
  const current = await quoteSession(run, sessionId);
  const { session_id, customer_summary, quote_company_profile, pricing_reference, commercials, status, draft_state } = current;
  const payload = structuredClone({ session_id, customer_summary, quote_company_profile, pricing_reference, commercials, status, draft_state, expected_draft_version: current.draft_version });
  const sections = fixture.items.map((item, index) => ({
    id: `rehearsal-section-${index + 1}`, title: item.section,
    lines: [{ id: `rehearsal-line-${index + 1}`, text: item.description, tag: "Include", confidence: 100, quantity: 1, unit: item.unit_hint, pricing_keyword: item.id }],
  }));
  const lineItems = fixture.items.map((item, index) => ({
    section: item.section, description: item.description, quantity: 1, unit: item.unit_hint, pricing_keyword: item.id,
    source_basis_line_id: `rehearsal-line-${index + 1}`,
  }));
  Object.assign(payload.draft_state, {
    quoteBasisSections: sections, lineItems, outputRows: [], originalOutputRows: [],
    originalAnalysisSnapshot: { quote_basis_sections: sections, line_items: lineItems, source: "edited", analysis_mode: "standard", reference_file_signature: signature, warnings: [] },
    basisConfirmed: false, aiFailed: false, workflowStage: "basis_review", draftSource: "edited",
  });
  const body = await postJson(run, "/api/quote-sessions", payload, "Basis save");
  assert(body.status === "saved" && body.quote_session?.session_id === sessionId, "The basis was not saved.");
}

// Every browser context the run opens. In live-readonly each one gets the
// read-only guard before its first page exists.
async function newContext(run, options) {
  const context = await run.browser.newContext(options);
  if (run.readOnly) await context.route("**/*", browserGuard(run));
  return context;
}

// A fresh browser context restores the quote from the server, not from this
// browser's own saved state, as a user on another computer would see it.
async function freshPage(run) {
  const { cookies } = await run.context.storageState();
  const storageState = { cookies, origins: [] };
  const previous = run.context;
  run.context = await newContext(run, { acceptDownloads: true, storageState });
  run.page = await run.context.newPage();
  attachTrace(run, run.page);
  await previous.close().catch(() => {});
}

// The dashboard shows five quotes a page by default, so an older quote is not
// in the page at all. "All sessions" is a view setting the app keeps in this
// browser only (localStorage). Any request other than a read sent while it is
// chosen fails the run, and on live the read-only guard also blocks it.
export async function showAllSessions(page) {
  const select = page.locator("#dashboardPageSizeSelect:enabled");
  await select.waitFor({ state: "attached", timeout: 20000 });
  if ((await select.inputValue()) === "0") return false;
  const sent = [];
  const watch = (request) => { if (!READ_METHODS.has(request.method())) sent.push(request.method()); };
  page.on("request", watch);
  try {
    await select.selectOption("0");
    await page.waitForTimeout(300);
  } finally {
    page.off("request", watch);
  }
  if (sent.length) throw new Error(`Showing all quotes on the dashboard sent ${sent.length} request(s) that are not reads: ${sent.join(", ")}.`);
  return true;
}

async function waitForDashboardQuote(run, page, sessionId, state, timeout) {
  if (await showAllSessions(page)) run.result.dashboard_all_sessions += 1;
  const card = page.locator(`#dashboardSessionsList [data-quote-session-id="${sessionId}"]`);
  await card.waitFor({ state, timeout });
  return card;
}

async function reopenQuote(run, sessionId) {
  await freshPage(run);
  const page = run.page;
  await openDashboard(run);
  const card = await waitForDashboardQuote(run, page, sessionId, "visible", 20000);
  await card.click();
  await page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="modify-session"]').click();
  await page.locator("#panel-analysis.is-active").waitFor({ state: "visible", timeout: 30000 });
}

export async function waitForJob(run, type, fromIndex, timeoutMs) {
  const job = await waitUntil(() => run.trace.jobs.slice(fromIndex).find((item) => item.type === type), `the ${type} job`, 30000);
  assert(job.status === 202, `The ${type} job was refused (HTTP ${job.status}).`);
  return waitUntil(() => job.polls.find((poll) => TERMINAL.includes(poll?.status)), `the ${type} job result`, timeoutMs).catch((error) => {
    const last = job.polls.at(-1);
    throw new Error(`${error.message} Polls: ${job.polls.length}, last status: ${scrub(last?.status || "none")}.`);
  });
}

async function confirmAndGenerate(run, sessionId, fixture, images, projectNumber, { pdf: makePdf = true } = {}) {
  await reopenQuote(run, sessionId);
  const page = run.page;
  await page.locator("#sideNextButton").waitFor({ state: "visible", timeout: 15000 });
  assert((await page.locator("#sideNextButton").innerText()).includes("Confirm"), "The reopened quote is not at basis review.");
  const normalizationsBefore = run.trace.normalizations.length;
  await page.locator("#sideNextButton").click();
  const normalization = await waitUntil(() => run.trace.normalizations[normalizationsBefore], "basis confirmation", 30000).catch(async (error) => {
    const reason = await page.evaluate(() => basisConfirmBlockReason()).catch(() => "");
    throw new Error(`${error.message} ${reason}`.trim());
  });
  assert(normalization.status === 200 && normalization.body?.status === "normalized", "Basis confirmation failed.");
  for (const item of fixture.items) {
    const row = (normalization.body.line_items || []).find((line) => line.pricing_keyword === item.id);
    assert(row && Number(row.catalog_unit_price) === item.price, "A confirmed line lost its catalogue price.");
  }
  await page.locator("#customerDetailsPanel.is-active").waitFor({ state: "visible", timeout: 30000 });
  await finishDetails(run, sessionId, images, projectNumber);
  await page.locator("#pricingMatchesBody tr").nth(fixture.items.length - 1).waitFor({ state: "visible", timeout: 20000 });

  const xlsxJobs = run.trace.jobs.length;
  const downloadPromise = page.waitForEvent("download", { timeout: GENERATION_TIMEOUT_MS }).catch(() => null);
  await page.locator("#sideDownloadButton").click();
  const xlsxTerminal = await waitForJob(run, "generate", xlsxJobs, GENERATION_TIMEOUT_MS);
  assert(xlsxTerminal.status === "completed" && xlsxTerminal.result?.status === "completed", `XLSX generation ended ${xlsxTerminal.status}.`);
  await downloadPromise;
  if (!makePdf) {
    // Excel-only, the app's default output: the PDF is never made.
    const readback = await quoteSession(run, sessionId);
    assert(readback.status?.quote_generated === true, "The generated quote is not marked current.");
    assert(readback.exports?.pdf?.exists !== true, "An Excel-only quote has a PDF.");
    return { readback, xlsx: await download(run, readback.exports?.xlsx, "xlsx"), pdf: null };
  }

  const pdfJobs = run.trace.jobs.length;
  await page.locator("#sideViewPdfButton").click();
  const pdfTerminal = await waitForJob(run, "generate_pdf", pdfJobs, GENERATION_TIMEOUT_MS);
  assert(pdfTerminal.status === "completed" && pdfTerminal.result?.status === "completed", `PDF generation ended ${pdfTerminal.status}.`);
  await page.locator("#excelGeneratingModal.is-ready").waitFor({ state: "visible", timeout: 30000 }).catch(() => {});
  await page.keyboard.press("Escape").catch(() => {});

  const readback = await quoteSession(run, sessionId);
  assert(readback.status?.quote_generated === true, "The generated quote is not marked current.");
  const xlsx = await download(run, readback.exports?.xlsx, "xlsx");
  const pdf = await download(run, readback.exports?.pdf, "pdf");
  assert(readback.exports.xlsx.publication_id && readback.exports.pdf.publication_id === readback.exports.xlsx.publication_id, "XLSX and PDF do not share one publication.");
  return { readback, xlsx, pdf };
}

async function checkArtifacts(run, artifacts, projectNumber, fixture) {
  const lineAmounts = fixture.items.map((item) => Math.round(item.price * 100) / 100);
  const xlsx = await validateXlsx(artifacts.xlsx.file, [CUSTOMER, PROJECT, projectNumber, ...fixture.items.map((item) => item.description)], lineAmounts, null);
  if (!artifacts.pdf) return { xlsx_sheets: xlsx.sheets };
  const pdf = await validatePdf(artifacts.pdf.file);
  const fonts = await pdfFontNames(artifacts.pdf.file);
  const unexpected = unexpectedPdfFonts(fonts);
  assert(fonts.length > 0, "The PDF names no fonts.");
  assert(unexpected.length === 0, `The PDF uses fonts outside the release set: ${unexpected.join(", ").slice(0, 200)}.`);
  return { xlsx_sheets: xlsx.sheets, pdf_pages: pdf.pages, pdf_fonts: fonts };
}

async function capturedAppJs(run) {
  const page = await run.api.get(`${run.baseUrl}/`);
  assert(page.status() === 200, `The app page returned HTTP ${page.status()}.`);
  const html = await page.text();
  const match = html.match(/\/static\/app\.js(?:\?v=\d+)?/);
  assert(match, "The app page does not reference app.js.");
  const response = await run.api.get(`${run.baseUrl}${match[0]}`);
  assert(response.status() === 200, `app.js returned HTTP ${response.status()}.`);
  const bytes = Buffer.from(await response.body());
  if (run.options.assetOut) await fs.writeFile(run.options.assetOut, bytes);
  return { app_js_sha256: sha256(bytes), app_js_bytes: bytes.length, saved: Boolean(run.options.assetOut) };
}

async function readSeed(file) {
  let seed;
  try {
    seed = JSON.parse(await fs.readFile(file, "utf8"));
  } catch {
    throw new UsageError("--seed-file is unreadable");
  }
  const ids = seed?.seed;
  if (seed?.schema !== RESULT_SCHEMA || seed.profile !== "seed" || seed.result !== "pass" || !ids?.published_session_id || !ids?.draft_session_id || !ids?.excel_only_session_id || !ids?.pricing_reference_id || !("company_profile_id" in ids)) {
    throw new UsageError("--seed-file is not a passed seed result");
  }
  return ids;
}

async function reopenSeed(run, seed) {
  await run.step("pricing reference present", async () => {
    const profiles = await getJson(run.api, `${run.baseUrl}/api/profiles`, "Profiles");
    assert((profiles.pricing_references || []).some((item) => item.id === seed.pricing_reference_id), "The seeded pricing reference is missing.");
  });
  if (run.options.fileStorage) {
    run.skip("company profile present", "--file-storage: the server has no database company profiles.");
  } else {
    await run.step("company profile present", async () => {
      const profiles = await getJson(run.api, `${run.baseUrl}/api/profiles`, "Profiles");
      const entry = companyProfileEntry(profiles, (item) => item.id === seed.company_profile_id);
      assert(entry && entry.label === COMPANY_PROFILE_LABEL, "The seeded company profile is missing.");
      run.companyProfileId = entry.id;
    });
  }
  await run.step("published quote reopens", async () => {
    const readback = await quoteSession(run, seed.published_session_id);
    assert(readback.customer_summary?.customer_name === CUSTOMER, "The published quote lost its customer details.");
    const xlsx = await download(run, readback.exports?.xlsx, "xlsx");
    const pdf = await download(run, readback.exports?.pdf, "pdf");
    assert(xlsx.sha256 === seed.published_exports.xlsx_sha256 && pdf.sha256 === seed.published_exports.pdf_sha256, "The published files changed since the seed.");
    await reopenQuote(run, seed.published_session_id);
    await run.page.locator("#pricingMatchesBody tr").first().waitFor({ state: "visible", timeout: 20000 });
    return { xlsx_sha256: xlsx.sha256, pdf_sha256: pdf.sha256 };
  });
  await run.step("Excel-only quote reopens", async () => {
    const readback = await quoteSession(run, seed.excel_only_session_id);
    const files = exportFacts(readback);
    assert(files.xlsx.available && !files.pdf.available, "The Excel-only quote's files changed: it should have an XLSX and no PDF.");
    const xlsx = await download(run, readback.exports.xlsx, "xlsx");
    assert(xlsx.sha256 === seed.excel_only_xlsx_sha256, "The Excel-only quote's XLSX changed since the seed.");
    await reopenQuote(run, seed.excel_only_session_id);
    return { xlsx_sha256: xlsx.sha256 };
  });
  await run.step("draft quote reopens", async () => {
    const readback = await quoteSession(run, seed.draft_session_id);
    assert(readback.draft_files?.length === 1, "The draft quote lost its booth render.");
    assert(readback.status?.quote_generated !== true, "The draft quote is marked generated.");
    await reopenQuote(run, seed.draft_session_id);
  });
}

async function newGeneratedQuote(run, images, fixture, label, { pdf = true } = {}) {
  const projectNumber = `REH-${Date.now().toString(36).toUpperCase()}`;
  const sessionId = await run.step(`${label}: create quote`, () => createQuoteDraft(run, images));
  await run.step(`${label}: deterministic basis`, () => seedBasis(run, sessionId, fixture));
  const files = pdf ? "XLSX and PDF" : "XLSX only";
  const artifacts = await run.step(`${label}: confirm and generate ${files}`, async () => {
    const value = await confirmAndGenerate(run, sessionId, fixture, images, projectNumber, { pdf });
    run.lastArtifacts = value;
    return { xlsx_sha256: value.xlsx.sha256, pdf_sha256: value.pdf?.sha256 ?? null };
  });
  await run.step(pdf ? `${label}: check XLSX, PDF and fonts` : `${label}: check XLSX`, () => checkArtifacts(run, run.lastArtifacts, projectNumber, fixture));
  return { sessionId, artifacts };
}

// Why an analysis gave no usable basis, as an error whose facts the result keeps, or null when it gave one. The app's own
// answers: nothing to quote in the picture, an AI call or answer it could not use, or a refusal the AI had no part in.
export function analysisFailure(job) {
  const answer = job?.result || job || {};
  const notUsable = answer.ai_failed === true || answer.error_code === "ANALYSIS_FAILED" || job?.status === "degraded";
  if (job?.status === "completed" && !notUsable) return null;
  const aiAnswer = answer.reason_code === "no_quote_basis" ? "nothing_to_quote" : notUsable ? "not_usable" : "not_an_ai_answer";
  const reference = /^ERR-[0-9A-F]{8}$/.test(answer.error_reference) ? answer.error_reference : null;
  const error = new Error(`The AI analysis ended ${job?.status || "without a result"}: ${aiAnswer}${reference ? ` (${reference})` : ""}.`);
  return Object.assign(error, { stepFacts: { ai_answer: aiAnswer, error_reference: reference } });
}

// Books what the analysis cost, then fails the step if it gave no usable basis. A refused analysis can also come back
// without a cost: that error stops later paid calls, and it still says how the analysis itself ended.
export function settleAnalysis(budget, usd, { job = null, error = null }, label = IMAGE_ANALYSIS) {
  const failure = error ? Object.assign(error, { stepFacts: analysisFailure(null).stepFacts }) : analysisFailure(job);
  try {
    budget.record(label, usd, "quote ai_spend");
  } catch (capError) {
    if (!failure) throw capError;
    throw Object.assign(new AiCapError(`${capError.message}. ${failure.message}`), { stepFacts: failure.stepFacts });
  }
  if (failure) throw failure;
}

// How long an analysis may take. The app reads a 3D file before it asks the AI, so that time comes on top.
export const analysisLimitMs = (design = null) => AI_DRAFT_TIMEOUT_MS + (design?.readingMs ?? 0);

// How the analysis just started ended, as settleAnalysis takes it, and what the quote's own spend record says of it, whether
// or not it finished.
async function analysisEnd(run, sessionId, jobsBefore, design = null) {
  const limitMs = analysisLimitMs(design);
  const ended = await waitForJob(run, "draft", jobsBefore, limitMs).then((job) => ({ job }), (error) => ({ error }));
  const usd = await quoteSession(run, sessionId).then((value) => reportedUsd(value.ai_spend?.total), () => null);
  return { ended, usd, limitMs };
}

// limitMs: how long this analysis was given, for the result to say.
async function savedBasis(run, sessionId, limitMs) {
  const readback = await waitUntil(async () => {
    const value = await quoteSession(run, sessionId);
    return (value.draft_state?.quoteBasisSections || []).length > 0 ? value : null;
  }, "the AI basis to be saved", 30000);
  return { basis_sections: readback.draft_state.quoteBasisSections.length, ai_usd: run.budget.entries.at(-1).usd, wait_limit_s: limitMs / 1000 };
}

async function aiAnalysis(run, images) {
  const sessionId = await createQuoteDraft(run, images);
  await reopenQuote(run, sessionId).catch(() => {});
  const jobsBefore = run.trace.jobs.length;
  run.budget.admit(IMAGE_ANALYSIS);
  // The same app function the analysis Start button calls.
  await run.page.evaluate(() => confirmStartAnalysis("standard"));
  const { ended, usd, limitMs } = await analysisEnd(run, sessionId, jobsBefore);
  settleAnalysis(run.budget, usd, ended);
  return savedBasis(run, sessionId, limitMs);
}

// The made-up 3D file on a new quote, sent and analysed from the one page, as staff do.
async function sendDesign(run) {
  const { design } = run.options;
  const start = await newQuoteAtStart(run, design.fresh());
  const sessionId = await savedSince(run, start);
  const jobsBefore = run.trace.jobs.length;
  run.budget.admit(DESIGN_ANALYSIS);
  await run.page.locator("#analysisConfirmStartButton").click();
  const { ended, usd, limitMs } = await analysisEnd(run, sessionId, jobsBefore, design);
  const polls = run.trace.jobs.slice(jobsBefore).find((job) => job.type === "draft")?.polls ?? [];
  return { sessionId, ended, usd, limitMs, saidReading: polls.some((poll) => poll?.stage === READING_STAGE) };
}

async function designAnalysis(run) {
  const { sessionId, ended, usd, limitMs, saidReading } = await sendDesign(run);
  // The app's own words for staff on a 3D file it could not use: one of its fixed sentences.
  const words = ended.job?.result?.limit_message;
  if (words) run.result.app_said = scrub(words);
  settleAnalysis(run.budget, usd, ended, DESIGN_ANALYSIS);
  assert(saidReading, "The analysis ended, but never said that it was reading the 3D file.");
  const booth = measuredBooth(ended.job.result?.design_model);
  return { ...await savedBasis(run, sessionId, limitMs), booth };
}

// Without the helper: the app's own words, on the page too, and nothing paid.
async function refusedDesign(run) {
  const { ended, usd } = await sendDesign(run);
  run.budget.record(DESIGN_ANALYSIS, usd, "quote ai_spend");
  if (ended.error) throw ended.error;
  const { job } = ended;
  assert(job.status === "failed", `The analysis of the 3D file ended ${job.status}, so the helper still answered. Was the helper of this very app stopped?`);
  assert(job.result?.limit_message === HELPER_DOWN, `The app refused the 3D file in other words: ${job.result?.limit_message || "none"}`);
  assert(usd === 0, `The refused analysis cost US$${usd}.`);
  await run.page.locator("#stepMessagePopup:not([hidden])").filter({ hasText: HELPER_DOWN }).waitFor({ state: "visible", timeout: 30000 });
  return { ai_usd: usd };
}

async function designFileProfile(run, fixture) {
  const { helperOff, operator } = run.options;
  await openDashboard(run);
  if (!await pageTakesDesigns(run.page)) {
    run.skip("3D file", NOT_SWITCHED_ON);
    run.result.not_tested = [NOT_SWITCHED_ON];
    return;
  }
  await run.step("pricing reference", () => seedPricingPack(run, fixture));
  if (helperOff) {
    const images = await syntheticImages(run.context);
    await run.step("operator stops the 3D helper", () => {
      run.result.helper_left_off = true;
      return operator.wait(HELPER_STEPS.stopped, "Stop the 3D helper of this test app now.");
    });
    await run.step("3D file refused without the helper", () => refusedDesign(run));
    await run.step("AI image analysis without the helper", () => aiAnalysis(run, images));
    await run.step("operator starts the 3D helper", () => operator.wait(HELPER_STEPS.started, "Start the 3D helper of this test app again, with the key it has, and wait until its check passes."));
  }
  await run.step("AI analysis of a 3D file", () => designAnalysis(run));
  // Only that analysis shows the helper back: a second Enter at the first question also answers the last one.
  delete run.result.helper_left_off;
}

// The browser half of the read-only guard: only reads and the sign-in form go
// out; anything else is aborted before it is sent and recorded.
export function browserGuard(run) {
  const { writes, blocked } = run.readOnly;
  return async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const method = request.method();
    if (READ_METHODS.has(method) || (method === "POST" && url.origin === run.baseUrl && url.pathname === "/login")) {
      if (method === "POST") writes.push({ method, path: url.pathname });
      return route.continue();
    }
    blocked.push({ channel: "browser", method, path: blockedPath(url.toString(), run.baseUrl) });
    return route.abort();
  };
}

// A refused write is a failure: on the copy it means the app would write to
// live when the same walk runs there.
export function assertNoWriteAttempted(readOnly) {
  const refused = readOnly.blocked.length;
  assert(refused === 0, `The read-only walk tried ${refused} write${refused === 1 ? "" : "s"} (refused before sending).`);
  assert(readOnly.writes.every((entry) => entry.method === "POST" && entry.path === "/login"), "A write other than the sign-in form was sent.");
  return { refused_writes: 0, sign_in_posts: readOnly.writes.length };
}

async function quoteList(run) {
  const body = await getJson(run.api, `${run.baseUrl}/api/quote-sessions`, "Quote list");
  const list = body.quote_sessions ?? body.sessions ?? body.items;
  assert(Array.isArray(list), "The quote list response has no list.");
  return list;
}

// What a person checks by eye on a reopened quote, read from the page only:
// every block has one tick-all and one X, a Detected booth box has content or
// is absent, and every included line with no quantity has a quantity box.
export async function basisPageChecks(page) {
  return page.evaluate(() => {
    const surface = document.querySelector("#basisReviewSurface");
    const blocks = surface ? [...surface.querySelectorAll(".basis-review-item")] : [];
    const badBlocks = blocks.filter((item) => item.querySelectorAll('.basis-section-heading [data-basis-section-action="Include"]').length !== 1
      || item.querySelectorAll('.basis-section-heading [data-basis-section-action="Exclude"]').length !== 1).length;
    const booths = surface ? [...surface.querySelectorAll(".basis-visual-display")] : [];
    const emptyBooths = booths.filter((box) => !box.innerText.replace("Detected booth", "").trim()).length;
    let blankLines = 0;
    let missingBoxes = 0;
    if (blocks.length && typeof state === "object" && Array.isArray(state.quoteBasisSections)) {
      for (const section of state.quoteBasisSections) {
        (section.lines || []).forEach((line, index) => {
          const blank = line.quantity === undefined || line.quantity === null || String(line.quantity).trim() === "";
          if (!blank || normalizeBasisTag(line.tag) !== "Include") return;
          const row = surface.querySelector(`[data-basis-section="${CSS.escape(section.id)}"][data-basis-line-index="${index}"][data-basis-tag="Exclude"]`)?.closest("li");
          if (!row) return;
          blankLines += 1;
          if (!row.querySelector("[data-basis-quantity-edit]")) missingBoxes += 1;
        });
      }
    }
    return { blocks: blocks.length, bad_blocks: badBlocks, booth_boxes: booths.length, empty_booth_boxes: emptyBooths, blank_quantity_lines: blankLines, missing_quantity_boxes: missingBoxes };
  });
}

// An export is checked only when the quote has it now: Excel-only quotes (the
// default) have no PDF, and that is recorded, never a failure. A file the app
// does not offer keeps the hash and size its record holds, so that two results
// can still be compared.
export function exportFacts(readback) {
  const facts = {};
  for (const kind of ["xlsx", "pdf"]) {
    const record = readback?.exports?.[kind];
    const sha256 = String(record?.sha256 || "").toLowerCase();
    const recorded = /^[0-9a-f]{64}$/.test(sha256) ? { sha256, size_bytes: Number(record.size_bytes) } : null;
    const available = record?.exists === true && record?.stale === false && recorded !== null;
    facts[kind] = available ? { available, ...recorded } : { available, availability: String(record?.availability || "not_recorded"), ...recorded };
  }
  return facts;
}

const SAME_FILES = "same files";
const SAME_RECORD = "same record";
const GONE = "no longer on live";

// Pass B: the recorded hashes on live must equal what Pass A downloaded from the
// copy. Of a file that one side does not offer only the record is compared, and
// that is said in words, also when the quote's other file was compared as a file. A quote with no record on
// either side is never the same. A file the copy offered must be offered on live: saving Settings takes none away.
export function compareWithPassA(id, readback, files, expected) {
  const before = expected.get(id);
  if (!before) return { pass_a: "not walked" };
  if (String(before.updated_at ?? "") !== String(readback?.updated_at ?? "")) return { pass_a: "changed since" };
  let same = 0;
  let byRecord = 0;
  for (const kind of ["xlsx", "pdf"]) {
    const was = before.files?.[kind] ?? {};
    const now = files[kind];
    if (!was.available && !now.available && !was.sha256 && !now.sha256) continue;
    assert(was.sha256 && was.sha256 === now.sha256 && was.size_bytes === now.size_bytes && (now.available || !was.available),
      `The ${kind} file differs from the one Pass A checked on the copy.`);
    if (was.available && now.available) same += 1;
    else byRecord += 1;
  }
  assert(before.generated !== true || readback.status?.quote_generated === true, "The quote no longer counts as generated, as it did on the copy: no stored file that it names was found.");
  if (byRecord) return { pass_a: SAME_RECORD };
  return { pass_a: same ? SAME_FILES : "no file on either side" };
}

// The picked quotes, and in Pass B every other one Pass A walked, that are not in live's list, which the app always gives
// whole. Only Pass B may go on without one, and only when the app itself answers that it has no such quote. Staff may have
// deleted it since the copy, or the release lost it: the app answers the same for a stored quote it cannot read. So it is
// named, the walk goes on, and the run fails at its end (requireCompared).
export async function goneFromLive(run, picked, list) {
  const wanted = new Set([...picked, ...(run.options.expectedFiles?.keys() ?? [])]);
  const missing = [...wanted].filter((id) => !list.some((session) => session.session_id === id));
  for (const id of missing) {
    let gone = false;
    if (run.options.expectedFiles) {
      gone = await saysGone(await run.api.get(`${run.baseUrl}/api/quote-sessions/${encodeURIComponent(id)}`));
    }
    assert(gone, "A quote of the manifest or of Pass A is not listed.");
  }
  return missing;
}

// How many of the picked quotes this Pass B compared with Pass A's, which of them by their record alone, and each one it did
// not, with the reason. A manifest that picks no quote is judged by the newest ones it walked. A quote that is gone is
// named whether it was picked or not, but only a picked one can count as compared.
export function comparedFiles(picked, result) {
  const found = new Map();
  for (const { status, detail } of result.steps) {
    for (const id of detail?.gone ?? []) found.set(id, GONE);
    if (status === "pass" && detail?.pass_a) found.set(detail.id, detail.pass_a);
  }
  const ids = picked.length ? picked : result.targets ?? [];
  const compared = ids.filter((id) => [SAME_FILES, SAME_RECORD].includes(found.get(id)));
  const goneToo = [...found.keys()].filter((id) => found.get(id) === GONE && !ids.includes(id));
  const notCompared = [...ids.filter((id) => !compared.includes(id)), ...goneToo].map((id) => ({ id, reason: found.get(id) ?? "check not finished" }));
  return { compared: compared.length, compared_by_record: ids.filter((id) => found.get(id) === SAME_RECORD), not_compared: notCompared };
}

// A run that compared nothing, or that misses a quote Pass A walked, never ends as a pass: a person decides (runbook step 8.5).
export function requireCompared(facts) {
  const gone = facts.not_compared.filter(({ reason }) => reason === GONE).length;
  const failures = [
    ...(gone ? [`${gone} quote(s) of Pass A no longer on live: ask staff who deleted them.`] : []),
    ...(facts.compared ? [] : ["Nothing was compared with Pass A: compare the picked quotes by hand."]),
  ];
  if (failures.length) throw Object.assign(new Error(failures.join(" ")), { stepFacts: facts });
  return facts;
}

async function walkQuote(run, sessionId) {
  const readback = await quoteSession(run, sessionId);
  const files = exportFacts(readback);
  const { sections, lines } = derivedReasons(readback);
  const detail = { generated: readback.status?.quote_generated === true, updated_at: readback.updated_at ?? null, sections, lines, files };
  // A quote another staff member made opens view only for this login: it is read, never clicked.
  if (readback.view_only === true) detail.view_only = true;
  if (run.options.downloadFiles) {
    // Pass A only: a GET of what is already stored, checked against its record.
    for (const kind of ["xlsx", "pdf"]) {
      if (files[kind].available) files[kind].downloaded = (await download(run, readback.exports[kind], kind)).sha256 === files[kind].sha256;
    }
  }
  if (run.options.expectedFiles) Object.assign(detail, compareWithPassA(sessionId, readback, files, run.options.expectedFiles));
  await freshPage(run);
  await openDashboard(run);
  await waitForDashboardQuote(run, run.page, sessionId, "attached", 20000);
  const opened = await run.page.evaluate((id) => modifyDashboardQuote(id), sessionId);
  assert(opened === true, "The quote did not reopen.");
  await run.page.locator("#panel-analysis.is-active").waitFor({ state: "visible", timeout: 30000 });
  const page = await basisPageChecks(run.page);
  assert(page.bad_blocks === 0, `${page.bad_blocks} block(s) lack exactly one tick-all and one X.`);
  assert(page.empty_booth_boxes === 0, "A Detected booth box is empty.");
  assert(page.missing_quantity_boxes === 0, `${page.missing_quantity_boxes} line(s) with no quantity have no quantity box.`);
  // Pass A: why each walked quote's later steps wait for Next in Customer, so the agent UAT knows which to expect.
  // A view-only quote has no lock: every step opens and nothing on it can be changed.
  if (run.options.downloadFiles && !detail.view_only) detail.customer_step = await customerStepFacts(run.page);
  return { ...detail, ...page };
}

// The targets file (--targets-out, the copy of live only): the copy ids first,
// from the quote list alone, then the manifest candidates. Opening a quote loads
// its uploaded files, and on a fresh copy of live those are still only in live's
// bucket until the bucket copy runs on this very file (#390 run 2: HTTP 503
// object_artifact_storage_unavailable). So a failed opening keeps the ids file
// and says to run the copy. readQuote is a read through the run's read-only
// request context; the only other effect is writing the local targets file.
export async function writeWalkTargets(run, manifestIds, own, newest, readQuote) {
  const { targetsOut, copyId, liveList } = run.options;
  const quoteIds = copyTargets(manifestIds, own);
  // A later list would take what was made or saved on the copy for live's.
  const first = listedOnCopy(await readJson(targetsOut), copyId);
  const savedUntil = (liveList ?? first)?.saved_until ?? newest;
  const save = (candidates) => fs.writeFile(targetsOut, JSON.stringify(targetsDocument(quoteIds, candidates, copyId, savedUntil), null, 2) + "\n", "utf8");
  await run.step("copy ids file", async () => {
    const later = first ? quoteIds.filter((id) => !first.quote_ids.includes(id) && !manifestIds.includes(id)) : [];
    assert(!later.length, `The targets file holds this copy's first list, and ${later.length} quote(s) were made since: keep that file, it says which quotes came from live.`);
    await save([]);
    return { quote_ids: quoteIds.length, own_not_listed: own.filter((session) => !quoteIds.includes(session.session_id)).length };
  });
  await run.step("targets file", async () => {
    const candidates = [];
    for (const id of quoteIds.slice(0, MAX_CANDIDATES)) {
      let detail;
      try {
        detail = await readQuote(id);
      } catch (error) {
        throw new Error(`${scrub(error)} The targets file keeps the ${quoteIds.length} copy ids: if their files are not in the rehearsal bucket yet, run copy_live_objects_to_rehearsal.py on it (plan, then copy) and list again with --targets-only.`);
      }
      candidates.push({ id, ...derivedReasons(detail) });
    }
    await save(candidates);
    return { candidates: candidates.length };
  });
}

async function readJson(file) {
  try {
    return JSON.parse(await fs.readFile(file, "utf8"));
  } catch {
    return null;
  }
}

// Which copy of live this is: its guarded database, or on a local test server its address. One database has two hosts,
// ep-<id> and ep-<id>-pooler, and one endpoint id.
export function copyIdentity({ dbGuardResult, baseUrl }) {
  return sha256(dbGuardResult ? `${dbGuardResult.endpoint_id} ${dbGuardResult.branch_name}` : baseUrl);
}

// The quotes a walk may take besides the picked ones. On the copy of live only those that came from live: live never had
// the ones that a check or a test made there, and Pass B would call them lost.
export function cameFromLive(options, own) {
  return options.liveList ? own.filter((session) => options.liveList.quote_ids.includes(session.session_id)) : own;
}

// The newest save in a quote list, to the millisecond.
export function newestSave(list) {
  const times = list.map((session) => Date.parse(session.updated_at)).filter(Number.isFinite);
  return times.length ? new Date(Math.max(...times)).toISOString() : null;
}

// The walked quotes that are no longer as they came from live: saved on the copy since its first list.
export function savedOnCopy(walked, liveList) {
  return walked.filter((detail) => !(Date.parse(detail.updated_at) <= Date.parse(liveList.saved_until))).map((detail) => detail.id);
}

async function liveWalk(run, manifest) {
  const { ids, newest } = manifest;
  let list = [];
  await run.step("quote list matches the dashboard", async () => {
    // A teammate may add or delete a quote between the two reads on live, so
    // a mismatch is read again once before it fails the walk.
    let mismatch = "";
    for (let attempt = 0; attempt < 2; attempt += 1) {
      list = await quoteList(run);
      await openDashboard(run);
      // The dashboard fetches its list after the page shows; a timeout falls through to the count check.
      await run.page.waitForFunction((count) => state.quoteSessions.length >= count, list.length, { timeout: 20000 }).catch(() => {});
      const shown = await run.page.evaluate(() => state.quoteSessions.map((session) => session.session_id));
      const listed = list.map((session) => session.session_id);
      if (shown.length === listed.length && listed.every((id) => shown.includes(id))) {
        return { quotes: listed.length, own: list.filter((session) => !session.dashboard_summary_only).length, attempts: attempt + 1 };
      }
      mismatch = `The dashboard holds ${shown.length} quotes, the API lists ${listed.length}.`;
    }
    throw new Error(mismatch);
  });
  const allOwn = list.filter((session) => !session.dashboard_summary_only);
  const own = cameFromLive(run.options, allOwn);
  await run.step("walk targets", async () => {
    const gone = await goneFromLive(run, ids, list);
    const present = ids.filter((id) => !gone.includes(id));
    for (const id of present) {
      assert(!list.find((session) => session.session_id === id).dashboard_summary_only, "A manifest quote is not visible to this login, so it cannot be reopened.");
    }
    const value = walkTargets(present, own, newest);
    run.result.targets = value;
    return { manifest: present.length, newest: value.length - present.length, ...(gone.length && { gone }), ...(run.options.liveList && { not_from_live: allOwn.length - own.length }) };
  });
  if (run.options.targetsOut) await writeWalkTargets(run, ids, own, newestSave(list), (id) => quoteSession(run, id));
  if (run.options.targetsOnly) return;
  const reopened = [];
  for (const [index, id] of run.result.targets.entries()) {
    reopened.push(await run.step(`quote ${index + 1} reopens read-only`, async () => ({ id, ...(await walkQuote(run, id)) })));
  }
  if (run.options.liveList) run.result.saved_on_copy = savedOnCopy(reopened, run.options.liveList);
  const walked = reopened.filter((detail) => ids.includes(detail.id));
  if (run.options.clickBudget) {
    // Clicks need a quote this login can edit; one made by another staff member opens view only.
    const viewOnly = walked.filter((detail) => detail.view_only).map((detail) => detail.id);
    if (viewOnly.length) await run.step("click budget leaves view-only quotes", () => ({ view_only: viewOnly.length }));
    const largest = walked.filter((detail) => detail.lines > 0 && !detail.view_only).sort((a, b) => b.lines - a.lines).slice(0, CLICK_BUDGET_QUOTES);
    if (!largest.length) await run.step("click budget", () => { throw new Error("No manifest quote this login can edit has basis lines to click."); });
    // Every quote is probed even when an earlier one fails, so one run shows all its facts.
    const failed = [];
    for (const [index, detail] of largest.entries()) {
      await run.step(`click budget on quote ${index + 1}`, () => clickBudgetOnQuote(run, detail.id)).catch((error) => { failed.push(error); });
    }
    if (failed.length) throw failed[0];
  }
}

// Pass A's click probe runs on this many of the largest manifest quotes.
const CLICK_BUDGET_QUOTES = 2;

// The answer the server gives a quote save (the whole quote or a tick or X's
// lines), built locally from the quote's readback and the save body, so the
// app carries on as after a real save.
// A new draft version each time; the ledger rows are the readback's.
export function savedAck(readback, body) {
  const { draft_state: _state, draft_files: _files, ...summary } = readback || {};
  const rows = Object.fromEntries(Object.entries(readback?.pricing_ledger?.rows || {}).filter(([, revision]) => Number.isSafeInteger(revision) && revision >= 0));
  const revision = Number.isSafeInteger(readback?.pricing_ledger?.revision) ? readback.pricing_ledger.revision : 0;
  const draftVersion = sha256(JSON.stringify([body?.expected_draft_version ?? "", body?.draft_state ?? body?.lines ?? null, Date.now()]));
  return { status: "saved", quote_session: { ...summary, session_id: body?.session_id, draft_version: draftVersion, pricing_ledger: { revision, rows } } };
}

// The probe browser's only route: reads go out; every write is answered here
// and counted, never sent (quote saves get savedAck, anything else 204).
export function saveStub(run, readback, stubbed) {
  return async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const method = request.method();
    if (READ_METHODS.has(method)) return route.continue();
    if (url.origin !== run.baseUrl) return route.abort();
    stubbed.push({ method, path: blockedPath(url.toString(), run.baseUrl) });
    if (method === "POST" && QUOTE_SAVE_ROUTES.has(url.pathname)) {
      let body = null;
      try { body = request.postDataJSON(); } catch { body = null; }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(savedAck(readback, body)) });
    }
    return route.fulfill({ status: 204, body: "" });
  };
}

// Quote saves the probe browser's stub answered so far.
const QUOTE_SAVE_ROUTES = new Set([WHOLE_QUOTE_SAVE_ROUTE, LINE_SAVE_ROUTE]);
const stubbedQuoteSaves = (stubbed) => stubbed.filter((entry) => entry.method === "POST" && QUOTE_SAVE_ROUTES.has(entry.path)).length;

// The app's own reason for a lock that only Next in Customer clears.
const CUSTOMER_NEXT_LOCK = "Click Next in Customer to save this step before continuing.";

// Whether Quote Basis is locked on the reopened quote, and why Quote Company and Output wait for Next in Customer, read
// from the app's own checkpoint functions: reason codes and checkpoint field names only, never their values.
export async function customerStepFacts(page) {
  const facts = await page.evaluate((customerNextLock) => {
    const button = document.querySelector("#quoteBasisButton");
    const saved = state.customerStepCheckpoint;
    const upgraded = customerStepCheckpointWithAddedFieldDefaults(saved);
    const current = customerStepCheckpointForCurrent();
    // Paths of the checkpoint fields whose saved and current values differ.
    const differs = [];
    const compare = (left, right, prefix, depth) => {
      if (quoteCommercialStrictDataEqual(left, right)) return;
      if (depth < 3 && isPlainObject(left) && isPlainObject(right)) {
        for (const key of [...new Set([...Object.keys(left), ...Object.keys(right)])].sort()) {
          const at = prefix ? `${prefix}.${key}` : key;
          // A key only one side has is a difference even when its value is undefined, as in the app.
          if (Object.hasOwn(left, key) && Object.hasOwn(right, key)) compare(left[key], right[key], at, depth + 1);
          else differs.push(at);
        }
      } else differs.push(prefix);
    };
    if (isPlainObject(upgraded) && current) compare(upgraded, current, "", 0);
    const unavailable = current ? [] : [
      !safeQuoteSessionId(state.quoteSessionId) && "session_id",
      !currentBrowserRecoveryScope() && "recovery_scope",
      !currentPricingReference() && "pricing_reference",
      Boolean(currentPricingReference()) && !PRICING_REFERENCE_DIGEST_RE.test(String(currentPricingReference().digest_sha256 || "")) && "reference_digest",
      missingCustomerFields().length > 0 && "customer_details",
      quoteCommercialReviewRequired() && "commercial_review",
    ].filter(Boolean);
    return {
      basis_locked: Boolean(button?.disabled || button?.classList.contains("is-locked")),
      customer_next: stepUnfinishedReason("customer", "Output") === customerNextLock,
      saved_checkpoint: isPlainObject(saved),
      differs,
      current_unavailable: unavailable,
      // Under 32 characters, so scrub keeps the name in a failure message.
      reference_pending: pendingPricingReferenceSelectionChanged(),
      save_busy: Boolean(state.customerStepCheckpointSaveBusy),
    };
  }, CUSTOMER_NEXT_LOCK);
  // Only the recovery scope differs: what the copy's own secret causes, not the quote.
  const copyOnly = facts.customer_next && facts.saved_checkpoint && !facts.save_busy && !facts.reference_pending
    && facts.current_unavailable.length === 0 && facts.differs.length === 1 && facts.differs[0] === "recoveryScope";
  return { ...facts, copy_only: copyOnly };
}

// Opens Quote Basis on the reopened quote as a user would. The copy of live runs with its own session secret, so the browser
// recovery scope in every saved Customer checkpoint differs there, and Quote Company and Output wait for Next in Customer.
// A saved checkpoint that differs in anything else would lock them on live too, so it fails the probe with its facts.
// `facts.customer_step` is filled before anything can fail, so a failed probe keeps them.
async function openQuoteBasis(page, facts) {
  const step = facts.customer_step = await customerStepFacts(page);
  assert(!step.basis_locked, `Quote Basis is locked, facts ${JSON.stringify(step)}`);
  // Worded so the facts never follow "secret:", which the sensitive-fixture scan blocks.
  assert(!step.customer_next || !step.saved_checkpoint || step.copy_only, `Output is locked beyond what the copy's own session key causes, facts ${JSON.stringify(step)}`);
  await page.locator("#quoteBasisButton").click();
}

async function clickBudgetOnQuote(run, sessionId) {
  // Filled as the probe goes and kept in the result file whether the step passes or fails:
  // sizes, counts, reason codes and checkpoint field names, never quote text.
  const facts = { id: sessionId, failures: [] };
  const stubbed = [];
  const pageErrors = [];
  let context;
  try {
    const readback = await quoteSession(run, sessionId);
    facts.lines = derivedReasons(readback).lines;
    facts.saved_quote_bytes = JSON.stringify(readback.draft_state ?? null).length;
    const { cookies } = await run.context.storageState();
    context = await run.browser.newContext({ storageState: { cookies, origins: [] } });
    await context.route("**/*", saveStub(run, readback, stubbed));
    const page = await context.newPage();
    page.on("pageerror", (error) => pageErrors.push(error.name));
    const quotePosts = [];
    page.on("request", (request) => {
      const post = quoteSavePost(request);
      if (post) quotePosts.push(post);
    });
    await page.goto(`${run.baseUrl}/`, { waitUntil: "domcontentloaded", timeout: 30000 });
    await waitForDashboardQuote(run, page, sessionId, "attached", 30000);
    assert(await page.evaluate((id) => modifyDashboardQuote(id), sessionId) === true, "The quote did not reopen for the click probe.");
    // A reopened quote may open on another panel: open Quote Basis as a user would.
    await openQuoteBasis(page, facts);
    await page.locator("#basisReviewSurface li[data-basis-key]").first().waitFor({ state: "visible", timeout: 30000 });
    const check = (ok, message, detail) => { if (!ok) facts.failures.push(scrubText(message + (detail === undefined ? "" : ": " + JSON.stringify(detail)))); };
    await probeOpenQuote(page, { quotePosts, facts, check, draftLimit: openedDraftLimit(readback.draft_state) });
    check(pageErrors.length === 0, "the page threw errors", pageErrors);
    assert(facts.failures.length === 0, `Click budget, ${facts.failures.length} failure(s): ${facts.failures.join("; ")}`);
    return facts;
  } catch (error) {
    throw Object.assign(error, { stepFacts: facts });
  } finally {
    facts.page_errors = pageErrors.map((name) => scrubText(name));
    facts.stubbed_saves = stubbedQuoteSaves(stubbed);
    facts.stubbed_other = stubbed.length - stubbedQuoteSaves(stubbed);
    await context?.close().catch(() => {});
  }
}

async function liveReadonly(run) {
  await run.step("sign in", () => signInBrowser(run));
  await run.step("session", async () => {
    const session = await getJson(run.api, `${run.baseUrl}/api/session`, "Session");
    assert(session.authenticated === true, "The session is not authenticated.");
  });
  await run.step("quote list loads", async () => ({ quotes: (await quoteList(run)).length }));
  if (run.options.manifestIds) await liveWalk(run, run.options.manifestIds);
  await run.step("served app.js", () => capturedAppJs(run));
  await run.step("no write attempted", () => assertNoWriteAttempted(run.readOnly));
  // Last, so a run that fails here still holds every other fact.
  if (run.options.expectedFiles) await run.step("files compared with Pass A", () => requireCompared(comparedFiles(run.options.manifestIds.ids, run.result)));
}

export async function runChecks(options, playwright) {
  const run = new Run(options);
  run.playwright = run.readOnly ? guardedPlaywright(playwright, run) : playwright;
  run.workDir = await fs.mkdtemp(path.join(os.tmpdir(), "sqag-rehearsal-"));
  let browser;
  try {
    await run.step("health", async () => {
      const api = await run.playwright.request.newContext();
      try {
        const health = await getJson(api, `${run.baseUrl}/api/health`, "Health");
        assert(health.status === "ok", "Health did not report ok.");
      } finally {
        await api.dispose();
      }
    });
    browser = await run.playwright.chromium.launch({ headless: true, handleSIGINT: !options.stop });
    run.browser = browser;
    run.context = await newContext(run, { acceptDownloads: true });
    if (options.profile === "live-readonly") {
      await liveReadonly(run);
    } else {
      await run.step("sign in", () => signInBrowser(run));
      const fixture = await loadFixture();
      if (options.profile === "seed") {
        const images = await syntheticImages(run.context);
        const pack = await run.step("pricing reference", () => seedPricingPack(run, fixture));
        let company = { company_profile_id: null };
        if (options.fileStorage) run.skip("company profile", "--file-storage: the server has no database company profiles.");
        else company = await run.step("company profile", () => seedCompanyProfile(run));
        const published = await newGeneratedQuote(run, images, fixture, "published quote");
        const excelOnly = await newGeneratedQuote(run, images, fixture, "Excel-only quote", { pdf: false });
        const draftId = await run.step("draft quote", () => createQuoteDraft(run, images));
        run.skip("damaged pricing reference", "No app route creates a damaged pack; the fail-closed message stays covered by the unit tests.");
        run.result.seed = {
          pricing_reference_id: pack.pricing_reference_id,
          company_profile_id: company.company_profile_id,
          published_session_id: published.sessionId,
          draft_session_id: draftId,
          published_exports: { xlsx_sha256: published.artifacts.xlsx_sha256, pdf_sha256: published.artifacts.pdf_sha256 },
          excel_only_session_id: excelOnly.sessionId,
          excel_only_xlsx_sha256: excelOnly.artifacts.xlsx_sha256,
        };
      } else if (options.profile === "design-file") {
        await designFileProfile(run, fixture);
      } else {
        const seed = await readSeed(options.seedFile);
        await reopenSeed(run, seed);
        if (options.profile === "verify") {
          const images = await syntheticImages(run.context);
          await newGeneratedQuote(run, images, fixture, "new quote");
          if (options.noAi) run.skip(IMAGE_ANALYSIS, "--no-ai");
          else await run.step(IMAGE_ANALYSIS, () => aiAnalysis(run, images));
        }
        await run.step("served app.js", () => capturedAppJs(run));
      }
    }
    run.result.result = run.result.not_tested ? "not_tested" : "pass";
  } catch (error) {
    run.result.result = "fail";
    if (!run.result.steps.some((entry) => entry.status === "fail")) run.result.error = scrub(error);
  } finally {
    await Promise.allSettled(run.trace.pending);
    if (run.api) await run.api.dispose().catch(() => {});
    if (browser) await browser.close().catch(() => {});
    await fs.rm(run.workDir, { recursive: true, force: true }).catch(() => {});
    if (options.stop?.aborted) options.budget?.end();
    if (options.budget) run.result.ai_budget = options.budget.summary();
    run.result.quote_saves = run.trace.saveTimes.length;
    run.result.finished_at = new Date().toISOString();
  }
  return run.result;
}

// Pass A's walk result: each reopened quote's id, saved time and the export
// hashes it downloaded and checked on the copy.
export async function readPassAFiles(file) {
  let result;
  try {
    result = JSON.parse(await fs.readFile(file, "utf8"));
  } catch {
    throw new UsageError("--expect-files is unreadable");
  }
  if (result?.schema !== RESULT_SCHEMA || result.profile !== "live-readonly" || result.result !== "pass" || result.downloaded_files !== true) {
    throw new UsageError("--expect-files must be a passing Pass A walk result (live-readonly with --download-files)");
  }
  if (result.comparison_format !== COMPARISON_FORMAT) {
    throw new UsageError("--expect-files was made by other scripts than these, so it cannot be compared: use the same scripts for both passes. Nothing was checked, so this is no reason to roll back.");
  }
  // Live never had a save made on the copy, so each such quote would read as "changed since".
  if (!Array.isArray(result.saved_on_copy) || result.saved_on_copy.length) {
    throw new UsageError(`--expect-files does not hold live's own quotes: ${result.saved_on_copy?.length || "an unknown number"} of them were saved on the copy before that walk. Give the first passing Pass A of this copy. Nothing was checked, so this is no reason to roll back.`);
  }
  const expected = new Map();
  for (const step of result.steps || []) {
    if (/^quote [0-9]+ reopens read-only$/.test(step?.name) && step.status === "pass" && step.detail?.id) {
      expected.set(step.detail.id, { updated_at: step.detail.updated_at ?? null, generated: step.detail.generated, files: step.detail.files || {} });
    }
  }
  if (!expected.size) throw new UsageError("--expect-files holds no reopened quote");
  return expected;
}

// File inputs, read before any request so a bad manifest or ledger stops the run.
export async function loadRunInputs(options) {
  if (options.manifest) {
    let manifest;
    try {
      manifest = JSON.parse(await fs.readFile(options.manifest, "utf8"));
    } catch {
      throw new UsageError("--manifest is unreadable");
    }
    // Listing candidates for the owner to approve is the one use of an unapproved manifest.
    options.manifestIds = validateManifest(manifest, { requireApproval: !options.targetsOnly });
  }
  if (options.dbGuard) options.dbGuardResult = await readDbGuard(options.dbGuard, options.baseUrl);
  if (options.targetsOut || options.liveQuotes) options.copyId = copyIdentity(options);
  if (options.liveQuotes) {
    options.liveList = listedOnCopy(await readJson(options.liveQuotes), options.copyId);
    if (!options.liveList) {
      throw new UsageError("--live-quotes is missing or is not a quote list of this copy: give the targets file that --targets-only wrote before anything was saved on this copy. Nothing was walked.");
    }
    const unlisted = options.manifestIds.ids.filter((id) => !options.liveList.quote_ids.includes(id));
    if (unlisted.length) throw new UsageError(`--live-quotes lacks ${unlisted.length} picked quote(s): ${unlisted.join(", ")}`);
  }
  if (options.expectFiles) {
    options.expectedFiles = await readPassAFiles(options.expectFiles);
    // A picked quote that Pass A did not walk could not be compared, and live would be kept without it.
    const missing = options.manifestIds.ids.filter((id) => !options.expectedFiles.has(id));
    if (missing.length) throw new UsageError(`--expect-files lacks ${missing.length} picked quote(s): ${missing.join(", ")}`);
  }
  if (options.designFile) options.design = await DesignFile.read(options.designFile);
  if (options.helperOff) {
    options.operator = new OperatorSteps(options.result);
    await options.operator.requireUnanswered(Object.values(HELPER_STEPS));
  }
  if (aiNeeded(options)) options.budget = await loadBudget(options.aiLedger, { ok: options.aiOk, capUsd: options.aiCapUsd });
  return options;
}

async function main(argv) {
  let options;
  try {
    options = parseArgs(argv);
    await loadRunInputs(options);
  } catch (error) {
    if ([UsageError, ManifestError, AiCapError, DesignFileError, OperatorError].some((kind) => error instanceof kind)) {
      console.error(`rehearsal-check: ${error.message}`);
      return 2;
    }
    throw error;
  }
  const playwright = await import("playwright");
  const stop = new AbortController();
  onCtrlC(() => {
    console.error("rehearsal-check: stopped by hand. Wait for the line with its result; press Ctrl+C again to end at once. If this window is back at its prompt without that line, the check was ended before it wrote one.");
    stop.abort(new Error("stopped by hand"));
  });
  const result = await runChecks({ ...options, stop: stop.signal }, playwright);
  const compared = options.expectedFiles ? comparedFiles(options.manifestIds.ids, result) : {};
  Object.assign(result, compared);
  const savedThere = result.saved_on_copy?.length ? { saved_on_copy: result.saved_on_copy } : {};
  if (options.budget) await saveBudget(options.aiLedger, options.budget);
  await fs.writeFile(options.result, JSON.stringify(result, null, 2) + "\n", "utf8");
  console.log(JSON.stringify({ profile: result.profile, result: result.result, steps: result.steps.length, ...compared, ...savedThere,
    ...Object.fromEntries(["not_tested", "helper_left_off"].filter((key) => key in result).map((key) => [key, result[key]])) }));
  if (result.helper_left_off) console.error("rehearsal-check: the 3D helper of this test app may still be stopped. Start it again.");
  const code = { pass: 0, not_tested: 3 }[result.result] ?? 1;
  // What the stopped step still waits for would keep the program going, for up to an hour.
  if (stop.signal.aborted) process.stdout.write("", () => process.stderr.write("", () => process.exit(code)));
  return code;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv.slice(2)).then((code) => { process.exitCode = code; }, (error) => {
    console.error(`rehearsal-check: ${scrub(error)}`);
    process.exitCode = 1;
  });
}
