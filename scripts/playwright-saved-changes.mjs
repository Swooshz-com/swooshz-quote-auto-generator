// A change on a saved quote reaches the server by itself (#209 row 30). Each case makes one change, presses nothing else,
// closes the tab, opens a new one and presses Modify: the change is there. The other parts are what that must not cost: a
// quote only opened sends nothing, a full minute's allowance or a failed save loses nothing, and nothing is sent under
// Confirm. Synthetic data, mocked AI reply, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { SavedChanges } from "./lib/saved-changes.mjs";

const run = new SyntheticQuoteRun("saved-changes");
const changes = new SavedChanges(run);
const { lines, output, dialog } = SavedChanges;
const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
const keyword = (section, text) => slug(section) + "-" + slug(text.replace(/^(?:sqm|nos\.|m length) /, ""));
const priced = (id, section, text, quantity, unit, tag = "Review") => ({ id, section, text, quantity, unit, tag, keyword: keyword(section, text) });
const FLOORS = "Synthetic Floors";
const GRAPHICS = "Synthetic Graphics";
const RENTALS = "Synthetic Rentals";
const BESPOKE = "Bespoke Works";
const FEE = "standard-project-management-fee";
const WASTE = "standard-waste-disposal";
const scenarioOf = (all) => ({ basis_chat_reply: true, raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [...new Set(all.map((line) => line.section))].map((title) => ({ id: slug(title), title,
    lines: all.filter((line) => line.section === title).map(({ id, tag, text, quantity, unit, keyword: key }) => (
      { id, tag, text, quantity, unit, confidence_pct: 95, pricing_keyword: key || "" })) })),
  line_items: all.filter((line) => !line.noRow).map(({ id, section, text, quantity, unit, keyword: key }) => (
    { source_basis_line_id: id, section, description: text, quantity, unit, pricing_keyword: key || "" })),
} });
// Items this alike leave the line with choices instead of a price.
const STOOLS = [1, 2, 3].map((n) => { const name = "lounge stool " + n + " inch"; return {
  category_order: 1, item_order: 100 + n, section: FLOORS, default_quantity: 1, default_quote_amount: 13 + n, internal_cost: 10,
  gst_multiplier: 1, markup_multiplier: 1.3, remarks: [name], extra_values: [], id: "synthetic-floors-lounge-stool-" + n, description: "nos. " + name,
  unit_hint: "nos", aliases: ["nos. " + name, name], sale_unit_price: 13 + n, match_terms: ["synthetic floors", name], object_families: [] }; });

const quoteIdOf = (page) => page.evaluate(() => state.quoteSessionId);
const section = (id, action) => async (page) => {
  await page.locator(`#basisReviewSurface [data-basis-section="${id}"][data-basis-section-action="${action}"]`).first().click();
};
const toOutput = async (page) => {
  await run.tickOpenLines(page);
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await changes.idle(page);
};
const typeOutput = async (page, id, field, value) => {
  const index = await page.evaluate((wanted) => state.outputRows.findIndex((row) => row.source_basis_line_id === wanted), id);
  assert(index >= 0, "no Output row", id);
  await page.locator(`tr[data-output-row="${index}"] [data-output-edit-field="${field}"]`).first().click();
  const editor = page.locator("[data-output-editor-field]").first();
  await editor.fill(value);
  await editor.press(field === "description" ? "Tab" : "Enter");
};
// A saved quote, opened from the Dashboard as staff open it.
const opened = async (all, options = {}) => {
  await run.start(scenarioOf(all), options);
  // Company profiles are saved in a database only.
  if (options.storage) await run.seedDatabase();
  const page = await run.signedInPage();
  changes.watch(page);
  await run.buildToBasis(page);
  return page;
};
const reopenHere = async (page, panel) => {
  const quoteId = await quoteIdOf(page);
  await changes.idle(page);
  await changes.toDashboard(page);
  await changes.modify(page, quoteId, panel);
  return quoteId;
};

// Ticks and X's on Quote Basis: one line, a standard row, a whole block.
async function ticks() {
  let page = await opened([
    priced("graphic", GRAPHICS, "sqm synthetic printed wall graphic", 4, "sqm"), priced("banner", GRAPHICS, "sqm synthetic hanging banner", 6, "sqm"),
    priced("carpet", FLOORS, "sqm synthetic carpet tile", 36, "sqm"), priced("deck", FLOORS, "sqm synthetic raised deck panel", 8, "sqm"),
    priced("chair", RENTALS, "nos. synthetic cafe chair", 4, "nos", "Include"),
    { id: "later", section: BESPOKE, text: "Reception counter with timber top", quantity: 2, unit: "nos", tag: "Confirm" },
    { id: "never", section: BESPOKE, text: "Storage room door with lock", quantity: 1, unit: "nos", tag: "Confirm" },
  ]);
  const quoteId = await reopenHere(page, "basis");
  const basis = (name, change, read) => changes.keeps(page, name, { quoteId, panel: "basis", change, read }).then((next) => { page = next; });
  await basis("tick on a priced line", (p) => run.tag(p, "graphic", "Include"), lines("graphic"));
  await basis("X on a priced line", (p) => run.tag(p, "banner", "Exclude"), lines("banner"));
  await basis("tick on a standard line", (p) => run.tag(p, FEE, "Include"), lines(FEE));
  await basis("X on a standard line", (p) => run.tag(p, WASTE, "Exclude"), lines(WASTE));
  await basis("tick on a whole block", section(slug(FLOORS), "Include"), lines("carpet", "deck"));
  await basis("X on a whole block", section(slug(FLOORS), "Exclude"), lines("carpet", "deck"));
  await basis("X on a price-later line never ticked", (p) => run.tag(p, "never", "Exclude"), lines("never"));
  await basis("tick on a price-later line", (p) => run.tag(p, "later", "Custom"), lines("later"));
  // Its X is saved by the step tab first, so that the tick is the only change.
  await run.tag(page, "chair", "Exclude");
  await run.openPanel(page, "images");
  await reopenHere(page, "basis");
  await basis("tick that brings back a priced line", (p) => run.tag(p, "chair", "Include"), lines("chair"));
}

// Sizes, a possible match, Re and Reset Draft on Quote Basis.
async function edits() {
  let page = await opened([
    { id: "podium", section: BESPOKE, text: "Podium with logo", quantity: 2, unit: "nos", tag: "Confirm" },
    { id: "unsized", section: GRAPHICS, text: "[ sqm synthetic hanging banner ]", quantity: "", unit: "", tag: "Confirm", noRow: true },
    { id: "stool", section: FLOORS, text: "Lounge stool for guests", quantity: 4, unit: "nos", tag: "Review" },
    { id: "door", section: BESPOKE, text: "Storage room door with lock", quantity: 1, unit: "nos", tag: "Confirm" },
    { id: "sign", section: BESPOKE, text: "Wall sign with company name", quantity: 1, unit: "nos", tag: "Confirm" },
    priced("chair", RENTALS, "nos. synthetic cafe chair", 4, "nos"), priced("table", RENTALS, "nos. synthetic round table", 2, "nos"),
  ], { catalogueItems: STOOLS });
  const quoteId = await reopenHere(page, "basis");
  const basis = (name, change, read) => changes.keeps(page, name, { quoteId, panel: "basis", change, read }).then((next) => { page = next; });
  await basis("a size typed on a line", (p) => changes.typeSize(p, "podium", "7"), lines("podium"));
  await basis("a size typed on a catalogue line that had none", async (p) => {
    await changes.typeSize(p, "unsized", "9");
    assert((await lines("unsized")(p))[0][5] === keyword(GRAPHICS, "sqm synthetic hanging banner"), "the catalogue size box was not used");
  }, lines("unsized"));
  await basis("a possible match chosen", async (p) => (await run.basisControl(p, "stool", '[data-basis-possible-match-index="0"]')).click(), lines("stool"));
  await basis("Re applied with a new size", (p) => changes.revise(p, "chair", "Make it 9", { text: "nos. synthetic cafe chair", quantity: 9 }), lines("chair"));
  await basis("Re applied with new words", (p) => changes.revise(p, "door", "Glass door", { text: "Storage room glass door with lock" }), lines("door"));
  await basis("Re applied with new words and Include", (p) => changes.revise(p, "sign", "Lit sign, include it",
    { text: "Lit wall sign with company name", tag: "Include" }), lines("sign"));
  await basis("Re applied with Exclude", (p) => changes.revise(p, "table", "Exclude this", { text: "nos. synthetic round table", tag: "Exclude" }), lines("table"));
  await changes.typeSize(page, "podium", "8");
  await run.openPanel(page, "images");
  await reopenHere(page, "basis");
  await basis("Reset Draft on Quote Basis", (p) => changes.resetDraft(p, "resetQuoteBasisButton"), lines());
}

// Output, and lines ticked back in whose price is not the catalogue's.
async function outputs() {
  let page = await opened([
    priced("carpet", FLOORS, "sqm synthetic carpet tile", 36, "sqm"), priced("chair", RENTALS, "nos. synthetic cafe chair", 4, "nos"),
    priced("table", RENTALS, "nos. synthetic round table", 2, "nos"),
  ]);
  await toOutput(page);
  await typeOutput(page, "chair", "unit_price_override", "41.5");
  await typeOutput(page, "table", "unit_price_override", "Included");
  const quoteId = await reopenHere(page, "output");
  const on = (panel, name, change, read) => changes.keeps(page, name, { quoteId, panel, change, read }).then((next) => { page = next; });
  await on("output", "a quantity typed in Output", (p) => typeOutput(p, "carpet", "quantity", "9"), output);
  await on("output", "Reset Draft on Output", (p) => changes.resetDraft(p, "resetOutputButton"), output);
  await typeOutput(page, "chair", "unit_price_override", "41.5");
  await typeOutput(page, "table", "unit_price_override", "Included");
  await changes.idle(page);
  await run.openPanel(page, "basis");
  await run.tag(page, "chair", "Exclude");
  await run.tag(page, "table", "Exclude");
  await reopenHere(page, "basis");
  await on("basis", "tick that brings back a line priced by hand", (p) => run.tag(p, "chair", "Include"), lines("chair"));
  await on("basis", "tick that brings back an Included line", (p) => run.tag(p, "table", "Include"), lines("table"));
}

const val = (...ids) => (page) => page.evaluate((wanted) => { syncRichTextSources(); return wanted.map((id) => {
  const element = document.getElementById(id);
  return String(element.value ?? element.innerText).trim();
}); }, ids);
const files = (page) => page.evaluate(() => state.images.map((image) => image.name));
const addFile = (name) => async (page) => {
  const count = (await files(page)).length;
  await page.locator("#imageInput").setInputFiles([{ name, mimeType: "image/png", buffer: await run.png(page, 300 + name.length, 200) }]);
  await page.waitForFunction((n) => state.images.length > n, count, { timeout: 15000 });
};

// Upload, Customer and Quote Company.
async function details() {
  let page = await opened([priced("carpet", FLOORS, "sqm synthetic carpet tile", 36, "sqm")], { storage: "sqlite" });
  await toOutput(page);
  const quoteId = await reopenHere(page, "images");
  const on = (panel, name, change, read) => changes.keeps(page, name, { quoteId, panel, change, read }).then((next) => { page = next; });
  await on("images", "a file added", addFile("second.png"), files);
  await on("images", "a file removed", (p) => p.locator("[data-remove-image]").last().click(), files);
  const terms = val("paymentTermsEditor", "headerDetailsEditor");
  await run.openPanel(page, "quote_company");
  await page.locator("#paymentTermsEditor").fill("Typed terms");
  await page.locator("#paymentTermsEditor").blur();
  // Save New makes a profile that holds these terms; loading it after other terms are typed brings them back.
  await on("quote_company", "a profile saved as new", async (p) => {
    await p.locator("#savePresetButton").click();
    await p.locator("#profileNameInput").fill("Kept Profile");
    await p.locator("#confirmProfileNameButton").click();
    await p.waitForFunction(() => !state.profileSaveBusy && state.companyProfiles.some((profile) => profile.label === "Kept Profile"), null, { timeout: 20000 });
  }, val("presetSelect"));
  await page.locator("#paymentTermsEditor").fill("Typed over");
  await page.locator("#paymentTermsEditor").blur();
  await on("quote_company", "a profile loaded", async (p) => {
    await p.locator("#presetSelect").selectOption({ label: "Kept Profile" });
    await p.locator("#loadPresetButton").click();
    await p.locator("#confirmProfileLoadButton").click();
    await p.locator("#profileLoadModal").waitFor({ state: "hidden", timeout: 15000 });
  }, terms);
  await on("quote_company", "a profile imported", async (p) => {
    const pack = await p.evaluate(() => { const profile = state.companyProfiles.find((entry) => entry.label === "Kept Profile");
      return JSON.stringify({ ...profile, id: "imported-profile", label: "Imported Profile", name: "Imported Profile", defaults: { ...profile.defaults, quote_text: { ...profile.defaults.quote_text, payment_terms: ["Imported terms"] }, rich_text: {} } }); });
    await importProfile(p, pack);
  }, terms);
  const inUse = await page.evaluate(() => state.selectedPresetValue);
  await on("quote_company", "the profile in use deleted", async (p) => {
    await p.locator("#profileActionsMenuButton").click();
    await p.locator("#deletePresetButton").click();
    await p.locator("#confirmProfileDeleteButton").click();
    await p.locator("#profileDeleteModal").waitFor({ state: "hidden", timeout: 20000 });
  }, (p) => p.evaluate((name) => state.selectedPresetValue === name, inUse));
  await on("customer", "a Customer box typed", async (p) => { await p.locator("#showName").fill("Other Show"); await p.locator("#showName").blur(); }, val("showName"));
}
const importProfile = async (page, text) => {
  await page.locator("#importPresetFile").setInputFiles({ name: "profile.json", mimeType: "application/json", buffer: Buffer.from(text) });
  await page.locator("#confirmProfileNameButton").waitFor({ state: "visible", timeout: 15000 });
  await page.locator("#confirmProfileNameButton").click();
  await page.waitForFunction(() => !state.profileSaveBusy && elements.profileNameModal.hidden, null, { timeout: 20000 });
};

// Reset Draft on Customer and Upload clears that step only, and an emptied quote is a change too.
async function resets() {
  let page = await opened([priced("carpet", FLOORS, "sqm synthetic carpet tile", 36, "sqm")]);
  await toOutput(page);
  const quoteId = await reopenHere(page, "customer");
  const on = (panel, name, change, read) => changes.keeps(page, name, { quoteId, panel, change, read }).then((next) => { page = next; });
  const whole = (page) => page.evaluate(() => [elements.clientName.value, elements.showName.value, state.images.length, state.quoteBasisSections.length]);
  await on("customer", "Reset Draft on Customer", (p) => changes.resetDraft(p, "clearCustomerButton"), whole);
  await on("images", "Reset Draft on Upload", (p) => changes.resetDraft(p, "resetImagesButton"), whole);
}

// A quote reopened, emptied and left by the Dashboard at once.
async function emptied() {
  let page = await opened([priced("carpet", FLOORS, "sqm synthetic carpet tile", 36, "sqm")]);
  const quoteId = await reopenHere(page, "images");
  await changes.resetDraft(page, "resetImagesButton");
  await changes.toDashboard(page);
  await changes.modify(page, quoteId, "images");
  assert((await files(page)).length === 0, "the files came back after Reset Draft and the Dashboard", await files(page));
}

// An answer typed in the question form, before Generate final Quote Basis.
async function answers() {
  await run.start(scenarioOf([priced("carpet", FLOORS, "sqm synthetic carpet tile", 36, "sqm")]));
  let page = await run.signedInPage();
  await run.buildToBasis(page, { startAnalysis: false });
  // The analysis only asks: its answer reaches the page with these questions and no lines.
  const questions = [
    { id: "tables", question: "How many tables?", reason: "The render shows some.", answer_type: "number", answer: "", status: "open" },
    { id: "finish", question: "Which finish?", reason: "It changes the price.", choices: ["Matt", "Gloss"], answer: "", status: "open" },
  ];
  const JOB = /\/api\/jobs\/[^/]+$/;
  await page.route(JOB, async (route) => {
    const job = await (await route.fetch()).json();
    if (job.result) job.result = { ...job.result, blocking_clarification_questions: questions, quote_basis_sections: [], line_items: [] };
    return route.fulfill({ json: job });
  });
  await page.locator("#analysisConfirmStartButton").click();
  await page.locator("[data-clarification-index]").first().waitFor({ state: "visible", timeout: 60000 });
  await changes.idle(page);
  await page.unroute(JOB);
  const quoteId = await reopenHere(page, "basis");
  const read = (p) => p.locator("[data-clarification-index]").evaluateAll((boxes) => boxes.map((box) => box.value));
  page = await changes.keeps(page, "an answer typed in the questions", { quoteId, panel: "basis", read,
    change: async (p) => { await p.locator('[data-clarification-index="0"]').fill("4"); await p.locator('[data-clarification-index="1"]').selectOption("Gloss"); } });
}

const LINE_ROUTE = "**/api/quote-sessions/line-decisions";
const requests = (page) => {
  const sent = [];
  page.on("request", (request) => {
    const route = new URL(request.url()).pathname;
    if (request.method() === "POST" && /^\/api\/(quote-sessions|line-items|jobs)/.test(route)) sent.push({ route, at: Date.now(), body: request.postDataJSON() });
  });
  return sent;
};
const savesIn = (sent) => sent.filter(({ route }) => SavedChanges.SAVE_ROUTES.includes(route));
const savedTags = async (quoteId, ...ids) => {
  const saved = (await run.record(quoteId)).draft_state.quoteBasisSections.flatMap((entry) => entry.lines);
  return Object.fromEntries(saved.filter((line) => ids.includes(line.id)).map((line) => [line.id, line.tag]));
};
const same = (actual, expected, what) => assert(JSON.stringify(actual) === JSON.stringify(expected), what, { actual, expected });
const priceList = Array.from({ length: 40 }, (_, index) => priced("line-" + String(index).padStart(2, "0"), FLOORS, "sqm synthetic carpet tile", index + 1, "sqm"));

// A save the server refuses. Every change still arrives, and staff are told at most once.
async function refusals() {
  const page = await opened(priceList.slice(0, 9));
  const quoteId = await reopenHere(page, "basis");
  const sent = requests(page);
  const answerNext = (handler) => page.route(LINE_ROUTE, handler, { times: 1 });
  const close = async () => { await page.locator("#excelGeneratingCloseButton").click(); same(await dialog(page), "", "the dialog did not close"); };
  const quiet = async (ms) => { const before = sent.length; await page.waitForTimeout(ms); same(savesIn(sent.slice(before)).length, 0, "a refused save was sent again by itself"); };

  // Too many saves: nothing is said, and it goes once more after the wait with what was ticked meanwhile.
  await answerNext((route) => route.fulfill({ status: 429, json: { status: "failed", errors: ["Too many requests. Please try again later."] } }));
  const refused = page.waitForResponse(LINE_ROUTE, { timeout: 10000 });
  await run.tag(page, "line-00", "Include");
  await refused;
  const at = Date.now();
  await run.tag(page, "line-01", "Include");
  await page.waitForTimeout(8000);
  same([savesIn(sent).length, await dialog(page)], [1, ""], "a full minute was not waited for quietly");
  await page.waitForFunction(() => !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
  const retried = savesIn(sent).slice(1);
  same(retried.map(({ route, body }) => [route, body.lines.map((line) => line.id).sort()]), [["/api/quote-sessions/line-decisions", ["line-00", "line-01"]]],
    "the waiting ticks did not go together as one line save");
  assert(retried[0].at - at > 15000, "the save was sent again too soon", retried[0].at - at);
  same(await savedTags(quoteId, "line-00", "line-01"), { "line-00": "Include", "line-01": "Include" }, "the waiting ticks did not arrive");

  // A server error: said at once, not sent again by itself, said once however often it is refused; the next tick takes all.
  for (const [index, line] of ["line-02", "line-03"].entries()) {
    await answerNext((route) => route.fulfill({ status: 500, json: { status: "failed", errors: ["Synthetic server error."] } }));
    await run.tag(page, line, "Include");
    await page.waitForTimeout(4000);
    const said = await dialog(page);
    assert(index ? said === "" : said.startsWith("Quote not saved: Quote could not be saved."), "a failed save is not said once", { index, said });
    if (!index) await close();
  }
  await quiet(4000);
  await run.tag(page, "line-04", "Include");
  await changes.idle(page);
  same(await savedTags(quoteId, "line-02", "line-03", "line-04"), { "line-02": "Include", "line-03": "Include", "line-04": "Include" },
    "a tick after a failed save did not take the failed ones along");

  // The connection is lost on the way out: the same.
  await answerNext((route) => route.abort());
  await run.tag(page, "line-05", "Include");
  await page.waitForTimeout(4000);
  assert((await dialog(page)).startsWith("Quote not saved: The connection was interrupted, so this page cannot tell whether your last change was saved."), "a lost connection is not said", await dialog(page));
  await close();
  await run.openPanel(page, "images");
  await changes.idle(page);
  same(await savedTags(quoteId, "line-05"), { "line-05": "Include" }, "the next step did not save the tick");
  await run.openPanel(page, "basis");

  // The server saved and only its answer is lost: never sent again by itself, so staff read no one else's change.
  await answerNext(async (route) => { await route.fetch(); await route.abort(); });
  await run.tag(page, "line-06", "Include");
  await page.waitForTimeout(4000);
  assert((await dialog(page)).startsWith("Quote not saved: The connection was interrupted, so this page cannot tell whether your last change was saved."), "a lost answer is not said", await dialog(page));
  same(await savedTags(quoteId, "line-06"), { "line-06": "Include" }, "the server did not hold the tick");
  await quiet(4000);
}

// "Quote not saved" while another box is open (#209 row 52): it waits, and is shown with the focus once the last box is
// closed. With no other box it leaves the keyboard where staff type (row 69). Every fault is listed, so one run names them all.
async function boxes() {
  const page = await opened(priceList.slice(0, 1));
  await toOutput(page);
  await reopenHere(page, "quote_company");
  const wrong = [];
  const check = (actual, expected, what) => { if (JSON.stringify(actual) !== JSON.stringify(expected)) wrong.push({ what, actual, expected }); };
  // The boxes on screen, whether "Quote not saved" is one of them, and whether it has the focus.
  const screen = () => page.evaluate(() => ({ boxes: [...document.querySelectorAll(".modal-overlay")].filter((box) => box.getClientRects().length)
    .map((box) => (box === elements.excelGeneratingModal ? elements.excelGeneratingTitle.textContent.trim() : box.id)),
  focused: elements.excelGeneratingModal.contains(document.activeElement) }));
  const only = (box, focused = false) => ({ boxes: box ? [box] : [], focused });
  const notSaved = only("Quote not saved", true);
  const settled = () => page.waitForTimeout(150);
  const press = async (key) => { await page.keyboard.press(key); await settled(); };
  let typed = 0;
  // Staff type in a Quote Company box, and open another box before the save is answered.
  const change = async (answer, openBox = async () => {}) => {
    let release;
    const held = new Promise((resolve) => { release = resolve; });
    // This part types faster than staff do; its own saves would wait for their turn.
    await page.evaluate(() => { quoteSavePace.times = []; });
    await page.route("**/api/quote-sessions", async (route) => {
      await held;
      return route.fulfill(answer);
    }, { times: 1 });
    const asked = page.waitForRequest((request) => request.method() === "POST" && request.url().endsWith("/api/quote-sessions"), { timeout: 10000 });
    typed += 1;
    await page.locator("#companyTitleEditor").fill("Synthetic Title " + typed);
    await openBox();
    await asked;
    release();
    await changes.idle(page);
    await settled();
  };
  const failed = { status: 500, json: { status: "failed", errors: ["Synthetic server error."] } };
  const nameBox = async () => {
    await page.locator("#savePresetButton").click();
    await page.locator("#profileNameInput").waitFor({ state: "visible", timeout: 5000 });
  };
  // Back to a page with no box, everything saved.
  const tidy = async () => {
    await page.evaluate(() => { hideProfileNameModal(); hideExcelGeneratingModal(); });
    await settled();
    await page.evaluate(() => { hideExcelGeneratingModal(); quoteSavePace.times = []; keepQuoteChange({ delay: 0 }); });
    await changes.idle(page);
  };

  // The box staff meet most: saving the company as a profile.
  await change(failed, nameBox);
  check(await screen(), only("profileNameModal"), "a save refused beside the name box");
  await press("Escape");
  check(await screen(), notSaved, "after the first Esc");
  assert(wrong.length || (await dialog(page)).startsWith("Quote not saved: Quote could not be saved."), "other words", await dialog(page));
  await press("Escape");
  check(await screen(), only(""), "after the second Esc");
  await tidy();

  // Two boxes, one over the other.
  await change(failed, async () => {
    await nameBox();
    await page.evaluate(() => { state.profileOverwriteConfirmLabel = "Synthetic"; state.profileOverwriteConfirmOptions = {}; renderProfileOverwriteModal(); });
  });
  await press("Escape");
  check(await screen(), only("profileNameModal"), "two boxes, one Esc");
  await press("Escape");
  check(await screen(), notSaved, "two boxes, two Esc");
  await tidy();

  // Every other box of the page, closed the way the page closes it.
  const closers = {
    profileOverwriteModal: "hideProfileOverwriteModal()", profileLoadModal: "hideProfileLoadModal({ focusButton: true })", profileDeleteModal: "hideProfileDeleteModal()",
    pricingReferenceTableOverlay: "closePricingReferenceTableOverlay()", pricingReferenceModal: "closePricingReferenceModal()", qtDeleteModal: "quoteTemplatesSettings.closeDelete()",
    quoteDependencyConfirmModal: "hideQuoteDependencyConfirmModal({ focusButton: true })", outputDeleteModal: "hideOutputDeleteModal()",
    quoteSessionDeleteModal: "hideQuoteSessionDeleteModal()", analysisConfirmModal: "closeAnalysisConfirmModal()", resetDraftConfirmModal: "resetDraftConfirm.cancel()",
    feedbackModal: "hideFeedbackModal()", dashboardLoadingModal: "setDashboardLoadingState(false)",
  };
  const known = [...Object.keys(closers), "profileNameModal", "excelGeneratingModal"].sort();
  check(await page.evaluate(() => [...document.querySelectorAll(".modal-overlay")].map((box) => box.id).sort()), known, "a box this check does not know");
  for (const [id, close] of Object.entries(closers)) {
    await change(failed, () => page.evaluate((box) => {
      document.activeElement.blur(); // A box takes the keyboard.
      if (box === "resetDraftConfirmModal") resetDraftConfirm.open({}, null, {});
      document.getElementById(box).hidden = false;
      document.getElementById(box).classList.add("is-open");
    }, id));
    check((await screen()).boxes, [id], "a save refused beside " + id);
    await page.evaluate((code) => { (0, eval)(code); }, close);
    await settled();
    check(await screen(), notSaved, "after closing " + id);
    await tidy();
  }

  // No longer true, or about another view, by the time the box is closed.
  await change(failed, nameBox);
  await page.evaluate(() => { quoteSavePace.times = []; keepQuoteChange(); });
  await changes.idle(page);
  await press("Escape");
  check(await screen(), only(""), "a later save went through");
  await tidy();
  await change(failed, nameBox);
  await page.evaluate(() => { hideProfileNameModal(); showDashboard({ load: false }); });
  await settled();
  check((await screen()).boxes, [], "the Dashboard is on screen by then");
  await page.evaluate(() => showQuoteFlow());
  await tidy();

  // The other way round: a box that opens over the message is closed first.
  await change(failed);
  check(await screen(), only("Quote not saved"), "no other box");
  check(await page.evaluate(() => document.activeElement?.id), "companyTitleEditor", "no other box: the keyboard stays where staff type");
  await page.evaluate(() => { state.profileNameMode = "save"; renderProfileNameModal(); });
  await press("Escape");
  check((await screen()).boxes, ["Quote not saved"], "a box opened over the message, one Esc");
  await tidy();

  // Another tab saved the quote first: the same, with the two ways out.
  await change({ status: 409, json: { status: "conflict", reason_code: "quote_draft_stale", errors: ["Synthetic conflict."] } }, nameBox);
  check((await screen()).boxes, ["profileNameModal"], "changed elsewhere, beside the name box");
  await press("Escape");
  check(await screen(), notSaved, "changed elsewhere, after Esc");
  check(await page.evaluate(() => document.activeElement?.id), "saveAsNewQuoteButton", "changed elsewhere, the focus");
  await page.locator("#reopenQuoteButton").click();
  await changes.idle(page);
  await page.locator('button[data-side-panel="quote_company"]').click();
  await changes.idle(page);

  // Several messages wait: a save that goes through ends only the ones about a save, and a later one takes no place.
  await nameBox();
  await page.evaluate(() => {
    showQuoteNotSavedModal("Synthetic refusal.");
    showQuoteNotSavedModal("Synthetic message one.", "Quote not saved", { isTrue: () => true });
    showQuoteNotSavedModal("Synthetic message that ends.", "Quote not saved", { isTrue: () => !window.syntheticEnd });
    showQuoteNotSavedModal("Synthetic message one.", "Quote not saved", { isTrue: () => true });
    window.syntheticEnd = true;
    quoteSavePace.times = [];
    keepQuoteChange({ delay: 0 });
  });
  await changes.idle(page);
  await settled();
  check(await screen(), only("profileNameModal"), "messages waiting beside the name box");
  await change({ status: 409, json: { status: "conflict", reason_code: "quote_draft_stale", errors: ["Synthetic conflict."] } });
  const said = [];
  for (let turn = 0; turn < 4; turn += 1) {
    await press("Escape");
    said.push(await page.evaluate(() => (elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingMessage.textContent.trim().split(".")[0])));
  }
  check(said, ["Synthetic message one", "This quote changed in another tab or session", "", ""], "the messages that waited, one after another");
  assert(!wrong.length, wrong.length + " faults", wrong);
}

// One person ticking through a quote, a line a second: every tick arrives and the minute's allowance is never used up.
async function pace() {
  const page = await opened(priceList);
  const quoteId = await reopenHere(page, "basis");
  changes.saves.length = 0;
  for (const { id } of priceList) {
    const next = Date.now() + 1000;
    await run.tag(page, id, "Include");
    await page.waitForTimeout(Math.max(0, next - Date.now()));
  }
  await changes.idle(page);
  const ids = priceList.map((line) => line.id);
  same(await savedTags(quoteId, ...ids), Object.fromEntries(ids.map((id) => [id, "Include"])), "a tick did not arrive");
  same(changes.saves.filter((save) => save.status !== 200 || !save.route.endsWith("line-decisions")).length, 0, "a save was refused or sent the whole quote");
  assert(changes.saves.length <= 24, "too many saves for one minute", changes.saves.length);
  same(await dialog(page), "", "staff were told something");
}

// A few sizes, each typed as the one before it is saved, do not wait for each other. Then one quick person types a new size
// in line after line and goes back to the Dashboard: every size arrives, no save is refused and the page leaves at once.
async function sizes() {
  const typed = priceList.slice(0, 34).map((line) => ({ ...line, tag: "Include" }));
  const page = await opened(typed);
  const quoteId = await reopenHere(page, "basis");
  const waited = [];
  for (const { id } of typed.slice(0, 3)) {
    await changes.typeSize(page, id, "99");
    const typedAt = Date.now();
    await changes.idle(page);
    waited.push(Date.now() - typedAt);
  }
  assert(Math.max(...waited) < 2000, "a size waited for the save before it", waited);
  const started = Date.now();
  for (const [index, { id }] of typed.entries()) {
    const next = Date.now() + 1700;
    await changes.typeSize(page, id, String(101 + index));
    await page.waitForTimeout(Math.max(0, next - Date.now()));
  }
  const tookMs = Date.now() - started;
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => !appIsBusy() && (state.activeAppView === "dashboard" || !elements.excelGeneratingModal.hidden), null, { timeout: 30000 });
  same([await page.evaluate(() => state.activeAppView), await dialog(page)], ["dashboard", ""], "the page did not leave at once");
  const wanted = Object.fromEntries(typed.map(({ id }, index) => [id, String(101 + index)]));
  const saved = (await run.record(quoteId)).draft_state.quoteBasisSections.flatMap((entry) => entry.lines);
  same(Object.fromEntries(saved.filter(({ id }) => wanted[id]).map((line) => [line.id, String(line.quantity)])), wanted, "a size did not arrive");
  same(changes.saves.filter(({ status }) => status !== 200).length, 0, "a save was refused");
  assert(tookMs < 75000, "the sizes were typed too slowly to reach the limit", tookMs);
}

// Nothing staff changed, nothing sent.
async function quiet() {
  await run.start(scenarioOf([priced("carpet", FLOORS, "sqm synthetic carpet tile", 36, "sqm", "Include")]), { storage: "sqlite" });
  await run.seedDatabase();
  const staff = await run.signedInPage({ operator: true });
  await run.buildToBasis(staff);
  await run.tag(staff, "carpet", "Include");
  await changes.idle(staff);
  const quoteId = await quoteIdOf(staff);
  await changes.toDashboard(staff);
  const sent = requests(staff);
  const nothing = async (page, list, what) => { await page.waitForTimeout(3500); same(savesIn(list).map(({ route }) => route), [], what); };
  await changes.modify(staff, quoteId, "basis");
  await nothing(staff, sent, "opening a quote saved it");
  await run.tag(staff, "carpet", "Include");
  await nothing(staff, sent, "a tick on a ticked line saved the quote");
  // An admin reads it: view only.
  const admin = await run.signedInPage();
  const adminSent = requests(admin);
  await admin.evaluate(() => loadQuoteDashboard());
  await run.openDashboardQuote(admin, quoteId);
  await admin.waitForFunction(() => state.quoteViewOnly && !appIsBusy(), null, { timeout: 30000 });
  await run.openPanel(admin, "basis");
  await admin.evaluate(() => keepQuoteChange());
  await nothing(admin, adminSent, "a quote opened only to read was saved");
  await changes.toDashboard(admin);
  // A new quote is not saved before Start Analysis is pressed on Upload.
  await admin.locator("#newQuoteButton").click();
  await addFile("first.png")(admin);
  await admin.locator("[data-remove-image]").last().click();
  await nothing(admin, adminSent, "a quote never saved was sent");
}

// Confirm fills sizes nobody typed, which are changes too: none is sent while it runs. Nor under Re.
async function busy() {
  const page = await opened([
    { id: "unsized", section: GRAPHICS, text: "[ sqm synthetic hanging banner ]", quantity: "", unit: "", tag: "Include", noRow: true },
    { id: "plinth", section: BESPOKE, text: "Mirrored plinth with trim", quantity: "", unit: "", tag: "Confirm" },
    priced("carpet", FLOORS, "sqm synthetic carpet tile", 36, "sqm"), priced("deck", FLOORS, "sqm synthetic raised deck panel", 8, "sqm"),
    priced("chair", RENTALS, "nos. synthetic cafe chair", 4, "nos"),
  ]);
  const quoteId = await reopenHere(page, "basis");
  const sent = requests(page);
  // Two ticks, then Re before the second one is sent: it waits for Re's answer.
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  await page.route("**/api/jobs", async (route) => { await held; await route.continue(); }, { times: 1 });
  await run.tag(page, "carpet", "Include");
  await changes.idle(page);
  // As after many saves in this minute, so the next one waits a few seconds.
  await page.evaluate(() => { while (!quoteSavePace.waitMs()) quoteSavePace.sent(); });
  await run.tag(page, "deck", "Include");
  const applied = changes.revise(page, "chair", "Make it 9", { text: "nos. synthetic cafe chair", quantity: 9 });
  await page.waitForFunction(() => Boolean(state.basisChat.busyOwnerId), null, { timeout: 10000 });
  await page.waitForTimeout(4000);
  same(savesIn(sent).length, 1, "the quote was saved while Re was running");
  release();
  await applied;
  await changes.idle(page);
  same(await savedTags(quoteId, "carpet", "deck"), { carpet: "Include", deck: "Include" }, "a tick made before Re did not arrive");

  // Confirm with slow answers from the server. Its own requests are the price request and, at the end, the finished quote.
  await run.tickOpenLines(page);
  await changes.idle(page);
  sent.length = 0;
  let answeredAt = 0;
  await page.route(/\/api\/(quote-sessions\/pricing-selections|line-items\/normalize)$/, async (route) => {
    const response = await route.fetch();
    await new Promise((resolve) => setTimeout(resolve, 3000));
    answeredAt = Date.now();
    await route.fulfill({ response });
  });
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await changes.idle(page);
  const early = savesIn(sent).filter((save) => save.at < answeredAt);
  assert(answeredAt && !early.length, "a save was sent while Confirm was running", early.map(({ route }) => route));
  same(await dialog(page), "", "Confirm said something");
  const rows = Object.fromEntries((await output(page)).map(([id, , , quantity, , , price]) => [id, [quantity, price]]));
  same([rows.unsized, rows.carpet], [["1", 21.6], ["36", 14.4]], "Confirm did not price the sizes it filled");

  // A tick whose save fails while Confirm runs: Confirm's own save holds it, so nothing is said.
  await run.openPanel(page, "basis");
  await page.route(LINE_ROUTE, async (route) => { await new Promise((resolve) => setTimeout(resolve, 1500)); await route.fulfill({ status: 500, json: { status: "failed" } }); }, { times: 1 });
  const failing = page.waitForRequest(LINE_ROUTE, { timeout: 10000 });
  await run.tag(page, "deck", "Exclude");
  await failing;
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await changes.idle(page);
  same([await dialog(page), await savedTags(quoteId, "deck")], ["", { deck: "Exclude" }], "a failed save under Confirm was lost or said over it");

  // X, wait, tick, wait, Confirm: the line has its price again.
  await run.openPanel(page, "basis");
  await run.tag(page, "carpet", "Exclude");
  await changes.idle(page);
  await run.tag(page, "carpet", "Include");
  await changes.idle(page);
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await changes.idle(page);
  same((await output(page)).find(([id]) => id === "carpet")?.at(-1), 14.4, "a corrected X did not get its price back");
}

// The same with no price to ask for: Confirm then only has the rows worked out.
async function busyRows() {
  const page = await opened([
    { id: "plinth", section: BESPOKE, text: "Mirrored plinth with trim", quantity: "", unit: "", tag: "Confirm" },
    { id: "arch", section: BESPOKE, text: "Bamboo archway with inlay", quantity: 2, unit: "nos", tag: "Confirm" },
  ]);
  await reopenHere(page, "basis");
  await run.tickOpenLines(page);
  await run.tag(page, "arch", "Custom");
  await changes.idle(page);
  const sent = requests(page);
  let answeredAt = 0;
  await page.route("**/api/line-items/normalize", async (route) => {
    const response = await route.fetch();
    await new Promise((resolve) => setTimeout(resolve, 3000));
    answeredAt = Date.now();
    await route.fulfill({ response });
  });
  assert(await page.evaluate(() => basisLineNeedsQuantity(state.quoteBasisSections.flatMap((entry) => entry.lines).find((line) => line.id === "plinth"))),
    "the line has a size before Confirm");
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await changes.idle(page);
  const early = savesIn(sent).filter((save) => save.at < answeredAt);
  assert(answeredAt && !early.length, "a save was sent while Confirm was running", { answeredAt, early: early.map(({ route }) => route) });
  same((await output(page)).find(([id]) => id === "plinth")?.[3], "1", "Confirm did not fill the size");
}

// An X and Confirm at once: Confirm's own save holds the X, so nothing is sent after it. When the answer to that save
// is lost, a save after it would read as someone else's change.
async function confirmAtOnce() {
  const page = await opened(priceList.slice(0, 2));
  const quoteId = await reopenHere(page, "basis");
  await run.tag(page, "line-00", "Include");
  await run.tickOpenLines(page);
  await changes.idle(page);
  const sent = requests(page);
  const confirmAfterX = async (line, lostAnswer = false) => {
    await run.openPanel(page, "basis");
    await changes.idle(page);
    sent.length = 0;
    if (lostAnswer) await page.route("**/api/quote-sessions", async (route) => { await route.fetch(); await route.abort(); }, { times: 1 });
    await run.tag(page, line, "Exclude");
    assert(await page.evaluate(() => Boolean(quoteSessionDraftSaveTimer)), "the X was not waiting when Confirm was pressed");
    await run.confirm(page, { goOn: false });
    await page.locator("#customerDetailsPanel").waitFor({ state: "visible", timeout: 60000 });
    await page.waitForTimeout(4000);
    return savesIn(sent).map(({ route }) => route);
  };
  same(await confirmAfterX("line-01"), ["/api/quote-sessions"], "an X and Confirm at once saved the quote more than once");
  same([await dialog(page), await savedTags(quoteId, "line-01")], ["", { "line-01": "Exclude" }], "Confirm did not save the X before it");
  same(await confirmAfterX("line-00", true), ["/api/quote-sessions"], "a save whose answer was lost was sent again by itself");
  assert((await dialog(page)).startsWith("Quote not saved: The connection was interrupted, so this page cannot tell whether your last change was saved."), "a lost answer is not said", await dialog(page));
}

// The limit refuses the save of a Confirm: its Output still reaches the server, by itself after the wait. Before it did, a
// quote opened elsewhere was the one from before the Confirm (#445).
async function confirmRefused() {
  const page = await opened(priceList.slice(0, 2));
  const quoteId = await reopenHere(page, "basis");
  await run.tickOpenLines(page);
  await changes.idle(page);
  const refused = [];
  await page.route("**/api/quote-sessions", async (route) => {
    if (refused.length || !route.request().postDataJSON()?.draft_state?.basisConfirmed) return route.fallback();
    refused.push(Date.now());
    return route.fulfill({ status: 429, json: { status: "failed", errors: ["Too many requests. Please try again later."] } });
  });
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await changes.idle(page);
  const { basisConfirmed, outputRows } = (await run.record(quoteId)).draft_state;
  same([refused.length, basisConfirmed, outputRows.length, await dialog(page)], [1, true, await page.evaluate(() => state.outputRows.length), ""],
    "a Confirm whose save the limit refused did not reach the server");
}

// A line save and a step tab at once, then a refresh after someone else saved: the page and the server still agree.
async function refreshes() {
  let page = await opened([priced("carpet", FLOORS, "sqm synthetic carpet tile", 36, "sqm"), priced("deck", FLOORS, "sqm synthetic raised deck panel", 8, "sqm")]);
  await toOutput(page);
  const quoteId = await reopenHere(page, "basis");
  const other = await run.signedInPage({ address: "198.51.100.7" });
  let terms = 0;
  const elsewhere = async () => {
    await changes.toDashboard(other);
    await other.evaluate(() => loadQuoteDashboard());
    await other.waitForFunction(() => !appIsBusy(), null, { timeout: 30000 });
    await changes.modify(other, quoteId, "quote_company");
    await other.locator("#paymentTermsEditor").fill("Terms " + (terms += 1));
    await other.locator("#paymentTermsEditor").blur();
    await changes.idle(other);
    await page.reload();
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 30000 });
    await changes.idle(page);
    same([await dialog(page), ...await val("paymentTermsEditor")(page)], ["", "Terms " + terms], "a refresh did not take the newer quote quietly");
  };
  // One save for a tick and the step tab pressed at once.
  const sent = requests(page);
  await run.tag(page, "carpet", "Exclude");
  await run.openPanel(page, "quote_company");
  await page.waitForTimeout(3500);
  same(savesIn(sent).map(({ route }) => route), ["/api/quote-sessions"], "a tick and a step tab at once saved the quote more than once");
  await elsewhere();
  // A size and a tick on another line at once go as one save of the whole quote.
  await run.openPanel(page, "basis");
  await changes.idle(page);
  sent.length = 0;
  await changes.typeSize(page, "carpet", "35");
  await run.tag(page, "deck", "Include");
  await changes.idle(page);
  same(savesIn(sent).map(({ route }) => route), ["/api/quote-sessions"], "a size and a tick at once were not one save of the whole quote");
  await run.tag(page, FEE, "Exclude");
  await changes.idle(page);
  same((await run.record(quoteId)).draft_state.standardServiceRows[FEE], "Exclude", "the server does not hold the standard row's decision");
  await elsewhere();
  // A cell typed in while the tick before it is saved keeps what is typed.
  await run.openPanel(page, "basis");
  await run.tag(page, "deck", "Exclude");
  await run.openPanel(page, "output");
  const index = await page.evaluate(() => state.outputRows.findIndex((row) => row.source_basis_line_id === "deck"));
  await page.locator(`tr[data-output-row="${index}"] [data-output-edit-field="quantity"]`).first().click();
  const editor = page.locator("[data-output-editor-field]").first();
  await editor.fill("77");
  await page.waitForTimeout(3500);
  await editor.press("Enter");
  await changes.idle(page);
  same((await output(page)).find(([id]) => id === "deck")?.[3], "77", "what was typed in Output is gone");
}

// A tick the server never got, then a refresh: the page still shows it and the server gets it without another change, so
// the next tick is sent alone, as it is after a refresh with everything saved.
async function unsentRefresh() {
  let page = await opened(priceList.slice(0, 6));
  const quoteId = await reopenHere(page, "basis");
  const tagsShown = (...ids) => page.evaluate((wanted) => Object.fromEntries(state.quoteBasisSections.flatMap((entry) => entry.lines)
    .filter((line) => wanted.includes(line.id)).map((line) => [line.id, normalizeBasisTag(line.tag)])), ids);
  const refreshThenTick = async (unsent, next, what, { saved = false } = {}) => {
    changes.saves.length = 0;
    await page.reload();
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 30000 });
    await changes.idle(page);
    same([await dialog(page), await tagsShown(unsent, next)], ["", { [unsent]: "Include", [next]: "Confirm" }], what + ": the page after the refresh");
    same(await savedTags(quoteId, unsent), { [unsent]: "Include" }, what + ": the server after the refresh");
    if (saved) same(changes.saves.length, 0, what + ": a refresh with nothing to save sent a save");
    changes.saves.length = 0;
    await run.tag(page, next, "Include");
    await page.waitForTimeout(1500);
    await changes.idle(page);
    same(await dialog(page), "", what + ": staff were told something");
    const sentTo = changes.saves.map(({ route, status }) => [route, status]);
    page = await changes.inNewTab(page, quoteId, "basis");
    const both = { [unsent]: "Include", [next]: "Include" };
    same([await savedTags(quoteId, unsent, next), await tagsShown(unsent, next)], [both, both], what + ": a tick is not in the quote after the tab closed");
    same(sentTo, [["/api/quote-sessions/line-decisions", 200]], what + ": the saves sent");
  };

  await page.route(LINE_ROUTE, (route) => route.fulfill({ status: 500, json: { status: "failed", errors: ["Synthetic server error."] } }), { times: 1 });
  await run.tag(page, "line-00", "Include");
  await page.locator("#excelGeneratingCloseButton").click();
  await refreshThenTick("line-00", "line-01", "a tick refused by a server error");

  // As after many saves in this minute, so the next one waits a few seconds.
  await page.evaluate(() => { while (!quoteSavePace.waitMs()) quoteSavePace.sent(); });
  await run.tag(page, "line-02", "Include");
  assert(await page.evaluate(() => Boolean(quoteSessionDraftSaveTimer)), "the tick was not waiting when the page was refreshed");
  await refreshThenTick("line-02", "line-03", "a tick waiting for its turn");

  await run.tag(page, "line-04", "Include");
  await changes.idle(page);
  await refreshThenTick("line-04", "line-05", "a saved tick", { saved: true });
}

// 450 lines: a block tick is over what one line save takes, a single tick is not.
async function long() {
  const many = Array.from({ length: 450 }, (_, index) => priced("many-" + index, FLOORS, "sqm synthetic carpet tile", index + 1, "sqm"));
  let page = await opened(many);
  const quoteId = await reopenHere(page, "basis");
  const on = (name, change, read) => changes.keeps(page, name, { quoteId, panel: "basis", change, read, holdMs: 6000 }).then((next) => { page = next; });
  const tags = (p) => p.evaluate(() => state.quoteBasisSections.flatMap((entry) => entry.lines).map((line) => normalizeBasisTag(line.tag)).join());
  await on("one tick on 450 lines", (p) => run.tag(p, "many-449", "Include"), tags);
  await on("a block tick on 450 lines", section(slug(FLOORS), "Include"), tags);
  await on("one size on 450 lines", (p) => changes.typeSize(p, "many-7", "77"), lines("many-7"));
}

const PARTS = { ticks, edits, outputs, details, resets, emptied, answers, refusals, boxes, pace, sizes, quiet, busy, busyRows, confirmAtOnce, confirmRefused, refreshes, unsentRefresh, long };
try {
  const part = process.argv[2];
  assert(PARTS[part], "name a part", Object.keys(PARTS));
  await PARTS[part]();
  run.finish({ part, cases: changes.check() });
} catch (error) {
  if (process.env.SAVED_CHANGES_REPORT) console.log(JSON.stringify(changes.cases, null, 1));
  run.fail(error);
} finally {
  await run.close();
}
