// The steps of a whole quote, as staff do them, for scripts/e2e-quote-flow.mjs: Quote Basis review, Output prices,
// the Excel and PDF files and the Dashboard. A scenario states what it expects in plain values; checkQuote compares
// them with the screen and with what a customer reads in the two files.
import { assert } from "./synthetic-quote-run.mjs";
import { spawnCollect } from "./artifact-checks.mjs";
import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
const reader = fileURLToPath(new URL("../read_quote_files.py", import.meta.url));
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
const money = (value) => value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const same = (actual, expected, message) => assert(JSON.stringify(actual) === JSON.stringify(expected), message, { actual, expected });
// PDF writers split a line into words differently, so printed lines are compared without their spaces.
const printed = (text) => text.replace(/\s+/g, "");

// The AI's reply for a list of lines: { id, section, text, quantity, unit, keyword }. No keyword: not in the reference.
export function cannedDraft(lines, { project = { booth_width: 6, booth_depth: 6 }, profile = "" } = {}) {
  const sections = [...new Set(lines.map((line) => line.section))].map((title) => ({ id: slug(title), title,
    lines: lines.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword = "" }) => (
      { id, tag: "Include", text, quantity, unit, confidence_pct: 95, pricing_keyword: keyword })) }));
  if (profile) sections[0].lines.push({ id: "booth-profile", tag: "Confirm", text: profile, quantity: null, unit: null, confidence_pct: 90, pricing_keyword: "" });
  return { raw: {
    analysis_findings: [], blocking_clarification_questions: [], project, quote_basis_sections: sections,
    line_items: lines.map(({ id, section, text, quantity, unit, keyword = "" }) => (
      { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword })),
  }, basis_chat_reply: true };
}

export class QuoteFlow {
  constructor(run, page) {
    this.run = run;
    this.page = page;
    this.files = 0;
  }

  // Carry on in a newly opened browser.
  async openBrowser() {
    await this.page.context().close();
    this.page = await this.run.signedInPage();
  }

  async idle() {
    await this.page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
  }

  quoteId() {
    return this.page.evaluate(() => state.quoteSessionId);
  }

  // Quote Basis as shown: { "Matched:synthetic-floors": { lineId: [tag, quantity box] } }.
  basis() {
    return this.page.evaluate(() => Object.fromEntries([...document.querySelectorAll("#basisReviewSurface .basis-review-item")].map((block) => [
      block.dataset.basisKey, Object.fromEntries([...block.querySelectorAll("li[data-basis-key]")].map((row) => [row.dataset.basisKey,
        [row.querySelector(".basis-line-pill").innerText.trim(), row.querySelector(".basis-quantity-text").innerText.trim()]]))])));
  }

  async checkBasis(expected, message) {
    const shown = await this.basis();
    const sorted = (blocks) => Object.entries(blocks).sort(([a], [b]) => a.localeCompare(b));
    same(sorted(shown), sorted(expected), message);
  }

  // The tick or X in a block's heading: every line of that section in that group.
  async decideBlock(group, section, decision) {
    await this.page.locator(`#basisReviewSurface [data-basis-section="${slug(section)}"][data-basis-section-group="${group}"][data-basis-section-action="${decision}"]`).click();
    await this.idle();
  }

  async decideLine(lineId, decision) {
    const decisions = decision === "Include" ? ':is([data-basis-tag="Include"], [data-basis-tag="Custom"])' : '[data-basis-tag="Exclude"]';
    await (await this.run.basisControl(this.page, lineId, ".basis-line-tag-button" + decisions)).click();
    await this.idle();
  }

  async typeQuantity(lineId, value) {
    await (await this.run.basisControl(this.page, lineId, "[data-basis-quantity-edit]")).click();
    const box = this.page.locator(".basis-quantity-input").first();
    await box.fill(value);
    await box.press("Enter");
    await this.idle();
  }

  // Re on one line: select it, send a message, and Apply the canned reply (null keeps the line's tag, quantity or unit).
  async revise(lineId, message, reply) {
    await fs.writeFile(path.join(this.run.runRoot, "basis-chat-reply.json"), JSON.stringify(reply));
    await this.run.openPanel(this.page, "basis");
    await this.page.locator(`#basisReviewSurface li[data-basis-key="${lineId}"] .basis-line-tool`).click();
    await this.page.locator("#basisChatPrompt").fill(message);
    await this.page.locator("#basisChatSendButton").click();
    await this.page.locator("#basisChatApplyButton:not([disabled])").click({ timeout: 30000 });
    await this.page.locator("#basisChatOverlay").waitFor({ state: "hidden", timeout: 15000 });
    await this.idle();
  }

  // Re-Analyse on Quote Basis, answered with another canned reply.
  async analyseAgain(draft) {
    await this.run.setScenario(draft);
    await this.run.openPanel(this.page, "basis");
    await this.page.evaluate(() => { window.snapshotBefore = state.originalAnalysisSnapshot; });
    await this.page.locator("#analyseAgainButton").click();
    await this.page.locator("#analysisConfirmStartButton").click();
    await this.page.waitForFunction(() => state.originalAnalysisSnapshot && state.originalAnalysisSnapshot !== window.snapshotBefore && !appIsBusy(), null, { timeout: 90000 });
    await this.run.basisReady(this.page);
    await this.idle();
  }

  async confirmPricing() {
    await this.run.confirm(this.page);
    await this.page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
    await this.idle();
  }

  // Confirm with a line still undecided (#569): refused with the review message, staying on Quote Basis, and the
  // quote's Output and files unchanged.
  async confirmRefused() {
    const quote = () => this.page.evaluate(() => JSON.stringify([state.outputRows, state.downloadFile, state.pdfFile]));
    const before = await quote();
    assert(await this.page.evaluate(() => unresolvedConfirmLines().length) > 0, "no line is undecided");
    await this.page.locator("#sideNextButton").click({ force: true }); // a greyed Confirm still answers with its reason
    await this.page.waitForFunction(() => !appIsBusy() && (state.activeSidePanel === "output" || !document.querySelector("#stepMessagePopup").hidden),
      null, { timeout: 60000 });
    await this.idle();
    const seen = await this.page.evaluate(() => ({ step: state.activeSidePanel,
      text: document.querySelector("#stepMessagePopupMessages").innerText.replace(/\s+/g, " ").trim() }));
    same(seen, { step: "basis", text: "Rows need a decision. Resolve all review lines before confirming quotation basis. Code: NEEDS_INPUT." },
      "Confirm with an undecided line was not refused with the review message");
    same(await quote(), before, "a refused Confirm changed the quote");
  }

  async openPriceEditor(description) {
    const index = await this.page.evaluate((words) => state.outputRows.findIndex((row) => row.description === words), description);
    assert(index >= 0, "no Output row to price", description);
    await this.page.locator(`tr[data-output-row="${index}"] [data-output-edit-field="unit_price_override"][data-output-denomination="quote"]`).click();
    return this.page.locator("[data-output-editor-field]").first();
  }

  async typePrice(description, value) {
    const editor = await this.openPriceEditor(description);
    await editor.fill(value);
    await editor.press("Enter");
    await this.idle();
  }

  async setIncluded(description) {
    await this.openPriceEditor(description);
    await this.page.locator('[data-output-included-action="true"]').first().click();
    await this.idle();
  }

  // Output as staff read it.
  output() {
    return this.page.evaluate(() => {
      const text = (element) => element.innerText.replace(/\s+/g, " ").trim();
      const rows = [...document.querySelectorAll("#pricingMatchesBody tr[data-output-row]")].map((row) => {
        const cell = (label) => text([...row.querySelectorAll("td")].find((item) => item.dataset.outputLabel.startsWith(label)));
        return [cell("Section"), cell("Description"), cell("Quantity") + " " + cell("Unit"), cell("Quoted unit price"), cell("Amount")];
      });
      const cards = Object.fromEntries([...document.querySelectorAll("#matchSummary .stat-card")]
        .map((card) => [card.querySelector(".stat-card-label").textContent.trim(), text(card.querySelector(".stat-card-value"))]));
      return { rows, cards, status: text(document.querySelector("#outputStatusPill")) };
    });
  }

  // expected: { rows: [[section, description, quantity, unit price, amount]], subtotal, tax, total, later }; later is the
  // number of lines to be priced later.
  async checkOutput({ rows, subtotal, total, later = 0 }, status = "Ready") {
    const shown = await this.output();
    same(shown.rows, rows, "Output does not show the expected rows");
    const totalLabel = later ? `Total excl. ${later} line${later === 1 ? "" : "s"}` : "Total";
    same([shown.cards.Subtotal, shown.cards[totalLabel], shown.status], ["SGD " + subtotal, "SGD " + total, status], "Output does not show the expected totals");
  }

  // The quote as the server saved it: its rows, and the file it keeps is the one staff just opened.
  async checkSaved(rows, kind, bytes) {
    const response = await this.page.request.get(`${this.run.server.baseUrl}/api/quote-sessions/${await this.quoteId()}`);
    const saved = (await response.json()).quote_session;
    same(saved.draft_state.outputRows.map((row) => [row.section, row.description, `${Number(row.quantity)} ${row.unit}`]), rows.map((row) => row.slice(0, 3)),
      "the saved quote does not hold the expected rows");
    same([saved.exports[kind].sha256, saved.exports[kind].stale], [createHash("sha256").update(bytes).digest("hex"), false], `the saved ${kind} file is not the one opened`);
  }

  async readFile(name, bytes, how = name) {
    const file = path.join(this.run.runRoot, `${name}-${++this.files}.${name}`);
    await fs.writeFile(file, bytes);
    const read = await spawnCollect(python, [reader, how, file]);
    assert(read.code === 0, `the ${name} file cannot be read`, read.stderr.slice(-400));
    return JSON.parse(read.stdout);
  }

  // Download Excel, as the browser saves it.
  async excel() {
    const download = this.page.waitForEvent("download", { timeout: 120000 });
    await this.page.locator("#sideDownloadButton").click();
    const bytes = await fs.readFile(await (await download).path());
    await this.idle();
    return bytes;
  }

  // View PDF, then the file its Open PDF button opens. Needs LibreOffice or Excel, as the app does.
  async pdf() {
    await this.page.locator("#sideViewPdfButton").click();
    await this.page.locator("#excelGeneratingModal.is-ready").waitFor({ state: "visible", timeout: 120000 });
    const link = await this.page.locator("#sideViewPdfButton").getAttribute("href");
    await this.page.locator("#excelGeneratingCloseButton").click();
    await this.idle();
    const response = await this.page.request.get(new URL(link, this.run.server.baseUrl).href);
    assert(response.status() === 200, "the PDF does not open", response.status());
    return response.body();
  }

  // The whole quote: the screen, then the Excel and PDF made from it, hold the same rows, amounts and totals.
  async checkQuote(expected) {
    await this.checkOutput(expected);
    const { rows, subtotal, tax, total } = expected;
    const excelBytes = await this.excel();
    await this.checkSaved(rows, "xlsx", excelBytes);
    const excel = await this.readFile("xlsx", excelBytes);
    const amount = (value) => {
      if (typeof value !== "number") return value;
      assert(Math.abs(value * 100 - Math.round(value * 100)) < 1e-6, "an Excel amount is not whole cents", value);
      return money(value);
    };
    same(excel.rows.map((row) => [row.description, row.quantity, amount(row.amount)]), rows.map(([, words, quantity, , value]) => [words, quantity, value]),
      "the Excel file does not hold the expected rows");
    // Each section heading, numbered in order: "1.0 Synthetic Floors".
    const sections = [...new Set(rows.map(([section]) => section))];
    const headings = sections.map((section, index) => `${index + 1}.0 ${section}`);
    same(excel.sections.map(({ position, title }) => `${position} ${title}`), headings, "the Excel file does not hold the expected section headings");
    const totals = [["Total", subtotal], ["GST 9%", tax], ["Total including GST", total]];
    same(excel.totals.map((row) => [row.label, amount(row.amount), row.currency]), totals.map((row) => [...row, "SGD"]), "the Excel file does not hold the expected totals");
    assert(excel.totals.every((row) => row.formula), "an Excel total is not a formula", excel.totals);
    const pdfBytes = await this.pdf();
    await this.checkSaved(rows, "pdf", pdfBytes);
    const pdf = await this.readFile("pdf", pdfBytes);
    const start = pdf.lines.findIndex((line) => printed(line).startsWith("Pos.Quantity"));
    const end = pdf.lines.findIndex((line, index) => index > start && printed(line) === printed(`Total ${subtotal} SGD`));
    assert(start >= 0 && end > start, "the PDF has no price table with the expected subtotal", pdf.lines);
    // A quote line prints as "1.2 10 sqm ...": its position, quantity, words and amount. A section heading is "1.0 ...".
    // A wide quantity wraps, so its unit prints on the line below, kept here after a "|".
    const table = [];
    for (const line of pdf.lines.slice(start + 1, end).map(printed)) {
      if (/^\d+\.\d/.test(line)) table.push(line);
      else if (table.length) table[table.length - 1] += "|" + line;
    }
    same(table.filter((line) => /^\d+\.0/.test(line)), headings.map(printed), "the PDF does not hold the expected section headings");
    const printedRows = table.filter((line) => /^\d+\.[1-9]/.test(line));
    const expectedRows = rows.map(([section, words, quantity, , value], index) => {
      const position = `${sections.indexOf(section) + 1}.${rows.slice(0, index + 1).filter((row) => row[0] === section).length}`;
      const [number, unit] = quantity.split(" ");
      const wrapped = printed(`${position} ${number} ${words} ${value}`) + "|" + unit;
      return printedRows[index] === wrapped ? wrapped : printed(`${position} ${quantity} ${words} ${value}`);
    });
    same(printedRows, expectedRows, "the PDF does not hold the expected rows");
    same(pdf.lines.slice(end, end + 3).map(printed), totals.map(([label, value]) => printed(`${label} ${value} SGD`)), "the PDF does not hold the expected totals");
  }

  // An admin, in a browser of their own, changes one cost in Settings, Pricing Reference, Manage.
  async changeReferenceCost(description, cost) {
    const admin = await this.run.signedInPage();
    await admin.locator("#settingsButton").click();
    await admin.waitForFunction(() => state.editingPricingReferenceId && state.pendingPricingReference && !pricingReferenceOperationBusy(), null, { timeout: 30000 });
    await admin.locator("[data-pricing-reference-table-open]").first().click();
    const index = await admin.locator('#pricingReferenceTableBody [data-preview-field="description"]')
      .evaluateAll((inputs, words) => inputs.findIndex((input) => input.value === words), description);
    assert(index >= 0, "the pricing reference has no such row", description);
    await admin.locator("#pricingReferenceTableBody tr[data-preview-row]").nth(index).locator('[data-preview-field="internal_cost"]').fill(cost);
    await admin.locator("#pricingReferenceTableOverlay .primary-button[data-pricing-reference-table-close]").click();
    const saved = admin.waitForResponse((response) => response.request().method() === "POST" && new URL(response.url()).pathname === "/api/settings/pricing-references", { timeout: 60000 });
    await admin.locator("#pricingReferenceSaveButton").click();
    assert((await saved).status() === 200, "the pricing reference was not saved", (await saved).status());
    await admin.waitForFunction(() => !pricingReferenceOperationBusy(), null, { timeout: 30000 });
    await admin.context().close();
  }

  // Does this, and returns what each save it made sent and got: "200 with 2 files".
  async savesOf(action) {
    const saves = [];
    const note = (response) => {
      if (response.request().method() !== "POST" || new URL(response.url()).pathname !== "/api/quote-sessions") return;
      saves.push(`${response.status()} with ${response.request().postDataJSON().draft_files?.length ?? "no"} files`);
    };
    this.page.on("response", note);
    await action();
    await this.page.waitForTimeout(1500); // a changed file or price is saved a moment later
    await this.idle();
    this.page.off("response", note);
    return saves;
  }

  // Duplicate Quote from the Dashboard; returns the copy's id.
  async duplicate(quoteId) {
    await this.page.locator(`#dashboardSessionsList [data-quote-session-id="${quoteId}"]`).click();
    await this.page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="duplicate-session"]').click();
    await this.page.waitForFunction((id) => !appIsBusy() && !state.quoteSessionRestoreBusy && state.activeAppView === "dashboard"
      && state.dashboardActiveSessionId && state.dashboardActiveSessionId !== id, quoteId, { timeout: 90000 });
    return this.page.evaluate(() => state.dashboardActiveSessionId);
  }

  async toDashboard() {
    await this.idle();
    await this.page.locator("#backToDashboardButton").click();
    await this.page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  }

  // The Dashboard's three counts: quotes, generated, with a file.
  async checkCounts(expected, message) {
    same(await this.page.evaluate(() => ["#dashboardTotalSessions", "#dashboardGeneratedSessions", "#dashboardExportedSessions"]
      .map((selector) => Number(document.querySelector(selector).innerText))), expected, message);
  }

  async checkCard(quoteId, { subtotal, total }) {
    const card = this.page.locator(`#dashboardSessionsList [data-quote-session-id="${quoteId}"]`);
    same([await card.locator(".dashboard-session-subtotal").innerText(), await card.locator(".dashboard-session-total").innerText()],
      ["SGD " + subtotal, "SGD " + total], "the Dashboard does not show the quote's totals");
  }
}
