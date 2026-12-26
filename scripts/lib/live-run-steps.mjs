// What a live feature run does, in order, as staff would: the checklist lines (docs/internal-uat.md) that make, change
// and delete one of each kind of item, and what a customer reads in the files. Made-up content only. Every request of
// these pages passes the guard, so a wrong step can fail but cannot reach another person's item.
import fs from "node:fs/promises";
import path from "node:path";
import { AI_DRAFT_RESERVE_USD, AI_PRICING_ENRICHMENT_USD } from "./ai-budget.mjs";
import { pdfFontNames, unexpectedPdfFonts, validatePdf } from "./artifact-checks.mjs";
import { showDrawnBooth } from "./drawn-booth.mjs";
import { must, mustBeSameRows, SAVE_MS } from "./live-run-page.mjs";
import { syntheticPdf } from "./synthetic-quote-run.mjs";

// What a failure may say of a Quote Basis line: its quantity can hold words.
const decisionOf = ({ tag, undecided }) => ({ tag, undecided });

// A line that could not be run, with the reason a person reads. Never counted as a pass.
export class NotRun extends Error {}

// The made-up price list: section, description, unit, cost, markup, remarks.
export const PRICES = [["Flooring", "TEST needle punch carpet", "sqm", 10, 2, "carpet floor"], ["Flooring", "TEST raised platform", "sqm", 20, 2, "platform"],
  ["Structure", "TEST painted back wall panel", "sqm", 30, 2, "wall partition"], ["Furniture", "TEST reception counter", "no", 100, 2, "counter desk"],
  ["Electrical", "TEST LED arm light", "no", 15, 2, "light spotlight"], ["Graphics", "TEST printed graphic panel", "sqm", 25, 2, "graphic print"]];
const CSV = ["section,description,unit_hint,internal_cost,markup_multiplier,remarks", ...PRICES.map((row) => row.join(","))].join("\n");
const CUSTOMER = { "#clientNameEditor": "TEST - live check, please ignore", "#clientAttentionEditor": "Test Team", "#clientTitleEditor": "Test Lead",
  "#clientAddressEditor": "Test address", "#projectTitleEditor": "TEST booth", "#showName": "TEST show" };
const COMPANY = { "#headerDetailsEditor": "TEST header", "#quoteCompanyNameEditor": "TEST company", "#acceptanceTextEditor": "TEST acceptance",
  "#companySignatoryEditor": "TEST signatory", "#companyTitleEditor": "TEST title", "#companyDateLabelEditor": "Date:", "#personLabelEditor": "Name:",
  "#stampLabelEditor": "Company stamp", "#dateLabelEditor": "Date:", "#termsHeadingEditor": "TEST terms", "#paymentTermsEditor": "TEST payment terms" };

// What the steps share: the signed-in pages, the run's names and files, and what has been made so far.
export class StepKit {
  // sent(route): how often the guard let that write out. signIn(seat): one more signed-in page in a browser of its own.
  constructor({ name, tag, sent, signIn }) {
    Object.assign(this, { name, tag, sent, signIn });
    this.seats = {};
    this.have = {};
  }

  get admin() { return this.seats.admin; }
  named(kind) { return `${this.name} ${kind}`; }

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
// skips: what those lines also ask for and this step does not do, for the result.
export const step = (seat, lines, name, run, { usd = 0, skips = "" } = {}) => ({ seat, lines: lines.split(" "), name, run, usd, skips });

const squash = (text) => String(text).replace(/\s+/g, "");
const amount = (card) => Number(card.replace(/[^0-9.]/g, ""));
const bothSeats = (make) => ["admin", "staff"].map(make);

// A new quote with the four files and the picked price list, saved up to Quote Company.
async function startQuote(kit, app, number, priceList) {
  const { page } = app;
  const files = await kit.files(app);
  await app.home();
  await page.locator("#newQuoteButton").click();
  await page.locator("#imageIntake").waitFor({ state: "visible" });
  await page.locator("#imageInput").setInputFiles(files);
  await page.waitForFunction((count) => state.images.length === count, files.length);
  must((await page.locator("#fileList [data-remove-image]").count()) === files.length, "not every file is listed with a remove button");
  await app.next("customer");
  const list = priceList ? page.locator("#profileSelect option").filter({ hasText: priceList }) : page.locator("#profileSelect option:not([disabled]):not([value=''])").first();
  const value = await list.getAttribute("value");
  await page.locator("#profileSelect").selectOption(value);
  await app.fill({ ...CUSTOMER, "#projectNumberEditor": number, "#quoteDate": new Date().toISOString().slice(0, 10) });
  await app.next("quote_company");
  must(await page.evaluate((picked) => pricingReferenceSelectValue(currentPricingReference()) === picked, value), "the quote does not use the picked price list");
  const id = await app.quoteId();
  must(JSON.stringify((await app.server(id)).draft_state).includes(number), "the Customer step is not saved on the server");
  return id;
}

// Signed out, before each sign-in.
export const SIGNED_OUT_STEPS = [
  step("each", "SI-01", "The sign-in form, when signed out", async (kit, app) => {
    const { page } = app;
    await app.toSignInForm();
    const text = await app.text("body");
    must(text.includes("Staff sign in"), "the app does not ask to sign in");
    must(await page.getByLabel("Email", { exact: true }).isVisible() && await page.getByLabel("Password", { exact: true }).isVisible(), "the form has no Email and Password");
    must(text.includes("Terms") && text.includes("Privacy Notice"), "the form has no Terms or Privacy Notice");
    must(!/\S+@\S+\.\S+/.test(text), "the form names an email");
  }),
  step("each", "SI-02", "A wrong password, then an email that is not allowed: the same answer", async (kit, app) => {
    const { page } = app;
    const answers = [];
    for (const email of [app.window.seat.email, "not-allowed@example.com"]) {
      await page.goto(app.window.baseUrl + "/login", { waitUntil: "domcontentloaded" });
      await page.getByLabel("Email", { exact: true }).fill(email);
      await page.getByLabel("Password", { exact: true }).fill("TEST-not-the-password");
      await page.getByRole("button", { name: "Sign in", exact: true }).click();
      await page.getByText("Could not sign in").waitFor();
      answers.push((await app.text("body")).replace(/reference \S+/, "reference"));
      must(await page.getByText("Try again", { exact: true }).count() === 1, "there is no way back to the form");
    }
    must(answers[0] === answers[1], "the two answers differ");
  }),
];

export const SIGNED_IN_STEPS = [
  step("each", "SI-03", "Signed in: the Dashboard, who is signed in, and Logout", async (kit, app) => {
    const { email, role } = app.window.seat;
    await app.home();
    const shown = await app.text("#topbarAuthState");
    must(shown.toLowerCase().includes(email.toLowerCase()) && shown.includes(role === "admin" ? "(Admin)" : "(Operator)"), "the top bar does not name the sign-in and its role");
    must(await app.page.locator("#topbarLogoutLink").isVisible(), "there is no Logout");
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
  }),
  step("admin", "PR-03 PR-04", "Import a price list, check its rows, save it", async (kit, app) => {
    const { page } = app;
    const name = kit.named("price list");
    await app.home();
    await app.settings("import");
    await page.locator("#pricingReferenceFile").setInputFiles({ name: "test-prices.csv", mimeType: "text/csv", buffer: Buffer.from(CSV) });
    await page.getByRole("button", { name: `Review ${PRICES.length} Rows` }).first().click({ timeout: SAVE_MS });
    must((await page.locator("#pricingReferenceTableBody tr").count()) === PRICES.length, "the import does not show the file's rows");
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
    await app.closeSettings();
    return { rows: PRICES.length };
  }, { usd: AI_DRAFT_RESERVE_USD + AI_PRICING_ENRICHMENT_USD, skips: "an .xlsx and a .md file, a file with rows to fix, a custom currency, the same name again" }),
  step("admin", "QT-02", "Copy the Standard template; a name is needed", async (kit, app) => {
    const { page } = app;
    const name = kit.named("template");
    await app.home();
    await app.settings("templates");
    await app.templateRow("Standard").getByRole("button", { name: "Make a copy", exact: true }).click();
    await page.locator("#qtEditorView").waitFor({ state: "visible" });
    await page.locator("#qtNameInput").fill("");
    await page.locator("#qtSaveButton").click();
    must(/name/i.test(await app.text("#qtNameError")), "a template with no name is not refused");
    await page.locator("#qtNameInput").fill(name);
    await page.locator("#qtSaveButton").click();
    await app.templateRow(name).waitFor();
    kit.have.template = name;
    await app.closeSettings();
  }, { skips: "61 characters, another template's name" }),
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
  }),
  step("admin", "PR-11", "Tag the price list with the template", async (kit, app) => {
    const { page } = app;
    const [list, template] = [kit.need("priceList", "the run's price list"), kit.need("template", "the run's template")];
    await app.home();
    await app.settings("manage");
    await app.pickPriceList(list);
    await page.locator("#pricingReferenceTemplateSelect:enabled").selectOption({ label: template });
    await page.waitForFunction((name) => document.querySelector("#pricingReferenceModal").innerText.includes(`now use ${name}`), template);
    kit.have.tagged = true;
    await app.closeSettings();
  }, { skips: "the keyboard, a built-in price list" }),
  step("admin", "UP-02 CU-01 CU-07", "A new quote: four kinds of file, a price list, the Customer step saved", async (kit, app) => {
    kit.have.draft = await startQuote(kit, app, `T-${kit.tag}`, kit.have.priceList);
    return { quote: kit.have.draft, own_price_list: Boolean(kit.have.priceList) };
  }),
  step("admin", "QC-02", "Save a company profile: a name is needed, and the same name asks first", async (kit, app) => {
    const { page } = app;
    kit.need("draft", "the run's new quote");
    const name = kit.named("company");
    await app.fill(COMPANY);
    await page.locator("#headerLogoInput").setInputFiles((await kit.files(app))[0]);
    await page.locator("#headerLogoPreview img").waitFor();
    await app.saveProfileAs("");
    must(/name/i.test(await app.text("#profileNameError")), "a profile with no name is not refused");
    await app.nameProfile(name);
    await app.profileSaved();
    await app.saveProfileAs(name);
    await page.locator("#cancelProfileOverwriteButton").click();
    await page.locator("#profileOverwriteModal").waitFor({ state: "hidden" });
    await page.locator("#confirmProfileNameButton").click();
    await page.locator("#confirmProfileOverwriteButton").click();
    await app.profileSaved();
    must((await app.profileOption(name).count()) === 1, "the profile is not listed once");
    kit.have.profile = name;
  }),
  step("admin", "QC-03", "Export the profile, refuse a wrong file, import it as a new one, delete that one", async (kit, app) => {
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
  }, { skips: "the same name on import, a profile template, the keyboard" }),
  step("staff", "UP-02 CU-01 CU-07", "Staff: a new quote with four kinds of file, the Customer step saved", async (kit, app) => {
    kit.have.staffQuote = await startQuote(kit, app, `T-${kit.tag}-S`, kit.have.priceList);
    return { quote: kit.have.staffQuote, own_price_list: Boolean(kit.have.priceList) };
  }),
  step("staff", "QC-04", "Staff: a profile of their own, which an admin does not see, and a shared one they cannot delete", async (kit, app) => {
    const { page } = app;
    kit.need("staffQuote", "the run's staff quote");
    const name = kit.named("staff company");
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
  }, { skips: "a shared profile, where shared_profile_tried is false" }),
  step("admin", "AN-02", "Start Analysis asks first, and Cancel starts nothing", async (kit, app) => {
    const { page } = app;
    kit.need("draft", "the run's new quote");
    await app.pickProfile(kit.need("profile", "the run's company profile"));
    await page.locator("#loadPresetButton").click();
    await page.waitForTimeout(400);
    if (await page.locator("#confirmProfileLoadButton").isVisible()) await page.locator("#confirmProfileLoadButton").click();
    await app.idle();
    const before = kit.sent("POST /api/jobs");
    await page.locator("#sideNextButton").click();
    await page.locator("#analysisConfirmModal.is-open").waitFor();
    must(/Run Analysis/.test(await app.text("#analysisConfirmModal")), "the question has no Run Analysis");
    await page.locator("#analysisConfirmCancelButton").click();
    await page.locator("#analysisConfirmModal").waitFor({ state: "hidden" });
    await page.waitForTimeout(600);
    must(kit.sent("POST /api/jobs") === before, "Cancel still started the analysis");
    kit.have.ready = true;
  }),
  step("admin", "AN-03", "Analyse the drawn booth", async (kit, app) => {
    kit.need("ready", "a quote that is ready to analyse");
    await app.page.locator("#sideNextButton").click();
    await app.page.locator("#analysisConfirmModal.is-open").waitFor();
    const seen = await app.analyse();
    kit.have.quote = kit.have.draft;
    return seen;
  }, { usd: AI_DRAFT_RESERVE_USD, skips: "Known details with a stated size" }),
  step("admin", "QB-09", "Confirm with an undecided line is refused", async (kit, app) => {
    kit.need("quote", "the run's analysed quote");
    if (!(await app.findLine("undecided"))) throw new NotRun("the analysis left no line to decide");
    await app.confirmRefused();
  }, { skips: "a blank quantity, an unanswered question" }),
  step("admin", "QB-02", "Tick a line, X it, tick it again", async (kit, app) => {
    kit.need("quote", "the run's analysed quote");
    const line = (await app.findLine("undecided")) ?? (await app.findLine("ticked"));
    const ms = [await app.decide(line, true), await app.decide(line, false)];
    must((await app.lineNow(line)).tag === "Exclude", "the X did not take");
    ms.push(await app.decide(line, true));
    await app.idle();
    const now = decisionOf(await app.lineNow(line));
    must(["Include", "Custom"].includes(now.tag) && !now.undecided, "the tick did not come back", now);
    return { ms };
  }),
  step("admin", "QB-06", "A quantity: Enter and clicking away keep it, Escape does not, and it is there after reopening", async (kit, app) => {
    const id = kit.need("quote", "the run's analysed quote");
    const line = await app.findLine("ticked");
    if (!line) throw new NotRun("the analysis gave no line with a quantity to change");
    const typed = [["7", "Enter", 7], ["8", "Escape", 7], ["9", null, 9]];
    for (const [value, key, kept] of typed) {
      must(Number(await app.quantity(line, value, key)) === kept, `the quantity is wrong after ${key ?? "clicking away"}`);
    }
    await app.openQuote(id);
    must(Number((await app.lineNow(line)).quantity) === 9, "the quantity is not there after reopening");
  }, { skips: "a line that says Note" }),
  step("admin", "QB-10", "Decide every line and confirm", async (kit, app) => {
    const id = kit.need("quote", "the run's analysed quote");
    await app.panel("basis");
    await app.decideAll();
    const rows = await app.confirmBasis();
    must(rows.length > 0 && rows.every((row) => row.quantity > 0 && row.unit), "a row has no quantity or unit");
    kit.have.output = id;
    return { rows: rows.length };
  }),
  step("admin", "RU-08", "Prices on Output are the price list's", async (kit, app) => {
    kit.need("output", "the run's quote at Output");
    kit.need("priceList", "the run's price list");
    const priced = (await app.rows()).map((row) => [row, PRICES.find(([, name]) => name === row.listed)]).filter(([row, price]) => price && row.shown !== null);
    if (!priced.length) throw new NotRun("no row of the quote is priced from the run's price list");
    const wrong = priced.filter(([row, [, , , cost, markup]]) => Math.abs(row.shown - cost * markup) > 0.005);
    must(!wrong.length, "a price is not the price list's", wrong.map(([row]) => [row.listed, row.shown]));
    return { rows_from_the_list: priced.length };
  }),
  step("admin", "OUT-02", "Every sort keeps every row", async (kit, app) => {
    kit.need("output", "the run's quote at Output");
    const sort = app.page.locator("#outputSortMode");
    const rows = app.page.locator("#pricingMatchesBody tr[data-output-row]");
    const was = await sort.inputValue();
    const start = await rows.count();
    const modes = await sort.locator("option").evaluateAll((items) => items.map((item) => item.value));
    for (const mode of [...modes, was]) {
      await sort.selectOption(mode);
      await app.idle();
      must((await rows.count()) === start, "a sort lost a row", mode);
    }
    return { sorts: modes.length, rows: start };
  }),
  step("admin", "OUT-03 OUT-04", "Price a row: Escape, then Included, then Enter", async (kit, app) => {
    kit.need("output", "the run's quote at Output");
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
    await app.price(at, "12.5");
    const after = await now();
    must(after.shown === 12.5 && after.mode !== "Included", "Enter did not keep the price", after.shown);
    const row = app.page.locator(`#pricingMatchesBody tr[data-output-row="${at}"] td[data-output-label^="Amount"]`);
    must(Math.abs(amount(await row.innerText()) - Math.round(after.quantity * 1250) / 100) < 0.011, "the amount is not quantity times price");
  }, { skips: "changing a row's section, description, quantity and unit" }),
  step("admin", "OUT-06", "Delete an Output row: Cancel, then Delete", async (kit, app) => {
    kit.need("output", "the run's quote at Output");
    const { page } = app;
    const start = (await app.rows()).length;
    if (start < 2) throw new NotRun("there is only one row");
    for (const [answer, left] of [["#cancelOutputDeleteButton", start], ["#confirmOutputDeleteButton", start - 1]]) {
      await page.locator("[data-output-delete-row]").last().click();
      await page.locator(answer).click();
      await app.idle();
      must((await app.rows()).length === left, "the number of rows is wrong", left);
    }
  }),
  step("admin", "XP-01 XP-03", "Download the Excel: every row, the template's label as text, totals that are formulas", async (kit, app) => {
    const id = kit.need("output", "the run's quote at Output");
    const typed = await app.priceEveryRow();
    const started = Date.now();
    const bytes = await app.excel();
    const seconds = Math.round((Date.now() - started) / 1000);
    await app.closeReady();
    const { words, formulas } = await app.workbook(bytes);
    const rows = await app.rows();
    const missing = rows.filter((row) => !squash(words).includes(squash(row.description)));
    must(!missing.length, "a row is missing from the Excel", { rows: rows.length, missing: missing.length });
    const { subtotal, total, later } = await app.shownTotals();
    const values = formulas.map(({ value }) => Number(value));
    must([subtotal, total].every((shown) => values.some((value) => Math.abs(value - amount(shown)) < 0.006)), "the Excel's totals are not formulas that give the app's totals", { app: [subtotal, total], excel: values });
    must(!formulas.some(({ formula }) => squash(formula).replace(/^=/, "") === "1+1"), "a label became a formula");
    if (kit.have.tagged && kit.have.label) must(squash(words).includes(kit.have.label), "the Excel does not use the price list's template");
    must(!/\bm2\b|m\u00b2|markup|internal cost|supplier/i.test(words), "the Excel shows something a customer must not see");
    must((await app.server(id)).exports?.xlsx?.stale === false, "the Excel is not stored with the quote");
    kit.have.excel = id;
    return { rows: rows.length, prices_typed: typed, priced_later: later, bytes: bytes.length, seconds };
  }, { skips: "how the sheet looks (logo, bold, centred, terms, signature)" }),
  step("admin", "XP-02 XP-06", "View the PDF in a new tab: every row, the expected fonts", async (kit, app) => {
    kit.need("excel", "the run's quote with its Excel");
    const { page } = app;
    await page.locator("#sideViewPdfButton").click();
    await page.locator("#excelGeneratingModal.is-ready").waitFor({ state: "visible", timeout: SAVE_MS });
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
    const odd = unexpectedPdfFonts(await pdfFontNames(file));
    must(!odd.length, "the PDF uses other fonts", odd);
    const printed = squash((await app.readFile("pdf", bytes)).lines.join(" "));
    const rows = await app.rows();
    const missing = rows.filter((row) => !printed.includes(squash(row.description).slice(0, 18)));
    must(!missing.length, "a row is missing from the PDF", { rows: rows.length, missing: missing.length });
    must(printed.includes(squash((await app.shownTotals()).total.replace(/^\D+/, ""))), "the PDF does not show the app's total");
    return { pages, bytes: bytes.length };
  }, { skips: "a blank page, the signature's place" }),
  step("admin", "RO-02", "Reopen the quote: at Output, with the same rows", async (kit, app) => {
    const id = kit.need("output", "the run's quote at Output");
    const before = await app.rows();
    await app.openQuote(id);
    must((await app.page.evaluate(() => state.activeSidePanel)) === "output", "the quote does not open at Output");
    mustBeSameRows(before, await app.rows(), "the rows changed");
  }, { skips: "a quote left at Customer or at Quote Basis" }),
  step("admin", "RO-03", "The same quote in another browser", async (kit, app) => {
    const id = kit.need("output", "the run's quote at Output");
    const before = await app.rows();
    const other = await kit.signIn("admin");
    try {
      await other.openQuote(id);
      mustBeSameRows(before, await other.rows(), "another browser shows other rows");
    } finally {
      await other.window.close();
    }
  }),
  step("admin", "DB-11", "Duplicate the quote: the same Output, and an Excel of its own", async (kit, app) => {
    const id = kit.need("excel", "the run's quote with its Excel");
    // Tried again after the request limit, the page still shows the copy that was refused.
    await app.openQuote(id);
    const rows = await app.rows();
    await app.home();
    // Both copies first: the steps that delete them need them also when a check here fails.
    kit.have.copies = [await app.duplicate(id)];
    kit.have.copies.push(await app.duplicate(id));
    const [copy] = kit.have.copies;
    await app.openQuote(copy);
    mustBeSameRows(rows, await app.rows(), "the copy has other rows");
    must(!(await app.server(copy)).exports?.xlsx?.exists, "the copy has an Excel nobody made");
    await app.excel();
    await app.closeReady();
    must((await app.server(id)).exports.xlsx.exists, "the first quote lost its Excel");
    return { copies: kit.have.copies.length };
  }, { skips: "a quote left at Quote Basis, a re-analysed quote" }),
  step("admin", "AN-05 QB-09", "Re-Analyse a quote that has an Excel: every line is undecided again, and Confirm is refused", async (kit, app) => {
    const id = kit.need("excel", "the run's quote with its Excel");
    await app.openQuote(id);
    await app.panel("basis");
    await app.page.locator("#analyseAgainButton").click();
    await app.page.locator("#analysisConfirmModal.is-open").waitFor();
    const seen = await app.analyse();
    const kept = await app.findLine("ticked");
    must(seen.undecided > 0 && !kept, "a line kept its old decision", { ...seen, ...(kept ? { line: decisionOf(await app.lineNow(kept)) } : {}) });
    await app.confirmRefused();
    return seen;
  }, { usd: AI_DRAFT_RESERVE_USD, skips: "an analysis that fails" }),
];

// After a release's extra steps (--steps), because these take the made-up items away.
export const DELETE_STEPS = [
  ...bothSeats((seat) => step(seat, "DB-12", "Delete one quote: Cancel, then Delete session", async (kit, app) => {
    const id = seat === "staff" ? kit.need("staffQuote", "the run's staff quote") : kit.need("copies", "a copy of the run's quote")[0];
    await app.home();
    await app.card(id).click();
    await app.action("delete-session").click();
    await app.page.locator("#cancelQuoteSessionDeleteButton").click();
    must(await app.server(id), "Cancel deleted the quote");
    await app.action("delete-session").click();
    await app.page.locator("#confirmQuoteSessionDeleteButton").click();
    await app.page.waitForFunction((gone) => !state.quoteSessionDeleteBusy && !state.quoteSessions.some((quote) => quote.session_id === gone), id);
    must(!(await app.server(id)), "the quote is still on the server");
  })),
  step("admin", "DB-13", "Select two quotes and delete them together", async (kit, app) => {
    const [, second] = kit.need("copies", "two copies of the run's quote");
    if (!second) throw new NotRun("it needs a second copy of the run's quote, which this run could not make");
    const ids = [second, kit.need("quote", "the run's analysed quote")];
    const { page } = app;
    await app.home();
    await page.locator("#dashboardSelectModeButton").click();
    for (const id of ids) await app.card(id).locator("[data-dashboard-select]").check();
    const listed = await page.locator("[data-dashboard-remove-selected]").evaluateAll((items) => items.map((item) => item.dataset.dashboardRemoveSelected));
    must(listed.length === ids.length && ids.every((id) => listed.includes(id)), "the selection is not the two quotes");
    await app.action("delete-selected").click();
    await page.locator("#confirmQuoteSessionDeleteButton").click();
    await page.waitForFunction((gone) => !state.quoteSessionDeleteBusy && gone.every((id) => !state.quoteSessions.some((quote) => quote.session_id === id)), ids);
    for (const id of ids) must(!(await app.server(id)), "a quote is still on the server");
  }, { skips: "Select all visible, a quote deleted in another tab" }),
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
  }, { skips: "the next quote's note" }),
  step("admin", "PR-09", "Delete the price list: Cancel, then Delete", async (kit, app) => {
    const { page } = app;
    const name = kit.need("priceList", "the run's price list");
    await app.home();
    await app.settings("manage");
    const option = await app.pickPriceList(name);
    await page.locator("#deletePricingReferenceButton").click();
    await page.locator("#cancelPricingReferenceDeleteButton").click();
    must((await option.count()) === 1, "Cancel deleted the price list");
    await page.locator("#deletePricingReferenceButton").click();
    await page.locator("#confirmPricingReferenceDeleteButton").click();
    await option.waitFor({ state: "detached" });
    await app.closeSettings();
  }, { skips: "a built-in price list" }),
];

// Last of all, after clean-up.
export const SIGN_OUT_STEPS = [
  step("each", "SI-07", "Logout; the app then asks to sign in", async (kit, app) => {
    const { page, window } = app;
    await app.home();
    await page.locator("#topbarLogoutLink").click();
    await page.getByText("Signed out", { exact: true }).first().waitFor();
    await app.toSignInForm();
    must([401, 403].includes((await page.request.get(`${window.baseUrl}/api/quote-sessions`)).status()), "the sign-in still works after Logout");
  }),
];
