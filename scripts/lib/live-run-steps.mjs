// What a live feature run does, in order, as staff would: the checklist lines (docs/internal-uat.md) that make, change
// and delete one of each kind of item, and what a customer reads in the files. Made-up content only. Every request of
// these pages passes the guard, so a wrong step can fail but cannot reach another person's item.
import fs from "node:fs/promises";
import path from "node:path";
import { AI_DRAFT_RESERVE_USD, AI_PRICING_ENRICHMENT_USD } from "./ai-budget.mjs";
import { pdfFontNames, unexpectedPdfFonts, validatePdf } from "./artifact-checks.mjs";
import { DESIGN_LINE } from "./design-file.mjs";
import { showDrawnBooth } from "./drawn-booth.mjs";
import { answerOf, saysGone } from "./live-run-answer.mjs";
import { must, mustBeSameRows, SAVE_MS } from "./live-run-page.mjs";
import { asIssued, syntheticPdf } from "./synthetic-quote-run.mjs";

// What a failure may say of a Quote Basis line: its quantity can hold words.
const decisionOf = ({ tag, undecided }) => ({ tag, undecided });

// A line that could not be run, with the reason a person reads. Never counted as a pass.
export class NotRun extends Error {}

// The checks of a file that a valid template can fail though the app is right: its fonts, words of its own, a block it leaves
// out, a narrow column. The run's own template is a copy of Standard, so with it each of them is a fault. With the workspace's
// own, live's settings decide: the step does all its other checks, and then ends NOT RUN.
class LayoutChecks {
  #open = [];

  constructor({ runsTemplate }) { this.runsTemplate = runsTemplate; }

  // part: what is checked, as the reason names it. Nothing of the file is in that.
  must(ok, part, message, detail) {
    if (ok) return;
    must(!this.runsTemplate, message, detail);
    this.#open.push(part);
  }

  // The last thing a step does. held: what it did check, so that nobody reads the reason as "no file was made".
  async end(app, held) {
    if (!this.#open.length) return;
    await app.mustEndWithNoBox();
    throw new NotRun(`the workspace's own template lays this file out, and may be why this does not hold: ${this.#open.join(", ")}. Checked and right: ${held}`);
  }
}

// Letters that no words of a template have in this order so near each other. A look for a leak ignores spaces and capitals and
// lets other letters in between, so what it looks for has these: "TEST terms" with the heading "Remarks" beside it is no leak.
const MARK = "JQX";
// Starts each remark of the made-up price list. A file that has it shows a remark. Short, so that a narrow block of notes or
// payment terms does not break it in two, with the words of the block beside it in between.
const REMARK = `TEST${MARK}`;
// The made-up price list: section, description, unit, cost, markup, remarks.
export const PRICES = [["Flooring", "TEST needle punch carpet", "sqm", 10, 2, `${REMARK} carpet floor`], ["Flooring", "TEST raised platform", "sqm", 20, 2, `${REMARK} platform`],
  ["Structure", "TEST painted back wall panel", "sqm", 30, 2, `${REMARK} wall partition`], ["Furniture", "TEST reception counter", "no", 100, 2, `${REMARK} counter desk`],
  ["Electrical", `TEST LED arm light ${MARK}`, "no", 15, 2, `${REMARK} light spotlight`], ["Graphics", "TEST printed graphic panel", "sqm", 25, 2, `${REMARK} graphic print`]];
const savedUnit = (unit) => (unit === "no" ? "nos" : unit); // The app's own word for it.
const CSV = ["section,description,unit_hint,internal_cost,markup_multiplier,remarks", ...PRICES.map((row) => row.join(","))].join("\n");
const CUSTOMER = { "#clientNameEditor": "TEST - live check, please ignore", "#clientAttentionEditor": "Test Team", "#clientTitleEditor": "Test Lead",
  "#clientAddressEditor": "Test address", "#projectTitleEditor": "TEST booth", "#showName": "TEST show" };
// Where the server keeps each box of the Customer step.
const SAVED_AS = { "#clientNameEditor": ["client", "name"], "#clientAttentionEditor": ["client", "attention"], "#clientTitleEditor": ["client", "title"],
  "#clientAddressEditor": ["client", "address"], "#projectTitleEditor": ["project", "title"], "#showName": ["project", "show_name"],
  "#projectNumberEditor": ["project_number"], "#quoteDate": ["quote_date"] };
// Words that would be a formula in a sheet, where a quote in another currency has its client, title, terms and notes.
const FORMULAS = { "#clientNameEditor": "=1+1 TEST - live check, please ignore", "#projectTitleEditor": "+1 TEST booth", "#paymentTermsEditor": "-1 TEST payment terms", "#standardNotesEditor": "@SUM(1) TEST note" };
// The made-up quote gives LIGHT an X, so its name has the mark too.
const [CARPET, , WALL, COUNTER, LIGHT] = PRICES.map(([, name]) => name);
// The Quote Basis of the quote that needs no AI: three lines of the price list, one it does not have, two notes, and one
// line that Confirm cannot give a quantity by itself, as it makes two rows.
const MADE_UP = [{ id: "test-carpet", section: "Flooring", text: CARPET, quantity: 24, unit: "sqm", item: CARPET },
  { id: "test-wall", section: "Structure", text: `${WALL} behind the counter`, quantity: 13.44, unit: "sqm", item: WALL },
  { id: "test-counter", section: "Furniture", text: COUNTER, quantity: 1, unit: "no", item: COUNTER },
  { id: "test-tables", section: "Furniture", text: "TEST tall round tables with cream tops", quantity: 3, unit: "nos" },
  { id: "test-sized-note", section: "Furniture", text: "TEST brochure racks, number to confirm", quantity: null, unit: "", note: true },
  { id: "test-note", section: "Furniture", text: "TEST storage room, to confirm with the organiser", quantity: null, unit: "", note: true },
  { id: "test-no-size", section: "Furniture", text: "TEST literature stand", quantity: null, unit: "" },
  { id: "test-blank", section: "Electrical", text: LIGHT, quantity: null, unit: "", item: LIGHT, rows: 2 }];
const SERVICE = "standard-project-management-fee";
// The second quote's own currency, and its rate from the price list's.
const [CURRENCY, RATE] = ["USD", 0.75];
const TERMS = ["TEST half on order", "TEST a third before the build-up", "TEST the rest after the show"];
// What Re is asked to put at the end of a line. No number, unit or item is in it, so nothing else of the line has to change.
const RE_WORDS = "and site coordination";
const COMPANY = { "#headerDetailsEditor": "TEST header", "#quoteCompanyNameEditor": "TEST company", "#acceptanceTextEditor": "TEST acceptance",
  "#companySignatoryEditor": "TEST signatory", "#companyTitleEditor": "TEST title", "#companyDateLabelEditor": "Date:", "#personLabelEditor": "Name:",
  "#stampLabelEditor": "Company stamp", "#dateLabelEditor": "Date:", "#termsHeadingEditor": "TEST terms", "#paymentTermsEditor": TERMS.join("\n") };

// Made by the admin's sign-in, used by both.
const SHARED = ["priceList", "template", "tagged", "label"];

// What the steps share: the signed-in pages, the run's names and files, and what has been made so far.
export class StepKit {
  // sent(route): how often the guard let that write out. signIn(seat): one more signed-in page in a browser of its own.
  // design: what the run knows of 3D files.
  constructor({ name, tag, sent, signIn, design }) {
    Object.assign(this, { name, tag, sent, signIn, design });
    this.seats = {};
    this.have = {};
    this.kits = { admin: this };
  }

  get admin() { return this.seats.admin; }
  named(kind) { return `${this.name} ${kind}`; }

  // The kit as one sign-in has it: the quotes and profiles it made are its own, so one step can be done by both.
  as(seat) {
    if (!this.kits[seat]) {
      const have = Object.defineProperties({}, Object.fromEntries(SHARED.map((what) => [what, { get: () => this.have[what] }])));
      this.kits[seat] = Object.assign(Object.create(this), { have, named: (kind) => `${this.name} ${seat} ${kind}` });
    }
    return this.kits[seat];
  }

  need(what, words) {
    if (!this.have[what]) throw new NotRun(`it needs ${words}, which this run could not make`);
    return this.have[what];
  }

  // The drawn booth as PNG and JPEG, and a small WebP and PDF.
  async files(app) {
    if (this.drawn) return this.drawn;
    const page = await app.window.context.newPage();
    await showDrawnBooth(page);
    const webp = await page.evaluate(() => {
      const canvas = Object.assign(document.createElement("canvas"), { width: 400, height: 300 });
      canvas.getContext("2d").fillRect(0, 0, 400, 300);
      return canvas.toDataURL("image/webp").split(",")[1];
    });
    const made = [["png", "image/png", await page.screenshot()], ["jpg", "image/jpeg", await page.screenshot({ type: "jpeg" })],
      ["webp", "image/webp", Buffer.from(webp, "base64")], ["pdf", "application/pdf", syntheticPdf(1)]];
    await page.close();
    this.drawn = made.map(([kind, mimeType, buffer]) => ({ name: `test-booth.${kind}`, mimeType, buffer }));
    return this.drawn;
  }
}

// lines: the checklist lines it covers. seat: the sign-in that does it. usd: the most its paid AI calls can cost.
// skips: what those lines also ask for and no step of the run does, in words, or per line as { line: words }. Such a line
// can never read PASS. A step returns what it saw, for the same reason, and as left_out, per line, what the app of this run
// did not let it do.
export const step = (seat, lines, name, run, { usd = 0, skips = "" } = {}) => ({ seat, lines: lines.split(" "), name, run, usd, skips });

// What no customer's file may show, each in every form in which the app keeps or reads it: a square metre in another word than
// sqm (normalize_pricing_unit in webapp/quote_engine.py), and the names of a price list's own columns, such as internal_cost.
const OTHER_UNITS = /(?<![a-z])m2(?![a-z\d])|m\s*(?:\u00b2|\^\s*2)|\bsq(?:\.\s*|\s+)m\b|\bsq(?:uare|\.)?\s*met(?:re|er)s?\b/i;
const INTERNAL_WORDS = /markup|(?<![a-z])cost(?![a-z])|supplier/i;
const squash = (text) => String(text).replace(/\s+/g, "");
// Finds words that a printed file may break up: up to three letters of the cell beside them can stand between two of theirs.
const asLetters = (text, flags) => new RegExp([...squash(text)].map((letter) => letter.replace(/\W/, "\\$&")).join(".{0,3}"), flags);
// Whether a file has words that must not be there, also in small letters: the app keeps a price list's words so too.
const shows = (words, text) => asLetters(text, "i").test(squash(words));
const amount = (card) => Number(card.replace(/[^0-9.]/g, ""));
const bothSeats = (make) => ["admin", "staff"].flatMap(make);

const taxWords = ({ label, rate }) => `${label} ${Number((rate * 100).toFixed(2))}%`;
const readJson = async (app, route) => (await app.page.request.get(app.window.baseUrl + route)).json();
const priceLists = async (app) => (await readJson(app, "/api/settings/pricing-references")).pricing_references;
const quoteList = async (app) => (await readJson(app, "/api/quote-sessions")).quote_sessions;
const cardsOf = (app) => app.page.locator("#dashboardSessionsList [data-quote-session-id]").evaluateAll((cards) => cards.map((card) => card.dataset.quoteSessionId));

// Output's table shows these rows of the quote, each in its place, with its price and amount.
async function mustBeInTheTable(app, rows) {
  const { rows: table } = await app.output();
  const same = (shown, held) => squash(shown).toLowerCase() === squash(String(held ?? "").trim() || "???").toLowerCase();
  const wrong = (row, [section, description, quantity, price, sum]) => {
    if (!same(section, row.section) || !same(description, row.description) || parseFloat(quantity) !== row.quantity || !same(quantity.replace(/^\S+/, ""), row.unit)) return true;
    if (row.mode === "Included") return !price.startsWith("Included") || !sum.startsWith("Included");
    if (row.shown === null) return !/^(\?\?\?|-)/.test(price);
    return Math.abs(amount(price) - row.shown) > 0.005 || Math.abs(amount(sum) - Math.round(row.shown * row.quantity * 100) / 100) > 0.011;
  };
  const places = rows.flatMap((row, at) => (!table[at] || wrong(row, table[at]) ? [at + 1] : []));
  must(table.length === rows.length && !places.length, "Output's table does not show the quote's rows", { rows: rows.length, shown: table.length, wrong_at: places });
  return table;
}

// Output on the screen, as the Excel or the PDF must have it: every row, the amount beside each as it is written there, and
// the two totals.
async function onScreen(app) {
  const { subtotal, total, later } = await app.shownTotals();
  const rows = await app.rows();
  const amounts = (await mustBeInTheTable(app, rows)).map((row) => row.at(-1));
  return { rows, amounts, subtotal: amount(subtotal), total: amount(total), later };
}

// How many rows a file leaves out, by the first letters of their words. Each place in it counts for one row, the longest
// first: one row's words can be the start of another's.
function rowsMissing(rows, words, letters = Infinity) {
  let left = squash(words);
  const wanted = rows.map((row) => squash(row.description).slice(0, letters)).sort((a, b) => b.length - a.length);
  return wanted.filter((text) => { const at = left.indexOf(text); if (at >= 0) left = `${left.slice(0, at)}\n${left.slice(at + text.length)}`; return at < 0; }).length;
}

// Whether a cell of the Excel has a row's amount as Output shows it, or the words in its place, such as Included.
const isAmount = (cell, shown) => (/\d/.test(shown) ? /^[\d.]+$/.test(cell) && Math.abs(Number(cell) - amount(shown)) < 0.006 : squash(cell) === squash(shown));

// How many of the rows' amounts the Excel leaves out, whichever column its template puts them in. A template has one such
// column, with the totals in it, so all of them must stand in the same: the Unit price of a row with a quantity of 1 is no
// amount. A cell counts for one row, and a total's for none.
function amountsMissing(amounts, places, formulas) {
  const columns = {};
  for (const [place, cell] of Object.entries(places)) (columns[place.replace(/\d/g, "")] ??= []).push(cell);
  return Math.min(...Object.values(columns).map((left) => {
    const take = (matches) => { const at = left.findIndex(matches); if (at >= 0) left.splice(at, 1); return at >= 0; };
    for (const { value } of formulas) take((cell) => cell !== "" && Number(cell) === Number(value));
    return amounts.filter((shown) => !take((cell) => isAmount(cell, shown))).length;
  }));
}

// For a template that is a copy of Standard: how many rows of Output do not stand in the Excel with their own quantity and
// amount beside their words. The first line of the words, the number and the amount are cells of one row of the sheet.
function rowsAstray(rows, amounts, places) {
  const lines = new Map();
  for (const [place, words] of Object.entries(places)) {
    const line = place.replace(/\D/g, "");
    lines.set(line, [...(lines.get(line) ?? []), words]);
  }
  const left = [...lines.values()];
  return rows.filter(({ description, quantity }, at) => {
    const text = squash(description);
    const startsIt = (cell) => squash(cell).length >= Math.min(18, text.length) && text.startsWith(squash(cell));
    const found = left.findIndex((cells) => cells.some(startsIt) && cells.some((cell) => parseFloat(cell) === quantity) && cells.some((cell) => isAmount(cell, amounts[at])));
    if (found >= 0) left.splice(found, 1);
    return found < 0;
  }).length;
}

// The amounts in a PDF's words, each as a whole one: 234.50 is not in 1,234.50.
const printedAmounts = (words) => words.match(/\d[\d,]*\.\d{2}(?!\d)/g) ?? [];
const asPrinted = (sum) => sum.toLocaleString("en-US", { minimumFractionDigits: 2 });

// How many rows have no line of their own in the PDF, with the start of their words and their amount, or the words in its
// place, such as Included. Whatever the template, the app puts these two on one line of the sheet, so words of the
// template's own are no row. Nine letters fit its narrowest description. An amount shrunk to fit can be read as
// a line just above or below, which then holds no row's start. A line counts for one row, and one that fits two rows goes to
// the row that has no other.
function rowsWithoutALine(rows, amounts, lines) {
  const starts = rows.map(({ description }) => asLetters([...squash(description)].slice(0, 9).join("")));
  const hasStart = (line) => starts.some((start) => start.test(squash(line)));
  const withAmountLine = lines.map((line, at) => [line, ...[lines[at - 1], lines[at + 1]].filter((near) => near !== undefined && !hasStart(near))].join("\n"));
  const hasAmount = (words, shown) => (/\d/.test(shown) ? printedAmounts(words).includes(asPrinted(amount(shown))) : squash(words).includes(squash(shown)));
  const fits = rows.map((_, row) => [...lines.keys()].filter((at) => starts[row].test(squash(lines[at])) && hasAmount(withAmountLine[at], amounts[row])));
  const rowOf = new Map();
  const place = (row, tried) => fits[row].some((line) => {
    if (tried.has(line)) return false;
    tried.add(line);
    if (rowOf.has(line) && !place(rowOf.get(line), tried)) return false;
    rowOf.set(line, row);
    return true;
  });
  return rows.filter((_, row) => !place(row, new Set())).length;
}

// The PDF's words, one line of it in each line, have every amount and total. Two rows of one amount need it twice. They also
// have every row of Output, by the start of its words. A narrow column can break those over lines, with other cells between
// them: such a row is still there if it has a line of its own.
export function mustBeInThePdf(words, { rows, amounts, subtotal, total }, layout = new LayoutChecks({ runsTemplate: true })) {
  const printed = printedAmounts(words);
  const lost = (sums) => sums.filter((sum) => {
    const at = printed.indexOf(asPrinted(sum));
    if (at >= 0) printed.splice(at, 1);
    return at < 0;
  }).length;
  must(!lost([subtotal, total]), "the PDF does not show the app's totals");
  const gone = lost(amounts.filter((sum) => /\d/.test(sum)).map(amount));
  must(!gone, "the PDF does not show each row's amount", { rows: rows.length, missing: gone });
  const missing = rowsMissing(rows, words, 18);
  if (!missing) return;
  const without = rowsWithoutALine(rows, amounts, words.split("\n"));
  must(!without, "a row is missing from the PDF", { rows: rows.length, missing: without });
  layout.must(false, "the start of each row's words", "a row is missing from the PDF", { rows: rows.length, missing });
}

// The subtotal is the sum of the rows, with nothing for one that is Included or priced later.
async function mustAddUp(app) {
  const { rows, subtotal } = await onScreen(app);
  const sum = rows.reduce((all, row) => all + (row.mode === "Included" ? 0 : Math.round((row.shown ?? 0) * row.quantity * 100)), 0) / 100;
  must(Math.abs(sum - subtotal) < 0.011, "the subtotal is not the sum of the rows", { sum, subtotal });
  return subtotal;
}

// Output's header and the saved quote's totals: what the quote was given, the same on both, and right to the cent.
async function mustHaveItsTotals(kit, app, id) {
  const { rows, amounts, total } = await onScreen(app);
  const subtotal = await mustAddUp(app);
  const cents = (value) => Math.round(value * 100);
  const sum = amounts.reduce((all, shown) => all + cents(amount(shown)), 0);
  must(sum === cents(subtotal), "the amounts on Output do not add up to its subtotal", { amounts: sum / 100, subtotal });
  const { commercials: saved, pricing_reference: used } = await app.server(id);
  const list = (await priceLists(kit.admin)).find((reference) => reference.id === used.id && reference.source === used.source);
  must(list, "the quote's price list is not one of the server's");
  const [currency, rate] = kit.have.typed === id ? [CURRENCY, RATE] : [list.currency, 1];
  const header = { "#outputStatusPill": "Ready", "#outputSourceLabel": list.label.replace(/\s+/g, " ").trim(), "#outputPricingReferenceCurrency": currency, "#outputPricingReferenceTax": taxWords(list.tax),
    "#outputQuoteExchangeRate": String(rate), "#outputTotalLines": `${rows.length} approved line${rows.length === 1 ? "" : "s"}` };
  const wrong = [];
  for (const [part, words] of Object.entries(header)) if ((await app.text(part)) !== words) wrong.push(part);
  must(!wrong.length, "Output's header does not say what the quote has", wrong);
  const { subtotal: net, tax_amount: tax, grand_total: gross, tax_rate: share } = saved;
  must(saved.currency === currency && saved.exchange_rate === rate && taxWords({ label: saved.tax_label, rate: share }) === taxWords(list.tax), "the quote is saved with another currency, rate or tax", [saved.currency, saved.exchange_rate, share]);
  must(net !== null && Math.abs(tax * 100 - net * 100 * share) < 0.5 + 1e-6 && cents(net) + cents(tax) === cents(gross), "the saved tax is not its rate times the subtotal, or the total is not their sum", { net, tax, gross, share });
  must(cents(net) === cents(subtotal) && cents(gross) === cents(total), "Output shows other totals than the saved quote", { saved: [net, gross], shown: [subtotal, total] });
  return { currency, rate, rows: rows.length, subtotal: net, tax, total: gross };
}

// What a downloaded Excel holds, once it has every row of Output with its amount, and formulas that give Output's totals.
// runsTemplate: it is laid out by the run's own copy of Standard, so each row's quantity and amount stand beside its words.
// The workspace's own template may have no quantity, or a description so narrow that a row's words take more lines.
async function readExcel(app, bytes, { runsTemplate }) {
  const { cells, words, formulas, places } = await app.workbook(bytes);
  const { rows, amounts, subtotal, total, later } = await onScreen(app);
  const missing = rowsMissing(rows, words);
  must(!missing, "a row is missing from the Excel", { rows: rows.length, missing });
  if (runsTemplate) {
    const astray = rowsAstray(rows, amounts, places);
    must(!astray, "a row of the Excel does not have its own quantity and amount beside it", { rows: rows.length, astray });
  } else {
    const lost = amountsMissing(amounts, places, formulas);
    must(!lost, "the Excel does not have each row's amount", { rows: rows.length, missing: lost });
  }
  const values = formulas.map(({ value }) => Number(value));
  must([subtotal, total].every((shown) => values.some((value) => Math.abs(value - shown) < 0.006)), "the Excel's totals are not formulas that give the app's totals", { app: [subtotal, total], excel: values });
  return { cells, words, formulas, rows, subtotal, total, later };
}

// A file made for the customer holds the words that look like formulas as words, and nothing internal.
function mustBeForCustomers(words, file, texts, layout) {
  const internal = `the ${file} shows something a customer must not see`;
  must(!shows(words, REMARK), internal);
  layout.must(!OTHER_UNITS.test(words) && !INTERNAL_WORDS.test(words), "no word that a customer must not see", internal);
  const missing = texts.filter((text) => !squash(words).includes(squash(text)));
  layout.must(!missing.length, "each typed text as it was typed", `the ${file} does not show what was typed as it was typed`, missing.length);
}

// A new quote with the four files and the picked price list, saved up to Quote Company. design: what the run knows of 3D
// files, for a quote that also takes its made-up one.
async function startQuote(kit, app, priceList, design = null) {
  const { page } = app;
  const files = [...await kit.files(app)];
  await app.home();
  await page.locator("#newQuoteButton").click();
  await page.locator("#imageIntake").waitFor({ state: "visible" });
  const leftOut = design && await design.leftOut(page);
  if (design && !leftOut) {
    files.push(design.take());
    kit.have.design = design;
  }
  await page.locator("#imageInput").setInputFiles(files);
  await page.waitForFunction((count) => state.images.length === count, files.length);
  const shown = await page.locator("#fileList .file-item").evaluateAll((items) => items.map((item) => [item.querySelector("strong").innerText.trim(), item.querySelectorAll("button[data-remove-image]").length]));
  must(JSON.stringify(shown) === JSON.stringify(files.map(({ name }) => [name, 1])), "not every file is listed by its name with a remove button", shown.length);
  must((await app.text("#imageUploadStatus")) === `${files.length} new reference files added.`, "the page does not say that the files were added");
  const saved = await priceLists(kit.admin);
  const listed = await page.locator("#profileSelect option:not([value=''])").allTextContents();
  must(listed.sort().join("\n") === saved.map(({ label }) => label).sort().join("\n"), "Upload does not list the workspace's price lists", [listed.length, saved.length]);
  const list = priceList ? page.locator("#profileSelect option").filter({ hasText: priceList }) : page.locator("#profileSelect option:not([disabled]):not([value=''])").first();
  const value = await list.getAttribute("value");
  await page.locator("#profileSelect").selectOption(value);
  must((await app.text("#selectedPricingReferenceSummary")) === "Selected. Continue to apply this pricing reference.", "the page does not say that the price list is selected");
  const { pricingReferenceId, source } = await page.evaluate((option) => pricingReferenceSelectionFromValue(option), value);
  const picked = saved.find((reference) => reference.id === pricingReferenceId && reference.source === source);
  must(picked, "the picked price list is not one of the server's");
  const basis = [picked.currency, taxWords(picked.tax)];
  const mustShowBasis = async () => {
    const shown = [await app.text("[data-reference-basis-currency]"), await app.text("[data-reference-basis-tax]")];
    must(shown.join() === basis.join(), "Reference basis does not show the price list's currency and tax", shown);
  };
  await mustShowBasis();
  // Start Analysis saves the quote before it asks; Cancel leaves it on Upload.
  await page.locator("#sideNextButton").click();
  await page.locator("#analysisConfirmModal.is-open").waitFor();
  await page.locator("#analysisConfirmCancelButton").click();
  await page.locator("#analysisConfirmModal").waitFor({ state: "hidden" });
  await app.idle();
  const id = await app.quoteId();
  const { pricing_reference: used, draft_state: { quoteDetails: details } } = await app.server(id);
  must(used.id === picked.id && used.source === picked.source, "the quote does not use the picked price list");
  must(details.currency === picked.currency && taxWords(details.tax) === taxWords(picked.tax), "the quote is not saved with the price list's currency and tax", [details.currency, details.tax]);
  // The page writes Reference basis anew once the price list is the quote's.
  await mustShowBasis();
  return { quote: id, own_price_list: Boolean(priceList), files: files.length, basis, ...(leftOut ? { left_out: { [DESIGN_LINE]: leftOut } } : {}) };
}

// The quote both sign-ins start with: every kind of file the run can send.
async function startWithEveryFile(kit, app) {
  const seen = await startQuote(kit, app, kit.have.priceList, kit.design);
  kit.have.draft = seen.quote;
  return seen;
}

// Customer, where Confirm leads: filled in and saved with Next.
async function fillCustomer(kit, app, id, number, words = {}) {
  await app.panel("customer");
  const typed = { ...CUSTOMER, "#projectNumberEditor": number, "#quoteDate": new Date().toISOString().slice(0, 10), ...words };
  await app.fill(typed);
  await app.next("quote_company");
  const { draft_state: { quoteDetails: details } } = await app.server(id);
  const unsaved = Object.entries(typed).filter(([box, value]) => SAVED_AS[box].reduce((part, key) => part?.[key], details) !== value).map(([box]) => box);
  must(!unsaved.length, "the Customer step is not saved on the server", unsaved);
  return { boxes_saved: Object.keys(typed).length };
}

async function fillLogo(kit, app) {
  await app.page.locator("#headerLogoInput").setInputFiles((await kit.files(app))[0]);
  await app.page.locator("#headerLogoPreview img").waitFor();
}

// Signed out, before each sign-in.
export const SIGNED_OUT_STEPS = [
  step("each", "SI-01", "The sign-in form, when signed out", async (kit, app) => {
    const { page } = app;
    must(/Sign in required.*Sign in to open the quote generator\./.test(await app.toSignInForm()), "the app's address does not say that a sign-in is needed");
    const text = await app.text("body");
    must(/Staff sign in.*Enter your approved staff email and the password for your role\./.test(text), "the app does not ask to sign in");
    must(await page.getByLabel("Email", { exact: true }).isVisible() && await page.getByLabel("Password", { exact: true }).isVisible() && await page.getByRole("button", { name: "Sign in", exact: true }).isVisible(), "the form has no Email, Password and Sign in");
    must(text.includes("Terms") && text.includes("Privacy Notice"), "the form has no Terms or Privacy Notice");
    must(!/\S+@\S+\.\S+/.test(text), "the form names an email");
    return { form: "Staff sign in, Email, Password, Sign in, Terms, Privacy Notice; no email named" };
  }),
  step("each", "SI-02", "A wrong password, then an email that is not allowed: the same answer", async (kit, app) => {
    const { page } = app;
    const answers = [];
    const password = page.getByLabel("Password", { exact: true });
    // SI-01 leaves the form open, and so does Try again. The app gives one address ten forms a minute, for both sign-ins.
    if (!(await password.count())) await page.goto(app.window.baseUrl + "/login", { waitUntil: "domcontentloaded" });
    for (const email of [app.window.seat.email, "not-allowed@example.com"]) {
      await page.getByLabel("Email", { exact: true }).fill(email);
      await password.fill("TEST-not-the-password");
      await page.getByRole("button", { name: "Sign in", exact: true }).click();
      await page.getByText("Could not sign in").waitFor();
      answers.push((await app.text("body")).replace(/reference \S+/, "reference"));
      const back = page.getByText("Try again", { exact: true });
      must(await back.count() === 1, "there is no way back to the form");
      await back.click();
      await password.waitFor();
    }
    must(answers[0] === answers[1], "the two answers differ");
    must(answers[0].includes("The email or password is not right. Check both, then press Try again. If this keeps happening, contact support with reference"), "the answer has other words");
    return { said_twice: "Could not sign in", back: "Try again" };
  }),
];

export const SIGNED_IN_STEPS = [
  step("each", "SI-03", "Signed in: the Dashboard, who is signed in, and Logout", async (kit, app) => {
    const { email, role } = app.window.seat;
    // As the sign-in left the page: nothing is pressed before.
    await app.page.waitForFunction(() => document.querySelector("#quoteDashboardPanel.is-active") && !appIsBusy());
    const shown = await app.text("#topbarAuthText");
    must(shown.toLowerCase() === `signed in as ${email} (${role === "admin" ? "admin" : "operator"})`.toLowerCase(), "the top bar does not name the sign-in and its role");
    must(await app.page.locator("#topbarLogoutLink").isVisible(), "there is no Logout");
    return { opens: "Dashboard", top_bar: role === "admin" ? "the email (Admin), Logout" : "the email (Operator), Logout" };
  }),
];

// The picked quote on the Dashboard is another person's: Modify quote opens it to look at only.
async function openViewOnly(app) {
  await app.action("modify-session").click();
  await app.page.waitForFunction(() => state.quoteViewOnly && !state.quoteSessionRestoreBusy && !appIsBusy());
}

// The steps both sign-ins can do. The admin's analysed quote goes through them; the staff sign-in, which has no paid AI, does
// them on a quote whose Quote Basis is made up.
const onQuoteCompany = (seat) => [
  step(seat, "QC-02", "Save a company profile: a name is needed, and the same name asks first", async (kit, app) => {
    const { page } = app;
    kit.need("confirmed", "the run's quote in another currency, confirmed");
    const name = kit.named("company");
    await app.fill(COMPANY);
    await fillLogo(kit, app);
    await app.saveProfileAs("");
    must((await app.text("#profileNameError")) === "Enter a reusable profile name before saving.", "a profile with no name is not refused");
    await app.nameProfile(name);
    await app.profileSaved();
    await page.getByText(`Saved "${name}".`).filter({ visible: true }).first().waitFor();
    await app.fill({ "#companySignatoryEditor": "TEST other signatory" });
    await app.saveProfileAs(name);
    must((await app.text("#profileOverwriteTitle")) === `Overwrite "${name}"?`, "the same name does not ask to overwrite");
    // Who signs, in each profile of this name that the server has.
    const signs = async () => (await readJson(app, "/api/settings/profiles")).company_profiles.filter(({ label }) => label === name).map(({ defaults }) => defaults.signature.company_signatory).join();
    await page.locator("#cancelProfileOverwriteButton").click();
    await page.locator("#profileOverwriteModal").waitFor({ state: "hidden" });
    must((await signs()) === COMPANY["#companySignatoryEditor"], "Cancel did not leave the profile as it was");
    await page.locator("#confirmProfileNameButton").click();
    await page.locator("#confirmProfileOverwriteButton").click();
    await app.profileSaved();
    must((await app.profileOption(name).count()) === 1, "the profile is not listed once");
    must((await signs()) === "TEST other signatory", "Overwrite did not replace the profile");
    kit.have.profile = name;
    return { listed: 1, no_name: "refused", same_name: "asked, Cancel, then replaced" };
  }),
  step(seat, "QC-03", "Export the profile, refuse a wrong file, import it as a new one, delete that one", async (kit, app) => {
    const { page } = app;
    const name = kit.need("profile", "the run's company profile");
    await app.pickProfile(name);
    const coming = page.waitForEvent("download");
    await app.profileAction("#exportPresetButton");
    const download = await coming;
    must(/quote-company-profile\.json$/.test(download.suggestedFilename()), "the export has another name");
    const exported = { name: "profile.json", mimeType: "application/json", buffer: await fs.readFile(await download.path()) };
    await page.locator("#importPresetFile").setInputFiles({ name: "wrong.json", mimeType: "application/json", buffer: Buffer.from('{"a":1}') });
    await page.getByText("This is not a company profile file.").filter({ visible: true }).first().waitFor();
    await page.locator("#importPresetFile").setInputFiles(exported);
    await page.locator("#profileNameModal.is-open").waitFor();
    await app.nameProfile(`${name} import`);
    await app.profileSaved();
    await app.pickProfile(`${name} import`);
    await app.deleteProfile();
    must((await app.profileOption(`${name} import`).count()) === 0, "the deleted profile is still listed");
    must((await app.profileOption(name).count()) === 1, "another profile went with it");
    return { exported_bytes: exported.buffer.length, wrong_file: "refused" };
  }, { skips: "the same name on import, a profile template, the keyboard, the words of the question and after Delete, the quote's fields after Delete, what the imported profile holds" }),
];

const onQuantities = (seat) => [
  step(seat, "QB-06", "A quantity: Enter and clicking away keep it, Escape does not, and it is there after reopening", async (kit, app) => {
    const id = kit.need("quote", "the run's analysed quote");
    const line = await app.findLine("ticked");
    if (!line) throw new NotRun("the analysis gave no line with a quantity to change");
    const typed = [["7", "Enter", 7], ["8", "Escape", 7], ["9", null, 9]];
    for (const [value, key, kept] of typed) {
      must(Number(await app.quantity(line, value, key)) === kept && parseFloat(await app.quantityLabel(line)) === kept, `the quantity is wrong after ${key ?? "clicking away"}`);
    }
    await app.openQuote(id);
    must(Number((await app.lineNow(line)).quantity) === 9 && parseFloat(await app.quantityLabel(line)) === 9, "the quantity is not there after reopening");
    return { kept: [7, 9], given_up: 8 };
  }),
];

const onListPrices = (seat, lines = "RU-08") => [
  step(seat, lines, "Prices on Output are the price list's", async (kit, app) => {
    kit.need("output", "the run's quote at Output");
    kit.need("priceList", "the run's price list");
    const priced = (await app.rows()).map((row) => [row, PRICES.find(([, name]) => name === row.listed)]).filter(([row, price]) => price && row.shown !== null);
    if (!priced.length) throw new NotRun("no row of the quote is priced from the run's price list");
    const wrong = priced.filter(([row, [, , , cost, markup]]) => Math.abs(row.shown - cost * markup * (kit.have.rate ?? 1)) > 0.005);
    must(!wrong.length, "a price is not the price list's", wrong.map(([row]) => [row.listed, row.shown]));
    // The Reference price column, in the price list's currency. The app shows one only where a line has the list's own words.
    const cells = await app.page.locator('#pricingMatchesBody td[data-output-label^="Reference price"] .output-cell-text').allInnerTexts();
    const shown = (await app.rows()).map((row, at) => [PRICES.find(([, name]) => name === row.listed), cells[at]]).filter(([, cell]) => cell !== "Unavailable");
    must(shown.every(([price, cell]) => price && Math.abs(amount(cell) - price[3] * price[4]) < 0.005), "a reference price is not the price list's", shown.map(([price, cell]) => [price?.[1], cell]));
    // A row in the list's own words, section and unit always has one.
    const own = (await app.rows()).filter((row, at) => PRICES.some(([section, name, unit]) => [section, name, savedUnit(unit)].join() === [row.section, row.description, row.unit].join()) && cells[at] === "Unavailable");
    must(!own.length && (shown.length || !kit.have.rate), "a row of the price list shows no reference price", own.length);
    return { rows_from_the_list: priced.length, reference_prices: shown.length, rate: kit.have.rate ?? 1 };
  }),
];

const onOutput = (seat) => [
  step(seat, "OUT-02", "Every sort keeps every row", async (kit, app) => {
    kit.need("output", "the run's quote at Output");
    const sort = app.page.locator("#outputSortMode");
    const rows = async () => JSON.stringify(await app.rows());
    const heads = await app.page.locator("table:has(#pricingMatchesBody) th").allTextContents();
    // The price columns also name their currency ("FX USD per SGD").
    must(heads.map((head) => head.replace(/ [A-Z]{3}( per [A-Z]{3})?$/, "")).join() === "Section,Description,Quantity,Unit,Reference price,FX,Quoted unit price,Amount,Actions", "the table has other columns", heads);
    const was = await sort.inputValue();
    const start = await rows();
    // The rows as the table shows them: a sort orders the screen only.
    const ids = () => app.page.locator("#pricingMatchesBody tr[data-output-row]").evaluateAll((all) => all.map((row) => state.outputRows[Number(row.dataset.outputRow)].source_basis_line_id).join());
    const [first, seen] = [was === "pricing_reference" ? await ids() : null, []];
    const modes = await sort.locator("option").evaluateAll((items) => items.map((item) => item.value));
    must((await sort.locator("option").allTextContents()).join() === "Pricing Reference,Category A-Z,Name A-Z,Category + Name", "the sorts have other names");
    // What each sort puts in order, read from the table: 0 is the section, 1 the description.
    const order = { category: [0], name: [1], category_name: [0, 1] };
    for (const mode of [...modes, was]) {
      await sort.selectOption(mode);
      await app.idle();
      must((await rows()) === start, "a sort changed more than the order on the screen", mode);
      seen.push(await ids());
      const shown = (await app.output()).rows.map((row) => row.map((words) => words.toLowerCase()));
      const inOrder = (a, b) => { for (const at of order[mode] ?? []) if (a[at] !== b[at]) return a[at].localeCompare(b[at]) < 0; return true; };
      must(shown.every((row, at) => !at || inOrder(shown[at - 1], row)), "a sort does not put the rows in its order", mode);
    }
    must(first === null || seen.at(-1) === first, "Pricing Reference does not bring its order back");
    must(new Set(seen).size > 1, "no sort moves a row");
    return { columns: heads.length, sorts: modes.length, orders: new Set(seen).size, rows: JSON.parse(start).length };
  }),
  step(seat, "OUT-03 OUT-04", "Price a row: Escape, then Included, then Enter", async (kit, app) => {
    kit.need("output", "the run's quote at Output");
    const typed = await app.priceEveryRow();
    const at = (await app.rows()).findIndex((row) => row.mode !== "Included");
    if (at < 0) throw new NotRun("every row is Included");
    const now = async () => (await app.rows())[at];
    const before = await now();
    await app.price(at, "999", "Escape");
    must((await now()).shown === before.shown, "Escape kept the price");
    await app.openPrice(at);
    await app.page.locator('[data-output-included-action="true"]').first().click();
    await app.idle();
    must((await now()).mode === "Included", "Included did not take");
    must((await app.output()).rows[at][3].startsWith("Included"), "the row does not read Included");
    const subtotals = [await mustAddUp(app)];
    await app.price(at, "12.5");
    const after = await now();
    must(after.shown === 12.5 && after.mode !== "Included", "Enter did not keep the price", after.shown);
    const row = app.page.locator(`#pricingMatchesBody tr[data-output-row="${at}"] td[data-output-label^="Amount"]`);
    must(Math.abs(amount(await row.innerText()) - Math.round(after.quantity * 1250) / 100) < 0.011, "the amount is not quantity times price");
    must((await app.text(`#pricingMatchesBody tr[data-output-row="${at}"] .output-fx-cell`)).startsWith("Not used"), "a typed price is changed by the exchange rate");
    // The same row's other cells, then an Included one's: a new quantity, section and words keep the typed price, a new unit
    // asks for it again, but never on the Included row.
    const cells = { quantity: "3", section: "TEST section", description: `${after.description}, as typed`, unit: after.unit === "lot" ? "days" : "lot" };
    const change = async (id, field) => {
      await app.typeCell(id, field, cells[field], { saved: false });
      const changed = await app.row(id);
      must(String(changed[field]) === cells[field], `the new ${field} is not kept`);
      return changed;
    };
    must((await change(after.id, "quantity")).shown === 12.5, "a new quantity lost the price");
    must(amount((await app.output()).rows[(await app.rows()).findIndex((other) => other.id === after.id)][4]) === 37.5, "the amount does not follow the quantity");
    for (const field of ["section", "description"]) must((await change(after.id, field)).shown === 12.5, `a new ${field} lost the typed price`);
    must((await change(after.id, "unit")).shown === null, "the price is still there after a new unit");
    await app.price((await app.rows()).findIndex((other) => other.id === after.id), "12.5");
    const included = "standard-waste-disposal";
    if ((await app.row(included))?.mode !== "Included") throw new NotRun("the quote has no Included service row");
    for (const field of ["quantity", "section", "description", "unit"]) must((await change(included, field)).mode === "Included", `a new ${field} ended Included`);
    await app.idle();
    const line = (await app.output()).rows[(await app.rows()).findIndex((other) => other.id === included)];
    must(line[3].startsWith("Included") && !/\?\?\?/.test(line.join(" ")), "the row does not read Included");
    subtotals.push(await mustAddUp(app));
    return { prices_typed: typed, price: after.shown, quantity: 3, cells_changed: 8, subtotal_included_then_typed: subtotals };
  }),
  step(seat, "OUT-06", "Delete an Output row: Cancel, then Delete", async (kit, app) => {
    kit.need("output", "the run's quote at Output");
    const { page } = app;
    const ids = async () => (await app.rows()).map((row) => row.id).join();
    const before = await app.rows();
    const start = before.length;
    // One with an amount, so that the subtotal must change.
    const at = before.findLastIndex((row) => row.mode !== "Included" && row.shown > 0);
    if (start < 2 || at < 0) throw new NotRun("there is no second row, or none with a price");
    const [{ shown, quantity }, was] = [before[at], await mustAddUp(app)];
    for (const [answer, kept] of [["#cancelOutputDeleteButton", before], ["#confirmOutputDeleteButton", before.toSpliced(at, 1)]]) {
      await page.locator(`tr[data-output-row="${at}"] [data-output-delete-row]`).click();
      must((await app.text("#outputDeleteTitle")) === "Delete output row?", "Del does not ask first");
      await page.locator(answer).click();
      await app.idle();
      must((await ids()) === kept.map((row) => row.id).join(), "the wrong rows are left", kept.length);
    }
    const subtotal = await mustAddUp(app);
    must(Math.abs(was - subtotal - shown * quantity) < 0.011, "the subtotal does not follow the deleted row", { was, subtotal });
    return { rows: [start, start - 1], subtotal: [was, subtotal] };
  }),
];

const onTotals = (seat, which) => step(seat, "OUT-01 OUT-09", `The header and the totals of a quote ${which === "typed" ? "in another currency than its price list's" : "in its price list's currency"}, on the screen and as saved`, async (kit, app) => {
  const id = kit.need(which, "the run's quote at Output");
  if ((await app.quoteId()) !== id) await app.openQuote(id);
  await app.priceEveryRow();
  const seen = await mustHaveItsTotals(kit, app, id);
  return seen;
}, { skips: { "OUT-01": "the pill's other words (Draft, Confirm Quote Basis, Needs pricing)" } });

// which: "output", the sign-in's quote at Output, or "typed", the one in another currency with words that look like formulas.
const onFiles = (seat, which, texts = []) => [
  step(seat, texts.length ? "XP-01 XP-03 RU-02 RU-03 RU-04" : "XP-01 XP-03", "Download the Excel: every row, the template's label as text, totals that are formulas", async (kit, app) => {
    const { page } = app;
    const id = kit.need(which, "the run's quote at Output");
    if ((await app.quoteId()) !== id) await app.openQuote(id);
    const typed = await app.priceEveryRow();
    const started = Date.now();
    const [bytes, boxes] = await app.boxesDuring(() => app.excel());
    const seconds = Math.round((Date.now() - started) / 1000);
    must(boxes.includes("Regenerating Excel|Building the workbook from the current reviewed rows."), "the box of the Excel has other words", boxes);
    await page.locator("#excelGeneratingModal").waitFor({ state: "hidden" });
    await app.idle();
    const layout = new LayoutChecks({ runsTemplate: Boolean(kit.have.tagged) });
    const { cells, words, formulas, rows, subtotal, total, later } = await readExcel(app, bytes, layout);
    must(kit.have.typed !== id || !shows(words, LIGHT), "the line with an X is in the Excel");
    // Its formulas are sums of cells and a rate times a cell: no typed words among them.
    must(formulas.every(({ formula }) => /^=?(SUM\([A-Z\d:,]+\)|ROUND\([A-Z]+\d+\*[\d.]+,2\))$/.test(squash(formula))), "typed words became a formula", formulas.length);
    if (kit.have.tagged && kit.have.label) {
      must(cells.includes(kit.have.label), "the Excel does not use the price list's template");
      kit.have.labelled = { id, rows, subtotal, total };
    }
    mustBeForCustomers(words, "Excel", texts, layout);
    must(!OTHER_UNITS.test(await app.text("#outputSidePanel")), "Output does not say sqm for square metres");
    must((await app.server(id)).exports?.xlsx?.stale === false, "the Excel is not stored with the quote");
    kit.have.excel ??= id;
    await layout.end(app, "the Excel has every row, its amount and the totals as formulas, and is stored with the quote");
    return { rows: rows.length, prices_typed: typed, priced_later: later, bytes: bytes.length, seconds, formulas: formulas.length, ...(texts.length ? { formula_words_as_text: texts.length } : {}) };
  }, { skips: { ...(texts.length ? { "RU-02": "the app's pages other than Output", "RU-04": "a line's text through Re" } : {}), "XP-03": `how the sheet looks (logo, bold, centred, how amounts are written), the order of its parts${which === "typed" ? "" : ", an X'd row"}` } }),
  step(seat, texts.length ? "XP-02 XP-06 RU-02 RU-03 RU-04" : "XP-02 XP-06", "View the PDF in a new tab: every row, the expected fonts", async (kit, app) => {
    kit.need("excel", "the run's quote with its Excel");
    const { page } = app;
    const started = Date.now();
    const [, boxes] = await app.boxesDuring(async () => {
      await page.locator("#sideViewPdfButton").click();
      // The box "Generating PDF" is open from the press until the app has its PDF or gives up, as it does over the request limit.
      await page.waitForFunction(() => { const box = document.querySelector("#excelGeneratingModal"); return box.classList.contains("is-ready") || (box.hidden && !appIsBusy()); }, null, { timeout: SAVE_MS });
    });
    must(await page.locator("#excelGeneratingModal.is-ready").isVisible(), "the app made no PDF");
    must(boxes.includes("Generating PDF|Building the workbook first, then preparing its PDF export."), "the box before the PDF has other words", boxes);
    must((await app.readyBox()) === "PDF ready|Your PDF is ready. Click Open PDF to view it in a new tab.|Close,Open PDF", "the box of the PDF has other words");
    const opened = app.window.context.waitForEvent("page");
    await page.locator("#excelGeneratingActionButton").click();
    const tab = await opened;
    await tab.waitForFunction(() => document.contentType === "application/pdf");
    const bytes = await (await page.request.get(tab.url())).body();
    await tab.close();
    await app.closeReady();
    const file = path.join(app.run.runRoot, "quote.pdf");
    await fs.writeFile(file, bytes);
    const { pages } = await validatePdf(file);
    const layout = new LayoutChecks({ runsTemplate: Boolean(kit.have.tagged) });
    const odd = unexpectedPdfFonts(await pdfFontNames(file));
    layout.must(!odd.length, "the fonts", "the PDF uses other fonts", odd);
    const seconds = Math.round((Date.now() - started) / 1000);
    const words = (await app.readFile("pdf", bytes)).lines.join("\n");
    // Without the words that look like formulas: one of them holds the template's label too.
    const printed = texts.reduce((left, text) => left.replaceAll(squash(text), "|"), squash(words));
    const shown = await onScreen(app);
    mustBeInThePdf(words, shown, layout);
    if (kit.have.tagged && kit.have.label) must(printed.includes(kit.have.label), "the PDF does not use the price list's template");
    mustBeForCustomers(words, "PDF", texts, layout);
    await layout.end(app, "the PDF opens in a new tab and has each row's amount and the totals");
    return { pages, bytes: bytes.length, seconds, rows: shown.rows.length };
  }, { skips: { ...(texts.length ? { "RU-04": "a line's text through Re" } : {}), "XP-06": "a row's words after the first 18 letters, its quantity, that its amount stands beside it, a blank page, the signature's place" } }),
];

const onFinishedQuote = (seat) => [
  step(seat, "RO-02", "Reopen the quote: at Output, with the same rows", async (kit, app) => {
    const id = kit.need("output", "the run's quote at Output");
    const before = await onScreen(app);
    await app.openQuote(id);
    must((await app.page.evaluate(() => state.activeSidePanel)) === "output", "the quote does not open at Output");
    const after = await onScreen(app);
    mustBeSameRows(before.rows, after.rows, "the rows changed");
    must(after.subtotal === before.subtotal && after.total === before.total, "the totals changed");
    must(await app.page.locator("#sideDownloadButton").evaluate((button) => !button.disabled && button.getAttribute("aria-disabled") !== "true"), "Download Excel is off");
    return { opens_at: "Output", rows: before.rows.length, total: after.total };
  }, { skips: "a quote left at Customer" }),
  step(seat, "RO-03", "The same quote in another browser", async (kit, app) => {
    const id = kit.need("output", "the run's quote at Output");
    await app.openQuote(id);
    const [before, step] = [await onScreen(app), await app.step()];
    const other = await kit.signIn(seat);
    try {
      await other.openQuote(id);
      const there = await onScreen(other);
      mustBeSameRows(before.rows, there.rows, "another browser shows other rows");
      must(there.subtotal === before.subtotal && there.total === before.total, "another browser shows other totals");
      must((await other.step()) === step, "another browser opens the quote at another step", await other.step());
    } finally {
      await other.window.close();
    }
    return { opens_at: step, rows: before.rows.length, total: before.total };
  }),
  step(seat, "DB-11", "Duplicate the quote: the same Output, and an Excel of its own", async (kit, app) => {
    const id = kit.need("excel", "the run's quote with its Excel");
    // Tried again after the request limit, the page still shows the copy that was refused.
    await app.openQuote(id);
    const rows = await app.rows();
    await app.home();
    // Both copies first: the steps that delete them need them also when a check here fails.
    kit.have.copies = [await app.duplicate(id)];
    kit.have.copies.push(await app.duplicate(id));
    const [copy, opened] = kit.have.copies;
    must((await app.step()) === "output" && (await app.quoteId()) === opened, "the copy did not open by itself at Output");
    mustBeSameRows(rows, await app.rows(), "the copy has other rows");
    await app.openQuote(copy);
    mustBeSameRows(rows, await app.rows(), "the copy has other rows");
    must(!(await app.server(copy)).exports?.xlsx?.exists, "the copy has an Excel nobody made");
    const bytes = await app.excel();
    await app.closeReady();
    must((await app.server(id)).exports.xlsx.exists, "the first quote lost its Excel");
    // The quote in another currency has terms that look like a formula in place of these.
    if (kit.have.typed === id) return { copies: kit.have.copies.length, rows: rows.length };
    const { cells } = await app.workbook(bytes);
    const terms = TERMS.filter((term) => cells.includes(term)).length;
    const layout = new LayoutChecks({ runsTemplate: Boolean(kit.have.tagged) });
    layout.must(terms === TERMS.length, "each payment term in a cell of its own", "a payment term has no cell of its own in the copy's Excel", terms);
    await layout.end(app, "both copies have the quote's rows, and one has an Excel of its own");
    return { copies: kit.have.copies.length, rows: rows.length, payment_terms: terms };
  }, { skips: "a copy of a quote left at Quote Basis or re-analysed, a line X'd and ticked back before the copy, the notes that a copy shows, a line left to price later in a copy, a copy's PDF" }),
  step(seat, "DB-09 XP-08 RU-05", "The Dashboard's file links: current, stale and none", async (kit, app) => {
    const id = kit.need("excel", "the run's quote with its Excel");
    const [stale, none] = kit.need("copies", "two copies of the run's quote");
    await app.openQuote(stale);
    const { xlsx, pdf } = (await app.server(stale)).exports;
    must(xlsx?.exists && !pdf?.exists, "a quote has no Excel, or a PDF that nobody asked for");
    await app.typeCell((await app.rows())[0].id, "unit_price_override", "13.75");
    await app.home();
    const says = async (quote) => {
      await app.card(quote).click();
      return app.page.locator("#dashboardSelectedSessionPanel :is(.dashboard-export-link, .dashboard-export-missing)").evaluateAll((links) => links.map((link) => link.title));
    };
    const seen = { stale: await says(stale), none: await says(none), current: await says(id) };
    must(seen.current[0] === asIssued("XLSX") && /^XLSX (stale - )?needs regeneration$/.test(seen.stale[0]) && /unavailable|Missing|needs regeneration/.test(seen.none[0]), "a file link does not say what the file is", seen);
    must([seen.stale, seen.none].every(([, link]) => link === "PDF unavailable") && seen.current[1] === asIssued("PDF"), "the PDF's link does not say whether there is one", seen);
    const coming = app.page.waitForEvent("download");
    await app.page.locator("#dashboardSelectedSessionPanel a.dashboard-export-link").first().click();
    const { size } = await fs.stat(await (await coming).path());
    must(size === (await app.server(id)).exports.xlsx.size_bytes, "the link gives another file");
    return { ...seen, pdf_after_excel_alone: "none", bytes: size };
  }, { skips: { "DB-09": "a stale file that is still kept, the link of a stale PDF" } }),
];

const ofStep = (boxes, panel) => Object.fromEntries(Object.entries(boxes).filter(([box]) => (box in CUSTOMER) === (panel === "customer")));

// A quote in another currency than its price list's, with its company loaded from a profile, and a Quote Basis made up with no
// AI: what an analysis may not give, and what each sign-in must see.
// meanwhile: what else is done while the quote waits at Quote Basis. profiles: at Quote Company, before the run's profile.
const onMadeUpBasis = (seat, { meanwhile = [], profiles = [] } = {}) => [
  step(seat, "QB-09", "With no AI: Confirm refuses an unanswered question, an undecided line and a blank quantity", async (kit, app) => {
    const { page } = app;
    const list = kit.need("priceList", "the run's price list");
    if (seat === "admin") await startQuote(kit, app, list);
    else await app.openQuote(kit.need("draft", "the run's staff quote"));
    await app.panel("images");
    await page.locator("#quoteCurrency").selectOption(CURRENCY);
    await page.locator("#quoteExchangeRate").fill(String(RATE));
    await page.locator("#quoteExchangeRate").press("Tab");
    const refused = (reason) => app.confirmRefused(reason && `This step is blocked. ${reason} Code: NEEDS_INPUT.`);
    await app.giveBasis(MADE_UP, [{ id: "test-question", question: "TEST: which two sides are open?", answer: "", status: "open" }]);
    const said = [await refused("Answer all clarification questions before confirming quotation basis.")];
    const id = await app.giveBasis(MADE_UP);
    said.push(await refused());
    await app.tickAll();
    said.push(await refused("Enter a quantity for every line before confirming quotation basis."));
    Object.assign(kit.have, { typed: id, rate: RATE });
    kit.have.quote ??= id;
    return { said };
  }, { skips: `${seat === "staff" ? "after a Re-Analyse, " : ""}the jump to the first line on each press, the reason after its X, the popup's close once nothing is left, a page opened before an update` }),
  step(seat, "QB-06 RO-02", "A line that says Note is given 2 nos and is a quote line; the quote opens again at Quote Basis with it", async (kit, app) => {
    const id = kit.need("typed", "the run's quote in another currency");
    const label = async () => app.quantityLabel(await app.lineOf("test-sized-note"));
    const was = await label();
    must(was === "Note", "the line does not say Note", was);
    await app.quantity(await app.lineOf("test-sized-note"), "2 nos", "Enter");
    must(/^2 nos/.test(await label()), "the note does not show its size", await label());
    await app.openQuote(id);
    must((await app.page.evaluate(() => state.activeSidePanel)) === "basis", "the quote does not open at Quote Basis");
    must(/^2 nos/.test(await label()), "the size is not there after reopening");
    return { was, now: await label(), opens_at: "Quote Basis" };
  }),
  ...meanwhile,
  step(seat, "QB-10", "Confirm: a row for each line, also the note with a size; none for a Note or an X'd line", async (kit, app) => {
    const id = kit.need("typed", "the run's quote in another currency");
    await app.panel("basis");
    await app.decide(await app.lineOf("test-blank"), false);
    await app.idle();
    // Not decideAll: it would type a size on the line that has none, which Confirm must make 1 nos.
    await app.tickAll();
    const wanted = [["test-sized-note", 2], ["test-no-size", 1], [SERVICE, 1], ["standard-waste-disposal", 1]];
    for (const { id: line, quantity } of MADE_UP) if (quantity) wanted.push([line, Number((await app.lineNow(await app.lineOf(line))).quantity)]);
    const [rows, boxes] = await app.boxesDuring(() => app.confirmBasis({ toOutput: false }));
    must(boxes.some((box) => box.startsWith("Preparing Output|")), "the box Preparing Output did not show", boxes);
    must(rows.length === wanted.length && wanted.every(([line, quantity]) => rows.some((row) => row.id === line && row.quantity === quantity && row.unit)), "Output does not have the lines that were confirmed", rows.map((row) => [row.id, row.quantity]));
    must(["test-sized-note", "test-no-size"].every((line) => rows.find((row) => row.id === line).unit === "nos"), "a size without a unit of the list is not in nos");
    kit.have.confirmed = id;
    return { rows: rows.length, no_size: "1 nos", opens: "Customer" };
  }),
  step(seat, "CU-07", "The Customer step of that quote, with words that look like formulas", async (kit, app) => {
    const seen = await fillCustomer(kit, app, kit.need("confirmed", "the run's quote in another currency, confirmed"), `T-${kit.tag}-${seat}`, ofStep(FORMULAS, "customer"));
    return seen;
  }),
  ...profiles,
  ...onQuoteCompany(seat),
  step(seat, "QC-02", "Load that profile, type terms and notes that look like formulas, and go on to Output", async (kit, app) => {
    const { page } = app;
    const id = kit.need("confirmed", "the run's quote in another currency, confirmed");
    await app.pickProfile(kit.need("profile", "the run's company profile"));
    await page.locator("#loadPresetButton").click();
    await page.waitForTimeout(400);
    if (await page.locator("#confirmProfileLoadButton").isVisible()) await page.locator("#confirmProfileLoadButton").click();
    await app.idle();
    await app.fill(ofStep(FORMULAS, "quote_company"));
    await app.next("output");
    const rows = await app.rows();
    await mustBeInTheTable(app, rows);
    kit.have.output ??= id;
    return { rows: rows.length };
  }),
  ...onListPrices(seat),
  step(seat, "OUT-05 OUT-07 RU-07", "abc and -5 are refused as a price, Use reference price brings the list's back, and a row with no price holds the Excel and the PDF", async (kit, app) => {
    kit.need("typed", "the run's quote in another currency");
    const { page } = app;
    const shown = async (id) => (await app.row(id)).shown;
    const [listed, box] = [await shown("test-carpet"), page.locator("[data-output-editor-field]").first()];
    await app.typeCell("test-carpet", "unit_price_override", "9.5");
    for (const wrong of ["abc", "-5"]) {
      await app.openCell("test-carpet", "unit_price_override");
      await box.fill(wrong);
      await box.press("Enter");
      const said = await box.evaluate((input) => input.validationMessage);
      must(said === "Enter a nonnegative price with exact cent precision, or cancel with Escape.", "a price that is none was not refused", { wrong, said });
      await box.press("Escape");
      await app.idle();
      must((await shown("test-carpet")) === 9.5, "a refused price changed the old one");
    }
    const useList = page.locator("[data-output-reference-action]").first();
    await app.openCell("test-carpet", "unit_price_override");
    await useList.click();
    await app.idle();
    must((await shown("test-carpet")) === listed && listed === 20 * RATE, "Use reference price does not bring the price list's price back", { listed, now: await shown("test-carpet") });
    await app.openCell("test-tables", "unit_price_override");
    const off = await useList.evaluate((button) => button.disabled && button.title);
    must(off === "Catalogue price unavailable", "Use reference price is on for a line the list does not have", off);
    await box.press("Escape");
    await app.typeCell("test-wall", "description", `${WALL}, new words`);
    for (const button of ["#sideDownloadButton", "#sideViewPdfButton"]) {
      const { on, says } = await page.locator(button).evaluate((item) => ({ on: !item.disabled && item.getAttribute("aria-disabled") !== "true", says: item.title }));
      must(!on && says === "Price every row first.", "a row with no price does not hold the files", { button, on, says });
    }
    // Each row with no price by its number, and no other.
    const unpriced = (await app.rows()).flatMap((row, at) => (row.shown === null ? [`Row ${at + 1}: Unit price is required.`] : []));
    must((await app.text("#pricingReviewMessages")) === unpriced.join(" "), "the review messages do not name the rows with no price", unpriced.length);
    await app.typeCell("test-wall", "unit_price_override", "41.5");
    await onScreen(app);
    return { list_price: listed, refused: ["abc", "-5"], files: "Price every row first." };
  }),
  step(seat, "DB-11", "Typed prices in USD on an SGD list, one of them on a standard service row, stay in a copy and through another Confirm", async (kit, app) => {
    const id = kit.need("typed", "the run's quote in another currency");
    await app.openQuote(id);
    const typed = { "test-carpet": 11.25, "test-tables": 80, [SERVICE]: 250 };
    for (const [line, price] of Object.entries(typed)) await app.typeCell(line, "unit_price_override", String(price), { saved: false });
    await app.idle();
    const rows = await app.rows();
    const right = (all) => Object.entries(typed).every(([line, price]) => all.find((row) => row.id === line)?.shown === price);
    must(right(rows), "a typed price is not on Output");
    await app.home();
    const copy = await app.duplicate(id);
    for (const [quote, name] of [[copy, "the copy"], [id, "the quote"]]) {
      await app.openQuote(quote);
      mustBeSameRows(rows, await app.rows(), `${name} has other rows`);
      await app.panel("basis");
      mustBeSameRows(rows, await app.confirmBasis(), `another Confirm changed ${name}`);
    }
    return { currency: CURRENCY, rate: RATE, rows: rows.length, typed_prices_kept: Object.values(typed) };
  }),
];

export const CORE_STEPS = [
  step("staff", "PR-02", "Settings is off for staff, in the page and on the server", async (kit, app) => {
    const button = app.page.locator("#settingsButton");
    await app.home();
    must(await button.evaluate((item) => item.disabled || item.getAttribute("aria-disabled") === "true"), "Settings is on for staff");
    must((await button.getAttribute("title")) === "Only admins can open Settings.", "Settings does not say why it is off");
    for (const part of ["pricing-references", "quote-templates"]) {
      must((await app.page.request.get(`${app.window.baseUrl}/api/settings/${part}`)).status() === 403, "the server lets staff read the settings", part);
    }
    return { button: "off, Only admins can open Settings.", server: 403 };
  }, { skips: "what Settings itself says when it is reached" }),
  step("admin", "PR-03 PR-04", "Import a price list, check its rows, save it", async (kit, app) => {
    const { page } = app;
    const name = kit.named("price list");
    await app.home();
    await app.settings("import");
    await page.locator("#pricingReferenceFile").setInputFiles({ name: "test-prices.csv", mimeType: "text/csv", buffer: Buffer.from(CSV) });
    await page.getByRole("button", { name: `Review ${PRICES.length} Rows` }).first().click({ timeout: SAVE_MS });
    const shown = await page.locator("#pricingReferenceTableBody tr").evaluateAll((rows) => rows.map((row) => ["section", "description", "unit_hint", "internal_cost", "markup_multiplier", "remarks"].map((field) => {
      const { value } = row.querySelector(`[data-preview-field="${field}"]`);
      return /^[\d.]+$/.test(value) ? Number(value) : value;
    }).join("|")));
    const wrong = PRICES.flatMap(([section, name, unit, ...rest], at) => (shown[at] === [section, name, savedUnit(unit), ...rest].join("|") ? [] : [shown[at]]));
    must(shown.length === PRICES.length && !wrong.length, "the import does not show the file's rows", { rows: shown.length, wrong });
    await page.locator("#pricingReferenceTableCloseButton").click();
    const save = page.locator("#pricingReferenceSaveButton");
    await page.locator("#pricingReferenceName").fill("");
    must(await save.isDisabled(), "Save Reference is on without a name");
    await page.locator("#pricingReferenceName").fill(name);
    await page.locator("#pricingReferenceTaxRate").fill("9");
    await page.locator("#pricingReferenceCurrency").selectOption("SGD");
    await save.click();
    await page.waitForFunction(() => /Saved successfully/i.test(document.querySelector("#pricingReferenceModal").innerText) && !state.pricingReferenceSaveBusy, null, { timeout: SAVE_MS });
    kit.have.priceList = name;
    const saved = (await priceLists(app)).filter(({ label }) => label === name).map(({ item_count: rows, currency, tax }) => [rows, currency, taxWords(tax)].join());
    must(saved.join("; ") === `${PRICES.length},SGD,GST 9%`, "the price list is not saved as it was filled in", saved);
    await app.closeSettings();
    return { rows: PRICES.length, saved: saved[0] };
  }, { usd: AI_DRAFT_RESERVE_USD + AI_PRICING_ENRICHMENT_USD, skips: { "PR-03": "an .xlsx and a .md file, a file with rows to fix", "PR-04": "a custom currency, the same name again, why Save Reference is off" } }),
  step("admin", "QT-02", "Copy the Standard template; a name is needed", async (kit, app) => {
    const { page } = app;
    const name = kit.named("template");
    // Nobody can save one more on a full list, so Make a copy is off there.
    const { saved_count: saved, limit } = await answerOf(await page.request.get(`${app.window.baseUrl}/api/settings/quote-templates`));
    must([saved, limit].every(Number.isInteger), "the app does not say how many templates are saved and how many can be");
    if (saved >= limit) throw new NotRun(`the workspace's list of quote templates is full (${saved} saved, ${limit} allowed), so Make a copy is off`);
    await app.home();
    await app.settings("templates");
    await app.templateRow("Standard").getByRole("button", { name: "Make a copy", exact: true }).click();
    await page.locator("#qtEditorView").waitFor({ state: "visible" });
    await page.locator("#qtNameInput").fill("");
    await page.locator("#qtSaveButton").click();
    must((await app.text("#qtNameError")) === "Give the template a name.", "a template with no name is not refused");
    await page.locator("#qtNameInput").fill(name);
    await page.locator("#qtSaveButton").click();
    await app.templateRow(name).waitFor();
    kit.have.template = name;
    await app.closeSettings();
    return { template: "listed", no_name: "refused" };
  }, { skips: "61 characters, another template's name, the words after Save" }),
  step("admin", "QT-07", "Change a label of the template to =1+1", async (kit, app) => {
    const { page } = app;
    const name = kit.need("template", "the run's template");
    await app.home();
    await app.settings("templates");
    await page.getByRole("button", { name: `Edit ${name}`, exact: true }).click();
    await page.locator("#qtEditorView").waitFor({ state: "visible" });
    await page.locator('#qtPaperWrap [data-block-type="item_table"]').first().click();
    const heading = page.getByLabel("Heading for the quantity column");
    await heading.fill("=1+1");
    await heading.press("Tab");
    must((await app.text("#qtPaperWrap")).includes("=1+1"), "the label does not show as text");
    await page.locator("#qtSaveButton").click();
    await app.templateRow(name).waitFor();
    kit.have.label = "=1+1";
    await app.closeSettings();
    return { label: "=1+1 as text" };
  }),
  step("admin", "PR-11", "Tag the price list with the template", async (kit, app) => {
    const { page } = app;
    const [list, template] = [kit.need("priceList", "the run's price list"), kit.need("template", "the run's template")];
    await app.home();
    await app.settings("manage");
    await app.pickPriceList(list);
    await page.locator("#pricingReferenceTemplateSelect:enabled").selectOption({ label: template });
    await page.waitForFunction((says) => document.querySelector("#pricingReferenceModal").innerText.includes(says), `Quotes priced with "${list}" now use ${template}.`);
    kit.have.tagged = true;
    await app.closeSettings();
    return { says: "now use the run's template" };
  }, { skips: "the keyboard, a built-in price list, the names in the list, the box once the template is deleted" }),
  step("admin", "UP-02 CU-01", "A new quote: each kind of file and a price list", startWithEveryFile),
  step("staff", "UP-02 CU-01", "Staff: a new quote with each kind of file and a price list", startWithEveryFile),
  step("admin", "AN-02", "Start Analysis asks first, and Cancel starts nothing", async (kit, app) => {
    const { page } = app;
    kit.need("draft", "the run's new quote");
    const before = kit.sent("POST /api/jobs");
    await page.locator("#sideNextButton").click();
    await page.locator("#analysisConfirmModal.is-open").waitFor();
    const asked = await app.text("#analysisConfirmModal");
    must(["cannot be stopped", "Run High Quality (3 credits)", "Cancel", "Run Analysis (1 credit)"].every((words) => asked.includes(words)), "the question before an analysis does not say what it should");
    await page.locator("#analysisConfirmCancelButton").click();
    await page.locator("#analysisConfirmModal").waitFor({ state: "hidden" });
    await page.waitForTimeout(600);
    must(kit.sent("POST /api/jobs") === before, "Cancel still started the analysis");
    kit.have.ready = true;
    return { analyses_started: 0 };
  }),
  step("admin", "AN-03 AN-06", "Analyse the drawn booth", async (kit, app) => {
    kit.need("ready", "a quote that is ready to analyse");
    await app.page.locator("#sideNextButton").click();
    await app.page.locator("#analysisConfirmModal.is-open").waitFor();
    const seen = await app.analyse(kit.have.design);
    kit.have.quote = kit.have.draft;
    must(!kit.have.design || seen.said_reading, "the analysis never said that it was reading the 3D file");
    must(seen.questions === 0, "the analysis stopped to ask", seen.questions);
    return seen;
  }, { usd: AI_DRAFT_RESERVE_USD, skips: { "AN-03": "Known details with a stated size, a part seen in several renders, that no AI spend shows", "AN-06": "where the AI's doubts stand" } }),
  step("admin", "QB-09", "Confirm with an undecided line is refused", async (kit, app) => {
    kit.need("quote", "the run's analysed quote");
    if (!(await app.findLine("undecided"))) throw new NotRun("the analysis left no line to decide");
    return { said: await app.confirmRefused() };
  }),
  step("admin", "QB-02", "Tick a line, X another, tick that one", async (kit, app) => {
    kit.need("quote", "the run's analysed quote");
    // What a ticked line may say, by its tag. A label that no line has is not repeated: it could be the quote's words.
    const labels = { Include: ["Include", "Included", "Manual price"], Custom: ["AI Proposal", "Included", "Manual price"] };
    const mustBeTicked = async (line, message) => {
      const now = decisionOf(await app.lineNow(line));
      must(now.tag in labels && !now.undecided, message, now);
      const label = await app.linePill(line);
      const known = ["Confirm", "AI Confirm", "Exclude", ...Object.values(labels).flat()].includes(label);
      must(labels[now.tag].includes(label), "the page does not show the tick", { tag: now.tag, label: known ? label : label ? "other words" : "none" });
    };
    const first = (await app.findLine("undecided")) ?? (await app.findLine("ticked"));
    const ms = [await app.decide(first, true)];
    await mustBeTicked(first, "the tick did not take");
    const other = (await app.findLine("undecided")) ?? first;
    ms.push(await app.decide(other, false));
    must((await app.lineNow(other)).tag === "Exclude" && (await app.linePill(other)) === "Exclude", "the X did not take");
    ms.push(await app.decide(other, true));
    await mustBeTicked(other, "the tick did not come back");
    await app.idle();
    return { ms };
  }),
  ...onQuantities("admin"),
  step("admin", "QB-10", "Decide every line and confirm", async (kit, app) => {
    const id = kit.need("quote", "the run's analysed quote");
    await app.panel("basis");
    await app.decideAll();
    const rows = await app.confirmBasis({ toOutput: false });
    must(rows.length > 0 && rows.every((row) => row.quantity > 0 && row.unit), "a row has no quantity or unit");
    kit.have.decided = id;
    return { rows: rows.length, opens: "Customer" };
  }),
  step("admin", "CU-07", "The Customer step, then the company typed in and saved as a profile, which an Excel needs, and on to Output", async (kit, app) => {
    const id = kit.need("decided", "the run's analysed quote, confirmed");
    const seen = await fillCustomer(kit, app, id, `T-${kit.tag}`);
    await app.fill(COMPANY);
    await fillLogo(kit, app);
    await app.saveProfileAs(kit.named("first company"));
    await app.profileSaved();
    await app.next("output");
    kit.have.output = id;
    return seen;
  }),
  ...onListPrices("admin", "RU-08 PR-08"),
  ...onOutput("admin"),
  onTotals("admin", "output"),
  ...onFiles("admin", "output"),
  step("admin", "QT-07", "The template's =1+1 is on the quote's Excel, as text", async (kit) => {
    kit.need("labelled", "an Excel with the run's template");
    return { label: "=1+1 as text" };
  }),
  ...onFinishedQuote("admin"),
  step("admin", "AN-05 QB-09", "Re-Analyse a quote that has an Excel: every line is undecided again, and Confirm is refused", async (kit, app) => {
    const id = kit.need("excel", "the run's quote with its Excel");
    await app.openQuote(id);
    // Staff's price on a standard service row, which the next step looks for (#445 row 47).
    if (await app.row(SERVICE)) {
      await app.typeCell(SERVICE, "unit_price_override", "250");
      kit.have.service = await app.row(SERVICE);
      must(kit.have.service.shown === 250, "the price typed on the service row is not on Output");
    }
    await app.panel("basis");
    await app.page.locator("#analyseAgainButton").click();
    await app.page.locator("#analysisConfirmModal.is-open").waitFor();
    const seen = await app.analyse(kit.have.design);
    const kept = await app.findLine("ticked");
    must(seen.undecided > 0 && !kept, "a line kept its old decision", { ...seen, ...(kept ? { line: decisionOf(await app.lineNow(kept)) } : {}) });
    await app.confirmRefused();
    return seen;
  }, { usd: AI_DRAFT_RESERVE_USD, skips: { "AN-05": "an analysis that fails, whether a line is doubled, a line with an X before" } }),
  step("admin", "AN-05", "After that Re-Analyse, Confirm keeps the price typed on a standard service row", async (kit, app) => {
    const before = kit.need("service", "a price typed on a service row before the Re-Analyse");
    await app.panel("basis");
    await app.decideAll();
    await app.confirmBasis();
    const now = await app.row(SERVICE);
    must(now && ["shown", "quantity", "unit"].every((field) => now[field] === before[field]), "the service row lost its typed price", now && { shown: now.shown, mode: now.mode });
    return { price: now.shown };
  }),
  step("admin", "RE-03", "Re adds words to that service row's line: Apply and Confirm give its row the words, and it keeps the typed price", async (kit, app) => {
    const before = kit.need("service", "a price typed on a service row before the Re-Analyse");
    await app.panel("basis");
    const { now, proposed, said } = await app.askRe(SERVICE, `Add "${RE_WORDS}" at the end of this line.`);
    const hasWords = (text) => squash(text).toLowerCase().includes(squash(RE_WORDS));
    // Anything but the words alone is a model's doing, which the app then does as told: no fault of the app.
    const asAsked = proposed && hasWords(proposed.text) && ["tag", "quantity", "unit"].every((field) => proposed[field] === now[field]);
    if (!asAsked) {
      await app.leaveRe();
      if (proposed) throw new NotRun("the AI proposed another change than the one asked for");
      if (said.unusable) throw new NotRun("the AI's reply could not be used");
      must(said.kind !== "error", "Re gave an error in place of the AI's reply", said.code);
      throw new NotRun(said.kind === "clarification" ? "the AI asked a question back" : "the AI answered without a change");
    }
    await app.applyRe();
    must(hasWords(await app.basisLine(SERVICE).innerText()), "the line does not have the words that Apply gave it");
    const rows = await app.confirmBasis();
    const at = rows.findIndex((row) => row.id === SERVICE);
    must(at >= 0 && hasWords(rows[at].description) && hasWords((await app.output()).rows[at][1]), "the row does not have the words that Apply gave its line");
    const { shown, quantity, unit, mode } = rows[at];
    must(shown === before.shown && quantity === before.quantity && unit === before.unit, "the row lost its typed price or its size through Re", { shown, quantity, mode });
    return { applied: 1, price: shown };
  }, { usd: AI_DRAFT_RESERVE_USD }),
  ...onMadeUpBasis("admin"),
  ...onFiles("admin", "typed", Object.values(FORMULAS)),
  onTotals("admin", "typed"),
  ...onMadeUpBasis("staff", { meanwhile: [step("admin", "DB-02 DB-15", "Staff's quote at Quote Basis, for the admin: who made it, view only, and Next says why not", async (kit, app) => {
    const theirs = kit.as("staff").need("typed", "the run's staff quote");
    const { staff } = kit.seats;
    const ids = async (seat) => (await quoteList(seat)).map((quote) => quote.session_id);
    // Every quote the server has, the staff sign-in's own among them. A person may add or delete one while this looks.
    const before = await ids(app);
    await app.home();
    // What this page still had to save of the admin's own quote is not a save of the one it opens now.
    await app.idle();
    const saves = kit.sent("POST /api/quote-sessions");
    const [cards, now] = [await cardsOf(app), await ids(app)];
    must((await ids(staff)).every((id) => now.includes(id)), "the server does not list every quote of the staff sign-in for an admin");
    must(before.every((id) => cards.includes(id) || !now.includes(id)) && cards.every((id) => before.includes(id) || now.includes(id)), "an admin's Dashboard does not list every quote", { listed: cards.length, on_the_server: now.length });
    await app.card(theirs).click();
    const notes = (await app.page.locator("#dashboardSelectedSessionPanel p").allInnerTexts()).map((words) => words.trim().toLowerCase());
    must(notes.includes(`created by ${staff.window.seat.email}`.toLowerCase()), "the Dashboard does not say who made the quote");
    await openViewOnly(app);
    must((await app.text("body")).includes("View only: this quote was made by another staff member. You can read every step and download its files, but not change it."), "the quote does not say that it is view only");
    const on = await app.controlsOn(["images", "customer", "quote_company", "basis"]);
    must(on === 0, "a view-only quote can be changed", on);
    await app.panel("quote_company");
    must((await app.page.locator("#sideNextButton").getAttribute("aria-disabled")) === "true", "Next is not greyed");
    const said = [];
    for (let press = 0; press < 2; press += 1) {
      await app.page.locator("#sideNextButton").click({ force: true });
      await app.page.locator("#stepMessagePopup.is-error:not([hidden])").waitFor();
      said.push(await app.text("#stepMessagePopupMessages"));
      // Closed, so that the next press has to show it again.
      await app.page.locator("#stepMessagePopupClose").click();
      await app.page.locator("#stepMessagePopup").waitFor({ state: "hidden" });
    }
    must(said.every((words) => words === "This step is blocked. This quote has no Output yet. Code: STATE_CONFLICT."), "Next does not say why it stops", said);
    must(kit.sent("POST /api/quote-sessions") === saves, "looking at the quote saved it");
    return { quotes_listed: cards.length, made_by: "the staff sign-in", note: "View only", controls_on: on, said: said[0], saves: 0 };
  }), ...onQuantities("staff")], profiles: [step("staff", "QC-04", "Staff: a profile of their own, which an admin does not see, and a shared one they cannot delete", async (kit, app) => {
    const { page } = app;
    kit.need("confirmed", "the run's staff quote, confirmed");
    const name = kit.named("own company");
    await app.fill(COMPANY);
    await app.saveProfileAs(name);
    await app.profileSaved();
    const seen = await kit.admin.page.request.get(`${app.window.baseUrl}/api/profiles`);
    must(seen.status() === 200 && !(await seen.text()).includes(name), "an admin sees a staff member's own profile");
    const shared = await page.evaluate((own) => state.companyProfiles.filter((profile) => profile.label !== own && profile.permissions?.canDelete === false).map((profile) => profile.id)[0] ?? null, name);
    if (shared) {
      await page.locator("#presetSelect").selectOption(await page.evaluate((id) => companyProfileOptionValue(id), shared));
      await page.locator("#profileActionsMenuButton").click();
      must(await page.locator("#deletePresetButton").isDisabled(), "staff can delete a shared profile");
      await page.keyboard.press("Escape");
    }
    await app.pickProfile(name);
    await app.deleteProfile();
    must((await app.profileOption(name).count()) === 0, "the deleted profile is still listed");
    return { shared_profile_tried: Boolean(shared) };
  }, { skips: "a shared profile, where shared_profile_tried is false" })] }),
  ...onOutput("staff"),
  onTotals("staff", "typed"),
  ...onFiles("staff", "typed", Object.values(FORMULAS)),
  ...onFinishedQuote("staff"),
  step("admin", "DB-15", "Staff's finished quote, for the admin: its Excel and PDF open, and a missing one says why not", async (kit, app) => {
    const { page } = app;
    const sent = () => ["POST /api/jobs", "POST /api/quote-sessions"].map((route) => kit.sent(route)).join();
    const theirs = kit.as("staff");
    const id = theirs.need("excel", "the run's staff quote with its Excel");
    await app.home();
    await app.idle();
    const writes = sent();
    await app.card(id).click();
    await openViewOnly(app);
    const on = await app.controlsOn(["images", "customer", "quote_company", "basis", "output"]);
    must(on === 0, "a view-only quote can be changed", on);
    const { xlsx, pdf } = (await app.server(id)).exports;
    const coming = page.waitForEvent("download");
    await page.locator("#sideDownloadButton").click();
    const { size } = await fs.stat(await (await coming).path());
    const link = await page.request.get(new URL(await page.locator("#sideViewPdfButton").getAttribute("href"), app.window.baseUrl).href);
    must(size === xlsx.size_bytes && link.status() === 200 && (await link.body()).length === pdf.size_bytes, "a view-only quote gives another file");
    await app.home();
    await app.card(theirs.need("copies", "two copies of the staff quote")[1]).click();
    await openViewOnly(app);
    await app.panel("output");
    const missing = await Promise.all(["#sideDownloadButton", "#sideViewPdfButton"].map((button) => page.locator(button).getAttribute("title")));
    must(missing.every((words) => words === "Only an existing file can be opened in a view-only quote."), "a missing file does not say why", missing);
    must(sent() === writes, "a view-only quote was saved, or a file was made for it");
    return { steps_open: 5, controls_on: on, xlsx_bytes: size, pdf_bytes: pdf.size_bytes, missing: missing[0], files_made: 0, saves: 0 };
  }),
  step("staff", "DB-02", "The admin's quote and its file, for staff: not listed, refused by address", async (kit, app) => {
    const id = kit.as("admin").need("typed", "the admin's second quote");
    await app.home();
    must((await app.card(kit.need("typed", "the staff sign-in's own quote")).count()) === 1, "staff do not see their own quote");
    must((await app.card(id).count()) === 0, "staff see the admin's quote");
    // Who made each quote is told to an admin only.
    const maker = new Map((await quoteList(kit.admin)).map((quote) => [quote.session_id, quote.created_by]));
    const listed = await cardsOf(app);
    must(maker.get(kit.have.typed) && listed.every((quote) => maker.get(quote) === maker.get(kit.have.typed)), "staff see a quote that another person made");
    const { url } = (await kit.admin.server(id)).exports.xlsx;
    const answers = [];
    const refused = [];
    for (const address of [`/api/quote-sessions/${id}`, url]) {
      const answer = await app.page.request.get(new URL(address, app.window.baseUrl).href);
      answers.push(answer.status());
      refused.push(answer.status() === 403 || await saysGone(answer));
    }
    must(!answers.includes(200), "staff can read the admin's quote or file", answers);
    must(refused.every(Boolean), "the app does not refuse staff the admin's quote and file in its own words", answers);
    return { own_listed: listed.length, others_listed: 0, by_address: answers };
  }),
  step("admin", "XP-05", "The price list back on Default: the same quote's Excel has the same rows and totals, and nothing of the run's template", async (kit, app) => {
    const { page } = app;
    const list = kit.need("priceList", "the run's price list");
    const before = kit.need("labelled", "an Excel with the run's template");
    await app.home();
    await app.settings("manage");
    await app.pickPriceList(list);
    await page.locator("#pricingReferenceTemplateSelect:enabled").selectOption("default");
    await page.waitForFunction((says) => document.querySelector("#pricingReferenceModal").innerText.includes(says), `Quotes priced with "${list}" now use the workspace default (`);
    await app.closeSettings();
    await app.openQuote(before.id);
    const { cells, rows, subtotal, total } = await readExcel(app, await app.excel(), { runsTemplate: false });
    await app.closeReady();
    mustBeSameRows(before.rows, rows, "with another template the quote has other rows");
    must(subtotal === before.subtotal && total === before.total, "with another template the quote has other totals");
    must(!cells.includes(kit.have.label), "the Excel still uses the run's template");
    return { rows: rows.length, subtotal, total, label: "gone" };
  }, { skips: "how each Excel looks, that a row's quantity and amount stand beside its words with the workspace default, and which template that is" }),
];

// After a release's extra steps (--steps), because these take the made-up items away.
export const DELETE_STEPS = [
  ...bothSeats((seat) => step(seat, "DB-12", "Delete one quote: Cancel, then Delete session", async (kit, app) => {
    const [id] = kit.have.copies ?? [kit.need("draft", "a quote of this run")];
    await app.home();
    await app.card(id).click();
    await app.action("delete-session").click();
    await app.page.locator("#cancelQuoteSessionDeleteButton").click();
    must(await app.server(id), "Cancel deleted the quote");
    await app.action("delete-session").click();
    await app.page.locator("#confirmQuoteSessionDeleteButton").click();
    await app.page.waitForFunction((gone) => !state.quoteSessionDeleteBusy && !state.quoteSessions.some((quote) => quote.session_id === gone), id);
    must(!(await app.server(id)), "the quote is still on the server");
    return { deleted: 1, after_cancel: "still there" };
  }, { skips: seat === "staff" ? "the question's words" : "the question's words, its files afterwards" })),
  // The staff sign-in's finished quote is one of its two, so its Excel is asked for by address before and after. The admin's
  // was analysed again and has no file that is still good.
  ...bothSeats((seat) => step(seat, seat === "staff" ? "DB-13 DB-12" : "DB-13", "Select two quotes and delete them together", async (kit, app) => {
    const [, second] = kit.need("copies", "two copies of the run's quote");
    if (!second) throw new NotRun("it needs a second copy of the run's quote, which this run could not make");
    const ids = [second, kit.need("quote", "the run's analysed quote")];
    const { page } = app;
    const excel = seat === "staff" && kit.have.excel === ids[1] ? new URL((await app.server(ids[1])).exports.xlsx.url, app.window.baseUrl).href : null;
    const before = excel && (await page.request.get(excel)).status();
    must(!excel || before === 200, "the quote's Excel does not open by its address", before);
    await app.home();
    await page.locator("#dashboardSelectModeButton").click();
    for (const id of ids) await app.card(id).locator("[data-dashboard-select]").check();
    const listed = await page.locator("[data-dashboard-remove-selected]").evaluateAll((items) => items.map((item) => item.dataset.dashboardRemoveSelected));
    must(listed.length === ids.length && ids.every((id) => listed.includes(id)), "the selection is not the two quotes");
    await app.action("delete-selected").click();
    await page.locator("#confirmQuoteSessionDeleteButton").click();
    await page.waitForFunction((gone) => !state.quoteSessionDeleteBusy && gone.every((id) => !state.quoteSessions.some((quote) => quote.session_id === id)), ids);
    for (const id of ids) must(!(await app.server(id)), "a quote is still on the server");
    if (!excel) return { deleted: ids.length };
    const answer = await page.request.get(excel);
    must(answer.status() !== 200, "a deleted quote's Excel still opens by its address", answer.status());
    must(await saysGone(answer), "the app does not say that a deleted quote's Excel is gone", answer.status());
    return { deleted: ids.length, excel_by_address: [before, answer.status()] };
  }, { skips: { "DB-13": "Select all visible, the count's words, the x on a listed quote, a quote deleted in another tab" } })),
  step("admin", "QT-08", "Delete the template: Cancel, then Delete", async (kit, app) => {
    const { page } = app;
    const name = kit.need("template", "the run's template");
    await app.home();
    await app.settings("templates");
    for (const [answer, left] of [["#qtDeleteCancel", 1], ["#qtDeleteConfirm", 0]]) {
      await app.templateMenu(name, "Delete");
      await page.locator("#qtDeleteModal").waitFor({ state: "visible" });
      await page.locator(answer).click();
      await page.locator("#qtDeleteModal").waitFor({ state: "hidden" });
      if (!left) await app.templateRow(name).waitFor({ state: "detached" });
      must((await app.templateRow(name).count()) === left, "the list of templates is wrong");
    }
    await app.closeSettings();
    return { listed: 0 };
  }, { skips: "Edit and Make a copy in the menu, the question's words, the next quote's note" }),
  step("admin", "PR-09", "Delete the price list: Cancel, then Delete", async (kit, app) => {
    const { page } = app;
    const name = kit.need("priceList", "the run's price list");
    await app.home();
    await app.settings("manage");
    const option = await app.pickPriceList(name);
    await page.locator("#deletePricingReferenceButton").click();
    await page.locator("#cancelPricingReferenceDeleteButton").click();
    // The page still lists it while a delete is on its way, so the server is asked once Settings is idle.
    await app.settingsIdle();
    must((await option.count()) === 1 && (await app.priceListNames()).includes(name), "Cancel deleted the price list");
    await page.locator("#deletePricingReferenceButton").click();
    await page.locator("#confirmPricingReferenceDeleteButton").click();
    await option.waitFor({ state: "detached" });
    await app.closeSettings();
    return { listed: 0 };
  }, { skips: "the question's words, the Customer step, a built-in price list" }),
];

// Last of all, after clean-up.
export const SIGN_OUT_STEPS = [
  step("each", "SI-07", "Logout; the app then asks to sign in", async (kit, app) => {
    const { page, window } = app;
    await app.home();
    // The cookie of before Logout, asked with again after it. An error of such a request may list its headers, so none is passed on.
    const kept = (await window.context.cookies(window.baseUrl)).map(({ name, value }) => `${name}=${value}`).join("; ");
    const quotesWith = async (headers) => {
      const answer = await page.request.get(`${window.baseUrl}/api/quote-sessions`, { headers }).catch(() => null);
      must(answer, "the app does not answer whether the sign-in still works");
      return answer.status();
    };
    must((await quotesWith({ Cookie: kept })) === 200, "the cookie of before Logout does not open the quotes");
    await page.locator("#topbarLogoutLink").click();
    await page.getByText("Signed out", { exact: true }).first().waitFor();
    must(/Your session has ended\. Sign in again to open the quote generator\..*Sign in again/.test(await app.text("body")), "the page after Logout has other words");
    must((await app.toSignInForm()).includes("Sign in required"), "the app's address does not ask for a new sign-in");
    for (const headers of [{}, { Cookie: kept }]) must([401, 403].includes(await quotesWith(headers)), "the sign-in still works after Logout");
    return { says: "Signed out, then the sign-in form", quotes_by_address: "refused" };
  }),
];
