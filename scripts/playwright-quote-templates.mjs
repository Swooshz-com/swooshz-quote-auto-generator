// Settings > Quote Templates and each pricing reference's template, end to end in a real browser (#167 S5, S7b).
// Runs the loopback password harness on a new SQLite database (synthetic users and data only), then:
// admin copies Standard, moves a block, adds and renames a table column, changes the heading colour,
// previews the PDF and Excel file, saves, makes it the workspace default, fills the workspace to the
// 10-template limit and deletes one; an operator sees Settings greyed out.
// It also checks every way out of the editor with unsaved changes and what two admins working at once see.
// Quote Company has no template control (admin and operator). In Settings > Pricing Reference > Manage an
// admin tags a pricing reference pack with a template by mouse and by keyboard (arrows only look, Escape goes
// back, Enter or leaving the field saves once), sees the saved, deleted-template and not-saved states, and
// the field is locked on a database without migration 013. An operator is refused the template list and the
// tag route (403). A support code on the page is in the server log.
// QT_SCREENSHOT_DIR (default _tmp/quote-templates-shots) receives screenshots at 1440/1024/880/375 px.
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { chromium } from "playwright";
import { signIn } from "./internal-password-browser-test.mjs";

const OPERATOR = ["alpha-operator" + "@" + "example.test", "synthetic-browser-operator-password"];
const SHOTS = process.env.QT_SCREENSHOT_DIR || path.join("_tmp", "quote-templates-shots");
const WIDTHS = [1440, 1024, 880, 375];
const TEAL = "rgb(15, 118, 110)";
mkdirSync(SHOTS, { recursive: true });

// Everything the server writes (database, logs) goes to a folder of this run, removed at the end.
const RUN = mkdtempSync(path.join(os.tmpdir(), "qt-run-"));
const dir = (name) => path.join(RUN, name);
const PYTHON = process.env.PYTHON || "python";
const harness = spawn(PYTHON, ["tests/internal_password_browser_harness.py",
  process.cwd(), ...["data", "output", "tmp", "logs", "pricing"].map(dir), "--storage", "sqlite"], {
  cwd: process.cwd(), env: { ...process.env, PYTHONUNBUFFERED: "1", SQAG_DISABLE_DOTENV: "1" },
  stdio: ["ignore", "pipe", "pipe"], windowsHide: true,
});
harness.stderr.resume();
let browser;
const step = (text) => console.log(`- ${text}`);

// One statement on this run's synthetic database, for states no screen can make (a profile from before
// templates existed; a database without migration 013).
const databaseFiles = () => readdirSync(dir("tmp")).filter((name) => name.endsWith(".sqlite3"));
function sql(statement, ...values) {
  const [file] = databaseFiles();
  execFileSync(PYTHON, ["-c", "import sqlite3, sys\nc = sqlite3.connect(sys.argv[1])\nc.execute(sys.argv[2], sys.argv[3:])\nc.commit()",
    path.join(dir("tmp"), file), statement, ...values]);
}

function serverLogHolds(reference) {
  const files = readdirSync(dir("logs"), { recursive: true }).map(String).filter((name) => name.endsWith(".jsonl") && !name.startsWith("client"));
  return files.some((name) => readFileSync(path.join(dir("logs"), name), "utf8").includes(`"error_reference": "${reference}"`));
}

const supportCode = (text) => text.match(/contact support with reference (ERR-[0-9A-F]{8})\. Code: [A-Z_]+\./)?.[1] || "";
const focusId = (page) => page.evaluate(() => document.activeElement.id || document.activeElement.tagName);

const editorState = (page) => page.evaluate(() => ({
  settingsOpen: !document.querySelector("#pricingReferenceModal").hidden,
  editing: Boolean(quoteTemplatesSettings.editor),
  cancel: document.querySelector("#qtCancelButton").textContent,
  note: document.querySelector("#qtFooterNote").textContent,
}));
const ASKED = { settingsOpen: true, editing: true, cancel: "Discard changes", note: "Your unsaved changes will be lost." };
const EDITING = { settingsOpen: true, editing: true, cancel: "Cancel", note: "Unsaved changes" };

const listReady = (page) => page.waitForFunction(() => quoteTemplatesSettings.list.status === "ready");

async function openTemplates(page) {
  if (await page.locator("#pricingReferenceModal").isHidden()) await page.locator("#settingsButton").click();
  await page.locator("#settingsTemplatesTab").click();
  await page.locator("#qtList .qt-row").first().waitFor();
}

async function startChangedCopy(page, name) {
  await openTemplates(page);
  await page.getByRole("button", { name: "Make a copy", exact: true }).first().click();
  await page.locator("#qtNameInput").fill(name);
  assert.deepEqual(await editorState(page), EDITING);
}

async function discard(page) {
  if ((await editorState(page)).cancel === "Cancel") await page.locator("#qtCancelButton").click();
  assert.deepEqual(await editorState(page), ASKED);
  await page.locator("#qtCancelButton").click();
  assert.equal((await editorState(page)).editing, false, "Discard changes closes the editor");
}

async function shot(page, name, target = null) {
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    await page.waitForTimeout(150);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(overflow <= 0, `${name} scrolls sideways at ${width} px (${overflow} px)`);
    await (target ? page.locator(target) : page).screenshot({ path: path.join(SHOTS, `${name}-${width}.png`) });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

// The outline a keyboard user sees once the control has focus and its ring has finished fading in
// (the Settings tabs and close X have `transition: all 0.2s`). Focus is set again on each try because
// the opening window may still be placing its own focus; the ring is read only when this control has
// keyboard focus and no transition is running, so a slow runner never reads a half-drawn ring.
async function focusRing(page, selector) {
  const target = page.locator(selector);
  let ring = null;
  for (let attempt = 0; attempt < 20; attempt += 1) {
    await page.keyboard.press("Shift");
    await target.focus();
    await page.waitForTimeout(250);
    ring = await target.evaluate((node) => {
      const style = getComputedStyle(node);
      return {
        settled: document.activeElement === node && node.matches(":focus-visible") && node.getAnimations().length === 0,
        ring: { style: style.outlineStyle, width: style.outlineWidth, color: style.outlineColor, offset: style.outlineOffset },
      };
    });
    if (ring.settled) break;
  }
  assert.ok(ring.settled, `${selector} never held keyboard focus with its ring drawn`);
  return ring.ring;
}

async function draftState(page) {
  return page.evaluate(() => {
    const t = quoteTemplatesSettings.editor.draft.t;
    return {
      body: t.blocks.filter((block) => block.area === "body").map((block) => block.type),
      table: t.blocks.find((block) => block.type === "item_table"),
      heading: t.theme.heading_color,
      problems: quoteTemplatesSettings.editor.draft.problems(),
    };
  });
}

try {
  const base = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("Synthetic password harness readiness timeout.")), 30000);
    harness.stdout.once("data", (chunk) => { clearTimeout(timer); resolve(chunk.toString().trim().split(/\r?\n/)[0]); });
    harness.once("exit", (code) => { clearTimeout(timer); reject(new Error(`Synthetic password harness exited (${code}).`)); });
  });
  assert.equal(new URL(base).hostname, "127.0.0.1");
  const channel = process.env.CI ? undefined : "chrome";
  browser = await chromium.launch({ headless: true, ...(channel ? { channel } : {}) });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true });
  await context.route("**/*", (route) => (new URL(route.request().url()).origin === base ? route.fallback() : route.abort("blockedbyclient")));
  const page = await context.newPage();
  const problems = [];
  page.on("pageerror", (error) => problems.push(`pageerror: ${error.message}`));
  page.on("console", (message) => {
    // A failed response is judged by its status in the response listener below.
    if (message.type() === "error" && !message.text().startsWith("Failed to load resource")) problems.push(`console: ${message.text()}`);
  });
  let expectedFailures = []; // statuses a step provokes on purpose on the template and pricing reference routes
  page.on("response", (response) => {
    const url = new URL(response.url());
    const provoked = url.pathname.startsWith("/api/settings/quote-templates") || url.pathname.endsWith("/quote-template") || url.pathname === "/api/settings/pricing-references";
    const expected = provoked && expectedFailures.includes(response.status());
    if (response.status() >= 400 && !expected && !(url.pathname === "/api/settings/quote-templates/preview" && response.status() === 503)) {
      problems.push(`${response.status()} ${url.pathname}`);
    }
  });
  await page.route("**/api/log", (route) => route.fulfill({ status: 204, body: "" }));

  step("admin signs in and opens Settings");
  await signIn(page, base);
  await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting);
  await page.locator("#settingsButton").click();
  await page.locator("#pricingReferenceModal").waitFor({ state: "visible" });
  assert.equal(await page.locator("#settingsPricingTab").getAttribute("aria-selected"), "true");
  for (const selector of ["#pricingReferenceCloseButton", "#pricingReferenceManageTab", "#pricingReferenceImportTab", "#settingsTemplatesTab"]) {
    assert.deepEqual(await focusRing(page, selector), { style: "solid", width: "2px", color: TEAL, offset: "2px" }, `${selector} focus outline`);
  }

  step("Quote Templates lists the built-in Standard template");
  await page.locator("#settingsTemplatesTab").click();
  await page.locator("#qtList .qt-row").first().waitFor();
  assert.equal(await page.locator("#qtList .qt-row").count(), 1);
  assert.equal(await page.locator("#qtCounter").innerText(), "0 of 10 saved");
  assert.ok(await page.locator("#qtEmpty").isVisible());
  assert.ok(await page.locator("#settingsPricingFooter").isHidden());
  await shot(page, "list-empty", ".pricing-reference-settings-panel");

  step("a block moved past the edge of the visible page brings the page with it, by arrow keys and by drag");
  await page.getByRole("button", { name: "Make a copy", exact: true }).click();
  await page.locator("#qtEditorView").waitFor({ state: "visible" });
  for (let i = 0; i < 12; i += 1) await page.locator("#qtZoomIn").click();
  assert.equal(await page.locator("#qtZoomValue").innerText(), "150%");
  const stage = page.locator("#qtStage");
  assert.ok(await stage.evaluate((node) => node.scrollWidth > node.clientWidth + 200), "the zoomed page is wider than its view");
  const seen = (type) => page.evaluate((selector) => {
    const view = document.querySelector("#qtStage");
    const box = document.querySelector(selector).getBoundingClientRect();
    const edges = view.getBoundingClientRect();
    return { scrolled: view.scrollLeft, inside: box.left >= edges.left - 1 && box.right <= edges.right + 1 };
  }, `#qtPaperWrap [data-block-type="${type}"]`);
  const colOf = (type) => page.evaluate((name) => quoteTemplatesSettings.editor.draft.firstOfType(name).col, type);
  await page.locator('#qtPaperWrap [data-block-type="client_details"]').click({ position: { x: 24, y: 24 } });
  for (let i = 0; i < 6; i += 1) await page.keyboard.press("ArrowRight");
  assert.equal(await colOf("client_details"), 7);
  let view = await seen("client_details");
  assert.ok(view.inside && view.scrolled > 0, `moved right by keys, the block stays in view: ${JSON.stringify(view)}`);
  for (let i = 0; i < 6; i += 1) await page.keyboard.press("ArrowLeft");
  view = await seen("client_details");
  assert.ok(view.inside && (await colOf("client_details")) === 1, `moved back by keys, the block is in view: ${JSON.stringify(view)}`);
  await page.locator('#qtPaperWrap [data-block-type="quote_details"]').first().evaluate((node) => node.scrollIntoView({ block: "center", inline: "start" }));
  await stage.evaluate((node) => { node.scrollLeft = 0; });
  const startRow = await page.evaluate(() => quoteTemplatesSettings.editor.draft.firstOfType("quote_details").row);
  const start = await page.locator('#qtPaperWrap [data-block-type="quote_details"]').first().boundingBox();
  const edge = await stage.boundingBox();
  await page.mouse.move(start.x + 24, start.y + 12);
  await page.mouse.down();
  await page.mouse.move(edge.x + edge.width - 10, start.y + 12, { steps: 8 });
  await stage.evaluate((node) => new Promise((resolve, reject) => {
    const started = Date.now();
    const check = () => (node.scrollLeft + node.clientWidth >= node.scrollWidth - 1 ? resolve()
      : Date.now() - started > 5000 ? reject(new Error(`the page did not scroll while the block was held at its edge (${node.scrollLeft})`))
        : setTimeout(check, 50));
    check();
  }));
  await page.mouse.up();
  assert.equal(await colOf("quote_details"), 7, "the block followed the page to the last columns");
  assert.equal(await page.evaluate(() => quoteTemplatesSettings.editor.draft.firstOfType("quote_details").row), startRow, "a sideways drag keeps its row");
  view = await seen("quote_details");
  assert.ok(view.inside, `after the drag the block is in view: ${JSON.stringify(view)}`);
  await discard(page);

  step("the page area has its own scroll bars; the date and the title move apart; a block below the top section drags up and down");
  await page.getByRole("button", { name: "Make a copy", exact: true }).click();
  await page.locator("#qtEditorView").waitFor({ state: "visible" });
  const area = await page.evaluate(() => {
    const view = document.querySelector("#qtStage");
    return { overflow: getComputedStyle(view).overflowY, taller: view.scrollHeight > view.clientHeight + 100 };
  });
  assert.equal(area.overflow, "auto", "the page area scrolls up and down on its own");
  assert.ok(area.taller, "the page is taller than its area, so the area's own up-down scroll bar shows");
  const quoteBlocks = () => page.evaluate(() => quoteTemplatesSettings.editor.draft.t.blocks
    .filter((block) => block.type === "quote_details").map((block) => [block.fields.join(), block.row, block.col]));
  assert.deepEqual(await quoteBlocks(), [["quote_date", 16, 1], ["project_title", 18, 1]]);
  assert.deepEqual(await page.locator('#qtPaperWrap [data-block-type="quote_details"] .qt-tag').allInnerTexts(), ["Quote date", "Project title"]);
  await page.getByRole("button", { name: /^Project title, columns/ }).click();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowDown");
  assert.deepEqual(await quoteBlocks(), [["quote_date", 16, 1], ["project_title", 19, 2]], "only the title moved");
  assert.equal(await page.locator("#qtSide h5").innerText(), "Project title");
  const bodyOrder = async () => (await draftState(page)).body;
  const notes = page.locator('#qtPaperWrap [data-block-type="notes"]');
  // Free text sits well inside the page area and the window, away from the edges where holding a block scrolls the page.
  await page.evaluate(() => {
    document.querySelector("#pricingReferenceEditorBody").scrollTop = 0;
    const view = document.querySelector("#qtStage");
    const top = document.querySelector('#qtPaperWrap [data-block-type="free_text"]').getBoundingClientRect().top;
    view.scrollTop += top - view.getBoundingClientRect().top - 90;
  });
  const from = await notes.boundingBox();
  const target = await page.locator('#qtPaperWrap [data-block-type="free_text"]').boundingBox();
  await page.mouse.move(from.x + 40, from.y + from.height / 2);
  await page.mouse.down();
  await page.mouse.move(from.x + 40, target.y + 2, { steps: 10 });
  await page.mouse.up();
  assert.deepEqual(await bodyOrder(), ["item_table", "totals", "notes", "free_text", "terms", "signature", "acceptance"],
    "Notes dragged up above the free text");
  assert.equal(await page.evaluate(() => quoteTemplatesSettings.editor.draft.firstOfType("notes").col), 1, "an up-down drag keeps its column");
  assert.match(await page.locator("#qtSide .qt-help").first().innerText(), /^Drag it on the page, or use the arrow keys\./);
  await discard(page);

  step("the page area ends where the menu beside it ends, and no lower for a shorter menu; a low block stays under the pointer when clicked");
  {
    // A frame passes before the area takes a new menu's height; `end` is how far the area ends below the menu.
    const ends = () => page.evaluate(() => new Promise((done) => { requestAnimationFrame(() => requestAnimationFrame(() => {
      const bottom = (selector) => document.querySelector(selector).getBoundingClientRect().bottom;
      done({ end: bottom(".qt-canvas") - bottom("#qtSide"), height: document.querySelector(".qt-canvas").offsetHeight });
    })); }));
    const endsWithMenu = async (when) => { const now = await ends(); assert.ok(Math.abs(now.end) <= 1, `${when}: ${JSON.stringify(now)}`); return now; };
    const itemTable = page.locator('#qtPaperWrap [data-block-type="item_table"]');
    for (const [width, height] of [[1366, 768], [1920, 1080]]) {
      await page.setViewportSize({ width, height });
      await page.getByRole("button", { name: "Make a copy", exact: true }).click();
      await page.locator("#qtEditorView").waitFor({ state: "visible" });
      await page.locator(".pricing-reference-settings-panel.is-wide").evaluate((panel) => Promise.all(panel.getAnimations().map((animation) => animation.finished)));
      await endsWithMenu(`Page style at ${width}`);
      for (let i = 0; i < 12 && await page.locator("#qtZoomValue").innerText() !== "30%"; i += 1) await page.locator("#qtZoomOut").click();
      assert.equal(await page.locator("#qtZoomValue").innerText(), "30%");
      await endsWithMenu(`Page style at ${width} and 30%`);
      for (let i = 0; i < 7; i += 1) await page.locator("#qtZoomIn").click();
      const style = await endsWithMenu(`Page style at ${width} and 100%`);
      // The page is scrolled to its end, and the block there is clicked: its menu is a short one, then the long one of the item table.
      const clicked = async (block) => {
        const top = async () => (await block.boundingBox()).y;
        const was = await top();
        await block.click({ position: { x: 30, y: 6 } });
        const now = await ends();
        assert.ok(Math.abs(await top() - was) <= 1, `the clicked block moved from ${was} to ${await top()} at ${width}`);
        return now;
      };
      await page.locator("#qtStage").evaluate((node) => { node.scrollTop = node.scrollHeight; });
      const signature = page.locator('#qtPaperWrap [data-block-type="signature"]');
      await signature.scrollIntoViewIfNeeded();
      const short = await clicked(signature);
      assert.ok(short.end > 100 && short.height === style.height, `a shorter menu leaves the area as it is: ${JSON.stringify([style, short])}`);
      await page.locator("#qtStage").evaluate((node) => { node.scrollTop = node.scrollHeight; });
      await itemTable.scrollIntoViewIfNeeded();
      const long = await clicked(itemTable);
      assert.ok(Math.abs(long.end) <= 1 && long.height > style.height, `a longer menu takes the area with it: ${JSON.stringify([style, long])}`);
      await page.locator("#qtCancelButton").click();
    }
    // On a narrow screen the menu stands under the page and leaves the area its height: here the least it has, 280 px.
    await page.setViewportSize({ width: 880, height: 900 });
    await page.getByRole("button", { name: "Make a copy", exact: true }).click();
    await page.locator("#qtEditorView").waitFor({ state: "visible" });
    const narrow = await ends();
    assert.ok(narrow.end < 0 && await page.locator("#qtStage").evaluate((node) => node.offsetHeight) === 280, `at 880 px: ${JSON.stringify(narrow)}`);
    await page.locator("#qtCancelButton").click();
    await page.setViewportSize({ width: 1440, height: 900 });
  }

  step("a block on the last row of the top section stays readable: the label of the block below it and the grey sentence step aside");
  await page.getByRole("button", { name: "Make a copy", exact: true }).click();
  await page.locator("#qtEditorView").waitFor({ state: "visible" });
  // The blocks that the shown label of a block, and the grey sentence, cover on the screen.
  const covered = () => page.evaluate(() => {
    const blocks = [...document.querySelectorAll("#qtPaperWrap .qt-block")];
    const over = (node, own) => { const a = node.getBoundingClientRect(); return a.width ? blocks.filter((block) => {
      const b = block.getBoundingClientRect();
      return block !== own && a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
    }).map((block) => block.querySelector(".qt-tag").textContent) : null; };
    const labels = blocks.filter((block) => block.matches(".is-selected, .has-problem")).map((block) => block.querySelector(".qt-tag"));
    return { labels: labels.map((label) => [label.textContent, getComputedStyle(label).backgroundColor, over(label, label.parentElement)]), sentence: over(document.querySelector(".qt-header-end span"), null) };
  });
  const BLUE = "rgb(37, 99, 235)";
  const itemTable = page.locator('#qtPaperWrap [data-block-type="item_table"]');
  const titleBlock = page.getByRole("button", { name: /^Project title, columns/ });
  assert.deepEqual(await covered(), { labels: [], sentence: [] }, "with that row free the sentence shows");
  await titleBlock.click();
  await page.keyboard.press("ArrowDown");
  await itemTable.click();
  assert.deepEqual(await covered(), { labels: [["Item table", BLUE, []]], sentence: null }, "with the title on that row");
  await page.locator("#qtZoomFit").click();
  for (let i = 0; i < 12; i += 1) {
    assert.deepEqual(await covered(), { labels: [["Item table", BLUE, []]], sentence: null }, `at ${await page.locator("#qtZoomValue").innerText()}`);
    await page.locator("#qtZoomIn").click();
  }
  // A block with a problem carries its red label whether it is selected or not.
  await page.locator("#qtSide").getByRole("button", { name: "Done, show page style" }).click();
  await page.getByRole("button", { name: "Select column C" }).click();
  await page.locator("#qtSide").getByLabel("Width", { exact: true }).fill("10");
  await page.locator("#qtSide").getByLabel("Width", { exact: true }).press("Tab");
  const red = await covered();
  assert.deepEqual([red.labels.map(([name, , over]) => [name, over]), red.sentence], [[["Item table", []]], null], "the red label");
  assert.notEqual(red.labels[0][1], BLUE);
  await titleBlock.click();
  await page.keyboard.press("ArrowUp");
  assert.deepEqual((await covered()).sentence, [], "the sentence is back once the row is free");
  await discard(page);

  step("copy Standard, move Terms above Totals, add and rename a column, change the heading colour");
  await page.getByRole("button", { name: "Make a copy", exact: true }).click();
  await page.locator("#qtEditorView").waitFor({ state: "visible" });
  assert.equal(await page.locator("#qtNameInput").inputValue(), "Standard copy");
  assert.ok(await page.locator("#qtEditorFooter").isVisible());
  assert.ok(await page.locator(".pricing-reference-settings-panel.is-wide").count());
  assert.equal(await page.locator("#qtStatus").innerText(), "Ready to save");
  await shot(page, "editor-page-style", ".pricing-reference-settings-panel");
  const terms = page.locator('#qtPaperWrap [data-block-type="terms"]');
  await terms.click();
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("ArrowUp");
  let draft = await draftState(page);
  assert.deepEqual(draft.body.slice(0, 3), ["item_table", "terms", "totals"]);
  assert.equal(await page.locator("#qtStatus").innerText(), "Ready to save");
  const table = page.locator('#qtPaperWrap [data-block-type="item_table"]');
  await table.click();
  await page.locator("#qtSide").getByRole("button", { name: "Add column" }).click();
  draft = await draftState(page);
  // The unit column goes in beside the quantity on a new page column C; the rest of the page moves right.
  assert.equal(draft.table.span, 6);
  const unit = draft.table.columns.find((column) => column.key === "unit");
  assert.deepEqual([unit.col, unit.label], [3, "Unit"]);
  assert.equal(await page.locator("#qtPaperWrap .qt-ruler-cell").count(), 10);
  await page.getByLabel("Heading for the unit column").fill("Units");
  draft = await draftState(page);
  assert.equal(draft.table.columns.find((column) => column.key === "unit").label, "Units");
  assert.deepEqual(draft.problems, []);
  await shot(page, "editor-item-table", ".pricing-reference-settings-panel");
  await page.locator("#qtSide").getByRole("button", { name: "Done, show page style" }).click();
  await page.getByLabel("Heading colour: hex code").fill("#1D4ED8");
  await page.getByLabel("Heading colour: hex code").press("Tab");
  assert.equal((await draftState(page)).heading, "#1D4ED8");

  step("a problem is marked and blocks Save until fixed");
  await page.getByRole("button", { name: "Select column D" }).click();
  await page.locator("#qtSide").getByLabel("Width", { exact: true }).fill("20");
  await page.locator("#qtSide").getByLabel("Width", { exact: true }).press("Tab");
  assert.match(await page.locator("#qtStatus").innerText(), /thing.? to fix/);
  await page.locator("#qtStatus").click();
  assert.ok(await page.locator("#qtSideProblems").isVisible());
  const sent = [];
  const countSent = (request) => { if (request.method() === "POST" && request.url().includes("/api/settings/")) sent.push(new URL(request.url()).pathname); };
  page.on("request", countSent);
  await page.locator("#qtSaveButton").click();
  assert.equal(await page.locator("#qtFooterNote").innerText(), "Fix the item marked in red, then save.");
  await page.locator("#qtPreviewExcel").click();
  assert.equal(await page.locator("#qtFooterNote").innerText(), "Fix the item marked in red, then preview.");
  await page.waitForTimeout(300);
  page.off("request", countSent);
  assert.deepEqual(sent, [], "nothing is sent while something is marked to fix");
  assert.equal((await editorState(page)).editing, true);
  await shot(page, "editor-problem", ".pricing-reference-settings-panel");
  await page.getByRole("button", { name: "Select column D" }).click();
  await page.locator("#qtSide").getByLabel("Width", { exact: true }).fill("49.375");
  await page.locator("#qtSide").getByLabel("Width", { exact: true }).press("Tab");
  assert.equal(await page.locator("#qtStatus").innerText(), "Ready to save");

  step("preview the PDF and the Excel file");
  const pdfResponse = page.waitForResponse((response) => response.url().endsWith("/api/settings/quote-templates/preview"));
  const pdfDownload = page.waitForEvent("download", { timeout: 60000 }).catch(() => null);
  await page.locator("#qtPreviewPdf").click();
  const pdf = await pdfResponse;
  if (process.env.CI) assert.equal(pdf.status(), 200, "PDF preview needs LibreOffice in CI");
  if (pdf.status() === 200) {
    const file = await pdfDownload;
    assert.equal(file?.suggestedFilename(), "quote-template-preview.pdf");
    const saved = path.join(SHOTS, "quote-template-preview.pdf");
    await file.saveAs(saved);
    assert.equal(readFileSync(saved).subarray(0, 5).toString("latin1"), "%PDF-");
  } else {
    assert.equal(pdf.status(), 503);
    await page.locator("#qtFooterNote").getByText("PDF preview is not available", { exact: false }).waitFor();
  }
  const download = page.waitForEvent("download");
  await page.locator("#qtPreviewExcel").click();
  assert.equal((await download).suggestedFilename(), "quote-template-preview.xlsx");
  await page.locator("#qtFooterNote").getByText("The sample Excel file was downloaded.").waitFor();
  assert.equal(await focusId(page), "qtPreviewExcel", "the pressed preview button keeps the focus");

  const csrf = await page.evaluate(() => ({ [state.csrfHeaderName]: state.csrfToken }));
  // What another admin does meanwhile, through the same routes the page uses.
  const otherAdmin = async (method, route, data) => {
    const response = await context.request.fetch(base + route, { method, headers: { ...csrf, Origin: base }, ...(data ? { data } : {}) });
    assert.equal(response.status(), 200, `${method} ${route}`);
    return response.json();
  };
  const API = "/api/settings/quote-templates";

  step("save, then make it the workspace default");
  await page.locator("#qtSaveButton").click();
  await page.locator("#qtListStatus").getByText("Saved.").waitFor();
  assert.equal(await page.locator("#qtCounter").innerText(), "1 of 10 saved");
  const copyId = await page.evaluate(() => quoteTemplatesSettings.savedTemplates()[0].id);
  assert.equal(await focusId(page), `qtMore-${copyId}`, "the saved template's row has the focus");
  await page.getByRole("button", { name: "More actions for Standard copy" }).click();
  await page.getByRole("menuitem", { name: "Make workspace default" }).click();
  await page.locator("#qtListStatus").getByText("Default changed.").waitFor();
  assert.equal(await focusId(page), `qtMore-${copyId}`, "the new default's row has the focus");
  assert.equal(await page.locator("#qtList .qt-row").nth(1).locator(".qt-badge").first().innerText(), "Default");
  await shot(page, "list-saved", ".pricing-reference-settings-panel");

  step("a heading wider than its column is named, and the template can still be saved");
  await startChangedCopy(page, "Heading");
  await page.locator('#qtPaperWrap [data-block-type="item_table"]').click();
  await page.getByLabel("Heading for the quantity column").fill("Quantity of the items ordered!");
  await page.locator("#qtFooterNote").getByText('The heading "Quantity of the items ordered!" is wider than its column and will be cut in print. Shorten it or widen column B.').waitFor();
  assert.equal(await page.locator("#qtStatus").innerText(), "Ready to save");
  await shot(page, "heading-cut", ".pricing-reference-settings-panel");
  await page.getByLabel("Heading for the quantity column").fill("Quantity");
  assert.equal(await page.locator("#qtFooterNote").innerText(), "Unsaved changes");
  await discard(page);

  step("every way out of the editor asks, and only Discard changes discards");
  await startChangedCopy(page, "Unsaved");
  const ways = [
    ["the close X", () => page.locator("#pricingReferenceCloseButton").click()],
    ["the close X again", () => page.locator("#pricingReferenceCloseButton").click()],
    ["a double click on the close X", () => page.locator("#pricingReferenceCloseButton").dblclick()],
    ["a click outside the window", () => page.mouse.click(10, 450)],
    ["a double click outside the window", () => page.mouse.dblclick(10, 450)],
    ["All templates", () => page.locator("#qtBackButton").click()],
    ["a double click on All templates", () => page.locator("#qtBackButton").dblclick()],
    ["Enter twice on the close X", async () => {
      await page.locator("#pricingReferenceCloseButton").focus();
      await page.keyboard.press("Enter");
      await page.keyboard.press("Enter");
    }],
    ["Enter held down on the close X", async () => {
      await page.locator("#pricingReferenceCloseButton").focus();
      for (let n = 0; n < 4; n += 1) await page.keyboard.down("Enter");
      await page.keyboard.up("Enter");
    }],
    ["Escape in the Pricing Reference section", async () => {
      await page.locator("#settingsPricingTab").click();
      await page.keyboard.press("Escape");
      assert.equal(await page.locator("#settingsTemplatesTab").getAttribute("aria-selected"), "true");
    }],
    ["Cancel in the Pricing Reference section, Enter twice", async () => {
      await page.locator("#settingsPricingTab").click();
      await page.locator("#pricingReferenceCancelButton").focus();
      await page.keyboard.press("Enter");
      await page.keyboard.press("Enter");
    }],
  ];
  for (const [label, leave] of ways) {
    await leave();
    assert.deepEqual(await editorState(page), ASKED, label);
    assert.equal(await page.locator("#qtNameInput").inputValue(), "Unsaved", label);
    // Any edit takes the question back, so each way above is asked from the start.
    await page.locator("#qtNameInput").fill("Unsaved more");
    assert.deepEqual(await editorState(page), EDITING, `${label}, then an edit`);
    await page.locator("#qtNameInput").fill("Unsaved");
  }
  await page.locator("#qtCancelButton").dblclick();
  assert.deepEqual(await editorState(page), ASKED, "a double click on Cancel only asks");
  // Enter held down on Cancel asks; the repeats of the same press never discard.
  await page.locator("#qtNameInput").fill("Unsaved more");
  await page.locator("#qtCancelButton").focus();
  for (let n = 0; n < 4; n += 1) await page.keyboard.down("Enter");
  await page.keyboard.up("Enter");
  assert.deepEqual(await editorState(page), ASKED, "Enter held down on Cancel only asks");
  // An edit on the page (not only in the name) takes the question back too.
  await page.locator('#qtPaperWrap [data-block-type="terms"]').click();
  assert.deepEqual(await editorState(page), ASKED, "selecting a block is not an edit");
  await page.keyboard.press("ArrowUp");
  assert.deepEqual(await editorState(page), EDITING, "moving a block is an edit");
  // A note about something else gives way to the warning again.
  await page.locator("#pricingReferenceCloseButton").click();
  await page.route(`**${API}/preview`, (route) => route.fulfill({ status: 429, contentType: "application/json", body: "{}" }));
  expectedFailures = [429];
  await page.locator("#qtPreviewExcel").click();
  await page.locator("#qtFooterNote").getByText("Too many previews in a minute.").waitFor();
  await page.unroute(`**${API}/preview`);
  await page.locator("#qtFooterNote").getByText("Your unsaved changes will be lost.").waitFor({ timeout: 8000 });
  assert.deepEqual(await editorState(page), ASKED);
  expectedFailures = [];

  step("leaving the page asks too");
  let leaveAsked = "";
  page.once("dialog", async (dialog) => { leaveAsked = dialog.type(); await dialog.dismiss(); });
  await page.reload({ timeout: 3000 }).catch(() => null);
  assert.equal(leaveAsked, "beforeunload");
  assert.equal((await editorState(page)).editing, true);
  await shot(page, "editor-discard", ".pricing-reference-settings-panel");
  await discard(page);
  assert.equal(await focusId(page), "qtMore-standard", "back on the row the copy came from");
  assert.equal(await page.locator("#qtCounter").innerText(), "1 of 10 saved");

  step("Settings stays open while a save runs, and the page takes no edits until it is back");
  await startChangedCopy(page, "Saved slowly");
  let release = null;
  await page.route(`**${API}`, async (route) => {
    if (route.request().method() === "POST") await new Promise((resolve) => { release = resolve; });
    await route.fallback();
  });
  await page.locator("#qtSaveButton").click();
  await page.locator("#qtSaveButton").getByText("Saving").waitFor();
  await page.locator("#pricingReferenceCloseButton").click();
  await page.mouse.click(10, 450);
  let during = await editorState(page);
  assert.deepEqual([during.settingsOpen, during.editing, during.cancel], [true, true, "Cancel"]);
  assert.notEqual(during.note, ASKED.note);
  await page.locator("#qtNameInput").focus();
  await page.keyboard.type(" lost edit");
  assert.equal(await page.locator("#qtNameInput").inputValue(), "Saved slowly");
  release();
  await page.locator("#qtListStatus").getByText('"Saved slowly" is ready').waitFor();
  await page.unroute(`**${API}`);
  assert.equal((await editorState(page)).settingsOpen, true);
  assert.equal(await page.locator("#qtCounter").innerText(), "2 of 10 saved");

  step("Enter in a template field never saves the pricing reference");
  const catalog = JSON.parse(readFileSync("tests/fixtures/quote-generator/pricing-references/synthetic-exhibition-fixture-pricing/pricing-catalog.json", "utf8"));
  await otherAdmin("POST", "/api/settings/pricing-references", {
    id: "synthetic-reference", label: "Synthetic reference", tax: { label: "GST", rate: 0.09 }, currency: "SGD", items: catalog.items.slice(0, 2),
  });
  await page.locator("#pricingReferenceCloseButton").click();
  await page.locator("#pricingReferenceModal").waitFor({ state: "hidden" });
  await page.evaluate(() => loadProfiles());
  await page.locator("#settingsButton").click();
  await page.locator("#pricingReferenceManageStatus").getByRole("button", { name: "Review" }).click();
  await page.locator("#pricingReferenceTableBody [data-preview-field='description']").first().fill("Synthetic changed row");
  await page.locator("#pricingReferenceTableCloseButton").click();
  assert.equal(await page.evaluate(() => pricingReferenceHasPendingChanges(state.pendingPricingReference)), true, "a pricing change waits to be saved");
  await startChangedCopy(page, "Enter pressed");
  sent.length = 0;
  page.on("request", countSent);
  await page.locator("#qtNameInput").press("Enter");
  await page.getByLabel("Heading colour: hex code").press("Enter");
  await page.getByLabel("Width of column C").press("Enter");
  await page.locator('#qtPaperWrap [data-block-type="item_table"]').click();
  await page.getByLabel("Heading for the quantity column").press("Enter");
  await page.waitForTimeout(300);
  page.off("request", countSent);
  assert.deepEqual(sent, []);
  assert.equal((await editorState(page)).editing, true);
  await discard(page);

  step("Edit saves over the same template, with the save number it was opened at");
  await page.getByRole("button", { name: "Edit Saved slowly", exact: true }).click();
  await page.locator("#qtNameInput").fill("Saved twice");
  const update = page.waitForRequest((request) => request.method() === "POST" && request.url().includes(`${API}/`));
  await page.locator("#qtSaveButton").click();
  assert.equal((await update).postDataJSON().save_number, 1);
  await page.locator("#qtListStatus").getByText('"Saved twice" is ready').waitFor();
  assert.equal(await page.locator("#qtCounter").innerText(), "2 of 10 saved");
  let records = await page.evaluate(() => quoteTemplatesSettings.savedTemplates().map(({ id, name, save_number }) => ({ id, name, save_number })));
  assert.deepEqual(records.map(({ name, save_number }) => [name, save_number]), [["Standard copy", 1], ["Saved twice", 2]]);

  step("another admin saved it first: the changes stay, and opening it again shows the new version");
  const shared = records[1].id;
  const layout = (name) => page.evaluate(([id, value]) => ({ ...quoteTemplatesSettings.template(id).definition, name: value }), [shared, name]);
  await page.getByRole("button", { name: "Edit Saved twice", exact: true }).click();
  await page.locator("#qtNameInput").fill("My version");
  await otherAdmin("POST", `${API}/${shared}`, { definition: await layout("Their version"), save_number: 2 });
  expectedFailures = [409];
  for (let n = 0; n < 2; n += 1) { // trying again is refused again
    await page.locator("#qtSaveButton").click();
    await page.locator("#qtSaveError").getByText("Someone saved this template since you opened it. Go back to All templates and open it again.").waitFor();
    assert.equal(await page.locator("#qtNameInput").inputValue(), "My version");
  }
  await page.locator("#qtBackButton").click();
  await discard(page);
  await page.getByRole("button", { name: "Edit Their version", exact: true }).click();
  assert.equal(await page.locator("#qtNameInput").inputValue(), "Their version");
  await page.locator("#qtNameInput").fill("My version");
  await page.locator("#qtSaveButton").click();
  await page.locator("#qtListStatus").getByText('"My version" is ready').waitFor();

  step("Delete never removes a version the dialog did not show");
  await page.getByRole("button", { name: "More actions for My version" }).click();
  await page.getByRole("menuitem", { name: "Delete" }).click();
  await otherAdmin("POST", `${API}/${shared}`, { definition: await layout("Renamed meanwhile"), save_number: 4 });
  await page.locator("#qtDeleteConfirm").click();
  await page.locator("#qtDeleteError").getByText("Someone changed this template since the list loaded.").waitFor();
  await page.waitForFunction(() => quoteTemplatesSettings.list.status === "ready" && quoteTemplatesSettings.list.templates.some((item) => item.name === "Renamed meanwhile"));
  assert.equal(await page.locator("#qtDeleteTitle").innerText(), 'Delete "My version"?');
  assert.ok(await page.locator("#qtDeleteConfirm").isDisabled(), "Delete stays off until the dialog is opened again");
  assert.equal(await focusId(page), "qtDeleteCancel");
  await page.evaluate(() => quoteTemplatesSettings.confirmDelete()); // the button is off; the request itself is refused too
  assert.ok(await page.locator("#qtDeleteModal").isVisible());
  await listReady(page);
  await page.locator("#qtDeleteCancel").click();
  assert.equal(await focusId(page), `qtMore-${shared}`);
  records = (await (await context.request.get(base + API)).json()).templates.map(({ name }) => name);
  assert.deepEqual(records, ["Standard", "Standard copy", "Renamed meanwhile"]);

  step("a template another admin deleted: Save and Delete say so");
  await page.getByRole("button", { name: "Edit Renamed meanwhile", exact: true }).click();
  await page.locator("#qtNameInput").fill("Too late");
  await otherAdmin("DELETE", `${API}/${shared}?save_number=5`);
  expectedFailures = [404];
  await page.locator("#qtSaveButton").click();
  await page.locator("#qtSaveError").getByText("Someone deleted this template since you opened it, so it cannot be saved. Go back to All templates.").waitFor();
  await discard(page);
  await listReady(page);
  assert.equal(await page.locator("#qtCounter").innerText(), "1 of 10 saved");
  const short = (await otherAdmin("POST", API, { definition: await page.evaluate(() => ({ ...quoteTemplatesSettings.template("standard").definition, name: "Short lived" })) })).template;
  await page.locator("#settingsPricingTab").click();
  await openTemplates(page);
  await page.getByRole("button", { name: "More actions for Short lived" }).click();
  await page.getByRole("menuitem", { name: "Delete" }).click();
  await otherAdmin("DELETE", `${API}/${short.id}?save_number=1`);
  await page.locator("#qtDeleteConfirm").click();
  await page.locator("#qtDeleteError").getByText("This template was already deleted.").waitFor();
  await listReady(page);
  assert.ok(await page.locator("#qtDeleteConfirm").isDisabled());
  await page.locator("#qtDeleteCancel").click();
  assert.equal(await focusId(page), "qtNewButton");
  expectedFailures = [];

  step("a failed preview and a failed save show the support code, and the code stays");
  await startChangedCopy(page, "Fails");
  const failure = { status: 500, contentType: "application/json", body: JSON.stringify({ status: "failed", errors: ["Failed."], error_code: "INTERNAL_ERROR", error_reference: "ERR-1234ABCD" }) };
  expectedFailures = [500];
  await page.route(`**${API}/preview`, (route) => route.fulfill(failure));
  await page.locator("#qtPreviewPdf").click();
  await page.locator("#qtFooterNote").getByText("The preview could not be made. Try again, or contact support with reference ERR-1234ABCD. Code: INTERNAL_ERROR.").waitFor();
  await shot(page, "preview-failed", ".pricing-reference-settings-panel");
  await page.waitForTimeout(4500); // longer than a passing note
  assert.equal(supportCode(await page.locator("#qtFooterNote").innerText()), "ERR-1234ABCD");
  await page.unroute(`**${API}/preview`);
  await page.route(`**${API}`, (route) => (route.request().method() === "POST" ? route.fulfill(failure) : route.fallback()));
  await page.locator("#qtSaveButton").click();
  await page.locator("#qtSaveError").getByText("Your changes are still here; try Save again. If it keeps happening, contact support with reference ERR-1234ABCD. Code: INTERNAL_ERROR.").waitFor();
  await page.unroute(`**${API}`);
  await discard(page);
  expectedFailures = [];

  step("Quote Company has no template control for an admin");
  await page.locator("#pricingReferenceCloseButton").click();
  await page.locator("#newQuoteButton").click();
  // The step bar keeps Quote Company locked until the basis is confirmed; the card does not need it.
  await page.evaluate(() => setSidePanel("quote_company", { force: true }));
  await page.locator("#quoteCompanyPanel").waitFor({ state: "visible" });
  assert.equal(await page.locator("#quoteTemplateSelect").count(), 0);
  assert.equal(await page.locator("#quoteTemplateField").count(), 0);
  assert.equal(await page.locator("#quoteTemplateNote").count(), 0);
  const profiles = await (await context.request.get(base + "/api/profiles")).json();
  assert.equal("quote_templates" in profiles, false, "/api/profiles carries no template list");
  const retired = await context.request.post(base + "/api/settings/profiles", {
    headers: { ...csrf, Origin: base }, data: { operation: "template", id: "synthetic-profile", quote_template_id: "standard" },
  });
  assert.equal(retired.status(), 400);
  assert.match(JSON.stringify(await retired.json()), /Invalid profile operation\./);

  step("Settings > Pricing Reference > Manage: the pricing reference's template, by mouse");
  const TAG = "/quote-template";
  const tagPosts = [];
  page.on("request", (request) => { if (request.method() === "POST" && request.url().includes(TAG)) tagPosts.push(request.postDataJSON()); });
  const tagSelect = page.locator("#pricingReferenceTemplateSelect");
  const tagStatus = page.locator("#pricingReferenceManageStatus");
  const tagged = async (id) => (await (await context.request.get(base + "/api/settings/pricing-references")).json())
    .pricing_references.find((item) => item.id === id)?.quote_template_id;
  for (const [id, label] of [["synthetic-tag-a", "Synthetic Tag A"], ["synthetic-tag-b", "Synthetic Tag B"]]) {
    await otherAdmin("POST", "/api/settings/pricing-references", {
      id, label, tax: { label: "GST", rate: 0.09 }, currency: "SGD", items: catalog.items.slice(0, 2),
    });
  }
  const extra = (await otherAdmin("POST", API, { definition: await page.evaluate(() => ({ ...quoteTemplatesSettings.template("standard").definition, name: "Tag me" })) })).template;
  const copyTemplateId = await page.evaluate(() => quoteTemplatesSettings.savedTemplates().find((template) => template.name === "Standard copy").id);
  await page.evaluate(async () => { await loadProfiles(); });
  // Opens Settings on Manage with the choice of the pack read afresh, and picks the pack.
  const openManage = async (value) => {
    if (await page.locator("#pricingReferenceModal").isVisible()) await page.locator("#pricingReferenceCloseButton").click();
    await page.evaluate(() => { pricingReferenceTemplateTag.loaded = false; });
    await page.locator("#settingsButton").click();
    await page.locator("#pricingReferenceModal").waitFor({ state: "visible" });
    await page.locator("#settingsPricingTab").click();
    await page.locator("#pricingReferenceManageTab").click();
    await page.waitForFunction(() => pricingReferenceTemplateTag.loaded);
    await page.locator("#deletePricingReferenceSelect").selectOption(value);
  };
  await openManage("company::synthetic-tag-a");
  assert.deepEqual(await tagSelect.locator("option").allInnerTexts(), ["Default (Standard copy)", "Standard", "Standard copy", "Tag me"]);
  assert.equal(await tagSelect.inputValue(), "default");
  assert.ok(await tagSelect.isEnabled());
  assert.ok(await page.locator("#pricingReferenceTemplateField").isVisible());
  const mouse = page.waitForResponse((response) => response.url().endsWith(`/synthetic-tag-a${TAG}`));
  await tagSelect.selectOption(copyTemplateId);
  assert.equal((await mouse).status(), 200);
  await tagStatus.getByText('Quotes priced with "Synthetic Tag A" now use Standard copy.').waitFor();
  assert.equal(await tagStatus.getAttribute("class").then((value) => value.includes("is-saved")), true);
  assert.equal(await tagStatus.locator("span").textContent(), "Saved");
  assert.equal(await tagStatus.locator("p").innerText(), "Quotes already made keep their files. The next Excel or PDF uses this template.");
  assert.deepEqual(tagPosts, [{ source: "company", quote_template_id: copyTemplateId }]);
  assert.equal(await tagged("synthetic-tag-a"), copyTemplateId, "the server stored the pick");
  await shot(page, "manage-template-tag", ".pricing-reference-settings-panel");

  step("Cancel shows how many pricing references use a template, also after one was tagged with the template open");
  const usage = (id) => page.locator("#qtList .qt-row", { has: page.locator(`#qtMore-${id}`) }).locator(".qt-row-meta");
  await openTemplates(page);
  await listReady(page);
  assert.equal(await usage(extra.id).innerText(), "Not used by any pricing reference yet");
  await page.getByRole("button", { name: "Edit Tag me", exact: true }).click();
  await page.locator("#settingsPricingTab").click();
  await page.locator("#deletePricingReferenceSelect").selectOption("company::synthetic-tag-b");
  await tagSelect.selectOption(extra.id);
  await tagStatus.getByText('Quotes priced with "Synthetic Tag B" now use Tag me.').waitFor();
  await page.locator("#settingsTemplatesTab").click();
  assert.equal((await editorState(page)).editing, true);
  await page.locator("#qtCancelButton").click();
  await listReady(page);
  assert.equal(await usage(extra.id).innerText(), "Used by 1 pricing reference");
  await page.waitForFunction((id) => document.activeElement.id === id, `qtMore-${extra.id}`);
  // Opened and cancelled without leaving the section, the list is not read again.
  const listReads = [];
  const countReads = (request) => { if (request.method() === "GET" && request.url() === base + API) listReads.push(1); };
  page.on("request", countReads);
  await page.getByRole("button", { name: "Edit Tag me", exact: true }).click();
  await page.locator("#qtCancelButton").click();
  assert.equal(await focusId(page), `qtMore-${extra.id}`);
  page.off("request", countReads);
  assert.deepEqual(listReads, []);
  await page.locator("#settingsPricingTab").click();
  await page.locator("#deletePricingReferenceSelect").selectOption("company::synthetic-tag-b");
  await tagSelect.selectOption("default");
  await tagStatus.getByText('Quotes priced with "Synthetic Tag B" now use the workspace default (Standard copy).').waitFor();
  await page.locator("#deletePricingReferenceSelect").selectOption("company::synthetic-tag-a");

  step("the pricing reference's template by keyboard: arrow keys only look, Escape goes back, Enter saves once");
  tagPosts.length = 0;
  await tagSelect.focus();
  await page.keyboard.press("ArrowUp"); // Standard
  await page.waitForTimeout(400);
  assert.deepEqual([await tagSelect.inputValue(), tagPosts, await focusId(page)], ["standard", [], "pricingReferenceTemplateSelect"]);
  await page.keyboard.press("Escape");
  assert.deepEqual([await tagSelect.inputValue(), tagPosts], [copyTemplateId, []], "Escape goes back to the saved template");
  await page.waitForTimeout(300);
  assert.deepEqual(tagPosts, []);
  await page.keyboard.press("ArrowUp");
  assert.deepEqual([await tagSelect.inputValue(), tagPosts], ["standard", []]);
  const keyed = page.waitForResponse((response) => response.url().endsWith(`/synthetic-tag-a${TAG}`));
  await page.keyboard.press("Enter");
  assert.equal((await keyed).status(), 200);
  await tagStatus.getByText('Quotes priced with "Synthetic Tag A" now use Standard.').waitFor();
  await page.waitForTimeout(300);
  assert.deepEqual(tagPosts, [{ source: "company", quote_template_id: "standard" }], "Enter sent exactly one save");
  assert.equal(await focusId(page), "pricingReferenceTemplateSelect");
  assert.equal(await tagged("synthetic-tag-a"), "standard");
  // Leaving the field with a looked-at option saves it too.
  tagPosts.length = 0;
  await page.keyboard.press("ArrowDown");
  assert.deepEqual(tagPosts, []);
  await page.keyboard.press("Tab");
  await tagStatus.getByText('Quotes priced with "Synthetic Tag A" now use Standard copy.').waitFor();
  assert.deepEqual(tagPosts, [{ source: "company", quote_template_id: copyTemplateId }]);
  // Back to the default: the status names the workspace default.
  tagPosts.length = 0;
  await tagSelect.selectOption("default");
  await tagStatus.getByText('Quotes priced with "Synthetic Tag A" now use the workspace default (Standard copy).').waitFor();
  assert.deepEqual(tagPosts, [{ source: "company", quote_template_id: "default" }]);
  assert.equal(await tagged("synthetic-tag-a"), "default");

  step("a pricing reference tagged with a template that is then deleted: warning, and the select shows default");
  await page.locator("#deletePricingReferenceSelect").selectOption("company::synthetic-tag-b");
  await tagSelect.selectOption(extra.id);
  await tagStatus.getByText('Quotes priced with "Synthetic Tag B" now use Tag me.').waitFor();
  assert.equal(await tagged("synthetic-tag-b"), extra.id);
  await page.locator("#settingsTemplatesTab").click();
  await page.locator("#qtList .qt-row").first().waitFor();
  await listReady(page);
  await page.getByRole("button", { name: "More actions for Tag me" }).click();
  await page.getByRole("menuitem", { name: "Delete" }).click();
  assert.match(await page.locator("#qtDeleteDetail").innerText(), /^1 pricing reference uses it\. It will switch to the workspace default \(Standard copy\) and say so on their next quote\./);
  await page.locator("#qtDeleteConfirm").click();
  await page.locator("#qtListStatus").getByText("Deleted.").waitFor();
  // Back on Manage without reopening Settings: the earlier "Saved" box gives way to the warning.
  await page.locator("#settingsPricingTab").click();
  await page.locator("#pricingReferenceManageTab").click();
  assert.equal(await page.locator("#deletePricingReferenceSelect").inputValue(), "company::synthetic-tag-b");
  await tagStatus.getByText('The template tagged to "Synthetic Tag B" was deleted.').waitFor();
  assert.equal(await tagStatus.getAttribute("class").then((value) => value.includes("is-warn")), true);
  assert.equal(await tagStatus.locator("span").textContent(), "Template deleted");
  assert.equal(await tagStatus.locator("p").innerText(), "Its quotes use the workspace default (Standard copy) until you pick another template.");
  assert.equal(await tagSelect.inputValue(), "default");
  await shot(page, "manage-template-deleted", ".pricing-reference-settings-panel");

  step("a template open in the editor never stops a pricing reference save, on its own tab or after Settings closes");
  // Standard's column widths (6.125) are off the width fields' 0.5 step. Those fields used to sit in the
  // pricing reference form, so the browser refused every pack save, with no request and no message.
  const editRowAndSave = async (when) => {
    await tagStatus.locator("[data-pricing-reference-table-open]").click();
    const description = page.locator("#pricingReferenceTableBody [data-preview-field='description']").first();
    await description.fill(`${await description.inputValue()} edited`);
    await page.locator("#pricingReferenceTableCloseButton").click();
    await tagStatus.getByText("1 pricing row amended in Review Rows.").waitFor();
    const saved = page.waitForResponse((response) => response.request().method() === "POST"
      && new URL(response.url()).pathname === "/api/settings/pricing-references", { timeout: 5000 }).catch(() => null);
    await page.locator("#pricingReferenceSaveButton").click();
    assert.equal((await saved)?.status(), 200, `the pack save is sent ${when}`);
    await tagStatus.getByText("Saved successfully.").waitFor();
  };
  await openManage("company::synthetic-tag-a");
  await page.locator("#settingsTemplatesTab").click();
  await page.locator("#qtList .qt-row").first().waitFor();
  await page.getByRole("button", { name: "Make a copy", exact: true }).first().click();
  const fields = () => page.evaluate(() => {
    const own = [...document.querySelectorAll("#settingsTemplatesSection :is(input, select, textarea)")];
    return {
      offStep: own.filter((field) => field.validity.stepMismatch).length,
      inPricingForm: own.filter((field) => field.form?.id === "pricingReferenceForm").length,
      pricingFormValid: document.querySelector("#pricingReferenceForm").checkValidity(),
    };
  });
  const open = await fields();
  assert.ok(open.offStep > 0, "Standard's widths are off the width fields' step, so this step tests something");
  assert.deepEqual([open.inPricingForm, open.pricingFormValid], [0, true]);
  await page.locator("#settingsPricingTab").click();
  assert.equal((await editorState(page)).editing, true, "the template stays open on its own tab");
  await editRowAndSave("with the template open on its own tab");
  await page.locator("#settingsTemplatesTab").click();
  await page.locator("#qtCancelButton").click();
  await page.getByRole("button", { name: "Make a copy", exact: true }).first().click();
  await openManage("company::synthetic-tag-a"); // closes Settings with the editor open
  assert.deepEqual(await page.evaluate(() => [document.querySelectorAll("#qtPaperWrap *, #qtSide *").length, document.querySelector("#pricingReferenceForm").checkValidity()]), [0, true]);
  await editRowAndSave("after Settings closed with the template open");

  step("the pricing reference's own edits, save error and saved notice show over the template warning");
  await openManage("company::synthetic-tag-b");
  await tagStatus.getByText('The template tagged to "Synthetic Tag B" was deleted.').waitFor();
  await tagStatus.locator("[data-pricing-reference-table-open]").click();
  const firstDescription = page.locator("#pricingReferenceTableBody [data-preview-field='description']").first();
  await firstDescription.fill(`${await firstDescription.inputValue()} edited`);
  await page.locator("#pricingReferenceTableCloseButton").click();
  await tagStatus.getByText("1 pricing row amended in Review Rows.").waitFor();
  assert.equal(await tagStatus.getByText("Template deleted").count(), 0);
  const packFailure = { status: 500, contentType: "application/json", body: JSON.stringify({ status: "failed", errors: ["Failed."], error_reference: "ERR-5000ABCD" }) };
  expectedFailures = [500];
  await page.route("**/api/settings/pricing-references", (route) => (route.request().method() === "POST" ? route.fulfill(packFailure) : route.fallback()));
  await page.locator("#pricingReferenceSaveButton").click();
  await tagStatus.getByText(/Reference: ERR-5000ABCD/).waitFor();
  assert.equal(await tagStatus.getAttribute("class").then((value) => value.includes("is-blocked")), true);
  assert.equal(await tagStatus.getByText("Template deleted").count(), 0);
  await page.unroute("**/api/settings/pricing-references");
  expectedFailures = [];
  await page.locator("#pricingReferenceSaveButton").click();
  await tagStatus.getByText("Saved successfully.").waitFor();
  assert.equal(await tagged("synthetic-tag-b"), extra.id, "a pack save keeps its tag");

  step("a save that fails shows the support code and keeps the saved choice");
  const tagFailure = { status: 500, contentType: "application/json", body: JSON.stringify({ status: "failed", errors: ["Failed."], error_code: "INTERNAL_ERROR", error_reference: "ERR-1234ABCD" }) };
  expectedFailures = [500];
  await page.route(`**/synthetic-tag-b${TAG}`, (route) => route.fulfill(tagFailure));
  await tagSelect.selectOption("standard");
  await tagStatus.getByText("The quote template was not saved.").waitFor();
  assert.equal(await tagStatus.getAttribute("class").then((value) => value.includes("is-blocked")), true);
  assert.equal(await tagStatus.locator("span").textContent(), "Not saved");
  assert.equal(await tagStatus.locator("p").innerText(), "This pricing reference changed or the connection dropped. Reload Settings and pick again. Reference: ERR-1234ABCD. Code: INTERNAL_ERROR.");
  await page.unroute(`**/synthetic-tag-b${TAG}`);
  expectedFailures = [];
  assert.equal(await tagged("synthetic-tag-b"), extra.id, "a failed save changes nothing");
  await shot(page, "manage-template-not-saved", ".pricing-reference-settings-panel");
  await page.locator("#pricingReferenceCloseButton").click();

  const standard = await (await context.request.get(base + "/api/settings/quote-templates")).json();
  const definition = standard.templates.find((template) => template.builtin).definition;
  // One of them holds a line of free text at the top that its two columns cut in print.
  const cutLine = { type: "free_text", area: "header", row: 14, rows: 1, col: 1, span: 2, heading: "", lines: ["Prices exclude the organiser fees and the electrical works"], style: {} };
  const withCutLine = definition.blocks.flatMap((block) => (block.type === "item_table" ? [cutLine, block] : [block]));
  for (let n = 2; n <= 10; n += 1) {
    const saved = await context.request.post(base + "/api/settings/quote-templates", {
      headers: { ...csrf, Origin: base }, data: { definition: { ...definition, ...(n === 8 ? { blocks: withCutLine } : {}), name: `Synthetic ${n}` } },
    });
    assert.equal(saved.status(), 200);
  }
  step("the wheel and the page area's own scroll bars move only the page area; Totals and the title moved print where the editor shows them");
  {
    // Headless browsers hide scroll bars, so this step has a browser that draws them.
    const drawing = await chromium.launch({ headless: true, ignoreDefaultArgs: ["--hide-scrollbars"], ...(channel ? { channel } : {}) });
    try {
      const own = await drawing.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true, storageState: await context.storageState() });
      await own.route("**/*", (route) => (new URL(route.request().url()).origin === base ? route.fallback() : route.abort("blockedbyclient")));
      const editor = await own.newPage();
      editor.on("pageerror", (error) => problems.push(`pageerror: ${error.message}`));
      await editor.route("**/api/log", (route) => route.fulfill({ status: 204, body: "" }));
      await editor.goto(base);
      await editor.waitForFunction(() => typeof state !== "undefined" && !state.isBooting);
      await openTemplates(editor);
      // A template that is there already: the server takes 20 new ones a minute, and the steps around this one need them.
      await editor.getByRole("button", { name: "Edit Synthetic 7", exact: true }).click();
      await editor.locator("#qtEditorView").waitFor({ state: "visible" });
      // The Settings window widens for the editor.
      await editor.locator(".pricing-reference-settings-panel.is-wide").evaluate((panel) => Promise.all(panel.getAnimations().map((animation) => animation.finished)));
      const scrolls = () => editor.evaluate(() => {
        const at = document.querySelector("#qtStage");
        const place = (selector) => { const { x, y } = document.querySelector(selector).getBoundingClientRect(); return [x, y]; };
        return { area: [at.scrollTop, at.scrollLeft], rest: [document.querySelector("#pricingReferenceEditorBody").scrollTop, scrollX, scrollY,
          ...["#pricingReferenceModal h2, #pricingReferenceModal h3", "#settingsTemplatesTab", "#qtEditorFooter"].map(place)] };
      });
      // The area ends where the menu beside it ends, which can be below the window: its foot, with the sideways bar, is brought into view.
      const footInView = () => editor.evaluate(() => { document.querySelector("#qtStage").parentElement.scrollIntoView({ block: "end" }); });
      await footInView();
      let began = await scrolls();
      // The page area scrolled this way by that act, and everything around it stayed where it was.
      const movesOnlyTheArea = async (how, axis, act) => {
        const was = (await scrolls()).area[axis];
        await act();
        await editor.waitForFunction(({ axis: side, from }) => { const at = document.querySelector("#qtStage"); return Math.abs([at.scrollTop, at.scrollLeft][side] - from) > 20; },
          { axis, from: was }, { timeout: 5000 }).catch(() => assert.fail(`${how} does not scroll the page area`));
        assert.deepEqual((await scrolls()).rest, began.rest, `${how} moves more than the page area`);
      };
      const area = () => editor.evaluate(() => {
        const at = document.querySelector("#qtStage");
        const box = at.getBoundingClientRect();
        const body = document.querySelector("#pricingReferenceEditorBody").getBoundingClientRect();
        return { left: box.left, top: box.top, right: box.right, bottom: box.bottom, down: box.width - at.clientWidth - 2 * at.clientLeft, across: box.height - at.clientHeight - 2 * at.clientTop,
          thumbs: [at.clientHeight ** 2 / at.scrollHeight, at.clientWidth ** 2 / at.scrollWidth], inside: box.right <= body.right + 1 && box.bottom <= Math.min(body.bottom, innerHeight) + 1 };
      });
      // Takes a scroll bar by its handle, which lies at the bar's start, and pulls it along and back.
      const drag = async (axis, by) => {
        const now = await area();
        const start = 20 + now.thumbs[axis] / 2 - 10;
        const [x, y] = axis ? [now.left + start, now.bottom - now.across / 2] : [now.right - now.down / 2, now.top + start];
        await editor.mouse.move(x, y);
        await editor.mouse.down();
        await editor.mouse.move(x + (axis ? by : 0), y + (axis ? 0 : by), { steps: 6 });
      };
      const middle = async () => { const now = await area(); await editor.mouse.move((now.left + now.right) / 2, (now.top + now.bottom) / 2); };
      const toStart = () => editor.locator("#qtStage").evaluate((node) => { node.scrollTo({ top: 0, left: 0, behavior: "instant" }); });
      let seenArea = await area();
      assert.ok(seenArea.down >= 5 && seenArea.inside, `the page area has no up-down scroll bar of its own inside the Settings window: ${JSON.stringify(seenArea)}`);
      await middle();
      await movesOnlyTheArea("the wheel", 0, () => editor.mouse.wheel(0, 120));
      await toStart();
      await movesOnlyTheArea("its up-down scroll bar", 0, () => drag(0, 60));
      await editor.mouse.up();
      for (let i = 0; i < 12; i += 1) await editor.locator("#qtZoomIn").click();
      assert.equal(await editor.locator("#qtZoomValue").innerText(), "150%");
      await toStart();
      await footInView();
      began = await scrolls();
      seenArea = await area();
      assert.ok(seenArea.across >= 5 && seenArea.down >= 5 && seenArea.inside, `at 150% the page area has no sideways scroll bar of its own: ${JSON.stringify(seenArea)}`);
      await movesOnlyTheArea("its sideways scroll bar", 1, () => drag(1, 60));
      await editor.mouse.up();
      await toStart();
      await middle();
      await movesOnlyTheArea("the wheel sideways", 1, () => editor.mouse.wheel(120, 0));
      await editor.getByRole("button", { name: "Whole page", exact: true }).click();

      // Where each block stands, as the side panel says it, and that nothing is marked to fix.
      const stands = async (type, name) => {
        await editor.locator(`#qtPaperWrap [data-block-type="${type}"]`).filter({ hasText: name }).first().click();
        assert.equal(await editor.locator("#qtSide h5").innerText(), name);
        const row = editor.getByLabel("Starts at row", { exact: true });
        const { col, span, marked } = await editor.evaluate(() => ({ col: document.querySelector('#qtSide [aria-label="Starts at column"]').selectedOptions[0].textContent.trim(),
          span: Number(document.querySelector('#qtSide [aria-label="Spans (columns)"]').value), marked: document.querySelectorAll("#qtPaperWrap .has-problem").length }));
        return { row: await row.count() ? Number(await row.inputValue()) : null, col, span, marked, status: await editor.locator("#qtStatus").innerText() };
      };
      const READY = { marked: 0, status: "Ready to save" };
      assert.deepEqual(await stands("totals", "Totals"), { row: null, col: "D", span: 3, ...READY });
      await editor.keyboard.press("ArrowLeft");
      await stands("quote_details", "Project title");
      await editor.keyboard.press("ArrowRight");
      await editor.keyboard.press("ArrowDown");
      const asMoved = async (when) => {
        assert.deepEqual(await stands("totals", "Totals"), { row: null, col: "C", span: 3, ...READY }, `${when}: Totals`);
        assert.deepEqual(await stands("quote_details", "Project title"), { row: 19, col: "B", span: 3, ...READY }, `${when}: the title`);
        const date = await stands("quote_details", "Quote date");
        assert.deepEqual([date.row, date.col], [16, "A"], `${when}: the date`);
      };
      await asMoved("moved");
      await editor.locator("#qtSaveButton").click();
      await editor.locator("#qtListStatus").getByText('"Synthetic 7" is ready to tag to a pricing reference in Pricing Reference > Manage.').waitFor();
      await editor.getByRole("button", { name: "Edit Synthetic 7", exact: true }).click();
      await editor.locator("#qtEditorView").waitFor({ state: "visible" });
      await asMoved("opened again");
      const sample = editor.waitForEvent("download", { timeout: 60000 });
      await editor.locator("#qtPreviewExcel").click();
      const file = await sample;
      assert.equal(file.suggestedFilename(), "quote-template-preview.xlsx");
      await editor.locator("#qtFooterNote").getByText("The sample Excel file was downloaded.").waitFor();
      const saved = path.join(RUN, "moved-blocks.xlsx");
      await file.saveAs(saved);
      const { places } = JSON.parse(execFileSync(PYTHON, ["scripts/read_quote_files.py", "xlsx-cells", saved], { encoding: "utf8" }));
      const placed = (words) => Object.keys(places).filter((cell) => places[cell] === words);
      // 46037 is 15 January 2026, the sample quote's date, as Excel counts days.
      assert.deepEqual([placed("46037.0"), placed("Sample exhibition booth")], [["A16"], ["B19"]], "the Excel does not hold the date and the title where the editor shows them");
    } finally {
      await drawing.close();
    }
  }

  step("what the print would cut or print too small is named: free text at the top, a large total, the quote date; the template can still be saved");
  {
    await openTemplates(page);
    await page.getByRole("button", { name: "Edit Synthetic 8", exact: true }).click();
    await page.locator("#qtEditorView").waitFor({ state: "visible" });
    const side = page.locator("#qtSide");
    const noteIs = async (words) => assert.equal(await page.locator("#qtFooterNote").innerText(), words);
    await noteIs('The free text "Prices exclude the organiser fees and th..." is wider than its block and will be cut in print. Let the block span more columns or widen one of them.');
    assert.equal(await page.locator("#qtStatus").innerText(), "Ready to save");
    await shot(page, "free-text-cut", ".pricing-reference-settings-panel");
    const setSpan = async (columns) => {
      await side.getByLabel("Spans (columns)", { exact: true }).fill(columns);
      await side.getByLabel("Spans (columns)", { exact: true }).press("Tab");
    };
    await page.locator('#qtPaperWrap [data-block-type="free_text"]').filter({ hasText: "Prices exclude" }).click();
    await setSpan("6");
    await noteIs("Unsaved changes");
    await page.getByRole("button", { name: /^Quote date, columns/ }).click();
    await setSpan("1");
    const date = "The quote date would print smaller than 6 points in its block. Let it span more columns or widen column A. Unsaved changes";
    await noteIs(date);
    await side.getByRole("button", { name: "Done, show page style" }).click();
    await page.getByRole("button", { name: "Select column E" }).click();
    await side.getByLabel("Width", { exact: true }).fill("6.5");
    await side.getByLabel("Width", { exact: true }).press("Tab");
    await noteIs(`A total over a million would print smaller than 6 points in the Estimate column. Widen column E. ${date}`);
    await discard(page);
    await page.locator("#pricingReferenceCloseButton").click();
  }

  step("at the limit New template is off and the limit message shows; delete one");
  await page.locator("#settingsButton").click();
  await page.locator("#settingsTemplatesTab").click();
  await page.locator("#qtCounter").getByText("10 of 10 saved").waitFor();
  assert.ok(await page.locator("#qtLimitMessage").isVisible());
  assert.ok(await page.locator("#qtNewButton").isDisabled());
  assert.ok(await page.getByRole("button", { name: "Make a copy", exact: true }).isDisabled());
  await shot(page, "list-limit", ".pricing-reference-settings-panel");
  await page.getByRole("button", { name: "More actions for Synthetic 10" }).click();
  await page.getByRole("menuitem", { name: "Delete" }).click();
  await page.locator("#qtDeleteModal").waitFor({ state: "visible" });
  assert.equal(await page.locator("#qtDeleteTitle").innerText(), 'Delete "Synthetic 10"?');
  await shot(page, "delete-confirm");
  await page.locator("#qtDeleteConfirm").click();
  await page.locator("#qtListStatus").getByText("Deleted.").waitFor();
  assert.equal(await page.locator("#qtCounter").innerText(), "9 of 10 saved");
  assert.ok(await page.locator("#qtLimitMessage").isHidden());
  assert.ok(await page.locator("#qtNewButton").isEnabled());
  // Deleting the default: profiles that follow it move on without a note, so the dialog does not promise one.
  await page.getByRole("button", { name: "More actions for Standard copy" }).click();
  await page.getByRole("menuitem", { name: "Delete" }).click();
  assert.match(await page.locator("#qtDeleteDetail").innerText(),
    /^\d+ pricing references? uses? it\. (It|They) will switch to the workspace default \(Standard\)\. It is the workspace default, so Standard becomes the default\. Quotes already made keep their layout\.$/);
  await page.locator("#qtDeleteCancel").click();

  step("two templates saved under one name before the server refused that: each saves again as it is");
  const [first, second] = await page.evaluate(() => ["Synthetic 8", "Synthetic 9"].map((name) => quoteTemplatesSettings.savedTemplates().find((template) => template.name === name).id));
  sql("update sqag_quote_templates set name = 'SYNTHETIC 8' where template_id = ?", second);
  await page.locator("#settingsPricingTab").click();
  await openTemplates(page);
  await listReady(page);
  await page.getByRole("button", { name: "Edit SYNTHETIC 8", exact: true }).click();
  await page.locator("#qtSaveButton").click();
  await page.locator("#qtListStatus").getByText('"SYNTHETIC 8" is ready').waitFor();
  assert.deepEqual(await page.evaluate((ids) => ids.map((id) => quoteTemplatesSettings.template(id)).map(({ name, save_number }) => [name, save_number]), [first, second]),
    [["Synthetic 8", 1], ["SYNTHETIC 8", 2]]);

  step("the last free place is taken meanwhile: the draft stays, and Save works once a place is free");
  const answers = []; // the server's answer to each new template the page sends
  page.on("response", (response) => { if (response.request().method() === "POST" && response.url() === base + API) answers.push(response.status()); });
  const pressSave = async () => {
    const before = answers.length;
    await page.locator("#qtSaveButton").click();
    for (let n = 0; n < 40 && (answers.length === before || await page.evaluate(() => quoteTemplatesSettings.saveBusy)); n += 1) await page.waitForTimeout(50);
    return answers.slice(before);
  };
  await startChangedCopy(page, "No room");
  const took = (await otherAdmin("POST", API, { definition: { ...definition, name: "Took the place" } })).template;
  expectedFailures = [409];
  for (let n = 0; n < 2; n += 1) { // the second time the page's list says there is no room, but the server is still asked
    assert.deepEqual(await pressSave(), [409], "the server says whether there is room");
    await page.locator("#qtSaveError").getByText("You have 10 saved templates, the most a workspace can keep.").waitFor();
    await listReady(page);
    assert.equal(await page.locator("#qtNameInput").inputValue(), "No room");
    assert.deepEqual([await focusId(page), (await editorState(page)).editing], ["qtSaveButton", true]);
  }
  await otherAdmin("DELETE", `${API}/${took.id}?save_number=1`);
  assert.deepEqual(await pressSave(), [200], "with a place free the same draft is saved");
  await page.locator("#qtListStatus").getByText('"No room" is ready to tag to a pricing reference in Pricing Reference > Manage.').waitFor();
  assert.equal(await page.locator("#qtCounter").innerText(), "10 of 10 saved");

  step("the last free place is taken under the draft's own name: Save works once that template is deleted");
  const kept = await page.evaluate(() => quoteTemplatesSettings.savedTemplates().find((template) => template.name === "No room").id);
  await otherAdmin("DELETE", `${API}/${kept}?save_number=1`);
  await page.locator("#settingsPricingTab").click();
  await openTemplates(page);
  await listReady(page);
  await startChangedCopy(page, "Same name");
  const same = (await otherAdmin("POST", API, { definition: { ...definition, name: "Same name" } })).template;
  assert.deepEqual(await pressSave(), [409]);
  // The server's own refusal, which names the name and not the limit, shows where the page's own check does.
  await page.locator("#qtNameError").getByText("Another template already has this name.", { exact: true }).waitFor();
  assert.ok(await page.locator("#qtSaveError").isHidden(), "the name says it, not a second message");
  await listReady(page);
  assert.deepEqual([await focusId(page), await page.locator("#qtNameInput").inputValue(), (await editorState(page)).editing], ["qtNameInput", "Same name", true]);
  assert.deepEqual(await pressSave(), [], "a name that is taken is never sent");
  assert.equal(await page.locator("#qtNameError").innerText(), "Another template already has this name.");
  assert.deepEqual([await focusId(page), (await editorState(page)).editing], ["qtNameInput", true]);
  await otherAdmin("DELETE", `${API}/${same.id}?save_number=1`);
  // The list is read again first; until that is back nothing can be edited, left or saved a second time.
  await page.route(`**${API}`, async (route) => {
    if (route.request().method() === "GET") await new Promise((resolve) => setTimeout(resolve, 500));
    await route.fallback();
  });
  const reading = await page.evaluate(() => {
    document.querySelector("#qtSaveButton").click();
    quoteTemplatesSettings.saveEditor();
    document.querySelector("#qtCancelButton").click();
    return { inert: document.querySelector("#qtEditorView").inert, saveOff: document.querySelector("#qtSaveButton").disabled, editing: Boolean(quoteTemplatesSettings.editor) };
  });
  assert.deepEqual(reading, { inert: true, saveOff: true, editing: true });
  await page.locator("#qtListStatus").getByText('"Same name" is ready to tag to a pricing reference in Pricing Reference > Manage.').waitFor();
  await page.unroute(`**${API}`);
  assert.deepEqual(answers.slice(-2), [409, 200], "the name is free again, so the same draft is saved, once");
  assert.equal(await page.locator("#qtCounter").innerText(), "10 of 10 saved");
  expectedFailures = [];

  step("a workspace that may keep no templates: New template is off and the page says so");
  await page.route(`**${API}`, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    await route.fulfill({ response, json: { ...body, limit: 0, saved_count: 0, templates: body.templates.filter((item) => item.builtin), default_template_id: "standard" } });
  });
  await page.locator("#settingsPricingTab").click();
  await openTemplates(page);
  assert.equal(await page.locator("#qtCounter").innerText(), "0 of 0 saved");
  assert.ok(await page.locator("#qtNewButton").isDisabled());
  assert.ok(await page.getByRole("button", { name: "Make a copy", exact: true }).isDisabled());
  assert.ok(await page.locator("#qtLimitMessage").getByText("This workspace cannot keep saved templates.").isVisible());
  assert.ok(await page.locator("#qtEmpty").isHidden());
  await page.unroute(`**${API}`);
  await page.locator("#pricingReferenceCloseButton").click();

  step("operator: Settings is greyed out, Quote Company has no template control, and template routes are refused");
  const operatorContext = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await operatorContext.route("**/*", (route) => (new URL(route.request().url()).origin === base ? route.fallback() : route.abort("blockedbyclient")));
  const operator = await operatorContext.newPage();
  await operator.route("**/api/log", (route) => route.fulfill({ status: 204, body: "" }));
  await signIn(operator, base, ...OPERATOR);
  await operator.waitForFunction(() => typeof state !== "undefined" && !state.isBooting);
  assert.ok(await operator.locator("#settingsButton").isDisabled());
  await operator.evaluate(async () => { await loadProfiles(); renderPresetOptions(); });
  await operator.locator("#newQuoteButton").click();
  await operator.evaluate(() => setSidePanel("quote_company", { force: true }));
  await operator.locator("#quoteCompanyPanel").waitFor({ state: "visible" });
  assert.equal(await operator.locator("#quoteTemplateSelect").count(), 0);
  const operatorCall = (method, route, data) => operator.evaluate(async ([verb, url, body]) => {
    const response = await fetch(url, {
      method: verb, headers: { [state.csrfHeaderName]: state.csrfToken, ...(body ? { "Content-Type": "application/json" } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
    return response.status;
  }, [method, route, data]);
  assert.equal(await operatorCall("GET", API), 403, "an operator cannot list the templates");
  assert.equal(await operatorCall("POST", `/api/settings/pricing-references/synthetic-tag-a${TAG}`, { source: "company", quote_template_id: "standard" }), 403);
  assert.equal(await operatorCall("POST", `${API}/preview`, { definition, format: "xlsx" }), 403);
  assert.equal(await tagged("synthetic-tag-a"), "default", "the operator's refused tag changed nothing");

  step("a database without migration 013: the page loads, the template field is locked and Settings shows a logged support code");
  sql("drop table sqag_quote_templates");
  await page.reload();
  await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting);
  await page.evaluate(async () => { await loadProfiles(); renderPresetOptions(); });
  expectedFailures = [503];
  await openManage("company::synthetic-tag-a");
  assert.ok(await tagSelect.isDisabled());
  await tagStatus.getByText("Quote templates are not available on this server.").waitFor();
  assert.equal(await tagStatus.locator("span").textContent(), "Not available");
  assert.equal(await tagStatus.locator("p").innerText(), "Quotes use the Standard layout.");
  assert.equal(await tagStatus.getAttribute("class").then((value) => value.includes("is-warn")), true);
  await shot(page, "manage-template-unavailable", ".pricing-reference-settings-panel");
  await page.locator("#settingsTemplatesTab").click();
  await page.locator("#qtListError").waitFor({ state: "visible" });
  const listError = await page.locator("#qtListErrorText").innerText();
  assert.match(listError, /^Saved templates are not available on this server yet\. If it keeps happening, contact support with reference ERR-[0-9A-F]{8}\. Code: CAPACITY_UNAVAILABLE\.$/);
  assert.ok(serverLogHolds(supportCode(listError)), "the support code on the page is in the server log");
  await shot(page, "list-error", ".pricing-reference-settings-panel");
  assert.deepEqual(problems, [], "admin page problems");

  console.log(`PASS quote templates (screenshots in ${SHOTS})`);
} finally {
  await browser?.close();
  const ended = new Promise((resolve) => harness.once("exit", resolve));
  if (harness.exitCode === null) { harness.kill(); await ended; }
  // Windows ends the process without running its clean-up; everywhere else the database file must be gone.
  const left = process.platform === "win32" ? [] : databaseFiles();
  rmSync(RUN, { recursive: true, force: true, maxRetries: 5 });
  assert.deepEqual(left, [], "the stopped harness removed its database file");
}
