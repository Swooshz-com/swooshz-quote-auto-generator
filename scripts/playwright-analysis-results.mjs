// A finished analysis is checked the same with and without a refresh while it ran (#209): the result meets the same
// checks either way, and one with no usable quote basis leaves the quote as it was. A lost or kept job is in
// playwright-analysis-recovery.mjs. Every case counts the job starts and the AI calls: one of each.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
import { AnalysisCases, basisArrived, outcome, questions, reply, settled } from "./lib/analysis-cases.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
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

// Four parts of a booth, each in a section of its own: three from the price list, one the price list does not have.
const NAMED_PRICE = 12.5;
const NAMED_NOTE = "Password board: the cookie token beside the secret door is not readable.";
const namedLines = [["cookie", "Cookie Counter", "synthetic cookie jar"], ["token", "Token Desk", "synthetic token tray"],
  ["secret", "Secret Garden", "synthetic secret drawer"], ["password", "Password", "synthetic password board"]].map(([word, title, item]) => ({
  id: word + "-line", title, text: "nos. " + item, price: word === "password" ? 0 : NAMED_PRICE, key: word === "password" ? "" : `synthetic-${word}` }));
const namedReply = reply({
  quote_basis_sections: namedLines.map(({ id, text, title, key }) => ({ id: title.toLowerCase().replace(/ /g, "-"), title,
    lines: [{ id, tag: "Include", text, quantity: 4, unit: "nos", confidence_pct: 95, pricing_keyword: key }] })),
  line_items: namedLines.map(({ id, text, title, key }) => ({ source_basis_line_id: id, section: title, description: text, quantity: 4, unit: "nos", pricing_keyword: key })),
});
const catalogueItems = namedLines.filter(({ key }) => key).map(({ text, title, key, price }, index) => ({
  id: key, section: title, description: text, unit_hint: "nos", sale_unit_price: price, internal_cost: price, gst_multiplier: 1, markup_multiplier: 1,
  remarks: [], aliases: [], extra_values: [], match_terms: [], object_families: [], category_order: 90 + index, item_order: 1, default_quantity: 1, default_quote_amount: price }));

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
  await run.start(reply(), { catalogueItems });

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
    // A question may hold a word for a secret too (#445).
    questions: { finish: (job) => ({ ...job, result: { ...job.result, analysis_findings: findings, blocking_clarification_questions: [{ ...questions[0], id: "token", question: NAMED_NOTE }], quote_basis_sections: [], line_items: [] } }),
      expect: (seen) => seen.questions.join() === NAMED_NOTE && seen.findings.length === 1 && /Clarification Questions/.test(seen.surface) && !seen.items },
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

  // The names a booth's parts have may also be words for secrets (#445): the analysis shows as any other, with its lines,
  // notes and prices, after a refresh and through to the Excel.
  const staff = new OutputStaff(run);
  const complete = (seen) => namedLines.every(({ id, title, text, price }) => seen.titles.includes(title) && seen.shown.includes(id)
    && seen.lines.some((entry) => entry[0] === id && entry[1].includes(text) && entry[2] === 4 && entry[3] === "nos") && (seen.prices[id] ?? 0) === price)
    && seen.findings.includes(NAMED_NOTE) && !seen.running && !seen.banner && !seen.popup;
  const basis = (page) => page.evaluate(() => ({
    titles: state.quoteBasisSections.map((section) => section.title),
    lines: state.quoteBasisSections.flatMap((section) => (section.lines || []).map((entry) => [entry.id || "", entry.text, Number(entry.quantity), entry.unit])),
    prices: Object.fromEntries(state.lineItems.map((item) => [item.source_basis_line_id, item.pricing_authority?.price ?? null])),
    shown: [...document.querySelectorAll("#basisReviewSurface li[data-basis-key]")].filter((row) => row.getClientRects().length).map((row) => row.dataset.basisKey),
    findings: state.analysisFindings.map((finding) => finding.text), running: state.isAnalysisRunning,
    banner: elements.aiFailureBanner.hidden ? "" : elements.aiFailureBanner.innerText.trim(),
    popup: document.querySelector("#stepMessagePopup")?.hidden === false ? document.querySelector("#stepMessagePopup").innerText.trim() : "",
  }));
  const withNote = (job) => ({ ...job, result: { ...job.result, analysis_findings: [{ id: "token-note", text: NAMED_NOTE, confidence_pct: 90 }] } });
  for (const refresh of [false, true]) {
    await testCase(`secretWordNames:${refresh ? "afterRefresh" : "noRefresh"}`, async (page) => {
      await run.setScenario(namedReply);
      await finishAnalysis(page, { refresh, finish: withNote });
      const arrived = await basis(page);
      if (!complete(arrived)) return { ok: false, detail: { arrived } };
      await page.reload();
      await settled(page);
      const reloaded = await basis(page);
      await staff.toOutput(page);
      const { output } = await staff.quoteOnScreen(page);
      await staff.downloadExcel(page, `named-${refresh}.xlsx`);
      // The line the price list does not have is ticked with its price left for later. The second start is the Excel's.
      return { ok: complete(reloaded) && namedLines.every(({ id, price }) => output[id]?.[2] === (price || null) && output[id][3] === 4), detail: { arrived, reloaded, output } };
    }, { expectedStarts: 2, expectedCalls: 1 });
  }

  // A finished result the page cannot show (a section under an id no quote can hold) is a failed analysis like any other: it says so, the quote stays as it was, and nothing starts it again, after another refresh either.
  for (const refresh of [false, true]) {
    await testCase(`unusableResultFails:${refresh ? "afterRefresh" : "noRefresh"}`, async (page, starts) => {
      await run.setScenario(reply());
      await run.buildToBasis(page);
      await settled(page);
      // A refresh may give a row's fields in another order.
      const quote = () => page.evaluate(() => JSON.stringify([state.quoteBasisSections, state.quoteBasis, state.lineItems, state.analysisFindings, state.originalAnalysisSnapshot,
        state.lastAnalysisMode, state.boothDimensions, state.blockingClarificationQuestions], (_key, value) => (isPlainObject(value) ? Object.fromEntries(Object.entries(value).sort()) : value)));
      const before = await quote();
      await run.setScenario(reply({
        quote_basis_sections: [{ id: "stands", title: "Stands", lines: [{ id: "stand", tag: "Include", text: "synthetic display stand", quantity: 1, unit: "nos", confidence_pct: 95 }] }],
        line_items: [{ source_basis_line_id: "stand", section: "Stands", description: "synthetic display stand", quantity: 1, unit: "nos" }],
      }));
      const logged = [];
      page.on("request", (request) => { if (new URL(request.url()).pathname === "/api/log") logged.push(request.postData() || ""); });
      // Its notes and size are fine: they must not reach the quote without its lines.
      // The server gives every section an id a quote can hold (#445 row 30), so the bad one is put in on its way to the page.
      const release = await holdStatus(page, (job) => ({ ...job, result: { ...job.result, analysis_findings: findings, project: { ...job.result.project, booth_width: 9 },
        quote_basis_sections: job.result.quote_basis_sections.map((section) => (section.title === "Stands" ? { ...section, id: "prototype" } : section)) } }));
      await cases.reAnalyse(page);
      await page.waitForFunction(() => state.activeJob?.phase === "running", null, { timeout: 30000 });
      if (refresh) {
        await page.reload();
        await page.waitForFunction(() => typeof state !== "undefined" && state.isAnalysisRunning, null, { timeout: 30000 });
      }
      release();
      await settled(page);
      const seen = await outcome(page);
      const after = await quote();
      const said = seen.popup.startsWith("AI analysis failed.") && /Code: ANALYSIS_FAILED/.test(seen.popup) && !seen.banner && !seen.job && !seen.running && seen.stage !== "analyzing";
      const reference = /ERR-[0-9A-F]+/.exec(seen.popup)?.[0] || "";
      const quiet = logged.length === 1 && Boolean(reference) && logged[0].includes(reference) && !/prototype|stand|unsafe/i.test(logged[0]);
      await page.reload();
      await settled(page);
      const later = await outcome(page);
      return { ok: said && quiet && after === before && later.lines.join() === seen.lines.join() && !later.job && !later.running && !later.banner && starts.length === 2,
        detail: { seen, later, logged, ...(after === before ? {} : { before, after }) } };
    }, { expectedStarts: 2 });
  }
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
