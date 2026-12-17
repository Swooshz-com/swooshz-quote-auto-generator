// A running analysis survives a bad status answer, and a resumed one is checked like a normal one (#209). A proxy page,
// a cut-short answer or a server error on a status check keeps the job and asks again, with a limit; at the limit the
// page says so and Re-Analyse checks the same job again. A lost answer to the start request is asked for under the ID
// the page sent. After a refresh mid-analysis the result meets the same checks as without one, and a result with no
// usable quote basis leaves the quote as it was. Every case counts the job starts and the AI calls: one of each.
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
const only = process.argv[2] ? new RegExp(process.argv[2]) : null;
const testCase = async (name, body) => {
  if (only && !only.test(name)) return;
  const page = await run.signedInPage({ address: `198.51.100.${1 + Object.keys(result.checks).length % 250}` });
  const starts = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && new URL(request.url()).pathname === "/api/jobs") starts.push(request.postDataJSON()?.job_id);
  });
  const callsBefore = await aiCalls();
  try {
    const { ok, detail } = await body(page, starts);
    const calls = await aiCalls() - callsBefore;
    check(name, ok && starts.length === 1 && calls === 1, { ...detail, starts, calls });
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

  // The same result with and without a refresh in between: what staff are left with is the same.
  const DIFFERENT_RUN = (job) => ({ ...job, result: { ...job.result, generation_run_id: "run-" + "0".repeat(32) } });
  const CHANGED_REFERENCE = (job) => ({ ...job, result: { ...job.result, pricing_reference_basis: { ...job.result.pricing_reference_basis, digest_sha256: "0".repeat(64) } } });
  const results = {
    kept: { highQuality: true, finish: (job) => ({ ...job, result: { ...job.result, analysis_findings: findings } }),
      expect: (seen) => basisArrived(seen) && seen.findings.length === 1 && seen.mode === "high_quality" && Boolean(seen.run) },
    otherRun: { finish: DIFFERENT_RUN, expect: (seen) => !seen.lines.length && !seen.items && seen.popup.startsWith("AI analysis failed.") && !seen.run },
    changedReference: { finish: CHANGED_REFERENCE, expect: (seen) => !seen.lines.length && !seen.items && seen.stage === "details_review" && Boolean(seen.banner) },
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
    if (only && !only.test(name)) continue;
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
