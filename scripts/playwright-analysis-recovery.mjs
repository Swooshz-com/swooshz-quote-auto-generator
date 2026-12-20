// A running analysis survives a bad status answer (#209). A proxy page, a cut-short answer or a server error on a status
// check keeps the job and asks again, with a limit; at the limit the page says so and Re-Analyse checks the same job
// again. A lost answer to the start request is asked for under the ID the page sent. A kept analysis is used only while
// the files and details are the ones it was started with; changed, the page says so and a new analysis starts. What the
// result is checked for is in playwright-analysis-results.mjs. Every case counts the job starts and the AI calls: one of
// each unless it says otherwise.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
import { AnalysisCases, JOB_STATUS as status, basisArrived, json, line, outcome, proxyPage, reply, settled } from "./lib/analysis-cases.mjs";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("analysis-recovery");
const only = process.argv[2] || "";
const cases = new AnalysisCases(run, only);
const { result, failed } = cases;
const testCase = cases.testCase.bind(cases);
const start = cases.start.bind(cases);
const toLimit = cases.toLimit.bind(cases);
const answerQuestions = cases.answerQuestions.bind(cases);
const answeredToLimit = cases.answeredToLimit.bind(cases);
const cutShort = async (route) => {
  const body = await (await route.fetch()).text();
  await route.fulfill({ status: 200, contentType: "application/json", body: body.slice(0, Math.floor(body.length / 2)) });
};
const BAD_STATUS_ANSWERS = {
  serverError500: json(500, { status: "failed", errors: ["Synthetic server error"] }),
  gateway502: proxyPage(502),
  unavailable503: proxyPage(503),
  proxyPage200: proxyPage(200),
  cutShortJson: cutShort,
  emptyObject: json(200, {}),
  proxyNotFound: proxyPage(404),
};

try {
  await run.start(reply());

  for (const [name, answer] of Object.entries(BAD_STATUS_ANSWERS)) {
    await testCase(`badStatusAnswerAskedAgain:${name}`, async (page) => {
      let bad = 0;
      await page.route(status, (route) => (bad < 2 ? (bad += 1, answer(route)) : route.continue()));
      await start(page);
      await settled(page);
      const seen = await outcome(page);
      return { ok: bad === 2 && basisArrived(seen), detail: { bad, seen } };
    });
  }

  for (const [name, checkAgain] of [["reAnalyse", (page) => page.locator("#analyseAgainButton").click()], ["refresh", (page) => page.reload()]]) {
    await testCase(`limitReachedKeepsTheJob:${name}`, async (page, starts) => {
      let asked = 0;
      await page.route(status, (route) => { asked += 1; return proxyPage(502)(route); });
      await start(page);
      await settled(page);
      const limit = await outcome(page);
      await page.unroute(status);
      const startsAtLimit = starts.length;
      await checkAgain(page);
      await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && (state.lineItems.length || !elements.analysisConfirmModal.hidden),
        null, { timeout: 30000 }).catch(() => {});
      await settled(page);
      const after = await outcome(page);
      return { ok: asked > 1 && asked <= 10 && limit.job === starts[0] && /still be running/.test(limit.popup) && /Re-Analyse/.test(limit.popup)
        && startsAtLimit === 1 && !after.confirmOpen && basisArrived(after), detail: { asked, limit, after } };
    });
  }

  for (const [name, lose] of [["connectionLost", (route) => route.abort("connectionreset")], ["gateway502", proxyPage(502)], ["proxyPage200", proxyPage(200)]]) {
    await testCase(`lostStartAnswerFindsTheJob:${name}`, async (page) => {
      await page.route("**/api/jobs", async (route) => { await route.fetch(); await lose(route); });
      await start(page);
      await settled(page);
      const seen = await outcome(page);
      return { ok: basisArrived(seen), detail: { seen } };
    });
  }

  // The lost start reached the server, but its first lookup finds no job yet (the app's own 404): the page asks again.
  await testCase("lostStartAnswerJobNotKnownYet", async (page) => {
    await page.route("**/api/jobs", async (route) => { await route.fetch(); await route.abort("connectionreset"); });
    let unknown = 0;
    await page.route(status, async (route) => {
      if (unknown) return route.continue();
      unknown += 1;
      const notYet = await route.fetch({ url: route.request().url().replace(/job-[A-Za-z0-9_-]+$/, "job-notstartedyet0000") });
      return route.fulfill({ response: notYet });
    });
    await start(page);
    await settled(page);
    const seen = await outcome(page);
    return { ok: unknown === 1 && basisArrived(seen), detail: { unknown, seen } };
  });

  await testCase("lostStartAnswerAndNoStatusKeepsTheJob", async (page, starts) => {
    await page.route("**/api/jobs", async (route) => { await route.fetch(); await route.abort("connectionreset"); });
    await page.route(status, proxyPage(503));
    await start(page);
    await settled(page);
    const limit = await outcome(page);
    await page.unroute("**/api/jobs");
    await page.unroute(status);
    await page.locator("#analyseAgainButton").click();
    await page.waitForFunction(() => state.lineItems.length || !elements.analysisConfirmModal.hidden, null, { timeout: 30000 }).catch(() => {});
    await settled(page);
    const after = await outcome(page);
    return { ok: limit.job === starts[0] && /still be running/.test(limit.popup) && basisArrived(after), detail: { limit, after } };
  });

  // A kept analysis is used only for the files and details it was started with (#209). After the status limit staff
  // change something and go on: the page says why it does not use it, asks the analysis question where it would, and a
  // new analysis gets the changed input. Nothing changed: the kept job is used, with no second start.
  const reAnalyseToLimit = async (page) => {
    await run.buildToBasis(page);
    await settled(page);
    await page.route(status, proxyPage(502));
    await cases.reAnalyse(page);
    return toLimit(page);
  };
  const startToLimit = async (page) => {
    await page.route(status, proxyPage(502));
    await start(page);
    return toLimit(page);
  };
  const otherBooth = async (page) => ({ name: "other-booth.png", mimeType: "image/png", buffer: await run.png(page, 500, 320) });
  const CHANGED = /files or details changed after the last analysis started/;
  // The new analysis's basis arrived; the note on why it started may still be fading.
  const arrivedAfterNote = (seen) => basisArrived({ ...seen, popup: CHANGED.test(seen.popup) ? "" : seen.popup });
  // What the press led to: the analysis question (then started), or the kept job checked again.
  const afterPress = async (page) => {
    await page.waitForFunction(() => !elements.analysisConfirmModal.hidden || state.isAnalysisRunning || state.lineItems.length, null, { timeout: 20000 });
    const asked = await outcome(page);
    if (asked.confirmOpen) await page.locator("#analysisConfirmStartButton").click();
    await page.waitForFunction(() => state.lineItems.length && !state.isAnalysisRunning, null, { timeout: 60000 }).catch(() => {});
    await settled(page);
    return { asked, after: await outcome(page) };
  };
  await testCase("keptJobInputsChanged:imageReplacedThenNext", async (page, starts, sent) => {
    const limit = await startToLimit(page);
    await run.openPanel(page, "images");
    await page.locator("#fileList .file-item button").first().click();
    await page.waitForFunction(() => !state.images.length);
    await page.locator("#imageInput").setInputFiles([await otherBooth(page)]);
    await page.waitForFunction(() => state.images.length === 1);
    await settled(page);
    await run.openPanel(page, "quote_company");
    await page.locator("#sideNextButton").click();
    const { asked, after } = await afterPress(page);
    return { ok: limit.job === starts[0] && asked.confirmOpen && CHANGED.test(asked.popup) && Boolean(sent[1]?.includes("other-booth.png"))
      && !sent[1]?.includes("analysis-recovery-render.png") && arrivedAfterNote(after) && !after.filesChanged, detail: { limit, asked, after } };
  }, { expectedStarts: 2 });

  await testCase("keptJobInputsChanged:imageAddedThenReAnalyse", async (page, starts, sent) => {
    const limit = await reAnalyseToLimit(page);
    await run.openPanel(page, "images");
    await page.locator("#imageInput").setInputFiles([await otherBooth(page)]);
    await page.waitForFunction(() => state.images.length === 2);
    await settled(page);
    await run.openPanel(page, "basis");
    await page.locator("#analyseAgainButton").click();
    const { asked, after } = await afterPress(page);
    return { ok: limit.job === starts[1] && asked.confirmOpen && CHANGED.test(asked.popup) && Boolean(sent[2]?.includes("other-booth.png"))
      && arrivedAfterNote(after) && !after.filesChanged, detail: { limit, asked, after } };
  }, { expectedStarts: 3 });

  // A refresh after the change does not use the kept job either: the quote stays as it was, still marked as changed.
  await testCase("keptJobInputsChanged:imageAddedThenRefresh", async (page, starts) => {
    const limit = await reAnalyseToLimit(page);
    await run.openPanel(page, "images");
    await page.locator("#imageInput").setInputFiles([await otherBooth(page)]);
    await page.waitForFunction(() => state.images.length === 2);
    await settled(page);
    await page.reload();
    await settled(page);
    const after = await outcome(page);
    return { ok: limit.job === starts[1] && !after.job && !after.running && after.filesChanged && after.lines.includes(line.id)
      && CHANGED.test(after.popup), detail: { limit, after } };
  }, { expectedStarts: 2 });

  await testCase("keptJobInputsChanged:knownDetailsThenReAnalyse", async (page, starts, sent) => {
    const limit = await reAnalyseToLimit(page);
    await run.openPanel(page, "images");
    await page.locator("#knownDetails").fill("Synthetic booth 9m x 4m with a counter.");
    // Known details are part of the Customer step's save, so staff go on with Next to Quote Basis.
    for (const panel of ["customer", "quote_company", "basis"]) {
      await page.locator("#sideNextButton").click();
      await page.waitForFunction((name) => state.activeSidePanel === name && !appIsBusy(), panel, { timeout: 30000 });
    }
    await settled(page);
    await page.locator("#analyseAgainButton").click();
    const { asked, after } = await afterPress(page);
    return { ok: limit.job === starts[1] && asked.confirmOpen && CHANGED.test(asked.popup) && Boolean(sent[2]?.includes("Synthetic booth 9m x 4m"))
      && arrivedAfterNote(after), detail: { limit, asked, after } };
  }, { expectedStarts: 3 });

  await testCase("keptJobInputsChanged:clarificationAnswer", async (page, starts, sent) => {
    const limit = await answeredToLimit(page, "1 metre");
    const told = page.waitForFunction((pattern) => new RegExp(pattern).test(document.querySelector("#stepMessagePopup")?.innerText || ""),
      CHANGED.source, { timeout: 15000 }).then(() => true, () => false);
    await answerQuestions(page, "3 metres");
    const { after } = await afterPress(page);
    return { ok: limit.job === starts[1] && await told && Boolean(sent[2]?.includes("3 metres")) && !sent[2]?.includes("1 metre") && arrivedAfterNote(after),
      detail: { limit, after } };
  }, { expectedStarts: 3 });

  // Nothing changed: the kept job is checked again and its result used, with no question and no second start.
  await testCase("keptJobUnchanged:clarificationAnswer", async (page, starts) => {
    const limit = await answeredToLimit(page, "1 metre");
    await answerQuestions(page, "1 metre");
    const { asked, after } = await afterPress(page);
    return { ok: limit.job === starts[1] && !asked.confirmOpen && !CHANGED.test(asked.popup) && basisArrived(after), detail: { limit, asked, after } };
  }, { expectedStarts: 2 });

  await testCase("keptJobUnchanged:reAnalyseOnAQuote", async (page, starts) => {
    const limit = await reAnalyseToLimit(page);
    await page.locator("#analyseAgainButton").click();
    const { asked, after } = await afterPress(page);
    return { ok: limit.job === starts[1] && !asked.confirmOpen && !CHANGED.test(asked.popup) && basisArrived(after), detail: { limit, asked, after } };
  }, { expectedStarts: 2 });

  await testCase("keptJobUnchanged:next", async (page, starts) => {
    const limit = await startToLimit(page);
    await run.openPanel(page, "quote_company");
    await page.locator("#sideNextButton").click();
    const { asked, after } = await afterPress(page);
    return { ok: limit.job === starts[0] && !asked.confirmOpen && !CHANGED.test(asked.popup) && basisArrived(after), detail: { limit, asked, after } };
  });

  result.failed = failed;
  if (failed.length) throw new Error("analysis recovery checks failed: " + JSON.stringify(failed, null, 1));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
