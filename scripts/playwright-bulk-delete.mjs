// Deleting several quotes from the Dashboard when some deletes fail (#517). The confirmed ones leave the list and the
// selection, the rest are still tried, the list is read again, and a quote still in it is reported as not deleted. A
// 404 (held, not yours or gone all answer the same) or a lost reply is never counted as deleted. Database storage, as
// live: real owners, a real deletion hold. Replies are only cut or replaced at the browser. Synthetic data, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { signIn } from "./internal-password-browser-test.mjs";
import { spawnSync } from "node:child_process";
import fs from "node:fs/promises";
import path from "node:path";

const run = new SyntheticQuoteRun("bulk-delete");
const only = process.argv.find((arg) => arg.startsWith("--only="))?.slice(7) || "";
const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
const OPERATOR = ["alpha-operator" + "@" + "example.test", "synthetic-browser-operator-password"];
const same = (left, right) => JSON.stringify(left) === JSON.stringify(right);
const result = { cases: {} };

// The database the app is using, changed from outside the app as support or another sign-in would.
const database = async (statement, parameters) => {
  const name = (await fs.readdir(run.dirs.temp)).find((file) => /^browser-harness-\d+\.sqlite3$/.test(file));
  const code = "import json,sqlite3,sys; c=sqlite3.connect(sys.argv[1], timeout=20); r=c.execute(sys.argv[2], json.loads(sys.argv[3])); rows=r.fetchall(); c.commit(); print(json.dumps([rows, r.rowcount]))";
  const done = spawnSync(python, ["-c", code, path.join(run.dirs.temp, name), statement, JSON.stringify(parameters)], { encoding: "utf8", windowsHide: true });
  assert(done.status === 0, "the synthetic database refused a statement", done.stderr);
  return JSON.parse(done.stdout);
};
const stored = async (id) => (await database("select session_id from sqag_quote_sessions where session_id = ?", [id]))[0].length === 1;
const hold = (id) => database("insert into sqag_audit_events (event_id, session_id, workspace_id, actor_tracking_id, actor_key_version, event_type, event_json, "
  + "event_sha256, created_at, retention_expires_at, original_retention_expires_at, legal_hold) values (?, ?, 'workspace-internal-alpha', 'pid-synthetic', "
  + "'synthetic-v1', 'synthetic_hold', '{}', ?, '2026-01-01T00:00:00Z', '2099-01-01T00:00:00Z', '2099-01-01T00:00:00Z', 1)", ["audit-" + id, id, "0".repeat(64)]);
const giveAway = async (id) => {
  const [, changed] = await database("update sqag_quote_sessions set metadata_json = json_set(metadata_json, '$.owner.user_id', 'synthetic-other-subject') where session_id = ?", [id]);
  assert(changed === 1, "the quote's owner was not changed", id);
};

// One staff member on their Dashboard with these new quotes selected. `faults` maps a quote id (or "list") to what the
// browser does with its next replies; every delete the page sends is recorded in `sent`.
let visitors = 0;
let template = null;
// One quote filled in as staff do it; every case's quotes are saved as copies of it.
const fillTemplate = async () => {
  const page = await run.signedInPage({ operator: true });
  await run.buildToBasis(page, { startAnalysis: false });
  await page.waitForFunction(() => state.quoteSessionId && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
  const id = await page.evaluate(() => state.quoteSessionId);
  const read = await page.request.get(run.server.baseUrl + "/api/quote-sessions/" + id);
  const { customer_summary, quote_company_profile, pricing_reference, commercials, draft_state } = (await read.json()).quote_session;
  // Its title is typed on Customer, after the analysis these cases do not need.
  template = { customer_summary: { ...customer_summary, project_name: "Synthetic Project" }, quote_company_profile, pricing_reference, commercials, draft_state: { ...draft_state, images: [], headerLogo: null } };
  await page.context().close();
};
const visit = async (name, count, customer = (index) => `Synthetic ${name} ${index}`) => {
  // Each case is its own client, so the per-minute sign-in and delete limits never decide a case.
  const page = await run.signedInPage({ operator: true, address: "192.0.2." + (20 + (visitors += 1)) });
  // Signing in returns while the page is still starting, and the page reads the quote list as its start ends. Wait for
  // that read, so a late one is never counted as a read the delete made.
  await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && state.quoteSessionDashboardLoadId >= 1 && !appIsBusy(),
    null, { timeout: 30000 });
  const ids = [];
  for (let index = 1; index <= count; index += 1) {
    const saved = await run.api(page, "POST", "/api/quote-sessions", {
      ...template, session_id: `quote-bulk-${name}-${index}`, status: {},
      customer_summary: { ...template.customer_summary, customer_name: customer(index) },
      expected_draft_version: "",
    });
    assert(saved.status === 200, "a synthetic quote was not saved", saved);
    ids.push(saved.body.quote_session.session_id);
  }
  const sent = [];
  const lists = [];
  const faults = new Map();
  await page.route((url) => /^\/api\/quote-sessions(\/[^/]+)?$/.test(url.pathname), async (route) => {
    const id = new URL(route.request().url()).pathname.split("/")[3] || "list";
    const method = route.request().method();
    if (method === "DELETE") sent.push(id);
    if (method === "GET" && id === "list") lists.push(id);
    const fault = (method === "DELETE" || (method === "GET" && id === "list")) && faults.get(id);
    return fault ? fault(route) : route.fallback();
  });
  await refresh(page);
  return { page, ids, sent, lists, faults };
};
const settled = (page) => page.waitForFunction(() => !appIsBusy() && !state.quoteSessionDeleteBusy, null, { timeout: 30000 });
const refresh = async (page) => {
  await page.evaluate(() => loadQuoteDashboard());
  await settled(page);
};
const card = (page, id) => page.locator(`#dashboardSessionsList [data-quote-session-id="${id}"]`);
const select = async (page, ids) => {
  await page.locator("#dashboardSelectModeButton").click();
  for (const id of ids) {
    if (!(await card(page, id).locator("[data-dashboard-select]").isChecked())) await card(page, id).locator("[data-dashboard-select-control]").click();
  }
  assert(same([...await page.evaluate(() => dashboardSelectedSessionIds())].sort(), [...ids].sort()), "the quotes were not selected", ids);
};
const confirm = async (page) => {
  await page.locator("#confirmQuoteSessionDeleteButton").click();
  await settled(page);
};
const deleteSelected = async (page, ids, action = "delete-selected") => {
  await select(page, ids);
  await page.locator(`[data-dashboard-panel-action="${action}"]`).click();
  await page.locator("#quoteSessionDeleteModal").waitFor({ state: "visible" });
  await confirm(page);
};
// What staff see: the delete dialog, the message dialog, the listed quotes and the selected ones.
const screen = (page) => page.evaluate(() => {
  const text = (selector) => { const node = document.querySelector(selector); return node && node.getClientRects().length ? node.innerText.trim() : ""; };
  return {
    dialog: text("#quoteSessionDeleteTitle"), error: text("#quoteSessionDeleteError"),
    note: text("#excelGeneratingTitle"), noteText: text("#excelGeneratingMessage"),
    listed: [...document.querySelectorAll("#dashboardSessionsList [data-quote-session-id]")].map((node) => node.dataset.quoteSessionId).sort(),
    listError: text("#dashboardErrorState"),
    selected: dashboardSelectedSessionIds().sort(), open: state.quoteSessionId || "",
  };
});
const closeNote = async (page) => {
  await page.locator("#excelGeneratingCloseButton").click();
  await page.locator("#excelGeneratingModal").waitFor({ state: "hidden" });
};
// How the message names a quote that is no longer in the list.
const named = (name, id) => `Synthetic ${name} ${id.split("-").at(-1)}, ${template.customer_summary.project_name} (Ref ${id.slice(0, 8).toUpperCase()})`;
const here = (shown, ids) => shown.listed.filter((id) => ids.includes(id));
const fail500 = (route) => route.fulfill({ status: 500, json: { status: "failed", error_reference: "ERR-0BAD5170", errors: ["Synthetic failure."] } });
const lostAfterDelete = async (route) => { await route.fetch(); await route.abort("connectionreset"); };
const lostBeforeDelete = (route) => route.abort("connectionreset");
// Staff open a quote and go back to the Dashboard: the page still holds it as its open quote.
const openAndReturn = async (page, id) => {
  await run.openDashboardQuote(page, id);
  await page.locator("#backToDashboardButton").click();
  await page.waitForFunction(() => state.activeAppView === "dashboard", null, { timeout: 20000 });
  await settled(page);
  assert(await page.evaluate(() => state.quoteSessionId) === id, "the quote is not the page's open quote", id);
};
const tabCopy = (page) => page.evaluate(() => JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}").quoteSessionId || "");

const cases = {
  // One delete fails: the others are done, and Delete selected again asks only for the one that is left.
  async retry() {
    const { page, ids, sent, lists, faults } = await visit("retry", 4);
    faults.set(ids[1], fail500);
    const before = lists.length;
    await deleteSelected(page, ids);
    assert(same([...sent].sort(), ids), "not every selected quote was tried once", sent);
    assert(lists.length === before + 1, "the list was not read again once", lists.length - before);
    let shown = await screen(page);
    assert(same(here(shown, ids), [ids[1]]) && same(shown.selected, [ids[1]]), "the deleted quotes did not leave the list and the selection", shown);
    assert(shown.dialog && /1 of the 4 selected quotes was not deleted/.test(shown.error) && shown.error.includes("ERR-0BAD5170"), "staff are not told which deletes failed", shown);
    const shot = path.join(run.runRoot, "bulk-delete-partial.png");
    await page.screenshot({ path: shot });
    faults.clear(); sent.length = 0;
    await confirm(page);
    assert(same(sent, [ids[1]]), "the retry asked for a quote already deleted, or never reached the rest", sent);
    shown = await screen(page);
    assert(!shown.dialog && !shown.note && !here(shown, ids).length && !shown.selected.length, "the retry did not finish the job", shown);
    for (const id of ids) assert(!(await stored(id)), "a quote is still stored", id);
    return { retried: 1, screenshot: shot };
  },
  // A quote under a deletion hold answers 404 and stays in the list: never shown as deleted, however often it is tried.
  async held() {
    const { page, ids, sent } = await visit("held", 3);
    await hold(ids[0]);
    await deleteSelected(page, ids);
    for (const attempt of [1, 2]) {
      const shown = await screen(page);
      assert(same(here(shown, ids), [ids[0]]) && same(shown.selected, [ids[0]]) && shown.dialog && /not deleted/.test(shown.error), "a held quote is not reported as not deleted", { attempt, shown });
      assert(await stored(ids[0]), "the held quote was deleted");
      if (attempt === 1) await confirm(page);
    }
    assert(sent.length === 4 && sent.at(-1) === ids[0], "the retry did not ask only for the held quote", sent);
    await page.locator("#cancelQuoteSessionDeleteButton").click();
    const after = await screen(page);
    assert(!after.dialog && same(here(after, ids), [ids[0]]), "Cancel does not leave the held quote in the list", after);
    return { tries: sent.length };
  },
  // A quote that became another member's answers 404 and is not in the list either: not deleted, and not called deleted.
  async notMine() {
    const { page, ids } = await visit("notmine", 2);
    await giveAway(ids[1]);
    await deleteSelected(page, ids);
    const shown = await screen(page);
    assert(!here(shown, ids).length && !shown.selected.length, "the list was not read again", shown);
    assert(!shown.dialog && shown.note === "Delete not confirmed" && /1 of the 2 selected quotes could not be confirmed as deleted/.test(shown.noteText), "a missing quote is called deleted", shown);
    assert(shown.noteText.includes(`It is no longer in the list: ${named("notmine", ids[1])}. `) && !shown.noteText.includes("Synthetic notmine 1"), "the message does not name the missing quote alone", shown);
    assert(await stored(ids[1]) && !(await stored(ids[0])), "the wrong quotes were deleted");
    const shot = path.join(run.runRoot, "bulk-delete-not-confirmed.png");
    await page.screenshot({ path: shot });
    await closeNote(page);
    return { note: shown.noteText, screenshot: shot };
  },
  // A quote deleted in another tab meanwhile (checklist DB-13): the other one still goes, and the gone one is not claimed.
  async otherTab() {
    const { page, ids } = await visit("tab", 2);
    const other = await page.context().newPage();
    await other.goto(run.server.baseUrl + "/");
    await other.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 30000 });
    await select(page, ids);
    await deleteSelected(other, [ids[0]], "delete-session");
    assert(!(await stored(ids[0])), "the other tab did not delete its quote");
    await page.locator('[data-dashboard-panel-action="delete-selected"]').click();
    await confirm(page);
    const shown = await screen(page);
    assert(!shown.dialog && shown.note === "Delete not confirmed" && /^1 of the 2 selected quotes could not be confirmed as deleted\./.test(shown.noteText)
      && !here(shown, ids).length && !(await stored(ids[1])), "a quote deleted in another tab stops the rest or is claimed", shown);
    assert(shown.noteText.includes(`: ${named("tab", ids[0])}. `) && !shown.noteText.includes("Synthetic tab 2"), "the message does not name the quote deleted in another tab alone", shown);
    await closeNote(page);
    return {};
  },
  // The reply is lost. One delete had reached the server, one had not: only the list can tell, and only for the second.
  async lostReply() {
    const { page, ids, sent, faults } = await visit("lost", 4);
    faults.set(ids[0], lostAfterDelete);
    faults.set(ids[1], lostBeforeDelete);
    // A reply cut off before its end says nothing either.
    faults.set(ids[2], async (route) => { await route.fetch(); await route.fulfill({ status: 200, contentType: "application/json", body: '{"status": "del' }); });
    await deleteSelected(page, ids);
    assert(sent.length === 4, "the rest were not tried after a lost reply", sent);
    const shown = await screen(page);
    assert(same(here(shown, ids), [ids[1]]) && same(shown.selected, [ids[1]]) && shown.dialog, "the list does not decide after a lost reply", shown);
    assert(/1 of the 4 selected quotes was not deleted/.test(shown.error) && /2 of the 4 selected quotes could not be confirmed as deleted/.test(shown.error), "a lost reply is counted as a delete", shown);
    assert(shown.error.includes(`They are no longer in the list: ${named("lost", ids[0])}; ${named("lost", ids[2])}. `), "the message does not name the two missing quotes", shown);
    faults.clear();
    await confirm(page);
    const after = await screen(page);
    assert(!after.dialog && !after.note && !here(after, ids).length, "the retry after a lost reply did not finish", after);
    return { error: shown.error };
  },
  // The list cannot be read after a failure: only the confirmed deletes are claimed, and the rest can be tried again.
  async listFails() {
    const { page, ids, sent, faults } = await visit("list", 3);
    const answers = { "a server error": fail500, "no reply": lostBeforeDelete,
      "a cut-off reply": (route) => route.fulfill({ status: 200, contentType: "application/json", body: '{"quote_sessions": [' }) };
    const texts = [];
    faults.set(ids[1], fail500); faults.set(ids[2], fail500);
    let first = true;
    for (const [name, answer] of Object.entries(answers)) {
      faults.set("list", answer);
      if (first) await deleteSelected(page, ids); else await confirm(page);
      const shown = await screen(page);
      const claim = first ? /1 of the 3 selected quotes was deleted\. The other 2 could not be confirmed/ : /^None of the 2 selected quotes could be confirmed as deleted/;
      assert(shown.dialog && claim.test(shown.error) && /quote list could not be read/.test(shown.error), `${name}: more than the confirmed deletes is claimed`, shown);
      assert(shown.listError && !shown.listed.length, `${name}: the Dashboard does not say its list could not be read`, shown);
      texts.push(shown.error); first = false;
    }
    faults.clear(); sent.length = 0;
    await confirm(page);
    const after = await screen(page);
    assert(same([...sent].sort(), ids.slice(1)) && !after.dialog && !here(after, ids).length, "the rest cannot be tried again", { sent, after });
    return { texts };
  },
  // The page's open quote goes with the confirmed deletes of a partial run, and stays when its own delete failed.
  async openQuote() {
    const { page, ids, faults } = await visit("open", 3);
    await openAndReturn(page, ids[0]);
    faults.set(ids[1], fail500);
    await deleteSelected(page, ids.slice(0, 2));
    let shown = await screen(page);
    assert(shown.open === "" && await tabCopy(page) === "", "the deleted open quote is still open", { open: shown.open, copy: await tabCopy(page) });
    await page.locator("#cancelQuoteSessionDeleteButton").click();
    await page.locator('[data-dashboard-panel-action="clear-selection"]').last().click();
    await openAndReturn(page, ids[1]);
    await deleteSelected(page, ids.slice(1));
    shown = await screen(page);
    assert(shown.open === ids[1] && same(here(shown, ids), [ids[1]]), "a quote that was not deleted was closed", shown);
    faults.clear();
    await confirm(page);
    shown = await screen(page);
    assert(shown.open === "" && !here(shown, ids).length, "the open quote was not cleared once deleted", shown);
    return {};
  },
  // Everything succeeds: the dialog closes, the list is read once, and no message shows.
  async allSucceed() {
    const { page, ids, sent, lists } = await visit("all", 3);
    const before = lists.length;
    await deleteSelected(page, ids);
    const shown = await screen(page);
    assert(same([...sent].sort(), ids) && lists.length === before + 1, "not one delete for each quote and one list read", { sent, lists: lists.length - before });
    assert(!shown.dialog && !shown.note && !here(shown, ids).length && !shown.selected.length, "a full success is not plain", shown);
    return {};
  },
  // Select all visible (checklist DB-17): before anything is deleted staff see every ticked quote by its whole name, on a
  // wide screen and a phone, with Delete selected in view under the list. The question says how many quotes go, all of
  // them first, then the one left after a failure.
  async selectAll() {
    const { page, ids, sent, faults } = await visit("every", 12, (index) => `Synthetic customer with a long registered company name, branch ${index}`);
    await page.locator("#dashboardPageSizeSelect").selectOption("0");
    const asks = async (count) => {
      await page.locator('[data-dashboard-panel-action="delete-selected"]').click();
      const { dialog } = await screen(page);
      assert(dialog === `Delete ${count} selected quote session${count === 1 ? "" : "s"}?`, "the question does not say how many quotes go", { dialog, count });
    };
    const panel = () => page.evaluate(() => {
      const list = document.querySelector("#dashboardSelectedSessionPanel .dashboard-selected-items ul");
      const remove = document.querySelector('[data-dashboard-panel-action="delete-selected"]').getBoundingClientRect();
      const box = list.getBoundingClientRect();
      return {
        said: document.querySelector("#dashboardSelectedSessionPanel .dashboard-bulk-selection-summary").innerText.replace(/\s+/g, " ").trim(),
        named: [...list.children].map((row) => [row.querySelector("[data-dashboard-remove-selected]").dataset.dashboardRemoveSelected, row.querySelector("strong").innerText]),
        cut: [...list.querySelectorAll("strong, span")].filter((words) => words.scrollWidth > words.clientWidth).length,
        ticked: dashboardSelectedSessionIds(), scrolls: list.scrollHeight > list.clientHeight, place: list.scrollTop,
        apart: remove.top - box.bottom, height: box.height,
      };
    });
    let shown;
    for (const viewport of [{ width: 1440, height: 900 }, { width: 375, height: 812 }]) {
      await page.setViewportSize(viewport);
      await page.locator("#dashboardSelectModeButton").click();
      await page.locator("#dashboardSelectModeButton").click();
      shown = await panel();
      assert(ids.every((id) => shown.ticked.includes(id)), "Select all visible did not tick every quote", shown);
      assert(same(shown.named.map(([id]) => id).sort(), [...shown.ticked].sort()), "the panel does not list every ticked quote", { ...shown, viewport });
      assert(ids.every((id, index) => shown.named.some(([row, name]) => row === id && name.endsWith("branch " + (index + 1)))) && !shown.cut, "a long name is cut off", { ...shown, viewport });
      assert(shown.said === `${shown.ticked.length} quote sessions selected`, "the panel does not say how many are ticked", shown);
      // The list scrolls in its own box: the button under it never moves off the panel, however many are ticked.
      assert(shown.scrolls && shown.apart >= 0 && shown.apart < 40 && shown.height < viewport.height, "Delete selected does not stand right under the list", { ...shown, viewport });
      await asks(shown.ticked.length);
      await page.locator("#cancelQuoteSessionDeleteButton").click();
      await page.locator('[data-dashboard-panel-action="clear-selection"]').last().click();
    }
    assert(!sent.length, "asking deleted a quote", sent);
    // Taking a quote off a long list leaves staff where they were in it.
    await page.setViewportSize({ width: 1440, height: 900 });
    await select(page, ids);
    const takeOff = page.locator(`[data-dashboard-remove-selected="${ids[8]}"]`);
    await takeOff.scrollIntoViewIfNeeded();
    const { place } = await panel();
    await takeOff.click();
    shown = await panel();
    assert(place > 0 && shown.place === place && shown.named.length === 11 && !shown.ticked.includes(ids[8]), "the list jumped when a quote was taken off", { ...shown, was: place });
    faults.set(ids[2], fail500);
    await asks(11);
    await confirm(page);
    const left = await screen(page);
    assert(left.dialog === "Delete 1 selected quote session?" && same(here(left, ids), [ids[2], ids[8]].sort()), "the question after a failure does not say how many are left", left);
    return { named: 12 };
  },
  // The session ends part way: staff sign in again, and the open quote that was deleted does not come back.
  async sessionEnds() {
    const { page, ids, faults } = await visit("ended", 2);
    await openAndReturn(page, ids[0]);
    faults.set(ids[1], async (route) => { await page.context().clearCookies(); return route.continue({ headers: { ...route.request().headers(), cookie: "" } }); });
    await select(page, ids);
    await page.evaluate((order) => requestQuoteSessionDelete(order, { bulk: true }), ids);
    await page.locator("#confirmQuoteSessionDeleteButton").click({ noWaitAfter: true });
    await page.waitForURL(run.server.baseUrl + "/login");
    faults.clear();
    await signIn(page, run.server.baseUrl, ...OPERATOR);
    await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 30000 });
    const shown = await screen(page);
    assert(shown.open === "" && same(here(shown, ids), [ids[1]]) && !(await stored(ids[0])), "the deleted open quote came back after signing in again", shown);
    return {};
  },
  // A quote leaves the list only between two tries, and the list could not be read after the first: its name was kept.
  async goneOnRetry() {
    const { page, ids, sent, faults } = await visit("gone", 3);
    faults.set(ids[1], fail500); faults.set(ids[2], fail500); faults.set("list", fail500);
    await deleteSelected(page, ids);
    let shown = await screen(page);
    assert(shown.dialog && !shown.listed.length && /quote list could not be read/.test(shown.error), "the first try did not leave an unreadable list", shown);
    await giveAway(ids[2]);
    faults.clear(); sent.length = 0;
    await confirm(page);
    shown = await screen(page);
    assert(same([...sent].sort(), ids.slice(1)), "the retry did not ask for the two that were left", sent);
    assert(!shown.dialog && shown.note === "Delete not confirmed" && shown.noteText.includes(`It is no longer in the list: ${named("gone", ids[2])}. `)
      && !/Synthetic gone [12]/.test(shown.noteText), "the quote that went missing on the retry is not named", shown);
    assert(await stored(ids[2]) && !(await stored(ids[1])), "the wrong quotes were deleted");
    await closeNote(page);
    return { note: shown.noteText };
  },
  // Many missing quotes with long names, one an unbroken word, on a phone: the whole message and Close can be reached.
  async phone() {
    const long = (index) => (index === 1 ? "W".repeat(160) : `${index} ${"Synthetic Exhibition Services ".repeat(6)}`.slice(0, 160));
    const { page, ids } = await visit("phone", 6, long);
    await page.locator("#dashboardPageSizeSelect").selectOption("20");
    await select(page, ids);
    await page.locator('[data-dashboard-panel-action="delete-selected"]').click();
    for (const id of ids) await giveAway(id);
    await page.setViewportSize({ width: 375, height: 667 });
    await confirm(page);
    const shown = await screen(page);
    assert(shown.note === "Delete not confirmed" && (shown.noteText.match(/\(Ref /g) || []).length === 5 && / and 1 more\. /.test(shown.noteText), "the first five missing quotes are not named", shown);
    const off = await page.evaluate(() => ["#excelGeneratingMessage", "#excelGeneratingCloseButton"].filter((selector) => {
      const range = document.createRange();
      range.selectNodeContents(document.querySelector(selector));
      const box = range.getBoundingClientRect();
      return box.left < 0 || box.top < 0 || box.right > window.innerWidth || box.bottom > window.innerHeight;
    }));
    const shot = path.join(run.runRoot, "bulk-delete-phone.png");
    await page.screenshot({ path: shot });
    assert(!off.length, "part of the message or its Close button is off the screen", { off, noteText: shown.noteText });
    await closeNote(page);
    return { note: shown.noteText, screenshot: shot };
  },
};

try {
  await run.start({ raw: {} }, { storage: "sqlite" });
  await run.seedDatabase();
  await fillTemplate();
  const failures = [];
  for (const [name, check] of Object.entries(cases)) {
    if (only && !only.split(",").includes(name)) continue;
    // Every case runs, so one failure does not hide another.
    try { result.cases[name] = { status: "PASS", ...await check() }; } catch (error) { failures.push(`${name}: ${error.message}`); }
  }
  assert(!failures.length, `${failures.length} of the bulk delete cases failed:\n${failures.join("\n")}`);
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
