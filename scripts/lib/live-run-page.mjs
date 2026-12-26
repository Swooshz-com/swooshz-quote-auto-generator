// One signed-in person's page in a live feature run, with the small actions staff do on it.
import { QuoteFlow } from "./quote-flow-steps.mjs";

export const ANALYSIS_MS = 20 * 60 * 1000;
export const SAVE_MS = 4 * 60 * 1000;

export const must = (ok, message, detail) => { if (!ok) throw new Error(detail === undefined ? message : `${message}: ${JSON.stringify(detail)}`); };

// Fails unless a quote's rows are the same as before, and says where they differ: how many rows there were and are, and in
// how many of them each field changed. No words of the quote.
export function mustBeSameRows(before, after, message) {
  if (JSON.stringify(before) === JSON.stringify(after)) return;
  const changed = {};
  before.forEach((row, at) => Object.keys(row).filter((field) => after[at] && after[at][field] !== row[field]).forEach((field) => { changed[field] = (changed[field] ?? 0) + 1; }));
  must(false, message, { rows: [before.length, after.length], changed });
}

export class AppPage extends QuoteFlow {
  // window: what a step may use of one signed-in browser behind the guard (its "steps", scripts/lib/live-run-browser.mjs).
  static async open(window, out) {
    const page = await window.context.newPage();
    page.setDefaultTimeout(60000);
    return new AppPage(window, page, out);
  }

  constructor(window, page, out) {
    super({ runRoot: out }, page);
    this.window = window;
    this.errors = [];
    this.limited = false;
    page.on("pageerror", (error) => this.errors.push(`page error ${error.name}`));
    page.on("response", (response) => {
      if (response.status() >= 500) this.errors.push(`the server answered ${response.status()}`);
      if (response.status() === 429) this.limited = true;
    });
  }

  async text(selector) { return (await this.page.locator(selector).first().innerText()).replace(/\s+/g, " ").trim(); }
  async fill(values) { for (const [selector, value] of Object.entries(values)) await this.page.locator(selector).fill(value); }

  async panel(name) {
    await this.page.locator(`button[data-side-panel="${name}"]`).first().click();
    await this.page.waitForFunction((wanted) => state.activeSidePanel === wanted && !appIsBusy(), name);
  }

  async next(step) {
    await this.page.locator("#sideNextButton").click();
    await this.page.waitForFunction((wanted) => state.activeSidePanel === wanted && !appIsBusy(), step);
    await this.idle();
  }

  // The quote as the server has it, or null once it is gone.
  async server(id) {
    const response = await this.page.request.get(`${this.window.baseUrl}/api/quote-sessions/${id}`);
    if (response.status() === 404) return null;
    must(response.status() === 200, "the quote cannot be read from the server", response.status());
    return (await response.json()).quote_session;
  }

  // Signed out, the app's address answers with a page that leads to the form.
  async toSignInForm() {
    await this.page.goto(this.window.baseUrl + "/", { waitUntil: "domcontentloaded" });
    await this.page.getByRole("link", { name: "Sign in", exact: true }).click();
    await this.page.waitForURL("**/login");
  }

  async home() {
    const { page } = this;
    await page.goto(this.window.baseUrl + "/", { waitUntil: "domcontentloaded" });
    await page.locator("#newQuoteButton").waitFor({ state: "attached" });
    await page.waitForFunction(() => !state.isBooting && !appIsBusy(), null, { timeout: 120000 });
    if (!(await page.locator("#quoteDashboardPanel.is-active").count())) {
      await this.idle();
      await page.locator("#topbarBrandButton").click();
      await page.locator("#quoteDashboardPanel.is-active").waitFor();
    }
    const size = page.locator("#dashboardPageSizeSelect:enabled");
    if (await size.count()) await size.selectOption("0");
  }

  card(id) { return this.page.locator(`#dashboardSessionsList [data-quote-session-id="${id}"]`); }
  action(name) { return this.page.locator(`#dashboardSelectedSessionPanel [data-dashboard-panel-action="${name}"]`); }

  async openQuote(id) {
    await this.home();
    await this.card(id).click();
    await this.action("modify-session").click();
    await this.page.waitForFunction(() => state.activeAppView !== "dashboard" && !state.quoteSessionRestoreBusy && !appIsBusy(), null, { timeout: 120000 });
    await this.idle();
  }

  // Settings

  async settings(tab) {
    const { page } = this;
    if (await page.locator("#pricingReferenceModal").isHidden()) await page.locator("#settingsButton").click();
    await page.locator("#pricingReferenceModal").waitFor({ state: "visible" });
    await this.#settingsIdle();
    if (tab === "templates") {
      await page.locator("#settingsTemplatesTab").click();
      await page.locator("#qtList .qt-row").first().waitFor();
      return;
    }
    const [button, sign] = tab === "import" ? ["#pricingReferenceImportTab", "#pricingReferenceTemplateButton"] : ["#pricingReferenceManageTab", "#deletePricingReferenceSelect"];
    await page.locator("#settingsPricingTab").click();
    await page.locator(button).click();
    await page.waitForTimeout(600);
    // When the price lists finish loading the app goes back to Manage (#443, import-tab-race): choose the tab again.
    if (await page.locator(sign).isHidden()) await page.locator(button).click();
    await page.locator(sign).waitFor({ state: "visible" });
  }

  #settingsIdle() { return this.page.waitForFunction(() => !pricingReferenceOperationBusy(), null, { timeout: 120000 }); }

  async closeSettings() {
    await this.#settingsIdle();
    await this.page.locator("#pricingReferenceCloseButton").click();
    await this.page.locator("#pricingReferenceModal").waitFor({ state: "hidden" });
  }

  async pickPriceList(name) {
    const option = this.page.locator("#deletePricingReferenceSelect option").filter({ hasText: name });
    await this.page.locator("#deletePricingReferenceSelect").selectOption(await option.getAttribute("value"));
    await this.page.waitForFunction(() => state.editingPricingReferenceId && !pricingReferenceOperationBusy(), null, { timeout: 60000 });
    return option;
  }

  templateRow(name) { return this.page.locator("#qtList .qt-row").filter({ has: this.page.getByText(name, { exact: true }) }); }

  async templateMenu(name, item) {
    await this.page.getByRole("button", { name: `More actions for ${name}`, exact: true }).click();
    await this.page.getByRole("menuitem", { name: item, exact: true }).click();
  }

  // Company profiles

  async saveProfileAs(name) {
    await this.page.locator("#savePresetButton").click();
    await this.page.locator("#profileNameModal.is-open").waitFor();
    await this.nameProfile(name);
  }

  async nameProfile(name) {
    await this.page.locator("#profileNameInput").fill(name);
    await this.page.locator("#confirmProfileNameButton").click();
  }

  async profileSaved() {
    await this.page.locator("#profileNameModal").waitFor({ state: "hidden" });
    await this.idle();
  }

  profileOption(name) { return this.page.locator("#presetSelect option").filter({ hasText: new RegExp(`^${name}$`) }); }

  async pickProfile(name) {
    await this.page.locator("#presetSelect").selectOption(await this.profileOption(name).getAttribute("value"));
    await this.page.waitForFunction(() => !appIsBusy());
  }

  async profileAction(button) {
    await this.page.locator("#profileActionsMenuButton").click();
    await this.page.locator(button).click();
  }

  // Delete Profile on the picked one: Cancel, then Delete.
  async deleteProfile() {
    const question = this.page.locator("#profileDeleteModal");
    for (const answer of ["#cancelProfileDeleteButton", "#confirmProfileDeleteButton"]) {
      await this.profileAction("#deletePresetButton");
      await this.page.locator("#profileDeleteModal.is-open").waitFor();
      await this.page.locator(answer).click();
      await question.waitFor({ state: "hidden" });
    }
    await this.idle();
  }

  // Analysis and Quote Basis

  // Start Analysis is open: start it, and wait for the Quote Basis it gives.
  async analyse() {
    const { page } = this;
    await page.evaluate(() => { window.liveRunSnapshot = state.originalAnalysisSnapshot; });
    await page.locator("#analysisConfirmStartButton").click();
    await page.waitForFunction(() => !state.isAnalysisRunning && !appIsBusy()
      && ((state.originalAnalysisSnapshot && state.originalAnalysisSnapshot !== window.liveRunSnapshot) || !document.querySelector("#stepMessagePopup").hidden), null, { timeout: ANALYSIS_MS });
    await this.idle();
    const seen = await page.evaluate(() => ({ step: state.activeSidePanel, failed: Boolean(state.aiFailed), lines: state.quoteBasisSections.flatMap((section) => section.lines || []).length,
      undecided: unresolvedConfirmLines().length, questions: (state.blockingClarificationQuestions || []).length }));
    must(seen.step === "basis" && !seen.failed && seen.lines > 0, "the analysis gave no Quote Basis", seen);
    return { lines: seen.lines, undecided: seen.undecided, questions: seen.questions };
  }

  // The first line like this, as [section id, index], or null.
  findLine(wanted) {
    return this.page.evaluate((name) => {
      // A line the price list does not have comes as Custom, and stays undecided until staff tick it.
      const undecided = (line) => normalizeBasisTag(line.tag) === "Confirm" || isPendingAiProposalLine(line);
      const ticked = (line) => ["Include", "Custom"].includes(normalizeBasisTag(line.tag)) && !undecided(line);
      const wantedLine = { ticked, undecided, blank: (line) => ticked(line) && String(line.quantity ?? "").trim() === "" }[name];
      const is = (line) => !basisLineIsInformationalDimension(line) && wantedLine(line);
      for (const section of state.quoteBasisSections) {
        const index = (section.lines || []).findIndex(is);
        if (index >= 0) return [section.id, index];
      }
      return null;
    }, wanted);
  }

  #control([section, index], selector) {
    return this.page.locator(`#basisReviewSurface ${selector}[data-basis-section="${section}"][data-basis-line-index="${index}"]`).first();
  }

  lineNow([section, index]) {
    return this.page.evaluate(([id, at]) => {
      const line = state.quoteBasisSections.find((item) => item.id === id).lines[at];
      return { tag: normalizeBasisTag(line.tag), undecided: isPendingAiProposalLine(line), quantity: String(line.quantity ?? "") };
    }, [section, index]);
  }

  // The tick or the X on a line; returns how long the page took, in milliseconds.
  async decide(line, yes) {
    const started = Date.now();
    await this.#control(line, `.basis-line-tag-button${yes ? ':is([data-basis-tag="Include"], [data-basis-tag="Custom"])' : '[data-basis-tag="Exclude"]'}`).click();
    await this.page.waitForFunction(() => !appIsBusy());
    return Date.now() - started;
  }

  // Types a quantity, then Enter, Escape, or (no key) a click somewhere else; returns the quantity the line then has.
  async quantity(line, value, key) {
    await this.#control(line, "[data-basis-quantity-edit]").click();
    const box = this.page.locator("#basisReviewSurface .basis-quantity-input").first();
    await box.fill(value);
    if (key) await box.press(key);
    else await this.page.locator("#topbarAuthState").click();
    await this.page.locator("#basisReviewSurface .basis-quantity-input").waitFor({ state: "detached" });
    await this.idle();
    return (await this.lineNow(line)).quantity;
  }

  // Every open line ticked, and every ticked line given a quantity.
  async decideAll() {
    for (let round = 0, line = await this.findLine("undecided"); line; line = await this.findLine("undecided")) {
      must((round += 1) < 150, "a line stays undecided however often it is ticked");
      await this.decide(line, true);
      await this.idle();
    }
    for (let round = 0, line = await this.findLine("blank"); line; line = await this.findLine("blank")) {
      must((round += 1) < 60, "a line keeps no quantity");
      await this.quantity(line, "2", "Enter");
    }
  }

  async confirmBasis() {
    const reason = await this.page.evaluate(() => basisConfirmBlockReason());
    must(!reason, "Quote Basis cannot be confirmed", reason);
    await this.page.locator("#sideNextButton").click();
    await this.page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: SAVE_MS });
    await this.idle();
    return this.rows();
  }

  // Output

  // shown: the unit price in the quote's currency, or null while a row has none. listed: the price list's own words.
  rows() {
    return this.page.evaluate(() => state.outputRows.map((row) => {
      const price = effectiveOutputUnitPrice(row);
      return { description: row.description, listed: row.catalog_description ?? "", quantity: Number(row.quantity), unit: row.unit, mode: row.price_mode, shown: price === null ? null : Number(quoteAmountValue(price, outputRowFxMultiplier(row))) };
    }));
  }

  async openPrice(at) {
    await this.page.locator(`tr[data-output-row="${at}"] [data-output-edit-field="unit_price_override"][data-output-denomination="quote"]`).first().click();
    const editor = this.page.locator("[data-output-editor-field]").first();
    await editor.waitFor({ state: "visible" });
    return editor;
  }

  async price(at, value, key = "Enter") {
    const editor = await this.openPrice(at);
    await editor.fill(value);
    await editor.press(key);
    await this.idle();
  }

  // A made-up price for every row that still needs one.
  async priceEveryRow() {
    let typed = 0;
    for (; typed < 100; typed += 1) {
      const at = await this.page.evaluate(() => state.outputRows.findIndex((row) => row.price_mode !== "Included" && !outputPricingIsDeferred(row) && effectiveOutputUnitPrice(row) === null));
      if (at < 0) break;
      await this.price(at, "10");
    }
    const ready = await this.page.evaluate(() => outputRowsValid());
    must(ready.valid, "Output still needs something", ready.errors.slice(0, 3));
    return typed;
  }

  // The box that says the Excel or PDF is ready.
  async closeReady() {
    const close = this.page.locator("#excelGeneratingCloseButton");
    if (await close.isVisible()) await close.click();
    await this.page.locator("#excelGeneratingModal").waitFor({ state: "hidden" });
    await this.idle();
  }

  // What the Excel holds, whatever its template's layout: every cell's words by column, and every formula's value.
  async workbook(bytes) {
    const { columns, formulas } = await this.readFile("xlsx", bytes, "xlsx-cells");
    return { words: Object.values(columns).map((cells) => cells.join(" ")).join("\n"), formulas };
  }
}
