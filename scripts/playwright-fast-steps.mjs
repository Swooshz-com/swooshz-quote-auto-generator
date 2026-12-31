// Excel, PDF, pictures and Confirm do no work twice and wait for nothing they do not need (#429). What each step asks of the
// server is counted and its order read, never its seconds. Each part is a run of its own on database storage, as live keeps
// quotes. Synthetic data, mocked AI reply, loopback only, no paid AI.
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { cannedDraft, fingerprint } from "./lib/quote-flow-steps.mjs";
import { assert } from "./lib/synthetic-quote-run.mjs";

const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
const FLOOR = "sqm synthetic vinyl floor finish";
const CARPET = "sqm synthetic carpet tile";
// Takes one reference file out of a saved quote, as storage that lost it.
const loseFile = `import json, sqlite3, sys
with sqlite3.connect(sys.argv[1]) as database:
    files = json.loads(database.execute("select draft_files_json from sqag_quote_sessions where session_id = ?", (sys.argv[2],)).fetchone()[0])
    kept = [file for file in files if file["name"] != sys.argv[3]]
    assert len(kept) == len(files) - 1, [file["name"] for file in files]
    database.execute("update sqag_quote_sessions set draft_files_json = ? where session_id = ?", (json.dumps(kept), sys.argv[2]))
database.close()`;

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
  requests.stop();
  // Staff go on while that save is still on its way: what they type is saved after it, and makes the Excel an old one.
  const editor = await flow.openPriceEditor(CARPET);
  await editor.fill("21.5");
  await editor.press("Enter");
  release();
  await page.waitForTimeout(1200);
  await flow.idle();
  checks.expect(requests.names(), ["start", "save", "excel"], "an Excel on a saved quote asks for something else, or in another order");
  await page.unroute("**/api/quote-sessions");
  const id = await flow.quoteId();
  const saved = await checks.quote(id);
  checks.expect([saved.draft_state.outputRows.find((row) => row.description === CARPET).effective_unit_price, saved.exports.xlsx.stale, saved.draft_state.workflowStage],
    [21.5, true, "completed"], "a price typed during the last save of an Excel is lost, or its Excel is not old");
  await pressExcel(page);
  await flow.idle();
  const after = await checks.quote(id);
  checks.expect([after.exports.xlsx.stale, Boolean(after.draft_state.downloadFile), after.draft_state.workflowStage], [false, true, "completed"], "the quote was not saved after its Excel");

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

// Four pictures of a quote that is saved: the analysis and the Excel send their names. When the server lost one, their
// contents go once.
async function pictures(checks) {
  const { flow, run } = checks;
  const { page } = checks;
  const references = await Promise.all([1, 2, 3].map(async (index) => ({ name: `synthetic-${index}.png`, mimeType: "image/png", buffer: await run.png(page, 800, 600 + index) })));
  const analysis = await requestsOf(checks, () => run.buildToBasis(page, { references }));
  const imagesOf = (request) => request.postDataJSON().payload.images.map((image) => [image.name, Boolean(image.data_url), Boolean(image.session_file_key)]);
  const named = (withContents) => ["fast-steps-render.png", "synthetic-1.png", "synthetic-2.png", "synthetic-3.png"].map((name) => [name, withContents, true]);
  const starts = analysis.of("start");
  checks.expect(starts.map(imagesOf), [named(false)], "an analysis sends the pictures the server holds");
  await run.tickOpenLines(page);
  await flow.confirmPricing();
  const first = await requestsOf(checks, () => pressExcel(page));
  checks.expect(first.of("start").map(imagesOf), [named(false)], "an Excel sends the pictures the server holds");
  const size = first.of("start")[0].postDataBuffer().length;
  if (size >= 1_000_000) checks.faults.push(`an Excel with four pictures starts with ${size} bytes`);

  const id = await flow.quoteId();
  const [database] = (await fs.readdir(run.dirs.temp)).filter((name) => name.endsWith(".sqlite3"));
  await flow.typePrice(CARPET, "12");
  const { status, stderr } = spawnSync(python, ["-c", loseFile, path.join(run.dirs.temp, database), id, "synthetic-2.png"], { windowsHide: true, encoding: "utf8" });
  assert(status === 0, "the picture was not taken out", stderr);
  const lost = await requestsOf(checks, () => pressExcel(page));
  checks.expect(lost.of("start").map(imagesOf), [named(false), named(true)], "a picture the server lost is not sent once with its contents");
  checks.expect(new Set(lost.of("start").map((request) => request.postDataJSON().job_id)).size, 1, "the second start is another job");

  // A server that goes on saying so is asked no third time, and staff read why.
  await flow.typePrice(CARPET, "13");
  const missing = (route) => (route.request().method() === "POST"
    ? route.fulfill({ status: 400, json: { status: "blocked", reason_code: "stored_files_missing", error_code: "DESIGN_REQUIRED", errors: ["Synthetic: upload the pictures again."] } }) : route.fallback());
  await page.route("**/api/jobs", missing);
  const refused = await requestsOf(checks, async () => {
    await page.locator("#sideDownloadButton").click();
    await checks.saidSomething(/DESIGN_REQUIRED/, "a refused Excel does not say why");
  });
  await page.unroute("**/api/jobs", missing);
  checks.expect(refused.of("start").map(imagesOf), [named(false), named(true)], "contents were sent more than once");
}

// Counts the calls of the page's own functions while this is done.
async function callsDuring(page, name, action) {
  await page.evaluate((name) => {
    const own = window[name];
    window.counted = { calls: 0, values: new Set(), restore: () => { window[name] = own; } };
    window[name] = (value, ...more) => { window.counted.calls += 1; window.counted.values.add(String(value ?? "")); return own(value, ...more); };
  }, name);
  await action();
  return page.evaluate(() => { window.counted.restore(); return [window.counted.calls, window.counted.values.size]; });
}

// Confirm at 500 rows works each title out a few times, not once per row and catalogue item; also after Settings showed the
// whole price list, which is a copy of its own.
async function confirm(checks) {
  const { flow, run } = checks;
  const { page } = checks;
  const sections = ["Synthetic Floors", "Synthetic Rentals"];
  const keywords = ["synthetic-floors-synthetic-carpet-tile", "synthetic-rentals-synthetic-cafe-chair"];
  await run.setScenario(cannedDraft(Array.from({ length: 500 }, (_, index) => ({ id: `row-${index}`, section: sections[index % 2],
    text: `${index % 2 ? "nos. synthetic cafe chair" : CARPET}, part ${index + 1}`, quantity: index + 1, unit: index % 2 ? "nos" : "sqm", keyword: keywords[index % 2] }))));
  await run.buildToBasis(page);
  for (const section of sections) {
    await page.locator(`#basisReviewSurface [data-basis-section="${section.toLowerCase().replace(" ", "-")}"][data-basis-section-action="Include"]`).first().click();
    await flow.idle();
  }
  await run.tickOpenLines(page);
  const [calls, titles] = await callsDuring(page, "sectionTitleKey", () => flow.confirmPricing());
  checks.expect(await page.evaluate(() => state.outputRows.filter((row) => row.source_basis_line_id?.startsWith("row-")).length), 500, "Confirm lost rows");
  if (calls && calls >= 5 * titles) checks.faults.push(`Confirm at 500 rows works out ${titles} titles ${calls} times`);
  checks.counts = { calls, titles };

  // The price list Settings opens is not the one the quote uses.
  const listInUse = () => page.evaluate(() => {
    const list = currentPricingReference();
    window.listInUse ??= list;
    return [window.listInUse === list, Object.keys(list).sort().join(), (list.items || []).length];
  });
  const before = await listInUse();
  await page.locator("#settingsButton").click();
  await page.waitForFunction(() => state.openedPricingReference?.items.length && !pricingReferenceOperationBusy(), null, { timeout: 30000 });
  checks.expect(await page.evaluate(() => state.pendingPricingReference.items.length > 0), true, "Settings did not open the price list");
  checks.expect(await listInUse(), before, "Settings changed the price list the quotes use");
  if (await page.locator("#pricingReferenceTableCloseButton").isVisible()) await page.locator("#pricingReferenceTableCloseButton").click();
  await page.locator("#pricingReferenceCloseButton").click();
  await run.openPanel(page, "basis");
  await run.tag(page, "row-3", "Exclude");
  await flow.idle();
  const [again] = await callsDuring(page, "sectionTitleKey", () => flow.confirmPricing());
  await run.openPanel(page, "basis");
  await run.tag(page, "row-5", "Exclude");
  await flow.idle();
  await page.reload();
  await flow.loaded();
  await flow.idle();
  const [without] = await callsDuring(page, "sectionTitleKey", () => flow.confirmPricing());
  checks.counts = { ...checks.counts, again, without };
  if (Math.abs(again - without) > without * 0.1) checks.faults.push(`Confirm after Settings works titles out ${again} times, ${without} times without Settings`);
}

// Download Excel on a quote that did not change gives the file already made. Anything that changes the file makes a new one.
async function made(checks) {
  const { flow, run } = checks;
  const id = await checks.finished();
  const { page } = checks;
  const kept = async (how) => {
    let bytes;
    const requests = await requestsOf(checks, async () => { bytes = await pressExcel(page); });
    checks.expect([requests.names(["job", "excel"]), fingerprint(bytes)], [[], fingerprint(last)], `Download Excel ${how} does not give the file already made`);
  };
  const anew = async (how) => {
    let bytes;
    const requests = await requestsOf(checks, async () => { bytes = await pressExcel(page); });
    checks.expect([requests.of("start").length, String(fingerprint(bytes)) !== String(fingerprint(last))], [1, true], `Download Excel after ${how} gives the old file`);
    await page.waitForTimeout(1200);
    await flow.idle();
    last = bytes;
  };
  const { exports } = await checks.quote(id);
  let last = await (await page.request.get(new URL(exports.xlsx.url, run.server.baseUrl).href)).body();
  await kept("a second time");
  await flow.toDashboard();
  await checks.open(id, "output");
  await kept("on a quote opened again");

  await flow.typePrice(CARPET, "15.5");
  await anew("a changed price");
  await checks.changeProjectNumber();
  await flow.nextToOutput();
  await anew("a changed project number");
  const standard = JSON.parse(await fs.readFile(new URL("../templates/quote-template/standard.json", import.meta.url), "utf8"));
  await flow.useTemplate({ ...standard, name: "Synthetic Lower Rows", page: { ...standard.page, row_height_pt: 18 } });
  await anew("a changed quote template");
  await kept("with the template as it is now");
  const { status } = await run.api(page, "POST", "/api/settings/pricing-references/synthetic-reference/quote-template", { source: "company", quote_template_id: "standard" });
  checks.expect(status, 200, "the price list was not given the Standard template");
  // Two presses while the server is still asked make one Excel, not two.
  let firstAnswered = false;
  await page.route(/only=as-made-now$/, async (route) => {
    const second = page.waitForResponse((response) => response.url().endsWith("only=as-made-now"), { timeout: 15000 });
    await page.evaluate(() => elements.sideDownloadButton.click());
    await second;
    await page.waitForFunction(() => state.isGenerating, null, { timeout: 15000 });
    await route.fulfill({ status: 204 });
    firstAnswered = true;
  }, { times: 1 });
  await anew("a changed template of the price list");
  checks.expect(firstAnswered, true, "the first of two presses had no answer, so this checks nothing");

  // The price list changes while the Excel is being made: the press ends with that Excel, and the page says that the price
  // list changed. After the steps it names, the next press makes a new one (#429 row 14).
  await flow.typePrice(CARPET, "16.5");
  await flow.idle();
  const hold = path.join(run.runRoot, "hold-excel");
  await fs.writeFile(hold, "");
  const given = pressExcel(page);
  for (const until = Date.now() + 60000; !(await fs.readFile(hold, "utf8")).includes("waiting");) {
    assert(Date.now() < until, "the run did not make its file");
    await page.waitForTimeout(50);
  }
  await checks.changeReference();
  await fs.rm(hold);
  last = await given;
  await flow.idle();
  const { exports: { xlsx } } = await checks.quote(id);
  checks.expect([xlsx.verified, xlsx.sha256], [true, createHash("sha256").update(last).digest("hex")],
    "an Excel whose price list changed while it was made is not given as made");
  await flow.chooseReferenceAgain();
  await flow.nextToOutput();
  await anew("a price list changed while the last Excel was made");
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

await new FinishedQuoteChecks("fast-steps").runPart({ excel, pictures, confirm, made, kept, asking });
