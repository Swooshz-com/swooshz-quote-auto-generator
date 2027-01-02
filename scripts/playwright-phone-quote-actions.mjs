// A quote tapped on a phone's Dashboard opens in its place, with its actions right below it (#443, row 79). A touch
// phone of 375 x 812 and one of 360 x 640 tap, turn, search, page and refresh the real page, on real saved quotes; only
// the state of their files is put into the list's answer. Loopback only, synthetic data, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import path from "node:path";

const run = new SyntheticQuoteRun("phone-quote-actions");
const only = process.argv.find((arg) => arg.startsWith("--only="))?.slice(7).split(",") || [];
const PHONES = { "375x812": { width: 375, height: 812 }, "360x640": { width: 360, height: 640 } };
const AT_ONCE = 4;
const COMPUTER = { width: 1440, height: 900 };
const ACTIONS = ["Duplicate Quote", "Modify quote", "XLSX", "PDF", "Delete"];
const LONG = "Synthetic Exhibition Services International Holdings (Singapore) Private Limited, Events And Interiors Division";
const same = (left, right) => JSON.stringify(left) === JSON.stringify(right);
const result = { cases: {} };
const file = (id, kind, stale = false) => ({ exists: true, stale, url: `/api/quote-sessions/${id}/download/${kind}` });
const FILES = [
  (id) => ({ xlsx: file(id, "xlsx"), pdf: file(id, "pdf") }), // Generated.
  (id) => ({ xlsx: file(id, "xlsx", true), pdf: { stale: true } }), // Changed since: an old Excel, no PDF.
  () => ({}), // Never made.
];

// The quotes every case taps, newest first: quotes[0] is the first card of the list. The last two are there to be deleted,
// one by each phone.
let quotes = [];
const saveQuotes = async () => {
  const page = await run.signedInPage();
  await run.buildToBasis(page, { startAnalysis: false });
  await page.waitForFunction(() => state.quoteSessionId && !quoteSessionDraftSaveTimer && !quoteSessionDraftSavePromise, null, { timeout: 30000 });
  const read = await page.request.get(run.server.baseUrl + "/api/quote-sessions/" + await page.evaluate(() => state.quoteSessionId));
  const { customer_summary, quote_company_profile, pricing_reference, commercials, draft_state } = (await read.json()).quote_session;
  for (let number = 9; number >= 1; number -= 1) {
    const saved = await run.api(page, "POST", "/api/quote-sessions", {
      session_id: `quote-phone-${number}`, status: {}, quote_company_profile, pricing_reference, commercials,
      customer_summary: { ...customer_summary, customer_name: number === 4 ? LONG : `Synthetic Customer ${number}`, project_name: `Synthetic Booth ${number}` },
      draft_state: { ...draft_state, images: [], headerLogo: null }, expected_draft_version: "",
    });
    assert(saved.status === 200, "a synthetic quote was not saved", saved);
    quotes.unshift(saved.body.quote_session.session_id);
  }
  await page.context().close();
};

class Phone {
  static visitors = 0;

  static async open(viewport, { touch = true } = {}) {
    const page = await run.signedInPage({ address: "192.0.2." + (20 + (Phone.visitors += 1)), device: touch ? { viewport, isMobile: true, hasTouch: true } : { viewport } });
    page.setDefaultTimeout(8000);
    const phone = new Phone(page, viewport);
    await page.route((url) => url.pathname === "/api/quote-sessions", async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      const answer = await route.fetch();
      const body = await answer.json();
      for (const session of body.quote_sessions || []) {
        const place = quotes.indexOf(session.session_id);
        if (place >= 0) session.exports = FILES[Math.min(place, 2)](session.session_id);
      }
      return route.fulfill({ response: answer, json: body });
    });
    await phone.reload();
    return phone;
  }

  constructor(page, viewport) { Object.assign(this, { page, viewport }); }

  async ready() {
    await this.page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy() && state.quoteSessions.length > 0, null, { timeout: 30000 });
    await this.still();
  }

  async reload() { await this.page.reload(); await this.ready(); }

  // Nothing scrolls or moves over a few frames.
  still() {
    return this.page.evaluate(async () => {
      const place = () => [scrollY, ...[...document.querySelectorAll("#dashboardSessionsList > *")].map((item) => Math.round(item.getBoundingClientRect().top))].join();
      const moving = () => document.getAnimations().some((item) => item.playState === "running" && item.effect?.getTiming().iterations !== Infinity);
      for (let same = 0, last = ""; same < 5;) {
        await new Promise((resolve) => requestAnimationFrame(resolve));
        same = place() === last && !moving() ? same + 1 : 0;
        last = place();
      }
    });
  }

  card(id) { return this.page.locator(`#dashboardSessionsList > article[data-quote-session-id="${id}"]`); }

  // Where a finger lands on the quote: its name, which staff have scrolled to.
  async spot(id) {
    const name = this.card(id).locator(".dashboard-session-title-group strong");
    await name.scrollIntoViewIfNeeded();
    await this.still();
    const box = await name.boundingBox();
    return { x: box.x + Math.min(box.width / 2, 60), y: box.y + box.height / 2 };
  }

  // The quote's name to this height of the screen, as far as the page scrolls.
  async bring(id, share) {
    await this.card(id).evaluate((item, share) => {
      const name = item.querySelector(".dashboard-session-title-group strong").getBoundingClientRect();
      (document.querySelector(".quote-dashboard-panel.is-active").scrollHeight > document.querySelector(".quote-dashboard-panel.is-active").clientHeight + 1
        ? document.querySelector(".quote-dashboard-panel.is-active") : window).scrollBy(0, name.top - innerHeight * share);
    }, share);
    await this.still();
  }

  press({ x, y }) { return this.page.touchscreen.tap(x, y); }

  // A tap by itself: not the second one of a double tap.
  async tap(id) { await this.page.waitForTimeout(750); await this.press(await this.spot(id)); await this.still(); }

  async tapControl(locator) { await this.page.waitForTimeout(750); await locator.tap(); await this.still(); }

  // What the page shows: the open cards, their buttons in the order of the page and which of these a finger reaches now.
  shown() {
    return this.page.evaluate(() => {
      const seen = (item) => Boolean(item) && item.getClientRects().length > 0;
      const reach = (item) => {
        const box = item.getBoundingClientRect();
        const [x, y] = [box.left + box.width / 2, box.top + box.height / 2];
        return box.top >= 0 && box.left >= 0 && box.bottom <= innerHeight && box.right <= innerWidth
          && [[x, box.top + 3], [x, box.bottom - 3], [box.left + 3, y], [box.right - 3, y]].every(([x, y]) => item.contains(document.elementFromPoint(x, y)));
      };
      const cards = [...document.querySelectorAll("#dashboardSessionsList > article")];
      const strips = cards.filter((item) => item.querySelector(".dashboard-session-actions"));
      const buttons = strips.flatMap((item) => [...item.querySelectorAll(".dashboard-session-actions .dashboard-selected-action, .dashboard-session-actions .dashboard-delete-action")]);
      const label = (item) => (item.querySelector(".dashboard-selected-action-label") || item).textContent.trim();
      const last = document.activeElement;
      return {
        open: strips.map((item) => item.dataset.quoteSessionId),
        expanded: cards.filter((item) => item.querySelector('[aria-expanded="true"][role="button"]')).map((item) => item.dataset.quoteSessionId),
        buttons: buttons.map(label), reached: buttons.filter(reach).map(label),
        low: buttons.filter((item) => item.getBoundingClientRect().height < 44).map(label),
        top: strips[0] ? Math.round(strips[0].getBoundingClientRect().top) : null, y: Math.round(scrollY + document.querySelector(".quote-dashboard-panel").scrollTop),
        panel: seen(document.querySelector("#dashboardSidePanel")) ? document.querySelector("#dashboardSidePanel").innerText.trim().split("\n")[0] : "",
        nested: [...document.querySelectorAll('#dashboardSessionsList :is([role="button"], button, a) :is(button, a, input, [tabindex])')].filter(seen).length,
        wide: document.documentElement.scrollWidth - innerWidth,
        ticking: state.dashboardSelectionMode, view: state.activeAppView,
        focus: last === document.body ? "" : `${last.closest("article")?.dataset.quoteSessionId || ""} ${last.matches('[role="button"]') ? "quote" : label(last) || last.id}`,
      };
    });
  }

  async isOpen(id, why) {
    const shown = await this.shown();
    assert(same(shown.open, [id]) && same(shown.expanded, [id]), `${why}: the quote is not the one open card`, shown);
    assert(same(shown.reached.map((name) => name.replace(" (stale)", "")), ACTIONS), `${why}: its five actions are not in view, in the design's order`, shown);
    assert(!shown.panel && !shown.nested && !shown.low.length && shown.wide <= 0, `${why}: a panel below the list, a button in a button, a low button or a page too wide`, shown);
    return shown;
  }

  async isClosed(why) {
    const shown = await this.shown();
    assert(!shown.open.length && !shown.expanded.length && !shown.panel && !shown.ticking, `${why}: something is still open`, shown);
    return shown;
  }

  async picture(name) {
    const shot = path.join(run.runRoot, `${name}-${this.viewport.width}.png`);
    await this.page.screenshot({ path: shot });
    return shot;
  }
}

const cases = {
  // A tap brings the quote's actions into view wherever the quote stood, and moves the page no more than that needs.
  async tapShowsTheActions(phone) {
    for (const share of [0.12, 0.5, 0.9]) {
      for (const id of quotes.slice(0, 5)) {
        await phone.bring(id, share);
        const before = await phone.shown();
        const spot = await phone.spot(id);
        await phone.tap(id);
        const after = await phone.isOpen(id, `${id} at ${share}`);
        // The card stays under the finger, unless its buttons or its name needed the room.
        const moved = Math.abs((await phone.spot(id)).y - spot.y);
        const fits = await phone.card(id).evaluate((item) => {
          const box = item.getBoundingClientRect();
          return { top: Math.round(box.top), bottom: Math.round(innerHeight - box.bottom), height: Math.round(box.height), window: innerHeight };
        });
        assert(moved < 2 || fits.bottom <= 24 || fits.top <= 100, "the page moved more than it had to", { id, share, moved, fits, before, after });
        if (fits.height < fits.window - 100) assert(fits.top >= 0 && fits.bottom >= 0, "a card that fits the screen is not whole in view", { id, share, fits });
      }
    }
    return { picture: await phone.picture("open") };
  },
  // A second tap closes it, a tap on the next quote moves it there, and Escape closes it; the keyboard's place stays there.
  async closes(phone) {
    const [first, second] = quotes;
    await phone.tap(first);
    await phone.isOpen(first, "a tap");
    await phone.tap(second);
    await phone.isOpen(second, "a tap on the next quote");
    await phone.tap(second);
    let shown = await phone.isClosed("a second tap");
    assert(shown.focus === `${second} quote`, "the keyboard's place is lost after a second tap", shown.focus);
    await phone.tap(first);
    await phone.card(first).getByRole("button", { name: "Modify quote" }).focus();
    await phone.page.keyboard.press("Escape");
    await phone.still();
    shown = await phone.isClosed("Escape");
    assert(shown.focus === `${first} quote`, "the keyboard's place is lost after Escape", shown.focus);
    // Escape leaves the search box alone, and closes a question before the card.
    await phone.tap(first);
    await phone.page.locator("#dashboardSearchInput").focus();
    await phone.page.keyboard.press("Escape");
    await phone.isOpen(first, "Escape in the search box").catch((error) => { if (!/not in view/.test(error.message)) throw error; });
    await phone.tapControl(phone.card(first).getByRole("button", { name: "Delete" }));
    await phone.page.keyboard.press("Escape");
    await phone.page.locator("#quoteSessionDeleteModal").waitFor({ state: "hidden" });
    assert(same((await phone.shown()).open, [first]), "Escape on the question also closed the quote");
  },
  // A press on a button in the card does only its own work, once: the card's own tap does not run too.
  async buttonsDoTheirWork(phone) {
    const [id] = quotes;
    const { page } = phone;
    const asked = [];
    await page.route((url) => url.pathname.includes("/download/"), (route) => { asked.push(new URL(route.request().url()).pathname); return route.fulfill({ status: 404, json: { status: "failed", errors: ["Synthetic."] } }); });
    await phone.tap(id);
    const button = (name) => phone.card(id).getByRole(/XLSX|PDF/.test(name) ? "link" : "button", { name });
    for (const kind of ["XLSX", "PDF"]) {
      await phone.tapControl(button(`Download ${kind}`));
      assert(asked.length && new Set(asked).size === 1 && asked[0].endsWith(kind.toLowerCase()), `${kind} did not ask for its own file`, asked);
      asked.length = 0;
      await page.locator("#stepMessagePopupClose").click(); // It says that the file did not come.
      assert(same((await phone.shown()).open, [id]), `${kind} also closed the quote`);
    }
    await phone.tapControl(button("Delete"));
    const question = page.locator("#quoteSessionDeleteModal");
    assert(await question.isVisible() && await page.evaluate(() => quoteSessionDeletePendingIds().join()) === id, "Delete does not ask about this quote");
    await page.locator("#cancelQuoteSessionDeleteButton").click();
    assert(same((await phone.shown()).open, [id]), "Cancel closed the quote");
    // Between the buttons nothing is pressed.
    await page.waitForTimeout(750);
    const gap = await phone.card(id).locator(".dashboard-session-actions").boundingBox();
    await phone.press({ x: gap.x + gap.width / 2, y: gap.y + 5 });
    assert(same((await phone.shown()).open, [id]), "a tap beside the buttons closed the quote");
    await phone.tapControl(button("Modify quote"));
    await page.waitForFunction((id) => state.activeAppView === "quote" && state.quoteSessionId === id && !appIsBusy(), id, { timeout: 30000 });
  },
  // The figures only the panel had stand behind one closed line, which a press and the keyboard open, in view.
  async moreDetails(phone) {
    const [id] = quotes;
    await phone.tap(id);
    const line = phone.card(id).getByRole("button", { name: "More details" });
    const list = phone.card(id).locator("dl").last();
    assert(await line.getAttribute("aria-expanded") === "false" && (await phone.card(id).locator("dl:visible").count()) === 1, "More details is not closed at first");
    const wanted = await phone.page.evaluate((id) => {
      const session = dashboardSessionById(id);
      return [`${dashboardSessionCurrency(session)} / FX ${quoteExchangeRateText(session.commercials?.exchange_rate)}`, session.pricing_reference.display_name,
        `${dashboardTaxText(session)} / ${dashboardTaxRateText(session)}`, dashboardSessionCreatorText(session)];
    }, id);
    await phone.tapControl(line);
    const box = await list.boundingBox();
    assert(box.y >= 0 && box.y + box.height <= phone.viewport.height, "the details do not come into view", box);
    assert(same(await list.locator("dt").allInnerTexts(), ["Currency / FX", "Pricing Reference", "Tax / Rate", "Created by"].map((word) => word.toUpperCase()))
      || same(await list.locator("dt").allInnerTexts(), ["Currency / FX", "Pricing Reference", "Tax / Rate", "Created by"]), "a figure is missing", await list.locator("dt").allInnerTexts());
    assert(wanted.every(Boolean) && same(await list.locator("dd").allInnerTexts(), wanted), "the figures are not the quote's", { wanted, shown: await list.locator("dd").allInnerTexts() });
    const picture = await phone.picture("more-details");
    assert((await phone.shown()).focus === `${id} More details`, "the keyboard's place is lost as the line opens");
    await phone.page.keyboard.press("Enter");
    assert(await line.getAttribute("aria-expanded") === "false" && !await list.isVisible(), "Enter does not close the line");
    await phone.page.keyboard.press("Space");
    assert(await list.isVisible() && (await phone.shown()).view === "dashboard", "Space does not open the line");
    // Another quote starts with the line closed.
    await phone.tap(quotes[1]);
    assert(await phone.card(quotes[1]).getByRole("button", { name: "More details" }).getAttribute("aria-expanded") === "false", "the next quote starts with its details open");
    return { picture };
  },
  // An old, a missing and a never made file: each says why, and a press on one that is off closes nothing.
  async filesThatAreOff(phone) {
    const reasons = {};
    for (const [place, wanted] of [[1, ["XLSX stale - needs regeneration", "PDF needs regeneration"]], [2, ["XLSX unavailable", "PDF unavailable"]]]) {
      await phone.tap(quotes[place]);
      const files = phone.card(quotes[place]).locator(".dashboard-session-actions :is(.dashboard-export-link, .dashboard-export-missing)");
      reasons[place] = await files.evaluateAll((all) => all.map((item) => item.title));
      assert(same(reasons[place], wanted), "a file does not say why it is off", reasons);
      await phone.tapControl(files.last());
      assert(same((await phone.shown()).open, [quotes[place]]), "a press on a file that is off closed the quote");
      if (place === 1) reasons.picture = await phone.picture("stale-file");
    }
    // A quote kept only as a summary cannot be opened or copied: both buttons are off with their reason.
    await phone.page.evaluate((id) => { dashboardSessionById(id).dashboard_summary_only = true; renderQuoteDashboard(); }, quotes[2]);
    const off = await phone.card(quotes[2]).locator(".dashboard-session-actions button[disabled]").evaluateAll((all) => all.map((item) => [item.textContent, item.title]));
    assert(same(off, ["Duplicate Quote", "Modify quote"].map((name) => [name, "No saved draft data is available for this session."])), "a button that is off has no reason", off);
    return reasons;
  },
  // Why a quote cannot be opened stands in its own card, above the buttons and in view.
  async sayWhyItDoesNotOpen(phone) {
    const id = quotes[4];
    await phone.page.route((url) => url.pathname === `/api/quote-sessions/${id}`, (route) => route.fulfill({ status: 500, json: { status: "failed", error_reference: "ERR-0BAD5170", errors: ["Synthetic failure."] } }));
    await phone.tap(id);
    await phone.tapControl(phone.card(id).getByRole("button", { name: "Modify quote" }));
    const message = phone.card(id).locator(".dashboard-restore-message");
    await message.waitFor({ state: "visible", timeout: 20000 });
    await phone.page.waitForFunction(() => !appIsBusy());
    await phone.still();
    await phone.isOpen(id, "a quote that does not open");
    const [said, first] = [await message.boundingBox(), await phone.card(id).getByRole("button", { name: "Duplicate Quote" }).boundingBox()];
    assert(/ERR-0BAD5170/.test(await message.innerText()) && said.y >= 0 && said.y + said.height <= first.y, "the reason is not in view above the buttons", { said, first });
    const picture = await phone.picture("does-not-open");
    // A quote that is not on the page of the list has no card to say it in: the popup does.
    for (const [work, say] of [["open", 'dashboardQuoteFailure(id, "Synthetic reason to open.")'], ["copy", 'dashboardRestoreError("Synthetic reason to copy.")']]) {
      await phone.page.evaluate(`{ const id = ${JSON.stringify(quotes[6])}; state.dashboardActiveSessionId = id; ${say}; }`);
      const popup = await phone.page.locator("#stepMessagePopup").innerText();
      assert(popup.includes(`Synthetic reason to ${work}.`), `nothing says why a quote on another page does not ${work}`, popup);
    }
    return { picture };
  },
  // A refused delete leaves the quote open; a quote that is deleted takes its card and its actions with it.
  async deleted(phone) {
    const { page } = phone;
    const id = quotes[phone.viewport === PHONES["375x812"] ? 7 : 8];
    await page.locator("#dashboardRangeSelect").selectOption("1");
    await phone.tap(id);
    const refuse = (route) => (route.request().method() === "DELETE" ? route.fulfill({ status: 500, json: { status: "failed", errors: ["Synthetic failure."] } }) : route.fallback());
    await page.route((url) => url.pathname === `/api/quote-sessions/${id}`, refuse);
    await phone.tapControl(phone.card(id).getByRole("button", { name: "Delete" }));
    await page.locator("#confirmQuoteSessionDeleteButton").click();
    await page.locator("#quoteSessionDeleteError").waitFor({ state: "visible" });
    await page.locator("#cancelQuoteSessionDeleteButton").click();
    assert(same((await phone.shown()).open, [id]), "a refused delete closed the quote", await phone.shown());
    await page.unrouteAll({ behavior: "wait" });
    await phone.tapControl(phone.card(id).getByRole("button", { name: "Delete" }));
    await page.locator("#confirmQuoteSessionDeleteButton").click();
    await phone.card(id).waitFor({ state: "detached" });
    await phone.ready();
    await phone.isClosed("a quote that is deleted");
  },
  // The second tap of a double tap is left out: the quote it opened stays open, the one it closed stays closed, and a
  // button that came under the finger is not pressed.
  async doubleTap(phone) {
    const [id, next] = quotes;
    const twice = async (spot) => { await phone.page.waitForTimeout(750); await phone.press(spot); await phone.press(spot); await phone.still(); };
    await twice(await phone.spot(id));
    await phone.isOpen(id, "a double tap");
    await twice(await phone.spot(id));
    await phone.isClosed("a double tap on an open quote");
    // The lowest point of a card at the foot of the screen: the page goes up, and its buttons come to lie there.
    for (const quote of [id, next, quotes[3]]) {
      await phone.card(quote).evaluate((item) => { const box = item.getBoundingClientRect(); const page = document.querySelector(".quote-dashboard-panel"); (page.scrollHeight > page.clientHeight + 1 ? page : window).scrollBy(0, box.bottom - innerHeight + 4); });
      await phone.still();
      const box = await phone.card(quote).boundingBox();
      const low = { x: box.x + box.width / 4, y: phone.viewport.height - 30 };
      await twice(low);
      const shown = await phone.isOpen(quote, "a double tap at the foot of the screen");
      assert(shown.view === "dashboard" && await phone.page.locator(".modal-overlay:not([hidden])").count() === 0, "the second tap pressed a button", shown);
    }
    // A quick tap somewhere else counts.
    await phone.bring(quotes[1], 0.2);
    await phone.tap(quotes[1]);
    await phone.press(await phone.spot(quotes[1]).then(({ x, y }) => ({ x: x + 120, y: y + 60 })));
    await phone.still();
    await phone.isClosed("a quick tap elsewhere on the open quote");
  },
  // The list is drawn again while the quotes load, on a refresh, a search, a filter and another page: the quote stays open
  // as long as it is listed, with the keyboard's place, and one that is out of sight is not open behind the staff's back.
  async staysOpenWhileListed(phone) {
    const [id] = quotes;
    const { page } = phone;
    await phone.tap(id);
    await phone.card(id).getByRole("button", { name: "More details" }).focus();
    await page.keyboard.press("Enter");
    await phone.card(id).getByRole("button", { name: "Modify quote" }).focus();
    await page.evaluate(() => loadQuoteDashboard({ preserveViewState: true }));
    await phone.ready();
    let shown = await phone.shown();
    assert(same(shown.open, [id]) && shown.focus === `${id} Modify quote`, "the list was read again and the quote or the keyboard's place is lost", shown);
    assert(await phone.card(id).getByRole("button", { name: "More details" }).getAttribute("aria-expanded") === "true", "More details closed by itself");
    await phone.reload();
    await phone.isOpen(id, "a refresh");
    const search = page.locator("#dashboardSearchInput");
    await search.fill("Synthetic Customer 1");
    shown = await phone.shown();
    assert(same(shown.open, [id]) && / dashboardSearchInput$/.test(shown.focus), "a search that holds the quote closed it or took the typing", shown);
    await search.fill("Synthetic Customer 2");
    await phone.isClosed("a search without the quote");
    await search.fill("");
    await phone.isClosed("after the search");
    await phone.tap(id);
    await page.locator("#dashboardStatusFilter").selectOption("draft");
    await phone.isClosed("a filter without the quote");
    await page.locator("#dashboardStatusFilter").selectOption("all");
    await phone.tap(id);
    await page.locator("#dashboardRangeSelect").selectOption("1");
    await phone.isClosed("another page");
    await page.locator("#dashboardRangeSelect").evaluate((item) => item.blur());
    await page.keyboard.press("Delete");
    assert(await page.locator("#quoteSessionDeleteModal").isHidden(), "Delete asks about a quote that is not on the screen");
    await phone.tap(quotes[5]);
    await phone.reload();
    await phone.isOpen(quotes[5], "a refresh on the second page");
    await page.locator("#dashboardPageSizeSelect").selectOption("20");
    assert(same((await phone.shown()).open, [quotes[5]]), "more quotes on the page closed the quote");
  },
  // The page goes to the open quote once, for the first list after a refresh, and only while staff leave the page alone.
  async leavesThePageToStaff(phone) {
    const id = quotes[4];
    const { page } = phone;
    const out = async (why) => {
      const shown = await phone.shown();
      assert(same(shown.open, [id]) && !shown.reached.length, `${why}: the quote is closed, or the page went to it`, shown);
      return shown.y;
    };
    await phone.tap(id);
    await phone.reload();
    await phone.isOpen(id, "a refresh, low in the list");
    // A slow picture: the browser puts the page back only when it has all of it, which may be after the list.
    await page.evaluate(() => { for (const scroller of [window, document.querySelector(".quote-dashboard-panel")]) scroller.scrollTo(0, innerHeight); });
    let finish;
    const slow = new Promise((resolve) => { finish = resolve; });
    await page.route((url) => url.pathname.endsWith(".svg") || url.pathname.endsWith(".png"), async (route) => { await slow; return route.fallback(); });
    await page.reload({ waitUntil: "commit" });
    await phone.ready();
    assert(await page.evaluate(() => document.readyState) !== "complete", "no picture of the page was slow");
    await phone.isOpen(id, "the list before the last picture");
    finish();
    await page.waitForLoadState("load");
    await phone.still();
    await phone.isOpen(id, "the last picture after the list");
    // A list that is read again later.
    await page.evaluate(() => { for (const scroller of [window, document.querySelector(".quote-dashboard-panel")]) scroller.scrollTo(0, 0); });
    await page.evaluate(() => loadQuoteDashboard({ preserveViewState: true }));
    await phone.ready();
    assert(await out("the list was read again") === 0, "the list read again moved the page");
    // A finger, a wheel or a key on the page before the first list is there.
    let arrive;
    let held;
    await page.route((url) => url.pathname === "/api/quote-sessions", async (route) => { await held; return route.fallback(); });
    for (const [touch, by] of Object.entries({
      pointerdown: () => page.touchscreen.tap(phone.viewport.width / 2, 8),
      wheel: () => page.mouse.wheel(0, 40),
      keydown: () => page.keyboard.press("PageDown"),
    })) {
      held = new Promise((resolve) => { arrive = resolve; });
      await page.reload();
      await page.waitForFunction(() => typeof state !== "undefined" && state.quoteSessionsLoading, null, { timeout: 30000 });
      // The list waits until the page has heard it: a wheel gets there only after the call that turns it is back.
      await page.evaluate((name) => { window.touched = false; window.addEventListener(name, () => { window.touched = true; }, { capture: true, once: true }); }, touch);
      await by();
      await page.waitForFunction(() => window.touched, null, { timeout: 10000 });
      arrive();
      await phone.ready();
      await out(`${touch}: staff touched the page first`);
    }
    // The phone's own keyboard makes the window lower: the search box stays where staff tapped it.
    const search = page.locator("#dashboardSearchInput");
    const top = () => search.evaluate((box) => Math.round(box.getBoundingClientRect().top));
    await search.scrollIntoViewIfNeeded();
    await phone.tapControl(search);
    const before = await top();
    await page.setViewportSize({ width: phone.viewport.width, height: Math.round(phone.viewport.height * 0.6) });
    await phone.still();
    assert(Math.abs(await top() - before) <= 1, "the phone's keyboard moved the search box away", { before, after: await top() });
    await out("the phone's keyboard came up");
  },
  // Held sideways the quote opens in its place too; it stays open, in view, as the phone is turned.
  async turned(phone) {
    const { width, height } = phone.viewport;
    const turned = { width: height, height: width };
    await phone.tap(quotes[1]);
    await phone.page.setViewportSize(turned);
    await phone.still();
    await phone.isOpen(quotes[1], "turned with a quote open");
    const picture = await phone.picture("turned");
    await phone.reload();
    await phone.isOpen(quotes[1], "turned, then refreshed");
    await phone.tap(quotes[1]);
    await phone.isClosed("a second tap, held sideways");
    await phone.tap(quotes[2]);
    await phone.isOpen(quotes[2], "a tap, held sideways");
    await phone.page.setViewportSize(phone.viewport);
    await phone.still();
    await phone.isOpen(quotes[2], "turned back");
    // Several ticked quotes have their panel, upright and sideways.
    await phone.page.locator("#dashboardSelectModeButton").tap();
    await phone.tapControl(phone.card(quotes[3]).locator("[data-dashboard-select-control]"));
    for (const size of [phone.viewport, turned]) {
      await phone.page.setViewportSize(size);
      await phone.still();
      const shown = await phone.shown();
      const names = await phone.page.locator("#dashboardSelectedSessionPanel .dashboard-selected-items strong").allInnerTexts();
      assert(!shown.open.length && names.length === 2 && await phone.page.getByRole("button", { name: "Delete selected" }).isVisible(), "two ticked quotes do not have their panel", { size, shown, names });
    }
    return { picture };
  },
  // Ticking: one ticked quote is open in its place, two have the panel, and one ticked on another page is still named.
  async ticking(phone) {
    const { page } = phone;
    const tick = async (id) => { await page.waitForTimeout(750); await phone.card(id).locator("[data-dashboard-select-control]").tap(); await phone.still(); };
    await page.locator("#dashboardSelectModeButton").tap();
    assert(!(await phone.shown()).panel, "an empty panel stands below the list");
    await tick(quotes[0]);
    let shown = await phone.shown();
    assert(same(shown.open, [quotes[0]]) && !shown.panel && shown.ticking && !shown.nested, "one ticked quote is not open in its place", shown);
    await tick(quotes[1]);
    shown = await phone.shown();
    assert(!shown.open.length && /LOCAL QUOTE HISTORY/i.test(shown.panel), "two ticked quotes do not have their panel", shown);
    await tick(quotes[1]);
    assert(same((await phone.shown()).open, [quotes[0]]), "one ticked quote again is not open in its place");
    await page.locator("#dashboardRangeSelect").selectOption("1");
    const words = await page.locator("#dashboardSidePanel").innerText();
    assert(/1\s*quote session selected/.test(words) && words.includes("Synthetic Customer 1"), "a quote ticked on another page is not named", words);
    await page.locator("#dashboardRangeSelect").selectOption("0");
    // Ticking by keyboard keeps the keyboard's place on the box.
    await phone.card(quotes[2]).locator("[data-dashboard-select]").focus();
    for (const ticked of [2, 1]) {
      await page.keyboard.press("Space");
      const now = await page.evaluate(() => [dashboardSelectedSessionIds().length, document.activeElement.matches("[data-dashboard-select]") && document.activeElement.closest("article").dataset.quoteSessionId]);
      assert(same(now, [ticked, quotes[2]]), "Space on a tick box loses the keyboard's place", now);
    }
    await tick(quotes[0]);
    await phone.isClosed("the last tick taken off");
  },
  // Tab goes from the quote to its actions in the order they stand, and on to the next quote; Enter and Space open and close.
  async keyboard(phone) {
    const [id, next] = quotes;
    const { page } = phone;
    const opener = phone.card(id).getByRole("button", { name: /Synthetic Customer 1/ });
    await opener.focus();
    await page.keyboard.press("Enter");
    await phone.isOpen(id, "Enter on a quote");
    const walked = [];
    for (let step = 0; step < 7; step += 1) { await page.keyboard.press("Tab"); walked.push((await phone.shown()).focus); }
    assert(same(walked, [...ACTIONS, "More details"].map((name) => `${id} ${name}`).concat(`${next} quote`)), "Tab does not follow the screen", walked);
    await page.keyboard.press("Shift+Tab");
    const line = await page.evaluate(() => getComputedStyle(document.activeElement).outlineStyle);
    assert(line === "solid", "the keyboard's place cannot be seen", line);
    await opener.focus();
    await page.keyboard.press("Space");
    assert((await phone.isClosed("Space on an open quote")).view === "dashboard", "Space opened the quote");
    await page.keyboard.press("Enter");
    await page.keyboard.press("ArrowDown");
    await phone.still();
    assert((await phone.isOpen(next, "the down arrow")).focus === `${next} quote`, "the keyboard's place does not follow the arrow");
  },
  // The narrowest and the widest phone, and a long name: every word stands in the card.
  async everyWidth(phone) {
    const pictures = [];
    for (const width of [320, 414, 480]) {
      await phone.page.setViewportSize({ width, height: phone.viewport.height });
      for (const id of [quotes[1], quotes[3]]) {
        await phone.tap(id);
        await phone.isOpen(id, `${width} px`);
        const cut = await phone.card(id).evaluate((item) => [...item.querySelectorAll("strong, span, dd, button, a")]
          .filter((part) => part.getClientRects().length && part.scrollWidth > part.clientWidth + 1 && getComputedStyle(part).display !== "inline").map((part) => part.textContent.trim()));
        assert(!cut.length, `${width} px: words are cut off`, cut);
      }
      pictures.push(await phone.picture(`long-name-${width}`));
    }
    return { pictures };
  },
};

// The fields above the list: up to 760 px wide Search, Sort by, Date range and Status, and From and To of a custom range, are as
// wide as their card, as Show and Range together are (#443, row 90). From 761 px on each keeps its place in the row, at most
// 280 px wide. Measured on a touch phone and in a computer's window.
const fields = async () => {
  for (const touch of [true, false]) {
    const { page } = await Phone.open({ width: 390, height: 844 }, { touch });
    const phone = new Phone(page, { width: 390, height: 844 });
    await page.locator("#dashboardDateFilter").selectOption("custom");
    const wrong = [];
    for (const width of [320, 375, 390, 430, 600, 760, 761, 1280, 1440]) {
      await page.setViewportSize({ width, height: 844 });
      await phone.still();
      const found = await page.evaluate(() => {
        const size = (node) => node.getBoundingClientRect();
        const inner = (node) => { const [box, style] = [size(node), getComputedStyle(node)]; return [box.left + parseFloat(style.borderLeftWidth) + parseFloat(style.paddingLeft), box.right - parseFloat(style.borderRightWidth) - parseFloat(style.paddingRight)]; };
        const label = (id) => document.getElementById(id).closest("label");
        const ends = (node) => { const { left, right } = size(node); return [left, right]; };
        const toolbar = document.querySelector(".dashboard-list-toolbar");
        const range = document.querySelector("#dashboardCustomDateRange");
        const tracks = (node) => getComputedStyle(node).gridTemplateColumns.split(" ").map(parseFloat);
        return { card: inner(toolbar), range: inner(range), page: document.documentElement.scrollWidth - innerWidth, single: tracks(document.querySelector(".dashboard-controls")).length === 1,
          columns: getComputedStyle(document.querySelector(".dashboard-controls")).display === "contents" ? tracks(toolbar).slice(1, 5) : tracks(document.querySelector(".dashboard-controls")),
          four: ["dashboardSearchInput", "dashboardSortSelect", "dashboardDateFilter", "dashboardStatusFilter"].map((id) => [ends(label(id)), ends(document.getElementById(id))]),
          two: ["dashboardDateStartInput", "dashboardDateEndInput"].map((id) => [ends(label(id)), ends(document.getElementById(id))]),
          below: [ends(label("dashboardPageSizeSelect"))[0], ends(label("dashboardRangeSelect"))[1]] };
      });
      const near = (one, other) => one.every((end, at) => Math.abs(end - other[at]) < 0.6);
      const fills = (boxes, card) => boxes.every((ends) => ends.every((box) => near(box, card)));
      if (found.page > 0) wrong.push({ width, touch, why: "the page is too wide", found });
      if (width <= 760 && !(found.single && fills(found.four, found.card) && fills(found.two, found.range) && near(found.below, found.card))) wrong.push({ width, touch, why: "a field ends before its card", found });
      const wide = ([left, right]) => right - left;
      if (width > 760 && !(found.columns.length === 4 && found.four.every((ends, at) => ends.every((box) => Math.abs(wide(box) - Math.min(280, found.columns[at])) < 0.6)))) wrong.push({ width, touch, why: "a field moved on a wider screen", found });
      if (touch) result.cases[`fields ${width}`] = { picture: await phone.picture(`fields-${width}`) };
    }
    assert(!wrong.length, "the Dashboard's fields are not as wide as they should be", wrong);
    await page.context().close();
  }
};

// On a computer, and on a narrow window that is no phone, a quote still has its panel and a second click ticks it.
const computer = async () => {
  for (const viewport of [COMPUTER, { width: 900, height: 420 }, { width: 800, height: 900 }]) {
    const { page, ...rest } = await Phone.open(viewport, { touch: false });
    const phone = Object.assign(new Phone(page, viewport), rest);
    await phone.card(quotes[0]).locator("strong").first().click();
    let shown = await phone.shown();
    assert(!shown.open.length && /SELECTED SESSION/i.test(shown.panel) && await page.locator("#dashboardSidePanel [data-dashboard-panel-action='modify-session']").count() === 1, "a computer lost its panel", { viewport, shown });
    assert(same(await phone.card(quotes[0]).evaluate((item) => [item.getAttribute("role"), item.tabIndex, item.getAttribute("aria-selected")]), ["button", 0, "true"]), "a computer's card changed");
    await phone.card(quotes[0]).locator("strong").first().click();
    shown = await phone.shown();
    assert(shown.ticking && !shown.open.length, "a second click on a computer no longer ticks", { viewport, shown });
    await page.context().close();
  }
};

try {
  await run.start({ raw: {} }, { storage: "sqlite" });
  await run.seedDatabase();
  await saveQuotes();
  const failures = [];
  const waiting = Object.entries(cases).flatMap(([name, check]) => Object.entries(PHONES).map(([size, viewport]) => [`${name} ${size}`, async () => {
    const phone = await Phone.open(viewport);
    try { return await check(phone); } catch (error) { await phone.picture(`failed-${name}`); throw error; } finally { await phone.page.context().close(); }
  }])).concat([["computer", computer], ["fields", fields]]).filter(([name]) => !only.length || only.includes(name.split(" ")[0]));
  // A few cases at a time, each in a browser context of its own. Every case runs, so one failure does not hide another.
  await Promise.all(Array.from({ length: AT_ONCE }, async () => {
    while (waiting.length) {
      const [name, check] = waiting.shift();
      try { result.cases[name] = { status: "PASS", ...await check() }; } catch (error) { failures.push(`${name}: ${error.message}`); }
    }
  }));
  assert(!failures.length, `${failures.length} cases failed:\n${failures.join("\n")}`);
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
