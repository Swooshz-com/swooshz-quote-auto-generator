// What staff can read and reach on a phone: Re's answer buttons, the steps, Output's prices, the Dashboard's figures and
// the tap that goes to them, the box a "This step is blocked" message names, the letters under B, I and U, and an
// admin's template editor and price list. Every check measures the real page after real clicks and typing, and all of
// them are reported together. Synthetic data, loopback only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { QuoteFlow, cannedDraft } from "./lib/quote-flow-steps.mjs";
import fs from "node:fs/promises";
import path from "node:path";

const PHONE = { width: 375, height: 740 };
const SMALL_PHONE = { width: 320, height: 568 };
const COMPUTER = { width: 1440, height: 900 };
const CUSTOMER = "Bright Harbour Trading And Events (Singapore) Pte Ltd";
const TITLE = "Harbour Lights Regional Trade Exhibition 2027 - Island Booth Build And Dismantle";
const run = new SyntheticQuoteRun("phone-screens");
const faults = [];
const seen = {};
const check = (name, ok, detail) => { seen[name] = ok ? "ok" : detail; if (!ok) faults.push([name, detail]); };

try {
  await run.start(cannedDraft([
    { id: "carpet", section: "Synthetic Floors", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile" },
    { id: "vinyl", section: "Synthetic Floors", text: "sqm synthetic vinyl floor finish", quantity: 1234.56, unit: "sqm", keyword: "synthetic-floors-synthetic-vinyl-floor-finish" },
    { id: "thing", section: "Synthetic Furniture", text: "Thing K for the storage room", quantity: 7, unit: "" },
  ]), { storage: "sqlite" }); // Quote templates are kept in the database.
  await run.seedDatabase();
  const page = await run.signedInPage();
  page.setDefaultTimeout(10000);
  const flow = new QuoteFlow(run, page);

  // The page stands still: no move or scroll of its own is going on, and nothing changed place over a few frames.
  const still = () => page.evaluate(async () => {
    const frame = () => new Promise((resolve) => requestAnimationFrame(resolve));
    const places = () => [scrollX, scrollY, ...[...document.querySelectorAll(".workspace-pane-scroll, .basis-chat-panel, .modal-panel")].map((box) => box.scrollTop)].join();
    const moving = () => document.getAnimations().some((item) => item instanceof CSSTransition && item.playState === "running");
    for (let same = 0, last = ""; same < 5;) {
      await frame();
      const now = places();
      same = now === last && !moving() ? same + 1 : 0;
      last = now;
    }
  });
  const size = async (wanted) => { await page.setViewportSize(wanted); await still(); };
  const picture = async (name) => page.screenshot({ path: path.join(run.runRoot, name + ".png") });
  // A word is cut when its box is narrower than it, and out of reach when something lies over it.
  const cut = (selector) => page.locator(selector).evaluateAll((all) => all.filter((item) => item.getClientRects().length)
    .filter((item) => item.scrollWidth > item.clientWidth + 1).map((item) => (item.value || item.textContent).trim().slice(0, 40)));
  const reachable = (selector) => page.evaluate((selector) => {
    const item = document.querySelector(selector);
    if (!item) return false;
    const box = item.getBoundingClientRect();
    const [x, y] = [box.left + box.width / 2, box.top + box.height / 2]; // The middle of each edge: Send is round.
    return [[box.left + 4, y], [box.right - 4, y], [x, box.top + 4], [x, box.bottom - 4]].every(([x, y]) => {
      const top = document.elementFromPoint(x, y);
      return Boolean(top) && (item === top || item.contains(top));
    });
  }, selector);
  // The place of an element's words, or of its text that holds `part`, and on how many lines they stand.
  const words = (locator, part = "") => locator.evaluate((item, part) => {
    const texts = document.createTreeWalker(item, NodeFilter.SHOW_TEXT);
    const places = [];
    while (texts.nextNode()) {
      if (!texts.currentNode.data.trim() || !texts.currentNode.data.includes(part)) continue;
      const range = document.createRange();
      range.selectNodeContents(texts.currentNode);
      places.push(...range.getClientRects());
    }
    return { text: item.textContent.trim(), left: Math.min(...places.map((place) => place.left)), right: Math.max(...places.map((place) => place.right)),
      lines: new Set(places.map((place) => Math.round(place.top))).size };
  }, part);
  const edges = (locator) => locator.evaluate((item) => { const { left, right } = item.getBoundingClientRect(); return { left, right }; });
  const overlap = (first, second) => page.evaluate(([first, second]) => {
    const [a, b] = [first, second].map((selector) => document.querySelector(selector).getBoundingClientRect());
    return a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
  }, [first, second]);
  const panel = () => page.evaluate(() => state.activeSidePanel);
  const messageIsOpen = () => page.locator("#stepMessagePopup").isVisible();

  await run.buildToBasis(page, { details: { customer: CUSTOMER, project: TITLE } });
  await flow.idle();

  // A line without a unit: its words stand clear of the confidence mark on two lines. A long quantity keeps to one.
  // The app now asks for such a unit after an analysis; a quote kept from before still holds one.
  await page.evaluate(() => {
    const thing = state.quoteBasisSections.flatMap((section) => section.lines).find((line) => line.id === "thing");
    Object.assign(thing, { unit: "", quantity_estimate: null });
    updateQuoteBasisCard("edited");
  });
  await size(COMPUTER);
  const line = (id) => page.locator(`#basisReviewSurface li[data-basis-key="${id}"]`);
  const unitNeeded = await words(line("thing").locator(".basis-quantity-text"));
  assert(unitNeeded.text === "7 (unit needed)", "the line without a unit does not say so", unitNeeded);
  const mark = await edges(line("thing").locator(".basis-confidence-pill"));
  check("(unit needed) stands clear of the confidence mark", unitNeeded.left >= mark.right && unitNeeded.lines === 2, { unitNeeded, mark });
  const long = await words(line("vinyl").locator(".basis-quantity-text"));
  check("1,234.56 sqm stands on one line", long.lines === 1, long);
  await line("thing").scrollIntoViewIfNeeded();
  await picture("unit-needed-1440");
  for (const [name, wanted] of [["computer", COMPUTER], ["phone", PHONE]]) {
    await size(wanted);
    await line("thing").locator(".basis-line-tool").click();
    const quantity = await words(page.locator(".basis-chat-selected-quantity"));
    const [before, after] = [await edges(page.locator(".basis-chat-selected-line .basis-confidence-pill")), await words(page.locator(".basis-chat-selected-text"))];
    check(`Re, ${name}: (unit needed) stands clear of what is beside it`, quantity.text === "7 (unit needed)" && quantity.left >= before.right
      && (name === "phone" || quantity.right <= after.left), { quantity, before, after });
    await page.keyboard.press("Escape");
    await page.locator("#basisChatOverlay").waitFor({ state: "hidden", timeout: 10000 });
  }

  // The items a line may be: name, price and unit are read whole inside each button, which stays inside the card.
  const offer = (item, description) => ({ pricing_keyword: `synthetic-floors-synthetic-${item}`, description, section: "Synthetic Floors", unit: "sqm" });
  const offersOf = (matches) => page.evaluate((matches) => {
    const thing = state.quoteBasisSections.flatMap((section) => section.lines).find((line) => line.id === "thing");
    Object.assign(thing, { tag: "Custom", custom_pricing: true, possible_pricing_matches: matches });
    updateQuoteBasisCard("edited");
  }, matches);
  const offerButtons = `#basisReviewSurface li[data-basis-key="thing"] .basis-line-possible-match`;
  await offersOf([offer("carpet-tile", "Synthetic carpet tile for the storage room, heavy duty, laid on underlay, with aluminium edging on two sides"), offer("vinyl-floor-finish", "Synthetic vinyl floor finish")]);
  for (const width of [320, 375, 480]) {
    await size({ width, height: 740 });
    await line("thing").scrollIntoViewIfNeeded();
    const card = await edges(page.locator("#basisReviewSurface"));
    const offers = await Promise.all([0, 1].map((at) => words(page.locator(offerButtons).nth(at))));
    const boxes = await Promise.all([0, 1].map((at) => edges(page.locator(offerButtons).nth(at))));
    check(`${width} px: each offer is read whole, with its price and unit`, !(await cut(offerButtons)).length
      && offers.every(({ text, left, right }, at) => /, [\d,]+\.\d\d SGD per sqm$/.test(text) && left >= boxes[at].left && right <= boxes[at].right && boxes[at].right <= card.right)
      && offers[0].lines > 1, { card, offers, boxes });
    await picture(`offers-${width}`);
  }
  await offersOf([]);

  // Re: the answer's buttons are in view without searching, and the message box can be reached.
  await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ text: "Synthetic carpet tile to the whole floor, with an edge trim all round", tag: "Include", quantity: 36, unit: "sqm" }));
  // A computer window that all of Re just fits: nothing scrolls, yet the answer brings Apply to where Send was. Its height
  // hangs on the fonts, so it is looked up with an answer in place: Send's place is the one without the answer.
  const justFits = async () => {
    await size(COMPUTER);
    await line("carpet").locator(".basis-line-tool").click();
    await page.locator("#basisChatPrompt").fill("With an edge trim please");
    const earlier = await page.locator("#basisChatMessages > *").count();
    await page.locator("#basisChatSendButton").click();
    await page.locator("#basisChatApplyButton:not([disabled])").waitFor({ state: "visible", timeout: 30000 });
    await flow.idle();
    let found = null;
    for (let height = 800; height >= 600 && !found; height -= 5) {
      await page.setViewportSize({ width: COMPUTER.width, height });
      if (await page.evaluate((earlier) => {
        const answer = [...document.querySelectorAll("#basisChatMessages > *")].slice(earlier).concat(...document.querySelectorAll("#basisChatProposal, #basisChatProposalActions"));
        const box = document.querySelector(".basis-chat-panel");
        box.scrollTop = 0;
        for (const part of answer) part.style.display = "none";
        const send = document.querySelector("#basisChatSendButton").getBoundingClientRect();
        for (const part of answer) part.style.display = "";
        const actions = document.querySelector("#basisChatProposalActions").getBoundingClientRect();
        return document.elementFromPoint(send.left + send.width / 2, send.top + send.height / 2)?.id === "basisChatApplyButton"
          && actions.bottom <= Math.min(innerHeight, box.getBoundingClientRect().bottom);
      }, earlier)) found = { width: COMPUTER.width, height };
    }
    await page.locator("#basisChatKeepButton").click();
    await page.keyboard.press("Escape");
    await page.locator("#basisChatOverlay").waitFor({ state: "hidden", timeout: 10000 });
    assert(found, "no window height brings Apply to where Send was without a scroll");
    return found;
  };
  for (const [name, given] of [["phone", PHONE], ["low laptop window", { width: 1366, height: 600 }], ["window that all of it just fits", null]]) {
    const wanted = given || await justFits();
    await size(wanted);
    await line("carpet").locator(".basis-line-tool").click();
    await page.locator("#basisChatPrompt").fill("With an edge trim please");
    await still();
    const sendButton = await page.locator("#basisChatSendButton").boundingBox();
    // The answer can bring Apply to where Send was: a second press on Send just then is not a yes to words nobody read.
    await page.evaluate(([x, y]) => {
      const actions = document.querySelector("#basisChatProposalActions");
      globalThis.pressWithTheAnswer = null;
      const watch = new MutationObserver(() => {
        if (actions.hidden) return;
        watch.disconnect();
        requestAnimationFrame(() => {
          const button = document.elementFromPoint(x, y)?.closest("button");
          button?.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, detail: 1 }));
          globalThis.pressWithTheAnswer = { on: button?.id || "", waits: state.basisChat.proposal !== null, scrolled: document.querySelector(".basis-chat-panel").scrollTop };
        });
      });
      watch.observe(actions, { attributes: true, attributeFilter: ["hidden"] });
    }, [sendButton.x + sendButton.width / 2, sendButton.y + sendButton.height / 2]);
    await page.locator("#basisChatSendButton").click();
    await page.waitForFunction(() => pressWithTheAnswer, null, { timeout: 30000 });
    const pressed = await page.evaluate(() => pressWithTheAnswer);
    check(`Re, ${name}: a press on Send as the answer comes applies nothing`,
      pressed.waits && (given || (pressed.on === "basisChatApplyButton" && !pressed.scrolled)), { ...pressed, ...wanted });
    if (!pressed.waits) { // it was applied unread, which closed it: asked again for the checks below
      await flow.idle();
      if (await page.locator("#basisChatOverlay").isHidden()) await line("carpet").locator(".basis-line-tool").click();
      await page.locator("#basisChatPrompt").fill("With an edge trim please");
      await page.locator("#basisChatSendButton").click();
    }
    await page.locator("#basisChatApplyButton:not([disabled])").waitFor({ state: "attached", timeout: 30000 });
    await flow.idle();
    await still();
    check(`Re, ${name}: Discard and Apply are in view`, await reachable("#basisChatKeepButton") && await reachable("#basisChatApplyButton"), "they lie below the window's end");
    await picture(`re-answer-${wanted.width}`);
    const box = await page.locator(".basis-chat-panel").boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, 2000);
    await page.waitForFunction(() => { const list = document.querySelector(".basis-chat-panel"); return list.scrollTop + list.clientHeight >= list.scrollHeight - 1; }, null, { timeout: 3000 }).catch(() => {});
    await still();
    check(`Re, ${name}: the message box and Send can be reached`, await reachable("#basisChatPrompt") && await reachable("#basisChatSendButton"), "nothing scrolls to them");
    await page.keyboard.press("Escape");
    await page.locator("#basisChatOverlay").waitFor({ state: "hidden", timeout: 10000 });
  }

  // Customer: the format shows in the date box, and B, I and U do not lie over the words being typed.
  await size(PHONE);
  await run.openPanel(page, "customer");
  await page.locator("#quoteDate").click();
  for (const command of ["bold", "italic", "underline"]) await page.locator(`[data-date-format-command="${command}"]`).click();
  const dateLook = await page.locator("#quoteDate").evaluate((box) => { const look = getComputedStyle(box); return [look.fontWeight, look.fontStyle, look.textDecorationLine].join(" "); });
  check("B, I and U show in the date box", dateLook === "700 italic underline", dateLook);
  await page.locator("#projectTitleEditor").click();
  await page.keyboard.press("End");
  await page.keyboard.type(" A");
  await still();
  const TOOLS = ".rich-text-field:has(#projectTitleEditor) .rich-text-toolbar";
  check("B, I and U leave the title's words free and can be pressed", !await overlap("#projectTitleEditor", TOOLS) && await reachable(TOOLS + " .rich-text-tool"), "the bar lies over the box or cannot be pressed");
  await picture("title-and-date-375");
  await page.locator("#showName").click();
  check("a long title shows its first words again", await page.locator("#projectTitleEditor").evaluate((box) => box.scrollLeft) === 0, "it stays at its end");
  await flow.idle();

  // A refused button pressed at the page's end, then the same place again at once, as staff do when nothing seems to
  // happen: the step stays. The box the message names first is free, with its label.
  const pressAtEnd = async (button) => {
    await page.evaluate(() => scrollTo(0, document.documentElement.scrollHeight));
    await still();
    const box = await page.locator(button).boundingBox();
    const press = () => page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await press();
    await page.locator("#stepMessagePopup").waitFor({ state: "visible", timeout: 10000 });
    await still();
    return press;
  };
  const firstBox = (first) => page.evaluate((selector) => {
    const box = document.querySelector(selector).getBoundingClientRect();
    const label = document.querySelector(selector).closest(".field-control").getBoundingClientRect();
    return { top: box.top, bottom: box.bottom, label: label.top, message: document.querySelector("#stepMessagePopup").getBoundingClientRect().top };
  }, first);
  const isFree = ({ top, bottom, label, message }) => top >= 0 && bottom <= message && label >= 0;
  const refusedNext = async (name, wanted, step, first) => {
    await size(wanted);
    const again = await pressAtEnd("#sideNextButton");
    const place = await firstBox(first);
    check(`${name}, ${wanted.width} px: the first box the message names is free`, isFree(place), place);
    await picture(`refused-${name.replace(/\W+/g, "-")}-${wanted.width}`);
    await again();
    await still();
    check(`${name}, ${wanted.width} px: a second press stays on the step`, await panel() === step, await panel());
    if (await messageIsOpen()) await page.locator("#stepMessagePopupClose").click();
    if (await panel() !== step) await run.openPanel(page, step); // so that the checks after a fault are still made
  };
  const details = { "#clientNameEditor": CUSTOMER, "#clientAddressEditor": "Synthetic address", "#clientAttentionEditor": "Synthetic Reviewer",
    "#clientTitleEditor": "Synthetic Lead", "#projectTitleEditor": TITLE, "#showName": "Synthetic Show", "#projectNumberEditor": "SQ-2027-014" };
  const empty = async (boxes) => { for (const [box, value] of Object.entries(details)) await page.locator(box).fill(boxes.includes(box) ? "" : value); };
  // The box is in view already: the page stands still, and Next stays under the finger. It comes first: a refusal that
  // moves the page leaves room below it, and at the end of that room the page could not move here.
  await empty(["#showName"]);
  await size(PHONE);
  await page.evaluate(() => scrollTo(0, document.documentElement.scrollHeight));
  await still();
  const end = await page.evaluate(() => scrollY);
  await (await pressAtEnd("#sideNextButton"))();
  await still();
  check("Only Show name empty, 375 px: its box is in view already, so the page stands still and the step stays",
    await panel() === "customer" && await page.evaluate(() => scrollY) === end, [await panel(), end, await page.evaluate(() => scrollY)]);
  if (await messageIsOpen()) await page.locator("#stepMessagePopupClose").click();
  for (const [name, boxes] of [["Only Project number empty", ["#projectNumberEditor"]], ["Only Client name empty", ["#clientNameEditor"]],
    ["Client address and Project number empty", ["#clientAddressEditor", "#projectNumberEditor"]], ["Every Customer box empty", Object.keys(details)]]) {
    await empty(boxes);
    for (const wanted of [PHONE, SMALL_PHONE]) await refusedNext(name, wanted, "customer", boxes[0]);
  }
  // A refusal after an earlier one: the room is there already, so the page moves less and Back can come where Next was.
  await empty(["#clientAddressEditor"]);
  await refusedNext("Only Client address empty, after an earlier refusal", { width: 412, height: 915 }, "customer", "#clientAddressEditor");
  // The same with a finger, low on Next, where Back is nearest: the browser gives a tap to a button within the finger's reach.
  const touch = await page.context().newCDPSession(page);
  await touch.send("Emulation.setTouchEmulationEnabled", { enabled: true });
  await page.evaluate(() => scrollTo(0, document.documentElement.scrollHeight));
  await still();
  const pressedNext = await page.locator("#sideNextButton").boundingBox();
  const tapLow = async () => {
    const touchPoints = [{ x: pressedNext.x + pressedNext.width / 2, y: pressedNext.y + pressedNext.height * 0.85, radiusX: 16, radiusY: 16 }];
    await touch.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints });
    await touch.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    await still();
  };
  await tapLow();
  await page.locator("#stepMessagePopup").waitFor({ state: "visible", timeout: 10000 });
  await still();
  await tapLow();
  check("Only Client address empty, after an earlier refusal, 412 px: a second tap low on Next stays on the step", await panel() === "customer", await panel());
  if (await messageIsOpen()) await page.locator("#stepMessagePopupClose").click();
  if (await panel() !== "customer") await run.openPanel(page, "customer");
  await touch.send("Emulation.setTouchEmulationEnabled", { enabled: false });
  // The room below stays while staff type what was missing: the box does not move under them.
  await empty(["#projectNumberEditor"]);
  await size(PHONE);
  await pressAtEnd("#sideNextButton");
  await page.locator("#projectNumberEditor").click();
  await still();
  const before = await page.locator("#projectNumberEditor").boundingBox();
  await page.keyboard.type("S");
  await page.locator("#stepMessagePopup").waitFor({ state: "hidden", timeout: 10000 });
  await still();
  const after = await page.locator("#projectNumberEditor").boundingBox();
  check("the box stays in place when its message closes", before.y === after.y, { before: before.y, after: after.y });
  // On a computer the message lies beside the boxes: the page does not move.
  await empty(["#clientNameEditor", "#projectNumberEditor"]);
  await size({ width: 1280, height: 600 });
  const button = page.locator("#sideNextButton");
  await button.scrollIntoViewIfNeeded();
  await page.evaluate(() => document.querySelector(".workspace-pane-scroll").scrollTo(0, 1e6)); // Client name lies out of view
  await still();
  const place = () => page.evaluate(() => [scrollY, document.querySelector(".workspace-pane-scroll").scrollTop]);
  const stood = await place();
  await button.click({ force: true }); // greyed out, as a blocked Next is
  await page.locator("#stepMessagePopup").waitFor({ state: "visible", timeout: 10000 });
  await still();
  check("a computer's page does not move for a message", String(stood) === String(await place()), { stood, now: await place() });
  await empty([]);
  await flow.idle();

  // An edited Customer step is saved with Next before the later steps open again.
  await size({ width: 1280, height: 900 });
  const next = async (step) => {
    await page.locator("#sideNextButton").click();
    await page.waitForFunction((name) => state.activeSidePanel === name && !appIsBusy(), step, { timeout: 30000 });
  };
  await next("quote_company");
  const header = await page.locator("#headerDetailsEditor").innerText();
  await page.locator("#headerDetailsEditor").fill("");
  await refusedNext("Header details empty", PHONE, "quote_company", "#headerDetailsEditor");
  await page.locator("#headerDetailsEditor").fill(header);
  // Every detail a blocked step can name has its box, big enough to see, found as the page finds it.
  const boxless = {};
  for (const [step, list] of [["customer", "missingCustomerFields"], ["quote_company", "missingQuoteCompanyFields"]]) {
    await run.openPanel(page, step);
    Object.assign(boxless, await page.evaluate((list) => {
      const named = [...String(globalThis[list]).matchAll(/missing\.push\("([^"]+)"\)/g)].map((match) => match[1]);
      if (named.length < 9) return { [list]: `only ${named.length} details found` };
      return Object.fromEntries(named.map((name) => [name, BlockedStepMessage.boxesNamedIn?.(name).map((box) => box.getBoundingClientRect()) || []])
        .filter(([, boxes]) => boxes.length !== 1 || boxes[0].width < 20 || boxes[0].height < 20));
    }, list));
  }
  check("every detail a blocked step names has its box", !Object.keys(boxless).length, boxless);
  await flow.idle();

  // Output: all five steps, the logo, prices and amounts.
  await size({ width: 1280, height: 900 });
  await next("basis");
  await run.tag(page, "thing", "Exclude");
  await run.tag(page, "vinyl", "Exclude");
  await run.tickOpenLines(page);
  await run.confirm(page);
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 60000 });
  await flow.idle();
  await size(PHONE);
  const steps = await page.locator(".command-rail").evaluate((bar) => [...bar.querySelectorAll(".rail-button")].map((step) => {
    const [box, frame] = [step.getBoundingClientRect(), bar.getBoundingClientRect()];
    return [step.textContent.trim(), box.left >= frame.left && box.right <= frame.right && step.scrollWidth <= step.clientWidth + 1];
  }));
  check("all five steps stand in the bar", steps.length === 5 && steps.every(([, whole]) => whole), steps);
  for (const width of [SMALL_PHONE.width, PHONE.width, 1024]) {
    await size({ width, height: PHONE.height });
    const logo = await page.locator(".brand-mark").evaluate((mark) => [mark.clientWidth, mark.querySelector("img").offsetWidth, document.documentElement.scrollWidth - document.documentElement.clientWidth]);
    check(`the logo is whole at ${width} px`, logo[0] >= logo[1] && logo[2] <= 0, logo);
  }
  await size(PHONE);
  const carpetRow = await page.evaluate(() => state.outputRows.find((row) => row.source_basis_line_id === "carpet").description);
  const editor = await flow.openPriceEditor(carpetRow);
  await editor.fill("");
  await editor.pressSequentially("38500.55");
  check("a price shows whole while it is typed", !(await cut("[data-output-editor-field]")).length, await editor.evaluate((box) => `${box.clientWidth} px for ${box.scrollWidth}`));
  await picture("price-375");
  await editor.fill("3465.05");
  await editor.press("Enter");
  await flow.idle();
  const amount = page.locator(`#outputSidePanel .amount-cell`, { hasText: "124,741.80" }).first();
  assert(await amount.count(), "the row does not show 36 x 3,465.05");
  const amountWords = await words(amount, "124,741.80");
  check("an amount above 100,000 stands on one line", amountWords.lines === 1, amountWords);
  await picture("amount-375");
  // The buttons at Output's end: Back in a row of its own, both files side by side below it, every word whole.
  const fileButtons = async (name, widths, picturesAt = []) => {
    for (const width of widths) {
      await size({ width, height: PHONE.height });
      await page.evaluate(() => scrollTo(0, document.documentElement.scrollHeight));
      await still();
      const [back, excel, pdf] = await page.evaluate(() => ["#sideBackButton", "#sideDownloadButton", "#sideViewPdfButton"].map((selector) => {
        const button = document.querySelector(selector);
        const [box, text] = [button.getBoundingClientRect(), document.createRange()];
        text.selectNodeContents(button);
        const words = text.getBoundingClientRect();
        return { left: box.left, right: box.right, top: box.top, bottom: box.bottom, whole: words.left >= box.left && words.right <= box.right && words.top >= box.top && words.bottom <= box.bottom,
          lines: new Set([...text.getClientRects()].map((line) => Math.round(line.top))).size };
      }));
      check(`${name}, ${width} px: Back has its own row, and both files stand below it with every word whole${width < 360 ? "" : " on one line"}`,
        back.bottom <= excel.top && excel.top === pdf.top && excel.right <= pdf.left && back.left === excel.left && back.right === pdf.right && [back, excel, pdf].every((button) => button.whole && (width < 360 || button.lines === 1)), { back, excel, pdf });
      if (picturesAt.includes(width)) await picture(`output-buttons-${name.replace(/\W+/g, "-")}-${width}`);
    }
    await size(PHONE);
  };
  const FILE_WIDTHS = [SMALL_PHONE.width, 360, PHONE.width, 640];
  await fileButtons("Files on", FILE_WIDTHS, FILE_WIDTHS);
  await page.evaluate(() => showExcelGeneratingModal());
  await fileButtons("While a file is made", FILE_WIDTHS, [PHONE.width]);
  await page.evaluate(() => hideExcelGeneratingModal());
  // Both files refused, pressed at the page's end and pressed again: Output stays.
  await page.evaluate(() => { state.outputRows[0].quantity = 0; renderPricingMatches(state.outputRows); syncControlStates(); });
  assert(await page.locator("#sideDownloadButton.is-disabled[title]:not([title=''])").count(), "the files are not greyed out with their reason");
  await fileButtons("Files greyed out", FILE_WIDTHS, [PHONE.width]);
  for (const file of ["#sideDownloadButton", "#sideViewPdfButton"]) {
    const again = await pressAtEnd(file);
    await again();
    await still();
    check(`${file} refused and pressed twice stays on Output`, await panel() === "output" && await messageIsOpen(), await panel());
    if (await messageIsOpen()) await page.locator("#stepMessagePopupClose").click();
  }
  await page.evaluate(() => { state.outputRows[0].quantity = 36; renderPricingMatches(state.outputRows); syncControlStates(); });
  await flow.idle();

  // Dashboard: every tap on a quote goes to its panel, which shows every figure; ticking several stays at the list.
  const first = await flow.quoteId();
  await flow.toDashboard();
  await size(COMPUTER); // the copy is only needed for the list
  const second = await flow.duplicate(first);
  await flow.toDashboard();
  await size(PHONE);
  await page.evaluate(() => setDashboardSelection("", { mode: "clear" }));
  const card = (quote) => page.locator(`#dashboardSessionsList [data-quote-session-id="${quote}"]`);
  const tap = async (quote) => { await card(quote).click(); await still(); };
  const atPanel = async (name) => check(name, await reachable("#dashboardSelectedSessionPanel .dashboard-selected-summary-grid > *")
    && !await page.evaluate(() => state.dashboardSelectionMode), "it stays at the list or starts ticking");
  await tap(first);
  await atPanel("a tap on a quote brings its panel into view");
  await picture("dashboard-tap-375");
  const figures = await page.locator(".dashboard-selected-summary-grid").evaluate((grid) => [grid.clientHeight, grid.scrollHeight]);
  check("the Dashboard's figures show without a scroll of their own", figures[0] >= figures[1] - 1, figures);
  await tap(first);
  await atPanel("a second tap on the same quote goes to its panel again");
  await tap(second);
  await atPanel("a tap on the next quote goes to its panel");
  await flow.refresh();
  await card(second).waitFor({ state: "visible", timeout: 20000 });
  await tap(second);
  await atPanel("a tap after a refresh goes to the panel");
  await page.locator("#dashboardSelectModeButton").click();
  await tap(first);
  const ticked = await page.evaluate(() => [state.dashboardSelectionMode, dashboardSelectedSessionIds().length]);
  check("after Select a tap ticks and stays at the list", String(ticked) === "true,2" && await reachable(`#dashboardSessionsList [data-quote-session-id="${first}"] .dashboard-session-title-group`), ticked);
  await page.evaluate(() => setDashboardSelection("", { mode: "clear" }));
  // In a window as wide as a small tablet a button of the panel comes to lie where the quote was: the second tap of a
  // double tap does not press it, a key at once and a tap a moment later do. Delete session only asks.
  await size({ width: 600, height: 960 });
  const DELETE = "#dashboardSelectedSessionPanel .dashboard-delete-action";
  const question = page.locator("#quoteSessionDeleteModal");
  await tap(first);
  const target = await page.locator(DELETE).boundingBox();
  const [x, y] = [target.x + target.width / 2, target.y + target.height / 2];
  await page.evaluate(() => setDashboardSelection("", { mode: "clear" }));
  await card(first).evaluate((item, y) => { const box = item.getBoundingClientRect(); scrollBy(0, box.top + box.height / 2 - y); }, y);
  await still();
  const on = (selector) => page.evaluate(([x, y, selector]) => Boolean(document.elementFromPoint(x, y)?.closest(selector)), [x, y, selector]);
  assert(await on(`[data-quote-session-id="${first}"]`), "the quote does not lie where the panel's button comes");
  await page.mouse.click(x, y);
  await page.mouse.click(x, y);
  await still();
  assert(await question.isVisible() || await on(DELETE), "the panel's button did not come under the finger");
  check("the second tap of a double tap on a quote presses nothing in its panel", await question.isHidden(), "it asks to delete the quote");
  if (await question.isVisible()) await page.keyboard.press("Escape");
  await page.evaluate(() => setDashboardSelection("", { mode: "clear" }));
  await card(first).click();
  await page.locator(DELETE).press("Enter");
  check("a key presses the panel's button at once", await question.isVisible(), "nothing asks");
  if (await question.isVisible()) await page.keyboard.press("Escape");
  await tap(first);
  await page.waitForFunction(() => typeof dashboardPanelJump === "undefined" || performance.now() - dashboardPanelJump.wentAt > PageJump.SEEN_AFTER_MS, null, { timeout: 5000 });
  await page.locator(DELETE).click();
  check("a later tap presses the panel's button", await question.isVisible(), "nothing asks");
  if (await question.isVisible()) await page.keyboard.press("Escape");
  await page.evaluate(() => setDashboardSelection("", { mode: "clear" }));

  // An admin's screens at the same width.
  await size({ width: PHONE.width, height: 812 });
  await page.locator("#settingsButton").click();
  await page.locator("#settingsTemplatesTab").click();
  await page.locator("#qtNewButton").click();
  await page.locator(".qt-pair input").first().waitFor({ state: "visible", timeout: 15000 });
  const PAIRS = ".qt-pair input:not([type='color'])";
  check("a template's text size and colour codes show whole", !(await cut(PAIRS)).length, await cut(PAIRS));
  await page.locator(".qt-pair").first().scrollIntoViewIfNeeded();
  await picture("template-page-style-375");
  // At 100% the page is wider than its frame and scrolls inside it, on a phone of 360 px too.
  await size({ width: 360, height: 812 });
  while (await page.locator("#qtZoomValue").innerText() !== "100%") {
    const was = await page.locator("#qtZoomValue").innerText();
    await page.locator("#qtZoomIn").click();
    assert(await page.locator("#qtZoomValue").innerText() !== was, "the zoom does not reach 100%", was);
  }
  const canvas = await page.locator(".qt-canvas").evaluate((frame) => [...frame.children].map((child) => Math.round(child.getBoundingClientRect().right - frame.getBoundingClientRect().right)));
  check("a template's page stays in its frame", canvas.every((over) => over <= 0), canvas);
  await size({ width: PHONE.width, height: 812 });
  await page.locator("#qtPaperWrap .qt-block-item_table").first().click({ position: { x: 20, y: 20 } });
  await page.locator(".qt-tcol").first().waitFor({ state: "visible", timeout: 10000 });
  const lists = await page.locator(".qt-tcol-bottom").first().locator("select").evaluateAll((all) => all.map((list) => list.clientWidth));
  check("a table column's letter and span can be read", lists.length > 0 && lists.every((width) => width >= 70), lists);
  await page.locator(".qt-tcol").first().scrollIntoViewIfNeeded();
  await picture("template-table-375");
  await page.locator("#qtCancelButton").click();
  await page.locator("#settingsPricingTab").click();
  await page.locator("#pricingReferenceManageTab").click();
  await page.locator("#deletePricingReferenceSelect").selectOption({ label: "Synthetic Reference" });
  await page.locator("[data-pricing-reference-table-open]:visible").last().click();
  const remove = page.locator(".pricing-reference-row-remove").first();
  await remove.waitFor({ state: "visible", timeout: 15000 });
  check("Remove stands on one line in the price list", (await words(remove)).lines === 1, "it breaks inside the word");
  await picture("review-remove-375");

  assert(!faults.length, `${faults.length} of ${Object.keys(seen).length} checks failed`, faults);
  run.finish({ checks: seen });
} catch (error) {
  // What failed before the run stopped is told too.
  if (faults.length) console.error(JSON.stringify(faults));
  run.fail(error);
} finally {
  await run.close();
}
