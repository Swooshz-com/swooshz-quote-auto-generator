// A finished analysis is checked the same with and without a refresh while it ran (#209): the result meets the same
// checks either way, and one with no usable quote basis leaves the quote as it was. A lost or kept job is in
// playwright-analysis-recovery.mjs. Every case counts the job starts and the AI calls: one of each.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
import { AnalysisCases, basisArrived, outcome, questions, reply, settled } from "./lib/analysis-cases.mjs";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("analysis-results");
const only = process.argv[2] || "";
const cases = new AnalysisCases(run, only);
const { result, failed } = cases;
const check = cases.check.bind(cases);
const testCase = cases.testCase.bind(cases);
const start = cases.start.bind(cases);
const holdStatus = cases.holdStatus.bind(cases);
const findings = [{ id: "finding-1", text: "Synthetic finding kept with the quote", confidence_pct: 90 }];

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
  if (failed.length) throw new Error("analysis result checks failed: " + JSON.stringify(failed, null, 1));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
