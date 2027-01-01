// The steps of a whole quote, as staff do them, for scripts/e2e-quote-flow.mjs: Quote Basis review, Output prices,
// the Excel and PDF files and the Dashboard. A scenario states what it expects in plain values; checkQuote compares
// them with the screen and with what a customer reads in the two files.
import { assert, duplicateQuote } from "./synthetic-quote-run.mjs";
import { spawnCollect } from "./artifact-checks.mjs";
import { signIn } from "../internal-password-browser-test.mjs";
import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
const reader = fileURLToPath(new URL("../read_quote_files.py", import.meta.url));
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
const money = (value) => value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const same = (actual, expected, message) => assert(JSON.stringify(actual) === JSON.stringify(expected), message, { actual, expected });
// The Import tab of Settings, once the page has put the focus on its file box: it does so by a timer after the press, and a
// check that goes on before that has the focus taken from what it does next (#390).
export async function openImportTab(page) {
  await page.locator("#pricingReferenceImportTab").click();
  await page.waitForFunction(() => document.activeElement?.id === "pricingReferenceFile", null, { timeout: 10000 });
}
// What stands below the totals and payment terms, in the order it is read: from left to right, then down.
const closingWords = ({ notes }) => [
  "The above quote excludes:", "Organiser Admin Fees", "Power sockets which can be directly ordered with connection fees with the organiser",
  "Connection fees for electrical fittings", "Note:", ...notes.map((note, index) => `${index + 1}.00 ${note}`),
  "Synthetic Quote Company", "We accept the quotation amount and the terms", "_".repeat(29), "_".repeat(37),
  "Synthetic Signatory", "Person in charge", "Synthetic Title", "Company name & stamp", "Date:", "Date:",
].join(" ");
// Where the Standard quote template puts the logo on every page: from the corner of row 2 of column 9, its shape kept, as
// large as the 47.8 by 15.2 mm above the header details holds it (#443). Here in points.
const STANDARD_LOGO = { column: 9, row: 2, box: [135.5, 43.1] };
// A file's own bytes: their number and SHA-256.
export const fingerprint = (bytes) => [bytes.length, createHash("sha256").update(bytes).digest("hex")];
// What Output calls the total: its name counts the lines it leaves to be priced later.
const totalName = (later) => later ? `Total excl. ${later} line${later === 1 ? "" : "s"}` : "Total";
const allNear = (actual, expected, by) => actual.length === expected.length && actual.every((value, index) => Math.abs(value - expected[index]) <= by[index]);
// Everything else in a quote's files but its header, project number, payment terms and prices. A file that holds anything
// more, an internal cost or a note say, fails. Each page of the price table repeats the currency.
const restOfFile = (kind, tablePages, currency) => [
  "Synthetic Quote Company | Singapore", ...Array(tablePages).fill(currency),
  ...(kind === "xlsx" ? ["Swooshz Quote Generator", "Swooshz Quote Generator"] : []), // the workbook's own properties
];
// The words of one list that the other does not have. Files are compared by word, as PDF writers break lines differently.
const missingFrom = (list, other) => {
  const words = (texts) => texts.join(" ").split(/\s+/).filter(Boolean);
  const left = words(other);
  return words(list).filter((word) => { const index = left.indexOf(word); if (index >= 0) left.splice(index, 1); return index < 0; });
};
// What was typed, if these are its lines in a file: where words wrap, the typed text has a space or, inside a long word, nothing.
// Other words are given back as the file has them.
const unwrapped = (lines, typed) => {
  const pieces = lines.map((line) => String(line).trim());
  return new RegExp(`^${pieces.map((piece) => piece.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join(" ?")}$`).test(typed) ? typed : pieces.join(" ");
};
// A date as the PDF prints it, from the number of days Excel keeps.
const excelDate = (days) => new Date(Date.UTC(1899, 11, 30 + days)).toLocaleDateString("en-GB", { day: "2-digit", month: "long", year: "numeric", timeZone: "UTC" });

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

  // Carry on in a newly opened browser, at an address of its own: the server takes 30 quote saves a minute from each.
  async openBrowser() {
    await this.page.context().close();
    this.browsers = (this.browsers || 0) + 1;
    this.page = await this.run.signedInPage({ address: `198.51.100.${this.browsers}` });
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

  // Re on one line: select it, send a message, and wait for the canned reply (null keeps the line's tag, quantity or unit).
  async askAbout(lineId, message, reply) {
    await fs.writeFile(path.join(this.run.runRoot, "basis-chat-reply.json"), JSON.stringify(reply));
    await this.run.openPanel(this.page, "basis");
    await this.page.locator(`#basisReviewSurface li[data-basis-key="${lineId}"] .basis-line-tool`).click();
    await this.page.locator("#basisChatPrompt").fill(message);
    await this.page.locator("#basisChatSendButton").click();
    await this.page.locator("#basisChatApplyButton:not([disabled])").waitFor({ state: "visible", timeout: 30000 });
  }

  // The same, and Apply.
  async revise(lineId, message, reply) {
    await this.askAbout(lineId, message, reply);
    await this.page.locator("#basisChatApplyButton").click();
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

  // Confirm with a line still undecided (#569), or for the reason given: refused with that message, staying on Quote Basis,
  // and the quote's Output and files unchanged. Returns the message.
  async confirmRefused(why = "") {
    const quote = () => this.page.evaluate(() => JSON.stringify([state.outputRows, state.downloadFile, state.pdfFile]));
    const before = await quote();
    assert(why || await this.page.evaluate(() => unresolvedConfirmLines().length) > 0, "no line is undecided");
    await this.page.locator("#sideNextButton").click({ force: true }); // a greyed Confirm still answers with its reason
    await this.page.waitForFunction(() => !appIsBusy() && (state.activeSidePanel !== "basis" || !document.querySelector("#stepMessagePopup").hidden),
      null, { timeout: 60000 });
    await this.idle();
    const seen = await this.page.evaluate(() => ({ step: state.activeSidePanel,
      text: document.querySelector("#stepMessagePopupMessages").innerText.replace(/\s+/g, " ").trim() }));
    same(seen, { step: "basis", text: why || "Rows need a decision. Resolve all review lines before confirming quotation basis. Code: NEEDS_INPUT." },
      `Confirm with ${why ? "that left" : "an undecided line"} was not refused with the review message`);
    same(await quote(), before, "a refused Confirm changed the quote");
    return seen.text;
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

  // The two amounts Output shows for the quote on the screen, and how many of its rows are to be priced later. The total's
  // name must count those rows. A total that is not there is told with the names of what is, which hold no customer words.
  async shownTotals() {
    const { rows, cards } = await this.output();
    const later = rows.filter((row) => row.at(-1) === "Price to be discussed").length;
    const [subtotal, total] = [cards.Subtotal, cards[totalName(later)]];
    assert(subtotal && total, "Output does not show the quote's totals", { cards: Object.keys(cards), rows_priced_later: later });
    return { subtotal, total, later };
  }

  // expected: { rows: [[section, description, quantity, unit price, amount]], subtotal, tax, total, later }; later is the
  // number of lines to be priced later. A quote is in SGD unless expected.currency says another one, here and below.
  async checkOutput({ rows, subtotal, total, later = 0, currency = "SGD" }, status = "Ready") {
    const shown = await this.output();
    same(shown.rows, rows, "Output does not show the expected rows");
    same([shown.cards.Subtotal, shown.cards[totalName(later)], shown.status], [`${currency} ${subtotal}`, `${currency} ${total}`, status], "Output does not show the expected totals");
  }

  // The quote as the server saved it: its rows with their prices, its totals, and the file it keeps is the one staff just
  // opened. A quote in another currency than its price list holds each unit price as the list has it (listPrices, in the
  // order of the rows) and each amount in its own currency.
  async checkSaved({ rows, subtotal, tax, total, listPrices }, kind, bytes) {
    const response = await this.page.request.get(`${this.run.server.baseUrl}/api/quote-sessions/${await this.quoteId()}`);
    const saved = (await response.json()).quote_session;
    // An Included line is saved with no price and an amount of 0, one to be priced later with neither.
    const price = (row) => row.price_mode === "Included" && row.effective_unit_price === undefined && row.amount === 0 ? ["Included", "Included"]
      : row.effective_unit_price === undefined && row.amount === "" ? ["-", "Price to be discussed"]
        : [row.effective_unit_price, listPrices ? row.approved_quote_amount : row.amount].map((value) => typeof value === "number" ? money(value) : value);
    if (listPrices) rows = rows.map((row, index) => index < listPrices.length ? row.with(3, listPrices[index]) : row);
    same(saved.draft_state.outputRows.map((row) => [row.section, row.description, `${Number(row.quantity)} ${row.unit}`, ...price(row)]), rows, "the saved quote does not hold the expected rows and prices");
    const { commercials } = saved;
    same([commercials.subtotal, commercials.tax_amount, commercials.grand_total].map(money), [subtotal, tax, total], "the saved quote does not hold the expected totals");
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
    const file = await download;
    assert(file.suggestedFilename() === "quotation.xlsx", "the Excel has another name");
    const bytes = await fs.readFile(await file.path());
    await this.idle();
    return bytes;
  }

  // An Excel just downloaded holds the rows and totals Output shows now, whatever they are.
  async checkExcelIsOutput(bytes) {
    const [shown, read] = [await this.output(), await this.readFile("xlsx", bytes)];
    const amount = (value) => typeof value === "number" ? money(value) : value;
    same(read.rows.map((row, index) => [unwrapped(row.description, shown.rows[index]?.[1]), `${row.quantity} ${row.unit}`, amount(row.amount)]),
      shown.rows.map(([, words, quantity, , value]) => [words, quantity, value]), "the Excel does not hold the rows Output shows");
    const { subtotal, total } = await this.shownTotals();
    const currency = subtotal.split(" ")[0];
    same([read.totals.at(0), read.totals.at(-1)].map((row) => `${currency} ${amount(row.amount)}`), [subtotal, total], "the Excel does not hold the totals Output shows");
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

  // The whole quote: the screen, the saved quote, then the Excel and PDF made from it, hold the same rows, amounts and totals.
  // expected also has details (what was typed for the customer, see buildToBasis), pages (the printed pages), tablePages
  // (those the price table runs over, 1 if left out), taxName (the tax line's words, GST 9% if left out) and logo (its place
  // in the quote template, Standard's if left out).
  async checkQuote(expected, kinds = ["xlsx", "pdf"]) {
    await this.checkOutput(expected);
    for (const kind of kinds) {
      const bytes = await (kind === "xlsx" ? this.excel() : this.pdf());
      await this.checkSaved(expected, kind, bytes);
      this.checkFile(kind, await this.readFile(kind, bytes), expected);
    }
  }

  // One file as the customer reads it, each cell on its own: a position never runs into the quantity beside it.
  checkFile(kind, read, { rows, subtotal, tax, total, details, pages, tablePages = 1, taxName = "GST 9%", currency = "SGD", logo = STANDARD_LOGO }) {
    const name = kind === "xlsx" ? "Excel" : "PDF";
    same(read.unexpected, [], `the ${name} file holds something the app never puts there`);
    const amount = (value) => {
      if (kind === "pdf" || typeof value !== "number") return value;
      assert(Math.abs(value * 100 - Math.round(value * 100)) < 1e-6, "an Excel amount is not whole cents", value);
      return money(value);
    };
    // Each section heading, numbered in order ("1.0 Synthetic Floors"), and its lines below it (1.1, 1.2).
    const sections = [...new Set(rows.map(([section]) => section))];
    const positions = rows.map(([section], index) => `${sections.indexOf(section) + 1}.${rows.slice(0, index + 1).filter((row) => row[0] === section).length}`);
    same(read.sections.map(({ position, title }) => `${position} ${title}`), sections.map((section, index) => `${index + 1}.0 ${section}`),
      `the ${name} file does not hold the expected section headings`);
    same(read.rows.map((row, index) => [row.position, row.quantity, row.unit, unwrapped(row.description, rows[index]?.[1]), amount(row.amount)]),
      rows.map(([, words, quantity, , value], index) => [positions[index], ...quantity.split(/ (.*)/, 2), words, value]), `the ${name} file does not hold the expected rows`);
    const totals = [["Total", subtotal], [taxName, tax], ["Total including GST", total]];
    same(read.totals.map((row) => [row.label, amount(row.amount), row.currency]), totals.map((row) => [...row, currency]), `the ${name} file does not hold the expected totals`);
    if (kind === "xlsx") {
      same(read.logos, [this.run.logo.sha256], "the Excel file does not hold the company's logo alone");
      same(read.totals.map((row) => row.covers), [positions, ["Total"], ["Total", taxName]], "an Excel total's formula does not cover every row");
      same(read.totals.map((row) => amount(row.recalculated)), [subtotal, tax, total], "an Excel total's formula gives another amount");
    }
    same(read.header.map((value) => typeof value === "number" ? excelDate(value) : value),
      [details.customer, "Synthetic address", "Attention:", "Synthetic Reviewer", "Synthetic Lead", details.printedDate, details.project],
      `the ${name} file does not hold the expected customer, date and project in their places`);
    same(unwrapped(read.project_number, details.projectNumber), details.projectNumber, `the ${name} file does not show the project number`);
    same(read.terms.map(([number, lines], index) => [number, unwrapped(lines, details.terms[index])]),
      details.terms.map((term, index) => [`${index + 1}.00`, term]), `the ${name} file does not hold the payment terms`);
    same(read.pages, pages, `the ${name} file does not have the expected pages`);
    // Excel prints a PDF on this computer's own paper; LibreOffice, live's printer, keeps the workbook's.
    if (read.printer !== "Excel") same(read.paper, "A4 portrait", `the ${name} file is not on A4 paper`);
    this.checkLogo(kind, read, logo);
    same(unwrapped(read.closing, closingWords(details)), closingWords(details), `the ${name} file does not hold the exclusions, notes and names in their places`);
    const found = read.other.map(String);
    const rest = restOfFile(kind, tablePages, currency);
    same({ extra: missingFrom(found, rest), missing: missingFrom(rest, found) }, { extra: [], missing: [] }, `the ${name} file holds what a customer should not see, or misses something`);
  }

  // Every page shows the logo once, where the quote template puts it, and as large.
  checkLogo(kind, read, { column, row, box }) {
    const { width, height } = this.run.logo;
    const scale = Math.min(box[0] / width, box[1] / height);
    const size = [width * scale, height * scale];
    const pages = read.logo_places.map((place) => place.page);
    const places = read.logo_places.map((place) => kind === "xlsx" ? [place.column, place.row, ...place.shift, ...place.size] : place.box);
    let wanted = [column, row, 0, 0, ...size], by = [0, 0, 0, 0, 0.2, 0.2];
    if (kind === "pdf") {
      // The PDF is the sheet made smaller to fit the paper. The customer's name in row 6 and the table's headings in row 20 tell
      // how much; the logo's column starts 1.071 table widths from the table's left edge. Excel prints pictures a little smaller.
      const [customer, headings] = read.lines_down, [left, right] = read.table;
      const rowHeight = (headings - customer) / 14, shrunk = rowHeight / 18.7;
      wanted = [left + 1.071 * (right - left), headings - (20.5 - row) * rowHeight, ...size.map((side) => side * shrunk)];
      by = [8, 8, 0.1 * wanted[2], 0.1 * wanted[3]];
    }
    assert(pages.length === read.pages && pages.every((page, index) => page === index + 1) && places.every((place) => allNear(place, wanted, by)),
      `the ${kind === "xlsx" ? "Excel" : "PDF"} file does not show the logo where the quote template puts it, on every page`, { pages, places, wanted });
  }

  // Quote Company as staff see it: each field, and the logo on the page by the SHA-256 of its picture.
  async company() {
    const { fields, picture } = await this.page.evaluate(() => ({
      fields: Object.fromEntries([...document.querySelectorAll("#quoteCompanyPanel [contenteditable='true'], #quoteCompanyPanel textarea")]
        .filter((field) => field.id).map((field) => [field.id, (field.value ?? field.innerText).trim()])),
      picture: document.querySelector("#headerLogoPreview img")?.src.split(",")[1] || "" }));
    return { fields, logo: fingerprint(Buffer.from(picture, "base64"))[1] };
  }

  // Save New on Quote Company under this name. overwrites: the name is taken, so staff are asked first and press Overwrite.
  async saveProfile(name, { overwrites = false } = {}) {
    await this.page.locator("#savePresetButton").click();
    await this.page.locator("#profileNameInput").fill(name);
    await this.page.locator("#confirmProfileNameButton").click();
    if (overwrites) {
      await this.page.locator("#confirmProfileOverwriteButton").waitFor({ state: "visible", timeout: 30000 });
      same(await this.page.evaluate(() => ["#profileOverwriteTitle", "#profileOverwriteText"].map((id) => document.querySelector(id).innerText.replace(/\s+/g, " ").trim())),
        [`Overwrite "${name}"?`, `A profile named "${name}" already exists. Overwrite it with the current quote company defaults? The saved profile settings will be replaced.`],
        "a name already taken does not ask before it overwrites");
      await this.page.locator("#confirmProfileOverwriteButton").click();
    }
    await this.presetSays(`Saved "${name}".`);
    await this.idle();
  }

  async loadProfile(name) {
    await this.page.locator("#presetSelect").selectOption({ label: name });
    await this.page.locator("#loadPresetButton").click();
    await this.page.locator("#confirmProfileLoadButton").click();
    await this.presetSays(`Loaded "${name}".`);
    await this.idle();
  }

  async presetSays(words) {
    await this.page.waitForFunction((text) => document.querySelector("#presetStatus").innerText.trim() === text, words, { timeout: 30000 })
      .catch(async () => same(await this.page.locator("#presetStatus").innerText(), words, "Quote Company does not say what became of the profile"));
  }

  // The names under Saved Profiles in Current Profile.
  savedProfiles() {
    return this.page.locator('#presetSelect optgroup[label="Saved Profiles"] option').allInnerTexts();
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

  // An admin saves the pricing reference with these changed: its currency, its tax, its items, or the cost of every item.
  // Returns the pricing reference as it was before.
  async changeReference({ currency, taxRate, cost, items: wanted }) {
    const route = "/api/settings/pricing-references";
    const { body } = await this.run.api(this.page, "GET", `${route}/synthetic-reference?source=company`);
    const reference = body.pricing_reference;
    const items = wanted ?? (cost === undefined ? reference.items
      : reference.items.map(({ sale_unit_price, ...item }) => ({ ...item, internal_cost: cost })));
    const saved = await this.run.api(this.page, "POST", route, { id: reference.id, source: "company", label: reference.label, items,
      tax: taxRate === undefined ? reference.tax : { ...reference.tax, rate: taxRate }, currency: currency ?? reference.currency,
      update_existing: true, editing_reference_id: reference.id, save_revision: body.save_revision });
    assert(saved.status === 200, "the pricing reference was not saved", saved);
    return reference;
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

  // Duplicate Quote from the Dashboard; returns the id of the copy, which is then open.
  async duplicate(quoteId) {
    const { id, view, error } = await duplicateQuote(this.page, quoteId);
    assert(!error && view === "quote", "the new quote was not made and opened", { error, view });
    return id;
  }

  // Duplicate Quote, and the page is loaded again before the copy has its prices, after `beforeRefresh`; returns the id of the
  // quote that is open then.
  async duplicateRefreshed(quoteId, beforeRefresh = async () => {}) {
    const asked = new Promise((resolve) => { this.page.route("**/api/quote-sessions/pricing-selections", (route) => resolve(route.request().postDataJSON()), { times: 1 }); });
    await this.page.locator(`#dashboardSessionsList [data-quote-session-id="${quoteId}"]`).click();
    await this.page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="duplicate-session"]').click();
    await beforeRefresh((await asked).quote_session.session_id);
    await this.refresh();
    await this.idle();
    return this.quoteId();
  }

  // Duplicate Quote refused: staff are told, and the Dashboard lists no new quote, also after a refresh.
  async duplicateRefused(quoteId, why, { beforeRefresh = async () => {} } = {}) {
    await this.listHere();
    const before = await this.page.locator("#dashboardTotalSessions").innerText();
    await this.page.locator(`#dashboardSessionsList [data-quote-session-id="${quoteId}"]`).click();
    await this.page.locator('#dashboardSelectedSessionPanel [data-dashboard-panel-action="duplicate-session"]').click();
    await this.page.locator("#dashboardSelectedSessionPanel").getByText(`The new quote was not made: ${why}`).waitFor({ timeout: 60000 });
    await beforeRefresh();
    await this.page.reload();
    await this.page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy() && state.activeAppView === "dashboard", null, { timeout: 60000 });
    await this.listHere();
    same(await this.page.locator("#dashboardTotalSessions").innerText(), before, "a refused duplicate left a quote behind");
  }

  // The server refused a step because the pricing reference changed. The message says how to go on, and these are its steps:
  // the list on Upload shows no reference until staff choose one, then Next. rate: for a quote in a currency of its own
  // whose reference went to another one: Next asks for the rate between the two, and goes on once it is typed.
  async chooseReferenceAgain({ rate = "" } = {}) {
    await this.page.waitForFunction(() => !appIsBusy() && quoteCommercialReviewRequired(), null, { timeout: 60000 });
    await this.idle();
    // A quote that has no result yet goes on to its analysis.
    const analysed = await this.page.evaluate(() => quoteHasDerivedResults());
    const next = analysed ? "Next" : "Start Analysis";
    const said = await this.page.locator("#stepMessagePopupMessages:visible, #excelGeneratingModal:visible").allInnerTexts();
    assert(said.some((words) => words.includes(`the pricing reference changed after this quote took its prices. On the Upload step, choose the pricing reference, then press ${next}. The new prices come in when you press Confirm Quotation Basis on the Quote Basis step.`)),
      "the message does not say how to go on with a changed pricing reference", said);
    if (await this.page.locator("#excelGeneratingModal").isVisible()) await this.page.locator("#excelGeneratingCloseButton").click();
    await this.run.openPanel(this.page, "images");
    same(await this.page.evaluate(() => [elements.profileSelect.value, elements.profileSelect.selectedOptions[0]?.text]), ["", "Choose a pricing reference"],
      "the pricing reference list does not ask staff to choose");
    await this.page.locator("#profileSelect").selectOption("company::synthetic-reference");
    await this.page.locator("#sideNextButton").click();
    if (rate) {
      await this.page.locator("#stepMessagePopupMessages").getByText("Complete Upload details: Exchange rate above 0.").waitFor({ timeout: 60000 });
      await this.page.locator("#quoteExchangeRate").fill(rate);
      await this.page.locator("#quoteExchangeRate").press("Tab");
      await this.page.locator("#sideNextButton").click();
    }
    if (analysed) await this.page.waitForFunction(() => !appIsBusy() && state.activeSidePanel === "basis", null, { timeout: 60000 });
    else await this.page.locator("#analysisConfirmStartButton").waitFor({ timeout: 60000 });
    await this.idle();
  }

  // Next, from the step a quote opens on, as far as Output.
  async nextToOutput() {
    while (await this.page.evaluate(() => state.activeSidePanel) !== "output") {
      const step = await this.page.evaluate(() => state.activeSidePanel);
      await this.page.locator("#sideNextButton").click();
      await this.page.waitForFunction((from) => state.activeSidePanel !== from && !appIsBusy(), step, { timeout: 60000 });
      await this.idle();
    }
  }

  async toDashboard() {
    await this.idle();
    await this.page.locator("#backToDashboardButton").click();
    await this.page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
  }

  // The Dashboard shows its list, or that it could not be read. Until then its counts are a dash (#429).
  async listHere() {
    await this.page.waitForFunction(() => !state.quoteSessionsLoading && !appIsBusy(), null, { timeout: 60000 });
  }

  // The Dashboard's three counts: quotes, generated, with a file.
  async checkCounts(expected, message) {
    await this.listHere();
    same(await this.page.evaluate(() => ["#dashboardTotalSessions", "#dashboardGeneratedSessions", "#dashboardExportedSessions"]
      .map((selector) => Number(document.querySelector(selector).innerText))), expected, message);
  }

  async checkCard(quoteId, { subtotal, total, currency = "SGD" }) {
    const card = this.page.locator(`#dashboardSessionsList [data-quote-session-id="${quoteId}"]`);
    same([await card.locator(".dashboard-session-subtotal").innerText(), await card.locator(".dashboard-session-total").innerText()],
      [`${currency} ${subtotal}`, `${currency} ${total}`], "the Dashboard does not show the quote's totals");
  }

  // The files the server keeps with the quote: [name, length and SHA-256 of the bytes it stored], not the size the browser gave it.
  async savedFiles() {
    const response = await this.page.request.get(`${this.run.server.baseUrl}/api/quote-sessions/${await this.quoteId()}`);
    return (await response.json()).quote_session.draft_files.map((file) => [file.name, ...fingerprint(Buffer.from(file.data_url.split(",")[1], "base64"))]);
  }

  async loaded() {
    await this.page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting, null, { timeout: 60000 });
  }

  async refresh() {
    await this.page.reload();
    await this.loaded();
  }

  async signInAgain() {
    await signIn(this.page, this.run.server.baseUrl);
    await this.loaded();
  }

  // The same quote in a second browser, as another computer sees it, while this one stays open.
  async secondBrowser(quoteId) {
    const other = new QuoteFlow(this.run, await this.run.signedInPage({ address: "203.0.113.2" }));
    await this.run.openDashboardQuote(other.page, quoteId);
    await this.run.openPanel(other.page, "output");
    return other;
  }

  // Download Excel or View PDF on a quote that another browser has changed since: no file, and the message that says so.
  async fileRefused(button) {
    const files = [];
    const note = (download) => files.push(download.suggestedFilename());
    this.page.on("download", note);
    await this.page.locator(button).click();
    await this.page.locator("#reopenQuoteButton").waitFor({ state: "visible", timeout: 60000 });
    this.page.off("download", note);
    same([await this.page.locator("#excelGeneratingTitle").innerText(), await this.page.locator("#sideViewPdfButton").getAttribute("href"), files],
      ["Quote not saved", "#", []], "a quote changed in another browser still gives its files");
  }

  // An admin saves a quote template and makes it the one every quote uses.
  async useTemplate(definition) {
    const route = "/api/settings/quote-templates";
    const saved = await this.run.api(this.page, "POST", route, { definition });
    const chosen = await this.run.api(this.page, "POST", route + "/default", { template_id: saved.body.template?.id });
    same([saved.status, chosen.status], [200, 200], "the quote template was not saved as the default");
  }
}
