// The files staff get are the ones a run now would make (#429): View PDF asks the server the same question as Download Excel,
// a run that brings no file says so, and a Re sends no picture's contents. Each part is a run of its own on database storage,
// as live keeps quotes. Synthetic data, mocked AI reply, loopback only, no paid AI.
import fs from "node:fs/promises";
import path from "node:path";
import { FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { fingerprint } from "./lib/quote-flow-steps.mjs";
import { assert, duplicateQuote, syntheticPdf } from "./lib/synthetic-quote-run.mjs";

const ASK = /[?&]ask=as-made-now$/;
const CARPET = "sqm synthetic carpet tile";
const BUTTONS = { excel: "#sideDownloadButton", pdf: "#sideViewPdfButton" };
const PRICE_LIST = "/api/settings/pricing-references/synthetic-reference";

const boxTitle = (page) => page.evaluate(() => (elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingTitle.innerText));
const boxSays = (page, title) => page.waitForFunction((title) => !elements.excelGeneratingModal.hidden && elements.excelGeneratingTitle.innerText === title, title, { timeout: 120000 });
const boxCloses = (page) => page.waitForFunction(() => elements.excelGeneratingModal.hidden && !appIsBusy(), null, { timeout: 120000 });

// What a page starts while this is done: the type of each run, and how many tabs it opens.
async function startedBy(page, action) {
  const runs = [];
  const note = (request) => { if (request.method() === "POST" && new URL(request.url()).pathname === "/api/jobs") runs.push(request.postDataJSON().type); };
  page.on("request", note);
  await action();
  page.off("request", note);
  return runs;
}

// The quote template every quote uses, with rows of another height.
async function changeTemplate(checks, height) {
  const standard = JSON.parse(await fs.readFile(new URL("../templates/quote-template/standard.json", import.meta.url), "utf8"));
  await checks.flow.useTemplate({ ...standard, name: `Synthetic Rows ${height}`, page: { ...standard.page, row_height_pt: height } });
}

// The bytes of the PDF that Open PDF opens in a tab, from the tab's own address.
async function openPdf(checks, page) {
  const button = page.locator("#excelGeneratingActionButton");
  const link = await page.evaluate(() => state.pdfFile.url);
  const [tab] = await Promise.all([page.waitForEvent("popup", { timeout: 15000 }), button.click()]);
  await tab.close();
  const response = await page.request.get(new URL(link, checks.run.server.baseUrl).href);
  assert(response.status() === 200, "the PDF does not open", response.status());
  return String(fingerprint(await response.body()));
}

class Pdf {
  constructor(checks, page = checks.page) {
    Object.assign(this, { checks, page, last: "" });
  }

  // View PDF, then Open PDF: [the runs it started, the PDF].
  async press() {
    let opened;
    const runs = await startedBy(this.page, async () => {
      await this.page.locator(BUTTONS.pdf).click();
      await boxSays(this.page, "PDF ready");
      opened = await openPdf(this.checks, this.page);
      await boxCloses(this.page);
      await this.checks.flow.idle();
    });
    return [runs, opened];
  }

  async anew(how) {
    const [runs, opened] = await this.press();
    this.checks.expect([runs, opened === this.last], [["generate_pdf"], false], `View PDF ${how} opens the old PDF`);
    this.last = opened;
  }

  async kept(how) {
    this.checks.expect(await this.press(), [[], this.last], `View PDF ${how} does not open the PDF already made`);
  }
}

// View PDF opens the PDF already made while it is right, and makes a new one after a change of the template (the owner's
// find: an admin tags another template to the price list).
async function pdf(checks) {
  await checks.finished();
  const file = new Pdf(checks);
  await file.anew("the first time");
  await file.kept("a second time");
  await changeTemplate(checks, 18);
  await file.anew("after a changed quote template");
  await file.kept("with the template as it is now");
  const { status } = await checks.run.api(checks.page, "POST", `${PRICE_LIST}/quote-template`, { source: "company", quote_template_id: "standard" });
  checks.expect(status, 200, "the price list was not given the Standard template");
  await file.anew("after another template was tagged to the price list");
}

// An admin reads the quote of another person: no question and no run, the PDF that is there.
async function pdfRead(checks) {
  const admin = checks.page;
  checks.flow.page = await checks.run.signedInPage({ operator: true, address: "203.0.113.71" });
  const id = await checks.finished();
  const file = new Pdf(checks);
  await file.anew("the first time");
  await checks.page.context().close();
  checks.flow.page = admin;
  await checks.flow.refresh();
  await changeTemplate(checks, 18);
  await checks.open(id, "output");
  const asked = [];
  admin.on("request", (request) => { if (ASK.test(request.url())) asked.push(request.url()); });
  file.page = admin;
  await file.kept("on a quote opened to be read");
  checks.expect([await admin.evaluate(() => state.quoteViewOnly), asked], [true, []], "a quote opened to be read asks for a new PDF");
}

// What View PDF does when it is pressed twice, the question gets no answer, or the new PDF cannot be made.
async function pdfAsks(checks) {
  await checks.finished();
  const { page, flow } = checks;
  const file = new Pdf(checks);
  await file.anew("the first time");

  await changeTemplate(checks, 18);
  // Two presses while the first is still asking are one.
  let presses = 0;
  await page.route(ASK, async (route) => {
    presses += 1;
    if (presses === 1) await page.evaluate(() => elements.sideViewPdfButton.click());
    await route.continue();
  });
  await file.anew("pressed twice after a changed template");
  await page.unroute(ASK);
  checks.expect(presses, 1, "the second press asked again");

  // No answer: a run makes the PDF, never the old one as if it were right.
  await page.route(ASK, (route) => route.abort());
  checks.expect((await file.press())[0], ["generate_pdf"], "View PDF without an answer opens a PDF that may be old");
  // And when no run can make it, staff read why and get no PDF.
  await page.route("**/api/jobs", (route) => (route.request().method() === "POST"
    ? route.fulfill({ status: 500, json: { status: "failed", errors: ["Synthetic"], error_reference: "ERR-0A0A0A0A" } }) : route.fallback()));
  await page.locator(BUTTONS.pdf).click();
  await checks.saidSomething(/ERR-0A0A0A0A.*Code:/, "a PDF that could not be made does not say so");
  await boxCloses(page);
  await page.unroute("**/api/jobs");
  await page.unroute(ASK);

  // The price list changed: the PDF is no longer the quote's, and the words say what to do.
  await flow.idle();
  await checks.changeReference();
  await page.locator(BUTTONS.pdf).click();
  await checks.saidSomething(/pricing reference changed/, "View PDF after a changed price list does not say why");
  checks.expect(await boxTitle(page), "", "View PDF after a changed price list still offers the old PDF");
}

// "PDF ready" and "Excel ready" come back after a refresh only while their file is right.
async function ready(checks) {
  await checks.priced();
  const { page, flow } = checks;
  await flow.idle();
  const returns = async (title, template) => {
    if (template) await changeTemplate(checks, template);
    const answer = page.waitForResponse((response) => ASK.test(response.url()), { timeout: 30000 }).catch(() => null);
    await flow.refresh();
    const status = (await answer)?.status();
    await page.waitForFunction((open) => (open ? !elements.excelGeneratingModal.hidden : !state.restorableOverlay), !template, { timeout: 15000 }).catch(() => {});
    checks.expect([status, await boxTitle(page)], template ? [204, ""] : [200, title], `"${title}" after a refresh${template ? " and a changed template" : ""}`);
  };
  // An Excel whose page was refreshed while it was made waits in a window.
  const release = await holdRuns(checks, () => page.locator(BUTTONS.excel).click());
  await flow.refresh();
  await release();
  await boxSays(page, "Excel ready");
  await flow.idle();
  await returns("Excel ready");
  await returns("Excel ready", 18);
  await page.locator(BUTTONS.pdf).click();
  await boxSays(page, "PDF ready");
  await flow.idle();
  await returns("PDF ready");
  const file = new Pdf(checks);
  file.last = await openPdf(checks, page);
  await boxCloses(page);
  await file.kept("after a refresh");
  await page.locator(BUTTONS.pdf).click();
  await boxSays(page, "PDF ready");
  await returns("PDF ready", 17);
}

// Staff who went to work after a refresh, before the server said whether the file is right: no "PDF ready" or "Excel ready"
// opens over them, nothing they type is lost, and the file is there by its button.
async function atWork(checks) {
  await checks.priced();
  const { page, flow } = checks;
  const file = new Pdf(checks);
  await flow.idle();
  const meanwhile = async (title, work) => {
    let answer;
    const held = new Promise((resolve) => { answer = resolve; });
    await page.route(ASK, async (route) => { await held; await route.continue(); });
    const asked = page.waitForRequest(ASK, { timeout: 30000 });
    await flow.refresh();
    await asked;
    const answered = async () => {
      const response = page.waitForResponse((found) => ASK.test(found.url()), { timeout: 30000 });
      answer();
      checks.expect((await response).status(), 200, `"${title}" was not right to begin with, so this checks nothing`);
      await page.waitForFunction(() => !elements.excelGeneratingModal.hidden || !state.restorableOverlay, null, { timeout: 15000 });
      checks.expect(await boxTitle(page), "", `"${title}" opened over staff at work`);
    };
    await work(answered);
    await page.unroute(ASK);
    await flow.idle();
  };
  const pdfAgain = async () => {
    await page.locator(BUTTONS.pdf).click();
    await boxSays(page, "PDF ready");
    await flow.idle();
  };
  const vinyl = "sqm synthetic vinyl floor finish";
  const releaseExcel = await holdRuns(checks, () => page.locator(BUTTONS.excel).click());
  await flow.refresh();
  await releaseExcel();
  await boxSays(page, "Excel ready");
  await flow.idle();
  await meanwhile("Excel ready", async (answered) => {
    await flow.openPriceEditor(vinyl);
    await page.keyboard.press("Tab"); // to a button of the open price box
    await answered();
    checks.expect(await page.locator("[data-output-editor-field]").count(), 1, "the price box did not stay open");
    await page.keyboard.press("Escape");
  });
  checks.expect(await startedBy(page, () => flow.excel()), [], "Download Excel does not give the Excel already made");

  await file.anew("the first time");

  await pdfAgain();
  await meanwhile("PDF ready", async (answered) => {
    await (await flow.openPriceEditor(vinyl)).fill("");
    await page.keyboard.type("9");
    await answered();
    await page.keyboard.type("5");
    await page.keyboard.press("Enter");
  });
  checks.expect((await flow.output()).rows.find(([, words]) => words === vinyl)?.[3], "95.00", "a price typed while the server is asked is not the one typed");
  await file.anew("after a price typed while the server was asked");

  await pdfAgain();
  await meanwhile("PDF ready", async (answered) => {
    await page.locator("[data-output-delete-row]").first().click();
    await page.locator("#outputDeleteModal").waitFor();
    await answered();
    await page.locator("#cancelOutputDeleteButton").click();
  });
  await file.kept("after a question that was open while the server was asked");

  // A half-typed size on Quote Basis: no other rule keeps the window closed over it.
  await pdfAgain();
  await meanwhile("PDF ready", async (answered) => {
    await checks.run.openPanel(page, "basis");
    await (await checks.run.basisControl(page, "carpet", "[data-basis-quantity-edit]")).click();
    await page.locator("#basisReviewSurface .basis-quantity-input").first().fill("");
    await page.keyboard.type("1");
    await answered();
    await page.keyboard.type("2");
    await page.keyboard.press("Enter");
  });
  checks.expect(await page.evaluate(() => String(state.quoteBasisSections.flatMap(({ lines }) => lines).find(({ id }) => id === "carpet").quantity)), "12", "a size typed while the server is asked is not the one typed");
}

// Does this, and waits until the run it starts has made its file and is held there. Returns what lets it go on.
async function holdRuns(checks, start) {
  const hold = path.join(checks.run.runRoot, "hold-excel");
  await fs.writeFile(hold, "");
  await start();
  const until = Date.now() + 60000;
  while (!(await fs.readFile(hold, "utf8")).includes("waiting")) {
    assert(Date.now() < until, "the run did not make its file");
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  return () => fs.rm(hold);
}

// A run whose answer has no file says so, also when the page was refreshed meanwhile, and a PDF run promises no Excel that is
// not there. One that has its Excel, and a refreshed PDF run: resumedPdfStatusCases, tests/quote_flow_reliability_harness.cjs.
async function withoutFile(checks) {
  await checks.priced();
  const { page, flow } = checks;
  const failed = ["Failed", /^Failed\. Please try again\..*Code: EXPORT_FAILED\.$/];
  await page.route("**/api/jobs/job-*", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    if (body.status === "completed") {
      body.result.files = [];
      for (const file of Object.values(body.result.quote_session.exports)) Object.assign(file, { url: null, view_url: null });
    }
    await route.fulfill({ response, json: body });
  });
  for (const [how, press, status, words] of [
    ["an Excel run", () => page.locator(BUTTONS.excel).click(), ...failed],
    ["an Excel run of a refreshed page", async () => {
      const release = await holdRuns(checks, () => page.locator(BUTTONS.excel).click());
      await flow.refresh();
      await release();
    }, ...failed],
    ["a PDF run", () => page.locator(BUTTONS.pdf).click(), "PDF unavailable", /^The export completed but did not return a PDF file\. Code: EXPORT_FAILED\.$/],
  ]) {
    await flow.idle();
    await press();
    await boxCloses(page);
    await page.locator("#stepMessagePopup").waitFor({ state: "visible", timeout: 5000 }).catch(() => {});
    const said = await checks.said();
    if (!words.test(said)) checks.faults.push(`${how} without its file says: ${said}`);
    checks.expect(await page.evaluate(() => elements.resultStatus.textContent), status, `${how} without its file ends as if it had one`);
    await checks.closeMessage();
  }
}

// A Re names the quote's pictures and sends no contents. The AI is asked the same words as by a page from before, which sends
// them: a new quote, one opened again and a copy. One that lost a picture: tests/test_pictures_by_name.py.
async function re(checks) {
  const { flow, run } = checks;
  const names = ["current-files-render.png", "synthetic-extra.png"];
  const ask = async (how) => {
    const { page } = checks;
    const contents = await page.evaluate(() => state.images.map((image) => image.data_url));
    const sent = page.waitForRequest((request) => request.method() === "POST" && new URL(request.url()).pathname === "/api/jobs", { timeout: 30000 });
    await flow.askAbout("carpet", "Say where it is laid", { text: `${CARPET} ${how}`, tag: null, quantity: null, unit: null });
    const { job_id: id, payload } = (await sent).postDataJSON();
    checks.expect(payload.images, names.map((name) => ({ name, type: "image/png" })), `a Re ${how} sends more of its pictures than the server reads`);
    checks.expect(contents.every((content) => content.startsWith("data:image/png")), true, `${how}: the page has no pictures, so this checks nothing`);
    const asked = await fs.readFile(path.join(run.runRoot, "basis-chat-asked.txt"), "utf8");
    // The same message from a page left open over the update.
    const older = { type: "basis_chat", job_id: id.slice(0, -4) + "0ld0", payload: { ...payload, images: payload.images.map((image, index) => ({ ...image, data_url: contents[index] })) } };
    const started = await run.api(page, "POST", "/api/jobs", older);
    checks.expect(started.status, 202, `a Re ${how} from a page before the update is refused`);
    const until = Date.now() + 30000;
    let job;
    do job = (await run.api(page, "GET", `/api/jobs/${started.body.job_id}`)).body; while (["queued", "running"].includes(job.status) && Date.now() < until);
    checks.expect([job.status, await fs.readFile(path.join(run.runRoot, "basis-chat-asked.txt"), "utf8") === asked, asked.includes(CARPET.replace("sqm ", ""))], ["completed", true, true], `a Re ${how} asks the AI other words than before`);
    await page.locator("#basisChatApplyButton").click();
    await flow.idle();
  };
  await run.buildToBasis(checks.page, { references: [{ name: names[1], mimeType: "image/png", buffer: await run.png(checks.page, 400, 300) }] });
  await ask("on a new quote");
  const id = await flow.quoteId();
  await flow.toDashboard();
  await checks.open(id, "basis");
  await ask("on a quote opened again");
  await flow.toDashboard();
  const copy = await duplicateQuote(checks.page, id);
  assert(!copy.error, "the quote was not copied", copy);
  await ask("on a copy");
  await reWithoutAType(checks);
}

// The quote's only file is a PDF, on a computer whose browser knows no type for one: just chosen, and after a refresh.
async function reWithoutAType(checks) {
  const { page, flow, run } = checks;
  await flow.toDashboard();
  await run.buildToBasis(page, { atUpload: async () => {
    await page.evaluate((base64) => {
      const files = new DataTransfer();
      files.items.add(new File([Uint8Array.from(atob(base64), (letter) => letter.charCodeAt(0))], "Synthetic plan.pdf"));
      elements.imageInput.files = files.files;
      elements.imageInput.dispatchEvent(new Event("change", { bubbles: true }));
    }, syntheticPdf(1).toString("base64"));
    await page.locator("#fileList .file-item").nth(1).waitFor();
    await page.locator('#fileList [data-remove-image="0"]').click();
    await page.waitForFunction(() => state.images.length === 1 && document.querySelectorAll("#fileList .file-item").length === 1);
  } });
  const named = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/jobs" && request.postDataJSON().type === "basis_chat") named.push(...request.postDataJSON().payload.images);
  });
  for (const how of ["just chosen", "after a refresh"]) {
    if (named.length) await flow.refresh();
    await flow.revise("carpet", "Say where it is laid", { text: `${CARPET} ${how}`, tag: null, quantity: null, unit: null })
      .catch(async () => checks.faults.push(`a Re on a PDF without a type, ${how}, says: ${await page.locator("#basisChatMessages").innerText()}`));
  }
  checks.expect(named[0], { name: "Synthetic plan.pdf", type: "application/octet-stream" }, "the browser knows the PDF's type, so this checks nothing");
}

await new FinishedQuoteChecks("current-files").runPart({ pdf, pdfRead, pdfAsks, ready, atWork, withoutFile, re });
