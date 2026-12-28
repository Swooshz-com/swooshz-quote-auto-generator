// The analysis waits for a file the page still reads, Upload says that one is being read or sent, and the clock of the
// analysis never goes back (#384 rows 46 and 47). What Upload counts and says of each file is in tests/test_upload_counts.py.
// Each part has a server and a browser of its own: node scripts/playwright-upload-reads.mjs <part> [piece of a check's name].
// Synthetic data and the mock AI only, no paid AI. Every check of the part runs and is reported, so a failure lists them all.
import { AnalysisCases, basisArrived, outcome, reply, settled } from "./lib/analysis-cases.mjs";
import { SyntheticQuoteRun, syntheticPdf } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("upload-reads");
const cases = new AnalysisCases(run, process.argv[3] || "");
const { result, failed } = cases;
const testCase = cases.testCase.bind(cases);
const START = "**/api/jobs";
const READING = "A file is still being read.";
const SENDING = "Sending your files.";
const ESTIMATE = "This will take about 10 to 15 mins.";
const SECOND = "second-render.png";
const HELD = { expectedStarts: 1 };

// From now on a chosen file is read only when the returned call lets it, as one that a phone must fetch first.
const holdReads = async (page, { broken = false } = {}) => {
  await page.evaluate((broken) => {
    const read = File.prototype.arrayBuffer;
    const released = new Promise((resolve) => { window.releaseReads = resolve; });
    File.prototype.arrayBuffer = async function arrayBuffer() {
      await released;
      if (broken) throw new Error("Synthetic read failure");
      return read.call(this);
    };
  }, broken);
  return () => page.evaluate(() => window.releaseReads());
};
const choose = async (page, file = {}) => page.locator("#imageInput").setInputFiles({ name: SECOND, mimeType: "image/png", buffer: await run.png(page, 640, 480), ...file });
const shown = (page) => page.evaluate(() => ({
  line: elements.imageUploadStatus.textContent, files: state.images.map((image) => image.name), view: state.activeAppView, running: state.isAnalysisRunning,
  wait: elements.dashboardLoadingModal.hidden ? "" : `${elements.dashboardLoadingTitle.textContent} ${elements.dashboardLoadingMessage.textContent}`,
  confirmOpen: !elements.analysisConfirmModal.hidden,
  popup: stepMessagePopup.isOpen() ? document.querySelector("#stepMessagePopupMessages").innerText.replace(/\s+/g, " ").trim() : "",
}));
const waits = (seen) => seen.wait === `${READING} The analysis can start when it has been read.` && !seen.confirmOpen && !seen.running;
const bothFiles = (sent) => JSON.parse(sent).payload.images.map((image) => image.name).join() === `upload-reads-render.png,${SECOND}`;
// A new quote with every step filled in, its second picture chosen but not read, on Quote Company.
const readyWhileReading = async (page, options) => {
  await run.buildToBasis(page, { startAnalysis: false });
  await page.keyboard.press("Escape");
  await run.openPanel(page, "images");
  const release = await holdReads(page, options);
  await choose(page);
  const chosen = await shown(page);
  await run.openPanel(page, "quote_company");
  return { release, chosen };
};
// The questions of a first analysis answered with Enter, a file chosen before that but not read.
const answersWhileReading = async (page, starts, file) => {
  await cases.askQuestions(page);
  await run.openPanel(page, "images");
  const release = await holdReads(page);
  await choose(page, file);
  await run.openPanel(page, "basis");
  await page.locator("#basisReviewSurface [data-clarification-index]").first().fill("2 metres");
  await page.keyboard.press("Enter");
  await page.waitForTimeout(400);
  return { release, waiting: { ...await shown(page), starts: starts.length } };
};
const confirmOpens = (page) => page.waitForFunction(() => !elements.analysisConfirmModal.hidden, null, { timeout: 15000 });

async function analysisWaits() {
  await testCase("nextWaitsForTheFileAndASecondPressStartsNothing", async (page, starts, sent) => {
    const { release, chosen } = await readyWhileReading(page);
    await page.locator("#sideNextButton").click();
    const waiting = await shown(page);
    await page.evaluate(() => { requestStartAnalysis(); handleDraftBasis(); });
    await page.waitForTimeout(400);
    const pressedAgain = { ...await shown(page), starts: starts.length };
    await release();
    await confirmOpens(page);
    const read = await shown(page);
    await page.locator("#analysisConfirmStartButton").click();
    await run.basisReady(page);
    return { ok: chosen.line === READING && waits(waiting) && waits(pressedAgain) && !pressedAgain.starts && read.line === "1 new reference file added." && !read.wait
      && bothFiles(sent[0]) && basisArrived(await outcome(page)), detail: { chosen, waiting, pressedAgain, read } };
  }, HELD);

  // The dialog was open before the read began.
  await testCase("runAnalysisWaitsForTheFile", async (page, starts, sent) => {
    await run.buildToBasis(page, { startAnalysis: false });
    const release = await holdReads(page);
    await choose(page);
    await page.locator("#analysisConfirmStartButton").click();
    await page.waitForTimeout(400);
    const waiting = { ...await shown(page), starts: starts.length };
    await release();
    await run.basisReady(page);
    return { ok: waits(waiting) && !waiting.starts && bothFiles(sent[0]), detail: { waiting } };
  }, HELD);

  // Enter, and Enter again while the page waits: one analysis, with all the first press sends.
  await testCase("answersWaitForTheFileAndASecondEnterChangesNothing", async (page, starts, sent) => {
    const { release, waiting } = await answersWhileReading(page, starts);
    await page.keyboard.press("Enter");
    await page.waitForTimeout(200);
    const pressedAgain = { ...await shown(page), starts: starts.length };
    await release();
    await page.waitForFunction(() => state.lineItems.length && !state.isAnalysisRunning, null, { timeout: 60000 });
    const { user_feedback: words, blocking_clarification_questions: asked } = JSON.parse(sent[1]).payload;
    const answers = asked.map((question) => question.answer).join();
    return { ok: waits(waiting) && waits(pressedAgain) && pressedAgain.starts === 1 && bothFiles(sent[1]) && answers === "2 metres"
      && words === "Use these clarification answers to generate the final Quote Basis.", detail: { waiting, pressedAgain, answers, words } };
  }, { expectedStarts: 2 });

  // Read, then refused for its pages: staff see that before they pay, and the next press goes on without the file.
  await testCase("aFileRefusedAfterItsReadStopsTheAnswers", async (page, starts, sent) => {
    const { release, waiting } = await answersWhileReading(page, starts, { name: "long.pdf", mimeType: "application/pdf", buffer: syntheticPdf(97) });
    await release();
    await page.waitForFunction(() => !appIsBusy() && !state.browserRecoveryFileOperations, null, { timeout: 15000 });
    await page.waitForTimeout(500);
    const after = { ...await shown(page), starts: starts.length, answer: await page.locator("#basisReviewSurface [data-clarification-index]").first().inputValue() };
    await page.locator("#basisReviewSurface button[type=submit]").click();
    await page.waitForFunction(() => state.lineItems.length && !state.isAnalysisRunning, null, { timeout: 60000 });
    return { ok: waits(waiting) && after.starts === 1 && !after.wait && !after.running && after.answer === "2 metres"
      && after.popup === "PDF references can have up to 96 pages in total across PDFs. Code: UPLOAD_LIMIT_EXCEEDED."
      && JSON.parse(sent[1]).payload.images.length === 1, detail: { waiting, after } };
  }, { expectedStarts: 2 });

  await testCase("aFileThatCannotBeReadStopsTheStart", async (page) => {
    const { release } = await readyWhileReading(page, { broken: true });
    await page.locator("#sideNextButton").click();
    const waiting = await shown(page);
    await release();
    await page.waitForFunction(() => !appIsBusy() && !state.browserRecoveryFileOperations, null, { timeout: 15000 });
    await page.waitForTimeout(300);
    const after = await shown(page);
    return { ok: waits(waiting) && !after.confirmOpen && !after.wait && after.popup.includes("could not be securely verified") && after.popup.endsWith("Code: FILE_UNREADABLE.")
      && !after.line.includes(READING), detail: { waiting, after } };
  }, { expectedStarts: 0 });

  await testCase("aSignInThatEndedMeanwhileAsksForItAndStartsNothing", async (page) => {
    const { release } = await readyWhileReading(page);
    await page.locator("#sideNextButton").click();
    const waiting = await shown(page);
    await page.context().clearCookies();
    await page.evaluate(() => getJson("/api/quote-sessions"));
    const ended = await page.evaluate(() => state.authenticationRecoveryRequested);
    await release();
    await page.waitForURL(/login/, { timeout: 30000 });
    return { ok: waits(waiting) && ended, detail: { waiting, ended } };
  }, { expectedStarts: 0 });
}

// Every change of the running banner: its words, its clock in seconds, and the start time the page keeps.
const watchBanner = (page) => page.evaluate(() => {
  window.bannerSeen = [];
  window.setInterval(() => {
    if (typeof state === "undefined" || !state.isAnalysisRunning || elements.aiFailureBanner.hidden) return;
    const [minutes, seconds] = document.querySelector("#analysisElapsed").textContent.replace("Elapsed ", "").split(":").map(Number);
    const now = JSON.stringify([elements.aiFailureBanner.querySelector(".ai-status-message").textContent, minutes * 60 + seconds, state.activeJob?.startedAt || ""]);
    if (window.bannerSeen.at(-1) !== now) window.bannerSeen.push(now);
  }, 50);
});
const bannerSeen = async (page) => (await page.evaluate(() => window.bannerSeen)).map((entry) => JSON.parse(entry));
const neverFalls = (seen) => seen.length > 1 && seen.every(([, elapsed], index) => !index || elapsed >= seen[index - 1][1]) && new Set(seen.map((entry) => entry[2])).size === 1;
const words = (seen) => seen.map(([text]) => text).filter((text, index, all) => text !== all[index - 1]).join("|");
const reopened = async (page) => {
  await page.reload();
  await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting, null, { timeout: 60000 });
};

async function analysisClock() {
  // The server takes the job late, as after large files, and its created_at is later than the press.
  await testCase("theBannerSaysSendingAndTheClockNeverFalls", async (page) => {
    await page.route(START, async (route) => { await page.waitForTimeout(3200); await route.continue(); });
    await run.buildToBasis(page, { startAnalysis: false });
    const finish = await cases.holdStatus(page);
    await watchBanner(page);
    await page.locator("#analysisConfirmStartButton").click();
    await page.waitForFunction(() => state.activeJob?.phase === "running", null, { timeout: 30000 });
    await page.waitForTimeout(1500);
    const seen = await bannerSeen(page);
    finish();
    await run.basisReady(page);
    return { ok: words(seen) === `${SENDING}|${ESTIMATE}` && neverFalls(seen) && seen.at(-1)[1] >= 4, detail: { seen } };
  });

  // Refreshed while the files are sent, and again once the server has the job.
  await testCase("aRefreshNeverSetsTheClockBack", async (page) => {
    const held = [];
    const hold = (route) => { held.push(route); };
    await page.route(START, hold);
    await run.buildToBasis(page, { startAnalysis: false });
    const finish = await cases.holdStatus(page);
    await page.locator("#analysisConfirmStartButton").click();
    await page.waitForFunction(() => state.activeJob?.phase === "starting", null, { timeout: 15000 });
    while (!held.length) await page.waitForTimeout(50);
    const pressedAt = await page.evaluate(() => state.activeJob.startedAt);
    await page.waitForTimeout(2200);
    await page.unroute(START, hold);
    await page.route(START, async (route) => { await page.waitForTimeout(1500); await route.continue(); });
    await reopened(page);
    await watchBanner(page);
    await page.waitForFunction(() => state.activeJob?.phase === "running", null, { timeout: 30000 });
    await page.waitForTimeout(700);
    const whileSent = await bannerSeen(page);
    await reopened(page);
    await watchBanner(page);
    await page.waitForTimeout(1300);
    const running = await bannerSeen(page);
    finish();
    await run.basisReady(page);
    const seen = [...whileSent, ...running];
    return { ok: words(whileSent) === `${SENDING}|${ESTIMATE}` && words(running) === ESTIMATE && neverFalls(seen) && seen[0][1] >= 2 && seen[0][2] === pressedAt,
      detail: { pressedAt, whileSent, running } };
  }, { expectedStarts: 2, expectedCalls: 1 });

  // Only reference files are said under the upload box, and a logo read at the same time leaves nothing there.
  await testCase("aLogoBeingReadIsNotSaidOnUpload", async (page) => {
    const { release, chosen } = await readyWhileReading(page);
    await page.locator("#headerLogoInput").setInputFiles({ name: "second-logo.png", mimeType: "image/png", buffer: await run.png(page, 200, 80) });
    await release();
    await page.waitForFunction(() => !state.browserRecoveryFileOperations && state.headerLogo?.name === "second-logo.png", null, { timeout: 15000 });
    const both = await shown(page);
    const releaseLogo = await holdReads(page);
    await page.locator("#headerLogoInput").setInputFiles({ name: "third-logo.png", mimeType: "image/png", buffer: await run.png(page, 210, 80) });
    const logoOnly = { ...await shown(page), reads: await page.evaluate(() => state.browserRecoveryFileOperations) };
    await releaseLogo();
    await settled(page);
    return { ok: chosen.line === READING && both.line === "1 new reference file added." && logoOnly.reads === 1 && logoOnly.line === both.line, detail: { chosen, both, logoOnly } };
  }, { expectedStarts: 0 });
}

const PARTS = { waits: analysisWaits, clock: analysisClock };
try {
  const part = PARTS[process.argv[2]];
  if (!part) throw new Error("no such part: " + process.argv[2]);
  await run.start(reply());
  await part();
  if (failed.length) throw new Error("upload read checks failed: " + JSON.stringify(failed, null, 1));
  if (!Object.keys(result.checks).length) throw new Error("no such check: " + process.argv[3]);
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
