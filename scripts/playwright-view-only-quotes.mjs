// An admin who opens a quote made by another staff member reads every step and downloads its files, and
// nothing is written: no save, no copy, no AI or generate action. Database storage, as live: quotes have
// owners. Staff see no more than before, and own quotes are unchanged. Synthetic data, no paid AI.
import { SyntheticQuoteRun, assert, duplicateQuote } from "./lib/synthetic-quote-run.mjs";
import { copiedQuoteStateDifferences } from "./lib/copied-quote-state.mjs";
import { QuoteFlow } from "./lib/quote-flow-steps.mjs";
import path from "node:path";

const run = new SyntheticQuoteRun("view-only-quotes");
const NOTE = "View only: this quote was made by another staff member. You can read every step and download its files, but not change it.";
const carpet = "synthetic-floors-synthetic-carpet-tile";
const graphic = "synthetic-graphics-synthetic-printed-wall-graphic";
const scenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [
    { id: "synthetic-floors", title: "Synthetic Floors", lines: [{ id: "vo-carpet", tag: "Include", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm", confidence_pct: 95, pricing_keyword: carpet },
      // Not in the catalogue: its price is left for later, on a receipt signed for its owner's quote.
      { id: "vo-edging", tag: "Include", text: "Curved lounge edging with inlay", quantity: 4, unit: "nos", confidence_pct: 90, pricing_keyword: "" }] },
    { id: "synthetic-graphics", title: "Synthetic Graphics", lines: [{ id: "vo-graphic", tag: "Include", text: "sqm synthetic printed wall graphic", quantity: 12, unit: "sqm", confidence_pct: 95, pricing_keyword: graphic }] },
  ],
  line_items: [
    { source_basis_line_id: "vo-carpet", section: "Synthetic Floors", description: "sqm synthetic carpet tile", quantity: 36, unit: "sqm", pricing_keyword: carpet },
    { source_basis_line_id: "vo-graphic", section: "Synthetic Graphics", description: "sqm synthetic printed wall graphic", quantity: 12, unit: "sqm", pricing_keyword: graphic },
    { source_basis_line_id: "vo-edging", section: "Synthetic Floors", description: "Curved lounge edging with inlay", quantity: 4, unit: "nos", pricing_keyword: "" },
  ],
} };
const idle = (page) => page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
const toDashboard = async (page) => {
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy(), null, { timeout: 20000 });
};
const shown = async (page) => (await (await page.request.get(run.server.baseUrl + "/api/quote-sessions")).json()).quote_sessions.map((item) => item.session_id).sort();
const detail = async (page, id) => {
  const response = await page.request.get(run.server.baseUrl + "/api/quote-sessions/" + id);
  return { status: response.status(), session: (await response.json().catch(() => ({}))).quote_session };
};
// Every write a page sends. /api/log is the page's own telemetry and /api/line-items/normalize stores nothing.
const watchWrites = (page) => {
  const writes = [];
  page.on("request", (request) => {
    const pathname = new URL(request.url()).pathname;
    if (!["GET", "HEAD"].includes(request.method()) && pathname !== "/api/log") writes.push(request.method() + " " + pathname);
  });
  return writes;
};
const view = (page) => page.evaluate(() => ({
  panel: state.activeSidePanel,
  note: document.querySelector("#sideDrawerSubtitle").innerText.trim(),
  noteShown: document.querySelector("#sideDrawerSubtitle").getClientRects().length > 0,
  rail: Object.fromEntries([...document.querySelectorAll("button[data-side-panel]")].map((button) => [button.dataset.sidePanel, button.disabled ? button.title || "disabled" : "open"])),
  open: [...document.querySelectorAll("#panel-analysis button, #panel-analysis input, #panel-analysis select, #panel-analysis textarea, #panel-analysis [contenteditable='true']")]
    .filter((control) => control.getClientRects().length && !control.disabled && !control.matches("button[data-side-panel], #sideBackButton, #sideNextButton"))
    .map((control) => control.id || control.className),
}));
// Every control of the quote workspace and whether it can be used, as the app left it.
const controlStates = (page) => page.evaluate(() => Object.fromEntries([...document.querySelectorAll("#panel-analysis [id]")]
  .filter((control) => control.matches("button, input, select, textarea, [contenteditable]"))
  .map((control) => [control.id, control.matches("[contenteditable]") ? control.getAttribute("contenteditable") : !control.disabled])));
// Staff type into a Customer rich-text field and go to the Dashboard; the save on the way carries it.
const editCustomerAddress = async (page, text) => {
  if (await page.evaluate(() => state.activeSidePanel !== "customer")) await run.openPanel(page, "customer");
  assert(await page.locator("#clientAddressEditor").getAttribute("contenteditable") === "true", "the Customer address cannot be typed into");
  const saved = page.waitForRequest((request) => {
    if (request.method() !== "POST" || new URL(request.url()).pathname !== "/api/quote-sessions") return false;
    try { return JSON.stringify(request.postDataJSON()?.draft_state?.quoteDetails || {}).includes(text); } catch { return false; }
  }, { timeout: 30000 });
  await page.locator("#clientAddressEditor").fill(text);
  await toDashboard(page);
  await saved;
};
const readStep = async (page, panel) => {
  await run.openPanel(page, panel);
  const seen = await view(page);
  assert(seen.panel === panel && seen.note === NOTE && seen.noteShown, "the step does not say it is view only", seen);
  assert(!seen.open.length, "a control can still be used on a quote that is view only", { panel, open: seen.open });
  return seen;
};

const READER = "198.51.100.72";
// What Output shows of a quote an admin opens to read: each row's Amount, and the cards under them. saved changes the
// quote's record as the server answers it, for quotes saved by earlier releases.
const outputShown = async (sessionId, saved = null) => {
  const page = await run.signedInPage({ address: READER });
  if (saved) {
    await page.route("**/api/quote-sessions/" + sessionId, async (route) => {
      const answer = await route.fetch();
      const body = await answer.json();
      body.quote_session.draft_state.pricingMatches = body.quote_session.draft_state.pricingMatches.map(saved);
      await route.fulfill({ response: answer, json: body });
    });
  }
  const writes = watchWrites(page);
  await run.openDashboardQuote(page, sessionId);
  await readStep(page, "output");
  const seen = await page.evaluate(() => ({
    amounts: Object.fromEntries([...document.querySelectorAll("#pricingMatchesBody tr[data-output-row]")]
      .map((row) => [state.outputRows[Number(row.dataset.outputRow)].source_basis_line_id, row.children[7].innerText.trim()])),
    cards: Object.fromEntries([...document.querySelectorAll("#matchSummary .stat-card")]
      .map((card) => [card.querySelector(".stat-card-label").textContent, card.querySelector(".stat-card-value").textContent])),
  }));
  await toDashboard(page);
  assert(!writes.length, "opening a re-analysed quote wrote something", writes);
  await page.context().close();
  return seen;
};
// A re-analysed quote not confirmed again shows its earlier Output: its total adds up the rows on screen, whatever has
// happened to the pricing reference since, and opening it leaves its record as it was saved (#209).
const reAnalysedQuote = async () => {
  const page = await run.signedInPage({ operator: true, address: "198.51.100.71" });
  await run.buildToBasis(page);
  await run.tickOpenLines(page);
  await run.tag(page, "vo-edging", "Custom");
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await idle(page);
  const id = await page.evaluate(() => state.quoteSessionId);
  await run.openPanel(page, "basis");
  const analysed = await page.evaluate(() => JSON.stringify(state.originalAnalysisSnapshot));
  await page.locator("#analyseAgainButton").click();
  await page.locator("#analysisConfirmStartButton").click();
  await page.waitForFunction((before) => JSON.stringify(state.originalAnalysisSnapshot) !== before && !appIsBusy(), analysed, { timeout: 90000 });
  await idle(page);
  await toDashboard(page);
  const saved = (await detail(page, id)).session;
  assert(!saved.draft_state.outputRows.length && saved.draft_state.pricingMatches.length === 5, "the re-analysed quote did not keep its earlier Output",
    { output: saved.draft_state.outputRows.length, matches: saved.draft_state.pricingMatches.map((row) => row.source_basis_line_id) });
  // Rows of earlier releases: without a record of where the price came from, and as the first pricing results were.
  const { pricingMatches } = saved.draft_state;
  const withoutAuthority = ({ pricing_authority, ...row }) => row;
  const asFirstSaved = (row) => ({ source_basis_line_id: row.source_basis_line_id, section: row.section, description: row.description,
    quantity: `${row.quantity} ${row.unit}`, keyword: row.pricing_keyword, amount: String(row.amount), unit_price: String(row.effective_unit_price ?? ""),
    status: row.price_mode === "Included" ? "included" : row.pricing_keyword ? "matched" : "unmatched" });
  // 40.5 x 2,946.45 is 119,331.225: an amount saved before half a cent rounded up stays 119,331.22.
  const withSavedCents = (row) => (row.source_basis_line_id !== "vo-graphic" ? row : { ...row, quantity: 40.5, unit_price_override: 2946.45, effective_unit_price: 2946.45,
    catalog_unit_price: "", pricing_basis_amount: 119331.22, approved_quote_amount: 119331.22, amount: 119331.22,
    pricing_authority: { schema: row.pricing_authority.schema, version: row.pricing_authority.version, variant: "manual", context: row.pricing_authority.context, currency: "SGD", price: 2946.45 } });
  // Its owner opens it and goes back: nothing is saved either.
  await run.openDashboardQuote(page, id);
  await toDashboard(page);
  assert((await detail(page, id)).session.draft_version === saved.draft_version, "opening a re-analysed quote saved it");
  const seen = Object.fromEntries(await Promise.all(Object.entries({
    unchanged: null, savedCents: withSavedCents, withoutAuthority, firstFormat: asFirstSaved,
  }).map(async ([name, change]) => [name, await outputShown(id, change)])));
  const admin = await run.signedInPage({ address: READER });
  const route = "/api/settings/pricing-references";
  const { body } = await run.api(admin, "GET", route + "/synthetic-reference?source=company");
  const { pricing_reference: reference } = body;
  const changed = await run.api(admin, "POST", route, { id: reference.id, source: "company", label: reference.label, tax: reference.tax, currency: reference.currency,
    items: reference.items.map(({ sale_unit_price, ...item }) => ({ ...item, internal_cost: 99 })), update_existing: true, editing_reference_id: reference.id, save_revision: body.save_revision });
  assert(changed.status === 200, "the pricing reference was not saved", changed);
  await admin.context().close();
  seen.changedReference = await outputShown(id);
  const later = (await detail(page, id)).session;
  assert(later.draft_version === saved.draft_version && JSON.stringify(later.draft_state.pricingMatches) === JSON.stringify(pricingMatches), "opening a re-analysed quote changed its record");
  await page.context().close();
  // Worked by hand: 36 sqm x 14.40 = 518.40 and 12 sqm x 21.00 = 252.00; 9% GST on 770.40 is 69.34, on 119,849.62 it is 10,786.47.
  const services = { "standard-project-management-fee": "Included", "standard-waste-disposal": "Included" };
  const noPrices = { "vo-carpet": "???", "vo-graphic": "???", ...services };
  const noRecords = Object.fromEntries(pricingMatches.map((row) => [row.source_basis_line_id, "???"]));
  const expected = {
    savedCents: [{ ...services, "vo-carpet": "518.40", "vo-graphic": "119,331.22", "vo-edging": "Price to be discussed" }, "SGD 119,849.62", "SGD 130,636.09"],
    unchanged: [{ ...services, "vo-carpet": "518.40", "vo-graphic": "252.00", "vo-edging": "Price to be discussed" }, "SGD 770.40", "SGD 839.74"],
    withoutAuthority: [{ ...noRecords, "vo-edging": "Price to be discussed" }, "SGD 0.00 + ???", "SGD 0.00 + ???"],
    firstFormat: [noRecords, "SGD 0.00 + ???", "SGD 0.00 + ???"],
    changedReference: [{ ...noPrices, "vo-edging": "Price to be discussed" }, "SGD 0.00 + ???", "SGD 0.00 + ???"],
  };
  const wrong = Object.entries(expected).filter(([name, [amounts, subtotal, total]]) => {
    const { amounts: rows, cards } = seen[name];
    return Object.keys({ ...amounts, ...rows }).some((line) => amounts[line] !== rows[line]) || cards.Subtotal !== subtotal
      || cards[amounts["vo-edging"] === "???" ? "Total" : "Total excl. 1 line"] !== total;
  }).map(([name]) => name);
  assert(!wrong.length, "a re-analysed quote's total does not match its rows", { wrong, seen });
  return seen;
};

const result = {};
try {
  await run.start(scenario, { storage: "sqlite" });
  await run.seedDatabase();

  // The operator's quotes: one generated, one left at Quote Basis. The admin's own: at Quote Basis.
  let operator = await run.signedInPage({ operator: true });
  await run.buildToBasis(operator);
  await run.tickOpenLines(operator);
  await run.tag(operator, "vo-edging", "Custom");
  await run.confirm(operator);
  await operator.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await idle(operator);
  // One row deleted in Output: a copy of this quote must keep it deleted.
  const graphicIndex = await operator.evaluate(() => state.outputRows.findIndex((row) => row.source_basis_line_id === "vo-graphic"));
  await operator.locator(`[data-output-delete-row="${graphicIndex}"]`).click();
  await operator.locator("#confirmOutputDeleteButton").click();
  await idle(operator);
  let generatePayload = null;
  operator.on("request", (request) => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/jobs" && request.postDataJSON()?.type === "generate") generatePayload = request.postDataJSON().payload;
  });
  const firstDownload = operator.waitForEvent("download", { timeout: 120000 });
  await operator.locator("#sideDownloadButton").click();
  await firstDownload;
  await idle(operator);
  const generatedId = await operator.evaluate(() => state.quoteSessionId);
  await operator.locator("#excelGeneratingCloseButton").click().catch(() => {});
  await toDashboard(operator);
  await run.buildToBasis(operator);
  await idle(operator);
  const draftId = await operator.evaluate(() => state.quoteSessionId);
  await toDashboard(operator);
  const admin = await run.signedInPage();
  await run.buildToBasis(admin);
  await idle(admin);
  const ownId = await admin.evaluate(() => state.quoteSessionId);
  await toDashboard(admin);
  const before = { generated: await detail(operator, generatedId), draft: await detail(operator, draftId) };
  const listBefore = await shown(admin);
  assert(before.generated.session.draft_version && !("view_only" in before.generated.session), "the owner's own quote is marked view only", before.generated.session);
  assert((await detail(admin, generatedId)).session.view_only === true, "the server does not say the quote is view only");

  // 1. The generated quote: every step opens and reads, its file downloads, nothing can be changed.
  const writes = watchWrites(admin);
  await run.openDashboardQuote(admin, generatedId);
  let seen = await view(admin);
  assert(seen.panel === "output" && Object.values(seen.rail).every((value) => value === "open"), "a generated quote of another user does not open all its steps", seen);
  for (const panel of ["images", "basis", "customer", "quote_company", "output"]) await readStep(admin, panel);
  assert(await admin.evaluate(() => ["Synthetic Customer", "Synthetic Project"].every((text) => document.querySelector("#customerDetailsPanel").textContent.includes(text))), "the Customer step does not read");
  result.output = await admin.locator("#pricingMatchesBody").innerText();
  assert(result.output.includes("synthetic carpet tile") && result.output.includes("518.40"), "the Output rows do not read", result.output);
  const cell = admin.locator('#pricingMatchesBody [data-output-price-entry="quote"]').first();
  await cell.dblclick();
  await cell.focus();
  await cell.press("Enter");
  assert(!(await admin.locator("#pricingMatchesBody [data-output-editor-field]").count()), "an Output price can be edited");
  const file = admin.waitForEvent("download", { timeout: 30000 });
  await admin.locator("#sideDownloadButton").click();
  result.outputDownload = (await file).suggestedFilename();
  await run.openPanel(admin, "basis");
  await (await run.basisControl(admin, "vo-carpet", '[data-basis-tag="Exclude"]')).click({ force: true });
  await (await run.basisControl(admin, "vo-carpet", "[data-basis-quantity-edit]")).click({ force: true });
  assert(await admin.evaluate(() => state.quoteBasisSections.flatMap((section) => section.lines).find((line) => line.id === "vo-carpet").tag === "Include")
    && !(await admin.locator("#basisReviewSurface .basis-quantity-text input").count()), "Quote Basis can be changed");
  assert((await admin.locator("#basisReviewSurface").innerText()).includes("synthetic printed wall graphic"), "Quote Basis does not read");
  // Next moves on without saving, from every step.
  await run.openPanel(admin, "images");
  for (const panel of ["basis", "customer", "quote_company", "output"]) {
    await admin.locator("#sideNextButton").click();
    await admin.waitForFunction((name) => state.activeSidePanel === name, panel, { timeout: 10000 });
  }
  result.screenshots = [];
  for (const [width, height] of [[1440, 900], [375, 812]]) {
    await admin.setViewportSize({ width, height });
    for (const panel of ["basis", "output"]) {
      await admin.evaluate((name) => setSidePanel(name), panel);
      await admin.evaluate(() => window.scrollTo(0, 0));
      const shot = path.join(run.runRoot, `view-only-${panel}-${width}.png`);
      await admin.screenshot({ path: shot });
      result.screenshots.push(shot);
      const box = await admin.locator("#sideDrawerSubtitle").boundingBox();
      assert(box && box.x >= 0 && box.x + box.width <= width && await admin.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "the note does not fit the screen", { width, box });
    }
  }
  await admin.setViewportSize({ width: 1280, height: 900 });
  // A reload keeps it view only, and leaving goes straight to the Dashboard.
  await admin.reload({ waitUntil: "domcontentloaded" });
  await admin.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && state.activeAppView === "quote" && !appIsBusy(), null, { timeout: 30000 });
  assert(await admin.evaluate(() => state.quoteViewOnly === true && state.activeSidePanel === "output"), "a reload made the quote editable or moved it to another step");
  await readStep(admin, "basis");
  await toDashboard(admin);
  const dashboardFile = admin.waitForEvent("download", { timeout: 30000 });
  await admin.locator(`#dashboardSessionsList [data-quote-session-id="${generatedId}"]`).click();
  await admin.locator("#dashboardSelectedSessionPanel .dashboard-export-action-row").getByText("XLSX").first().click();
  result.dashboardDownload = (await dashboardFile).suggestedFilename();

  // The same quote as an older release may have confirmed it, with a line nobody decided: it opens at Quote Basis for a
  // reader too (#334), and Output still reads.
  const quoteUrl = "**/api/quote-sessions/" + generatedId;
  await admin.route(quoteUrl, async (route) => {
    const answer = await route.fetch();
    const body = await answer.json();
    const { quoteBasis, quoteBasisSections } = body.quote_session.draft_state;
    quoteBasisSections.flatMap((section) => section.lines).find((line) => line.id === "vo-carpet").tag = "Confirm";
    quoteBasis["synthetic-floors"] = quoteBasis["synthetic-floors"].replace(/^Include:/, "Confirm:");
    await route.fulfill({ response: answer, json: body });
  });
  await run.openDashboardQuote(admin, generatedId);
  seen = await view(admin);
  assert(seen.panel === "basis" && Object.values(seen.rail).every((value) => value === "open"), "a view-only quote with an undecided line does not open at Quote Basis", seen);
  await readStep(admin, "output");
  assert((await admin.locator("#pricingMatchesBody").innerText()).includes("518.40"), "its Output rows do not read");
  await toDashboard(admin);
  await admin.unroute(quoteUrl);

  // 2. The draft at Quote Basis: readable, and the step without content says so.
  await run.openDashboardQuote(admin, draftId);
  seen = await view(admin);
  assert(seen.panel === "basis" && seen.rail.output === "This quote has no Output yet.", "a draft of another user does not open at Quote Basis", seen);
  await readStep(admin, "quote_company");
  // Next on Quote Company, before Output, is greyed, and a press says why on screen, every press, also after the X (#250, PR 587 G2 L3).
  for (const press of [1, 2]) {
    await admin.locator("#sideNextButton").click({ force: true });
    await admin.waitForFunction(() => !document.querySelector("#stepMessagePopup").hidden, null, { timeout: 5000 }).catch(() => {});
    const said = await admin.evaluate(() => ({ panel: state.activeSidePanel, greyed: elements.sideNextButton.getAttribute("aria-disabled"),
      shown: !document.querySelector("#stepMessagePopup").hidden, text: document.querySelector("#stepMessagePopupMessages").innerText.trim() }));
    assert(said.shown && said.text === "This step is blocked. This quote has no Output yet. Code: STATE_CONFLICT." && said.panel === "quote_company" && said.greyed === "true",
      "Next on a view-only quote with no Output does not say why, press " + press, said);
    result.viewOnlyNextWithoutOutput = said.text;
    await admin.locator("#stepMessagePopupClose").click();
  }
  for (const panel of ["images", "basis", "customer", "quote_company"]) await readStep(admin, panel);
  await toDashboard(admin);
  assert(!writes.length, "opening another user's quote wrote something", writes);
  const after = { generated: await detail(operator, generatedId), draft: await detail(operator, draftId) };
  for (const id of ["generated", "draft"]) {
    assert(after[id].session.draft_version === before[id].session.draft_version && after[id].session.updated_at === before[id].session.updated_at, "another user's quote changed", id);
  }

  // 3. Direct requests, whatever they carry: refused, and no quote is made.
  const { session_id, customer_summary, quote_company_profile, pricing_reference, commercials, draft_state, draft_version } = before.draft.session;
  const body = { session_id, customer_summary: { ...customer_summary, project_name: "Synthetic Overwrite" }, quote_company_profile, pricing_reference, commercials, status: {}, draft_state };
  const refused = {};
  for (const [name, payload] of Object.entries({
    withoutVersion: body, withVersion: { ...body, expected_draft_version: draft_version }, asNew: { ...body, expected_draft_version: "" },
  })) {
    const answer = await run.api(admin, "POST", "/api/quote-sessions", payload);
    refused[name] = answer.status;
    assert(answer.status === 403 && !answer.body.quote_session, "a direct save of another user's quote was not refused", { name, answer });
  }
  // The owner's own generate request, sent by the admin: refused before a file is built, with or without a version.
  const { expected_draft_version, ...unversioned } = generatePayload;
  // Also when only the top-level session_id names the quote, as the final save would read it.
  const { quote_session: { session_id: named, ...unnamed }, ...rest } = unversioned;
  // The page names the pictures by their keys (#429). For another user's quote the server knows none of them, and starts nothing.
  const byKey = await run.api(admin, "POST", "/api/jobs", { type: "generate", payload: unversioned });
  refused["generate with the pictures by key"] = byKey.body.reason_code;
  assert(unversioned.images.length && unversioned.images.every((image) => image.session_file_key && !image.data_url), "the owner's Excel did not name its pictures", unversioned.images);
  assert(byKey.status === 400 && byKey.body.reason_code === "stored_files_missing" && !byKey.body.job_id, "another user's pictures were given out by key", byKey);
  const images = await Promise.all(unversioned.images.map(async (image) => ({ ...image, session_file_key: "", data_url: `data:image/png;base64,${(await run.png(admin, 40, 30)).toString("base64")}` })));
  for (const [name, payload] of Object.entries({
    "generate without a version": unversioned, "generate with a version": { ...unversioned, expected_draft_version },
    "generate naming the quote at the top": { ...rest, quote_session: unnamed, session_id: named },
  })) {
    const started = await run.api(admin, "POST", "/api/jobs", { type: "generate", payload: { ...payload, images } });
    assert(started.status === 202 && started.body.job_id, "the generate job was not started", started);
    let job = null;
    for (let poll = 0; poll < 120 && !["failed", "blocked", "completed", "needs_review"].includes(job?.status); poll++) {
      await admin.waitForTimeout(250);
      job = await (await admin.request.get(run.server.baseUrl + "/api/jobs/" + started.body.job_id)).json();
    }
    refused[name] = job.status;
    assert(["failed", "blocked"].includes(job.status) && !job.result?.quote_session && !job.result?.files?.length, "a generate of another user's quote was not refused", { name, job });
  }
  assert((await detail(operator, generatedId)).session.exports.xlsx.sha256 === before.generated.session.exports.xlsx.sha256, "a generate by another user changed the quote's file");
  result.refused = refused;
  assert(JSON.stringify(await shown(admin)) === JSON.stringify(listBefore), "a direct save left a new quote", await shown(admin));
  assert((await detail(operator, draftId)).session.draft_version === before.draft.session.draft_version, "a direct save changed the quote");

  // 4. Own quotes are unchanged, also right after a view-only one in the same page.
  await run.openDashboardQuote(admin, ownId);
  assert(await admin.evaluate(() => state.quoteViewOnly === false && document.querySelector("#sideDrawerSubtitle").textContent !== ""), "the admin's own quote opened view only");
  if (await admin.evaluate(() => state.activeSidePanel !== "basis")) await run.openPanel(admin, "basis");
  await run.tag(admin, "vo-carpet", "Exclude");
  assert(await admin.evaluate(() => state.quoteBasisSections.flatMap((section) => section.lines).find((line) => line.id === "vo-carpet").tag === "Exclude"), "the admin's own quote cannot be edited");
  await toDashboard(admin);
  assert(writes.some((entry) => entry === "POST /api/quote-sessions"), "the admin's own quote was not saved", writes);
  // Leaving view only gives every control back: an own quote and a New Quote opened right after one, in the same page.
  await run.openDashboardQuote(admin, generatedId);
  await readStep(admin, "customer");
  await toDashboard(admin);
  await run.openDashboardQuote(admin, ownId);
  await run.tickOpenLines(admin);
  await run.tag(admin, "vo-edging", "Custom");
  await run.confirm(admin, { goOn: false });
  await admin.locator("#customerDetailsPanel").waitFor({ state: "visible", timeout: 60000 });
  await editCustomerAddress(admin, "Synthetic own address after viewing");
  const newQuote = async () => {
    await admin.locator("#newQuoteButton").click();
    await admin.locator("#imageIntake").waitFor({ state: "visible" });
    await admin.waitForFunction(() => !appIsBusy(), null, { timeout: 20000 });
    return controlStates(admin);
  };
  // The same page's New Quote after its own quote, and then after a view-only one.
  const afterOwn = await newQuote();
  await toDashboard(admin);
  await run.openDashboardQuote(admin, generatedId);
  await readStep(admin, "basis");
  await toDashboard(admin);
  const afterView = await newQuote();
  const differs = Object.keys({ ...afterOwn, ...afterView }).filter((id) => afterOwn[id] !== afterView[id]);
  assert(await admin.evaluate(() => state.quoteViewOnly === false) && !differs.length, "a New Quote after a view-only quote differs from one after an own quote",
    Object.fromEntries(differs.map((id) => [id, [afterOwn[id], afterView[id]]])));
  await admin.locator("#imageInput").setInputFiles({ name: "view-only-new-render.png", mimeType: "image/png", buffer: await run.png(admin, 800, 600) });
  await admin.locator("#fileList .file-item").first().waitFor({ state: "visible" });
  await admin.locator("#knownDetails").fill("Synthetic new details after viewing");
  await admin.locator("#sideNextButton").click();
  await admin.locator("#analysisConfirmCancelButton").click();
  await idle(admin);
  const newId = await admin.evaluate(() => state.quoteSessionId);
  assert((await detail(admin, newId)).session.draft_state.quoteDetails.project.known_details === "Synthetic new details after viewing", "a New Quote after a view-only quote was not saved");
  await toDashboard(admin);

  // 5. Staff see no more than before: not the admin's quote, and their own opens for editing.
  assert((await detail(operator, ownId)).status === 404 && !(await shown(operator)).includes(ownId), "an operator can see the admin's quote");
  result.operatorSees = (await shown(operator)).length;
  await operator.reload({ waitUntil: "domcontentloaded" });
  await operator.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 30000 });
  if (await operator.evaluate(() => state.activeAppView !== "dashboard")) await toDashboard(operator);
  await run.openDashboardQuote(operator, draftId);
  assert(await operator.evaluate(() => state.quoteViewOnly === false) && (await view(operator)).open.length > 0, "an operator's own quote opened view only");
  // Duplicate of another staff member's finished quote: the copy is the admin's own, editable quote and an exact copy
  // of the source's saved state (INT-SQAG-202611270013): it opens at Output, by itself and with Modify quote, with the same Customer, Quote Basis and
  // Output, priced for the copy, without asking for Next in Customer again. The source keeps its file.
  if (await admin.evaluate(() => state.activeAppView !== "dashboard")) await toDashboard(admin);
  const { id: copyId, ...copyOpened } = await duplicateQuote(admin, generatedId);
  assert(copyOpened.view === "quote" && copyOpened.step === "output" && await admin.evaluate(() => state.quoteViewOnly === false),
    "the copy of another user's quote did not open by itself as the admin's own", copyOpened);
  // The copy has no files yet, and staff are told how to make them.
  const copyNote = await admin.locator("#stepMessagePopup").innerText();
  assert(copyNote.replace(/\s+/g, " ").includes("Quote copied. The copy has the same Output but no Excel or PDF yet: on the Output step, press Download Excel or View PDF to make them."),
    "Duplicate Quote does not say that the copy has no files yet", copyNote);
  // XLSX and PDF of the quote selected on the Dashboard: a link, or greyed out.
  const panelFiles = () => admin.locator("#dashboardSelectedSessionPanel").evaluate((panel) => ({
    links: [...panel.querySelectorAll("a.dashboard-export-link")].map((link) => link.querySelector(".dashboard-selected-action-label").innerText.trim()),
    off: [...panel.querySelectorAll(".dashboard-export-missing[aria-disabled='true']")].map((item) => item.innerText.trim()) }));
  await toDashboard(admin);
  await admin.locator(`#dashboardSessionsList [data-quote-session-id="${copyId}"]`).click();
  const noFiles = await panelFiles();
  assert(JSON.stringify(noFiles) === JSON.stringify({ links: [], off: ["XLSX", "PDF"] }), "a copy without files offers one on the Dashboard", noFiles);
  const copied = await detail(admin, copyId);
  const savedFiles = (session) => ["xlsx", "pdf"].filter((kind) => session.exports?.[kind]?.sha256);
  assert(!savedFiles(copied.session).length, "the copy of another user's quote was saved with files", savedFiles(copied.session));
  assert(copied.status === 200 && !("view_only" in copied.session) && (await detail(operator, copyId)).status === 404,
    "the copy of another user's quote is not the admin's own", copied.status);
  const copyDiffers = copiedQuoteStateDifferences((await detail(operator, generatedId)).session, copied.session);
  assert(!copyDiffers.length, "the saved state of the copy of another user's quote differs from its source's", copyDiffers);
  await run.openDashboardQuote(admin, copyId);
  seen = await view(admin);
  const copyOutput = await admin.evaluate(() => ({ errors: state.outputErrors.length,
    prices: state.outputRows.map((row) => [row.source_basis_line_id, row.pricing_authority?.variant || "", effectiveOutputUnitPrice(row)]),
    later: state.outputRows.filter(outputPricingIsDeferred).map((row) => row.source_basis_line_id) }));
  assert(await admin.evaluate(() => state.quoteViewOnly === false) && seen.panel === "output" && seen.rail.output === "open"
    && !copyOutput.errors && copyOutput.prices.some(([, variant, price]) => variant === "catalog" && price > 0)
    && copyOutput.later.join() === "vo-edging",
    "the copy of another user's quote does not open as the admin's own quote at Output, priced", { seen, copyOutput });
  assert((await detail(operator, generatedId)).session.exports.xlsx.sha256 === before.generated.session.exports.xlsx.sha256,
    "duplicating changed the source quote's file");
  // Download Excel makes the copy's own workbook, from its own Output; its PDF stays to be made and the source its own.
  const copyFlow = new QuoteFlow(run, admin);
  await copyFlow.checkExcelIsOutput(await copyFlow.excel());
  await toDashboard(admin);
  await admin.locator(`#dashboardSessionsList [data-quote-session-id="${copyId}"]`).click();
  await admin.locator("#dashboardSelectedSessionPanel a.dashboard-export-link").first().waitFor({ state: "visible", timeout: 20000 }).catch(() => {});
  const withExcel = await panelFiles();
  assert(JSON.stringify(withExcel) === JSON.stringify({ links: ["XLSX"], off: ["PDF"] }), "after Download Excel the Dashboard does not offer the copy's Excel alone", withExcel);
  const sourceAfter = (await detail(operator, generatedId)).session;
  assert(JSON.stringify(savedFiles((await detail(admin, copyId)).session)) === '["xlsx"]' && sourceAfter.exports.xlsx.sha256 === before.generated.session.exports.xlsx.sha256
    && sourceAfter.draft_version === before.generated.session.draft_version, "the copy's Excel changed the quote it was made from");
  result.duplicateOfOtherUser = { copy: copyId, panel: seen.panel, output: copyOutput.prices.map(([id]) => id) };
  await operator.context().close();
  await admin.context().close();

  // 6. On a copy service (another session secret) the recovery scope differs: an own quote still locks at
  // Customer until Next, and another user's quote still opens for reading.
  await run.api(await run.signedInPage(), "POST", "/__harness/session-secret", { copy: true });
  operator = await run.signedInPage({ operator: true });
  await run.openDashboardQuote(operator, generatedId);
  seen = await view(operator);
  assert(seen.panel === "customer" && seen.rail.output.startsWith("Click Next in Customer"), "an own quote with another recovery scope does not lock", seen);
  const copyAdmin = await run.signedInPage();
  const copyWrites = watchWrites(copyAdmin);
  await run.openDashboardQuote(copyAdmin, generatedId);
  seen = await view(copyAdmin);
  assert(seen.panel === "output" && Object.values(seen.rail).every((value) => value === "open") && seen.note === NOTE, "another user's quote locks when the recovery scope differs", seen);
  await toDashboard(copyAdmin);
  assert(!copyWrites.length, "viewing on the copy wrote something", copyWrites);
  await operator.context().close();
  await copyAdmin.context().close();

  // 7. A quote analysed again and not confirmed since.
  result.reAnalysed = await reAnalysedQuote();
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
