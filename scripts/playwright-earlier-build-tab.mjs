// A tab still open on the earlier build while other tabs load this one, as on the day of a release (#209). The earlier
// build keeps its file store open, so a delete of that store stays pending until the tab closes, and every later open
// waits behind the delete. Here a page holds that store the same way. On each path that clears the store (the boot
// clean-up, a tab adopting the earlier build's copy, another sign-in's files, Logout) a new tab and a refresh must still
// open, and what the earlier build saves afterwards must not be lost. When the store answers late, boot goes on without it: another
// sign-in's file found late still removes what other tabs left, and this tab keeps its quote.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
import { signIn } from "./internal-password-browser-test.mjs";
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("earlier-build-tab");
const BOOT_LIMIT_MS = 20000;
const otherTab = "f".repeat(32);
const line = { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm",
  keyword: "synthetic-floors-synthetic-carpet-tile" };
const scenario = { raw: {
  analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
  quote_basis_sections: [{ id: "synthetic-floors", title: line.section, lines: [
    { id: line.id, tag: "Include", text: line.text, quantity: line.quantity, unit: line.unit, confidence_pct: 95, pricing_keyword: line.keyword }] }],
  line_items: [{ source_basis_line_id: line.id, section: line.section, description: line.text, quantity: line.quantity, unit: line.unit,
    pricing_keyword: line.keyword }],
} };

const result = { checks: {} };
const failed = [];
const check = (name, ok, detail) => {
  result.checks[name] = Boolean(ok);
  if (!ok) failed.push({ name, detail });
};
const scenarioStep = async (name, body) => {
  try { await body(); } catch (error) { check(name, false, String(error?.message || error).slice(0, 600)); }
};

// How long the page took to open, or null when it was still booting at the limit.
const bootTime = async (page) => {
  const started = Date.now();
  return page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy() && !state.quoteSessionRestoreBusy,
    null, { timeout: BOOT_LIMIT_MS }).then(() => Date.now() - started, () => null);
};
const refresh = async (page) => { await page.reload(); return bootTime(page); };
const openTab = async (context) => {
  const page = await context.newPage();
  page.on("pageerror", (error) => run.pageErrors.push(error.message));
  await page.goto(run.server.baseUrl + "/");
  return { page, boot: await bootTime(page) };
};
const view = (page) => page.evaluate(() => ({ view: state.activeAppView, quote: state.quoteSessionId || "", files: state.images.length,
  filePayloads: state.images.filter((image) => referenceFileHasPayload(image)).length }));
const opensQuoteWithFiles = (opened, quote) => opened.view === "quote" && opened.quote === quote && opened.files > 0
  && opened.filePayloads === opened.files;

// The tab on the earlier build: a page of this site that opens the earlier build's file store as that build does (no
// versionchange handler) and keeps it open.
const openEarlierBuildTab = async (context) => {
  await context.route("**/synthetic-earlier-build-tab", (route) => route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><title>Earlier build</title>" }));
  const page = await context.newPage();
  await page.goto(run.server.baseUrl + "/synthetic-earlier-build-tab");
  await page.evaluate(() => new Promise((resolve, reject) => {
    const request = indexedDB.open("swooshz_quote_session_files_v1", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("reference_files", { keyPath: "session_file_key" });
    request.onerror = () => reject(request.error);
    request.onsuccess = () => { window.earlierFiles = request.result; resolve(); };
  }));
  return page;
};
// The earlier build saves: its shared copy first (when given), then its files.
const earlierBuildSaves = (page, files, copy = null) => page.evaluate(({ files, copy }) => new Promise((resolve, reject) => {
  if (copy) localStorage.setItem("swooshz_quote_session_v1", JSON.stringify(copy));
  const transaction = window.earlierFiles.transaction("reference_files", "readwrite");
  files.forEach((file) => transaction.objectStore("reference_files").put(file));
  transaction.oncomplete = () => resolve();
  transaction.onerror = () => reject(transaction.error);
}), { files, copy });
const earlierFileKeys = (page) => page.evaluate(() => new Promise((resolve) => {
  const keys = window.earlierFiles.transaction("reference_files").objectStore("reference_files").getAllKeys();
  keys.onsuccess = () => resolve(keys.result.sort());
}));
// Keeps a write to the earlier store running until released, so every other use of the store waits.
const holdEarlierStore = (page) => page.evaluate(() => {
  window.releaseEarlierStore = false;
  const store = window.earlierFiles.transaction("reference_files", "readwrite").objectStore("reference_files");
  const keepRunning = () => { if (!window.releaseEarlierStore) store.get("none").onsuccess = keepRunning; };
  keepRunning();
});
const releaseEarlierStore = (page) => page.evaluate(() => { window.releaseEarlierStore = true; });
const scopeOf = (page) => page.evaluate(() => currentBrowserRecoveryScope());

try {
  await run.start(scenario);
  // One quote saved in this build's way gives the copy and files the earlier build would hold for it.
  const builder = await run.signedInPage();
  await run.buildToBasis(builder, { knownDetails: "Synthetic quote" });
  await builder.waitForFunction(() => !appIsBusy() && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
  const saved = await builder.evaluate(async () => {
    saveSessionState();
    await persistSessionFiles(sessionFileRecordsFromDraft());
    return { copy: JSON.parse(localStorage.getItem(tabRecordKey("swooshz_quote_session_v2"))), files: sessionFileRecordsFromDraft() };
  });
  const quote = saved.copy.quoteSessionId;
  await builder.context().close();
  const earlierCopy = (scope) => {
    const { cleanAt, ...copy } = saved.copy;
    return { ...copy, browserRecoveryScope: scope };
  };
  const earlierFiles = (scope) => saved.files.map((file) => ({ ...file, browserRecoveryScope: scope }));
  const plainFile = (key, scope) => ({ session_file_key: key, browserRecoveryScope: scope, data_url: "data:text/plain;base64,AA==" });
  const inBrowser = async (body) => {
    const page = await run.signedInPage();
    await bootTime(page);
    try { await body(page, page.context(), await scopeOf(page)); } finally { await page.context().close(); }
  };

  // Boot clean-up: the first page load of this build removes a file no copy names. Every later load still opens, and
  // the quote the earlier build's tab saves after that is still there once that tab closes.
  await scenarioStep("opensAfterBootCleanUp", () => inBrowser(async (page, context, scope) => {
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, [plainFile("unnamed-file", scope)]);
    const boots = { first: await refresh(page) };
    boots.newTab = (await openTab(context)).boot;
    boots.refresh = await refresh(page);
    result.bootCleanUp = { boots, left: await earlierFileKeys(earlier) };
    check("opensAfterBootCleanUp", Object.values(boots).every((ms) => ms !== null) && result.bootCleanUp.left.length === 0, result.bootCleanUp);
    await earlierBuildSaves(earlier, earlierFiles(scope), earlierCopy(scope));
    await earlier.close();
    const { page: adopting, boot } = await openTab(context);
    result.savedAfterCleanUp = { boot, ...(boot === null ? {} : await view(adopting)) };
    check("earlierTabsLaterWorkIsKept", opensQuoteWithFiles(result.savedAfterCleanUp, quote), result.savedAfterCleanUp);
  }));

  // A tab adopts the earlier build's copy and its files. Its refresh and a new tab still open.
  await scenarioStep("opensAfterAdoptingTheCopy", () => inBrowser(async (page, context, scope) => {
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, earlierFiles(scope), earlierCopy(scope));
    const { page: adopting, boot } = await openTab(context);
    const adopted = await view(adopting);
    const boots = { adopting: boot, refresh: await refresh(adopting) };
    const refreshed = boots.refresh === null ? null : await view(adopting);
    boots.newTab = (await openTab(context)).boot;
    result.adopted = { boots, adopted, refreshed, left: await earlierFileKeys(earlier) };
    check("opensAfterAdoptingTheCopy", Object.values(boots).every((ms) => ms !== null) && opensQuoteWithFiles(adopted, quote)
      && Boolean(refreshed) && opensQuoteWithFiles(refreshed, quote) && result.adopted.left.length === 0, result.adopted);
  }));

  // Another sign-in's file there purges every tab's copies and files; the store is emptied although that tab is open.
  await scenarioStep("opensAfterAnotherSignInsPurge", () => inBrowser(async (page, context, scope) => {
    const earlier = await openEarlierBuildTab(context);
    await earlier.evaluate(({ otherTab, scope }) => localStorage.setItem(`swooshz_quote_session_v2:${otherTab}`,
      JSON.stringify({ version: 1, browserRecoveryScope: scope, quoteSessionId: "", images: [] })), { otherTab, scope });
    await earlierBuildSaves(earlier, [plainFile("other-sign-in-file", "synthetic-other-sign-in")]);
    const boots = { purge: await refresh(page) };
    const copyLeft = await earlier.evaluate((id) => localStorage.getItem(`swooshz_quote_session_v2:${id}`) !== null, otherTab);
    boots.newTab = (await openTab(context)).boot;
    boots.refresh = await refresh(page);
    result.otherSignIn = { boots, copyLeft, left: await earlierFileKeys(earlier) };
    check("opensAfterAnotherSignInsPurge", Object.values(boots).every((ms) => ms !== null) && !copyLeft
      && result.otherSignIn.left.length === 0, result.otherSignIn);
  }));

  // Logout and the next sign-in. The server's sign-out reply also clears the site's storage, which closes that tab's
  // connection, so this guards the whole path rather than the emptied store.
  await scenarioStep("opensAfterLogout", () => inBrowser(async (page, context, scope) => {
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, [plainFile("named-file", scope)]);
    await page.locator("#topbarLogoutLink").click();
    await page.waitForURL(/signed-out|login/, { timeout: 30000 });
    const left = await earlierFileKeys(earlier).catch((error) => (/connection is clos/.test(String(error?.message)) ? [] : Promise.reject(error)));
    await signIn(page, run.server.baseUrl);
    const boots = { signIn: await bootTime(page) };
    boots.newTab = (await openTab(context)).boot;
    boots.refresh = await refresh(page);
    result.logout = { boots, left };
    check("opensAfterLogout", Object.values(boots).every((ms) => ms !== null) && left.length === 0, result.logout);
  }));

  // A delete of the store already waiting for that tab (left by a build that deleted it): the open behind it never
  // answers, and pages open all the same.
  await scenarioStep("opensBehindAWaitingDelete", () => inBrowser(async (page, context) => {
    await openEarlierBuildTab(context);
    await page.evaluate(() => new Promise((resolve) => {
      const request = indexedDB.deleteDatabase("swooshz_quote_session_files_v1");
      request.onblocked = () => resolve();
    }));
    const boots = { refresh: await refresh(page) };
    boots.newTab = (await openTab(context)).boot;
    result.waitingDelete = { boots };
    check("opensBehindAWaitingDelete", Object.values(boots).every((ms) => ms !== null), result.waitingDelete);
  }));

  // The store does not answer in time: the tab opens without it. The adopted copy's files stay where they are and come
  // back on the next refresh.
  await scenarioStep("lateFilesComeBack", () => inBrowser(async (page, context, scope) => {
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, earlierFiles(scope), earlierCopy(scope));
    await holdEarlierStore(earlier);
    const { page: adopting, boot } = await openTab(context);
    const opened = boot === null ? null : await view(adopting);
    await releaseEarlierStore(earlier);
    await bootTime(adopting);
    const again = await refresh(adopting);
    const refreshed = again === null ? null : await view(adopting);
    result.lateFiles = { boot, opened, again, refreshed };
    check("opensWhileTheStoreIsBusy", boot !== null && opened?.view === "quote" && opened.quote === quote, result.lateFiles);
    check("lateFilesComeBack", boot !== null && Boolean(refreshed) && opensQuoteWithFiles(refreshed, quote), result.lateFiles);
  }));

  // Another sign-in's file found only after the tab opened: what other tabs left goes, this tab keeps its quote.
  await scenarioStep("lateOtherSignInFilePurges", () => inBrowser(async (page, context, scope) => {
    const earlier = await openEarlierBuildTab(context);
    await earlierBuildSaves(earlier, earlierFiles(scope), earlierCopy(scope));
    const { page: tab } = await openTab(context);
    await earlier.evaluate(({ otherTab, scope }) => {
      localStorage.setItem(`swooshz_quote_session_v2:${otherTab}`, JSON.stringify({ version: 1, browserRecoveryScope: scope, quoteSessionId: "", images: [] }));
      localStorage.setItem(`swooshz_tab_seen_v1:${otherTab}`, String(Date.now()));
    }, { otherTab, scope });
    await earlierBuildSaves(earlier, [plainFile("other-sign-in-file", "synthetic-other-sign-in")]);
    await holdEarlierStore(earlier);
    const boot = await refresh(tab);
    const otherTabKept = () => earlier.evaluate((id) => localStorage.getItem(`swooshz_quote_session_v2:${id}`) !== null, otherTab);
    const before = await otherTabKept();
    await releaseEarlierStore(earlier);
    const purged = await earlier.waitForFunction((id) => localStorage.getItem(`swooshz_quote_session_v2:${id}`) === null, otherTab, { timeout: 15000 })
      .then(() => true, () => false);
    await tab.waitForTimeout(500);
    const left = await earlierFileKeys(earlier);
    const again = await refresh(tab);
    result.latePurge = { boot, before, purged, left, again, refreshed: again === null ? null : await view(tab) };
    check("lateOtherSignInFilePurges", boot !== null && before && purged && left.length === 0, result.latePurge);
    check("latePurgeKeepsThisTabsQuote", boot !== null && Boolean(result.latePurge.refreshed)
      && opensQuoteWithFiles(result.latePurge.refreshed, quote), result.latePurge);
  }));

  result.failed = failed;
  if (failed.length) throw new Error("earlier build tab checks failed: " + JSON.stringify(failed));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
