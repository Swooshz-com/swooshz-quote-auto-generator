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

  async saveButton() {
    const button = this.page.locator("#pricingReferenceSaveButton");
    return { text: await button.innerText(), enabled: await button.isEnabled() };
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

// One admin's browser, on the Quote Company step of a new quote.
class ProfileEditor {
  constructor(page) {
    this.page = page;
  }

  async openQuoteCompany() {
    await run.buildToBasis(this.page, { loadCompany: false });
    await run.tickOpenLines(this.page);
    await run.tag(this.page, "carpet", "Custom");
    await run.confirm(this.page, { goOn: false });
    await run.finishDetails(this.page, { toOutput: false });
  }

  async readList(address) {
    await this.page.context().setExtraHTTPHeaders({ "X-Forwarded-For": address });
    await this.page.evaluate(() => loadProfiles());
  }

  async load(id, address) {
    await this.readList(address);
    await this.page.locator("#presetSelect").selectOption(`company:${id}`);
    await this.page.locator("#loadPresetButton").click();
    await this.page.locator("#confirmProfileLoadButton").click();
  }

  async type(fields) {
    for (const [field, text] of Object.entries(fields)) await this.page.locator(`#${field}Editor`).fill(text);
  }

  // Saves under this name, answering yes when asked to overwrite, and returns what staff then see.
  async save(label) {
    if (!await this.page.locator("#profileNameModal").isVisible()) await this.page.locator("#savePresetButton").click();
    await this.page.locator("#profileNameInput").fill(label);
    await this.page.locator("#confirmProfileNameButton").click();
    const asked = this.page.locator("#confirmProfileOverwriteButton");
    await asked.click();
    await this.page.waitForFunction(() => !state.profileSaveBusy, null, { timeout: 30000 });
    return { open: await this.page.locator("#profileNameModal").isVisible(), error: withoutReference(await this.page.locator("#profileNameError").textContent()),
      status: withoutReference(await this.page.locator("#presetStatus").innerText()) };
  }

  async cancel() {
    await this.page.locator("#cancelProfileNameButton").click();
  }

  shown() {
    return this.page.evaluate(() => {
      const { company, quote_text: text } = collectQuoteCompanyProfileDetails();
      return { header: company.header_details, terms: text.payment_terms, notes: text.standard_notes, acceptance: text.acceptance_text, logo: company.logo_name };
    });
  }
}

const LOGO = { name: "synthetic-logo.png", mimeType: "image/png",
  buffer: Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==", "base64") };

try {
  // One line to confirm, because Quote Company opens once Quote Basis is confirmed.
  const line = { section: "Synthetic Floors", quantity: 36, unit: "sqm" };
  await run.start({ raw: { analysis_findings: [], blocking_clarification_questions: [], project: { booth_width: 6, booth_depth: 6 },
    quote_basis_sections: [{ id: "synthetic-floors", title: line.section, lines: [{ id: "carpet", tag: "Include", text: "sqm synthetic carpet tile", quantity: 36, unit: "sqm", confidence_pct: 95 }] }],
    line_items: [{ ...line, source_basis_line_id: "carpet", description: "sqm synthetic carpet tile" }] } }, { storage: "sqlite" });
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
    const again = refused.includes(REFUSED) ? await second.save() : "not pressed: the first save was not refused";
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
    // The typed change can still be saved instead.
    const save = await second.saveButton();
    const [kept, shown] = [await stored(id), await second.shown()];
    const again = await second.pressDelete();
    const after = await stored(id);
    check("deleteOnAnOlderVersion", refused.asking
      && refused.error === "Not deleted: a newer version of this pricing reference was saved after you opened it. The newest version is now loaded. Check it, then press Delete again if it should still go. Code: STATE_CONFLICT."
      && same(kept, { tax: 0.08, rows: START }) && same(shown, { tax: 0.08, rows: { ...START, carpet: 11 } }) && !again.asking && after === null
      && save.text === "Save Changes" && save.enabled, { refused, save, kept, shown, again, after });
  });

  // The editor could not open it, so the delete names the version read for its question. Somebody saves meanwhile: staff
  // are told so before a second press deletes that newer version.
  await bothOpen("deleteOfOneTheEditorCouldNotOpen", async (id) => {
    const detail = `**${REFERENCES}/${id}?*`;
    await second.page.route(detail, (route) => route.fulfill({ status: 502, contentType: "text/html", body: "Synthetic proxy" }));
    await second.page.locator("#deletePricingReferenceSelect").selectOption(`company::${id}`);
    await second.page.waitForFunction(() => !state.editingPricingReferenceId && state.pendingPricingReference?.errors?.length, null, { timeout: 30000 });
    await second.page.unroute(detail);
    await second.askDelete();
    const asked = await second.page.evaluate(async () => Boolean((await state.pricingReferenceDeleteVersion)?.revision));
    await saveTax(id, 0.08);
    const refused = await second.pressDelete();
    const kept = await stored(id);
    const again = await second.pressDelete();
    const after = await stored(id);
    check("deleteOfOneTheEditorCouldNotOpen", asked && refused.asking
      && refused.error === "Not deleted: a newer version of this pricing reference was saved after you pressed Delete. Press Delete again if it should still go. Code: STATE_CONFLICT."
      && same(kept, { tax: 0.08, rows: START }) && !again.asking && after === null, { asked, refused, kept, again, after });
  });

  // Three rows both of them changed. The names stay while the second admin works through them, and follow the rows.
  const threeRowsRefused = async () => {
    await first.change("carpet", "internal_cost", 11);
    await first.change("spotlight", "internal_cost", 21);
    await first.change("banner", "internal_cost", 41);
    await first.save();
    await second.change("carpet", "internal_cost", 12);
    await second.change("spotlight", "internal_cost", 22);
    await second.remove("banner");
    return second.save();
  };
  const changedInBoth = (carpet) => `Changed in both versions: "synthetic carpet" (cost: saved 11, yours ${carpet}), "synthetic spotlight" (cost: saved 21, yours 22).`;
  const STILL_IN_LIST = 'Still in the list: "synthetic banner" (you removed it, the newest version changed it).';
  const namesNoRow = (said) => !said.includes("Changed in both versions") && !said.includes("Still in the list");

  await bothOpen("namedRowsStayUntilTheSave", async (id) => {
    const refused = await threeRowsRefused();
    await second.change("carpet", "internal_cost", 13);
    const corrected = await second.says();
    await second.remove("banner");
    const removed = await second.says();
    // Somebody saves another row meanwhile: the second refusal still names what is left from the first.
    await first.change("truss", "internal_cost", 31);
    await first.save();
    const again = await second.save();
    const saved = await second.save();
    const after = await stored(id);
    await second.change("carpet", "internal_cost", 14);
    const next = await second.says();
    check("namedRowsStayUntilTheSave", refused.includes(`${REFUSED} ${changedInBoth(12)} ${STILL_IN_LIST} ${CHECK_AND_SAVE}`)
      && corrected.includes(`1 pricing row amended in Review Rows. ${changedInBoth(13)} ${STILL_IN_LIST}`)
      && removed.includes(`1 pricing row amended in Review Rows. ${changedInBoth(13)}`) && !removed.includes("Still in the list")
      && again.includes(`${REFUSED} ${changedInBoth(13)} ${CHECK_AND_SAVE}`)
      && saved.includes("Saved successfully.") && namesNoRow(saved) && namesNoRow(next)
      && same(after, { tax: 0.09, rows: { carpet: 13, spotlight: 22, truss: 31 } }), { refused, corrected, removed, again, saved, after, next });
  });

  await bothOpen("namedRowsGoWithAnotherReference", async (id) => {
    const other = `${id}-other`;
    const made = await run.api(setup, "POST", REFERENCES, { id: other, label: `Synthetic other ${cases}`, tax: { label: "GST", rate: 0.09 }, currency: "SGD", items });
    const refused = await threeRowsRefused();
    await second.open(other, `198.51.105.${cases}`);
    const opened = await second.says();
    await second.change("carpet", "internal_cost", 15);
    const changed = await second.says();
    check("namedRowsGoWithAnotherReference", made.status === 200 && refused.includes(changedInBoth(12)) && namesNoRow(opened)
      && changed.includes("1 pricing row amended in Review Rows.") && namesNoRow(changed), { made: made.status, refused, opened, changed });
  });

  // Company profiles: the same on Quote Company, field by field.
  if (!only || only.startsWith("profile")) {
    const PROFILES = "/api/settings/profiles";
    await run.seedDatabase();
    const [one, two] = [new ProfileEditor(await run.signedInPage({ address: "198.51.100.4" })), new ProfileEditor(await run.signedInPage({ address: "198.51.100.5" }))];
    await one.openQuoteCompany();
    await two.openQuoteCompany();
    const BEFORE = { header: "Synthetic header", terms: ["Synthetic terms"], notes: ["Synthetic notes"], acceptance: "Synthetic acceptance", logo: "" };
    const REFUSED_PROFILE = "Not saved: a newer version of this company profile was saved after you loaded it. Quote Company now shows the newest version, with your changes put back on top.";
    const CHECK_PROFILE = "Check it on Quote Company, then save again. Code: STATE_CONFLICT.";
    const profileOf = async (id) => (await (await setup.request.get(`${run.server.baseUrl}${PROFILES}`)).json()).company_profiles.find((profile) => profile.id === id);
    const storedProfile = async (id) => {
      const { company, quote_text: text } = (await profileOf(id)).defaults;
      return { header: company.header_details, terms: text.payment_terms, notes: text.standard_notes, acceptance: text.acceptance_text, logo: company.logo_name || "" };
    };
    // A saved profile; both admins read the list, and `loaded` says who loads it.
    const profileCase = async (name, loaded, body) => {
      if (!name.includes(only)) return;
      cases += 1;
      const label = `Synthetic shared profile ${cases}`;
      try {
        await setup.context().setExtraHTTPHeaders({ "X-Forwarded-For": `198.51.101.${cases}` });
        const made = await run.api(setup, "POST", PROFILES, { operation: "create", id: "synthetic", label, defaults: {
          company: { name: "Synthetic company", header_details: BEFORE.header },
          quote_text: { terms_heading: "", payment_terms: BEFORE.terms, notes_heading: "", standard_notes: BEFORE.notes, acceptance_text: BEFORE.acceptance, person_label: "", stamp_label: "", date_label: "" },
          signature: { company_signatory: "", company_title: "", company_date_label: "" }, rich_text: {} } });
        if (made.status !== 200) throw new Error("profile not made: " + JSON.stringify(made).slice(0, 300));
        const { id } = (await (await setup.request.get(`${run.server.baseUrl}${PROFILES}`)).json()).company_profiles.find((profile) => profile.label === label);
        for (const [admin, address] of [[one, `198.51.102.${cases}`], [two, `198.51.103.${cases}`]]) {
          if (loaded.includes(admin)) await admin.load(id, address);
          else await admin.readList(address);
        }
        await body(id, label);
      } catch (error) {
        check(name, false, String(error?.message || error).slice(0, 600));
      } finally {
        for (const { page } of [one, two]) await page.evaluate(() => { state.profileSaveUnconfirmed = null; hideProfileNameModal({ force: true }); });
      }
    };

    await profileCase("profileChangedByBoth", [one, two], async (id, label) => {
      await one.type({ paymentTerms: "First terms", headerDetails: "First header" });
      await one.page.locator("#headerLogoInput").setInputFiles(LOGO);
      await one.page.waitForFunction(() => state.headerLogo?.data_url, null, { timeout: 30000 });
      const first = await one.save(label);
      const newest = await storedProfile(id);
      await two.type({ standardNotes: "Second notes", headerDetails: "Second header", acceptanceText: "" });
      const refused = await two.save(label);
      const [kept, shown] = [await storedProfile(id), await two.shown()];
      await two.cancel();
      const again = await two.save(label);
      const after = await storedProfile(id);
      const expected = { header: "Second header", terms: ["First terms"], notes: ["Second notes"], acceptance: "", logo: LOGO.name };
      const said = `${REFUSED_PROFILE} Changed in both versions, yours is shown: Header details. ${CHECK_PROFILE}`;
      check("profileChangedByBoth", !first.open && same(newest, { ...BEFORE, header: "First header", terms: ["First terms"], logo: LOGO.name })
        && refused.open && refused.error === said && refused.status === said && same(kept, newest) && same(shown, expected)
        && !again.open && again.status === `Saved "${label}".` && same(after, expected), { first, newest, refused, kept, shown, again, after });
    });

    // A letter typed into a blank field and deleted again is no change, and a field both of them cleared is no clash.
    await profileCase("profileBlankFieldTouched", [one, two], async (id, label) => {
      const labels = async (details) => { const { stamp_label: stamp, person_label: person } = (await details).quote_text; return [stamp, person].flat(); };
      await one.type({ stampLabel: "Their stamp", acceptanceText: "" });
      await one.save(label);
      await two.page.locator("#stampLabelEditor").click();
      await two.page.keyboard.type("x");
      await two.page.keyboard.press("Backspace");
      await two.page.locator("#acceptanceTextEditor").click();
      await two.page.keyboard.press("Control+a");
      await two.page.keyboard.press("Backspace");
      // An empty line is left in it: still blank.
      await two.page.keyboard.press("Enter");
      await two.type({ personLabel: "My person" });
      const refused = await two.save(label);
      const shown = [await labels(two.page.evaluate(() => collectQuoteCompanyProfileDetails())), await two.shown()];
      const saved = await two.save(label);
      const after = [await labels((await profileOf(id)).defaults), await storedProfile(id)];
      const expected = [["Their stamp", "My person"], { ...BEFORE, acceptance: "" }];
      check("profileBlankFieldTouched", refused.open && refused.error === `${REFUSED_PROFILE} ${CHECK_PROFILE}` && same(shown, expected)
        && !saved.open && same(after, expected), { refused, shown, saved, after, expected });
    });

    await profileCase("profileNewestNotRead", [one, two], async (id, label) => {
      await one.type({ paymentTerms: "First terms" });
      await one.save(label);
      await two.type({ standardNotes: "Second notes" });
      const list = (route) => (route.request().method() === "GET" ? route.fulfill({ status: 502, contentType: "text/html", body: "Synthetic proxy" }) : route.fallback());
      await two.page.route(`**${PROFILES}`, list);
      const refused = await two.save(label);
      await two.page.unroute(`**${PROFILES}`, list);
      const shown = await two.shown();
      const again = await two.save(label);
      const saved = await two.save(label);
      const after = await storedProfile(id);
      check("profileNewestNotRead", refused.open && refused.error.endsWith("could not be read. Your changes are still here. Press Save to try again. Code: STATE_CONFLICT.")
        && same(shown, { ...BEFORE, notes: ["Second notes"] }) && again.error === `${REFUSED_PROFILE} ${CHECK_PROFILE}` && !saved.open
        && same(after, { ...BEFORE, terms: ["First terms"], notes: ["Second notes"] }), { refused, shown, again, saved, after });
    });

    // One admin saves twice, and loses the first answer: their own save is not somebody else's.
    await profileCase("profileSavedTwiceByOneAdmin", [two], async (id, label) => {
      let lost = 0;
      const lose = async (route) => {
        if (route.request().method() !== "POST" || lost) return route.fallback();
        lost += 1;
        await route.fetch();
        return route.abort("connectionreset");
      };
      await two.page.route(`**${PROFILES}`, lose);
      await two.type({ paymentTerms: "Second terms" });
      const first = await two.save(label);
      await two.type({ standardNotes: "Second notes" });
      const second = await two.save(label);
      await two.page.unroute(`**${PROFILES}`, lose);
      const after = await storedProfile(id);
      check("profileSavedTwiceByOneAdmin", lost === 1 && !first.open && !second.open && same(after, { ...BEFORE, terms: ["Second terms"], notes: ["Second notes"] }), { lost, first, second, after });
    });

    // Saved over by name, never loaded here: the page holds no opened version, so the overwrite question decides, as before.
    await profileCase("profileOverwrittenByName", [one], async (id, label) => {
      await two.type({ paymentTerms: "Second terms", headerDetails: "Second header", standardNotes: "Second notes", acceptanceText: "Second acceptance" });
      const saved = await two.save(label);
      const after = await storedProfile(id);
      check("profileOverwrittenByName", !saved.open && same({ ...after, logo: "" }, { header: "Second header", terms: ["Second terms"], notes: ["Second notes"], acceptance: "Second acceptance", logo: "" }), { saved, after });
    });
  }

  result.failed = failed;
  if (failed.length) throw new Error("shared settings checks failed: " + JSON.stringify(failed, null, 1));
  run.finish(result);
} catch (error) {
  console.log(JSON.stringify(result, null, 2));
  run.fail(error);
} finally {
  await run.close();
}
