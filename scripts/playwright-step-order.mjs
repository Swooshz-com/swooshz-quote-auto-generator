// The order of the steps (#732): Upload with the prices beside the files, Quote Basis, Customer, Quote Company, Output.
// "walk" builds a new quote on a computer and on a phone, in a browser that remembers no company profile; "opensAt" leaves a
// quote at each unfinished step and reads where the Dashboard says it is and where it, and its copy, open. Synthetic data,
// no paid AI.
import fs from "node:fs/promises";
import path from "node:path";
import { SyntheticQuoteRun, assert, duplicateQuote } from "./lib/synthetic-quote-run.mjs";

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

async function opensAt() {
  const page = await run.signedInPage({ address: "203.0.113.20" });
  const toDashboard = async () => {
    await page.locator("#backToDashboardButton").click();
    await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  };
  await run.buildToBasis(page);
  const id = await page.evaluate(() => state.quoteSessionId);
  // Each step is left for the Dashboard while standing on `from`; the quote is then at `expected`, its first unfinished step.
  const check = async (from, expected) => {
    await run.openPanel(page, from);
    await idle(page);
    await toDashboard();
    const label = await page.locator(`#dashboardSessionsList [data-quote-session-id="${id}"] .dashboard-progress-pill`).first().textContent();
    same(label.trim(), `Saved at ${NAMES[ORDER.indexOf(expected)]}`, `left on ${from}: the Dashboard names another step`);
    const copy = await duplicateQuote(page, id);
    same([copy.view, copy.step], ["quote", expected], `left on ${from}: the copy opened at another step`);
    await toDashboard();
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

const parts = { walk, opensAt };
const wanted = process.argv[2] ? [process.argv[2]] : Object.keys(parts);
try {
  await run.start(scenario);
  for (const part of wanted) await parts[part]();
  run.finish({ parts: wanted });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
