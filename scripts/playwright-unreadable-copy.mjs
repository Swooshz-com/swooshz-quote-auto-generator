// Saved work the browser cannot read is never deleted (#209). A tab whose own copy is cut short, not a copy at all or
// from another page version leaves it and its files where they are and goes on as a fresh tab; the clean-up of tabs not
// seen for a day keeps another tab's unreadable copy; and the earlier build's stored files all stay while any copy that
// could name them cannot be read. Logout and a change of signed-in user still remove everything.
// Synthetic data and the mock AI only, no paid AI. Every check runs and is reported, so a failure lists them all.
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const run = new SyntheticQuoteRun("unreadable-copy");
const COPY = "swooshz_quote_session_v2:";
const SEEN = "swooshz_tab_seen_v1:";
const VIEW = "swooshz_workspace_view_v2:";
const EARLIER_COPY = "swooshz_quote_session_v1";
const TAB_FILES = "swooshz_quote_session_files_v2";
const EARLIER_FILES = "swooshz_quote_session_files_v1";
const otherTab = "f".repeat(32);
const readableTab = "e".repeat(32);

const only = process.argv[2] ? new RegExp(process.argv[2]) : null;
const result = { checks: {} };
const failed = [];
const check = (name, ok, detail) => {
  result.checks[name] = Boolean(ok);
  if (!ok) failed.push({ name, detail });
};
const testCase = async (name, body) => {
  if (only && !only.test(name)) return;
  const page = await run.signedInPage();
  try {
    await booted(page);
    const { ok, detail } = await body(page);
    check(name, ok, detail);
  } catch (error) {
    check(name, false, String(error?.message || error).slice(0, 600));
  } finally {
    await page.context().close();
  }
};
const booted = (page) => page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy()
  && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 60000 });
const view = (page) => page.evaluate(() => ({ view: state.activeAppView, quote: state.quoteSessionId || "", files: state.images.length,
  payloads: state.images.filter((image) => referenceFileHasPayload(image)).length }));
// Changes this browser's storage while no page of the app runs, then opens the app again in the same tab.
const whileClosed = async (page, change, argument) => {
  await page.goto(run.server.baseUrl + "/api/health");
  const changed = await page.evaluate(change, argument);
  await page.goto(run.server.baseUrl + "/");
  await booted(page);
  return changed;
};
const storedText = (page) => page.evaluate(() => Object.fromEntries(Object.keys(localStorage).filter((key) => key.startsWith("swooshz_")).map((key) => [key, localStorage.getItem(key)])));
const storedFiles = (page, name) => page.evaluate((name) => new Promise((resolve) => {
  const request = indexedDB.open(name);
  request.onupgradeneeded = () => request.transaction.abort();
  request.onerror = () => resolve([]);
  request.onsuccess = () => {
    const db = request.result;
    const keys = db.transaction("reference_files").objectStore("reference_files").getAllKeys();
    keys.onsuccess = () => { db.close(); resolve(keys.result.map(String).sort()); };
    keys.onerror = () => { db.close(); resolve([]); };
  };
}), name);
const scopeOf = (page) => page.evaluate(() => currentBrowserRecoveryScope());
// The earlier build's one store, with files saved under this sign-in.
const seedEarlierFiles = (page, keys) => page.evaluate(({ keys, name }) => new Promise((resolve, reject) => {
  const scope = currentBrowserRecoveryScope();
  const request = indexedDB.open(name, 1);
  request.onupgradeneeded = () => request.result.createObjectStore("reference_files", { keyPath: "session_file_key" });
  request.onerror = () => reject(request.error);
  request.onsuccess = () => {
    const db = request.result;
    const transaction = db.transaction("reference_files", "readwrite");
    keys.forEach((key) => transaction.objectStore("reference_files").put({ session_file_key: key, browserRecoveryScope: scope, data_url: "data:text/plain;base64,AA==" }));
    transaction.oncomplete = () => { db.close(); resolve(); };
    transaction.onerror = () => reject(transaction.error);
  };
}), { keys, name: EARLIER_FILES });
const copyNamingAFile = (scope) => JSON.stringify({ version: 1, browserRecoveryScope: scope, quoteSessionId: "",
  images: [{ name: "synthetic.png", session_file_key: "named-file" }] });
const cutCopy = (scope) => copyNamingAFile(scope).slice(0, -20);

try {
  await run.start({ raw: {} });

  // This tab's own copy.
  const unreadable = {
    cutShort: (text) => text.slice(0, Math.floor(text.length / 2)),
    notACopy: () => "synthetic text, not a saved quote",
    notAnObject: () => "[1, 2, 3]",
    otherVersion: (text) => JSON.stringify({ ...JSON.parse(text), version: 99 }),
  };
  for (const [name, spoil] of Object.entries(unreadable)) {
    await testCase(`ownCopyStays:${name}`, async (page) => {
      await run.buildToBasis(page, { startAnalysis: false });
      await page.locator("#analysisConfirmCancelButton").click();
      await booted(page);
      const before = await view(page);
      const original = Object.entries(await storedText(page)).find(([key]) => key.startsWith(COPY));
      const spoiled = { key: original[0], text: spoil(original[1]) };
      const tabId = spoiled.key.slice(COPY.length);
      const filesBefore = (await storedFiles(page, TAB_FILES)).filter((key) => key.startsWith(tabId));
      await whileClosed(page, ({ key, text }) => localStorage.setItem(key, text), spoiled);
      const opened = await view(page);
      // The tab goes on with a quote of its own, which a refresh brings back.
      if (opened.view !== "dashboard") await page.locator("#backToDashboardButton").click();
      await run.buildToBasis(page, { startAnalysis: false });
      await page.locator("#analysisConfirmCancelButton").click();
      await booted(page);
      const next = await view(page);
      await page.reload();
      await booted(page);
      const refreshed = await view(page);
      const left = (await storedText(page))[spoiled.key];
      const filesAfter = (await storedFiles(page, TAB_FILES)).filter((key) => key.startsWith(tabId));
      return { ok: left === spoiled.text && filesBefore.length > 0 && filesAfter.join() === filesBefore.join()
        && opened.quote !== before.quote && refreshed.quote === next.quote && refreshed.payloads === next.files && next.files > 0,
      detail: { left: String(left).slice(0, 60), expected: spoiled.text.slice(0, 60), filesBefore, filesAfter, opened, next, refreshed } };
    });
  }

  // Tabs not seen for a day: the readable copy goes, the unreadable one stays.
  await testCase("idleCleanUpKeepsAnUnreadableCopy", async (page) => {
    const scope = await scopeOf(page);
    await whileClosed(page, ({ entries }) => entries.forEach(([key, value]) => localStorage.setItem(key, value)), { entries: [
      [COPY + otherTab, cutCopy(scope)], [SEEN + otherTab, String(Date.now() - 3 * 86400000)],
      [COPY + readableTab, JSON.stringify({ version: 1, browserRecoveryScope: scope, quoteSessionId: "" })], [SEEN + readableTab, String(Date.now() - 3 * 86400000)],
    ] });
    const stored = await storedText(page);
    return { ok: stored[COPY + otherTab] === cutCopy(scope) && !(COPY + readableTab in stored), detail: Object.keys(stored) };
  });

  // The earlier build's files: an unreadable copy may name any of them.
  await testCase("earlierFilesStayWhileACopyCannotBeRead", async (page) => {
    const scope = await scopeOf(page);
    await seedEarlierFiles(page, ["named-file", "unnamed-file"]);
    await whileClosed(page, ({ entries }) => entries.forEach(([key, value]) => localStorage.setItem(key, value)),
      { entries: [[COPY + otherTab, cutCopy(scope)], [SEEN + otherTab, String(Date.now())]] });
    const kept = await storedFiles(page, EARLIER_FILES);
    // Once every copy can be read, the files no copy names go.
    await whileClosed(page, ({ key, text }) => localStorage.setItem(key, text), { key: COPY + otherTab, text: copyNamingAFile(scope) });
    const trimmed = await storedFiles(page, EARLIER_FILES);
    return { ok: kept.join() === "named-file,unnamed-file" && trimmed.join() === "named-file", detail: { kept, trimmed } };
  });

  await testCase("earlierBuildsOwnCopyStays", async (page) => {
    const scope = await scopeOf(page);
    await seedEarlierFiles(page, ["named-file"]);
    await whileClosed(page, ({ earlier, copy, text }) => {
      Object.keys(localStorage).filter((key) => key.startsWith(copy)).forEach((key) => localStorage.removeItem(key));
      localStorage.setItem(earlier, text);
    }, { earlier: EARLIER_COPY, copy: COPY, text: cutCopy(scope) });
    await page.reload();
    await booted(page);
    const stored = await storedText(page);
    const files = await storedFiles(page, EARLIER_FILES);
    return { ok: Object.values(stored).includes(cutCopy(scope)) && files.join() === "named-file", detail: { keys: Object.keys(stored), files } };
  });

  // Logout and another sign-in remove it all.
  const seedOtherTab = async (page, scope, viewScope = "") => {
    await seedEarlierFiles(page, ["named-file"]);
    return [[COPY + otherTab, cutCopy(scope)], [SEEN + otherTab, String(Date.now())],
      ...(viewScope ? [[VIEW + otherTab, JSON.stringify({ version: 1, browserRecoveryScope: viewScope })]] : [])];
  };
  const setAll = ({ entries }) => entries.forEach(([key, value]) => localStorage.setItem(key, value));
  const nothingLeft = async (page) => {
    const copies = Object.keys(await storedText(page)).filter((key) => key === COPY + otherTab || key === VIEW + otherTab);
    return { copies, earlier: await storedFiles(page, EARLIER_FILES) };
  };
  await testCase("logoutRemovesAnUnreadableCopy", async (page) => {
    await whileClosed(page, setAll, { entries: await seedOtherTab(page, await scopeOf(page)) });
    const before = await nothingLeft(page);
    await page.locator("#topbarLogoutLink").click();
    await page.waitForURL((url) => url.pathname !== "/", { timeout: 30000 });
    const left = await nothingLeft(page);
    return { ok: before.copies.length === 1 && !left.copies.length && !left.earlier.length, detail: { before, left } };
  });
  for (const [name, copyScope, viewScope] of [["itsOwnText", "synthetic-other-sign-in", ""], ["itsTabsView", "", "synthetic-other-sign-in"]]) {
    await testCase(`otherSignInRemovesAnUnreadableCopy:${name}`, async (page) => {
      await whileClosed(page, setAll, { entries: await seedOtherTab(page, copyScope || await scopeOf(page), viewScope) });
      const left = await nothingLeft(page);
      return { ok: !left.copies.length && !left.earlier.length, detail: left };
    });
  }

  result.failed = failed;
  if (failed.length) throw new Error("unreadable copy checks failed: " + JSON.stringify(failed, null, 1));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
