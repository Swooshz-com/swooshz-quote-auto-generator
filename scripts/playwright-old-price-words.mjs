// A saved quote whose lines an earlier Re gave words their price list items do not have, X'd and ticked back in: the message that
// the old price was not put back names the words that do not fit, for one line and for five,
// and follows each line, also the one without a word to name, as it is X'd or changed. With 24 lines refused at once it names
// the first and counts the rest, so its X stays on the screen of a phone and a computer, however long their names are.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { QuoteFlow, cannedDraft } from "./lib/quote-flow-steps.mjs";
import fs from "node:fs/promises";
import path from "node:path";

const run = new SyntheticQuoteRun("old-price-words");
const item = (id, section, description, unit, price, families = []) => ({ section, id, description, unit_hint: unit, sale_unit_price: price, internal_cost: price / 1.2,
  default_quantity: 1, default_quote_amount: price, gst_multiplier: 1, markup_multiplier: 1.2, remarks: [], extra_values: [], aliases: [],
  match_terms: [], object_families: families, visual_references: [] });
const [floors, seats, arches] = ["Synthetic Floors", "Synthetic Seats", "Synthetic Arches"];
const PLATFORM = "sqm 100mm raised platform with aluminum edging";
const DECK = "sqm 200mm raised platform with aluminum edging";
const STOOL = "nos. bar stool, white";
const TABLE = "nos. round table, 80cm, glass top";
const CARPET = "sqm carpet tile, grey";
const ARCH = "nos. entrance arch panel";
const SIDE_ARCH = "nos. side arch panel";
// An item with a name of about 200 letters, which the message gives in full.
const LONG = "sqm raised platform with aluminum edging, " + "built in panels of one metre by one metre on adjustable feet, levelled on site, joined from below and covered on every open side with painted boards";
// Two with names longer than the message has room for, in capitals, the widest letters a price list is written in.
const HUGE = `sqm raised platform with aluminum edging, ${"BUILT IN PANELS OF ONE METRE BY ONE METRE, ".repeat(10)}`.replace(/, $/, "");
const HUGE_ARCH = `${ARCH}, ${"PAINTED ON EVERY OPEN SIDE AND JOINED FROM BELOW, ".repeat(9)}`.replace(/, $/, "");
const catalogueItems = [item("long", floors, LONG, "sqm", 60), item("huge", floors, HUGE, "sqm", 65), item("platform", floors, PLATFORM, "sqm", 40), item("deck", floors, DECK, "sqm", 55), item("carpet", floors, CARPET, "sqm", 15),
  item("stool", seats, STOOL, "nos", 25), item("table", seats, TABLE, "nos", 45), item("arch", arches, ARCH, "nos", 90, ["arch_panel"]),
  item("huge-arch", arches, HUGE_ARCH, "nos", 95, ["arch_panel"]), item("side-arch", arches, SIDE_ARCH, "nos", 80, ["arch_panel"]), item("garden-arch", arches, "nos. garden arch", "nos", 70, ["arch"])];
const line = (id, section, text, quantity, unit) => ({ id, section, text, quantity, unit, keyword: id });
const lines = [line("platform", floors, PLATFORM, 36, "sqm"), line("deck", floors, DECK, 20, "sqm"), line("carpet", floors, CARPET, 12, "sqm"),
  line("stool", seats, STOOL, 4, "nos"), line("table", seats, TABLE, 1, "nos"), line("arch", arches, ARCH, 2, "nos")];
// The words an earlier Re left behind each item's name (an analysis gives no item to a line that clashes with it). The arch clashes by a word of its own name, which stands
// for another item too: no word to name.
const DETAILS = {
  platform: "Full floor coverage beneath carpet and turf finishes with wooden edging",
  // "next to" only joins, and "gray" is the carpet's own grey: neither is at fault.
  deck: "Wooden edging next to aluminum kerb",
  carpet: "Blue border next to gray tile",
  stool: "Black seat with red legs",
  table: "<b>Square</b> top, for the lounge",
  arch: "Arch over main entrance",
};
// The second quote: 14 lines with a word to name, the first of the long item, and 10 without one. The names that are too
// long come second of each, as the page keeps the order of the price list.
const MANY = 24;
const manyLines = Array.from({ length: MANY }, (_, at) => {
  const [text, keyword] = { 0: [LONG, "long"], 1: [HUGE, "huge"], 14: [ARCH, "arch"], 15: [HUGE_ARCH, "huge-arch"] }[at]
    || (at < 14 ? [PLATFORM, "platform"] : [SIDE_ARCH, "side-arch"]);
  return { id: `many-${at + 1}`, section: at < 14 ? floors : arches, text, quantity: at + 1, unit: at < 14 ? "sqm" : "nos", keyword };
});
const manyDetails = Object.fromEntries(manyLines.map(({ id, keyword }) => [id, keyword.endsWith("arch") ? DETAILS.arch : "Wooden edging"]));
const DECISION = "Rows need a decision. ";
const CODE = " Code: NEEDS_INPUT.";
const ONE = "Change the line with Re, exclude it, or confirm again and enter its price in Output.";
const MORE = "Change the lines with Re, exclude them, or confirm again and enter their prices in Output.";
const WITHOUT_WORDS = (name) => `The old price could not be restored for "${name}". Exclude the line, or confirm again and enter its price in Output.`;

const result = {};
try {
  await run.start(cannedDraft(lines), { catalogueItems });
  // A confirmed quote of these lines; its lines get the details an earlier Re left once the server is down.
  const madeQuote = async (made) => {
    const maker = await run.signedInPage();
    await run.buildToBasis(maker);
    while (await maker.evaluate(() => unresolvedConfirmLines().length)) await run.tickOpenLines(maker);
    const making = new QuoteFlow(run, maker);
    await making.confirmPricing();
    const id = await making.quoteId();
    await making.toDashboard();
    await maker.context().close();
    return { id, made };
  };
  const leaveDetails = async ({ id: savedId, made }, details) => {
    const record = await run.record(savedId);
    for (const saved of record.draft_state.quoteBasisSections.flatMap((section) => section.lines)) {
      if (details[saved.id]) saved.text = `[ ${made.find(({ id }) => id === saved.id).text} ] - ${details[saved.id]}`;
    }
    delete record.draft_state.quoteBasis; // The same words by heading; the page rebuilds it from the lines.
    await fs.writeFile(run.recordPath(savedId), JSON.stringify(record, null, 2));
  };
  const first = await madeQuote(lines);
  await run.setScenario(cannedDraft(manyLines));
  const second = await madeQuote(manyLines);
  await leaveDetails(first, DETAILS);
  await leaveDetails(second, manyDetails);
  const quoteId = first.id;
  await run.restartServer();

  const page = await run.signedInPage();
  page.setDefaultTimeout(15000);
  await run.openDashboardQuote(page, quoteId);
  const flow = new QuoteFlow(run, page);
  const popup = page.locator("#stepMessagePopup");
  const said = async () => (await popup.isVisible() ? (await page.locator("#stepMessagePopupMessages").innerText()).replace(/\s+/g, " ").trim() : "");
  const tickedBackIn = async (ids) => {
    await run.openPanel(page, "basis");
    for (const id of ids) await run.tag(page, id, "Exclude");
    await page.waitForFunction((all) => all.every((id) => basisLineIsSavedExcluded({ id })), ids, { timeout: 30000 });
    for (const id of ids) await run.tag(page, id, "Include");
    await flow.idle();
  };
  const refused = async () => {
    const answer = page.waitForResponse((response) => new URL(response.url()).pathname === "/api/quote-sessions/pricing-selections");
    await run.confirm(page, { goOn: false });
    const response = await answer;
    await popup.waitFor({ state: "visible", timeout: 30000 });
    await flow.idle();
    assert(response.status() === 409, "the clashing line was not refused", response.status());
    // What a page opened before an update reads is as it was: the words stand in a part of their own.
    const { selections } = await response.json();
    assert(selections.every((entry) => Object.keys(entry).sort().join() === "reason,source_basis_line_id,status" && entry.reason === "contradiction"),
      "the refusal an older page reads changed", selections);
    return said();
  };
  const priceOf = (id) => page.evaluate((rowId) => effectiveOutputUnitPrice(state.outputRows.find((row) => row.source_basis_line_id === rowId)), id);

  // The app looks for the words for a second. When that is up staff read the sentence without them.
  const timeIsUp = path.join(run.runRoot, "words-time-is-up");
  await fs.writeFile(timeIsUp, "");
  await tickedBackIn(["platform"]);
  result.timeUp = await refused();
  assert(result.timeUp === `${DECISION}${WITHOUT_WORDS(PLATFORM)}${CODE}`, "the message after the second is up is wrong", result.timeUp);
  await fs.rm(timeIsUp);

  // 1. The owner's steps on one line, then Confirm again as the message says.
  await tickedBackIn(["platform"]);
  result.one = await refused();
  assert(result.one === `${DECISION}"wooden" does not fit "${PLATFORM}", so its old price was not put back. ${ONE}${CODE}`, "the message does not name the word", result.one);
  await flow.confirmPricing();
  assert(await priceOf("platform") === null && await priceOf("deck") === 55, "Confirm again did not ask for the price of the refused line alone");

  // 2. Every line at once; each has its own words, and the one without any keeps the other sentence.
  await tickedBackIn(["deck", "carpet", "stool", "table", "arch"]);
  const parts = { deck: `"Wooden" does not fit "${DECK}"`, carpet: `"Blue" does not fit "${CARPET}"`, stool: `"Black" and "red" do not fit "${STOOL}"`, table: `"<b>Square</b>" does not fit "${TABLE}"` };
  result.many = await refused();
  assert(result.many === `${DECISION}${parts.deck}, ${parts.carpet}, ${parts.stool}, and ${parts.table}, so their old prices were not put back. ${MORE} ${WITHOUT_WORDS(ARCH)}${CODE}`,
    "the message does not give each line its own words", result.many);
  assert(await page.locator("#stepMessagePopupMessages b, #stepMessagePopupMessages strong b").count() === 0, "a word of the line reached the page as markup");
  await page.setViewportSize({ width: 375, height: 812 });
  const box = await page.locator("#stepMessagePopupMessages").evaluate((element) => ({ wide: element.scrollWidth - element.clientWidth, right: element.getBoundingClientRect().right }));
  assert(box.wide <= 1 && box.right <= 375, "the message is cut off on a phone", box);
  await page.setViewportSize({ width: 1440, height: 1000 });

  // 3. It follows the lines that are still in.
  // Changed with Re as it says, a line is no longer the one refused. The message lies over Send until staff close it; Enter sends too.
  const changeWithRe = async (id, text) => {
    await fs.writeFile(path.join(run.runRoot, "basis-chat-reply.json"), JSON.stringify({ tag: null, quantity: null, unit: null, text }));
    await page.locator(`#basisReviewSurface li[data-basis-key="${id}"] .basis-line-tool`).click();
    await page.locator("#basisChatPrompt").fill("change the words");
    await page.locator("#basisChatPrompt").press("Enter");
    await page.locator("#basisChatApplyButton:not([disabled])").click({ timeout: 15000 });
    await page.locator("#basisChatOverlay").waitFor({ state: "hidden", timeout: 15000 });
    await flow.idle();
  };
  await run.tag(page, "carpet", "Exclude");
  await run.tag(page, "table", "Exclude");
  await changeWithRe("arch", `[ ${ARCH} ] - White panel`);
  result.two = await said();
  assert(result.two === `${DECISION}${parts.deck}, and ${parts.stool}, so their old prices were not put back. ${MORE}${CODE}`, "the message does not join two lines", result.two);
  await run.tag(page, "deck", "Exclude");
  result.left = await said();
  assert(result.left === `${DECISION}${parts.stool}, so its old price was not put back. ${ONE}${CODE}`, "the message does not follow the lines left", result.left);
  await changeWithRe("stool", `[ ${STOOL} ] - Seat with backrest`);
  assert(await said() === "", "the message still names words the line no longer has", await said());

  // 4. 24 lines at once: the first are named, the rest counted, and the X is there to press on a phone and on a computer.
  await flow.toDashboard();
  await run.openDashboardQuote(page, second.id);
  const manyIds = manyLines.map(({ id }) => id);
  const counted = (text, name) => ({ named: text.split(name).length - 1, left: Number(text.match(/" and (\d+) more/)?.[1] || 0) });
  const parted = (text) => {
    const [clashing, plain] = text.split(" The old price could not be restored for ");
    return { words: counted(clashing, "does not fit"), plain: counted(plain || "", `"${ARCH}"`) };
  };
  const refusedOf = ({ named, left }) => named + left;
  result.heights = {};
  for (const [width, height] of [[375, 667], [360, 640], [1280, 800]]) {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await tickedBackIn(manyIds);
    const text = await refused();
    const parts = parted(text);
    assert(refusedOf(parts.words) === 14 && refusedOf(parts.plain) === 10 && parts.words.named >= 1 && parts.plain.named >= 1
      && parts.words.named + parts.plain.named <= 5, "the lines named and left out are not the lines refused", { parts, text });
    assert(text.includes(`"${LONG}"`), "the long name is cut", text);
    assert(text.includes(` and ${parts.words.left} more, so their old prices were not put back. ${MORE}`) && text.includes(`"${ARCH}" and ${parts.plain.left} more. Exclude the line,`)
      && !text.includes(", and"), "the message does not end each list with what it leaves out", text);
    await page.setViewportSize({ width, height });
    if (width === 360) {
      // The numbers follow as named lines and one that is only counted are X'd, and now the names that are too long come first.
      for (const id of ["many-1", "many-15", "many-24"]) await run.tag(page, id, "Exclude");
      const later = await said();
      const [words, plain] = [HUGE, HUGE_ARCH].map((name) => later.match(new RegExp(`"${name.slice(0, 100)}[^"]*\\.\\.\\."`))?.[0] || "");
      assert(later.includes(`"Wooden" does not fit ${words} and 12 more, so`) && later.includes(`restored for ${plain} and 7 more. Exclude`) && words && plain,
        "the names that are too long are not cut, or the numbers do not follow the lines that are X'd", later);
      result.longest = `"Wooden" does not fit ${words}${plain}`.length;
    }
    const close = page.locator("#stepMessagePopupClose");
    const [place, x] = await Promise.all([popup, close].map((element) => element.boundingBox()));
    result.heights[`${width}x${height}`] = { message: Math.round(place.height), top: Math.round(place.y), named: [parts.words.named, parts.plain.named] };
    assert(place.y >= 0 && x.y >= 0 && x.y + x.height <= height && x.x + x.width <= width, "the X of a long message is off the screen", { place, x });
    await page.screenshot({ path: path.join(run.runRoot, `many-${width}.png`) });
    const { x: left, y: top, width: wide, height: high } = await close.boundingBox();
    await page.mouse.click(left + wide / 2, top + high / 2);
    await popup.waitFor({ state: "hidden", timeout: 5000 });
  }

  // The words are the customer's: none of them in a log.
  const logged = [];
  for (const entry of await fs.readdir(run.dirs.logs, { recursive: true, withFileTypes: true })) {
    if (entry.isFile()) logged.push(await fs.readFile(path.join(entry.parentPath, entry.name), "utf8"));
  }
  assert(!/wooden|does not fit/i.test(logged.join("\n") + run.serverErr), "a log holds the words of a line");
  run.finish(result);
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
