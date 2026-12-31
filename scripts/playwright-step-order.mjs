// The order of the steps (#732): Upload with the prices beside the files, Quote Basis, Customer, Quote Company, Output.
// "walk" builds a new quote on a computer and on a phone, in a browser that remembers no company profile; "opensAt" leaves a
// quote at each unfinished step and reads where the Dashboard says it is and where it, and its copy, open; "sameForReaders"
// asks the same of quotes in every state, for who made them and for an admin who opens them to read. Synthetic data, no paid AI.
import fs from "node:fs/promises";
import path from "node:path";
import { SyntheticQuoteRun, assert, duplicateQuote } from "./lib/synthetic-quote-run.mjs";
import { JOB_STATUS, aiFailedJob, questions } from "./lib/analysis-cases.mjs";

const ORDER = ["images", "basis", "customer", "quote_company", "output"];
const NAMES = ["Upload", "Quote Basis", "Customer", "Quote Company", "Output"];
const carpet = "synthetic-floors-synthetic-carpet-tile";
const scenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [{ id: "synthetic-floors", title: "Synthetic Floors", lines: [
    { id: "so-carpet", tag: "Include", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm", confidence_pct: 95, pricing_keyword: carpet }] }],
  line_items: [{ source_basis_line_id: "so-carpet", section: "Synthetic Floors", description: "sqm synthetic carpet tile", quantity: 36, unit: "sqm", pricing_keyword: carpet }],
} };

const run = new SyntheticQuoteRun("step-order");
const same = (got, expected, message) => assert(JSON.stringify(got) === JSON.stringify(expected), message, { got, expected });
const idle = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
const step = (page) => page.evaluate(() => state.activeSidePanel);
const locked = (page) => page.evaluate(() => [...document.querySelectorAll(".rail-button[data-side-panel]")]
  .filter((button) => button.classList.contains("is-locked")).map((button) => button.dataset.sidePanel));
const aiCalls = async () => JSON.parse(await fs.readFile(path.join(run.runRoot, "mock-provider-count.json"), "utf8").catch(() => "{}")).mock_invocations || 0;

async function walk() {
  const devices = { computer: { viewport: { width: 1280, height: 900 } }, phone: { viewport: { width: 375, height: 812 }, hasTouch: true, isMobile: true } };
  for (const [name, device] of Object.entries(devices)) {
    const page = await run.signedInPage({ device, address: `203.0.113.${Object.keys(devices).indexOf(name) + 10}` });
    const saves = [];
    page.on("request", (request) => { if (request.method() === "POST" && new URL(request.url()).pathname === "/api/quote-sessions") saves.push(request); });
    const callsBefore = await aiCalls();
    await run.buildToBasis(page, { startAnalysis: false, atUpload: async () => {
      const seen = await page.evaluate(() => {
        const box = (selector) => { const { left, right, top, bottom, width } = document.querySelector(selector).getBoundingClientRect(); return { left, right, top, bottom, width }; };
        return { order: [...document.querySelectorAll(".rail-button[data-side-panel]")].map((button) => button.dataset.sidePanel),
          names: [...document.querySelectorAll(".rail-button[data-side-panel]")].map((button) => button.textContent),
          files: box("#fileList"), prices: box("#profileSelect"), tax: box("#quoteTaxRate"),
          sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth, next: elements.sideNextButton.textContent.trim() };
      });
      same(seen.order, ORDER, `${name}: the steps are not in their order`);
      NAMES.forEach((words, index) => assert(seen.names[index].includes(words), `${name}: a step has another name`, seen.names));
      same([seen.sideways <= 0, seen.next], [true, "Start Analysis"], `${name}: Upload is wider than the screen, or its button is not Start Analysis`);
      // Side by side on a computer, one below the other on a phone.
      if (name === "computer") assert(seen.prices.left >= seen.files.right && seen.prices.top < seen.files.bottom, "computer: the prices do not stand beside the files", seen);
      else assert(seen.prices.top >= seen.files.bottom && seen.tax.right <= 375, "phone: the prices do not stand below the files", seen);
      same([saves.length, await locked(page)], [0, ORDER.slice(1)], `${name}: a quote was made before Upload's button, or a later step was open`);
    } });

    // The window names what the analysis prices with, and Cancel leaves everything as it is.
    const prices = await page.locator("#analysisConfirmPrices").textContent();
    const picked = await page.evaluate(() => ({ list: document.querySelector("#profileSelect").selectedOptions[0].textContent.trim(), currency: collectQuoteCurrency(), rate: collectQuoteExchangeRate(), tax: collectTaxDetails().label }));
    for (const words of [picked.list, `Currency: ${picked.currency}.`, `Exchange rate: ${picked.rate}.`, `Tax: ${picked.tax} `]) {
      assert(prices.includes(words), `${name}: the start window does not name ${words}`, prices);
    }
    await page.locator("#analysisConfirmCancelButton").click();
    same([await step(page), await aiCalls()], ["images", callsBefore], `${name}: Cancel did not stay on Upload, or asked the AI`);
    await page.locator("#sideNextButton").click();
    await page.locator("#analysisConfirmStartButton").click();
    await run.basisReady(page);
    same([await step(page), await aiCalls() - callsBefore, await locked(page)], ["basis", 1, ORDER.slice(2)], `${name}: the analysis is not the second step, or a later step is open before Confirm`);

    await run.tickOpenLines(page);
    await run.confirm(page, { goOn: false });
    await page.waitForFunction(() => state.activeSidePanel === "customer", null, { timeout: 60000 });
    await idle(page);
    same(await locked(page), ["quote_company", "output"], `${name}: a step after Customer is open without the customer`);
    await run.finishDetails(page);
    await idle(page);
    same([await step(page), await locked(page), await aiCalls() - callsBefore], ["output", [], 1], `${name}: the details did not lead to Output`);
    await page.waitForFunction(() => !elements.sideDownloadButton.disabled && elements.sideDownloadButton.getAttribute("aria-disabled") !== "true", null, { timeout: 30000 });
    await page.context().close();
  }
}

const toDashboard = async (page) => {
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
};
const savedAt = async (page, id) => (await page.locator(`#dashboardSessionsList [data-quote-session-id="${id}"] .dashboard-progress-pill`).first().textContent()).trim();
const named = (panel) => `Saved at ${NAMES[ORDER.indexOf(panel)]}`;

async function opensAt() {
  const page = await run.signedInPage({ address: "203.0.113.20" });
  await run.buildToBasis(page);
  const id = await page.evaluate(() => state.quoteSessionId);
  // Each step is left for the Dashboard while standing on `from`; the quote is then at `expected`, its first unfinished step.
  const check = async (from, expected) => {
    await run.openPanel(page, from);
    await idle(page);
    await toDashboard(page);
    same(await savedAt(page, id), named(expected), `left on ${from}: the Dashboard names another step`);
    const copy = await duplicateQuote(page, id);
    same([copy.view, copy.step], ["quote", expected], `left on ${from}: the copy opened at another step`);
    await toDashboard(page);
    await run.openDashboardQuote(page, id);
    same(await step(page), expected, `left on ${from}: the quote opened at another step`);
  };
  await check("images", "basis");
  await run.tickOpenLines(page);
  await run.confirm(page, { goOn: false });
  await page.waitForFunction(() => state.activeSidePanel === "customer", null, { timeout: 60000 });
  await check("basis", "customer");
  // Customer alone is filled in, then Quote Company too.
  for (const [selector, value] of [["#clientNameEditor", "Synthetic Customer"], ["#clientAttentionEditor", "Synthetic Reviewer"], ["#clientTitleEditor", "Synthetic Lead"],
    ["#clientAddressEditor", "Synthetic address"], ["#projectTitleEditor", "Synthetic Project"], ["#showName", "Synthetic Show"], ["#projectNumberEditor", "SQ-STEPS"]]) {
    await page.locator(selector).fill(value);
  }
  await page.locator("#quoteDate").fill("2026-01-15");
  await run.nextStep(page, "#quoteCompanyPanel");
  await check("customer", "quote_company");
  await run.openPanel(page, "customer");
  await run.finishDetails(page);
  await run.moveTo(page, "203.0.113.21");
  await check("images", "output");
}

// Each quote, the step it is at, and how staff leave it there.
async function sameForReaders() {
  await run.seedDatabase();
  const staff = await run.signedInPage({ operator: true, address: "203.0.113.30" });
  const analysed = async (change) => {
    if (change) {
      await staff.route(JOB_STATUS, async (route) => {
        const job = await (await route.fetch()).json();
        await route.fulfill({ json: job.result ? change(job) : job });
      });
    }
    await run.buildToBasis(staff, { startAnalysis: false });
    await staff.locator("#analysisConfirmStartButton").click();
    await staff.waitForFunction(() => state.isAnalysisRunning, null, { timeout: 15000 });
    await staff.waitForFunction(() => !state.isAnalysisRunning, null, { timeout: 60000 });
    if (change) await staff.unroute(JOB_STATUS);
  };
  const confirmed = async () => {
    await analysed();
    await run.tickOpenLines(staff);
    await run.confirm(staff, { goOn: false });
    await staff.waitForFunction(() => state.activeSidePanel === "customer", null, { timeout: 60000 });
  };
  const finished = async () => {
    await confirmed();
    await run.finishDetails(staff);
  };
  // The page of the release before this order: it saved the step staff stood on, here right after Next on Customer.
  const leftByAnEarlierPage = async (route) => {
    const body = route.request().method() === "POST" ? route.request().postDataJSON() : null;
    if (!body?.draft_state) return route.fallback();
    const { firstUnfinishedStep, ...draft } = body.draft_state;
    return route.continue({ postData: JSON.stringify({ ...body, draft_state: { ...draft, activeSidePanel: "quote_company" } }) });
  };
  const SAVES = "**/api/quote-sessions";
  const cases = {
    "the AI asked questions": ["basis", () => analysed((job) => ({ ...job, result: { ...job.result, blocking_clarification_questions: questions, quote_basis_sections: [], line_items: [] } }))],
    "the analysis failed": ["basis", () => analysed(aiFailedJob("ERR-SYNTH1"))],
    "analysed, not confirmed": ["basis", () => analysed()],
    "confirmed, no customer yet": ["customer", confirmed],
    "finished": ["output", finished],
    "finished, then Reset Draft on Upload": ["images", async () => {
      await finished();
      await run.openPanel(staff, "images");
      await staff.locator("#resetImagesButton").click();
      await staff.locator("#confirmResetDraftButton").click();
      await staff.waitForFunction(() => !state.images.length, null, { timeout: 15000 });
    }],
    "finished in the release before, left right after Next on Customer": ["output", async () => {
      await confirmed();
      await staff.route(SAVES, leftByAnEarlierPage);
      await run.finishDetails(staff);
    }],
  };
  const admin = await run.signedInPage({ address: "203.0.113.50" });
  // A Dashboard shows a few quotes at a time, so each quote is read as soon as it is made.
  const refreshed = async (page) => {
    await page.reload();
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy() && !state.quoteSessionRestoreBusy, null, { timeout: 60000 });
  };
  const wrong = [];
  for (const [index, [name, [at, make]]] of Object.entries(cases).entries()) {
    await run.moveTo(staff, `203.0.113.${31 + index}`); // the app's own limit on saves in a minute
    await make();
    await idle(staff);
    const id = await staff.evaluate(() => state.quoteSessionId);
    await toDashboard(staff);
    await staff.unroute(SAVES);
    await refreshed(admin);
    for (const [who, page] of Object.entries({ staff, admin })) {
      const says = await savedAt(page, id);
      await run.openDashboardQuote(page, id);
      const seen = [says, await step(page), await page.evaluate(() => state.quoteViewOnly)];
      const expected = [named(at), at, who === "admin"];
      if (JSON.stringify(seen) !== JSON.stringify(expected)) wrong.push({ who, name, seen, expected });
      // A reader may look further than the quote is, and a refresh leaves them there.
      if (who === "admin" && at === "customer") {
        await run.openPanel(page, "output");
        await refreshed(page);
        same([await step(page), await page.evaluate(() => state.quoteViewOnly)], ["output", true], "a refresh took a reader to another step");
      }
      await toDashboard(page);
    }
  }
  same(wrong, [], "a Dashboard card and its quote do not agree on the step");

  // Only files so far: an admin's Dashboard names its step too, and there is nothing to open.
  await run.buildToBasis(staff, { startAnalysis: false });
  await staff.locator("#analysisConfirmCancelButton").click();
  await idle(staff);
  const early = await staff.evaluate(() => state.quoteSessionId);
  await toDashboard(staff);
  same(await savedAt(staff, early), named("images"), "a quote with only files is saved at another step");
  await refreshed(admin);
  const card = admin.locator(`#dashboardSessionsList [data-quote-session-id="${early}"]`).first();
  await card.click();
  same([await savedAt(admin, early), await admin.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="modify-session"]:not([disabled])').count()],
    [named("images"), 0], "an admin can open a quote with only files, or its card names another step");
}

const parts = { walk, opensAt, sameForReaders };
const wanted = process.argv[2] ? [process.argv[2]] : ["walk", "opensAt"];
try {
  // Whose quote it is counts for readers only: quotes have owners in a database.
  await run.start(scenario, wanted.includes("sameForReaders") ? { storage: "sqlite" } : {});
  for (const part of wanted) await parts[part]();
  run.finish({ parts: wanted });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
