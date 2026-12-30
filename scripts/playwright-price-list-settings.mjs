// Settings > Pricing Reference as an admin uses it (#443): a file still being read never lands under a price list that is
// loading, and never takes that list's name; an edit, Remove and Undo act on the row they are in, also while its section
// is typed letter by letter; a remark stays under Remarks and out of the quote's Excel file. The real page on database
// storage. Synthetic price lists only, no paid AI.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { QuoteFlow, cannedDraft, same } from "./lib/quote-flow-steps.mjs";

const run = new SyntheticQuoteRun("price-list-settings");
const LIST = "synthetic-reference"; // as run.seedDatabase() saves it
const listed = (description, order) => ({ id: "shape-" + description.toLowerCase().replaceAll(" ", "-"), section: "Synthetic Lamps",
  reference_section: "Synthetic Lamps", description, unit_hint: "nos", internal_cost: 10 * order, markup_multiplier: 2, remarks: [], item_order: order });
const rowsFile = (...rows) => ["section,description,unit_hint,internal_cost,markup_multiplier,remarks", ...rows].join("\n");
const SHAPES = rowsFile("Floor,Base plate,sqm,30,2,", "Walls,Side wall,sqm,20,2,", "Walls,Back wall,sqm,25,2,", "Flooring,Blue carpet,sqm,10,2,");
const REBATE = "Our price excluding the supplier rebate"; // the AI's canned answer has it under remarks
const only = process.argv[2] || ""; // one check by its name, for a quick run
const cases = {};
let page;

const picker = () => page.locator("#deletePricingReferenceSelect");
const listName = () => page.locator("#pricingReferenceName").inputValue();
const tab = () => page.locator(".pricing-reference-settings-tab[data-pricing-reference-settings-mode][aria-selected='true']").innerText();
const brief = (rows) => rows.map((row) => [row.section, row.description, Number(row.internal_cost)].join(" | ")).sort();
const stored = (id) => page.evaluate(async (list) => (await (await fetch(`/api/settings/pricing-references/${list}?source=company`)).json()).pricing_reference, id);
const loaded = (id) => page.waitForFunction((list) => state.editingPricingReferenceId === list && state.pendingPricingReference?.items?.length
  && !pricingReferenceOperationBusy(), id, { timeout: 30000 });
const open = async (id) => { await picker().selectOption(`company::${id}`); await loaded(id); };
const choose = (text) => page.locator("#pricingReferenceFile").setInputFiles({ name: "synthetic.csv", mimeType: "text/csv", buffer: Buffer.from(text) });
const importFile = async (text) => {
  await page.locator("#pricingReferenceImportTab").click();
  await choose(text);
  await page.waitForFunction(() => !pricingReferenceOperationBusy() && !state.editingPricingReferenceId && state.pendingPricingReference?.items?.length, null, { timeout: 30000 });
};
const save = async (name) => {
  if (name) await page.locator("#pricingReferenceName").fill(name);
  await page.locator("#pricingReferenceSaveButton").click();
  await page.locator("#pricingReferenceManageStatus").getByText("Saved successfully.").waitFor({ timeout: 30000 });
  return page.evaluate(() => state.editingPricingReferenceId);
};
const tableRow = (number) => page.locator("#pricingReferenceTableBody tr").nth(number);
// The rows in Review Rows as the admin reads them, from the boxes themselves, by description.
let rowNumbers = {};
const shown = async () => {
  const rows = await page.locator("#pricingReferenceTableBody tr[data-preview-row]").evaluateAll((trs) => trs.map((tr) =>
    Object.fromEntries([...tr.querySelectorAll("[data-preview-field]")].map((input) => [input.dataset.previewField, input.value]))));
  rowNumbers = Object.fromEntries(rows.map((row, number) => [row.description, number]));
  return rows;
};
const box = (description, name) => tableRow(rowNumbers[description]).locator(`[data-preview-field="${name}"]`);
const review = async () => {
  await page.locator("[data-pricing-reference-table-open]").filter({ visible: true }).click();
  return shown();
};
const closeReview = () => page.locator("#pricingReferenceTableCloseButton").click();
const undo = async () => { await page.locator("#pricingReferenceUndoButton").click(); return shown(); };
const typeSection = async (description, section) => {
  await box(description, "section").focus();
  await box(description, "section").press("ControlOrMeta+a");
  await box(description, "section").pressSequentially(section);
  await page.keyboard.press("Tab");
};
const openSettings = () => page.locator("#settingsButton").click();
const closeSettings = async () => {
  if (await page.locator("#pricingReferenceTableOverlay").isVisible()) await page.locator("#pricingReferenceTableCloseButton").click();
  if (await page.locator("#pricingReferenceModal").isVisible()) await page.locator("#pricingReferenceCloseButton").click();
};
// Every check runs, each from the run's own saved list in Manage, and a failure names them all.
let clients = 0;
const check = async (name, test) => {
  if (only && only !== name) return;
  try {
    await run.moveTo(page, `198.51.100.${++clients}`); // each is its own client for the per-minute limits
    await openSettings();
    await open(LIST);
    await test();
    cases[name] = "PASS";
  } catch (error) {
    cases[name] = String(error.message).slice(0, 700);
  }
  await page.unrouteAll({ behavior: "ignoreErrors" });
  await closeSettings();
};

const LOAD = /\/api\/settings\/pricing-references\/(?!import-preview)[^/?]+(\?|$)/;
const READ = /\/pricing-references\/import-preview$/;
// Holds the first answer from this address until the returned function is called.
const hold = async (url) => {
  let release, first = true;
  const released = new Promise((resolve) => { release = resolve; });
  // Not { times: 1 }: when the last one-time route is used up the browser lets every held request go.
  await page.route(url, async (route) => { if (first) { first = false; await released; } await route.fallback(); });
  return release;
};

try {
  // Database storage, as live: a list is then saved without asking the AI for matching words.
  const draft = (...lines) => cannedDraft(lines.map(([text, keyword]) => ({ id: text.toLowerCase().replace(" ", "-"), section: "Synthetic Lamps", text, quantity: 4, unit: "nos", keyword })));
  await run.start({ ...draft(["Arm light", "shape-arm-light"]), pricing_import: { currency: "SGD", items: [["Arm light", []], ["Desk lamp", ["Desk lamp from supplier A", REBATE]]].map(([description, remarks], index) => (
    { section: "Synthetic Lamps", description, unit_hint: "nos", internal_cost: 20, markup_multiplier: 2, remarks, aliases: [], category_order: 1, item_order: index + 1,
      source_row_index: index + 1, warning: null, status: null })) } }, { storage: "sqlite", catalogueItems: [listed("Arm light", 30)] });
  await run.seedDatabase();
  page = await run.signedInPage();
  await page.waitForFunction(() => !state.isBooting && !appIsBusy(), null, { timeout: 60000 });
  // A list whose id is not made from its name, as older ones have.
  const older = await run.api(page, "POST", "/api/settings/pricing-references", { id: "synthetic-older", label: "Synthetic Renamed List",
    tax: { label: "GST", rate: 0.09 }, currency: "SGD", items: [listed("Older lamp", 1)] });
  assert(older.status === 200, "the older list was not saved", older);
  await page.evaluate(async () => { await loadProfiles(); });

  await check("importHasNoNameYet", async () => {
    await open("synthetic-older");
    same(await listName(), "Synthetic Renamed List", "Manage does not name its list");
    await importFile(SHAPES);
    same(await listName(), "", "the import took the name of the list that was open");
    await page.locator("#pricingReferenceName").fill("Synthetic Typed");
    await importFile(SHAPES);
    same(await listName(), "Synthetic Typed", "the name typed for the import went with its corrected file");
  });

  await check("listThatDoesNotLoad", async () => {
    await page.route(LOAD, (route) => route.fulfill({ status: 503, contentType: "application/json", body: "{}" }));
    await picker().selectOption("company::synthetic-older");
    await page.locator("#pricingReferenceManageStatus").getByText("Could not load editable pricing reference rows.").waitFor({ timeout: 30000 });
    await importFile(SHAPES);
    same(await listName(), "", "the import took the name of the list that was open before");
  });

  // A slow connection: the admin goes to Import while Manage still loads its list. Whichever of the two answers comes
  // first, the file is a new list, and the saved one keeps its own rows (#443 row 8).
  for (const [name, loadFirst] of [["importWhileManageLoads", true], ["importBeforeManageLoads", false]]) {
    await check(name, async () => {
      const before = brief((await stored(LIST)).items);
      await closeSettings();
      const loadEnds = await hold(LOAD), readEnds = await hold(READ);
      const asked = page.waitForRequest(LOAD);
      await openSettings();
      await asked;
      await page.locator("#pricingReferenceImportTab").click();
      await choose(SHAPES);
      await page.locator("#pricingReferencePreview", { hasText: "Preparing import preview" }).waitFor({ timeout: 30000 });
      for (const [url, ends] of loadFirst ? [[LOAD, loadEnds], [READ, readEnds]] : [[READ, readEnds], [LOAD, loadEnds]]) {
        const answered = page.waitForResponse(url);
        ends();
        await (await answered).finished();
        await page.waitForTimeout(300); // the page takes the answer in
      }
      await page.waitForFunction(() => !pricingReferenceOperationBusy(), null, { timeout: 30000 });
      same([await tab(), await page.locator("#pricingReferenceSaveButton").innerText(), await listName()],
        ["Import", "Save Reference", ""], "the list that finished loading took over the import");
      const id = await save(`Synthetic ${name}`);
      same([id === LIST, brief((await stored(LIST)).items), (await stored(id)).items.length], [false, before, 4], "the import was saved over the list in Manage");
    });
  }

  await check("importTabWhileManageLoads", async () => {
    await closeSettings();
    const loadEnds = await hold(LOAD);
    await openSettings();
    await page.locator("#pricingReferenceImportTab").click();
    loadEnds();
    await loaded(LIST);
    same(await tab(), "Import", "the list that finished loading left the Import tab");
    await page.locator("#pricingReferenceManageTab").click();
    assert(await page.locator("#pricingReferenceManageStatus [data-pricing-reference-table-open]").isVisible(), "Manage does not have its list");
  });

  await check("sectionLetterByLetter", async () => {
    await importFile(SHAPES);
    await review();
    // "Flooring" passes through "Floor", another section of this list.
    await typeSection("Side wall", "Flooring");
    await box("Side wall", "internal_cost").fill("21");
    await box("Back wall", "internal_cost").fill("26");
    const screen = brief(await shown());
    same(screen, ["Floor | Base plate | 30", "Flooring | Blue carpet | 10", "Flooring | Side wall | 21", "Walls | Back wall | 26"], "the edits landed on other rows");
    await closeReview();
    // Drawn again, the moved row stands with its new section, and the sections keep their order.
    same((await review()).map((row) => `${row.section} | ${row.description} | ${row.internal_cost}`),
      ["Floor | Base plate | 30", "Walls | Back wall | 26", "Flooring | Side wall | 21", "Flooring | Blue carpet | 10"], "Review Rows opened again shows other rows");
    await closeReview();
    const id = await save("Synthetic Letters");
    same(brief((await stored(id)).items), screen, "the saved list is not what the admin saw");
    // The same on the saved list in Manage, back through "Floor" to a section of its own.
    await open(id);
    await review();
    await typeSection("Blue carpet", "Floor");
    await typeSection("Blue carpet", "Floors");
    await box("Blue carpet", "internal_cost").fill("11");
    await box("Side wall", "remarks").fill("Long wall");
    const changed = brief(await shown());
    same(changed, ["Floor | Base plate | 30", "Flooring | Side wall | 21", "Floors | Blue carpet | 11", "Walls | Back wall | 26"], "the edits in Manage landed on other rows");
    await closeReview();
    await save();
    const items = (await stored(id)).items;
    same([brief(items), items.filter((item) => item.remarks.length).map((item) => item.description)], [changed, ["Side wall"]], "Save Changes did not save what the admin saw");
  });

  await check("removeAfterSection", async () => {
    await importFile(rowsFile("Structure,Back wall,sqm,30,2,", "Furniture,White chair,nos,8,2,", "Furniture,Round table,nos,40,2,", "Flooring,Blue carpet,sqm,10,2,"));
    await review();
    await typeSection("Round table", "Structure");
    await tableRow(rowNumbers["Round table"]).locator("[data-pricing-reference-remove-row]").click();
    same(brief(await shown()), ["Flooring | Blue carpet | 10", "Furniture | White chair | 8", "Structure | Back wall | 30"], "Remove took another row");
    same(brief(await undo()), ["Flooring | Blue carpet | 10", "Furniture | White chair | 8", "Structure | Back wall | 30", "Structure | Round table | 40"], "Undo did not bring the removed row back");
  });

  await check("undoAfterSection", async () => {
    await importFile(SHAPES);
    const before = await review();
    await typeSection("Back wall", "Floor");
    await box("Back wall", "internal_cost").fill("99");
    same(brief(await undo()), ["Floor | Back wall | 25", "Floor | Base plate | 30", "Flooring | Blue carpet | 10", "Walls | Side wall | 20"], "Undo took back another edit");
    await box("Side wall", "internal_cost").fill("22");
    same(brief(await shown()), ["Floor | Back wall | 25", "Floor | Base plate | 30", "Flooring | Blue carpet | 10", "Walls | Side wall | 22"], "the edit after Undo landed on another row");
    await undo();
    same(await undo(), before, "Undo did not end at the rows of the file");
  });

  await check("addRowAfterSection", async () => {
    await importFile(SHAPES);
    await review();
    await typeSection("Blue carpet", "Floor");
    await page.locator("#pricingReferenceAddRowButton").click();
    const rows = await shown();
    same([rows.map((row) => row.description), rows.at(-1).section], [["Base plate", "Blue carpet", "Side wall", "Back wall", ""], "Walls"], "the new row is not the last one, under the last section");
  });

  // The admin goes on to a box at once, before the page has done anything else: the typing stays in that box.
  await check("boxKeepsTheTyping", async () => {
    await importFile(SHAPES);
    const goOnTo = async (button) => {
      const box = "#pricingReferenceTableBody [data-preview-field='section']";
      await page.evaluate(([button, box]) => {
        [...document.querySelectorAll(button)].find((element) => element.offsetParent).click();
        document.querySelector(box).focus();
        document.querySelector(box).select();
      }, [button, box]);
      await page.waitForTimeout(100); // whatever the page still had to do
      await page.keyboard.type("Lounge");
      return (await shown())[0].section;
    };
    same([await goOnTo("[data-pricing-reference-table-open]"), await goOnTo("#pricingReferenceAddRowButton")], ["Lounge", "Lounge"], "the page took the typing away from the box");
  });

  const saveRemark = async (remark) => {
    await review();
    const remarks = box("Arm light", "remarks");
    const example = await remarks.getAttribute("placeholder");
    await remarks.fill(remark);
    await closeReview();
    await save();
    return example;
  };

  await check("remarkStaysInternal", async () => {
    const remark = "Prices exclude our 20% margin";
    const example = await saveRemark(remark);
    const item = (await stored(LIST)).items.find((row) => row.description.startsWith("Arm light"));
    same([item.description, item.remarks], ["Arm light", [remark]], "Save Changes moved the remark into the customer's wording");
    assert(example.includes("internal"), "the example in the Remarks box does not say it is internal", example);
  });

  await check("excelHoldsNoRemark", async () => {
    // One remark from a sheet the AI reads, in a row of its own that names the item; one typed in Manage.
    await importFile(`Item,Unit,Cost,Supplier details\nArm light,nos,20,\nDesk lamp,nos,20,\n,,,Desk lamp from supplier A. ${REBATE}`);
    const id = await save("Synthetic AI Sheet");
    const typed = "Prices exclude our 20% margin";
    await saveRemark(typed);
    const items = (await stored(id)).items;
    await run.setScenario(draft(...["Arm light", "Desk lamp"].map((name) => [name, items.find((item) => item.description.startsWith(name)).id])));
    await closeSettings();
    await run.buildToBasis(page, { atCustomer: async () => {
      await page.locator("#profileSelect").selectOption({ label: "Synthetic AI Sheet" });
      await page.waitForFunction(() => !appIsBusy());
    } });
    await run.tickOpenLines(page);
    const quote = new QuoteFlow(run, page);
    await quote.confirmPricing();
    const text = JSON.stringify(await quote.readFile("xlsx", await quote.excel()));
    same(["Arm light", "Desk lamp", REBATE, typed].filter((words) => text.toLowerCase().includes(words.toLowerCase())), ["Arm light", "Desk lamp"], "the quote's Excel file holds a remark");
  });

  assert(Object.values(cases).every((outcome) => outcome === "PASS"), "some checks failed", cases);
  run.finish({ cases });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
