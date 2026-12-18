// A running analysis survives a bad status answer, and a resumed one is checked like a normal one (#209). A proxy page,
// a cut-short answer or a server error on a status check keeps the job and asks again, with a limit; at the limit the
// page says so and Re-Analyse checks the same job again. A lost answer to the start request is asked for under the ID
// the page sent. After a refresh mid-analysis the result meets the same checks as without one, and a result with no
// usable quote basis leaves the quote as it was. A kept analysis is used only while the files and details are the ones it
// was started with; changed, the page says so and a new analysis starts. Every case counts the job starts and the AI
// calls: one of each unless it says otherwise.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
import fs from "node:fs/promises";
import path from "node:path";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("analysis-recovery");
const line = { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm",
  keyword: "synthetic-floors-synthetic-carpet-tile" };
const reply = (changes = {}) => ({ raw: {
  analysis_findings: [], blocking_clarification_questions: [],
  project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [{ id: "synthetic-floors", title: line.section, lines: [
    { id: line.id, tag: "Include", text: line.text, quantity: line.quantity, unit: line.unit, confidence_pct: 95, pricing_keyword: line.keyword }] }],
  line_items: [{ source_basis_line_id: line.id, section: line.section, description: line.text, quantity: line.quantity, unit: line.unit,
    pricing_keyword: line.keyword }],
  ...changes,
} });
const findings = [{ id: "finding-1", text: "Synthetic finding kept with the quote", confidence_pct: 90 }];
const questions = [{ id: "counter", question: "Counter size: how wide is the synthetic counter?", reason: "Synthetic", answer_type: "text", choices: [] }];

const result = { checks: {} };
const failed = [];
const check = (name, ok, detail) => {
  result.checks[name] = Boolean(ok);
  if (!ok) failed.push({ name, detail });
};
// One case's failure (a wait that times out on the old build) is recorded and the next case still runs.
const only = process.argv[2] || "";
const testCase = async (name, body, { expectedStarts = 1 } = {}) => {
  if (!name.includes(only)) return;
  const page = await run.signedInPage({ address: `198.51.100.${1 + Object.keys(result.checks).length % 250}` });
  const starts = [];
  const sent = [];
  page.on("request", (request) => {
    if (request.method() !== "POST" || new URL(request.url()).pathname !== "/api/jobs") return;
    starts.push(request.postDataJSON()?.job_id);
    sent.push(request.postData() || "");
  });
  const callsBefore = await aiCalls();
  try {
    const { ok, detail } = await body(page, starts, sent);
    const calls = await aiCalls() - callsBefore;
    check(name, ok && starts.length === expectedStarts && calls === expectedStarts, { ...detail, starts, calls });
  } catch (error) {
    check(name, false, { error: String(error?.message || error).slice(0, 500), starts, page: await outcome(page).catch(() => null) });
  } finally {
    await page.unrouteAll({ behavior: "ignoreErrors" });
    await page.context().close();
  }
};
const aiCalls = async () => JSON.parse(await fs.readFile(path.join(run.runRoot, "mock-provider-count.json"), "utf8").catch(() => "{}")).mock_invocations || 0;

const PROXY_PAGE = "<!doctype html><title>Synthetic proxy</title><h1>The service is not answering</h1>";
const page200 = (status) => (route) => route.fulfill({ status, contentType: "text/html", body: PROXY_PAGE });
const json = (status, body) => (route) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
const cutShort = async (route) => {
  const body = await (await route.fetch()).text();
  await route.fulfill({ status: 200, contentType: "application/json", body: body.slice(0, Math.floor(body.length / 2)) });
};
const BAD_STATUS_ANSWERS = {
  serverError500: json(500, { status: "failed", errors: ["Synthetic server error"] }),
  gateway502: page200(502),
  unavailable503: page200(503),
  proxyPage200: page200(200),
  cutShortJson: cutShort,
  emptyObject: json(200, {}),
  proxyNotFound: page200(404),
};

const outcome = (page) => page.evaluate(() => ({
  stage: state.workflowStage, running: state.isAnalysisRunning, job: state.activeJob?.id || "", aiFailed: state.aiFailed,
  lines: state.quoteBasisSections.flatMap((section) => section.lines || []).map((row) => row.id), items: state.lineItems.length,
  findings: state.analysisFindings.map((finding) => finding.text), questions: state.blockingClarificationQuestions.map((entry) => entry.question),
  mode: state.lastAnalysisMode, run: currentGenerationContext().run_id,
  popup: document.querySelector("#stepMessagePopup")?.hidden === false ? document.querySelector("#stepMessagePopup").innerText.trim() : "",
  banner: elements.aiFailureBanner.hidden ? "" : elements.aiFailureBanner.innerText.trim(),
  surface: elements.basisReviewSurface.innerText.trim().slice(0, 200), confirmOpen: !elements.analysisConfirmModal.hidden,
  filesChanged: referenceFilesChangedSinceAnalysis(),
}));
const settled = (page) => page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy()
  && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
const basisArrived = (seen) => seen.lines.includes(line.id) && seen.items > 0 && !seen.job && !seen.popup;
const start = async (page, { highQuality = false } = {}) => {
  await run.buildToBasis(page, { startAnalysis: false });
  await page.locator(highQuality ? "#analysisConfirmHighQualityButton" : "#analysisConfirmStartButton").click();
  await page.waitForFunction(() => state.isAnalysisRunning, null, { timeout: 15000 });
};
const status = "**/api/jobs/job-*";

// What the page is told of a job while held: the real job, still running.
const holdStatus = async (page, finish = (job) => job) => {
  const held = { open: false };
  const handler = async (route) => {
    const job = await (await route.fetch()).json();
    const done = !["queued", "running"].includes(job.status);
    if (held.open && done) return route.fulfill({ json: finish(job) });
    const { result: _result, ...running } = job;
    return route.fulfill({ json: { ...running, status: "running" } });
  };
  await page.route(status, handler);
  return () => { held.open = true; };
};
// Starts an analysis and lets its (changed) result arrive, with or without a refresh in between.
const finishAnalysis = async (page, { refresh, finish, highQuality }) => {
  const release = await holdStatus(page, finish);
  const asked = page.waitForResponse((response) => response.url().includes("/api/jobs/job-"), { timeout: 60000 });
  await start(page, { highQuality });
  await asked;
  if (refresh) {
    await page.reload();
    await page.waitForFunction(() => typeof state !== "undefined" && state.isAnalysisRunning, null, { timeout: 30000 });
  }
  release();
  await settled(page);
  return outcome(page);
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
      await page.route(status, (route) => { asked += 1; return page200(502)(route); });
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

  for (const [name, lose] of [["connectionLost", (route) => route.abort("connectionreset")], ["gateway502", page200(502)], ["proxyPage200", page200(200)]]) {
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
    await page.route(status, page200(503));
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
  const toLimit = async (page) => {
    await page.waitForFunction(() => !state.isAnalysisRunning, null, { timeout: 60000 });
    await settled(page);
    const limit = await outcome(page);
    await page.unroute(status);
    return limit;
  };
  const reAnalyseToLimit = async (page) => {
    await run.buildToBasis(page);
    await settled(page);
    await page.route(status, page200(502));
    await page.locator("#analyseAgainButton").click();
    await page.locator("#analysisConfirmStartButton").click();
    await page.waitForFunction(() => state.isAnalysisRunning, null, { timeout: 15000 });
    return toLimit(page);
  };
  const startToLimit = async (page) => {
    await page.route(status, page200(502));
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
  const answerQuestions = async (page, answer) => {
    await page.locator("#basisReviewSurface [data-clarification-index]").first().fill(answer);
    await page.locator("#basisReviewSurface button[type=submit]").click();
  };
  // Questions first: the first analysis only asks how wide the counter is.
  const askQuestions = async (page) => {
    await page.route(status, async (route) => {
      const job = await (await route.fetch()).json();
      if (job.result) job.result = { ...job.result, blocking_clarification_questions: questions, quote_basis_sections: [], line_items: [] };
      return route.fulfill({ json: job });
    });
    await start(page);
    await page.waitForFunction(() => state.blockingClarificationQuestions.length && !state.isAnalysisRunning, null, { timeout: 60000 });
    await settled(page);
    await page.unroute(status);
  };
  const answeredToLimit = async (page, answer) => {
    await askQuestions(page);
    await page.route(status, page200(502));
    await answerQuestions(page, answer);
    await page.waitForFunction(() => state.isAnalysisRunning, null, { timeout: 15000 });
    return toLimit(page);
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

  // The same result with and without a refresh in between: what staff are left with is the same.
  const DIFFERENT_RUN = (job) => ({ ...job, result: { ...job.result, generation_run_id: "run-" + "0".repeat(32) } });
  const CHANGED_REFERENCE = (job) => ({ ...job, result: { ...job.result, pricing_reference_basis: { ...job.result.pricing_reference_basis, digest_sha256: "0".repeat(64) } } });
  const results = {
    kept: { highQuality: true, finish: (job) => ({ ...job, result: { ...job.result, analysis_findings: findings } }),
      expect: (seen) => basisArrived(seen) && seen.findings.length === 1 && seen.mode === "high_quality" && Boolean(seen.run) },
    otherRun: { finish: DIFFERENT_RUN, expect: (seen) => !seen.lines.length && !seen.items && seen.popup.startsWith("AI analysis failed.") && !seen.run },
    changedReference: { finish: CHANGED_REFERENCE, expect: (seen) => !seen.lines.length && !seen.items && seen.stage === "details_review"
      && /Code: PRICING_REFERENCE_UNAVAILABLE\.$/.test(seen.popup) },
    noItems: { finish: (job) => ({ ...job, result: { ...job.result, line_items: [] } }),
      expect: (seen) => !seen.lines.length && !seen.items && seen.popup.startsWith("AI analysis failed.") },
    noBasis: { finish: (job) => ({ ...job, result: { ...job.result, quote_basis_sections: [], quote_basis: {} } }),
      expect: (seen) => !seen.lines.length && !seen.items && seen.popup.startsWith("AI analysis failed.") },
    questions: { finish: (job) => ({ ...job, result: { ...job.result, analysis_findings: findings, blocking_clarification_questions: questions, quote_basis_sections: [], line_items: [] } }),
      expect: (seen) => seen.questions.length === 1 && seen.findings.length === 1 && /Clarification Questions/.test(seen.surface) && !seen.items },
    // Only questions and nothing to quote: the server already refuses it, and both ways show that same error.
    questionsOnly: { scenario: reply({ blocking_clarification_questions: questions, quote_basis_sections: [], line_items: [] }),
      expect: (seen) => !seen.questions.length && !seen.items && Boolean(seen.popup) },
  };
  const left = {};
  for (const [name, { scenario, finish, highQuality, expect }] of Object.entries(results)) {
    for (const refresh of [false, true]) {
      await testCase(`resultChecked:${name}:${refresh ? "afterRefresh" : "noRefresh"}`, async (page) => {
        await run.setScenario(scenario || reply());
        const seen = await finishAnalysis(page, { refresh, finish, highQuality });
        left[name] = [...(left[name] || []), seen.popup.replace(/ERR-[0-9A-F]+/g, "ERR")];
        return { ok: expect(seen), detail: { seen } };
      });
    }
  }
  if (left.questionsOnly) check("questionsOnlySaysTheSameBothWays", left.questionsOnly.length === 2 && left.questionsOnly[0] === left.questionsOnly[1], left.questionsOnly);
  await run.setScenario(reply());

  // Re-Analyse on a quote that has a basis: a result with nothing to quote is refused and the basis stays.
  for (const refresh of [false, true]) {
    const name = `emptyResultLeavesTheQuote:${refresh ? "afterRefresh" : "noRefresh"}`;
    if (!name.includes(only)) continue;
    const page = await run.signedInPage({ address: `198.51.100.${refresh ? 251 : 252}` });
    try {
      await run.buildToBasis(page);
      await settled(page);
      const before = await outcome(page);
      const release = await holdStatus(page, (job) => ({ ...job, result: { ...job.result, line_items: [], quote_basis_sections: [], quote_basis: {} } }));
      await page.locator("#analyseAgainButton").click();
      await page.locator("#analysisConfirmStartButton").click();
      await page.waitForFunction(() => state.activeJob?.phase === "running", null, { timeout: 30000 });
      if (refresh) {
        await page.reload();
        await page.waitForFunction(() => typeof state !== "undefined" && state.isAnalysisRunning, null, { timeout: 30000 });
      }
      release();
      await settled(page);
      const after = await outcome(page);
      check(name, after.lines.join() === before.lines.join() && after.items === before.items && after.popup.startsWith("AI analysis failed.")
        && after.surface.includes("Quote Basis"), { before, after });
    } catch (error) {
      check(name, false, String(error?.message || error).slice(0, 500));
    } finally {
      await page.unrouteAll({ behavior: "ignoreErrors" });
      await page.context().close();
    }
  }

  result.failed = failed;
  if (failed.length) throw new Error("analysis recovery checks failed: " + JSON.stringify(failed, null, 1));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
