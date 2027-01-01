// A line the AI gave two sizes for, as staff meet it: the finding names both, a tick alone does not let Confirm through,
// and the size staff type reaches the Excel with its own unit (#446). A page opened before the update shows the finding
// too, and the server refuses its Confirm. Then an Output a Quote Basis change emptied says what to press, and an admin who
// copies a quote made with another person's company profile is told to choose one (#445). Lines left to price later
// stay so at the sizes staff type on Quote Basis and in Output (#209). Last, a line that two listed items of one name fit
// offers both, each with its price, and the one staff pick is the price of the Excel (#446). Synthetic data, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { spawnSync } from "node:child_process";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const run = new SyntheticQuoteRun("quote-truth");
const { copyNotices, decideAll, downloadExcel, duplicate, idle, toOutput, typeInOutput } = new OutputStaff(run);
const CREW = "Stage crew on site";
const POSTS = "Bespoke rope posts";
const lines = [
  { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile" },
  { id: "crew", section: "Bespoke Works", text: CREW, quantity: 1, unit: "lot", keyword: "", row: { quantity: 3, unit: "days" } },
  { id: "posts", section: "Bespoke Works", text: POSTS, quantity: 1200, unit: "", keyword: "" },
];
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
// Two listed items of one name, which only their prices tell apart.
const RUNNERS = [["runner-plain", 10], ["runner-heavy", 24]].map(([id, price]) => (
  { id, section: "Synthetic Floors", description: "Woven floor runner", unit_hint: "sqm", internal_cost: price, gst_multiplier: 1, markup_multiplier: 1, sale_unit_price: price }));
// complete_quantities: the harness runs the server's own sizing step, which marks these lines.
const scenarioOf = (lines) => ({ complete_quantities: true, raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [...new Set(lines.map((line) => line.section))].map((title) => ({ id: slug(title), title,
    lines: lines.filter((line) => line.section === title).map(({ id, text, quantity, unit, keyword }) => (
      { id, tag: "Include", text, quantity, unit, confidence_pct: 95, pricing_keyword: keyword })) })),
  line_items: lines.map(({ id, section, text, quantity, unit, keyword, row }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: keyword, ...row })),
} });
const TWO_SIZES = `The AI gave more than one size for "${CREW}": 1 lot and 3 days. Click its quantity and type the right one with its unit.`;
const NO_UNIT = `The AI gave no unit for "${POSTS}": 1200. Click its quantity and type the right one with its unit.`;
const asks = (text) => `The analysis gave no one clear size for "${text}". Click its quantity and type the right one with its unit.`;
const result = {};

const same = (actual, expected, message) => assert(JSON.stringify(actual) === JSON.stringify(expected), message, { actual, expected });
const holds = (text, words, message) => assert(String(text).includes(words), message, { text, words });
const pageText = (page) => page.evaluate(() => document.querySelector("#quoteBasisPanel").innerText.replace(/\s+/g, " "));
const popup = (page) => page.evaluate(() => (stepMessagePopup.isOpen() ? stepMessagePopup.text : ""));
const quantityShown = async (page, lineId) => (await (await run.basisControl(page, lineId, "[data-basis-quantity-edit]")).locator("xpath=..").innerText()).replace(/\s+/g, " ").trim();
const openBox = async (page, lineId) => {
  await (await run.basisControl(page, lineId, "[data-basis-quantity-edit]")).click();
  const box = page.locator("#basisReviewSurface .basis-quantity-input");
  await box.waitFor({ state: "visible", timeout: 10000 });
  return box;
};
const answer = async (page, lineId, text) => {
  const box = await openBox(page, lineId);
  await box.fill(text);
  await box.press("Enter");
  await box.waitFor({ state: "detached", timeout: 10000 });
  await idle(page);
};
const pressConfirm = async (page) => {
  await page.locator("#sideNextButton").click({ force: true });
  await page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
};
const excelRows = async (page, name) => {
  await downloadExcel(page, name);
  const read = spawnSync(process.env.PYTHON || (process.platform === "win32" ? "python" : "python3"),
    [fileURLToPath(new URL("read_quote_files.py", import.meta.url)), "xlsx", path.join(run.runRoot, name)], { encoding: "utf8" });
  assert(read.status === 0, "the Excel cannot be read", read.stderr);
  return JSON.parse(read.stdout).rows.map((row) => [(row.description || []).join(" "), `${row.quantity} ${row.unit}`, row.amount]);
};
const picture = async (page, name) => page.screenshot({ path: path.join(run.runRoot, name + ".png") });

// app.js as a page opened before the update has it: it knows neither the mark nor the finding's line, and keeps the rest.
const pageFromBeforeTheUpdate = async () => {
  let source = process.env.SQAG_EARLIER_APP_JS ? await fs.readFile(process.env.SQAG_EARLIER_APP_JS, "utf8") : "";
  if (!source) {
    source = await fs.readFile("webapp/static/app.js", "utf8");
    for (const [now, before] of [["...(value.asked === true ? { asked: true } : {})", ""], ["finding?.asked_line_id ?", "false ?"],
      ["function basisQuantityIsAsked(line = {}) {", "function basisQuantityIsAsked(line = {}) { return false;"], ["basis_undecided", "not_known_yet"]]) {
      assert(source.includes(now), "app.js no longer holds " + now);
      source = source.replaceAll(now, before);
    }
  }
  const page = await run.signedInPage({ operator: true, address: "198.51.100.82" });
  await page.route(/\/static\/app\.js/, (route) => route.fulfill({ contentType: "text/javascript", body: source }));
  await page.reload();
  await page.locator("#newQuoteButton").waitFor({ state: "visible", timeout: 30000 });
  return page;
};

const cases = {
  async asked(page) {
    await run.buildToBasis(page);
    same([await quantityShown(page, "carpet"), await quantityShown(page, "crew"), await quantityShown(page, "posts")],
      ["36 sqm", "1 lot Est.", "1,200 nos. Est."], "the lines do not show the size the AI gave first");
    const card = await pageText(page);
    for (const finding of [TWO_SIZES, NO_UNIT]) holds(card, finding, "the finding is not on the card");
    await decideAll(page);
    await pressConfirm(page);
    holds(await popup(page), asks(CREW), "Confirm does not say which size is open");
    assert(await page.evaluate(() => state.activeSidePanel === "basis" && !state.basisConfirmed), "a tick alone let Confirm through");
    await picture(page, "refused");

    // Leaving the box says nothing, a number alone or two sizes are refused, and the box shows all of a long answer.
    let box = await openBox(page, "posts");
    same(await box.inputValue(), "1200 nos", "the box does not hold the size shown");
    await box.fill("1200 cartons");
    assert(await box.evaluate((input) => input.scrollWidth <= input.clientWidth), "the box cuts the number with its unit");
    await picture(page, "box");
    await page.setViewportSize({ width: 375, height: 812 });
    const phone = await box.evaluate((input) => {
      const { left, right } = input.getBoundingClientRect();
      return { whole: input.scrollWidth <= input.clientWidth, onScreen: left >= 0 && right <= innerWidth, sideways: document.documentElement.scrollWidth > innerWidth };
    });
    same(phone, { whole: true, onScreen: true, sideways: false }, "the box does not fit a phone");
    await box.scrollIntoViewIfNeeded();
    await picture(page, "box-phone");
    await page.setViewportSize({ width: 1280, height: 900 });
    await box.fill("1200 nos");
    await page.locator("#quoteBasisPanel .basis-review-section-title, #quoteBasisPanel h2, #quoteBasisPanel h3").first().click();
    await box.waitFor({ state: "detached", timeout: 10000 });
    holds(await pageText(page), NO_UNIT, "clicking away answered the question");
    box = await openBox(page, "crew");
    // The page clears the message as soon as the browser has shown it.
    await box.evaluate((input) => input.addEventListener("invalid", () => { input.dataset.said = input.validationMessage; }));
    for (const refused of ["3", "6x3", "6 1/2 sqm", "1 lot and 3 days", "3 and a half days", "2 and three-quarters days", "6 m of three", "1 lot with three-days", "3 days plus-a-half"]) {
      await box.fill(refused);
      await box.evaluate((input) => { delete input.dataset.said; });
      await box.press("Enter");
      same(await box.evaluate((input) => [input.isConnected, input.value, input.dataset.said]),
        [true, refused, "Enter one number with its unit, for example 6.5 sqm or 3 days."], "a number alone or two sizes were taken");
    }
    await box.press("Escape");

    // The size typed is the line's own from then on, and is corrected in the same box. Enter on the one shown is an answer too.
    await answer(page, "crew", "3 dys");
    await answer(page, "crew", "3 days");
    box = await openBox(page, "posts");
    await box.press("Enter");
    await box.waitFor({ state: "detached", timeout: 10000 });
    await idle(page);
    same(await quantityShown(page, "posts"), "1,200 nos.", "Enter on the size shown is no answer");
    await answer(page, "posts", "1,200 A1 sheets");
    same([await quantityShown(page, "crew"), await quantityShown(page, "posts")], ["3 days", "1,200 A1 sheets"], "the typed size is not shown");
    const answered = await pageText(page);
    assert(!answered.includes("Click its quantity and type"), "an answered question is still asked");
    await decideAll(page);
    await toOutput(page);
    for (const id of ["crew", "posts"]) await typeInOutput(page, id, "unit_price_override", "50");
    const rows = Object.fromEntries((await excelRows(page, "asked.xlsx")).map(([text, size]) => [text, size]));
    const quantityOf = (words) => Object.entries(rows).find(([text]) => text.includes(words))?.[1];
    same([quantityOf(CREW), quantityOf(POSTS)], ["3 days", "1200 A1 sheets"], "the Excel has another size");
    result.asked = { crew: quantityOf(CREW), posts: quantityOf(POSTS) };
    return page.evaluate(() => state.quoteSessionId);
  },

  // A size changed on Quote Basis empties Output, which then says so and what to press.
  async emptied(page) {
    await run.openPanel(page, "basis");
    await answer(page, "carpet", "40");
    await run.openPanel(page, "output");
    const output = await page.evaluate(() => [document.querySelector("#outputStatusPill").innerText, document.querySelector("#pricingEmptyState").innerText.replace(/\s+/g, " ").trim(),
      document.querySelector("#sideDownloadButton").title]);
    for (const text of output) holds(text, "Confirm Quot", "the emptied Output does not say what to press");
    assert(!output.join(" ").includes("No output rows yet"), "the emptied Output reads as one never made", output);
    await picture(page, "emptied");
    result.emptied = output;
  },

  // No price is asked for at any size typed, and the Excel has the last one.
  async later() {
    const page = await run.signedInPage({ operator: true, address: "198.51.100.84" });
    const LATER = "Price to be discussed";
    const cells = (lineId) => page.evaluate((id) => document.querySelector(`#pricingMatchesBody tr[data-output-row="${state.outputRows.findIndex((row) => row.source_basis_line_id === id)}"]`)
      .innerText.replace(/\s+/g, " "), lineId);
    const allLater = async (message) => {
      for (const id of ["crew", "posts"]) holds(await cells(id), LATER, message + ": " + id);
      same(await page.evaluate(() => outputRowsValid().errors), [], message);
    };
    await run.buildToBasis(page);
    await answer(page, "crew", "2 days");
    await answer(page, "posts", "1200 nos");
    await decideAll(page);
    await answer(page, "posts", "1300");
    await toOutput(page);
    await allLater("a size typed on Quote Basis asks for a price");
    await typeInOutput(page, "crew", "quantity", "4");
    await typeInOutput(page, "posts", "unit", "sets");
    await allLater("a size typed in Output asks for a price");
    await picture(page, "later");
    await run.openPanel(page, "basis");
    await toOutput(page);
    await allLater("Confirm again asks for a price");
    const rows = await excelRows(page, "later.xlsx");
    result.later = Object.fromEntries([["crew", CREW], ["posts", POSTS]].map(([id, words]) => [id, rows.find(([text]) => text.includes(words))?.slice(1)]));
    await page.context().close();
  },

  // Staff can tell the two buttons apart, and the price of the one they press is on Quote Basis, in Output and in the Excel.
  async oneName() {
    await run.setScenario(scenarioOf([lines[0], { id: "runner", section: "Synthetic Floors", text: "Woven floor runner, grey", quantity: 30, unit: "sqm", keyword: "runner-heavy" }]));
    const page = await run.signedInPage({ operator: true, address: "198.51.100.85" });
    await run.buildToBasis(page);
    const offers = page.locator('#basisReviewSurface li[data-basis-key="runner"] .basis-line-possible-match');
    const shown = (await offers.allInnerTexts()).map((text) => text.replace(/\s+/g, " ").trim());
    same(shown, ["Possible match: Woven floor runner, 24.00 SGD per sqm", "Possible match: Woven floor runner, 10.00 SGD per sqm"], "the two offers do not say what each costs");
    await picture(page, "one-name");
    await offers.nth(1).click();
    await idle(page);
    same(await offers.count(), 0, "the offers stay once one is picked");
    same(await page.evaluate(() => state.quoteBasisSections.flatMap((section) => section.lines).filter((line) => line.id === "runner")
      .map((line) => [line.pricing_keyword, Number(line.catalog_unit_price)])), [["runner-plain", 10]], "Quote Basis does not hold the picked item at its price");
    await toOutput(page);
    same(await page.evaluate(() => state.outputRows.filter((row) => row.source_basis_line_id === "runner").map((row) => effectiveOutputUnitPrice(row))), [10], "Output has another price");
    result.oneName = { shown, excel: (await excelRows(page, "one-name.xlsx")).find(([text]) => text.includes("runner")) };
    await page.context().close();
  },

  async earlierPage() {
    const page = await pageFromBeforeTheUpdate();
    await run.buildToBasis(page);
    const card = await pageText(page);
    for (const finding of [TWO_SIZES, NO_UNIT]) holds(card, finding, "a page opened before the update does not show the finding");
    await decideAll(page);
    const refused = page.waitForResponse((response) => response.request().method() === "POST" && response.status() === 409, { timeout: 60000 });
    await page.locator("#sideNextButton").click({ force: true });
    const body = await (await refused).json();
    same([body.reason_code, body.basis_undecided], ["quote_draft_stale", true], "the server gave another reason");
    await page.waitForFunction(() => !appIsBusy(), null, { timeout: 60000 });
    const quoteId = await page.evaluate(() => state.quoteSessionId);
    const saved = await (await page.request.get(run.server.baseUrl + "/api/quote-sessions/" + quoteId)).json();
    assert(!saved.quote_session?.draft_state?.basisConfirmed, "the refused Confirm was saved");
    result.earlierPage = { refused: body.reason_code };
    await page.context().close();
  },

  async copyWithoutProfile(sourceId) {
    const admin = await run.signedInPage({ address: "198.51.100.83" });
    await admin.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 30000 });
    await run.openDashboardQuote(admin, sourceId);
    await duplicate(admin, sourceId);
    holds(copyNotices.at(-1), "company profile is not in your list", "the admin is not told to choose a company profile");
    result.copyNotice = copyNotices.at(-1);
    await admin.context().close();
  },
};

try {
  await run.start(scenarioOf(lines), { storage: "sqlite", catalogueItems: RUNNERS });
  await run.seedDatabase();
  // Staff's own company profile, which only they can use.
  const staff = await run.signedInPage({ operator: true, address: "198.51.100.81" });
  const layout = await fs.readFile(path.join(run.dirs.profiles, "synthetic-exhibition-fixture-template", "quotation-layout.xlsx"));
  const own = await run.api(staff, "POST", "/api/settings/profiles", { operation: "create", id: "own-profile", label: "Own Profile", defaults: {},
    pack: { quotation_layout: { filename: "quotation-layout.xlsx", data_url: "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64," + layout.toString("base64") } } });
  assert(own.status === 200, "staff could not save their own profile", own);
  run.companyPreset = "company:" + own.body.profile.id;
  await staff.reload();
  const sourceId = await cases.asked(staff);
  await cases.earlierPage();
  await cases.copyWithoutProfile(sourceId);
  await cases.emptied(staff);
  await cases.later();
  await cases.oneName();
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
