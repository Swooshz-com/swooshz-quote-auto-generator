// The file cards on Upload say whether each file is saved with the quote or missing (#429), as staff see it: a large tick for
// two seconds and then a small one, a cross that stays, and nothing while it is not known. Each part is a run of its own on
// database storage, as live keeps quotes: node scripts/playwright-upload-marks.mjs <part>. Made-up files, loopback only, no paid AI.
import path from "node:path";
import { FinishedQuoteChecks } from "./lib/finished-quote.mjs";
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
  await page.route(`**${LIST}**`, async (route) => {
    if (waits(route.request())) await free;
    return route.fallback().catch(() => {}); // the page may be gone by now
  });
  return letGo;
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

// A new quote with a picture and these files, saved as Next saves it, and left on Upload.
async function saveFromUpload({ page, flow, run }, references = [], atUpload = undefined) {
  await page.addInitScript(`window.readCards = ${readCards}`);
  await page.evaluate(`window.readCards = ${readCards}`);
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
  const letGo = await hold(page, isSave);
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
}

// The pictures of a quote arrive while the keyboard is on a file's Remove button: it stays there.
async function focus(checks) {
  const { page, flow, run } = checks;
  await saveFromUpload(checks, [await picture(checks, "side-view.png", 320), await picture(checks, "back.png", 330)]);
  const id = await flow.quoteId();
  await flow.toDashboard();
  const letGo = await hold(page, readsPictures);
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
}

await new FinishedQuoteChecks("upload-marks").runPart({ saved, refused, focus });
