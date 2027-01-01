// A 3D file on the quote page, as staff add and use it (#447): chosen or dropped, read, set against Quote Basis, and kept with
// the quote. Each part is a run of its own on database storage, as live keeps quotes. Made-up files, a stand-in 3D helper and
// AI reply (tests/owner_uat_mock_harness.py), loopback only, no paid AI.
import fs from "node:fs/promises";
import path from "node:path";
import { FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { cannedDraft } from "./lib/quote-flow-steps.mjs";
import { assert, duplicateQuote } from "./lib/synthetic-quote-run.mjs";

const ONLY = "Add JPG, PNG, WebP, PDF or 3D files (.blend, .fbx, .3ds, .obj, .glb, .zip) only.";
const SECOND = "A quote can have one 3D file. Remove the one listed before adding another.";
const READING = "Reading your 3D file. This can take up to 10 minutes, or about 30 if other 3D files are ahead of it.";
const ESTIMATE = "This will take about 10 to 15 mins.";
const MARK = "Measured in the 3D file";
const MINUTE = 60000;
const MIB = 1024 * 1024;
const BLEND = Buffer.concat([Buffer.from("BLENDER-v402RENDH"), Buffer.alloc(300 * 1024, 7)]);
const blend = (name = "Booth design.blend") => ({ name, mimeType: "application/octet-stream", buffer: BLEND });

// A booth 10 m wide and 6 m deep. The server calls its parts P1, P2 and so on, in this order.
const DESIGN = { size: [10, 6, 2.55], parts: [
  ["comp__1__floor", [0, 0, 0], [10, 6, 0.05]], ["comp__2__back_wall", [0, 5.9, 0.05], [10, 6, 2.55]], ["comp__3__counter", [1, 1, 0.05], [3, 1.6, 1.05]],
  ["comp__4__counter", [4, 1, 0.05], [6, 1.6, 1.05]], ["comp__5__counter", [7, 1, 0.05], [9, 1.6, 1.05]], ["comp__6__door", [0, 2, 0.05], [0.1, 2.9, 2.05]]] };
const LINES = [
  { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 60, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile", parts: ["P1"] },
  { id: "vinyl", section: "Synthetic Floors", text: "sqm synthetic vinyl floor finish", quantity: 8, unit: "sqm", keyword: "synthetic-floors-synthetic-vinyl-floor-finish", parts: ["P2"] },
  { id: "chair", section: "Synthetic Rentals", text: "nos. synthetic cafe chair", quantity: 2, unit: "nos", keyword: "synthetic-rentals-synthetic-cafe-chair", parts: ["P3", "P4", "P5"] },
];
const analysis = (booth = [9, 6], { design = DESIGN, more = {} } = {}) => {
  const draft = cannedDraft(LINES, { project: { booth_width: booth[0], booth_depth: booth[1], ...more } });
  const parts = new Map(LINES.map((line) => [line.id, line.parts]));
  draft.raw.quote_basis_sections.forEach((section) => section.lines.forEach((line) => { line.model_part_ids = parts.get(line.id); }));
  return { ...draft, design };
};
// A booth as large as the app's own default, and a size in Known details that the analysis did not use.
const SMALL = { size: [6, 6, 2.55], parts: [["comp__1__floor", [0, 0, 0], [6, 6, 0.05]], ["comp__2__back_wall", [0, 5.9, 0.05], [6, 6, 2.55]], ...DESIGN.parts.slice(2, 4), ["comp__5__counter", [1, 3, 0.05], [3, 3.6, 1.05]], DESIGN.parts[5]] };
const SMALL_BOOTH = analysis([6, 6], { design: SMALL, more: { staff_booth_size: { booth_width: null, booth_depth: null, booth_area_sqm: 93, stated: "clear" } } });
const BOOTH_DIFFERS = "The booth size here is 9m x 6m, but the 3D file measures 10m x 6m. Check which is right.";
const VINYL_DIFFERS = '"[ sqm synthetic vinyl floor finish ]" (Synthetic Floors) has 8 sqm, but the 3D file measures 25 sqm. Check it.';
const CHAIRS_DIFFER = '"[ nos. synthetic cafe chair ]" (Synthetic Rentals) has 2 nos, but the 3D file has 3. Check it.';
const DOOR_LEFT = "One part of the 3D file has no line from the analysis: door. Check whether it should be quoted.";

const choose = (page, ...files) => page.locator("#imageInput").setInputFiles(files);
const cards = (page) => page.locator("#fileList .file-item").evaluateAll((items) => items.map((item) => (
  [item.querySelector(".file-thumb").innerText, item.querySelector("strong").innerText, item.querySelector("span:not(.file-thumb)").innerText])));
const uploadSays = (page) => page.locator("#imageUploadStatus").textContent();
const banner = (page) => page.locator("#aiFailureBanner .ai-status-message").innerText();
const bannerSays = (page, words) => page.waitForFunction((words) => !elements.aiFailureBanner.hidden && elements.aiFailureBanner.querySelector(".ai-status-message")?.innerText === words, words, { timeout: 60000 });
const elapsed = (page) => page.evaluate(() => elements.aiFailureBanner.querySelector("#analysisElapsed").innerText);

// What a page sends of its files with these requests: the 3D file's contents, its key alone, or no list.
function sentFiles(page) {
  const sent = [];
  page.on("request", (request) => {
    const route = new URL(request.url()).pathname;
    if (request.method() !== "POST" || !["/api/quote-sessions", "/api/jobs"].includes(route)) return;
    const body = request.postDataJSON();
    const files = route === "/api/jobs" ? body.payload?.images : body.draft_files;
    const design = files?.find((file) => /\.blend$/.test(file.name));
    sent.push([route === "/api/jobs" ? body.type : "save", !files ? "no list" : !design ? "no 3D file" : design.data_url ? "contents" : "key"]);
  });
  return () => sent.splice(0);
}

// The types of the files the server holds for the quote.
const held = async (checks, id) => (await checks.quote(id)).draft_files.map((file) => file.type).sort();

async function drop(page, name, type, content) {
  await page.evaluate(({ name, type, content }) => {
    const transfer = new DataTransfer();
    transfer.items.add(new File([content], name, { type }));
    elements.dropzone.dispatchEvent(new DragEvent("drop", { dataTransfer: transfer, bubbles: true, cancelable: true }));
  }, { name, type, content });
}

// Upload takes a 3D file by the picker and by a drop, shows it as one, and says why it does not take another.
async function chosen(checks) {
  const { page } = checks;
  for (const [width, height] of [[1440, 900], [375, 812]]) {
    await page.setViewportSize({ width, height });
    await page.locator("#newQuoteButton").click();
    await page.locator("#imageIntake").waitFor();
    checks.expect(await page.locator("#dropTitle").innerText(), "Drop reference images, PDFs or a 3D file to start", "Upload does not ask for a 3D file");
    const limits = await page.locator("#dropMeta").innerText();
    checks.expect([/one 3D file \(\.blend, \.fbx, \.3ds, \.obj, \.glb or a \.zip design package\)/.test(limits), /the 3D file up to 128 MiB/.test(limits)], [true, true], "Upload does not say which 3D files it takes");
    checks.expect((await page.locator("#imageInput").getAttribute("accept")).split(",").slice(-6), [".blend", ".fbx", ".3ds", ".obj", ".glb", ".zip"], "the file picker does not offer 3D files");

    await choose(page, { name: "render.png", mimeType: "image/png", buffer: await checks.run.png(page, 60, 40) }, blend());
    await page.locator("#fileList .file-item").nth(1).waitFor();
    const two = [["", "render.png"], ["3D", "Booth design.blend", "3D - 300 KB"]];
    checks.expect((await cards(page)).map((card, index) => (index ? card : card.slice(0, 2))), two, "the 3D file is not listed as one");
    checks.expect(await uploadSays(page), "2 new reference files added.", "Upload says something else of a 3D file");

    await choose(page, { name: "booth.stl", mimeType: "model/stl", buffer: Buffer.from("solid made up") });
    await checks.saidSomething(/^Add JPG, PNG, WebP, PDF or 3D files .* Code: UNSUPPORTED_MEDIA\.$/, "an .stl is not refused as it should be");
    checks.expect(await uploadSays(page), ONLY, "Upload does not say which files it takes");
    await drop(page, "booth.fbx", "", "Kaydara FBX Binary");
    await checks.saidSomething(/^A quote can have one 3D file\. .* Code: UPLOAD_LIMIT_EXCEEDED\.$/, "a second 3D file is not refused as it should be");
    checks.expect(await uploadSays(page), SECOND, "Upload does not say that a quote has one 3D file");

    await page.locator('[aria-label="Remove Booth design.blend"]').click();
    // A browser calls a .3ds a picture.
    await drop(page, "dropped.3ds", "image/x-3ds", "MM made up");
    await page.locator("#fileList .file-item").nth(1).waitFor();
    checks.expect((await cards(page))[1], ["3D", "dropped.3ds", "3D - 1 KB"], "a dropped .3ds is not listed as a 3D file");
    checks.expect(await page.evaluate(() => state.images[1].type), "application/x-3ds", "a dropped .3ds is taken for a picture");
    checks.expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth && elements.imageIntake.scrollWidth <= elements.imageIntake.clientWidth + 1), true, `Upload scrolls sideways at ${width}`);
    await page.screenshot({ path: path.join(checks.run.runRoot, `upload-${width}.png`) });
    await checks.flow.refresh();
    checks.expect((await cards(page)).length, 2, "the 3D file is gone after a refresh of an unsaved quote");
    await page.evaluate(() => { removeImageAt(1); removeImageAt(0); });
    await page.locator("#backToDashboardButton").click();
    await page.waitForFunction(() => state.activeAppView === "dashboard" && !appIsBusy());
  }
}

// Starts an analysis of a new quote with a 3D file that stays with the helper. Returns what lets the helper go on.
async function startReading(checks, references = [blend()]) {
  const hold = path.join(checks.run.runRoot, "hold-3d-reading");
  await fs.writeFile(hold, "");
  await checks.run.buildToBasis(checks.page, { references, startAnalysis: false });
  await checks.page.locator("#analysisConfirmStartButton").click();
  for (const until = Date.now() + MINUTE; !(await fs.readFile(hold, "utf8")).includes("waiting");) {
    assert(Date.now() < until, "the 3D helper did not get the file");
    await checks.page.waitForTimeout(50);
  }
  return () => fs.rm(hold);
}

// While the helper has the file the page says so, also after a refresh, and the clock goes on.
async function converts(checks) {
  const { page, flow } = checks;
  const release = await startReading(checks);
  await bannerSays(page, READING);
  // The same analysis, started 40 minutes ago: other files were ahead of this one.
  await page.evaluate((ago) => { state.activeJob.startedAt = new Date(Date.now() - ago).toISOString(); saveSessionState(); }, 40 * MINUTE);
  await flow.refresh();
  await bannerSays(page, READING);
  checks.expect(await page.evaluate(() => appIsBusy()), true, "the page does not wait for the analysis after a refresh");
  const minutes = Number((await elapsed(page)).match(/(\d+):\d\d$/)[1]);
  checks.expect(minutes, 40, "the clock started again");
  // Read: the AI has it now. The stand-in AI answers at once, so the answer on the job is the one that says it.
  await page.route("**/api/jobs/*", async (route) => {
    const answer = await route.fetch();
    const { stage, ...job } = await answer.json();
    await route.fulfill({ response: answer, json: job.status === "running" ? job : { ...job, stage } });
  });
  await bannerSays(page, ESTIMATE);
  checks.expect(Number((await elapsed(page)).match(/(\d+):\d\d$/)[1]), 40, "the clock started again once the file was read");
  await page.unroute("**/api/jobs/*");
  await bannerSays(page, READING);
  await release();
  await checks.run.basisReady(page);
  checks.expect(await page.locator("#basisReviewSurface").getByText(MARK, { exact: true }).count(), 1, "the analysis does not use the 3D file");
}

// The helper is not there: staff read why, and the same quote is analysed once it is.
async function fails(checks) {
  const { page, run } = checks;
  const gone = path.join(run.runRoot, "3d-helper-gone");
  await fs.writeFile(gone, "");
  await run.buildToBasis(page, { references: [blend()], startAnalysis: false });
  await page.locator("#analysisConfirmStartButton").click();
  await checks.saidSomething(/3D .*Code:/, "an analysis whose 3D file could not be read does not say so");
  checks.expect((await cards(page)).length, 2, "the 3D file is gone after a failed analysis");
  await fs.rm(gone);
  // The AI answers 6 x 6 m, the app's own default: that size too is set against what the file measures.
  await run.setScenario(analysis([6, 6]));
  await run.openPanel(page, "images");
  await page.locator("#sideNextButton").click();
  await page.locator("#analysisConfirmStartButton").click();
  await run.basisReady(page);
  checks.expect(await shown(page), { marked: ["carpet"], booth: "", findings: [BOOTH_DIFFERS.replace("9m x 6m", "6m x 6m"), VINYL_DIFFERS, CHAIRS_DIFFER, DOOR_LEFT] },
    "the next analysis does not use the 3D file");
}

// What Quote Basis shows of the 3D file: the lines with the mark, the booth line, and every finding.
const shown = (page) => page.evaluate((mark) => ({
  marked: [...document.querySelectorAll("#basisReviewSurface li[data-basis-key]")].filter((row) => [...row.querySelectorAll(".basis-line-text small")].some((small) => small.innerText === mark)).map((row) => row.dataset.basisKey),
  booth: document.querySelector("#basisReviewSurface").innerText.match(/Booth size .*/)?.[0] || "",
  findings: [...document.querySelectorAll("#basisReviewSurface .analysis-findings-card li")].map((item) => item.innerText),
}), MARK);

// The marks and the findings follow the lines as they are, and come back with the quote.
async function basis(checks) {
  const { page, flow, run } = checks;
  await run.buildToBasis(page, { references: [blend()] });
  const first = { marked: ["carpet"], booth: "Booth size 9m x 6m (54 sqm)", findings: [BOOTH_DIFFERS, VINYL_DIFFERS, CHAIRS_DIFFER, DOOR_LEFT] };
  const expect = async (expected, how, on = page) => checks.expect(await shown(on), expected, `Quote Basis ${how}`);
  await expect(first, "after the analysis");
  await page.screenshot({ path: path.join(run.runRoot, "basis-1280.png"), fullPage: true });
  await flow.typeQuantity("vinyl", "25");
  await flow.typeQuantity("carpet", "30");
  const typed = { ...first, marked: ["vinyl"], findings: [BOOTH_DIFFERS, '"[ sqm synthetic carpet tile ]" (Synthetic Floors) has 30 sqm, but the 3D file measures 60 sqm. Check it.', CHAIRS_DIFFER, DOOR_LEFT] };
  await expect(typed, "after two typed sizes");
  await run.tag(page, "chair", "Exclude");
  const excluded = { ...typed, findings: typed.findings.filter((text) => text !== CHAIRS_DIFFER) };
  await expect(excluded, "after an X");
  await flow.idle();
  await flow.refresh();
  await expect(excluded, "after a refresh");
  const id = await flow.quoteId();
  await flow.toDashboard();
  await checks.open(id, "basis");
  await expect(excluded, "of the quote opened again");
  await flow.toDashboard();
  const copy = await duplicateQuote(page, id);
  assert(!copy.error, "the quote was not copied", copy);
  await run.openPanel(page, "basis");
  await expect(excluded, "of a copy");
  await flow.toDashboard();
  await checks.open(id, "basis");
  await page.locator("#resetQuoteBasisButton").click();
  await page.locator("#confirmResetDraftButton").click();
  await flow.idle();
  await expect(first, "after Reset Draft");
  await flow.analyseAgain(analysis([10, 6]));
  await expect({ marked: ["carpet"], booth: "Booth size 10m x 6m (60 sqm) (from the 3D file)", findings: [VINYL_DIFFERS, CHAIRS_DIFFER, DOOR_LEFT] }, "of a booth the 3D file measures too");
}

// A booth of the default size that the 3D file measures is the file's. What it measures stays after Apply of a Known details
// size, is never sent to the AI, and goes with an analysis that only asks a question.
async function small(checks) {
  const { page, flow, run } = checks;
  await run.setScenario(SMALL_BOOTH);
  await run.buildToBasis(page, { references: [blend()], knownDetails: "Booth is 93 sqm" });
  await flow.idle();
  const expect = async (booth, differs, how) => {
    const now = await shown(page);
    checks.expect([now.booth, now.findings.filter((text) => text.startsWith("The booth size")), now.findings.includes(DOOR_LEFT)], [booth, differs, true], `Quote Basis ${how}`);
    checks.expect((await page.locator("#basisReviewSurface").innerText()).includes("no clear dimensions"), false, `Quote Basis ${how} says that no size was found`);
  };
  await expect("Booth size 6m x 6m (36 sqm) (from the 3D file)", [], "of a booth of the default size");
  await page.locator('#basisReviewSurface [data-known-details-size="apply"]').click();
  await page.locator("#basisReviewSurface [data-known-details-size-proposal]").waitFor({ state: "detached" });
  await flow.idle();
  await expect("Booth size 93 sqm (from Known details)", ["The booth size here is 93 sqm, but the 3D file measures 6m x 6m. Check which is right."], "after Apply of a Known details size");

  const asked = page.waitForRequest((request) => request.method() === "POST" && request.url().endsWith("/api/jobs"));
  const question = { id: "q1", question: "How high is the wall?", reason: "", answer_type: "text", choices: [], status: "open", answer: "" };
  await page.route("**/api/jobs/*", async (route) => {
    const answer = await route.fetch();
    const job = await answer.json();
    if (job.result) job.result = { ...job.result, analysis_findings: undefined, blocking_clarification_questions: [question], quote_basis_sections: [], line_items: [] };
    await route.fulfill({ response: answer, json: job });
  });
  await checks.reanalyse();
  checks.expect((await asked).postDataJSON().payload.analysis_findings, [], "the AI is sent what the page says of the 3D file");
  await page.locator("#basisReviewSurface [data-clarification-index]").first().waitFor({ timeout: 60000 });
  await page.unroute("**/api/jobs/*");
  await flow.idle();
  const { draft_state: kept } = await checks.quote(await flow.quoteId());
  checks.expect([kept.blockingClarificationQuestions.length, kept.analysisFindings.filter((finding) => finding.id === "design-model")], [1, []], "the quote keeps what the 3D file measures against lines that the question took away");
}

const NOT_COPIED = "1 file could not be copied, because the other quote no longer has it. Add it again.";
const notSaved = (page) => page.waitForFunction(() => !elements.excelGeneratingModal.hidden && !elements.saveAsNewQuoteButton.hidden && !appIsBusy(), null, { timeout: 30000 });

// A browser with the 3D file's contents sends a copy of the quote its key: Duplicate Quote, also after a refresh, and Save as
// a new quote. Only when that save fails does it send them, as the other quote can be gone by then.
async function copies(checks) {
  const { page, flow, run } = checks;
  const sent = sentFiles(page);
  const saves = () => sent().filter(([, what]) => what !== "no list");
  const both = ["application/x-blender", "image/png"];
  await run.buildToBasis(page, { references: [blend()] });
  await flow.idle();
  const id = await flow.quoteId();
  const duplicate = async (how) => {
    await flow.toDashboard();
    if (how === "after a refresh") {
      await page.reload();
      await page.waitForFunction(() => !state.isBooting);
    }
    saves();
    const copy = await duplicateQuote(page, id);
    assert(!copy.error, "the quote was not copied", copy);
    await flow.idle();
    checks.expect(await page.evaluate(() => Boolean(state.images[1].data_url)), true, `the copy ${how} is not made by a page with the contents`);
    checks.expect([saves(), await held(checks, copy.id)], [[["save", "key"]], both], `a copy ${how} sends the 3D file again, or lacks it`);
  };
  await duplicate("on the page that added the file");
  await duplicate("after a refresh");

  // A page that added a file, and can no longer save its quote: it was changed in another browser.
  await flow.toDashboard();
  await run.buildToBasis(page, { references: [blend("Second.blend")] });
  await flow.idle();
  const second = await flow.quoteId();
  const other = await run.signedInPage({ address: "203.0.113.72" });
  await run.openDashboardQuote(other, second);
  await new flow.constructor(run, other).typeQuantity("carpet", "50");
  await other.waitForTimeout(1200);
  await new flow.constructor(run, other).idle();
  await flow.typeQuantity("carpet", "40").catch(() => {});
  await notSaved(page);
  saves();
  const cutOff = (route) => (route.request().method() === "POST" ? route.abort() : route.fallback());
  await page.route("**/api/quote-sessions", cutOff);
  await page.locator("#saveAsNewQuoteButton").click();
  await page.waitForFunction((id) => state.quoteSessionId !== id && !elements.excelGeneratingModal.hidden && !appIsBusy() && !state.quoteSessionRestoreBusy, second, { timeout: 60000 });
  checks.expect(saves()[0], ["save", "key"], "Save as a new quote sends the 3D file again");
  const gone = await run.api(other, "DELETE", `/api/quote-sessions/${second}`, {});
  assert(gone.status === 200, "the other quote was not deleted", gone);
  await page.unroute("**/api/quote-sessions", cutOff);
  await page.locator("#excelGeneratingCloseButton").click();
  await run.openPanel(page, "basis");
  await flow.typeQuantity("carpet", "41");
  await page.waitForTimeout(1200);
  await flow.idle();
  checks.expect([saves().at(-1), await held(checks, await flow.quoteId())], [["save", "contents"], both], "the new quote is not saved with its 3D file once the other one is gone");
}

// The quote loses its 3D file while another browser, which never had the contents, has it open. Its work is saved as a new
// quote without the file, and the page says so, as of a picture.
async function lost(checks) {
  const { page, flow, run } = checks;
  await run.buildToBasis(page, { references: [blend()] });
  await flow.idle();
  const id = await flow.quoteId();
  for (const how of ["taken out", "deleted"]) {
    await flow.toDashboard();
    const here = await run.signedInPage({ address: how === "deleted" ? "203.0.113.73" : "203.0.113.72" });
    await run.openDashboardQuote(here, id);
    const there = new flow.constructor(run, here);
    if (how === "deleted") assert((await run.api(page, "DELETE", `/api/quote-sessions/${id}`, {})).status === 200, "the quote was not deleted");
    else {
      await checks.open(id, "images");
      await page.locator('[aria-label="Remove Booth design.blend"]').click();
      await page.waitForTimeout(1200);
      await flow.idle();
    }
    await there.typeQuantity("carpet", "50").catch(() => {});
    await notSaved(here);
    await here.locator("#saveAsNewQuoteButton").click();
    await here.waitForFunction((id) => state.quoteSessionId !== id && !elements.excelGeneratingModal.hidden && !appIsBusy() && !state.quoteSessionRestoreBusy, id, { timeout: 60000 });
    const said = await here.locator("#excelGeneratingModal").innerText();
    checks.expect([said.includes("Your work is saved as a new quote"), said.includes(NOT_COPIED)], [true, true], `${how}: the work is not saved without its 3D file, or the page does not say so (${said})`);
    checks.expect((await run.api(here, "GET", `/api/quote-sessions/${await there.quoteId()}`)).body.quote_session?.draft_files.map((file) => file.type), ["image/png"], `${how}: the new quote has other files`);
    await here.context().close();
    if (how === "taken out") { // the same quote with a 3D file again
      await choose(page, blend());
      await page.waitForTimeout(1200);
      await flow.idle();
    }
  }
}

// The quote keeps its 3D file through a logo, a save and another opening. The contents are sent once.
async function files(checks) {
  const { page, flow, run } = checks;
  const sent = sentFiles(page);
  await run.buildToBasis(page, { references: [blend()] });
  await flow.idle();
  const first = sent();
  checks.expect(first.filter(([, what]) => what === "contents"), [["save", "contents"]], "the 3D file is not sent exactly once");
  checks.expect(first.find(([what]) => what === "draft"), ["draft", "key"], "the analysis sends the 3D file again");
  const id = await flow.quoteId();
  const both = ["application/x-blender", "image/png"];
  checks.expect(await held(checks, id), both, "the quote is saved without its 3D file");

  const logo = async (size) => {
    await run.openPanel(page, "quote_company");
    await page.locator("#headerLogoInput").setInputFiles({ name: `logo-${size}.png`, mimeType: "image/png", buffer: await run.png(page, size, 40) });
    await page.waitForFunction((name) => state.headerLogo?.name === name, `logo-${size}.png`);
    await page.waitForTimeout(1200);
    await flow.idle();
  };
  const step = async (how) => {
    checks.expect(await checks.said(), "", `${how}: the page says that something is wrong`);
    checks.expect(await held(checks, id), [...both, "image/png"], `${how}: the quote lost a file`);
    checks.expect(sent().filter(([, what]) => !["key", "no list"].includes(what)), [], `${how}: the 3D file is sent again, or left out`);
  };
  await run.tickOpenLines(page);
  await flow.confirmPricing(); // the details and the logo too
  await flow.idle();
  await step("a logo on the page that added the file");
  await flow.refresh();
  await logo(90);
  await step("a logo after a refresh");
  await flow.toDashboard();

  // Opened again, as from another computer: the server never sends the contents back.
  const other = await run.signedInPage({ address: "203.0.113.72" });
  await page.context().close();
  checks.flow.page = other;
  const sentThere = sentFiles(other);
  await checks.open(id, "images");
  checks.expect((await cards(other))[1], ["3D", "Booth design.blend", "3D - 300 KB"], "the 3D file of an opened quote reads as missing");
  await run.openPanel(other, "quote_company");
  await other.locator("#headerLogoInput").setInputFiles({ name: "other-logo.png", mimeType: "image/png", buffer: await run.png(other, 70, 40) });
  await other.waitForFunction(() => state.headerLogo?.name === "other-logo.png");
  await other.waitForTimeout(1200);
  await flow.idle();
  checks.expect(await checks.said(), "", "a logo on an opened quote with a 3D file is not saved");
  const now = await checks.quote(id);
  checks.expect([now.draft_files.map((file) => file.name).sort()], [["Booth design.blend", "design-upload-render.png", "other-logo.png"]], "the logo did not reach the quote, or the 3D file left it");
  await checks.reanalyse();
  await other.waitForFunction(() => state.activeJob?.type === "draft", null, { timeout: 30000 });
  await run.basisReady(other);
  await flow.idle();
  checks.expect(sentThere().filter(([, what]) => !["key", "no list"].includes(what)), [], "an opened quote sends the 3D file it does not have, or leaves it out");
  checks.expect(await held(checks, id), [...both, "image/png"], "Re-Analyse took the 3D file away");

  // Row 66: a copy has the file too, and is analysed with it.
  await flow.toDashboard();
  const copy = await duplicateQuote(other, id);
  assert(!copy.error, "the quote was not copied", copy);
  await flow.idle();
  checks.expect(await held(checks, copy.id), [...both, "image/png"], "the copy does not have the 3D file");
  await run.openPanel(other, "images");
  checks.expect((await cards(other))[1], ["3D", "Booth design.blend", "3D - 300 KB"], "the copy does not list the 3D file");
  await checks.reanalyse();
  await other.waitForFunction(() => state.activeJob?.type === "draft", null, { timeout: 30000 });
  await run.basisReady(other);
  checks.expect((await shown(other)).marked, ["carpet"], "the copy is not analysed with the 3D file");

  // Taken out, it is gone from the quote, and the same file is taken again.
  await flow.idle();
  await run.openPanel(other, "images");
  await other.locator('[aria-label="Remove Booth design.blend"]').click();
  await other.waitForTimeout(1200);
  await flow.idle();
  checks.expect(await held(checks, copy.id), ["image/png", "image/png"], "a removed 3D file stays with the quote");
  sentThere();
  await choose(other, blend());
  await other.waitForTimeout(1200);
  await flow.idle();
  checks.expect([await held(checks, copy.id), sentThere().some(([, what]) => what === "contents")], [[...both, "image/png"], true], "the 3D file is not saved when it is added again");
}

const checks = new FinishedQuoteChecks("design-upload");
await checks.runPart({ chosen, converts, fails, basis, small, files, copies, lost }, analysis());
