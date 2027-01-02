// The file cards on Upload say whether each file is saved with the quote or missing (#429), as staff see it: a large tick for
// two seconds and then a small one, a cross that stays, and nothing while it is not known. Each part is a run of its own on
// database storage, as live keeps quotes: node scripts/playwright-upload-marks.mjs <part>. Made-up files, loopback only, no paid AI.
import path from "node:path";
import { FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";
import { syntheticPdf } from "./lib/synthetic-quote-run.mjs";

const LIST = "/api/quote-sessions";
const MISSING = "Not uploaded. Add it again.";
const BLEND = { name: "Booth design.blend", mimeType: "application/octet-stream", buffer: Buffer.concat([Buffer.from("BLENDER-v402RENDH"), Buffer.alloc(300 * 1024, 7)]) };
const pdf = (name, pages = 1) => ({ name, mimeType: "application/pdf", buffer: syntheticPdf(pages) });
const picture = async ({ page, run }, name, width) => ({ name, mimeType: "image/png", buffer: await run.png(page, width, 200) });
const choose = (page, ...files) => page.locator("#imageInput").setInputFiles(files);
// These requests of the page wait until let go.
const hold = async (page, waits) => {
  let letGo;
  const free = new Promise((resolve) => { letGo = resolve; });
  const route = async (one) => {
    if (waits(one.request())) await free;
    return one.fallback().catch(() => {}); // the page may be gone by now
  };
  await page.route(`**${LIST}**`, route);
  return { letGo };
};
const isSave = (request) => request.method() === "POST";
const readsPictures = (request) => request.method() === "GET" && !request.headers()["x-sqag-pictures"];
const comesTrue = (page, test, value) => page.waitForFunction(test, value, { timeout: 20000 }).then(() => true, () => false);

// Each card: the file's name, its mark (large, small, cross or none) and its line of words.
const readCards = () => [...document.querySelectorAll("#fileList .file-item")].map((card) => {
  const mark = card.querySelector(".file-mark");
  const standing = mark?.dataset.standing || "";
  return [card.querySelector("strong").innerText, standing === "missing" ? "cross" : standing ? (mark.classList.contains("is-small") ? "small" : "large") : "none",
    [...card.querySelectorAll("span")].at(-1).innerText];
});
const canReadCards = async (page) => {
  await page.addInitScript(`window.readCards = ${readCards}`);
  await page.evaluate(`window.readCards = ${readCards}`);
};
const cards = (page) => page.evaluate(() => window.readCards());
const marks = async (page) => (await cards(page)).map(([, mark]) => mark);
// Every state of the marks from now on, each once in a row.
const watchMarks = (page) => page.evaluate(() => {
  const marks = () => JSON.stringify(window.readCards().map(([, mark]) => mark));
  window.marksSeen = [[marks(), performance.now()]];
  window.marksWatch?.disconnect();
  window.marksWatch = new MutationObserver(() => { if (marks() !== window.marksSeen.at(-1)[0]) window.marksSeen.push([marks(), performance.now()]); });
  window.marksWatch.observe(document.querySelector("#fileList"), { childList: true, subtree: true, attributes: true });
});
const marksSeen = (page) => page.evaluate(() => window.marksSeen.map(([marks, at]) => [JSON.parse(marks), at]));
const until = (page, mark, at = -1) => page.waitForFunction(([mark, at]) => window.readCards().at(at)?.[1] === mark, [mark, at], { timeout: 20000 }).then(() => true, () => false);
const all = (mark, count) => Array(count).fill(mark);
const shot = (checks, name) => checks.page.screenshot({ path: path.join(checks.run.runRoot, `${name}.png`) });
const sizes = (page) => page.evaluate(() => [...document.querySelectorAll("#fileList .file-item")].map((card) => [card, card.querySelector(".file-thumb"), card.querySelector("strong")].map((part) => {
  const { x, y, width, height } = part.getBoundingClientRect();
  return [x, y, width, height].map(Math.round);
})));

// The open quote's pictures stay on their way, so a PDF chosen on Upload waits.
async function opensWaiting({ flow, run }, id) {
  const held = await hold(flow.page, readsPictures);
  await run.openDashboardQuote(flow.page, id, { picturesFollow: true });
  await run.openPanel(flow.page, "images");
  return held;
}

// A refresh while files wait: nothing is let go before the page is gone, else they could still be added.
async function refreshesWaiting({ flow }, held) {
  await flow.page.reload({ waitUntil: "commit" });
  held.letGo();
  await flow.loaded();
}

// Another computer opens the quote on Upload, changes it and saves.
async function changedElsewhere({ run, flow }, id, change) {
  const other = await run.signedInPage({ address: "203.0.113.72" });
  await run.openDashboardQuote(other, id);
  await run.openPanel(other, "images");
  const saved = other.waitForResponse((answer) => isSave(answer.request()) && new URL(answer.url()).pathname === LIST && answer.ok());
  await change(other);
  await saved;
  await flow.idle.call({ page: other });
  await other.context().close();
}

// A new quote with a picture and these files, saved as Next saves it, and left on Upload.
async function saveFromUpload({ page, flow, run }, references = [], atUpload = undefined) {
  await canReadCards(page);
  await run.buildToBasis(page, { references, startAnalysis: false, atUpload });
  await page.keyboard.press("Escape");
  await flow.idle();
}

// Saved with the quote, for a picture, a PDF and a 3D file: large once where it was chosen, small from then on, and never for a
// file that is only on this page.
async function saved(checks) {
  const { page, flow, run } = checks;
  await saveFromUpload(checks, [pdf("floor-plan.pdf"), BLEND], async () => {
    checks.expect(await marks(page), all("none", 3), "a new quote that was never saved has marks");
    await watchMarks(page);
  });
  checks.expect(await until(page, "small"), true, "the large ticks do not become small");
  checks.expect((await marksSeen(page)).map(([marks]) => marks), [all("none", 3), all("large", 3), all("small", 3)], "the marks of a new quote that is saved");

  // One more, on the quote that is open: nothing while it is on its way, then large for two seconds, then small.
  const { letGo } = await hold(page, isSave);
  await choose(page, await picture(checks, "side-view.png", 320));
  await page.locator("#fileList .file-item").nth(3).waitFor();
  const before = await sizes(page);
  await page.waitForTimeout(1500);
  checks.expect(await marks(page), [...all("small", 3), "none"], "a file that is not saved yet has a mark");
  await watchMarks(page);
  letGo();
  checks.expect(await until(page, "large"), true, "the file just saved has no large tick");
  checks.expect(await sizes(page), before, "the cards move when the tick comes");
  await shot(checks, "just-saved");
  await page.evaluate(() => renderFiles());
  checks.expect(await until(page, "small"), true, "the large tick stays");
  const seen = await marksSeen(page);
  checks.expect(seen.map(([marks]) => marks.at(-1)), ["none", "large", "small"], "the marks of the file just saved");
  const shown = seen.length === 3 ? seen[2][1] - seen[1][1] : 0;
  checks.expect(shown > 1900 && shown < 2900, true, `the large tick shows for ${Math.round(shown)} ms`);
  checks.expect(await sizes(page), before, "the cards move when the tick gets small");
  checks.expect(await page.locator("#fileList .sr-only").allTextContents(), all("Saved with the quote.", 4), "a screen reader is not told that the files are saved");

  // Opened again, in this browser and from the Dashboard: small at once.
  const id = await flow.quoteId();
  await flow.refresh();
  await comesTrue(page, () => !appIsBusy());
  checks.expect([await until(page, "small"), await marks(page)], [true, all("small", 4)], "the marks after a refresh");
  await flow.toDashboard();
  await run.openDashboardQuote(page, id);
  await run.openPanel(page, "images");
  checks.expect(await marks(page), all("small", 4), "the marks of a quote opened again");

  // A save that fails for another reason says nothing of the files.
  const fail = (route) => (route.request().method() === "POST" ? route.fulfill({ status: 500, json: { status: "failed", errors: ["Synthetic"] } }) : route.fallback());
  await page.route(`**${LIST}`, fail);
  const asked = page.waitForResponse((response) => response.status() === 500);
  await choose(page, await picture(checks, "top-view.png", 330));
  await asked;
  await page.waitForTimeout(300);
  checks.expect(await marks(page), [...all("small", 4), "none"], "a save the server failed puts a mark on the file");
  await page.unroute(`**${LIST}`, fail);
  await page.evaluate(() => queueQuoteSessionDraftStateSave({ sessionStateSaved: true, delay: 0 }));
  checks.expect(await until(page, "large"), true, "the file has no tick once it is saved after all");
}

// The server refuses a save for one file: none of its new files went up, and the cards say so until they do.
async function refused(checks) {
  const { page } = checks;
  await saveFromUpload(checks);
  await until(page, "small");
  // A PDF whose pages this page cannot count: only the server finds that there are too many.
  await page.evaluate(() => { PdfPageCount.of = async () => 0; });
  await choose(page, pdf("long.pdf", 97), await picture(checks, "side-view.png", 320));
  checks.expect(await until(page, "cross"), true, "a file the server refused has no cross");
  checks.expect((await cards(page)).slice(1), [["long.pdf", "cross", MISSING], ["side-view.png", "cross", MISSING]], "the files of a refused save");
  checks.expect((await marks(page))[0], "small", "a file saved before lost its tick");
  checks.expect(/up to 96 pages in total/.test(await page.locator("#imageUploadStatus").textContent()), true, "Upload does not say why");
  await shot(checks, "refused");
  await page.keyboard.press("Escape");
  await checks.closeMessage();
  await page.locator('[aria-label="Remove long.pdf"]').click();
  checks.expect([await until(page, "large"), await until(page, "small")], [true, true], "the good file has no tick once it is saved");

  // Somebody else changed the quote: what the server holds is not this page's list any more, so nothing has a tick.
  await checks.flow.idle();
  await changedElsewhere(checks, await checks.flow.quoteId(), (other) => other.locator('[aria-label="Remove side-view.png"]').click());
  checks.expect(await marks(page), all("small", 2), "the files before this page knows of the change");
  await choose(page, await picture(checks, "late.png", 330));
  checks.expect([await comesTrue(page, () => !elements.excelGeneratingModal.hidden && quoteSaveConflict.held()), await marks(page)], [true, all("none", 3)],
    "a quote that was changed elsewhere has ticks");
}

// A save gets no answer, and the next one is refused for another file. What the server may hold since has no cross: nothing is known
// of it. Files that went along with every one of these saves were refused with the last one, so they have theirs.
async function unanswered(checks) {
  const { page, flow } = checks;
  await saveFromUpload(checks);
  await until(page, "small");
  await page.evaluate(() => { PdfPageCount.of = async () => 0; }); // only the server finds that a PDF has too many pages
  // The next save gets no answer. arrives: whether the server stores it all the same.
  const withoutAnswer = async (arrives, change) => {
    let seen;
    const gone = new Promise((resolve) => { seen = resolve; });
    const route = async (one) => {
      if (!isSave(one.request())) return one.fallback();
      if (arrives) checks.expect((await one.fetch()).ok(), true, "the save that gets no answer is not stored");
      await one.abort("connectionreset");
      return seen();
    };
    await page.route(`**${LIST}`, route);
    await change();
    await gone;
    await page.unroute(`**${LIST}`, route);
    // The page says so once, until a save goes through.
    await comesTrue(page, () => ownQuoteSaves.unanswered() && !quoteSessionDraftSavePromise);
    if (await page.evaluate(() => !elements.excelGeneratingModal.hidden)) await page.locator("#excelGeneratingCloseButton").click();
  };
  const id = await flow.quoteId();
  const [render] = await names(page);

  await withoutAnswer(true, async () => choose(page, await picture(checks, "stored.png", 320)));
  checks.expect([await marks(page), await savedNames(checks, id)], [["small", "none"], [render, "stored.png"]], "a picture whose save got no answer");
  await choose(page, pdf("long.pdf", 97));
  checks.expect([await until(page, "cross"), (await cards(page)).map(([name, mark]) => [name, mark])], [true, [[render, "small"], ["stored.png", "none"], ["long.pdf", "cross"]]],
    "a picture that is stored is called missing");
  checks.expect((await cards(page))[1][2].startsWith("image/png - "), true, "a picture that may be stored has other words than its size");
  await checks.closeMessage();
  await page.locator('[aria-label="Remove long.pdf"]').click();
  checks.expect([await until(page, "small"), await marks(page)], [true, all("small", 2)], "the stored picture once the server has answered");
  await flow.idle();

  // Never stored: the save was lost on its way, and the same files are then refused.
  await withoutAnswer(false, async () => choose(page, pdf("long.pdf", 97), await picture(checks, "side-view.png", 330)));
  checks.expect(await marks(page), [...all("small", 2), ...all("none", 2)], "files whose save was lost");
  await page.evaluate(() => queueQuoteSessionDraftStateSave({ sessionStateSaved: true, delay: 0 }));
  checks.expect([await until(page, "cross"), await marks(page), await savedNames(checks, id)], [true, [...all("small", 2), ...all("cross", 2)], [render, "stored.png"]],
    "files the server refused have no cross after a save that was lost");

  // The other way round: a good file refused beside the long PDF is stored once that is taken out, but no answer comes.
  await checks.closeMessage();
  await withoutAnswer(true, () => page.locator('[aria-label="Remove long.pdf"]').click());
  checks.expect([await standings(page), await savedNames(checks, id)], [[[render, "small"], ["stored.png", "small"], ["side-view.png", "none"]], [render, "stored.png", "side-view.png"]],
    "a file refused before, whose next save got no answer, is called missing");
  await page.evaluate(() => queueQuoteSessionDraftStateSave({ sessionStateSaved: true, delay: 0 }));
  checks.expect([await until(page, "small"), await marks(page)], [true, all("small", 3)], "that file once the server has answered");
}

// The pictures of a quote arrive while the keyboard is on a file's Remove button: it stays there.
async function focus(checks) {
  const { page, flow, run } = checks;
  await saveFromUpload(checks, [await picture(checks, "side-view.png", 320), await picture(checks, "back.png", 330)]);
  const id = await flow.quoteId();
  await flow.toDashboard();
  const { letGo } = await hold(page, readsPictures);
  await run.openDashboardQuote(page, id, { picturesFollow: true });
  await run.openPanel(page, "images");
  const focused = () => page.evaluate(() => document.activeElement?.getAttribute("aria-label") || document.activeElement?.tagName);
  await page.locator('[aria-label="Remove back.png"]').focus();
  checks.expect(await marks(page), all("none", 3), "pictures on their way have marks");
  // Its place changes too: the file before it is taken out meanwhile.
  await page.evaluate(() => removeImageAt(1));
  checks.expect(await focused(), "Remove back.png", "the keyboard loses its place when another file is removed");
  letGo();
  await comesTrue(page, () => document.querySelectorAll("#fileList img.file-thumb").length === 2);
  checks.expect([await focused(), await marks(page)], ["Remove back.png", all("small", 2)], "the keyboard loses its place when the pictures arrive");
  await page.keyboard.press("Enter");
  checks.expect([await focused(), (await cards(page)).length], ["BODY", 1], "the keyboard after the file itself is removed");

  // A file saved while staff are on another step has its large tick once they come back.
  await flow.toDashboard();
  await run.buildToBasis(page);
  await run.openPanel(page, "images");
  await until(page, "small");
  const save = await hold(page, isSave);
  await choose(page, await picture(checks, "late.png", 340));
  await page.locator("#fileList .file-item").nth(1).waitFor();
  await run.openPanel(page, "basis");
  save.letGo();
  await flow.idle();
  await page.waitForTimeout(2500);
  await watchMarks(page);
  await run.openPanel(page, "images");
  await until(page, "small");
  checks.expect((await marksSeen(page)).map(([marks]) => marks.at(-1)).slice(-2), ["large", "small"], "a file saved while staff were on another step");
}

// The cards and the upload box while the open quote may only be read, as the server says for another person's quote.
const onlyRead = (page) => page.evaluate(() => {
  const draw = (viewOnly) => {
    state.quoteViewOnly = viewOnly;
    renderFiles();
  };
  draw(true);
  const seen = [window.readCards(), elements.dropTitle.textContent];
  draw(false);
  return seen;
});
const names = async (page) => (await cards(page)).map(([name]) => name);
const line = (page) => page.locator("#imageUploadStatus").textContent();
const box = (page) => page.evaluate(() => [elements.dropTitle.textContent, elements.imageInput.disabled]);
const savedNames = async (checks, id) => (await checks.quote(id)).draft_files.map((file) => file.name);

// A copy of a quote with 8 files that was deleted before its pictures came: each card has a cross, and the same files chosen
// again take their places, also with no free place left.
async function missing(checks) {
  const { page, flow, run } = checks;
  const more = [pdf("floor-plan.pdf"), BLEND];
  for (const width of [310, 320, 330, 340, 350]) more.push(await picture(checks, `side-${width}.png`, width));
  await saveFromUpload(checks, more);
  const id = await flow.quoteId();
  const eight = await names(page);
  checks.expect([eight.length, await box(page)], [8, ["Maximum reference files added", true]], "a full quote takes more files");

  const other = await run.signedInPage({ address: "203.0.113.71" }); // a browser that never had the files
  await canReadCards(other);
  const { letGo } = await hold(other, readsPictures);
  await run.openDashboardQuote(other, id, { picturesFollow: true });
  await run.openPanel(other, "images");
  await run.api(page, "DELETE", `${LIST}/${id}`);
  await page.context().close();
  checks.flow.page = other;
  letGo();
  await other.locator("#knownDetails").fill("Changed synthetic details");
  await other.locator("#knownDetails").press("Tab");
  await other.getByRole("button", { name: "Save as a new quote" }).click();
  await comesTrue(other, () => elements.excelGeneratingTitle.textContent === "Saved as a new quote" && !elements.excelGeneratingModal.hidden);
  await other.locator("#excelGeneratingCloseButton").click();
  await run.openPanel(other, "images");
  const copy = await flow.quoteId();
  const crosses = eight.map((name) => [name, "cross", MISSING]);
  checks.expect([copy !== id, await cards(other)], [true, crosses], "the files that are not in the copy");
  checks.expect(await box(other), ["Add more reference files", false], "Upload is off while a file is missing");
  await shot(checks, "missing");
  await flow.refresh();
  checks.expect([await cards(other), await box(other)], [crosses, ["Add more reference files", false]], "the missing files after a refresh");
  await checks.closeMessage();
  const [read, title] = await onlyRead(other);
  checks.expect([read.map(([, mark]) => mark), read.some(([, , words]) => words === MISSING), title], [all("none", 8), false, "Maximum reference files added"],
    "a quote staff may only read asks for its missing files");

  const at = (name) => eight.indexOf(name);
  const back = async (files, words) => {
    await choose(other, ...files);
    await comesTrue(other, () => !state.browserRecoveryFileOperations);
    checks.expect([await line(other), await names(other)], [words, eight], `after ${files.map((file) => file.name)}`);
  };
  await back([more[0]], "1 new reference file added.");
  checks.expect([await until(other, "large", at("floor-plan.pdf")), await until(other, "small", at("floor-plan.pdf"))], [true, true], "the PDF chosen again has no tick");
  await flow.idle();
  checks.expect(await savedNames(checks, copy), ["floor-plan.pdf"], "the PDF chosen again is not saved");
  await back([BLEND], "1 new reference file added.");
  checks.expect(await until(other, "small", at(BLEND.name)), true, "the 3D file chosen again has no tick");

  const ninth = await picture(checks, "ninth.png", 360);
  await back([ninth], "1 file skipped because the maximum is 8.");
  await checks.closeMessage();
  const render = { name: eight[0], mimeType: "image/png", buffer: await run.png(other, 800, 600) };
  await back([render, ...more.slice(2), ninth, more[0]], "6 new reference files added. 1 duplicate file skipped. 1 file skipped because the maximum is 8.");
  await checks.closeMessage();
  await comesTrue(other, () => window.readCards().every(([, mark]) => mark === "small"));
  await flow.idle();
  checks.expect([await marks(other), await box(other), (await savedNames(checks, copy)).sort()], [all("small", 8), ["Maximum reference files added", true], [...eight].sort()], "the copy with all its files back");
}

// A chosen PDF waits while a PDF of the quote is on its way. Its card is there at once; a refresh ends the wait, and the card
// says so until staff choose the file again.
async function waiting(checks) {
  const { page, flow, run } = checks;
  await saveFromUpload(checks);
  const other = await flow.quoteId();
  await flow.toDashboard();
  await saveFromUpload(checks, [pdf("floor-plan.pdf")]);
  const id = await flow.quoteId();
  const two = await names(page);
  const small = two.map((name) => [name, "small"]);
  const seen = async () => (await cards(page)).map(([name, mark]) => [name, mark]);
  const reopen = async (quote, options) => {
    await flow.toDashboard();
    await run.openDashboardQuote(page, quote, options);
    await run.openPanel(page, "images");
  };
  const openAgain = async () => {
    await flow.toDashboard();
    return opensWaiting(checks, id);
  };

  const first = await openAgain();
  await choose(page, pdf("stand.pdf", 2), await picture(checks, "side-view.png", 320), await picture(checks, "top-view.png", 330));
  await comesTrue(page, () => window.readCards().length === 5);
  const [stand] = (await cards(page)).slice(2);
  checks.expect([await seen(), stand, await page.evaluate(() => state.images.length)],
    [[...two, "stand.pdf", "side-view.png", "top-view.png"].map((name) => [name, "none"]), ["stand.pdf", "none", "PDF - 1 KB"], 2], "the cards of files that wait");
  await shot(checks, "waiting");
  await page.locator('[aria-label="Remove top-view.png"]').click();
  checks.expect(await names(page), [...two, "stand.pdf", "side-view.png"], "a waiting file is not removed by its X");
  await refreshesWaiting(checks, first);
  await comesTrue(page, () => window.readCards()[0]?.[1] === "small");
  const lost = ["stand.pdf", "side-view.png"].map((name) => [name, "cross", MISSING]);
  checks.expect([await seen(), (await cards(page)).slice(2)], [[...small, ["stand.pdf", "cross"], ["side-view.png", "cross"]], lost], "files whose wait a refresh ended");
  checks.expect(await savedNames(checks, id), two, "the quote's files after the refresh");

  checks.expect((await onlyRead(page))[0].map(([name, mark]) => [name, mark]), small, "a quote staff may only read shows files that were never added");

  // They belong to this quote: another one does not show them, nor lose them.
  await reopen(other);
  checks.expect(await seen(), [[two[0], "small"]], "another quote shows the files of this one");
  await flow.refresh();
  await reopen(id);
  checks.expect((await cards(page)).slice(2), lost, "the files that were not added are forgotten after another quote");
  await page.locator('[aria-label="Remove side-view.png"]').click();
  await choose(page, pdf("stand.pdf", 2));
  checks.expect([await until(page, "large"), await until(page, "small"), await seen()], [true, true, [...small, ["stand.pdf", "small"]]], "the lost PDF chosen again");
  await flow.idle();
  checks.expect(await savedNames(checks, id), [...two, "stand.pdf"], "the quote's files once the PDF is added");

  // Removed while they wait, files are not added later, and nothing waits for them.
  const second = await openAgain();
  await choose(page, pdf("third.pdf"));
  await page.locator('[aria-label="Remove third.pdf"]').click();
  checks.expect([await comesTrue(page, () => !state.browserRecoveryFileOperations), await line(page), (await cards(page)).length], [true, "", 3], "a file removed while it waits");
  await choose(page, pdf("fourth.pdf"));
  await page.locator('[aria-label="Remove fourth.pdf"]').waitFor();
  await page.evaluate(() => resetImagesDraft());
  checks.expect(await cards(page), [], "Reset Draft leaves a waiting file");
  second.letGo();
  await page.waitForTimeout(1000);
  checks.expect([await cards(page), await checks.said()], [[], ""], "files removed while they waited come back");

  // A new quote that has no number yet.
  await flow.toDashboard();
  await page.locator("#newQuoteButton").click();
  await page.evaluate(() => { File.prototype.arrayBuffer = () => new Promise(() => {}); });
  await choose(page, pdf("new.pdf"));
  await page.locator('[aria-label="Remove new.pdf"]').waitFor();
  await flow.refresh();
  checks.expect(await cards(page), [["new.pdf", "cross", MISSING]], "a PDF of a new quote whose read a refresh ended");
  await page.locator("#backToDashboardButton").click();
  await flow.listHere();
  await page.locator("#newQuoteButton").click();
  checks.expect(await cards(page), [], "the next new quote has the file of the one before");
}

// Another tab of the same browser, on the Dashboard. The checks go on in it.
async function openTab({ page, flow, run }) {
  const tab = await page.context().newPage();
  tab.on("pageerror", (error) => run.pageErrors.push(error.message));
  await tab.goto(run.server.baseUrl);
  flow.page = tab;
  await flow.loaded();
  await canReadCards(tab);
  await flow.listHere();
  return tab;
}

// The tab is gone, and the page that goes on can tell.
async function closeTab({ flow }, tab, page) {
  const id = await tab.evaluate(() => browserTabRecovery.id);
  await tab.close();
  flow.page = page;
  // Asked in a loop: waitForFunction takes an async answer for a yes.
  await page.evaluate(async (one) => {
    for (const until = Date.now() + 15000; await browserTabRecovery.find(one) === "open" && Date.now() < until;) await new Promise((resolve) => { setTimeout(resolve, 20); });
  }, id);
}

async function openOnUpload({ run }, tab, id) {
  await run.openDashboardQuote(tab, id);
  await run.openPanel(tab, "images");
}

const standings = async (tab) => (await cards(tab)).map(([name, mark]) => [name, mark]);
// What the page says over the quote, and whether it holds it back from saving.
const says = async (checks, tab) => [await tab.evaluate(() => (elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingTitle.textContent)),
  await tab.evaluate(() => quoteSaveConflict.held()), await checks.said()];
const QUIET = ["", false, ""];

// The tab is closed while a file is read, or its copy is about to go: the file's card is red where staff open the quote next,
// once, and the quote itself counts as saved all the time.
async function closed(checks) {
  const { page, flow } = checks;
  const LOST = ["stand.pdf", "cross", MISSING];
  await saveFromUpload(checks, [pdf("floor-plan.pdf")]);
  const id = await flow.quoteId();
  const small = (await cards(page)).map(([name]) => [name, "small"]);
  const open = (tab) => openOnUpload(checks, tab, id);
  const readsStand = async (tab) => {
    await choose(tab, pdf("stand.pdf", 2));
    await comesTrue(tab, () => window.readCards().length === 3);
  };

  // A tab that is still open keeps its file, and nothing says that the quote has changes there.
  await flow.toDashboard();
  await opensWaiting(checks, id);
  await readsStand(page);
  let tab = await openTab(checks);
  await open(tab);
  checks.expect([await standings(tab), await says(checks, tab)], [small, QUIET], "the quote beside a tab that still reads a file");
  await flow.toDashboard();

  // Closed, its last save stored but not answered: the next Modify quote shows the card, in the version somebody else saved
  // since, and says nothing of changes.
  const stored = new Promise((resolve) => {
    page.route(`**${LIST}`, async (one) => (isSave(one.request()) ? resolve((await one.fetch()).ok()) : one.fallback()));
  });
  await page.locator("#knownDetails").fill("Typed in the closed tab");
  checks.expect(await stored, true, "the closed tab's last save");
  await page.close();
  await changedElsewhere(checks, id, (other) => other.locator("#knownDetails").fill("Changed on another computer"));
  const { draft_version: theirs } = await checks.quote(id);
  await open(tab);
  checks.expect([await standings(tab), (await cards(tab)).at(-1), await tab.locator("#knownDetails").inputValue()],
    [[...small, ["stand.pdf", "cross"]], LOST, "Changed on another computer"], "the file of a closed tab is forgotten");
  checks.expect([await says(checks, tab), (await checks.quote(id)).draft_version], [QUIET, theirs], "a file that was not added makes the saved quote count as changed");

  // It stops no save, and once staff take the card away no tab asks for it again.
  await tab.locator("#knownDetails").fill("Changed here");
  await comesTrue(tab, () => Boolean(quoteSessionDraftSaveTimer || quoteSessionDraftSavePromise));
  await flow.idle();
  checks.expect([(await checks.quote(id)).draft_state.quoteDetails.project.known_details, await says(checks, tab)], ["Changed here", QUIET], "a red card stops a save");
  await tab.locator('[aria-label="Remove stand.pdf"]').click();
  await tab.close();
  tab = await openTab(checks);
  await open(tab);
  checks.expect([await standings(tab), await says(checks, tab)], [small, QUIET], "a card that staff took away comes back");

  // Nor for a file the quote got meanwhile, from another computer.
  await flow.toDashboard();
  await opensWaiting(checks, id);
  await readsStand(tab);
  await tab.close();
  await changedElsewhere(checks, id, (other) => choose(other, pdf("stand.pdf", 2)));
  tab = await openTab(checks);
  await open(tab);
  await until(tab, "small");
  checks.expect([await standings(tab), await says(checks, tab)], [[...small, ["stand.pdf", "small"]], QUIET], "a file that was added meanwhile is asked for");
  await tab.locator('[aria-label="Remove stand.pdf"]').click();
  await flow.idle();

  // Left for an empty new quote and the Dashboard: the card is still there after a refresh.
  await flow.toDashboard();
  const reading = await opensWaiting(checks, id);
  await readsStand(tab);
  await refreshesWaiting(checks, reading);
  await canReadCards(tab);
  await comesTrue(tab, () => window.readCards().at(-1)?.[1] === "cross");
  await flow.toDashboard();
  await tab.locator("#newQuoteButton").click();
  await tab.locator("#backToDashboardButton").click();
  await flow.listHere();
  await flow.refresh();
  await canReadCards(tab);
  await open(tab);
  checks.expect([await standings(tab), await says(checks, tab)], [[...small, ["stand.pdf", "cross"]], QUIET], "an empty new quote takes the card of the quote before with it");

  // Logout in another tab asks nothing for it, and the same person finds it after signing in again.
  const other = await openTab(checks);
  checks.expect((await new LogoutPage(other).press()).signedOut, true, "Logout asks about a file that was not added to a saved quote");
  await other.close();
  flow.page = tab;
  await tab.waitForURL((url) => ["/login", "/signed-out"].includes(url.pathname), { timeout: 30000 });
  await flow.signInAgain();
  await canReadCards(tab);
  if (await tab.evaluate(() => state.activeAppView) === "dashboard") await open(tab);
  checks.expect(await standings(tab), [...small, ["stand.pdf", "cross"]], "signing out in another tab takes the card away");
}

const red = (name) => [name, "cross"];
// Chooses a PDF whose read never ends.
async function onlyReads(tab, name) {
  await tab.evaluate(() => { File.prototype.arrayBuffer = () => new Promise(() => {}); });
  await choose(tab, pdf(name));
  await tab.locator(`[aria-label="Remove ${name}"]`).waitFor();
}
// The quote's known details on the page and on the server.
const knownDetails = async (checks, tab, id) => [await tab.locator("#knownDetails").inputValue(), (await checks.quote(id)).draft_state.quoteDetails.project.known_details];

// Closed tabs of one quote: its words that no save took come back first, and of a copy whose quote is saved only the names of
// the files that were not added. The tab that opens the quote keeps its own red cards.
async function closedTabs(checks) {
  const { page, flow } = checks;

  // This tab has a red card of another quote.
  await saveFromUpload(checks);
  const other = await flow.quoteId();
  const [[picture]] = await cards(page);
  await flow.toDashboard();
  await saveFromUpload(checks);
  const id = await flow.quoteId();
  await flow.toDashboard();
  const ownCard = async (how) => {
    await openOnUpload(checks, page, other);
    checks.expect(await standings(page), [[picture, "small"], red("own.pdf")], `the red card of this tab's other quote ${how}`);
    await flow.toDashboard();
  };
  await openOnUpload(checks, page, other);
  await onlyReads(page, "own.pdf");
  await flow.refresh();
  await flow.toDashboard();
  await ownCard("after a refresh");

  // Closed while it only reads a PDF, with the quote saved: nothing but the card comes, and the page does not load again for it.
  const tab = await openTab(checks);
  await openOnUpload(checks, tab, id);
  await onlyReads(tab, "first.pdf");
  await closeTab(checks, tab, page);
  await page.evaluate(() => { window.sameLoad = true; });
  await openOnUpload(checks, page, id);
  checks.expect([await standings(page), await says(checks, page), await page.evaluate(() => window.sameLoad === true)],
    [[[picture, "small"], red("first.pdf")], QUIET, true], "the file of a closed tab whose quote is saved");
  await flow.toDashboard();
  await ownCard("goes with a closed tab's card");

  // An older closed tab has words that no save took, a newer one only a red card.
  const older = await openTab(checks);
  await openOnUpload(checks, older, id);
  const newer = await openTab(checks);
  await openOnUpload(checks, newer, id);
  await older.route(`**${LIST}`, (one) => (isSave(one.request()) ? one.abort() : one.fallback()));
  await older.locator("#knownDetails").fill("Words of the older tab");
  await comesTrue(older, () => Boolean(state.quoteSaveUnanswered));
  await closeTab(checks, older, newer);
  await onlyReads(newer, "second.pdf");
  await closeTab(checks, newer, page);
  await openOnUpload(checks, page, id);
  await flow.idle();
  checks.expect([await knownDetails(checks, page, id), await standings(page), await says(checks, page)],
    [["Words of the older tab", "Words of the older tab"], [[picture, "small"], red("first.pdf"), red("second.pdf")], QUIET], "two closed tabs of one quote");

  // Once staff take the cards away, no closed tab brings them again.
  for (const name of ["first.pdf", "second.pdf"]) await page.locator(`[aria-label="Remove ${name}"]`).click();
  await flow.toDashboard();
  await openOnUpload(checks, page, id);
  checks.expect(await standings(page), [[picture, "small"]], "a card that staff took away comes back from a closed tab");
  await flow.toDashboard();
  await ownCard("goes with a closed tab's words");
}

// A tab with a red card is closed during its analysis, and the quote is changed on another computer: it opens as it is now.
async function closedAnalysis(checks) {
  const { page, flow, run } = checks;
  await saveFromUpload(checks);
  const id = await flow.quoteId();
  const [[picture]] = await cards(page);
  await onlyReads(page, "stand.pdf");
  await flow.refresh();
  // The analysis goes on all the time, for every tab.
  await page.context().route("**/api/jobs/*", (one) => (one.request().method() === "GET" ? one.fulfill({ status: 200, json: { status: "running", job: { status: "running" } } }) : one.fallback()));
  await page.locator("#sideNextButton").click();
  await page.locator("#analysisConfirmStartButton").click();
  checks.expect(await comesTrue(page, () => safeSessionJson()?.activeJob?.type === "draft" && safeSessionJson().activeJob.phase === "running"), true, "the tab's copy has no analysis");
  const tab = await openTab(checks);
  await closeTab(checks, page, tab);
  await changedElsewhere(checks, id, (elsewhere) => elsewhere.locator("#knownDetails").fill("Changed on another computer"));
  await run.openDashboardQuote(tab, id);
  await flow.idle();
  checks.expect([await says(checks, tab), await knownDetails(checks, tab, id)],
    [QUIET, ["Changed on another computer", "Changed on another computer"]], "a tab closed during its analysis");
  await run.openPanel(tab, "images");
  checks.expect(await standings(tab), [[picture, "small"], red("stand.pdf")], "the file of a tab closed during its analysis");
}

// The same for a new quote that was never saved: New Quote opens it again.
async function closedNew(checks) {
  const { page, flow, run } = checks;
  const context = page.context();
  await canReadCards(page);
  await page.locator("#newQuoteButton").click();
  await page.evaluate(() => { File.prototype.arrayBuffer = () => new Promise(() => {}); });
  await choose(page, pdf("new.pdf"));
  await page.locator('[aria-label="Remove new.pdf"]').waitFor();
  await page.close();
  const tab = await context.newPage();
  flow.page = tab;
  await tab.goto(run.server.baseUrl);
  await flow.loaded();
  await flow.listHere();
  await tab.locator("#newQuoteButton").click();
  await comesTrue(tab, () => state.activeAppView === "quote" && !state.isBooting && !appIsBusy());
  await tab.waitForTimeout(1500); // the page loads again with the closed tab's copy
  await flow.loaded();
  await canReadCards(tab);
  checks.expect(await cards(tab), [["new.pdf", "cross", MISSING]], "the new quote of a closed tab is forgotten");
  await checks.saidSomething(/^This new quote was left in another tab\./, "staff are not told where the new quote comes from");

  // The card stays with the quote when that gets its number with the first save.
  await choose(tab, await picture(checks, "front.png", 320));
  await comesTrue(tab, () => window.readCards().length === 2 && !state.browserRecoveryFileOperations);
  await tab.locator("#sideNextButton").click();
  await tab.locator("#analysisConfirmStartButton").waitFor({ timeout: 15000 });
  await tab.keyboard.press("Escape");
  await flow.idle();
  await flow.refresh();
  await comesTrue(tab, () => window.readCards()[0]?.[1] === "small");
  checks.expect((await cards(tab)).map(([name, mark]) => [name, mark]), [["front.png", "small"], ["new.pdf", "cross"]], "a new quote loses the card with its first save");

  // It came once: the next new quote is empty.
  await flow.toDashboard();
  await tab.locator("#newQuoteButton").click();
  checks.expect([await cards(tab), await checks.said()], [[], ""], "the closed tab's new quote opens again and again");
}

await new FinishedQuoteChecks("upload-marks").runPart({ saved, refused, unanswered, focus, missing, waiting, closed, closedTabs, closedAnalysis, closedNew });
