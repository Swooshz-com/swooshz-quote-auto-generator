// Page rules on what a quote says, run on the production functions of app.js taken out unchanged. The first argument names
// the case; tests/test_quote_truth.py runs each on its own.
const assert = require("node:assert");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("webapp/static/app.js", "utf8");
const functions = new Map([...source.matchAll(/^(?:async )?function ([A-Za-z0-9_]+)\([^]*?^}/gm)].map((match) => [match[1], match[0]]));

function page(names, stubs = {}, constants = []) {
  const context = vm.createContext({ console, ...stubs });
  const missing = names.filter((name) => !functions.has(name));
  assert.deepStrictEqual(missing, [], "app.js no longer defines them");
  const declared = constants.map((name) => source.match(new RegExp(`^const ${name} = [^]*?;$`, "m"))[0].replace("const ", "var "));
  vm.runInContext([...declared, ...names.map((name) => functions.get(name))].join("\n"), context);
  return context;
}
// The named functions and every function of app.js they call, but for those a test stands in for.
function withCallees(names, stubs) {
  const found = new Set();
  const queue = [...names];
  while (queue.length) {
    const name = queue.pop();
    if (found.has(name) || Object.hasOwn(stubs, name)) continue;
    found.add(name);
    queue.push(...(functions.get(name) || "").match(/(?<![.\w$])[A-Za-z_$][\w$]*/g)?.filter((word) => functions.has(word)) ?? []);
  }
  return [...found];
}
const ORDER_RULES = ["numberOrNull", "orderNumber", "categoryOrderValue", "pricingReferenceOrder", "compareOrderValues", "basisDisplayTitle", "normalizeCategoryTitle",
  "outputRowsGivenAnotherSection", "placeMovedOutputRow", "sortOutputRows"];
const referenceMemory = () => vm.runInNewContext(`const canonicalPricingAuthorityText = (value) => String(value || "");
  ${["safeId", "basisDisplayTitle", "normalizeCategoryTitle"].map((name) => functions.get(name)).join("\n")}
  (${source.match(/^class PricingReferenceMemory [^]*?^}/m)[0]})`);
const plain = (value) => JSON.parse(JSON.stringify(value));
const nothing = () => {};

// What the page reads a line's size with.
const SIZE_RULES = ["normalizeBasisTag", "normalizeUnit", "numberOrNull", "basisQuantityText", "normalizedQuantityEstimate", "basisQuantityIsEstimate",
  "basisQuantityIsAsked", "basisQuantityUnitText"];

const COMPANY_LABELS = ["DEFAULT_DATE_LABEL", "DEFAULT_TERMS_HEADING", "DEFAULT_NOTES_HEADING", "DEFAULT_ACCEPTANCE_TEXT", "DEFAULT_PERSON_LABEL",
  "DEFAULT_STAMP_LABEL", "DEFAULT_TAX_LABEL", "COMPANY_PROFILE_FIELDS"];
const COMPANY_FIELDS = ["headerDetails", "paymentTerms", "standardNotes", "quoteCompanyName", "companySignatory", "companyTitle", "termsHeading",
  "notesHeading", "acceptanceText", "companyDateLabel", "personLabel", "stampLabel", "dateLabel"];
const EMPTY_COMPANY = { headerDetails: "", paymentTerms: "", standardNotes: "", quoteCompanyName: "", companySignatory: "", companyTitle: "",
  termsHeading: "Terms & Conditions:", notesHeading: "Note:", acceptanceText: "We accept the quotation amount and the terms",
  companyDateLabel: "Date:", personLabel: "Person in charge", stampLabel: "Company name & stamp", dateLabel: "Date:" };

// A Quote Company step filled for the First company, and the page's own functions that put a profile into it.
function firstCompany(preset) {
  const elements = { ...Object.fromEntries([...COMPANY_FIELDS, "clientName", "projectTitle"].map((name) => [name, { value: `First ${name}` }])),
    presetSelect: { value: `company:${preset.id}` } };
  const state = { headerLogo: { name: "first.png", data_url: "data:first" }, quoteBasisSections: [], outputRows: [],
    quoteCommercialPreservedQuoteText: { cheque_payee: "First payee" } };
  const app = page(["hasOwnValue", "shouldApply", "shouldApplyQuoteCommercialField", "linesValue", "applyDefaultQuoteCompanyFields",
    ...(functions.has("emptyQuoteCompanyFields") ? ["emptyQuoteCompanyFields"] : []),
    "applyQuoteDetails", "applySavedCompanyProfileProfile", "loadSelectedPreset", "takeNewestCompanyProfile", "holdOpenedCompanyProfile"], {
    safeProfileId: (value) => value, CompanyProfileVersions: { of: (profile) => profile.revision }, companyProfileVersions: { take: nothing },
    elements, state, setInputValue: (element, value) => { if (element) element.value = value ?? ""; }, selectedPreset: () => preset,
    DEFAULT_QUOTE_COMPANY_RICH_TEXT: {}, quoteCommercialFieldIsTouched: () => false, quoteCommercialReviewRequired: () => false,
    quoteDraftHasAiAnalysis: () => false, quoteDraftHasOutputState: () => false, restoreRichTextDetails: nothing, syncQuoteExchangeRateField: nothing,
    syncQuoteCommercialContextPills: nothing, applyDefaultQuoteDate: nothing, renderHeaderLogoPreview: nothing, renderPresetStatus: nothing,
    invalidateGeneratedExportsForPresentationChange: nothing, quoteCompanyPresentationSignature: nothing, persistLastProfilePresetSelection: nothing,
    clearPendingProfilePack: nothing, invalidateGeneratedExportsIfPresentationChanged: nothing, keepQuoteChange: nothing, syncControlStates: nothing,
    normalizedContentFingerprint: () => "", quoteSessionDraftStateCanSave: () => false,
    collectQuoteCompanyProfileDetails: () => {
      const details = { company: { logo_data_url: state.headerLogo?.data_url || "" }, quote_text: {}, signature: {}, rich_text: {} };
      app.COMPANY_PROFILE_FIELDS.forEach(([id, part, key]) => { details[part][key] = elements[id].value; });
      return details;
    } }, COMPANY_LABELS);
  const shown = () => Object.fromEntries(COMPANY_FIELDS.map((name) => [name, elements[name].value]));
  return { app, elements, state, shown };
}

const cases = {
  // A profile that lacks a part leaves that part of Quote Company empty, or with the app's own label.
  company() {
    const preset = { source: "company", id: "second", name: "Second", details: { company: { name: "Second Pte Ltd" }, quote_text: { terms_heading: "Terms" } } };
    for (const load of [(app) => app.loadSelectedPreset(), (app) => app.applySavedCompanyProfileProfile({ defaults: preset.details })]) {
      const { app, elements, state, shown } = firstCompany(preset);
      load(app);
      assert.deepStrictEqual(shown(), { ...EMPTY_COMPANY, quoteCompanyName: "Second Pte Ltd", termsHeading: "Terms" });
      assert.deepStrictEqual(plain([state.headerLogo, state.quoteCommercialPreservedQuoteText]), [null, {}]);
      assert.deepStrictEqual([elements.clientName.value, elements.projectTitle.value], ["First clientName", "First projectTitle"], "Customer's own fields stay");
    }
  },

  // The newest version of the same profile, taken over after "Not saved: a newer version ...", lacks the notes and the logo.
  newest() {
    const { app, elements, state, shown } = firstCompany({ source: "company", id: "first" });
    app.holdOpenedCompanyProfile({ id: "first", revision: 1 });
    elements.companySignatory.value = "My own signatory";
    const both = app.takeNewestCompanyProfile({ id: "first", revision: 2, defaults: { company: { name: "First renamed" }, signature: { company_title: "Director" } } });
    assert.deepStrictEqual(shown(), { ...EMPTY_COMPANY, quoteCompanyName: "First renamed", companyTitle: "Director", companySignatory: "My own signatory" });
    assert.deepStrictEqual(plain([state.headerLogo, both]), [null, ["Company signatory"]]);
  },

  // A file whose parts are all blank holds no company: saved, it would empty the step.
  import() {
    const app = page(["isPlainObject", "companyProfileHasContent", "normalizeImportedCompanyProfile", "normalizeCompanyProfile"].filter((name) => functions.has(name)),
      { safeProfileLabel: (value, fallback) => value || fallback, safeProfileId: (value) => value }, COMPANY_LABELS);
    const refused = /does not contain importable company profile defaults/;
    for (const details of [{}, { company: { name: "" } }, { company: { name: " " }, quote_text: { payment_terms: ["", " "] } }, { company: { logo_name: "logo.png" } },
      { rich_text: { standardNotes: "<div><br>&nbsp;</div>" } }, { tax: { rate: 0.09 } }]) {
      for (const file of [{ defaults: details }, { profile: { label: "Second", defaults: details } }, details]) {
        assert.throws(() => app.normalizeImportedCompanyProfile(file), refused, JSON.stringify(file));
      }
    }
    for (const details of [{ company: { name: "Second Pte Ltd" } }, { company: { logo_data_url: "data:image/png;base64,AAAA" } }, { quote_text: { standard_notes: ["", "Note"] } },
      { quote_text: { payment_terms: "50%" } }, { signature: { company_title: "Director" } }, { rich_text: { paymentTerms: "<div>50%</div>" } }]) {
      for (const file of [{ defaults: details }, { profile: { label: "Second", details } }, details]) {
        assert.deepStrictEqual(plain(app.normalizeImportedCompanyProfile(file).defaults), details);
      }
    }
  },

  // After a Re-Analyse every line is back at Confirm: one that kept a typed price or Included says so too.
  pill() {
    const app = page(["normalizeBasisTag", "isCustomPricingBasisLine", "isPendingAiProposalLine", "basisTagLabel", "basisLinePillLabel"], {
      STANDARD_SERVICE_ROWS: [{ id: "management" }], typedPriceInOtherCurrency: () => null, basisPricingRow: () => null });
    const row = (variant) => ({ pricing_authority: { variant } });
    for (const variant of ["manual", "included", "catalog", "none"]) {
      for (const id of ["counter", "management"]) assert.strictEqual(app.basisLinePillLabel({ id, tag: "Confirm" }, row(variant)), "Confirm", `${id} ${variant}`);
    }
    assert.strictEqual(app.basisLinePillLabel({ tag: "Include" }, row("manual")), "Manual price");
    assert.strictEqual(app.basisLinePillLabel({ tag: "Include" }, row("included")), "Included");
    assert.strictEqual(app.basisLinePillLabel({ tag: "Custom", custom_pricing: true }, row("none")), "AI Confirm");
    assert.strictEqual(app.basisLinePillLabel({ tag: "Exclude" }, row("manual")), "Exclude");
  },

  // Output stands in the order the files print: by section, then by the pricing reference, then as Quote Basis has them.
  order() {
    const app = page([...ORDER_RULES, "basisOrderValue"], {
      state: { outputSortMode: "pricing_reference", outputRows: [] }, currentPricingReference: () => ({ authority_items: ["S0", "S1"].map((section) => ({ section })) }),
      PricingReferenceMemory: referenceMemory(),
      canonicalPricingAuthorityText: (value) => String(value || "") });
    const row = (name, section, line, item) => ({ description: name, section: "S" + section, basis_order: app.basisOrderValue(section, line),
      category_order: item ? section + 1 : "", item_order: item || "" });
    const shown = (rows) => plain(app.sortOutputRows(rows)).map((entry) => entry.description);
    // The item picked on Quote Basis is the list's 1st, its line stood last.
    assert.deepStrictEqual(shown([row("third", 0, 0, 3), row("fourth", 0, 1, 4), row("picked", 0, 2, 1)]), ["picked", "third", "fourth"]);
    // Lines on no listed item follow the listed ones of their own section, in their own order, and never leave the section.
    assert.deepStrictEqual(shown([row("b own", 1, 0), row("a own 2", 0, 3), row("a own 1", 0, 0), row("a listed", 0, 2, 2), row("b listed", 1, 1, 1)]),
      ["a listed", "a own 1", "a own 2", "b listed", "b own"]);
  },

  // For test_quote_truth.py: the order Output shows the rows of each quote on stdin in, by their words. confirmed: the rows
  // as the last Confirm gave them.
  sections() {
    const quotes = JSON.parse(fs.readFileSync(0, "utf8")), state = {};
    let reference;
    const app = page(ORDER_RULES, {
      state, currentPricingReference: () => reference, PricingReferenceMemory: referenceMemory(), canonicalPricingAuthorityText: (value) => String(value || "") });
    process.stdout.write(JSON.stringify(quotes.map((quote) => {
      reference = quote.reference;
      // An older Output, whose Quote Basis changed since, keeps the rows of its Confirm beside it.
      Object.assign(state, { originalOutputRows: quote.older ? [] : quote.confirmed || [], heldOutput: quote.older ? { confirmedRows: quote.confirmed } : null });
      return app.sortOutputRows(quote.rows).map((row) => row.description);
    })));
  },

  // The panel of an Output a Quote Basis change emptied says why it is empty and what to press, as its buttons do.
  emptied() {
    const text = { strong: "No output rows yet", p: "Confirm the quotation basis to review pricing rows before Excel download." };
    const parts = { strong: { textContent: text.strong }, p: { textContent: text.p } };
    const pill = {};
    const state = { basisConfirmed: false, outputRows: [], heldOutput: null };
    const app = page(["updateOutputHeader", "outputHeaderStatus", "outputWaitsForConfirm"], {
      state, elements: { outputStatusPill: pill, pricingEmptyState: { querySelector: (selector) => parts[selector] } }, syncQuoteCommercialContextPills: nothing },
    ["OLDER_OUTPUT_REASON", "NO_OUTPUT_ROWS_TEXT"]);
    const shown = () => [pill.textContent, parts.strong.textContent, parts.p.textContent];
    app.updateOutputHeader();
    assert.deepStrictEqual(shown(), ["Draft", text.strong, text.p]);
    state.heldOutput = { rows: [], confirmedRows: [], lines: [] };
    app.updateOutputHeader();
    assert.deepStrictEqual(shown(), ["Confirm Quote Basis", "Confirm Quote Basis", "Quote Basis changed since this Output was made. On the Quote Basis step, press Confirm Quotation Basis."]);
    state.heldOutput = null;
    app.updateOutputHeader();
    assert.deepStrictEqual(shown(), ["Draft", text.strong, text.p]);
  },

  // The note about lines that read alike goes by their words in every script, as the server's does.
  duplicates() {
    const state = { quoteBasisSections: [] };
    const app = page(["normalizeBasisTag", "numberOrNull", "duplicateLineGroups"], { state, normalizeUnit: (unit) => unit });
    const groups = (...texts) => {
      state.quoteBasisSections = [{ lines: texts.map((text, index) => ({ id: String(index), text, quantity: 5, unit: "nos" })) }];
      return plain(app.duplicateLineGroups(texts.map((_text, index) => String(index)))).map((lines) => lines.map((line) => line.id));
    };
    assert.deepStrictEqual(groups("White counter", "counter, WHITE"), [["0", "1"]]);
    assert.deepStrictEqual(groups("White counter", "Black counter"), []);
    assert.deepStrictEqual(groups("\u767d\u8272 counter", "Counter \u2013 \u767d\u8272"), [["0", "1"]]);
    assert.deepStrictEqual(groups("\u767d\u8272 counter", "\u9ed1\u8272 counter"), []);
    assert.deepStrictEqual(groups("\u0e01\u0e34", "\u0e01\u0e35"), []);
  },

  // A line the AI gave two sizes for holds Confirm, whatever its tick, until staff type its size or leave it out.
  asked() {
    const line = { id: "stool", tag: "Include", text: "Bar stool", quantity: "5", unit: "nos", quantity_estimate: { quantity: 5, unit: "nos", asked: true } };
    const other = { id: "wall", tag: "Include", text: "Wall", quantity: "2", unit: "nos" };
    const state = { quoteBasis: {}, analysisFindings: [{ id: "asked-quantity-stool", asked_line_id: "stool", text: "Two sizes" }, { id: "other", text: "Other" }] };
    const lines = (...entries) => { state.quoteBasisSections = [{ id: "s", lines: entries }]; };
    let output = false;
    const app = page([...SIZE_RULES, "basisConfirmBlockReason", "askedQuantityReason", "unresolvedConfirmLines", "undecidedLines", "firstUnresolvedBasisLineRef",
      "currentAnalysisFindings", "isPendingAiProposalLine", "isCustomPricingBasisLine"], {
      state, basisSections: (sections) => sections, normalizeQuoteBasisSections: (sections) => sections, basisLineIsInformationalDimension: () => false,
      basisGroupsAsShown: (sections) => [{ sections: sections.map((section) => ({ ...section, reviewLineEntries: section.lines.map((entry, index) => ({ line: entry, index })) })) }],
      quoteBasisIsEmpty: () => false, quoteCommercialReviewRequired: () => false, quoteOutputProgressForNavigation: () => output,
      DesignMeasurements: { ID: "design-model" }, hasOpenClarificationQuestion: () => false, basisLineNeedsQuantity: () => false, basisLineQuantityFillable: () => true, duplicateLineGroups: () => [] },
    ["UNRESOLVED_BASIS_LINES_MESSAGE"]);
    const findings = () => plain(app.currentAnalysisFindings()).map((finding) => finding.id);
    lines(other, line);
    for (output of [false, true]) {
      assert.strictEqual(app.basisConfirmBlockReason(), 'The analysis gave no one clear size for "Bar stool". Click its quantity and type the right one with its unit.');
    }
    assert.deepStrictEqual([findings(), app.firstUnresolvedBasisLineRef()?.lineIndex], [["asked-quantity-stool", "other"], 1]);
    // An undecided line is said first, and is the one Confirm goes to.
    lines(line, { ...other, tag: "Confirm" });
    assert.strictEqual(app.basisConfirmBlockReason(), app.UNRESOLVED_BASIS_LINES_MESSAGE);
    assert.strictEqual(app.firstUnresolvedBasisLineRef().lineIndex, 1);
    const { quantity_estimate, ...typed } = line;
    for (const [settled, answer] of [["left out", { ...line, tag: "Exclude" }], ["typed", typed]]) {
      lines(answer);
      assert.deepStrictEqual([app.basisConfirmBlockReason(), findings()], ["", ["other"]], settled);
    }
    lines({ ...line, quantity_estimate: { quantity: 5, unit: "nos" } });
    assert.strictEqual(app.basisConfirmBlockReason(), "", "a predicted size asks nothing, as before");
  },

  // A quote opens at Quote Basis while a line waits for staff, whatever Output or files it has (INT-SQAG-202612170006).
  opens() {
    const empty = { quoteBasis: {}, quoteBasisSections: [], lineItems: [], analysisFindings: [], basisConfirmed: false };
    const stubs = { state: {},
      sidePanelBlockReason: () => "", normalizeQuoteBasisTitle: (title) => title };
    const app = page(withCallees(["restoredQuoteSessionSidePanel"], stubs), stubs, ["SIDE_PANEL_SEQUENCE", "BASIS_FIELDS", "BASIS_PRICING_GROUPS"]);
    const wall = { id: "wall", tag: "Include", text: "Synthetic wall", quantity: 2, unit: "nos" };
    const saved = (line, extra = {}) => ({ activeSidePanel: "output", workflowStage: "completed", basisConfirmed: true,
      outputRows: [{ description: "Synthetic wall" }], downloadFile: { name: "quotation.xlsx" }, pdfFile: { name: "quotation.pdf" },
      quoteBasisSections: [{ id: "s", title: "Synthetic", lines: [wall, ...(line ? [line] : [])] }], ...extra });
    const text = (basis) => saved(null, { quoteBasisSections: [], quoteBasis: basis });
    const lamp = { ...wall, id: "lamp", text: "Synthetic lamp" };
    const asked = { quantity: 2, unit: "nos", asked: true };
    for (const [name, quote, step] of [
      ["every line decided", saved(lamp), "output"],
      ["a line waits for staff", saved({ ...lamp, tag: "Confirm" }), "basis"],
      ["a typed price nobody accepted", saved({ ...lamp, tag: "Custom", custom_pricing: true }), "basis"],
      ["a typed price, accepted", saved({ ...lamp, tag: "Custom", custom_pricing: true, custom_confirmed: true }), "output"],
      ["a line left out", saved({ ...lamp, tag: "Exclude" }), "output"],
      ["only a size is asked for", saved({ ...lamp, quantity_estimate: asked }), "output"],
      ["the booth's own size", saved({ id: "size", tag: "Confirm", text: "Booth footprint 6m x 3m" }), "output"],
      ["saved as text, one line waits", text({ surfaces: "Include: wall\nConfirm: door" }), "basis"],
      ["saved as text, every line decided", text({ surfaces: "Include: wall\nExclude: door" }), "output"],
      // A line's own words can start with a tag: only the first one is its decision, as Confirm reads it.
      ["saved as text, ticked, and its words start with a tag", text({ surfaces: "Include: Extra: socket" }), "output"],
      ["saved as text, left out, and its words start with a tag", text({ surfaces: "Exclude: Custom: lamp" }), "output"],
      ["saved as text, waits, and its words start with a tag", text({ surfaces: "Custom: Include: lamp" }), "basis"],
      ["no Quote Basis at all", text({}), "output"],
      ["changed since its Confirm", saved(lamp, { basisConfirmed: false }), "basis"],
    ]) {
      const before = JSON.stringify(quote);
      Object.assign(stubs.state, empty, quote);
      assert.strictEqual(app.restoredQuoteSessionSidePanel(quote, { restoreFurthestPanel: true }), step, name);
      assert.strictEqual(app.restoredQuoteSessionSidePanel(quote, { restoreFurthestPanel: true, viewOnly: true }), step, name + ", view only");
      // After a refresh that finds a newer save: the step staff were on, no further than where the quote opens.
      assert.strictEqual(app.restoredQuoteSessionSidePanel(quote, { openPanel: "output" }), step, name + ", refreshed on Output");
      assert.strictEqual(app.restoredQuoteSessionSidePanel(quote, { openPanel: "customer" }), "customer", name + ", refreshed on Customer");
      assert.strictEqual(JSON.stringify(quote), before, name + ": opening changed the saved quote");
    }
  },

  // The answer to an asked line is a number with its unit, and any unit the AI can have named.
  answer() {
    const state = { analysisFindings: [{ asked_line_id: "pack", text: 'The AI gave more than one size for "Tape": 1 lot and 3 pack 6. Click its quantity and type the right one with its unit.' }] };
    const app = page([...SIZE_RULES, "parseAskedQuantity", "askedQuantityText", ...["askedSizeIsShown", "askedUnitIsOneSize"].filter((name) => functions.has(name))],
      { state, basisLineIsInformationalDimension: () => false });
    const read = (text, unit = "lot", id = "line") => plain(app.parseAskedQuantity(text, { id, quantity: "1", unit }));
    for (const [text, quantity, unit] of [["3 days", 3, "days"], ["1 lot", 1, "lot"], ["5cartons", 5, "cartons"], ["13.44 m2", 13.44, "sqm"], ["13.44 m\u00b2", 13.44, "sqm"],
      ["2 m3", 2, "m3"], ["4 pcs", 4, "nos"], ["6 man-days", 6, "man-days"], ["5 \u5f20", 5, "\u5f20"], ["2 box(es)", 2, "box(es)"],
      ["3 A1 sheets", 3, "A1 sheets"], ["3 ft2", 3, "ft2"], ["3ft2", 3, "ft2"], ["3 20ft containers", 3, "20ft containers"], ["3 sets of 4", 3, "sets of 4"], ["3m2", 3, "sqm"], ["3 ft\u00b2", 3, "ft\u00b2"],
      ["2 2.4m panels", 2, "2.4m panels"], ["6 2x3m panels", 6, "2x3m panels"], ["3 boxes", 3, "boxes"], ["3 max loads", 3, "max loads"],
      ["3 half-days", 3, "half-days"], ["2 dozen chairs", 2, "dozen chairs"], ["3 one-way trips", 3, "one-way trips"], ["2 table and chair sets", 2, "table and chair sets"],
      ["1 lot supply and install", 1, "lot supply and install"], ["5 kg", 5, "kg"], ["5kg", 5, "kg"], ["2 tents", 2, "tents"], ["2 phone booths", 2, "phone booths"], ["2 grade-one panels", 2, "grade-one panels"],
      ["1,200 cartons", 1200, "cartons"], ["1,200,000.5 sqm", 1200000.5, "sqm"], ["3 4x4 trucks", 3, "4x4 trucks"], ["3 days - rush", 3, "days - rush"],
      // One size whose own words hold a number, said without a hyphen, as a pack's count or as the one side it is for (PR 766 L10).
      ["2 half days", 2, "half days"], ["3 one way trips", 3, "one way trips"], ["4 sets of four", 4, "sets of four"], ["2 three phase sockets", 2, "three phase sockets"],
      ["6 m (one side)", 6, "m (one side)"], ["2 HALF DAYS", 2, "HALF DAYS"], ["3 One Way Trips", 3, "One Way Trips"], ["2 half height panels", 2, "half height panels"],
      ["4 boxes of twenty-four", 4, "boxes of twenty-four"], ["2 twenty-four way boards", 2, "twenty-four way boards"], ["2 two tier shelves", 2, "two tier shelves"],
      ["4 six seater tables", 4, "six seater tables"], ["2 two sided panels", 2, "two sided panels"], ["1 two storey booth", 1, "two storey booth"], ["2 half size sheets", 2, "half size sheets"], ["2 trips (one way)", 2, "trips (one way)"],
      ["2 third-party crew", 2, "third-party crew"], ["3 half days of setup", 3, "half days of setup"], ["3 to-scale models", 3, "to-scale models"], ["4 sets of 4", 4, "sets of 4"],
      // A joined number word is part of the unit as its first word, or before a word that makes one thing with it.
      ["2 half-height panels", 2, "half-height panels"], ["2 three-day passes", 2, "three-day passes"], ["2 three-and-a-half-metre rolls", 2, "three-and-a-half-metre rolls"], ["2 3day passes", 2, "3day passes"], ["2 twenty-four-hour passes", 2, "twenty-four-hour passes"], ["2 hundred-litre tanks", 2, "hundred-litre tanks"],
      ["2 white three-seater sofas", 2, "white three-seater sofas"], ["2 steel twenty-four-way boards", 2, "steel twenty-four-way boards"], ["2 BOXES of six", 2, "BOXES of six"],
      // The same size with a hyphen: in a closing bracket, behind another word, or with one more word joined on.
      ["2 trips (one-way)", 2, "trips (one-way)"], ["6 m (one-side)", 6, "m (one-side)"], ["2 nos (two-sided)", 2, "nos (two-sided)"], ["2 nos half-height walls", 2, "nos half-height walls"], ["3 m half-height wall", 3, "m half-height wall"],
      ["2 white half-size sheets", 2, "white half-size sheets"], ["2 nos (half-height)", 2, "nos (half-height)"], ["2 half-height-walls", 2, "half-height-walls"], ["2 white three-seater-sofas", 2, "white three-seater-sofas"],
      // Nor is a length that is the size of each, or a count behind a hyphen with no metres after it, a second size.
      ["2 two-metre poles", 2, "two-metre poles"], ["2 twenty-two-metre", 2, "twenty-two-metre"], ["2 nos two-tier", 2, "nos two-tier"], ["1 one-off", 1, "one-off"], ["0.5 m", 0.5, "m"]]) {
      assert.deepStrictEqual(read(text), { quantity, unit }, text);
    }
    for (const refused of ["3", "", "days", "6m x 6m", "6 m x 6 m", "6 m x 6m", "6mx6m", "6mx 6m", "6 x 6 m", "6 m by 6 m", "1.2.3", "1.2.3 m", "1,20 sqm", "1,2000 sqm",
      "1 200 sqm", "0 nos", "-2 nos", "3 days 2", "3 2 days", "3 -"]) assert.strictEqual(read(refused), null, refused);
    // Two sizes, a sum or a fraction: the quote would print it all and charge the first number only (PR 766 L1, the recheck).
    const wrong = ["6 1/2 sqm", "6x3", "3x3", "6X3", "6mx3", "6 m by 3", "1 lot and 3 days", "3 pcs @ 2 days", "1e3", "6 m by 3 sqm", "2 lots 3 days", "6m*3",
      "3 nos + 2", "6,5 sqm", "3 / 2 nos", "10x", "2 x 3 nos", "6 x3", "6 x3 nos", "6x3 nos", "6mx3 nos", "6 mx3 nos", "6\u00d73", "6 \u00d73 nos", "6\u00bd sqm", "6 \u00bd sqm",
      "6 1\u20442 sqm", "6-7 nos", "6 - 7 nos", "6 to 7 nos", "6 nos (2 days)", "6m by 3m", "6 m2 x 3", "6m2 3 nos", "2 3days", "2 3x nos", "1e3 nos", "6 1e3 nos",
      "6 nos/2", "3 nos, 2 days", "1 lot + 3days", "2 box 20ft", "6 sets of 4 days", "6 sets of 4 of 2", "6 m length 3", "6 .5 sqm", "6. sqm", "6m-3", "\uff16 nos", "6 nos \uff13", "6 %",
      "6 nos @ 5", "6 and 3", "6 + 3", "6 to 8 m", "6 or 8 nos", "6*3", "6 * 3 nos", "6 nos \u00d7 3", "1,5 sqm", "6,5", "\uff16x\uff13", "6 nos 3", "6 nos3", "6 sqm3", "1 lot & 3 days", "3 pcs @ day rate", "3 nos + spares", "6 m * wide", "50% nos",
      // The same with the fraction, the second size or the thousands in words.
      "3 and a half days", "6 and a half sqm", "1 lot and three days", "6 by three m", "3 days and a half", "6 to eight nos", "1 lot or three days", "6 point five sqm",
      "3 days and half", "2 and three quarter days", "2 crew for three days", "2 men three days", "5k flyers", "1.2k cartons", "1.5k sqm", "2 thousand nos",
      // Other fractions and multipliers in words, and a fraction joined to its unit (PR 766 L9); capitals and joined number words (L11).
      "2 and three-quarters days", "3 and two-thirds days", "3 and a third days", "3 and a half-days", "1.5 million nos", "3 days and a half-day", "3 one-third days", "2 three-eighths sqm",
      "1.5million nos", "1.5 mil nos", "3 days twice", "3 or half-days", "2 AND THREE-QUARTERS DAYS", "3 And Two-Thirds Days", "3 AND A THIRD DAYS", "3 And A Half-Days", "1.5 MILLION NOS",
      "5K flyers", "3 Days And A Half", "2 and three-quarter days", "2 lots three-quarter days",
      // A number word straight after the number that counts, measures or multiplies is a second number, however the measure is written.
      "6 half sqm", "2 hundred chairs", "3 five sqm", "3 five square metres", "6 half square metres", "6 half running m", "2 three chairs", "2 three nos", "3 half", "3 one way", "2 half a day",
      "3 five sq.m", "2 half boxes", "2 half boxes with lids", "2 three chairs for guests", "2 half dozen chairs", "3 two more days", "2 one third panels", "2 three man days", "3 two lot items", "2 one or more trips", "3one way trips",
      "3 one way trips two days", "2 half days 20ft containers", "2 half days A1 sheets", "3 and-a-half days", "3 days and-a-half", "1 lot three-and-a-half days", "2 half days and a half", "4 sets of four of two", "4 of four", "2 lots of thousand", "2 sets of half",
      // So is one before any word that is not known to make one thing with it: a measure cut short, people, a colour, a small word (PR 774 M1).
      "6 half mtr length", "2 half mth rental", "2 half doz stools", "2 three men on site", "2 three white chairs", "3 half wk hire", "1 half yr lease", "6 half lm length",
      "3 two pax on site", "5 six with spare", "2 three unheard-of things", "3 five part time crew", "3 half way trips", "6 half height", "2 three size sheets", "3 one way (return)", "6 HALF SQUARE METRES",
      "3 days & a half-day",
      // A note in brackets that says more than which one side it is.
      "6 m (two sides)", "3 crew (one day)", "12 nos (one lot)", "6 m (one side) three", "6 m (one)", "12 nos (one free)",
      // A count after "of" that is not a pack's (row 65).
      "6 m of three", "2 days of four", "3 out of four", "6 m of 3", "2 days of 4", "3 out of 4", "1 lot of 2", "3 rows of 4", "2 offsets of four",
      // A second size joined on by a comma, a small word, a hyphen or nothing (row 66).
      "3 days, a half-day", "3 days with a half-day", "1 lot with three-days", "2 crew two-days", "2 hundredths sqm", "2 3days hire", "6 half-mtr length", "3 days,half-day", "1 lot, twenty-four-hours",
      "1 lot-three days", "1 lot-three-days", "2 three-days", "2 twenty-four-hours hire", "1 three-and-a-half-days hire", "2 three-and-a-half crew", "2 two-and-three crew", "2 half-round columns", "3 half-way trips", "2 half-a-day",
      // "plus", "or", "to" and "by" before a joined number word (row 67): those before a metre are refused for that word alone.
      "1 lot or three-days", "3 days plus a half-day", "3 days plus-a-half", "1 lot or-a-half", "3 days to-a-half", "6 m by-three-metre", "1 lot or-three-metre", "3 days plus-three-metre", "6 m to-eight-metre",
      // A half or another fraction joined on behind a word by a hyphen, or behind "a-", and the rule of "1 lot-three days" in capitals.
      "3 days-half-day", "3 days-a-half", "1 lot-half-day", "1 lot-half day", "3 days a-half", "3 days-quarter", "3 days a-quarter", "3 days-two-thirds", "1 LOT-HALF DAY", "1 LOT-THREE DAYS",
      // A bracket holds a second size like any other word.
      "6 m (two-metre)", "1 lot (half-day)", "1 lot (three-days)",
      // A time in words behind any hyphen, whatever stands before it, and a plain count of metres at the end behind one (row 91).
      "1 lot -three days", "1 lot--three days", "2 nos (two-sided)-three-days", "6 m-three m", "2 nos two-tier-two metres", "6 m -three sqm", "6 m-twenty-two-metre"];
    assert.deepStrictEqual(wrong.filter((text) => read(text) !== null), []);
    assert.deepStrictEqual([40, 41].map((length) => read(`3 ${"a".repeat(length)}`)?.quantity), [3, undefined], "a unit has up to 40 characters");
    // Each multiplier and fraction in words is refused.
    const words = ["hundred", "thousands", "million", "billion", "mil", "k", "twice", "thrice", "half", "halves", "quarters", "thirds", "fourths", "fifth", "sixth", "seventh", "eighths", "ninth", "tenths",
      "hundredths", "thousandth", "millionths"];
    assert.deepStrictEqual(words.map((word) => `3 ${word} boxes`).filter((text) => read(text) !== null), []);
    // So is a time straight after the number, written as one word with a number of its own.
    const times = ["days", "hours", "hrs", "weeks", "wks", "months", "mths", "nights", "years", "yrs"];
    assert.deepStrictEqual(times.map((time) => `2 3${time} hire`).filter((text) => read(text) !== null), []);
    // A pack says at its end how many it holds.
    const packs = ["set", "packs", "packet", "boxes", "box", "cartons", "case", "bundles", "pair", "bags", "roll"];
    assert.deepStrictEqual(packs.flatMap((pack) => [`2 ${pack} of 6`, `2 ${pack} of six`]).filter((text) => read(text)?.quantity !== 2), []);
    // A size in such words goes in where the line shows it.
    assert.deepStrictEqual(plain(app.parseAskedQuantity("3 half sqm", { id: "line", quantity: "3", unit: "half sqm" })), { quantity: 3, unit: "half sqm" });
    // Nor by the finding: each size it names is one answer, both together are none, and the item's own words are no size.
    state.analysisFindings.push({ asked_line_id: "both", text: 'The AI gave more than one size for "Frame: 2x3 and 6x3 and glass": 1 lot and 3 days and 2 pack 6. Click its quantity and type the right one with its unit.' });
    assert.deepStrictEqual(["1 lot and 3 days", "3 days and 2 pack 6", "1 lot and 3 days and 2 pack 6", "2x3", "6x3"].filter((text) => read(text, "lot", "both") !== null), []);
    assert.deepStrictEqual(["1 lot", "3 days", "2 pack 6"].map((text) => read(text, "lot", "both")?.unit), ["lot", "days", "pack 6"]);
    // A size the finding or the line shows is taken as it stands there, also one that would be refused on another line.
    assert.strictEqual(read("3 pack 6"), null);
    assert.deepStrictEqual(read("3 pack 6", "lot", "pack"), { quantity: 3, unit: "pack 6" });
    for (const part of ["3 pack", "1 lot and 3 pack 6", "3 pack 60"]) assert.notStrictEqual(read(part, "lot", "pack")?.unit, "pack 6", part);
    assert.deepStrictEqual(plain(app.parseAskedQuantity("1,200  pack 6", { id: "line", quantity: "1200", unit: "pack 6" })), { quantity: 1200, unit: "pack 6" });
    // The size as the box shows it is an answer that changes nothing.
    for (const [quantity, unit, shown] of [["5", "nos", "5 nos"], ["1200", "cartons", "1200 cartons"], ["6.125", "m length", "6.125 m"]]) {
      assert.strictEqual(app.askedQuantityText({ quantity, unit }), shown);
      assert.deepStrictEqual(read(shown, unit), { quantity: Number(quantity), unit });
    }
  },

  // The quantity box itself: Enter on the size shown is an answer, leaving the box is none, and a typed unit can be corrected.
  box() {
    const mark = { quantity: 1, unit: "lot", asked: true };
    const analysed = { id: "crew", tag: "Include", text: "Stage crew", quantity: 1, unit: "lot", quantity_estimate: mark };
    const state = { lineItems: [], analysisFindings: [] };
    const app = page([...SIZE_RULES, "parseAskedQuantity", "askedQuantityText", "parseBasisFreeQuantity", "applyBasisFreeQuantity", "commitBasisQuantityEditor", "basisQuantityRefusal", "closeBasisQuantityEditor",
      "basisQuantityEditorHtml", "basisFreeQuantityRefusal", "analysedBasisLines", ...["askedSizeIsShown", "askedUnitIsOneSize", "basisSizeWasAsked"].filter((name) => functions.has(name))], {
      state, basisLineIsInformationalDimension: () => false, basisLineQuantityEditable: () => true, basisCatalogueQuantityItem: () => null, appIsBusy: () => false,
      cloneQuoteBasisSections: plain, quoteBasisFromSections: () => ({}), HeldOutput: { clearForBasisChange: () => false }, setDownloadFiles: nothing, markOutputRowsDirty: nothing,
      updateBasisLines: nothing, updateQuoteBasisCard: nothing, keepQuoteChange: nothing, basisPredictedQuantity: () => null, escapeHtml: String,
      basisQuantityEditTarget: () => ({ section: state.quoteBasisSections[0], index: 0, line: state.quoteBasisSections[0].lines[0] }) }, ["BASIS_FREE_QUANTITY_UNITS"]);
    const start = (line) => {
      state.quoteBasisSections = [{ id: "s", lines: [plain(line)] }];
      state.originalAnalysisSnapshot = { quote_basis_sections: [{ id: "s", lines: [plain(line)] }] };
    };
    const line = () => state.quoteBasisSections[0].lines[0];
    // Opens the box as the page draws it, types and presses Enter (or leaves it); returns what the box says when it refuses.
    const shownInBox = () => app.basisQuantityEditorHtml(state.quoteBasisSections[0], line(), 0).match(/ value="([^"]*)"/)[1];
    const type = (text, options) => {
      const shown = shownInBox();
      let said = "";
      const input = { dataset: { basisQuantityFree: "1", basisSection: "s", basisLineIndex: "0" }, defaultValue: shown, value: text ?? shown, closest: () => null,
        setCustomValidity: (words) => { said ||= words; }, reportValidity: nothing, focus: nothing, addEventListener: nothing };
      app.commitBasisQuantityEditor(input, options);
      return said;
    };
    const size = () => [Number(line().quantity), line().unit, app.basisQuantityIsAsked(line())];
    start(analysed);
    type(undefined, { report: false });
    assert.deepStrictEqual(size(), [1, "lot", true], "leaving the box says nothing");
    for (const refused of ["3", "6 1/2 sqm", "6x3", "1 lot and 3 days", "3 and a half days", "2 and three-quarters days"]) assert.strictEqual(type(refused), "Enter one number with its unit, for example 6.5 sqm or 3 days.", refused);
    assert.deepStrictEqual(size(), [1, "lot", true], "two sizes are no answer");
    type();
    assert.deepStrictEqual(size(), [1, "lot", false], "Enter on the size shown is the answer");
    start({ ...analysed, quantity: 1200, unit: "A1 sheets", quantity_estimate: { ...mark, quantity: 1200, unit: "A1 sheets" } });
    type();
    assert.deepStrictEqual(size(), [1200, "A1 sheets", false]);
    // Until Confirm the answer is corrected where it was given: its unit, its number alone, and back to the AI's own size.
    start(analysed);
    for (const [text, quantity, unit] of [["3 dys", 3, "dys"], ["3 days", 3, "days"], ["4", 4, "days"], ["1 lot", 1, "lot"], ["2 half days", 2, "half days"], ["2 crews", 2, "crews"]]) {
      assert.strictEqual(type(text), "", text);
      assert.strictEqual(shownInBox(), `${quantity} ${unit}`, "the box opens with the answer and its unit");
      assert.deepStrictEqual(size(), [quantity, unit, false], text);
    }
    for (const two of ["6m x 6m", "6x3", "1 lot and 3 days"]) assert.match(type(two), /^Enter one number with its unit/, two);
    type();
    assert.deepStrictEqual(size(), [2, "crews", false], "Enter on it again changes nothing");
    // Any other line keeps the unit it came with, as before.
    start({ id: "wall", tag: "Include", text: "Wall", quantity: 2, unit: "nos" });
    assert.match(type("3 days"), /above 0 in nos/);
    type("3");
    assert.deepStrictEqual(size(), [3, "nos", false]);
  },

  // For tests/test_two_sizes_for_one_line.py: the size the page takes for each text typed on a line of a draft (stdin).
  typedSizes() {
    const { findings, line, typed } = JSON.parse(fs.readFileSync(0, "utf8"));
    const app = page([...SIZE_RULES, "parseAskedQuantity", "askedQuantityText", ...["askedSizeIsShown", "askedUnitIsOneSize"].filter((name) => functions.has(name))],
      { state: { analysisFindings: findings }, basisLineIsInformationalDimension: () => false });
    process.stdout.write(JSON.stringify([...typed, app.askedQuantityText(line)].map((text) => app.parseAskedQuantity(text, line))));
  },

  // For tests/test_basis_confirmation.py: whether the page asks for the size of each line on stdin.
  askedLines() {
    const app = page(SIZE_RULES, { basisLineIsInformationalDimension: () => false });
    process.stdout.write(JSON.stringify(JSON.parse(fs.readFileSync(0, "utf8")).map((line) => app.basisQuantityIsAsked(line))));
  },
};
cases[process.argv[2]]();
