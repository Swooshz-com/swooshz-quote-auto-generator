// Quote Basis click budget (#334): ticks and Xs must stay cheap on a real-sized quote.
// Extends the shared synthetic owner-UAT carrier with real-shaped groups (Matched, Review and
// Unmatched lines carrying server pricing offers, AI proposals, estimated sizes) and about 16 MB of
// reference files uploaded through the real intake. No live provider, live data or paid AI is used.
// It counts the work each click causes for 1.5 s after it, in which the deferred quote save must be
// sent, and until that save is answered, however slow the server is. It fails when a click rewrites
// files, copies them, saves more than once or late, or rebuilds the list.
// Anchor checks fail closed if the carrier changes. The page probes, the exact count checks and
// the click helpers live in scripts/lib/basis-click-probe.mjs, shared with Pass A of the
// live-data test; the timing checks below are this job's own.
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { spawn } from 'node:child_process';
import { freshBrowserRun } from './synthetic-browser-boundary.mjs';
const root = fileURLToPath(new URL('..', import.meta.url));
const evidence = process.env.SQAG_OWNER_UAT_EVIDENCE_ROOT || path.join(root, '_logs/browser/basis-click-budget');
const carrierRoot = await freshBrowserRun(evidence, 'carrier-');
let code = await fs.readFile(path.join(root, 'scripts/playwright-owner-uat-basis-repair.mjs'), 'utf8');
function replaceOnce(before, after) {
  if (code.split(before).length !== 2) throw new Error('Shared basis carrier anchor changed: ' + before.slice(0, 90));
  code = code.replace(before, after);
}
const local = (file) => JSON.stringify(pathToFileURL(path.join(root, 'scripts', file)).href);
replaceOnce('const sourceRoot = fileURLToPath(new URL("..", import.meta.url));', 'const sourceRoot = process.cwd();');
replaceOnce('import { signIn } from "./internal-password-browser-test.mjs";', `import { signIn } from ${local('internal-password-browser-test.mjs')};
import { CLICK_COUNT_BUDGET, PRICE_CHECKS, SMALL_CALLS_BYTES, blockButton, groupActions, installClickProbe, judgeClickCounts, judgeQuoteSizes, lineButton, linesIn, measureClicks, measureQuoteSizes, probeOpenQuote, quoteClickBudget, quoteSavePost, ticksInBrowserCopy, ticksInDraft } from ${local('lib/basis-click-probe.mjs')};`);
replaceOnce('import { SyntheticBrowserBoundary, freshBrowserRun } from "./synthetic-browser-boundary.mjs";',
  `import { SyntheticBrowserBoundary, freshBrowserRun } from ${local('synthetic-browser-boundary.mjs')};`);
// Real-shaped fillers: lines with a possible catalogue match (Review), bespoke lines with no catalogue
// match (Unmatched, with a server pricing offer), AI proposals, and catalogue lines whose size the AI
// predicted (Matched, shown as "Est.").
replaceOnce('  cases.push({ id: "filler-" + (index + 1), kind: "filler", section: catalog.find((item) => item.description.toLowerCase().includes(noun)).section, text: "Additional " + noun + " for zone " + (index + 1),',
  `  const shape = ["catalogue", "bespoke", "proposal", "estimate"][index % 4];
  const shapeItem = catalog.find((item) => item.description.toLowerCase().includes(noun));
  if (shape === "bespoke") { cases.push({ id: "filler-" + (index + 1), shape, kind: "filler", section: shapeItem.section, text: "Bespoke kinetic sculpture for zone " + (index + 1), quantity: 2, unit: "nos" }); continue; }
  if (shape === "proposal") { cases.push({ id: "filler-" + (index + 1), shape, kind: "filler", proposal: true, section: shapeItem.section, text: "Custom fabricated " + noun + " feature for zone " + (index + 1), quantity: 2, unit: "nos" }); continue; }
  cases.push({ shape, id: "filler-" + (index + 1), kind: "filler", section: shapeItem.section, text: "Additional " + noun + " for zone " + (index + 1),`);
replaceOnce('}\nif (sourceProvenance) cases.push(', `  if (shape === "estimate") Object.assign(cases[cases.length - 1], { kind: "confirm", estimated: true, claim: shapeItem.description.slice(shapeItem.description.indexOf(" ") + 1) });
}
if (sourceProvenance) cases.push(`);
replaceOnce('confidence_pct: 82 };', 'confidence_pct: 82, ...(entry.estimated ? { quantity_estimate: { quantity: entry.quantity, unit: entry.unit } } : {}) };');
// About 16 MB of reference files (as data URL text), uploaded through the real intake so the server holds them.
replaceOnce('  await page.locator("#imageInput").setInputFiles({ name: "owner-uat-synthetic-render.png", mimeType: "image/png", buffer: render });\n  await page.locator("#fileList .file-item").first().waitFor({ state: "visible" });',
  `  const extraRenders = [];
  for (let index = 0; index < 3; index++) extraRenders.push({ name: "click-budget-synthetic-render-" + (index + 1) + ".png", mimeType: "image/png", buffer: await noisePng(page, 2000 + index, 1500) });
  await page.locator("#imageInput").setInputFiles([{ name: "owner-uat-synthetic-render.png", mimeType: "image/png", buffer: render }, ...extraRenders]);
  await page.waitForFunction(() => document.querySelectorAll("#fileList .file-item").length === 4, null, { timeout: 60000 });`);
replaceOnce('try {\n  server = startServer();', 'carrier: try {\n  server = startServer();');
replaceOnce('  result.basisLines = draftLines.length;', `  result.basisLines = draftLines.length;
  {
    const budget = {
      ...CLICK_COUNT_BUDGET,
      // Time budgets at 4x CPU: 1.5x the worst of five runs of the fixed build (19 Nov 2026). Counts are
      // the exact checks; these catch a slowdown the counts miss. A slower runner may raise them by env.
      medianInputToPaintMs: Number(process.env.SQAG_CLICK_BUDGET_MEDIAN_MS || 480),
      maxInputToPaintMs: Number(process.env.SQAG_CLICK_BUDGET_MAX_MS || 552),
      clickFrameMs: Number(process.env.SQAG_CLICK_BUDGET_CLICK_FRAME_MS || 462),
      // Any frame after the click's own work, such as the deferred quote save.
      laterFrameMs: Number(process.env.SQAG_CLICK_BUDGET_LATER_FRAME_MS || 155),
      cpuThrottle: 4,
    };
    const failures = [];
    const check = (ok, message, detail) => { if (!ok) failures.push(message + (detail === undefined ? "" : ": " + JSON.stringify(detail))); };
    const quotePosts = [];
    page.on("request", (request) => {
      const post = quoteSavePost(request);
      if (post) quotePosts.push({ at: Date.now(), ...post });
    });

    // 1. Settle: the quote and every reference file are saved on the server and nothing is pending.
    const sessionId = await page.evaluate(async () => ensureQuoteSession({ quoteGenerated: false, synchronizeDraft: true }));
    assert(sessionId, "the settled quote was not saved");
    await finishPendingQuoteSaves(page, sessionId);
    const files = await page.evaluate(() => {
      const records = sessionFileRecordsFromDraft();
      return { count: records.length, dataUrlChars: records.reduce((total, record) => total + record.data_url.length, 0),
        onServer: draftFileContents.listIsConfirmed(state.quoteSessionId, records) };
    });
    assert(files.count >= 5 && files.dataUrlChars >= 16_000_000 && files.onServer, "the fixture lacks real-sized saved reference files", files);
    const shape = await page.evaluate(() => {
      const groups = {};
      for (const grid of document.querySelectorAll("#basisReviewSurface .basis-review-grid")) groups[grid.getAttribute("aria-label")] = grid.querySelectorAll("li[data-basis-key]").length;
      return { groups, estimated: document.querySelectorAll("#basisReviewSurface [data-basis-quantity-est]").length,
        proposals: document.querySelectorAll('#basisReviewSurface [data-basis-tag="Custom"]').length,
        lines: state.quoteBasisSections.flatMap((section) => section.lines || []).length };
    });
    assert(shape.lines >= 60 && shape.groups.Matched > 0 && shape.groups.Review > 0 && shape.groups.Unmatched >= 5
      && shape.estimated > 0 && shape.proposals > 0, "the fixture is not real-shaped", shape);
    result.clickBudget = { budget, files, shape, samples: [], bursts: [] };

    // 2. Probes (scripts/lib/basis-click-probe.mjs). Exact counts, then this job's time budgets.
    await installClickProbe(page);
    const judge = (sample, posts) => {
      judgeClickCounts(sample, posts, budget, check);
      const label = sample.group + ":" + sample.action;
      check(sample.clickFrames.every((ms) => ms <= budget.clickFrameMs), label + " took too long to handle the click", sample.clickFrames);
      check(sample.laterFrames.every((ms) => ms <= budget.laterFrameMs), label + " froze the page after the click", sample.laterFrames);
    };
    const measure = (group, action, clicks, expectedClicks = 1, touched = []) =>
      measureClicks(page, { group, action, clicks, expectedClicks, touched, quotePosts, judge });

    await cdp.send("Emulation.setCPUThrottlingRate", { rate: budget.cpuThrottle });
    // 3. Tick, X, block X and block tick in every group.
    for (const group of ["Matched", "Review", "Unmatched"]) {
      const lineId = (await linesIn(page, group, "filler-"))[0];
      assert(lineId, "no filler line in group", group);
      for (const [action, click] of groupActions(page, lineId)) result.clickBudget.samples.push(await measure(group, action, [click]));
    }
    // 4. A burst of five fast clicks on Unmatched lines arms one deferred quote save, not five.
    const unmatched = (await linesIn(page, "Unmatched", "filler-")).slice(0, 3);
    assert(unmatched.length === 3, "too few Unmatched lines for the burst", unmatched);
    result.clickBudget.bursts.push(await measure("Unmatched", "burst", [
      () => lineButton(page, unmatched[0], true), () => lineButton(page, unmatched[1], true), () => lineButton(page, unmatched[2], true),
      () => lineButton(page, unmatched[0], false), () => lineButton(page, unmatched[1], false),
    ], 5, unmatched));
    await cdp.send("Emulation.setCPUThrottlingRate", { rate: 1 });

    const samples = result.clickBudget.samples;
    const unmatchedSaves = samples.filter((sample) => sample.group === "Unmatched").reduce((total, sample) => total + sample.quoteSaves, 0);
    check(unmatchedSaves > 0, "no Unmatched click took the deferred quote save path, so the fixture does not test it", unmatchedSaves);
    check(result.clickBudget.bursts[0].quoteSaves === 1, "the Unmatched burst did not end in exactly one quote save", result.clickBudget.bursts[0].quoteSaves);
    // What one tick or X sends (#429): a line save of a few hundred bytes, where the whole quote was about 1.3 MB.
    const savedBytes = [...samples, ...result.clickBudget.bursts].flatMap((sample) => sample.savedRequestBytes);
    result.clickBudget.lineSaveBytes = { saves: savedBytes.length, maxBytes: Math.max(0, ...savedBytes) };
    const paints = samples.map((sample) => sample.inputToPaintMs).sort((a, b) => a - b);
    result.clickBudget.inputToPaint = { medianMs: paints[Math.floor(paints.length / 2)], maxMs: paints[paints.length - 1] };
    check(result.clickBudget.inputToPaint.medianMs <= budget.medianInputToPaintMs, "median click input-to-paint is over budget", result.clickBudget.inputToPaint);
    check(result.clickBudget.inputToPaint.maxMs <= budget.maxInputToPaintMs, "a click's input-to-paint is over budget", result.clickBudget.inputToPaint);

    // 5. The same quote reopened from the dashboard, as Pass A opens a real one, and grown to the size of
    // the largest real quote probed on the copy of live (#390 hold 8: 440,528 characters of browser copy).
    // A reopened quote's browser copy also holds the restore key, which the steps above never have.
    await finishPendingQuoteSaves(page, sessionId);
    assert(await page.evaluate(async (id) => {
      state.analysisFindings = Array.from({ length: 200 }, (_, index) => ({ text: "Synthetic finding " + (index + 1) + ": " + "the rear wall, the counter and the ceiling feature were read from the booth render. ".repeat(2), confidence_pct: 80 }));
      return await ensureQuoteSession({ quoteGenerated: false, synchronizeDraft: true }) === id;
    }, sessionId), "the grown quote was not saved");
    const freshPage = async () => {
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 60000 });
    };
    const openQuoteBasis = async () => {
      await page.evaluate(() => showDashboard());
      await page.locator('#dashboardSessionsList [data-quote-session-id="' + sessionId + '"]').waitFor({ state: "attached", timeout: 30000 });
      assert(await page.evaluate((id) => modifyDashboardQuote(id), sessionId) === true, "the quote did not reopen");
      // Its pictures follow it, and the page renders once when they are here: that is not part of a click.
      await page.evaluate(() => draftFileContents.picturesHere());
      assert(await page.evaluate(() => state.images.length > 0 && state.images.every(referenceFileHasPayload)), "the reopened quote's pictures did not arrive");
      await page.locator("#quoteBasisButton").click();
      await page.locator("#basisReviewSurface li[data-basis-key]").first().waitFor({ state: "visible", timeout: 30000 });
    };
    await freshPage();
    await openQuoteBasis();
    const reopened = result.clickBudget.reopened = {};
    // This synthetic quote's draft is 224,430 characters; a constant, so the app under test cannot raise it.
    const draftLimit = 240000;
    const reopenedProbe = await probeOpenQuote(page, { quotePosts, facts: reopened, draftLimit, check: (ok, message, detail) => check(ok, "reopened quote: " + message, detail) });
    assert(reopened.browser_copy_bytes >= 440528 && reopened.restored_key_bytes >= reopened.quote_bytes, "the reopened quote is smaller than the largest real one", reopened);
    check(reopened.bursts.some((burst) => burst.group === "Unmatched" && burst.quote_saves === 1), "the reopened quote's Unmatched burst did not end in exactly one quote save", reopened.bursts);

    // 6. A click on a line already in that state changes and writes nothing, and the probe says so.
    const faultLine = (await linesIn(page, "Unmatched"))[0];
    assert(faultLine, "the reopened quote has no Unmatched line for the fault checks");
    const clickOnce = (exclude, budget, caught, line = faultLine) => measureClicks(page, { group: "Unmatched", action: "fault", clicks: [() => lineButton(page, line, exclude)], quotePosts,
      judge: (sample, posts) => judgeClickCounts(sample, posts, budget, (ok, message) => { if (!ok) caught.push(message); }) });
    const idleCaught = [];
    const idle = [await clickOnce(true, reopenedProbe.budget, idleCaught), await clickOnce(true, reopenedProbe.budget, idleCaught)];
    check(idleCaught.length === 0 && idle[0].changingClicks === 1 && idle[1].idleClicks === 1 && idle[1].changingClicks === 0 && idle[1].quoteLocalStorageWrites === 0,
      "a second X on an excluded line is not recorded as a click with nothing to change", { idleCaught, idle: idle.map((sample) => [sample.changingClicks, sample.idleClicks, sample.quoteLocalStorageWrites]) });
    await clickOnce(false, reopenedProbe.budget, idleCaught);

    // 7. The faults the checks exist for, put into the page on this quote before its sizes are read, as a
    // faulty app would have them: each fails its own checks only. The last list is judged on the sizes alone.
    const tooMuch = "serialised too much data";
    const clickFaults = [
      ["no fault", "saveSessionState", "original();", []],
      ["a second copy of the quote per click", "saveSessionState", "original(); JSON.stringify(buildSessionSnapshot());", [tooMuch]],
      ["a second copy of the draft per click", "saveSessionState", "original(); JSON.stringify(currentQuoteSessionDraftState());", [tooMuch]],
      ["a second browser copy written per click", "saveSessionState", "original(); original();", ["more than once per click", "outside the click and its save", tooMuch]],
      ["a second copy of the draft per save", "saveQuoteSessionLineDecisions", "JSON.stringify(currentQuoteSessionDraftState()); return original();", [tooMuch]],
      ["a tick or X that saves the whole quote", "saveQuoteSessionLineDecisions", "const { lineDecisions, ...whole } = values[0]; return saveQuoteSessionDraftState(whole);", ["saved the whole quote instead of only its lines"]],
      ["a changed quote never written to the browser copy", "saveSessionState", "", ["without writing it to browser storage"]],
      ["a change only its save writes to the browser copy", "syncControlStates", "const real = window.saveSessionState; window.saveSessionState = () => {}; try { return original(); } finally { window.saveSessionState = real; }", ["without writing it to browser storage"]],
      ["a click the app ignores", "applyBasisTag", "", ["changed nothing although a line"]],
      ["a plan that finds nothing to change", "planBasisTagChanges", "return null;", ["changed nothing although a line"]],
      ["a save sent late", "queueQuoteSessionDraftStateSave", "return original({ ...values[0], delay: 2500 });", ["sent a quote save after the"]],
      ["the restore key in the workspace view", "buildWorkspaceViewSnapshot", "return { ...original(), restoreKey: state.quoteSessionRestoredDraftKey };", ["the workspace view holds more", tooMuch]],
    ];
    const sizeFaults = [
      ["a second draft in the workspace view", "buildWorkspaceViewSnapshot", "return { ...original(), quoteDraft: currentQuoteSessionDraftState() };", ["the workspace view holds more"]],
      ["the draft twice in the browser copy", "buildSessionSnapshot", "const copy = original(); return { ...copy, again: { ...copy, quoteSessionRestoredDraftKey: '' } };", ["holds the quote more than once beside its restore key"]],
      ["a second restore key in the browser copy", "buildSessionSnapshot", "const copy = original(); return { ...copy, again: copy.quoteSessionRestoredDraftKey };", ["holds the quote more than once beside its restore key"]],
      ["a restore key that holds the quote twice", "buildSessionSnapshot", "const copy = original(); return { ...copy, quoteSessionRestoredDraftKey: copy.quoteSessionRestoredDraftKey + copy.quoteSessionRestoredDraftKey };", ["restore key is larger than one copy"]],
      ["the analysis snapshot twice in the draft", "buildSessionSnapshot", "const copy = original(); return { ...copy, originalAnalysisSnapshot: { ...copy.originalAnalysisSnapshot, again: copy.originalAnalysisSnapshot } };", ["the draft is larger than the quote"]],
    ];
    const tryFaults = async (faults, { line, limit, facts }) => { for (const [fault, name, body, expected, sizesOnly] of faults) {
      await page.evaluate(({ name, body }) => {
        const real = window[name];
        const faulty = new Function("original", "values", body);
        window.__withoutFault = () => { window[name] = real; };
        window[name] = function (...values) { return faulty((...other) => real.apply(this, other.length ? other : values), values); };
      }, { name, body });
      const caught = [];
      const sizes = await measureQuoteSizes(page);
      judgeQuoteSizes(sizes, limit, (ok, message) => { if (!ok) caught.push(message); });
      if (!sizesOnly) for (const exclude of [true, false]) await clickOnce(exclude, quoteClickBudget(sizes), caught, line);
      await page.evaluate(() => window.__withoutFault());
      facts.push({ fault, caught });
      check(expected.every((text) => caught.some((message) => message.includes(text))) && caught.every((message) => expected.some((text) => message.includes(text))),
        "the click budget did not catch " + fault, caught);
    } };
    await tryFaults([...clickFaults, ...sizeFaults.map((entry) => [...entry, true])], { line: faultLine, limit: draftLimit, facts: reopened.faults = [] });

    // 8. The same quote confirmed, so it has Output rows, and reopened from the dashboard (#260 row 26): every
    // Unmatched line X'd, every other line ticked, a block at a time.
    await freshPage();
    await openQuoteBasis();
    const beforeTicks = await measureQuoteSizes(page);
    for (const group of ["Matched", "Review", "Unmatched"]) for (const lineId of await page.evaluate((name) => [...document.querySelectorAll('#basisReviewSurface .basis-review-grid[aria-label="' + name + '"] .basis-review-item')]
      .map((block) => block.querySelector("li[data-basis-key]")?.dataset.basisKey).filter(Boolean), group)) {
      await (await blockButton(page, lineId, group === "Unmatched" ? "Exclude" : "Include")).click();
      await page.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
    }
    // What those clicks wrote stays inside what the sizes before them allowed for, also once the whole quote was saved: the
    // browser copy then holds it in its restore key too (#260 row 28).
    assert(await page.evaluate(async (id) => await ensureQuoteSession({ quoteGenerated: false, synchronizeDraft: true }) === id, sessionId), "the ticked quote was not saved");
    const afterTicks = await measureQuoteSizes(page);
    const wrote = Object.fromEntries(["quote_bytes", "basis_bytes", "browser_copy_bytes"].map((name) => [name, afterTicks[name] - beforeTicks[name]]));
    result.clickBudget.ticksWrote = { ...wrote, allowed: { basis_flags_bytes: beforeTicks.basis_flags_bytes, draft: ticksInDraft(beforeTicks), browser_copy: ticksInBrowserCopy(beforeTicks) } };
    check(wrote.basis_bytes <= beforeTicks.basis_flags_bytes && wrote.quote_bytes <= ticksInDraft(beforeTicks) + SMALL_CALLS_BYTES && wrote.browser_copy_bytes <= ticksInBrowserCopy(beforeTicks) + SMALL_CALLS_BYTES,
      "ticks and Xs wrote more than the allowance for them", result.clickBudget.ticksWrote);
    const blocked = await page.evaluate(() => basisConfirmBlockReason());
    assert(!blocked, "the quote cannot be confirmed", blocked);
    await page.locator("#sideNextButton").click();
    await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
    await finishPendingQuoteSaves(page, sessionId);
    assert(await page.evaluate(async (id) => await ensureQuoteSession({ quoteGenerated: true, synchronizeDraft: true }) === id, sessionId), "the confirmed quote was not saved");
    await openQuoteBasis();
    const output = result.clickBudget.output = { faults: [] };
    const matched = (await linesIn(page, "Matched"))[0];
    // Its draft is 332,153 characters, and 379,000 once a tick has set its Output rows aside; a constant, as above.
    const outputLimit = 420000;
    await installClickProbe(page);

    // What a click and its line save spend on price checks, so the allowance stays true to the page.
    const spentOnPriceChecks = async (which) => {
      await page.evaluate(() => {
        const real = window.pricingAuthorityContextMatches;
        window.__priceChecks = { characters: 0 };
        window.pricingAuthorityContextMatches = function (...values) {
          const stringify = JSON.stringify;
          JSON.stringify = function (...inner) { const text = stringify.apply(this, inner); window.__priceChecks.characters += text.length; return text; };
          try { return real.apply(this, values); } finally { JSON.stringify = stringify; }
        };
        window.__withoutPriceCount = () => { window.pricingAuthorityContextMatches = real; };
      });
      const sizes = await measureQuoteSizes(page);
      await page.evaluate(() => { window.__priceChecks.characters = 0; });
      const costed = [];
      await clickOnce(true, quoteClickBudget(sizes), costed, matched);
      const spent = { characters: await page.evaluate(() => { window.__withoutPriceCount(); return window.__priceChecks.characters; }), allowed: PRICE_CHECKS * sizes.price_check_bytes };
      await clickOnce(false, quoteClickBudget(sizes), costed, matched);
      check(costed.length === 0, "a click on a quote in Output went over: " + which, costed);
      check(sizes.price_checked_rows >= 20, "the quote has too few Output rows to test their allowance: " + which, sizes);
      check(spent.characters <= spent.allowed && spent.characters * 1.25 >= spent.allowed,
        "the allowance for price checks no longer fits what the page spends on them: " + which, spent);
      return spent;
    };
    output.priceChecks = await spentOnPriceChecks("as confirmed");

    // With Output rows too, one extra copy fails, and so does a whole-quote save by a click that leaves Output alone.
    const leavesOutput = ["no fault", "a second copy of the draft per click", "a second copy of the draft per save", "a tick or X that saves the whole quote"];
    const inRenderedRows = ["the quote among the rendered Output rows", "buildSessionSnapshot", "const copy = original(); return { ...copy, pricingMatches: [...copy.pricingMatches, copy.quoteSessionRestoredDraftKey] };", ["rendered Output rows are larger"], true];
    await tryFaults([...clickFaults.filter(([fault]) => leavesOutput.includes(fault)), inRenderedRows], { line: matched, limit: outputLimit, facts: output.faults });
    check(output.faults.length === leavesOutput.length + 1, "a fault check for a quote in Output is missing", output.faults.length);

    // A price given for the bracketed words of the same item still stands, and the page looks at it twice (#260 row 28): a
    // healthy quote. The same page looking at every price once more is a fault, with or without such rows.
    const bracketed = (on) => page.evaluate((on) => {
      if (!on) return window.__plainWords();
      const rows = state.outputRows.filter((row) => row.pricing_authority?.variant === "catalog");
      const words = rows.map((row) => row.pricing_authority.context.description);
      window.__plainWords = () => rows.forEach((row, at) => { row.pricing_authority.context.description = words[at]; });
      rows.forEach((row, at) => { row.pricing_authority.context.description = "[ " + words[at] + " ]"; if (!normalizeOutputPricingAuthority(row.pricing_authority, row)) row.pricing_authority.context.description = words[at]; });
      return rows.filter((row, at) => row.pricing_authority.context.description !== words[at]).length;
    }, on);
    const checkedAgain = ["every price checked once more", "pricingAuthorityContextMatches", "original(); return original();", [tooMuch]];
    output.price_faults = [];
    await tryFaults([checkedAgain], { line: matched, limit: outputLimit, facts: output.price_faults });
    output.bracketedRows = await bracketed(true);
    check(output.bracketedRows >= 10, "the quote has too few rows whose price was given for bracketed words", output.bracketedRows);
    output.bracketedPriceChecks = await spentOnPriceChecks("prices given for bracketed words");
    await tryFaults([checkedAgain], { line: matched, limit: outputLimit, facts: output.price_faults });
    await bracketed(false);
    check(output.price_faults.length === 2, "a fault check of the price checks is missing", output.price_faults.length);

    // Staff delete a row on Output: the X and the tick of its line save the whole quote, which is right (#260 row 27).
    await page.locator("#outputButton").click();
    const gone = await page.evaluate(() => { const at = state.outputRows.findLastIndex((row) => row.pricing_keyword); return { at, line: state.outputRows[at].source_basis_line_id }; });
    await page.locator('[data-output-delete-row="' + gone.at + '"]').click();
    await page.locator("#confirmOutputDeleteButton").click();
    await finishPendingQuoteSaves(page, sessionId);
    await page.locator("#quoteBasisButton").click();
    await page.locator("#basisReviewSurface li[data-basis-key]").first().waitFor({ state: "visible" });
    const back = [];
    const backSamples = [await clickOnce(true, quoteClickBudget(await measureQuoteSizes(page)), back, gone.line), await clickOnce(false, quoteClickBudget(await measureQuoteSizes(page)), back, gone.line)];
    check(back.length === 0 && backSamples.every((sample) => sample.deletedRowLines === 1) && backSamples[0].savedRequestBytes[0] > CLICK_COUNT_BUDGET.postedBytesPerLineSave,
      "a line whose row was deleted in Output reads as a fault", { back, samples: backSamples.map((sample) => [sample.deletedRowLines, sample.savedRequestBytes]) });
    // With that row gone, a whole-quote save by a click on any other line still fails.
    assert(gone.line !== matched, "the deleted row is the other line's own");
    await tryFaults(clickFaults.filter(([fault]) => ["no fault", "a tick or X that saves the whole quote"].includes(fault)), { line: matched, limit: outputLimit, facts: output.deleted_row_faults = [] });
    check(output.deleted_row_faults.length === 2, "a fault check beside a deleted row is missing", output.deleted_row_faults.length);

    // The first tick on an Unmatched line sets Output aside and saves the whole quote; the next clicks send only their lines.
    await probeOpenQuote(page, { quotePosts, facts: output, draftLimit: outputLimit, check: (ok, message, detail) => check(ok, "quote in Output: " + message, detail) });
    const single = output.samples.filter((sample) => sample.action.startsWith("line_"));
    const setAside = output.samples.filter((sample) => sample.output_set_aside);
    check(setAside.length === 1 && setAside[0].group === "Unmatched" && setAside[0].action === "line_tick" && setAside[0].quote_saves === 1
      && setAside[0].saved_request_bytes[0] > output.after_output_set_aside.quote_bytes, "the tick that sets Output aside did not save the whole quote once", setAside);
    check(single.filter((sample) => !sample.output_set_aside).every((sample) => sample.saved_request_bytes.every((bytes) => bytes <= CLICK_COUNT_BUDGET.postedBytesPerLineSave))
      && output.samples.at(-1).saved_request_bytes.length === 1 && output.samples.at(-1).saved_request_bytes[0] <= CLICK_COUNT_BUDGET.postedBytesPerLineSave,
    "a click that leaves Output alone sent more than its lines", output.samples.map((sample) => sample.saved_request_bytes));
    result.clickBudget.failures = failures;
    assert(pageErrors.length === 0, "page errors", pageErrors);
    result.status = failures.length ? "FAIL" : "PASS";
    await writeJson("result.json", result);
    console.log(JSON.stringify(result.clickBudget, null, 2));
    if (failures.length) process.exitCode = 1;
  }
  break carrier;`);
const runtime = path.join(carrierRoot, 'basis-click-budget-carrier.mjs');
await fs.writeFile(runtime, code);
const child = spawn(process.execPath, [runtime, '--lines=60', '--latency-ms=100', '--fresh-analysis', ...process.argv.slice(2)], {
  cwd: root, windowsHide: true, stdio: 'inherit',
  env: { ...process.env, SQAG_OWNER_UAT_EVIDENCE_ROOT: carrierRoot },
});
const exitCode = await new Promise((resolve) => child.once('exit', resolve));
process.exitCode = exitCode ?? 1;
