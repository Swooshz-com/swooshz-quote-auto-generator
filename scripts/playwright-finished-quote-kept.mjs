// A finished quote stays finished (#250): a save that staff did not cause never takes its total or its files away.
// Each part is a run of its own. Synthetic data, mocked AI reply, loopback only, no paid AI.
import { FinishedQuoteChecks } from "./lib/finished-quote.mjs";
import { LogoutPage } from "./lib/logout-page.mjs";

// Download Excel and View PDF, refused because the pricing reference changed, then Back to Dashboard.
async function refused(checks) {
  let id = "";
  for (const button of ["#sideDownloadButton", "#sideViewPdfButton"]) {
    if (id) await checks.flow.openBrowser();
    id = await checks.finished();
    const kept = await checks.keeps(id);
    await checks.flow.toDashboard();
    await checks.open(id, "output");
    await checks.changeReference();
    await checks.page.locator(button).click();
    await checks.saidSomething(/pricing reference changed/, `${button} does not say why`);
    await checks.flow.toDashboard();
    await kept(`${button}, refused, and Back to Dashboard`);
  }
  // What staff change themselves is saved, and then the total goes until the prices are confirmed again.
  await checks.open(id);
  // Its pricing reference changed, so only Upload is open.
  await checks.page.locator("#knownDetails").fill("Changed synthetic details");
  await checks.page.locator("#knownDetails").press("Tab");
  await checks.flow.toDashboard();
  const changed = await checks.quote(id);
  checks.expect([changed.draft_state.quoteDetails.project.known_details, changed.commercials.grand_total], ["Changed synthetic details", null], "what staff changed is not saved");
}

// Quotes finished on the release before, by its own page and server, under each Sort by. That page saved the rows in the
// order they were shown in. Among them: a quote in another currency with a PDF, photos, a title cut at a space, a
// crossed-out line, a deleted row, typed prices, a reworded row and a copy.
async function release(checks) {
  const quotes = await checks.releaseQuotes();
  for (const [name, id] of Object.entries(quotes)) {
    const kept = await checks.keeps(id, { files: true });
    // Next through the steps, with nothing changed.
    await checks.open(id, "customer");
    await checks.flow.nextToOutput();
    await checks.flow.toDashboard();
    await kept(`Next as far as Output, on a quote finished with ${name},`);
    for (const button of ["#sideDownloadButton", "#sideViewPdfButton"]) {
      await checks.open(id, "output");
      const { items } = await checks.changeReference();
      await checks.page.locator(button).click();
      await checks.saidSomething(/pricing reference changed/, `${button} does not say why`);
      await checks.flow.toDashboard();
      await checks.flow.changeReference({ items }); // its Excel is offered again once the pricing reference is as it was
      await kept(`${button}, refused, on a quote finished with ${name},`);
    }
    await checks.flow.openBrowser();
  }
  // What staff change on such a quote is saved.
  await checks.open(quotes.name);
  await checks.changeProjectNumber();
  await checks.flow.toDashboard();
  const changed = await checks.quote(quotes.name);
  checks.expect([changed.draft_state.quoteDetails.project_number, changed.status.quote_generated], ["SQ-CHANGED", false], "what staff changed on it is not saved");
}

// A page that no longer knows what the saved quote held, and learns that its prices need a review.
async function lost(checks) {
  let id = await checks.finished();
  let kept = await checks.keeps(id);
  // The save before a Re-Analyse got no answer.
  await checks.dropped("**/api/quote-sessions", async () => {
    await checks.reanalyse();
    await checks.saidSomething(/Code: CONNECTION_LOST/, "a lost save does not say so");
  });
  await checks.changeReference();
  await checks.flow.refresh();
  await checks.notBusy();
  await checks.flow.toDashboard();
  await kept("a lost save, a refresh and Back to Dashboard");

  // View PDF pressed and the tab closed while it was made; later the sign-in had ended as Re-Analyse was pressed.
  await checks.flow.openBrowser();
  id = await checks.finished();
  await checks.page.route("**/api/jobs", (route) => (route.request().method() === "POST" ? null : route.fallback()));
  await checks.page.locator("#sideViewPdfButton").click();
  await checks.page.waitForTimeout(1500);
  await checks.flow.openBrowser();
  kept = await checks.keeps(id);
  await checks.open(id);
  await checks.changeReference();
  await checks.page.context().clearCookies();
  await checks.reanalyse();
  await checks.page.waitForURL((url) => url.pathname === "/login", { timeout: 30000 });
  await checks.flow.signInAgain();
  await checks.notBusy();
  await checks.flow.toDashboard();
  await kept("a sign-in that ended at Re-Analyse, and Back to Dashboard");
}

// An analysis whose start got no answer, too old to follow when the page is opened again.
async function old(checks) {
  const id = await checks.finished();
  const kept = await checks.keeps(id);
  await checks.page.route("**/api/jobs", (route) => (route.request().method() === "POST" ? route.abort() : route.fallback()));
  await checks.reanalyse();
  await checks.page.waitForFunction(() => state.activeJob?.type === "draft" && state.activeJob.phase === "starting", null, { timeout: 30000 });
  await checks.page.waitForTimeout(1000);
  await checks.page.unroute("**/api/jobs");
  await checks.changeReference();
  await checks.page.addInitScript(() => {
    if (sessionStorage.getItem("aged")) return;
    sessionStorage.setItem("aged", "1");
    for (const key of Object.keys(localStorage)) {
      let value = null;
      try { value = JSON.parse(localStorage.getItem(key)); } catch { /* not one of the page's records */ }
      if (!value?.activeJob) continue;
      value.activeJob.startedAt = new Date(Date.now() - 40 * 60000).toISOString();
      localStorage.setItem(key, JSON.stringify(value));
    }
  });
  await checks.flow.refresh();
  await checks.notBusy();
  await checks.flow.toDashboard();
  await kept("an analysis too old to follow, and Back to Dashboard");

  // Neither the start nor any question after it reached the server. The quote is there; the run is not.
  await checks.flow.openBrowser();
  const next = await checks.finished();
  await checks.flow.toDashboard();
  await checks.open(next);
  const offline = (route) => route.abort();
  await checks.page.route("**/api/jobs**", offline);
  await checks.page.route("**/api/jobs/**", offline);
  await checks.reanalyse();
  await checks.saidSomething(/Code: (CONNECTION_LOST|RESULT_NOT_READY)/, "an analysis that got no answer does not say so");
  await checks.page.unroute("**/api/jobs**", offline);
  await checks.page.unroute("**/api/jobs/**", offline);
  await checks.flow.refresh();
  await checks.saidSomething(/^The analysis did not start, or its result is no longer there\. /, "a start that never reached the server is called failed, or a lost run or quote");
}

// A file still being made when the sign-in ends is finished by the server, and stays there after signing in again.
async function signedOut(checks) {
  const { run, flow } = checks;
  for (const [kind, button] of [["xlsx", "#sideDownloadButton"], ["pdf", "#sideViewPdfButton"]]) {
    if (kind === "pdf") await flow.openBrowser();
    await checks.priced();
    await flow.idle();
    const id = await flow.quoteId();
    const { page } = flow;
    // The page is still waiting for the file when its sign-in ends.
    let answer;
    const ended = new Promise((resolve) => { answer = resolve; });
    await page.route(/\/api\/jobs\/[^/]+$/, async (route) => { await ended; await route.fallback().catch(() => {}); });
    await page.locator(button).click();
    await page.waitForFunction(() => state.activeJob?.phase === "running" && state.activeJob.type !== "draft", null, { timeout: 30000 });
    const made = async () => (await checks.quote(id)).exports[kind];
    for (let waited = 0; !(await made()).exists && waited < 90; waited += 1) await page.waitForTimeout(1000);
    checks.expect((await made()).exists, true, `the server did not finish the ${kind}`);
    const status = await page.evaluate(() => fetch("/logout", { method: "POST", headers: { [state.csrfHeaderName]: state.csrfToken } }).then((response) => response.status));
    checks.expect(status < 400, true, `the sign-in did not end: ${status}`);
    answer();
    await page.waitForURL((url) => ["/login", "/signed-out"].includes(url.pathname), { timeout: 30000 });
    await new LogoutPage(page).signInAgain(run.server.baseUrl);
    await LogoutPage.booted(page);
    await page.waitForTimeout(2500);
    const { exports, status: saved, commercials } = await checks.quote(id);
    checks.expect([exports[kind].exists, exports[kind].stale, saved.draft_modified, saved.quote_generated, commercials.grand_total > 0], [true, false, false, true, true],
      `the finished ${kind} went away with the sign-in`);
  }
}

// The company profile of a finished quote is deleted.
async function profile(checks) {
  await checks.makeProfile();
  const ids = [await checks.finished()];
  await checks.flow.toDashboard();
  ids.push(await checks.finished());
  await checks.flow.toDashboard();
  await checks.deleteProfile();
  await checks.flow.openBrowser();
  for (const [index, button] of ["#sideDownloadButton", "#sideViewPdfButton"].entries()) {
    const kept = await checks.keeps(ids[index], { files: true });
    await checks.open(ids[index], "output");
    await checks.page.locator(button).click();
    await checks.saidSomething(/Code: PROFILE_UNAVAILABLE/, `${button} does not say why`);
    await kept(`${button}, refused for its deleted profile,`);
    await checks.flow.toDashboard();
    await kept(`${button}, refused for its deleted profile, and Back to Dashboard`);
  }
  // A change of staff's own is saved, under the name the quote itself gives.
  await checks.open(ids[0]);
  await checks.changeProjectNumber();
  await checks.flow.toDashboard();
  checks.expect((await checks.quote(ids[0])).quote_company_profile.display_name, "Synthetic Quote Company", "a quote is shown under a company it never used");
}

await new FinishedQuoteChecks("finished-quote-kept").runPart({ refused, release, lost, old, signedOut, profile });
