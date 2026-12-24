// Two admins with the same shared setting open never undo each other's save (#209). The second save is refused, the
// newest version is loaded, what the second admin typed goes back on top, and what both changed is named; a delete made
// on an older version is refused the same way. Two real pages against one server, each its own signed-in browser.
// Synthetic data only, no AI. Every check runs and is reported, so a failure lists them all.
import { SyntheticQuoteRun } from "./lib/synthetic-quote-run.mjs";

const REFERENCES = "/api/settings/pricing-references";
const run = new SyntheticQuoteRun("shared-settings");
const only = process.argv[2] || "";
const result = { checks: {} };
const failed = [];
const check = (name, ok, detail) => {
  result.checks[name] = Boolean(ok);
  if (!ok) failed.push({ name, detail });
};

const ROWS = ["carpet", "spotlight", "truss", "banner"];
const row = (name) => `synthetic ${name}`;
const items = ROWS.map((name, index) => ({ id: `row-${name}`, section: "Synthetic Works", description: row(name), unit_hint: "nos",
  internal_cost: 10 * (index + 1), markup_multiplier: 1.25, remarks: "", category_order: 1, item_order: index + 1 }));

// What staff read, without the support reference, which is new each time.
const withoutReference = (text) => text.replace(/\s+/g, " ").replace(/ Reference: ERR-[0-9A-F]+\./, "");

// One admin's browser, in Settings > Pricing Reference > Manage.
class ReferenceEditor {
  constructor(page) {
    this.page = page;
  }

  async openSettings() {
    await this.page.locator("#settingsButton").click();
    await this.page.locator("#settingsPricingTab").click();
    await this.page.locator("#pricingReferenceManageTab").click();
  }

  // Each case is its own client for the per-minute request limits.
  async open(id, address) {
    await this.page.context().setExtraHTTPHeaders({ "X-Forwarded-For": address });
    await this.page.evaluate(async () => { await loadProfiles(); renderPricingReferenceDeleteOptions(); });
    await this.page.locator("#deletePricingReferenceSelect").selectOption(`company::${id}`);
    await this.page.waitForFunction((reference) => state.editingPricingReferenceId === reference && state.pendingPricingReference?.items?.length
      && !pricingReferenceOperationBusy(), id, { timeout: 30000 });
  }

  // Row edits in the Review table. `edit` gets the table's rows by description.
  async inTable(edit) {
    await this.page.locator("#pricingReferenceManageStatus [data-pricing-reference-table-open]").click();
    await edit(async (name) => {
      const index = await this.page.evaluate((text) => state.pendingPricingReference.items.findIndex((item) => item.description === text), row(name));
      return this.page.locator("#pricingReferenceTableBody tr").nth(index);
    });
    await this.page.locator("#pricingReferenceTableCloseButton").click();
  }

  change(name, field, value) {
    return this.inTable(async (find) => { await (await find(name)).locator(`[data-preview-field='${field}']`).fill(String(value)); });
  }

  remove(name) {
    return this.inTable(async (find) => { await (await find(name)).locator("[data-pricing-reference-remove-row]").click(); });
  }

  add(name, cost) {
    return this.inTable(async () => {
      await this.page.locator("#pricingReferenceAddRowButton").click();
      const added = this.page.locator("#pricingReferenceTableBody tr").last();
      await added.locator("[data-preview-field='description']").fill(row(name));
      await added.locator("[data-preview-field='internal_cost']").fill(String(cost));
    });
  }

  // Presses Save and returns what the box then says.
  async save() {
    await this.page.locator("#pricingReferenceSaveButton").click();
    await this.page.waitForFunction(() => !state.pricingReferenceSaveBusy, null, { timeout: 30000 });
    return this.says();
  }

  async says() {
    return withoutReference(await this.page.locator("#pricingReferenceManageStatus").innerText());
  }

  async askDelete() {
    await this.page.locator("#deletePricingReferenceButton").click();
    await this.page.locator("#confirmPricingReferenceDeleteButton").waitFor({ state: "visible" });
  }

  async pressDelete() {
    await this.page.locator("#confirmPricingReferenceDeleteButton").click();
    await this.page.waitForFunction(() => !state.pricingReferenceDeleteBusy, null, { timeout: 30000 });
    return { asking: await this.page.locator("#confirmPricingReferenceDeleteButton").isVisible(), error: withoutReference(await this.page.locator("#pricingReferenceDeleteError").textContent()) };
  }

  // The version on screen, in the short form the cases compare: { tax, rows: { carpet: 10, ... } }.
  shown() {
    return this.page.evaluate(() => ({ tax: pricingReferenceModalTax().rate,
      rows: Object.fromEntries(state.pendingPricingReference.items.map((item) => [item.description.replace("synthetic ", ""), Number(item.internal_cost)])) }));
  }
}

try {
  await run.start({ raw: {} }, { storage: "sqlite" });
  const setup = await run.signedInPage({ address: "198.51.100.1" });
  const stored = async (id) => {
    const answer = await setup.request.get(`${run.server.baseUrl}${REFERENCES}/${id}?source=company`);
    if (answer.status() === 404) return null;
    const { pricing_reference: reference } = await answer.json();
    return { tax: reference.tax.rate, rows: Object.fromEntries(reference.items.map((item) => [item.description.replace("synthetic ", ""), item.internal_cost])) };
  };
  const same = (left, right) => JSON.stringify(left) === JSON.stringify(right);
  const first = new ReferenceEditor(await run.signedInPage({ address: "198.51.100.2" }));
  const second = new ReferenceEditor(await run.signedInPage({ address: "198.51.100.3" }));
  await first.openSettings();
  await second.openSettings();
  const REFUSED = "Not saved: a newer version of this pricing reference was saved after you opened it. The newest version is now loaded, with your changes put back on top.";
  const CHECK_AND_SAVE = "Check them, then press Save again. Code: STATE_CONFLICT.";

  let cases = 0;
  // Both admins have the same saved pricing reference open; body gets its id.
  const bothOpen = async (name, body) => {
    if (!name.includes(only)) return;
    cases += 1;
    const id = `synthetic-shared-${cases}`;
    try {
      await setup.context().setExtraHTTPHeaders({ "X-Forwarded-For": `198.51.101.${cases}` });
      const made = await run.api(setup, "POST", REFERENCES, { id, label: `Synthetic shared ${cases}`, tax: { label: "GST", rate: 0.09 }, currency: "SGD", items });
      if (made.status !== 200) throw new Error("reference not made: " + JSON.stringify(made).slice(0, 300));
      await first.open(id, `198.51.102.${cases}`);
      await second.open(id, `198.51.103.${cases}`);
      await body(id);
    } catch (error) {
      check(name, false, String(error?.message || error).slice(0, 600));
    }
  };
  // The first admin's new tax. Manage only shows the rows of a saved pricing reference, so a tax changes through the app's
  // own API here, on the newest version.
  const saveTax = async (id, rate) => {
    const { pricing_reference: reference, save_revision } = await (await first.page.request.get(`${run.server.baseUrl}${REFERENCES}/${id}?source=company`)).json();
    const saved = await run.api(first.page, "POST", REFERENCES, { ...reference, tax: { label: "GST", rate }, update_existing: true, editing_reference_id: id, save_revision });
    if (saved.status !== 200) throw new Error("tax not saved: " + JSON.stringify(saved).slice(0, 300));
  };
  // The first admin saves, the second one's save is refused with the merged version on screen, and saves on the second press.
  const secondSaveMerges = (name, { theirs, mine, expected, named = "" }) => bothOpen(name, async (id) => {
    await theirs(first, id);
    const newest = await stored(id);
    await mine(second);
    const refused = await second.save();
    const [kept, shown] = [await stored(id), await second.shown()];
    const again = await second.save();
    const after = await stored(id);
    check(name, same(kept, newest) && refused.includes([REFUSED, named, CHECK_AND_SAVE].filter(Boolean).join(" "))
      && same(shown, expected) && again.includes("Saved successfully.") && same(after, expected), { refused, newest, kept, shown, again, after, expected });
  });
  const START = { carpet: 10, spotlight: 20, truss: 30, banner: 40 };

  await secondSaveMerges("taxAgainstCost", {
    theirs: (admin, id) => saveTax(id, 0.08), mine: (admin) => admin.change("carpet", "internal_cost", 11),
    expected: { tax: 0.08, rows: { ...START, carpet: 11 } },
  });
  await secondSaveMerges("rowsOnlyOneOfThemChanged", {
    theirs: async (admin) => { await admin.change("carpet", "internal_cost", 11); await admin.save(); }, mine: (admin) => admin.change("spotlight", "internal_cost", 22),
    expected: { tax: 0.09, rows: { ...START, carpet: 11, spotlight: 22 } },
  });
  await secondSaveMerges("rowBothChanged", {
    theirs: async (admin) => { await admin.change("carpet", "internal_cost", 11); await admin.save(); }, mine: (admin) => admin.change("carpet", "internal_cost", 12),
    named: 'Changed in both versions: "synthetic carpet" (cost: saved 11, yours 12).',
    expected: { tax: 0.09, rows: { ...START, carpet: 12 } },
  });
  await secondSaveMerges("rowRemovedAgainstChanged", {
    theirs: async (admin) => { await admin.remove("carpet"); await admin.change("banner", "internal_cost", 44); await admin.save(); },
    mine: async (admin) => { await admin.change("carpet", "internal_cost", 12); await admin.remove("banner"); },
    named: 'Still in the list: "synthetic banner" (you removed it, the newest version changed it), "synthetic carpet" (the newest version removed it, you changed it).',
    expected: { tax: 0.09, rows: { carpet: 12, spotlight: 20, truss: 30, banner: 44 } },
  });
  await secondSaveMerges("rowsRemovedByEither", {
    theirs: async (admin) => { await admin.remove("carpet"); await admin.save(); }, mine: (admin) => admin.remove("banner"),
    expected: { tax: 0.09, rows: { spotlight: 20, truss: 30 } },
  });
  await secondSaveMerges("newRowOnEachSide", {
    theirs: async (admin) => { await admin.add("speaker", 50); await admin.save(); }, mine: (admin) => admin.add("plinth", 60),
    expected: { tax: 0.09, rows: { ...START, speaker: 50, plinth: 60 } },
  });

  await bothOpen("secondRefusalStraightAfter", async (id) => {
    await saveTax(id, 0.08);
    await second.change("carpet", "internal_cost", 11);
    const refused = await second.save();
    await first.open(id, `198.51.104.${cases}`);
    await first.change("spotlight", "internal_cost", 22);
    const between = await first.save();
    const again = await second.save();
    const kept = await stored(id);
    const saved = await second.save();
    const after = await stored(id);
    check("secondRefusalStraightAfter", refused.includes(REFUSED) && between.includes("Saved successfully.") && again.includes(REFUSED)
      && same(kept, { tax: 0.08, rows: { ...START, spotlight: 22 } }) && saved.includes("Saved successfully.")
      && same(after, { tax: 0.08, rows: { ...START, carpet: 11, spotlight: 22 } }), { refused, between, again, kept, saved, after });
  });

  // The newest version cannot be read after the refusal: what was typed stays, and the next press loads it.
  await bothOpen("newestVersionNotRead", async (id) => {
    await saveTax(id, 0.08);
    await second.change("carpet", "internal_cost", 11);
    const detail = `**${REFERENCES}/${id}?*`;
    await second.page.route(detail, (route) => route.fulfill({ status: 502, contentType: "text/html", body: "Synthetic proxy" }));
    const refused = await second.save();
    await second.page.unroute(detail);
    const shown = await second.shown();
    const again = await second.save();
    const saved = await second.save();
    const after = await stored(id);
    check("newestVersionNotRead", refused.includes("could not be loaded. Your changes are still here. Press Save to try again. Code: STATE_CONFLICT.")
      && shown.rows.carpet === 11 && again.includes(REFUSED) && saved.includes("Saved successfully.")
      && same(after, { tax: 0.08, rows: { ...START, carpet: 11 } }), { refused, shown, again, saved, after });
  });

  // One editor saves twice, and loses the first answer: its own save is not another admin's.
  await bothOpen("lostAnswerThenSecondSave", async (id) => {
    let lost = 0;
    await second.page.route(`**${REFERENCES}`, async (route) => {
      if (route.request().method() !== "POST" || lost) return route.fallback();
      lost += 1;
      await route.fetch();
      return route.abort("connectionreset");
    });
    await second.change("carpet", "internal_cost", 11);
    const one = await second.save();
    await second.change("spotlight", "internal_cost", 22);
    const two = await second.save();
    await second.page.unroute(`**${REFERENCES}`);
    const after = await stored(id);
    check("lostAnswerThenSecondSave", lost === 1 && one.includes("Saved successfully.") && two.includes("Saved successfully.")
      && same(after, { tax: 0.09, rows: { ...START, carpet: 11, spotlight: 22 } }), { lost, one, two, after });
  });

  // A delete made on an older version: refused with its reason, nothing typed is lost, and a second press deletes.
  await bothOpen("deleteOnAnOlderVersion", async (id) => {
    await second.change("carpet", "internal_cost", 11);
    await second.askDelete();
    await saveTax(id, 0.08);
    const refused = await second.pressDelete();
    const [kept, shown] = [await stored(id), await second.shown()];
    const again = await second.pressDelete();
    const after = await stored(id);
    check("deleteOnAnOlderVersion", refused.asking
      && refused.error === "Not deleted: a newer version of this pricing reference was saved after you opened it. The newest version is now loaded. Check it, then press Delete again if it should still go. Code: STATE_CONFLICT."
      && same(kept, { tax: 0.08, rows: START }) && same(shown, { tax: 0.08, rows: { ...START, carpet: 11 } }) && !again.asking && after === null, { refused, kept, shown, again, after });
  });

  result.failed = failed;
  if (failed.length) throw new Error("shared settings checks failed: " + JSON.stringify(failed, null, 1));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
