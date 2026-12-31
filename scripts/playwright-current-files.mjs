// The files staff get are the ones a run now would make (#429): View PDF asks the server the same question as Download Excel,
// a run that brings no file says why, and a Re sends no picture's contents. Each part is a run of its own on database storage,
// as live keeps quotes. Synthetic data, mocked AI reply, loopback only, no paid AI.
import fs from "node:fs/promises";
import path from "node:path";
import { FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { fingerprint } from "./lib/quote-flow-steps.mjs";
import { assert, duplicateQuote } from "./lib/synthetic-quote-run.mjs";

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

async function deletePriceList(checks) {
  const { body } = await checks.run.api(checks.page, "GET", `${PRICE_LIST}?source=company`);
  const { status } = await checks.run.api(checks.page, "DELETE", `${PRICE_LIST}?source=company&save_revision=${encodeURIComponent(body.save_revision)}`, {});
  assert(status === 200, "the price list was not deleted", status);
}

// The run's answer without its files, and without a reason.
async function answerNoFile(checks) {
  await checks.page.route("**/api/jobs/job-*", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    if (body.status !== "completed") return route.fulfill({ response, json: body });
    for (const file of Object.values(body.result.quote_session.exports)) Object.assign(file, { url: null, view_url: null });
    return route.fulfill({ response, json: { ...body, result: { ...body.result, files: [] } } });
  });
}

// What happens to the price list while a run makes the file, so that there is no file, and what the page then says.
const WHY = {
  changed: [(checks) => checks.changeReference(), /the pricing reference changed.*Code: PRICING_REFERENCE_UNAVAILABLE/],
  deleted: [deletePriceList, /pricing reference is no longer available\..*Code: PRICING_REFERENCE_UNAVAILABLE/],
  // Nothing: only what is known is said, and no Excel is promised that is not there.
  unknown: [answerNoFile, { [BUTTONS.excel]: /^Failed\. Please try again\..*Code: EXPORT_FAILED\.$/, [BUTTONS.pdf]: /^The export completed but did not return a PDF file\. Code: EXPORT_FAILED\.$/ }],
};

// refreshed: the page was loaded again while the run went on. After a changed price list staff go on as the words say.
async function withoutFile(checks, button) {
  const { flow } = checks;
  const cases = [[false, "changed"], [false, "unknown"], [true, "unknown"], [true, button === BUTTONS.pdf ? "deleted" : "changed"]];
  for (const [at, [refreshed, why]] of cases.entries()) {
    if (at) await flow.openBrowser();
    await checks.priced();
    await flow.idle();
    const { page } = checks;
    const how = `${button}${refreshed ? ", refreshed," : ""} with a price list ${why}`;
    const release = await holdRuns(checks, () => page.locator(button).click());
    if (refreshed) await flow.refresh();
    const [happens, words] = WHY[why];
    await happens(checks);
    await release();
    await boxCloses(page);
    await page.locator("#stepMessagePopup").waitFor({ state: "visible", timeout: 5000 }).catch(() => {});
    const said = await checks.said();
    if (!(words[button] || words).test(said)) checks.faults.push(`${how} says: ${said}`);
    checks.expect(await page.evaluate(() => elements.resultStatus.innerText === "Completed"), false, `${how} ends as if it had a file`);
    if (why === "unknown") continue;
    checks.expect(await page.evaluate(() => [state.downloadFile, state.pdfFile]), [null, null], `${how} offers a file`);
    if (at) continue;
    await flow.chooseReferenceAgain();
    await flow.nextToOutput();
    checks.expect((await flow.excel()).length > 1000, true, `${how}: no Excel after the steps the words name`);
  }
}

// A Re names the quote's pictures and sends no contents. The AI is asked the same words as by a page from before, which sends
// them: a new quote, one opened again, a copy, and one that lost a picture.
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
    checks.expect([job.status, await fs.readFile(path.join(run.runRoot, "basis-chat-asked.txt"), "utf8") === asked, asked.includes(CARPET)], ["completed", true, true], `a Re ${how} asks the AI other words than before`);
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
}

await new FinishedQuoteChecks("current-files").runPart({ pdf, pdfRead, pdfAsks, ready, excelGone: (checks) => withoutFile(checks, BUTTONS.excel), pdfGone: (checks) => withoutFile(checks, BUTTONS.pdf), re });
