// Excel, PDF, pictures and Confirm do no work twice and wait for nothing they do not need (#429). What each step asks of the
// server is counted and its order read, never its seconds. Each part is a run of its own on database storage, as live keeps
// quotes. Synthetic data, mocked AI reply, loopback only, no paid AI.
import { spawnSync } from "node:child_process";
import fs from "node:fs/promises";
import path from "node:path";
import { FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { cannedDraft, fingerprint } from "./lib/quote-flow-steps.mjs";
import { assert } from "./lib/synthetic-quote-run.mjs";

const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
const FLOOR = "sqm synthetic vinyl floor finish";
const CARPET = "sqm synthetic carpet tile";
// What a page asked of the server, in order: [what, the request]. "answer" stands for a save that was answered.
class Requests {
  static NAMES = [[/^POST .*\/api\/jobs$/, "start"], [/^GET .*\/api\/jobs\/[^/]+$/, "job"], [/^POST .*\/api\/quote-sessions$/, "save"],
    [/^GET .*\/download\/xlsx/, "excel"], [/^GET .*\/api\/session$/, "session"]];

  constructor(page) {
    this.all = [];
    this.page = page;
    this.note = (request) => this.add(request);
    this.answered = (response) => { if (this.nameOf(response.request()) === "save") this.all.push(["answer", response.request()]); };
    page.on("request", this.note);
    page.on("response", this.answered);
  }

  nameOf(request) {
    const { pathname } = new URL(request.url());
    return Requests.NAMES.find(([pattern]) => pattern.test(`${request.method()} ${pathname}`))?.[1];
  }

  add(request) {
    const name = this.nameOf(request);
    if (name) this.all.push([name, request]);
  }

  names(without = ["job"]) {
    return this.all.map(([name]) => name).filter((name) => !without.includes(name));
  }

  of(name) {
    return this.all.filter(([own]) => own === name).map(([, request]) => request);
  }

  stop() {
    this.page.off("request", this.note);
    this.page.off("response", this.answered);
    return this;
  }
}

async function requestsOf(checks, action) {
  const requests = new Requests(checks.page);
  await action();
  await checks.flow.idle();
  return requests.stop();
}

const boxTitle = (page) => page.evaluate(() => (elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingTitle.innerText));

async function pressExcel(page) {
  const download = page.waitForEvent("download", { timeout: 120000 });
  await page.locator("#sideDownloadButton").click();
  return fs.readFile(await (await download).path());
}

// Excel on a quote that is saved already: nothing is saved before the start, and the file is not kept waiting for the save
// after it, nor for a question about the sign-in. That save still says so when it fails.
async function excel(checks) {
  const { flow } = checks;
  await checks.priced();
  await flow.idle();
  const { page } = checks;
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  await page.route("**/api/quote-sessions", async (route) => { if (route.request().method() === "POST") await held; await route.fallback(); });
  const requests = new Requests(page);
  const bytes = pressExcel(page);
  // On a page that waits for a save first, the save is let go, so the order says what is wrong.
  const waited = setTimeout(release, 25000);
  assert((await bytes).length > 1000, "no Excel");
  clearTimeout(waited);
  release();
  await flow.idle();
  requests.stop();
  checks.expect(requests.names(), ["start", "save", "excel", "answer"], "an Excel on a saved quote asks for something else, or in another order");
  await page.unroute("**/api/quote-sessions");
  const id = await flow.quoteId();
  const saved = await checks.quote(id);
  checks.expect([saved.exports.xlsx.exists, saved.exports.xlsx.stale, Boolean(saved.draft_state.downloadFile), saved.draft_state.workflowStage], [true, false, true, "completed"], "the quote was not saved after its Excel");

  // A last save that fails: the file comes, and then the page says that the save failed.
  for (const [how, answer, words] of [
    ["a server that fails", { status: 500, json: { status: "failed", errors: ["Synthetic"], error_reference: "ERR-0A0A0A0A" } }, /could not be saved/i],
    ["a quote changed elsewhere", { status: 409, json: { status: "conflict", reason_code: "quote_draft_stale", errors: ["Synthetic"] } }, /changed|another/i],
  ]) {
    await flow.typePrice(FLOOR, how.length + ".5");
    let started = false;
    const fail = async (route) => {
      if (route.request().method() === "POST" && started) await route.fulfill(answer);
      else await route.fallback();
    };
    const noteStart = (request) => { if (request.method() === "POST" && new URL(request.url()).pathname === "/api/jobs") started = true; };
    page.on("request", noteStart);
    await page.route("**/api/quote-sessions", fail);
    assert((await pressExcel(page)).length > 1000, `no Excel with ${how}`);
    await page.waitForFunction(() => !elements.excelGeneratingModal.hidden && elements.excelGeneratingTitle.innerText === "Quote not saved", null, { timeout: 15000 })
      .catch(async () => checks.faults.push(`${how}: the failed last save is not said, the box says "${await boxTitle(page)}"`));
    const said = await page.evaluate(() => elements.excelGeneratingMessage.innerText);
    if (!words.test(said)) checks.faults.push(`${how}: the box says ${said}`);
    page.off("request", noteStart);
    await page.unroute("**/api/quote-sessions", fail);
    if (how.startsWith("a server")) {
      await page.locator("#excelGeneratingCloseButton").click();
      await flow.typePrice(FLOOR, "31"); // the next change takes it along
      await flow.idle();
    }
  }
}

// What must stay: a change of step alone is saved, and a page refreshed while its Excel is made finds its unsaved work.
async function kept(checks) {
  const { flow } = checks;
  await checks.priced();
  await flow.idle();
  const { page } = checks;
  const id = await flow.quoteId();
  const step = await requestsOf(checks, () => page.evaluate(async () => { setWorkflowStage("pricing_review"); await saveQuoteSessionDraftState({ quoteGenerated: true }); }));
  checks.expect([step.names(), (await checks.quote(id)).draft_state.workflowStage], [["save", "answer"], "pricing_review"], "a change of step alone is not saved");

  // The save before the start never arrives, so only this browser has the new price; then the page is refreshed.
  await page.route("**/api/quote-sessions", (route) => (route.request().method() === "POST" ? new Promise(() => {}) : route.fallback()));
  const editor = await flow.openPriceEditor(FLOOR);
  await editor.fill("77.5");
  await editor.press("Enter");
  await page.locator("#sideDownloadButton").click();
  await page.waitForFunction(() => state.activeJob?.type === "generate", null, { timeout: 15000 });
  await page.waitForTimeout(700);
  await page.unroute("**/api/quote-sessions");
  await flow.refresh();
  await page.waitForFunction(() => !appIsBusy(), null, { timeout: 120000 });
  await flow.idle();
  await page.waitForTimeout(1200);
  await flow.idle();
  const saved = await checks.quote(id);
  checks.expect(saved.draft_state.outputRows.find((row) => row.description === FLOOR).effective_unit_price, 77.5, "a refresh during an Excel lost the price typed before it");
}

// How long the page waits between two questions about a job: 15 seconds of short waits, then as before.
async function asking(checks) {
  const waits = await checks.page.evaluate(async () => {
    const own = { readJob, delay, now: Date.now };
    let now = 1_000_000, asked = 0;
    const waits = [];
    Date.now = () => now;
    delay = async (ms) => { waits.push(ms); now += ms; };
    readJob = async () => ({ ok: true, data: { status: (asked += 1) > 70 ? "completed" : "running" } });
    try { await pollJob("job-synthetic1"); } finally { ({ readJob, delay } = own); Date.now = own.now; }
    return waits;
  });
  checks.expect(waits, [...Array(60).fill(250), ...Array(10).fill(900)], "the page asks for a job at other times");
}

await new FinishedQuoteChecks("fast-steps").runPart({ excel, kept, asking });
