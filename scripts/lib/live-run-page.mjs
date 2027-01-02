// One signed-in person's page in a live feature run, with the small actions staff do on it.
import { answerOf, faultOf } from "./live-run-answer.mjs";
import { HELPER_DOWN, measuredBooth, READING_STAGE } from "./design-file.mjs";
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
    this.notices = [];
    this.waitedOut = [];
    this.limited = false;
    page.on("pageerror", (error) => this.errors.push(`page error ${error.name}`));
    page.on("response", (response) => {
      const fault = faultOf(response.status());
      if (fault) this.errors.push(fault);
      if (response.status() === 429) this.limited = true;
    });
  }

  async text(selector) { return (await this.page.locator(selector).first().innerText()).replace(/\s+/g, " ").trim(); }
  // A value of several lines is typed as staff do it in one text: Shift+Enter between its lines.
  async fill(values) {
    for (const [selector, value] of Object.entries(values)) {
      const box = this.page.locator(selector);
      const [first, ...more] = value.split("\n");
      await box.fill(first);
      for (const line of more) {
        await box.press("Shift+Enter");
        await box.pressSequentially(line);
      }
    }
  }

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
    return (await answerOf(await this.page.request.get(`${this.window.baseUrl}/api/quote-sessions/${id}`), "quote_session"))?.quote_session ?? null;
  }

  // Signed out, the app's address answers with a page that leads to the form. Returns what that page says.
  async toSignInForm() {
    await this.page.goto(this.window.baseUrl + "/", { waitUntil: "domcontentloaded" });
    const said = await this.text("body");
    await this.page.getByRole("link", { name: "Sign in", exact: true }).click();
    await this.page.waitForURL("**/login");
    return said;
  }

  async home() {
    const { page } = this;
    // The way out below may not bring back a box that is open now.
    await this.noteBox();
    await page.goto(this.window.baseUrl + "/", { waitUntil: "domcontentloaded" });
    await page.locator("#newQuoteButton").waitFor({ state: "attached" });
    await page.waitForFunction(() => !state.isBooting && !appIsBusy(), null, { timeout: 120000 });
    for (let tries = 1; !(await page.locator("#quoteDashboardPanel.is-active").count()); tries += 1) {
      must(tries < 4, "the page does not go to the Dashboard");
      await this.closeNotice();
      await page.locator("#topbarBrandButton").click({ timeout: 15000 }).catch(async (error) => {
        const open = await page.locator('[role="dialog"]:visible :is(h2, h3)').allInnerTexts();
        must(!open.length, "a box of the app is in the way", open);
        throw error;
      });
      const asked = page.locator("#resetDraftConfirmModal");
      const settled = () => page.waitForFunction(() => !elements.resetDraftConfirmModal.hidden
        || (!appIsBusy() && (document.querySelector("#quoteDashboardPanel.is-active") || document.querySelector("#excelGeneratingModal.is-ready"))));
      await settled();
      // A step that stopped on Upload left a new quote of the run there, or a Re message: the app asks before it drops them.
      if (await asked.isVisible()) {
        must((await this.text("#resetDraftConfirmTitle")) === "Leave and lose this work?", "the app asks something else before the Dashboard opens");
        await page.locator("#confirmResetDraftButton").click();
        await settled();
      }
    }
    const size = page.locator("#dashboardPageSizeSelect:enabled");
    if (await size.count()) await size.selectOption("0");
  }

  // A save that got no answer leaves "Quote not saved" open, also after a reload, and nothing behind it can be pressed.
  // Reopen, where the app offers it, takes the quote as the server has it. The result names every box closed this way.
  async closeNotice() {
    const { page } = this;
    await page.waitForFunction(() => !appIsBusy() || document.querySelector("#excelGeneratingModal.is-ready"));
    if (await page.locator("#excelGeneratingModal.is-ready").isVisible()) {
      await this.noteBox();
      const reopen = page.locator("#reopenQuoteButton");
      await (await reopen.isVisible() ? reopen : page.locator("#excelGeneratingCloseButton")).click();
      await page.locator("#excelGeneratingModal").waitFor({ state: "hidden" });
    }
    await this.idle();
  }

  // Writes down a box of the app that is open, but the one that only says a file is ready. limited: it says that the server
  // had too many requests, which the run itself can cause.
  async noteBox() {
    if (!(await this.page.locator("#excelGeneratingModal.is-ready").isVisible())) return;
    const title = await this.text("#excelGeneratingTitle");
    if (/^(Excel|PDF) ready$/.test(title)) return;
    this.notices.push({ title, limited: /there were too many requests\./.test(await this.text("#excelGeneratingMessage")) });
  }

  // The end of a step: waits for a save still on its way, then fails when a box such as "Quote not saved" is open, as what
  // the step saw is then on this page only. The box is written down, so that it is this step's and not the next one's. A page
  // outside the app has neither.
  async mustEndWithNoBox() {
    const { page } = this;
    if (page.isClosed()) return;
    await page.waitForFunction(() => typeof appIsBusy !== "function" || document.querySelector("#excelGeneratingModal.is-ready")
      || (!appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise));
    const before = this.notices.length;
    await this.noteBox();
    must(this.notices.length === before, "a box of the app is open at its end", this.notices.at(-1)?.title);
  }

  // After the wait for the request limit, before a step is tried again: the box of a save that the limit refused in the
  // first try is closed and written down on its own. from: how many boxes there were before that try. Any other box stays.
  async closeWaitedOut(from) {
    await this.closeNotice();
    const first = this.notices.splice(from);
    this.waitedOut.push(...first.filter(({ limited }) => limited));
    this.notices.push(...first.filter(({ limited }) => !limited));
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
    await this.settingsIdle();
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

  settingsIdle() { return this.page.waitForFunction(() => !pricingReferenceOperationBusy(), null, { timeout: 120000 }); }

  // The saved price lists as the server has them, by name.
  async priceListNames() {
    const response = await this.page.request.get(`${this.window.baseUrl}/api/settings/pricing-references`);
    must(response.status() === 200, "the price lists cannot be read from the server", response.status());
    return (await response.json()).pricing_references.map((list) => list.label);
  }

  async closeSettings() {
    await this.settingsIdle();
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

  // Start Analysis is open: start it, and wait for the Quote Basis it gives. design: what the run knows of 3D files, if one is
  // among the quote's files. The app may take that much longer, and must give the made-up booth its size.
  async analyse(design = null) {
    const { page } = this;
    const answers = [];
    const listen = (response) => { if (new URL(response.url()).pathname.startsWith("/api/jobs/")) answers.push(response.json().catch(() => null)); };
    if (design) page.on("response", listen);
    await page.evaluate(() => { window.liveRunSnapshot = state.originalAnalysisSnapshot; });
    await page.locator("#analysisConfirmStartButton").click();
    design?.analysing();
    await page.waitForFunction(() => !state.isAnalysisRunning && !appIsBusy()
      && ((state.originalAnalysisSnapshot && state.originalAnalysisSnapshot !== window.liveRunSnapshot) || !document.querySelector("#stepMessagePopup").hidden), null, { timeout: ANALYSIS_MS + (design?.readingMs ?? 0) });
    if (design) page.off("response", listen);
    await this.idle();
    const seen = await page.evaluate(() => ({ step: state.activeSidePanel, failed: Boolean(state.aiFailed), lines: state.quoteBasisSections.flatMap((section) => section.lines || []).length,
      undecided: unresolvedConfirmLines().length, questions: (state.blockingClarificationQuestions || []).length }));
    const said = (await Promise.all(answers)).filter(Boolean);
    must(!said.some(({ result }) => result?.limit_message === HELPER_DOWN), "the app says that its 3D helper did not answer");
    must(seen.step === "basis" && !seen.failed && seen.lines > 0, "the analysis gave no Quote Basis", seen);
    return { lines: seen.lines, undecided: seen.undecided, questions: seen.questions,
      ...(design ? { said_reading: said.some(({ stage }) => stage === READING_STAGE), booth: measuredBooth(said.findLast(({ result }) => result)?.result.design_model) } : {}) };
  }

  // The first line like this, as [section id, index], or null.
  findLine(wanted) {
    return this.page.evaluate((name) => {
      // A line the price list does not have comes as Custom, and stays undecided until staff tick it.
      const undecided = (line) => normalizeBasisTag(line.tag) === "Confirm" || isPendingAiProposalLine(line);
      const ticked = (line) => ["Include", "Custom"].includes(normalizeBasisTag(line.tag)) && !undecided(line);
      const wantedLine = { ticked, undecided, blank: (line) => ticked(line) && basisLineNeedsQuantity(line) }[name];
      const is = (line) => !basisLineIsInformationalDimension(line) && wantedLine(line);
      for (const section of state.quoteBasisSections) {
        const index = (section.lines || []).findIndex(is);
        if (index >= 0) return [section.id, index];
      }
      return null;
    }, wanted);
  }

  // The line with this id, as [section id, index].
  lineOf(id) {
    return this.page.evaluate((wanted) => {
      for (const section of state.quoteBasisSections) {
        const index = (section.lines || []).findIndex((line) => line.id === wanted);
        if (index >= 0) return [section.id, index];
      }
      throw new Error("the line is not in Quote Basis");
    }, id);
  }

  // Leaves the quote on the page with this Quote Basis, as an analysis would and with no AI, then opens it again: a saved
  // quote, of this run only, as the guard sees to. lines: { id, section, text, quantity, unit, item, rows, note }.
  async giveBasis(lines, questions = []) {
    await this.idle();
    const id = await this.quoteId();
    const made = await this.page.evaluate(([given, asked]) => {
      const catalogue = currentPricingReference().authority_items ?? currentPricingReference().items;
      const keyword = (item) => (item ? catalogue.find((entry) => entry.description === item)?.id : "");
      if (given.some(({ item }) => item && !keyword(item))) throw new Error("an item is not in the quote's price list");
      const sections = [...new Set(given.map((line) => line.section))].map((title, at) => ({ id: `test-section-${at + 1}`, title,
        lines: given.filter((line) => line.section === title).map(({ id: line, text, quantity, unit, item, note }) => ({ id: line, tag: "Confirm", text, quantity, unit, confidence: 90, pricing_keyword: keyword(item), ...(note ? { note } : {}) })) }));
      const items = given.flatMap(({ id: line, section, text, quantity, unit, item, rows = 1 }) => Array(rows).fill({ section, description: text, quantity, unit, pricing_keyword: keyword(item), source_basis_line_id: line }));
      const basis = withStandardServiceRows(sections, items, newStandardServiceDecisions());
      const files = referenceFilesDependencySignature();
      return { quoteBasisSections: basis.sections, lineItems: basis.lineItems, standardServiceRows: newStandardServiceDecisions(), blockingClarificationQuestions: asked,
        clarificationFileSignature: asked.length ? files : "", outputRows: [], originalOutputRows: [], basisConfirmed: false, aiFailed: false, workflowStage: "basis_review", draftSource: "edited",
        originalAnalysisSnapshot: { quote_basis_sections: basis.sections, line_items: basis.lineItems, source: "edited", analysis_mode: "standard", reference_file_signature: files, warnings: [] } };
    }, [lines, questions]);
    await this.home();
    const status = await this.page.evaluate(async ([quote, basis]) => {
      const read = async (route) => (await fetch(route)).json();
      const [session, { quote_session: now }] = [await read("/api/session"), await read(`/api/quote-sessions/${quote}`)];
      const { session_id, customer_summary, quote_company_profile, pricing_reference, commercials, status: was, draft_state } = now;
      const answer = await fetch("/api/quote-sessions", { method: "POST", headers: { "content-type": "application/json", [session.csrf_header]: session.csrf_token },
        body: JSON.stringify({ session_id, customer_summary, quote_company_profile, pricing_reference, commercials, status: was, draft_state: { ...draft_state, ...basis }, expected_draft_version: now.draft_version }) });
      return answer.status;
    }, [id, made]);
    must(status === 200, "the made-up Quote Basis was not saved", status);
    await this.openQuote(id);
    await this.panel("basis");
    return id;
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

  // What the page shows of a line's decision, such as Include, Exclude or Confirm.
  linePill(line) {
    return this.#control(line, '[data-basis-tag="Exclude"]').evaluate((button) => button.closest("li").querySelector(".basis-line-pill").innerText.trim());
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

  // What a line's quantity button says: a size with its unit, or Note.
  quantityLabel(line) { return this.#control(line, "[data-basis-quantity-edit]").innerText().then((words) => words.trim()); }

  // Every open line ticked, one after another as staff do, with one wait for the save that takes them all.
  async tickAll() {
    for (let round = 0, line = await this.findLine("undecided"); line; line = await this.findLine("undecided")) {
      must((round += 1) < 150, "a line stays undecided however often it is ticked");
      await this.decide(line, true);
    }
    await this.idle();
  }

  // Every open line ticked, and every ticked line given a quantity, but one that says Note.
  async decideAll() {
    await this.tickAll();
    for (let round = 0, line = await this.findLine("blank"); line; line = await this.findLine("blank")) {
      must((round += 1) < 60, "a line keeps no quantity");
      await this.quantity(line, "2", "Enter");
    }
  }

  basisLine(id) { return this.page.locator(`#basisReviewSurface li[data-basis-key="${id}"]`); }

  // Re on this line: sends the message and waits for the AI. Returns the line as it is, the line as the AI proposes it, or
  // null, and what the page said in place of a proposal: its kind, its code, and whether Re could not use the AI's reply: it then asks again, with a reference.
  async askRe(id, message) {
    const { page } = this;
    await this.basisLine(id).locator(".basis-line-tool").click();
    await page.locator("#basisChatPrompt").fill(message);
    await page.locator("#basisChatSendButton").click();
    await page.waitForFunction(() => !state.basisChat.busyOwnerId && (state.basisChat.proposal || state.basisChat.completionNotice), null, { timeout: ANALYSIS_MS });
    // The panel moves to its answer, and takes a press within 0.7 s of that for one that was meant for something else.
    await page.waitForTimeout(1000);
    return page.evaluate(() => {
      const { proposal, completionNotice: notice, sectionId, lineIndex } = state.basisChat;
      const lineIn = (sections) => {
        const { text, tag, quantity, unit } = sections.find((section) => section.id === sectionId).lines[lineIndex];
        return { text, tag: normalizeBasisTag(tag), quantity: basisQuantityText(quantity), unit: normalizeUnit(unit || "") };
      };
      return { now: lineIn(state.quoteBasisSections), proposed: proposal ? lineIn(proposal.quoteBasisSections) : null,
        said: proposal ? null : { kind: notice.kind, code: notice.message.match(/Code: ([A-Z_]+)/)?.[1] ?? "", unusable: notice.kind === "clarification" && notice.message.includes("Reference: ERR-") } };
    });
  }

  async applyRe() {
    await this.page.locator("#basisChatApplyButton").click();
    await this.page.locator("#basisChatOverlay").waitFor({ state: "hidden" });
    await this.idle();
  }

  // Leaves Re with the line as it was: Discard where there is a proposal, then the x.
  async leaveRe() {
    const discard = this.page.locator("#basisChatKeepButton");
    if (await discard.isVisible()) await discard.click();
    await this.page.locator("#basisChatCloseButton").click();
    await this.page.locator("#basisChatOverlay").waitFor({ state: "hidden" });
    await this.idle();
  }

  // Confirm opens Customer. A quote whose details are all saved can go on to Output from the menu.
  async confirmBasis({ toOutput = true } = {}) {
    const reason = await this.page.evaluate(() => basisConfirmBlockReason());
    must(!reason, "Quote Basis cannot be confirmed", reason);
    await this.page.locator("#sideNextButton").click();
    await this.page.locator("#customerDetailsPanel.is-active").waitFor({ state: "visible", timeout: SAVE_MS });
    await this.idle();
    if (toOutput) await this.panel("output");
    return this.rows();
  }

  // Output

  // shown: the unit price in the quote's currency, or null while a row has none. listed: the price list's own words.
  rows() {
    return this.page.evaluate(() => state.outputRows.map((row) => {
      const price = effectiveOutputUnitPrice(row);
      return { id: row.source_basis_line_id ?? "", section: row.section, description: row.description, listed: row.catalog_description ?? "", quantity: Number(row.quantity), unit: row.unit, mode: row.price_mode, shown: price === null ? null : quoteUnitPriceValue(price, row) };
    }));
  }

  async row(id) { return (await this.rows()).find((row) => row.id === id); }

  // One cell of the row of this Quote Basis line, opened as staff do.
  async openCell(id, field) {
    const at = (await this.rows()).findIndex((row) => row.id === id);
    must(at >= 0, "the row is not on Output", id);
    if (field === "unit_price_override") return this.openPrice(at);
    await this.page.locator(`tr[data-output-row="${at}"] [data-output-edit-field="${field}"]`).first().click();
    const editor = this.page.locator(`[data-output-editor-field="${field}"]`).first();
    await editor.waitFor({ state: "visible" });
    return editor;
  }

  // Types in a cell and leaves it: Enter only adds a line in Description. After eight saves in a minute the page waits 3.5
  // seconds before each one, so cells typed one after another need not wait for theirs (saved: false): one takes them all.
  async typeCell(id, field, value, { saved = true } = {}) {
    const editor = await this.openCell(id, field);
    await editor.fill(value);
    await editor.press(field === "description" ? "Tab" : "Enter");
    await (saved ? this.idle() : this.page.waitForFunction(() => !appIsBusy()));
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

  step() { return this.page.evaluate(() => state.activeSidePanel); }

  // Goes through these steps of a view-only quote and counts what could still change it: every control that is on, but
  // the ways to another step and to the files.
  async controlsOn(panels) {
    let on = 0;
    for (const name of panels) {
      await this.panel(name);
      on += await this.page.locator("#panel-analysis").evaluate((flow) => [...flow.querySelectorAll("button, input, select, textarea, [contenteditable='true']")]
        .filter((control) => !control.disabled && !control.matches("button[data-side-panel], #sideBackButton, #sideNextButton, #sideDownloadButton, #sideViewPdfButton")).length);
    }
    return on;
  }

  // Does this, and returns what it gave and the boxes the app showed meanwhile, each as its title and words. One can be
  // gone within a moment.
  async boxesDuring(action) {
    await this.page.evaluate(() => {
      const box = document.querySelector("#excelGeneratingModal");
      const words = (part) => document.querySelector(`#excelGenerating${part}`).textContent.trim();
      window.liveRunBoxes = [];
      window.liveRunBoxWatch?.disconnect();
      window.liveRunBoxWatch = new MutationObserver(() => { if (!box.hidden) window.liveRunBoxes.push(`${words("Title")}|${words("Message")}`); });
      window.liveRunBoxWatch.observe(box, { attributes: true, childList: true, characterData: true, subtree: true });
    });
    const given = await action();
    return [given, await this.page.evaluate(() => [...new Set(window.liveRunBoxes)])];
  }

  // The box that says the Excel or PDF is ready: its title, its words and its buttons in their order.
  async readyBox() {
    await this.page.locator("#excelGeneratingModal.is-ready").waitFor({ state: "visible" });
    const buttons = await this.page.locator("#excelGeneratingActions button:visible").allInnerTexts();
    return [await this.text("#excelGeneratingTitle"), await this.text("#excelGeneratingMessage"), buttons.map((words) => words.trim()).join()].join("|");
  }

  // The box that says the Excel or PDF is ready.
  async closeReady() {
    const close = this.page.locator("#excelGeneratingCloseButton");
    if (await close.isVisible()) await close.click();
    await this.page.locator("#excelGeneratingModal").waitFor({ state: "hidden" });
    await this.idle();
  }

  // What the Excel holds, whatever its template's layout: every cell on its own, their words by column, every formula's value,
  // and what stands in each place, such as A16.
  async workbook(bytes) {
    const { columns, formulas, places } = await this.readFile("xlsx", bytes, "xlsx-cells");
    return { places, cells: Object.values(columns).flat(), words: Object.values(columns).map((cells) => cells.join(" ")).join("\n"), formulas };
  }
}
