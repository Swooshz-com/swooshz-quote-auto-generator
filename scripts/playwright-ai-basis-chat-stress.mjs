import { spawn } from "node:child_process";
import fsSync from "node:fs";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { seedQuoteDraftFromTestFixture } from "./playwright-test-seeded-setup.mjs";

const root = fileURLToPath(new URL("..", import.meta.url));
const args = process.argv.slice(2);

function readArg(name, fallback = "") {
  const index = args.indexOf(name);
  if (index >= 0 && args[index + 1]) return args[index + 1];
  const prefix = `${name}=`;
  const inline = args.find((arg) => arg.startsWith(prefix));
  return inline ? inline.slice(prefix.length) : fallback;
}

const options = {
  screenshots: args.includes("--screenshots") || args.includes("--screenshot"),
  headed: args.includes("--headed"),
  keepServer: args.includes("--keep-server"),
  host: readArg("--host", "127.0.0.1"),
  port: Number(readArg("--port", process.env.PLAYWRIGHT_PORT || "8765")),
};

const baseUrl = `http://${options.host}:${options.port}`;
const outputDir = path.join(root, "_logs", "browser", "playwright-ai-basis-chat-stress");
const quoteDataRoot = path.join(root, "_tmp", "playwright-ai-basis-chat-quote-data");
const pricingReferenceRoot = path.join(quoteDataRoot, "pricing-references");
const syntheticPricingReferenceId = "synthetic-playwright-pricing";
const syntheticPricingCatalog = {
  schema_version: 1,
  currency: "SGD",
  items: [{
    category_order: 1,
    item_order: 1,
    section: "AV Equipment Rental Items",
    description: 'nos. 85" LED TV Monitor (With Speaker - Full HD)',
    unit_hint: "nos",
    sale_unit_price: 850,
    aliases: ["85 inch LED TV monitor"],
    match_terms: ["85 led tv monitor"],
    object_families: ["led_tv_monitor"],
  }],
};
const UNLISTED_ROWS = ["Painted booth structure and fascia from uploaded render images.", "150mm raised platform with needle punch carpet."];
const syntheticPricingReferenceDigest = "sha256:d429a361782955f5146ac941ea4e51c212103917b9f35d8bdfb1437a4ad4c788";

async function prepareSyntheticPricingReference() {
  const referenceDir = path.join(pricingReferenceRoot, syntheticPricingReferenceId);
  await fs.mkdir(referenceDir, { recursive: true });
  await fs.writeFile(
    path.join(referenceDir, "reference.json"),
    `${JSON.stringify({
      id: syntheticPricingReferenceId,
      label: "Synthetic Playwright Pricing",
      description: "Test-only authority-backed pricing reference.",
      source: "local",
      currency: "SGD",
      tax: { label: "GST", rate: 0.09 },
      pricing_catalog: "pricing-catalog.json",
    }, null, 2)}\n`,
    "utf8",
  );
  await fs.writeFile(
    path.join(referenceDir, "pricing-catalog.json"),
    `${JSON.stringify(syntheticPricingCatalog, null, 2)}\n`,
    "utf8",
  );
}

function pythonCommand() {
  if (process.env.PYTHON) return process.env.PYTHON;
  if (process.platform !== "win32") return "python3";
  const bundled = path.join(os.homedir(), ".cache", "codex-runtimes", "codex-primary-runtime", "dependencies", "python", "python.exe");
  if (fsSync.existsSync(bundled)) return bundled;
  return "python";
}

async function healthOk() {
  try {
    const response = await fetch(`${baseUrl}/api/health`, { signal: AbortSignal.timeout(1200) });
    return response.ok;
  } catch {
    return false;
  }
}

async function waitForHealth(timeoutMs = 15000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    if (await healthOk()) return true;
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  return false;
}

function startServer() {
  const server = spawn(
    pythonCommand(),
    ["webapp/server.py", "--host", options.host, "--port", String(options.port)],
    {
      cwd: root,
      env: {
        ...process.env,
        APP_MODE: "local",
        QUOTE_DATA_ROOT: quoteDataRoot,
        SQAG_LOCAL_PRICING_REFERENCES_ROOT: pricingReferenceRoot,
      },
      stdio: ["ignore", "pipe", "pipe"],
      windowsHide: true,
    },
  );
  const output = [];
  const collect = (chunk) => {
    output.push(String(chunk));
    if (output.join("").length > 8000) output.shift();
  };
  server.stdout.on("data", collect);
  server.stderr.on("data", collect);
  return { server, output };
}

async function stopServer(serverInfo) {
  if (!serverInfo || options.keepServer) return;
  if (serverInfo.server.killed) return;
  serverInfo.server.kill();
  await new Promise((resolve) => serverInfo.server.once("exit", resolve));
}

async function screenshot(page, name) {
  if (!options.screenshots) return "";
  await fs.mkdir(outputDir, { recursive: true });
  const filePath = path.join(outputDir, name);
  await page.screenshot({ path: filePath, fullPage: false });
  return filePath;
}

// Every physical line carries a quantity: the AI must predict one (owner rule 18 Nov 2026), and Confirm
// stays blocked while any line has none.
function quoteBasisSections(platformText = "100mm raised platform with needle punch carpet.", electricalTag = "Confirm") {
  return [
    {
      id: "surfaces",
      title: "Surfaces",
      lines: [
        { tag: "Include", text: UNLISTED_ROWS[0], quantity: 1, unit: "lot", confidence_pct: 90 },
      ],
    },
    {
      id: "platform",
      title: "Platform",
      lines: [
        { tag: "Confirm", text: platformText, quantity: 36, unit: "sqm", confidence_pct: 90 },
      ],
    },
    {
      id: "electrical",
      title: "Lighting and Electrical",
      lines: [
        { tag: electricalTag, text: "Standard 13A sockets and LED lighting only.", quantity: 1, unit: "lot", confidence_pct: 85 },
      ],
    },
    {
      id: "av-equipment-rental-items",
      title: "AV Equipment Rental Items",
      lines: [
        {
          tag: "Custom",
          text: "Custom - Large format LED video wall mounted on deep-blue feature wall.",
          quantity: 1,
          unit: "lot",
          confidence_pct: 78,
          custom_pricing: true,
          possible_pricing_matches: [
            {
              pricing_keyword: "av-equipment-rental-items-nos-85-led-tv-monitor-with-speaker-full-hd",
              description: 'nos. 85" LED TV Monitor (With Speaker - Full HD)',
              section: "AV Equipment Rental Items",
              unit: "nos",
            },
          ],
        },
      ],
    },
    {
      id: "graphics",
      title: "Graphics",
      lines: [
        { tag: "Custom", text: "Printed graphics pending manual pricing.", quantity: 1, unit: "lot", confidence_pct: 70, custom_pricing: true },
      ],
    },
  ];
}

function quoteBasisFromSections(sections) {
  return Object.fromEntries(sections.map((section) => [
    section.id,
    section.lines.map((line) => `${line.tag}: ${line.text}`).join("\n"),
  ]));
}

function targetOnlyBasisChatResult(payload, options = {}) {
  const chat = payload?.basis_chat;
  const sections = payload?.quote_basis_sections;
  const lineItems = payload?.line_items;
  const field = chat?.field;
  const lineIndex = chat?.line_index;
  const fail = (detail) => ({
    status: "failed",
    errors: [`Invalid target-only basis-chat fixture input: ${detail}`],
  });
  if (!Array.isArray(sections)) return fail("quote_basis_sections must be an array");
  if (!Array.isArray(lineItems)) return fail("line_items must be an array");
  if (typeof field !== "string" || field !== options.expectedField) {
    return fail(`expected selected section ${options.expectedField}, received ${String(field)}`);
  }
  if (typeof lineIndex !== "number" || !Number.isInteger(lineIndex) || lineIndex < 0) {
    return fail("line_index must be a non-negative integer");
  }
  const matches = sections.map((section, index) => ({ section, index })).filter(({ section }) => (
    section && typeof section === "object" && !Array.isArray(section) && section.id === field
  ));
  if (matches.length !== 1) return fail("selected section id must identify exactly one section");
  const selectedSection = matches[0].section;
  if (!Array.isArray(selectedSection.lines) || lineIndex >= selectedSection.lines.length) {
    return fail("selected line index is out of range");
  }
  const selectedLine = selectedSection.lines[lineIndex];
  if (!selectedLine || typeof selectedLine !== "object" || Array.isArray(selectedLine)) {
    return fail("selected line must be an object");
  }
  const assertion = chat.line;
  const taggedText = `${selectedLine.tag}: ${selectedLine.text}`;
  if (typeof assertion !== "string" || (assertion !== selectedLine.text && assertion !== taggedText)) {
    return fail("selected line assertion does not match the raw target");
  }

  const nextSections = structuredClone(sections);
  const nextTarget = nextSections[matches[0].index].lines[lineIndex];
  options.mutateTarget(nextTarget);
  return {
    status: "answered",
    type: "proposal",
    source: "playwright-mock",
    proposal: {
      message: options.message,
      quote_basis: quoteBasisFromSections(nextSections),
      quote_basis_sections: nextSections,
      line_items: structuredClone(lineItems),
    },
  };
}

function syntheticDraftProtocol(jobId) {
  if (!/^job-[A-Za-z0-9_-]{8,64}$/.test(jobId)) {
    throw new Error("Synthetic draft requires a valid requested job identity.");
  }
  return {
    generation_run_id: `run-playwright-${jobId.slice(4)}`,
    pricing_reference_basis: {
      currency: syntheticPricingCatalog.currency,
      source: "local",
      id: syntheticPricingReferenceId,
      digest: syntheticPricingReferenceDigest,
    },
  };
}

function draftResult(protocol) {
  const sections = quoteBasisSections();
  return {
    status: "drafted",
    source: "playwright-mock",
    generation_run_id: protocol.generation_run_id,
    pricing_reference_basis: protocol.pricing_reference_basis,
    quote_basis: quoteBasisFromSections(sections),
    quote_basis_sections: sections,
    line_items: [
      {
        section: "Floor Design",
        quantity: "36",
        unit: "sqm",
        description: "Needle punch carpet in colour",
        pricing_keyword: "",
        display_price: "Included",
        source_basis_line_id: "platform-1",
      },
    ],
    project: {
      booth_width: "6",
      booth_depth: "6",
      booth_size: "6m x 6m",
      dimension_source: "user",
    },
  };
}

function basisChatResult(payload) {
  const chat = payload?.basis_chat || {};
  const question = String(chat.question || "").toLowerCase();
  if (chat.scope === "line" && question.includes("150mm")) {
    if (String(chat.quantity || "") !== "36" || chat.unit !== "sqm" || chat.quantity_label !== "36 sqm") {
      return {
        status: "failed",
        errors: [`Selected line quantity was not included in basis chat payload: ${JSON.stringify(chat)}`],
      };
    }
    return targetOnlyBasisChatResult(payload, {
      expectedField: "platform",
      message: "Change the selected platform line to 150mm?",
      mutateTarget: (line) => {
        line.text = UNLISTED_ROWS[1];
      },
    });
  }
  // #430 R2: the AI's question back, and a reply the app could not use.
  if (chat.scope === "line" && question.includes("size not correct")) {
    return { status: "answered", type: "clarification", source: "playwright-mock", question: "What size should this line be?" };
  }
  if (chat.scope === "line" && question.includes("unusable reply")) {
    return {
      status: "failed",
      errors: ["The AI reply could not be used, so the line was not changed. Please say the change another way. To change the quantity, you can also click it on the line and type it. Reference: ERR-0A1B2C3D."],
      error_reference: "ERR-0A1B2C3D",
      failure_code: "basis_chat_reply_unusable",
    };
  }
  if (question.includes("what does")) {
    return {
      status: "answered",
      type: "answer",
      source: "playwright-mock",
      answer: "- **Meaning:** This basis line describes scope that needs operator review.",
    };
  }
  if (question.includes("include all lighting")) {
    return targetOnlyBasisChatResult(payload, {
      expectedField: "electrical",
      message: "Mark lighting and electrical as included?",
      mutateTarget: (line) => {
        line.tag = "Include";
      },
    });
  }
  return {
    status: "failed",
    errors: ["I could not understand that basis change. Please rephrase it."],
  };
}

async function installMockJobs(page) {
  const jobs = new Map();
  let counter = 0;

  await page.route("**/api/profiles", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        profiles: [{
          id: "synthetic-playwright-profile",
          label: "Synthetic Playwright Profile",
          description: "Test-only profile for the AI basis chat smoke.",
          default_pricing_reference: "synthetic-playwright-pricing",
          default_quote_detail_preset: "synthetic-playwright-default",
          quote_detail_presets: [{
            id: "synthetic-playwright-default",
            name: "Synthetic Playwright Quote Company",
            details: {
              company: {
                name: "Synthetic Playwright Quote Company Pte Ltd",
                header_details: "Synthetic Playwright Quote Company Pte Ltd\n1 Synthetic Way\nSingapore 000001",
                logo_data_url: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII=",
              },
              quote_text: {
                payment_terms: ["70% synthetic deposit upon confirmation."],
                cheque_payee: "Synthetic Playwright Quote Company Pte Ltd",
              },
              signature: {
                company_signatory: "Synthetic Signatory",
                company_title: "Synthetic Title",
                company_date_label: "Date:",
              },
            },
          }],
        }],
        pricing_references: [{
          id: "synthetic-playwright-pricing",
          label: "Synthetic Playwright Pricing",
          source: "local",
          currency: "SGD",
          tax: { label: "GST", rate: 0.09 },
          item_count: 1,
          schema_version: syntheticPricingCatalog.schema_version,
          items: syntheticPricingCatalog.items,
          digest_sha256: syntheticPricingReferenceDigest,
        }],
        default_profile_id: "synthetic-playwright-profile",
        default_pricing_reference_id: "synthetic-playwright-pricing",
        company_id: "default",
        workspace: {
          company: { id: "default", slug: "default", display_name: "Quote Generator Workspace" },
          workspace: { id: "default", slug: "default", display_name: "Quote Generator Workspace" },
          runtime_dependencies: {},
        },
      }),
    });
  });

  await page.route("**/api/jobs", async (route) => {
    if (route.request().method() !== "POST") {
      await route.fallback();
      return;
    }
    const body = JSON.parse(route.request().postData() || "{}");
    counter += 1;
    const jobId = body.job_id;
    const createdAt = new Date().toISOString();
    if (typeof jobId !== "string" || !jobId.startsWith("job-")) {
      await route.fulfill({ status: 400, contentType: "application/json", body: JSON.stringify({ status: "failed", errors: ["Missing requested job id"] }) });
      return;
    }
    const draftProtocol = body.type === "draft" ? syntheticDraftProtocol(jobId) : null;
    if (body.type === "draft") {
      jobs.set(jobId, { job_id: jobId, type: body.type, status: "completed", created_at: createdAt, updated_at: createdAt,
        generation_run_id: draftProtocol.generation_run_id, result: draftResult(draftProtocol) });
    } else if (body.type === "basis_chat") {
      const result = basisChatResult(body.payload || {});
      jobs.set(jobId, {
        job_id: jobId,
        type: body.type,
        status: result.status === "failed" ? "failed" : "completed",
        created_at: createdAt,
        updated_at: createdAt,
        result,
        errors: result.errors || [],
      });
    } else {
      jobs.set(jobId, { job_id: jobId, type: body.type, status: "failed", created_at: createdAt, updated_at: createdAt, errors: [`Unexpected job type: ${body.type}`] });
    }
    await route.fulfill({
      status: 202,
      contentType: "application/json",
      body: JSON.stringify({ status: "queued", job_id: jobId, type: body.type, created_at: createdAt, updated_at: createdAt,
        ...(draftProtocol ? { generation_run_id: draftProtocol.generation_run_id } : {}) }),
    });
  });

  await page.route("**/api/jobs/*", async (route) => {
    const jobId = route.request().url().split("/").pop();
    const now = new Date().toISOString();
    const job = jobs.get(jobId) || { job_id: jobId, type: "basis_chat", status: "failed", created_at: now, updated_at: now, errors: [`Unknown mocked job: ${jobId}`] };
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(job),
    });
  });
}

async function submitBasisChat(page, text) {
  await page.locator("#basisChatPrompt").fill(text);
  await page.locator("#basisChatSendButton").click();
}

function basisLineRow(page, text) {
  return page.locator(".basis-line-row", { hasText: text });
}

async function retagBasisLineAndWait(page, text, tag, expectedPill = tag) {
  const row = basisLineRow(page, text);
  await row.evaluate((element) => element.scrollIntoView({ block: "center", inline: "nearest" }));
  await row.locator(`[data-basis-tag="${tag}"]`).click();
  try {
    await basisLineRow(page, text).locator(".basis-line-pill", { hasText: expectedPill }).waitFor({ timeout: 15000 });
  } catch (error) {
    console.error(`Retag wait failed for ${JSON.stringify(text)} -> ${expectedPill}`);
    console.error(await basisLineRow(page, text).innerHTML().catch(() => "<row not found>"));
    throw error;
  }
}

async function main() {
  let serverInfo = null;
  await prepareSyntheticPricingReference();
  if (!(await healthOk())) {
    serverInfo = startServer();
    if (!(await waitForHealth())) {
      const serverOutput = serverInfo.output.join("").trim();
      await stopServer(serverInfo);
      throw new Error(`Could not start webapp at ${baseUrl}.${serverOutput ? `\n\n${serverOutput}` : ""}`);
    }
  }

  const browser = await chromium.launch({ headless: !options.headed });
  const page = await browser.newPage({ viewport: { width: 1365, height: 768 } });
  const consoleProblems = [];
  let expectedPreservedFailure = false;
  page.on("console", (message) => {
    if (message.type() === "error") {
      if (expectedPreservedFailure && message.text().includes("503")) return;
      const location = message.location();
      const source = location?.url ? ` (${location.url}:${location.lineNumber || 0})` : "";
      consoleProblems.push(`${message.type()}: ${message.text()}${source}`);
    }
  });
  page.on("pageerror", (error) => consoleProblems.push(`pageerror: ${error.message}`));
  // An analysis or a basis chat reply must not reload the whole quote list (#443).
  const quoteListLoads = [];
  page.on("request", (request) => {
    if (request.method() === "GET" && new URL(request.url()).pathname === "/api/quote-sessions") quoteListLoads.push(request.url());
  });

  try {
    await installMockJobs(page);
    await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
    await page.getByRole("heading", { name: "Swooshz Quote Generator" }).waitFor();
    await page.locator("#quoteDashboardPanel").waitFor({ state: "visible" });
    const emptyNewQuoteButton = page.locator("#dashboardEmptyNewQuoteButton:not([disabled])");
    if (await emptyNewQuoteButton.isVisible()) {
      await emptyNewQuoteButton.click();
    } else {
      await page.locator("#newQuoteButton:not([disabled])").waitFor({ timeout: 15000 });
      await page.locator("#newQuoteButton").click();
    }
    await page.locator("#imageIntake").waitFor({ state: "visible" });
    await seedQuoteDraftFromTestFixture(page);
    await page.locator("#sideNextButton", { hasText: "Start Analysis" }).click();
    await page.locator("#analysisConfirmModal:not([hidden])").waitFor({ timeout: 15000 });
    const quoteListLoadsBeforeAnalysis = quoteListLoads.length;
    await page.locator("#analysisConfirmStartButton").click();
    await page.locator("#quoteBasisPanel.is-active").waitFor({ timeout: 15000 });
    try {
      await page.locator('[data-revise-section="platform"]').first().waitFor({ timeout: 15000 });
    } catch (error) {
      const visibleText = (await page.locator("body").innerText().catch(() => "")).slice(-4000);
      throw new Error(`${error.message}\nConsole: ${consoleProblems.join("; ")}\nVisible UI: ${visibleText}`);
    }
    const possibleMatchText = "Large format LED video wall mounted on deep-blue feature wall.";
    const possibleMatchReference = 'nos. 85" LED TV Monitor (With Speaker - Full HD)';
    await basisLineRow(page, possibleMatchText).locator(".basis-line-possible-match", { hasText: possibleMatchReference }).waitFor({ timeout: 15000 });
    const basisShot = await screenshot(page, "ai-basis-chat-basis.png");

    const customGraphicsText = "Printed graphics pending manual pricing.";
    await retagBasisLineAndWait(page, customGraphicsText, "Exclude");
    // Each pricing-group block has its own controls; use the block that holds this line.
    const customGraphicsBlock = () => basisLineRow(page, customGraphicsText).locator("xpath=ancestor::div[contains(concat(' ', normalize-space(@class), ' '), ' basis-review-item ')][1]");
    await customGraphicsBlock().locator('[data-basis-section-action="Include"]').click();
    await basisLineRow(page, customGraphicsText).locator(".basis-line-pill", { hasText: "AI Proposal" }).waitFor({ timeout: 15000 });
    await customGraphicsBlock().locator('[data-basis-section-action="Exclude"]').click();
    await basisLineRow(page, customGraphicsText).locator(".basis-line-pill", { hasText: "Exclude" }).waitFor({ timeout: 15000 });
    await retagBasisLineAndWait(page, customGraphicsText, "Custom", "AI Proposal");

    await page.locator('[data-revise-section="platform"]').first().click();
    await page.locator("#basisChatOverlay:not([hidden])").waitFor({ timeout: 15000 });
    await page.locator(".basis-chat-selected-quantity", { hasText: "36 sqm" }).waitFor({ timeout: 15000 });
    await submitBasisChat(page, "change 100mm to 150mm");
    await page.locator("#basisChatProposal:not([hidden])").waitFor({ timeout: 15000 });
    await page.locator("#basisChatApplyButton:not([disabled])").click();
    await page.locator(".basis-line-text", { hasText: "150mm raised platform" }).waitFor({ timeout: 15000 });
    await page.locator("#basisChatOverlay").waitFor({ state: "hidden", timeout: 15000 });

    await basisLineRow(page, "Standard 13A sockets and LED lighting only.").locator("[data-revise-section]").click();
    await page.locator("#basisChatOverlay:not([hidden])").waitFor({ timeout: 15000 });
    await submitBasisChat(page, "what does this mean?");
    try {
      await page.locator("#basisChatMessages", { hasText: "This basis line describes scope" }).waitFor({ timeout: 15000 });
    } catch (error) {
      const messages = await page.locator("#basisChatMessages").innerText().catch(() => "");
      const blockReason = await page.evaluate(() => startAnalysisBlockReason());
      throw new Error(`${error.message}\nConsole: ${consoleProblems.join("; ")}\nMessages: ${messages}\nBlock: ${blockReason}`);
    }
    if (quoteListLoads.length !== quoteListLoadsBeforeAnalysis) {
      throw new Error(`The analysis or a basis chat reply reloaded the quote list ${quoteListLoads.length - quoteListLoadsBeforeAnalysis} time(s).`);
    }
    await submitBasisChat(page, "include all lighting and electrical lines");
    await page.locator("#basisChatProposal:not([hidden])", { hasText: "Mark lighting and electrical as included" }).waitFor({ timeout: 15000 });
    await page.locator("#basisChatKeepButton:not([disabled])").click();
    await page.locator("#basisChatMessages", { hasText: "Kept the current quote basis unchanged." }).waitFor({ timeout: 15000 });
    await submitBasisChat(page, "banana everything but also delete it");
    await page.locator("#basisChatMessages", { hasText: "Failed. Please try again." }).waitFor({ timeout: 15000 });
    await submitBasisChat(page, "size not correct");
    await page.locator("#basisChatMessages", { hasText: "What size should this line be?" }).waitFor({ timeout: 15000 });
    if (!(await page.locator("#basisChatProposal").isHidden()) || !(await page.locator("#basisChatApplyButton").isDisabled())) {
      throw new Error("A clarification question must not show a proposal or enable Apply.");
    }
    await submitBasisChat(page, "unusable reply");
    await page.locator("#basisChatMessages", {
      hasText: "The AI reply could not be used, so the line was not changed. Please say the change another way. To change the quantity, you can also click it on the line and type it. Reference: ERR-0A1B2C3D.",
    }).waitFor({ timeout: 15000 });
    if ((await page.locator("#basisChatPrompt").getAttribute("maxlength")) !== "1000") {
      throw new Error("The Re message box must stop at 1,000 characters.");
    }
    await page.evaluate(() => {
      const origin = currentBasisChatAuthority();
      const makeOperation = () => {
        const lineage = newBasisChatLineage();
        return canonicalBasisChatOperation({
          _operationVersion: BASIS_CHAT_OPERATION_VERSION,
          id: lineage.requestedJobId,
          type: "basis_chat",
          phase: "starting",
          startedAt: new Date().toISOString(),
          browserRecoveryScope: currentBrowserRecoveryScope(),
          text: "reversed completion proof",
          proposalOrigin: origin,
          lineage,
        });
      };
      const operationA = makeOperation();
      const tokenA = mintBasisChatRuntimeAuthority("running", origin, operationA.lineage);
      installBasisChatOwner("running", origin, operationA.lineage, tokenA);
      state.activeJob = operationA;
      state.basisChat.busyOwnerId = operationA.lineage.clientOperationId;
      bindBasisChatRuntimeOperation(tokenA, operationA);
      if (!setBasisChatBusy(true, tokenA)) throw new Error("Could not acquire basis-chat controls for A.");
      const operationB = makeOperation();
      const tokenB = mintBasisChatRuntimeAuthority("running", origin, operationB.lineage);
      installBasisChatOwner("running", origin, operationB.lineage, tokenB);
      state.activeJob = operationB;
      state.basisChat.busyOwnerId = operationB.lineage.clientOperationId;
      bindBasisChatRuntimeOperation(tokenB, operationB);
      if (!setBasisChatBusy(true, tokenB)) throw new Error("Could not acquire basis-chat controls for B.");
      if (basisChatOperationIsCurrent(operationA, tokenA)
        || completeBasisChatOwner(operationA.proposalOrigin, operationA.lineage, tokenA)
        || setBasisChatBusy(false, tokenA)
        || setBasisChatBusy(true, tokenA)
        || !basisChatOperationIsCurrent(operationB, tokenB)
        || state.basisChat.busyOwnerId !== operationB.lineage.clientOperationId) {
        throw new Error("Reversed A/B completion retained stale authority.");
      }
      if (!invalidateBasisChatAuthority(tokenB)) throw new Error("Could not revoke the current B authority.");
    });
    let releaseStalePost;
    let resolveStalePost;
    const stalePostReached = new Promise((resolve) => { resolveStalePost = resolve; });
    const stalePostRelease = new Promise((resolve) => { releaseStalePost = resolve; });
    const staleRoute = async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      const body = JSON.parse(route.request().postData() || "{}");
      if (body.type !== "basis_chat") {
        await route.fallback();
        return;
      }
      resolveStalePost();
      await stalePostRelease;
      await route.fallback();
    };
    await page.route("**/api/jobs", staleRoute);
    const assistantMessagesBeforeStale = await page.locator("#basisChatMessages .basis-chat-message.assistant").allTextContents();
    await submitBasisChat(page, "what does this mean?");
    await stalePostReached;
    await page.evaluate(() => invalidateBasisChatAuthority());
    releaseStalePost();
    await page.waitForTimeout(250);
    await page.unroute("**/api/jobs", staleRoute);
    const staleContinuationState = await page.evaluate(() => ({
      activeJob: state.activeJob,
      proposal: state.basisChat.proposal,
      owner: state.basisChat.authorityOwner,
      notice: state.basisChat.completionNotice,
      busyOwnerId: state.basisChat.busyOwnerId,
      isAnalysisRunning: state.isAnalysisRunning,
      assistantMessages: Array.from(elements.basisChatMessages.querySelectorAll(".basis-chat-message.assistant"), (item) => item.textContent || ""),
    }));
    if (staleContinuationState.activeJob || staleContinuationState.proposal || staleContinuationState.owner
      || staleContinuationState.notice || staleContinuationState.busyOwnerId || staleContinuationState.isAnalysisRunning
      || JSON.stringify(staleContinuationState.assistantMessages) !== JSON.stringify(assistantMessagesBeforeStale)) {
      throw new Error(`Stale basis continuation produced an effect: ${JSON.stringify(staleContinuationState)}`);
    }

    let resolvePreservedPost;
    const preservedPostReached = new Promise((resolve) => { resolvePreservedPost = resolve; });
    const preservedRoute = async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      const body = JSON.parse(route.request().postData() || "{}");
      if (body.type !== "basis_chat") {
        await route.fallback();
        return;
      }
      resolvePreservedPost();
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({ fetch_failed: true, page_unloading: true, errors: ["Synthetic page unload"] }),
      });
    };
    expectedPreservedFailure = true;
    await page.route("**/api/jobs", preservedRoute);
    const assistantMessagesBeforePreserved = await page.locator("#basisChatMessages .basis-chat-message.assistant:not([data-basis-chat-typing])").allTextContents();
    await submitBasisChat(page, "what does this mean?");
    await preservedPostReached;
    await page.waitForTimeout(250);
    const preservedState = await page.evaluate(() => ({
      activeJob: state.activeJob,
      owner: state.basisChat.authorityOwner,
      busyOwnerId: state.basisChat.busyOwnerId,
      isAnalysisRunning: state.isAnalysisRunning,
      hasTyping: Boolean(elements.basisChatMessages.querySelector("[data-basis-chat-typing]")),
      assistantMessages: Array.from(elements.basisChatMessages.querySelectorAll(".basis-chat-message.assistant:not([data-basis-chat-typing])"), (item) => item.textContent || ""),
    }));
    await page.unroute("**/api/jobs", preservedRoute);
    if (!preservedState.activeJob || preservedState.activeJob.type !== "basis_chat"
      || preservedState.owner?.status !== "running" || !preservedState.busyOwnerId
      || !preservedState.isAnalysisRunning || !preservedState.hasTyping
      || JSON.stringify(preservedState.assistantMessages) !== JSON.stringify(assistantMessagesBeforePreserved)) {
      throw new Error(`Preserved basis continuation lost ownership or displayed a fallback: ${JSON.stringify(preservedState)}`);
    }
    await page.evaluate(() => invalidateBasisChatAuthority());
    expectedPreservedFailure = false;
    const chatShot = await screenshot(page, "ai-basis-chat-stress.png");

    await page.locator("#basisChatCloseButton").click();
    await page.locator("#basisChatOverlay").waitFor({ state: "hidden", timeout: 15000 });
    await basisLineRow(page, possibleMatchText).locator(".basis-line-possible-match", { hasText: possibleMatchReference }).click();
    await basisLineRow(page, possibleMatchText).locator(".basis-line-pill", { hasText: "Include" }).waitFor({ timeout: 15000 });
    await basisLineRow(page, possibleMatchText).locator(".basis-line-catalog-reference", { hasText: possibleMatchReference }).waitFor({ timeout: 15000 });
    const remainingPossibleMatchButtons = await basisLineRow(page, possibleMatchText).locator(".basis-line-possible-match").count();
    if (remainingPossibleMatchButtons !== 0) {
      throw new Error("Possible pricing match button remained after selecting the pricing reference candidate.");
    }
    for (let remaining = await page.locator(".basis-line-row.basis-line-confirm").count(); remaining > 0;) {
      await page.locator(".basis-line-row.basis-line-confirm [data-basis-tag=\"Include\"]").first().click();
      remaining = await page.locator(".basis-line-row.basis-line-confirm").count();
    }
    await page.locator("#sideNextButton:not(.is-disabled)").waitFor({ timeout: 15000 });
    await page.locator("#sideNextButton").click();
    await page.locator("#customerDetailsPanel.is-active").waitFor({ timeout: 15000 });
    if (!(await page.locator("#showName").inputValue()).trim()) {
      await page.locator("#showName").fill("Synthetic Expo");
    }
    await page.locator("#sideNextButton", { hasText: "Next: Quote Company" }).click();
    await page.locator("#quoteCompanyPanel.is-active").waitFor({ timeout: 15000 });
    await page.waitForFunction(() => customerStepCheckpointIsCurrent(), null, { timeout: 15000 });
    await page.locator("#sideNextButton", { hasText: "Next: Output" }).click();
    await page.locator("#outputSidePanel.is-active").waitFor({ timeout: 15000 });
    const quotedPriceSelector = '.output-unit-price-cell[data-output-edit-field="unit_price_override"][data-output-denomination="quote"]';
    const pendingUnitPriceCells = page.locator('#pricingMatchesBody ' + quotedPriceSelector, { hasText: "???" });
    await pendingUnitPriceCells.first().waitFor({ timeout: 15000 });
    // Two rows that are no item of the pricing reference, by their words: where a row stands is the reference's order.
    const outputIncludedRows = await pendingUnitPriceCells.evaluateAll((cells, words) => words.flatMap((text) => cells.map((cell) => cell.getAttribute("data-output-row"))
      .filter((index) => state.outputRows[Number(index)].description === text)), UNLISTED_ROWS);
    if (outputIncludedRows.length !== 2 || new Set(outputIncludedRows).size !== 2) throw new Error("Expected two distinct pending quoted-price rows for sequential Included actions.");
    const beforeIncluded = await page.evaluate((indices) => {
      return indices.map((index) => {
        const row = state.outputRows[Number(index)];
        return { id: row.source_basis_line_id, description: row.description, section: row.section, quantity: row.quantity, unit: row.unit, keyword: row.pricing_keyword, baseline: outputCatalogueBaseline(row) };
      });
    }, outputIncludedRows);
    // These unresolved rows have no catalogue match; a numeric LEFT price would invent provenance.
    if (beforeIncluded.some((row) => row.baseline !== null || row.keyword) || new Set(beforeIncluded.map(row => JSON.stringify(row))).size !== 2) throw new Error("Sequential unresolved fixture unexpectedly acquired catalogue provenance: " + JSON.stringify(beforeIncluded));
    const readIncluded = (index) => page.evaluate(({ index, indices }) => {
      const row = state.outputRows[Number(index)];
      const tr = document.querySelector('#pricingMatchesBody tr[data-output-row="' + index + '"]');
      const left = tr?.querySelector('.output-unit-price-cell:not([data-output-edit-field])');
      const right = tr?.querySelector('.output-unit-price-cell[data-output-edit-field="unit_price_override"][data-output-denomination="quote"]');
      return { id: row?.source_basis_line_id, description: row?.description, keyword: row?.pricing_keyword,
        section: row?.section, quantity: row?.quantity, unit: row?.unit,
        prices: tr?.querySelectorAll('.output-unit-price-cell').length,
        left: left?.querySelector('.output-cell-text')?.textContent?.trim(),
        leftReadOnly: !!left && !left.hasAttribute('tabindex') && !left.querySelector('[data-output-editor-field]'),
        right: right?.querySelector('.output-cell-text')?.textContent?.trim(),
        closed: !!right && !right.querySelector('[data-output-editor-field]'),
        raw: row?.pricing_authority, trusted: row && outputPriceAuthority(row), amount: row?.amount,
        amountText: tr?.querySelector('.amount-cell')?.textContent?.trim() };
    }, { index, indices: outputIncludedRows });
    const requireIncluded = (actual, expected) => {
      if (actual.prices !== 2 || !actual.leftReadOnly || actual.left !== "Unavailable"
        || actual.right !== "Included" || !actual.closed
        || actual.id !== expected.id || actual.description !== expected.description || actual.keyword !== expected.keyword
        || actual.section !== expected.section || actual.quantity !== expected.quantity || actual.unit !== expected.unit
        || actual.raw?.variant !== "included" || actual.raw.price !== 0
        || actual.trusted?.variant !== "included" || actual.trusted.price !== 0 || actual.amount !== 0
        || actual.amountText !== "Included") {
        throw new Error("Sequential Included lost RIGHT authority, numeric zero, LEFT provenance or row identity: " + JSON.stringify(actual));
      }
    };
    for (const [position, index] of outputIncludedRows.entries()) {
      const tr = page.locator('#pricingMatchesBody tr[data-output-row="' + index + '"]');
      const left = tr.locator('.output-unit-price-cell:not([data-output-edit-field])');
      const right = tr.locator(quotedPriceSelector);
      const beforeInspection = await page.evaluate(() => JSON.stringify({ rows: state.outputRows, revision: state.outputRevision }));
      await left.locator('.output-cell-text').click();
      if (await page.locator('[data-output-editor-field="unit_price_override"]').count() !== 0
        || await page.evaluate(() => JSON.stringify({ rows: state.outputRows, revision: state.outputRevision })) !== beforeInspection) throw new Error("LEFT inspection edited commercial state.");
      await right.locator('.output-cell-text').click();
      const restore = right.locator('[data-output-reference-action]');
      if (!await restore.isDisabled()) throw new Error("Unavailable catalogue restoration must be disabled.");
      // A dispatched click must also fail closed at the production handler, beyond native disabled UI.
      await restore.dispatchEvent('click');
      if (await page.evaluate(() => JSON.stringify({ rows: state.outputRows, revision: state.outputRevision })) !== beforeInspection) throw new Error("Unavailable catalogue restoration changed commercial state.");
      await right.locator('.output-unit-price-editor .output-included-button').click();
      for (const completed of outputIncludedRows.slice(0, position + 1)) requireIncluded(await readIncluded(completed), beforeIncluded[outputIncludedRows.indexOf(completed)]);
    }
    const validIncluded = await readIncluded(outputIncludedRows[0]);
    const negatives = [
      { right: "Unavailable" }, { left: "Included" }, { leftReadOnly: false }, { closed: false }, { quantity: 999 },
      { id: "different-row" }, { raw: { variant: "included", price: 1 } }, { trusted: null }, { amount: "0" },
      ...["", "???", "1.00"].map((amountText) => ({ amountText })),
    ];
    for (const negative of negatives) {
      let rejected = false;
      try { requireIncluded({ ...validIncluded, ...negative }, beforeIncluded[0]); } catch { rejected = true; }
      if (!rejected) throw new Error("Included assertion accepted invalid control: " + JSON.stringify(negative));
    }
    const outputShot = await screenshot(page, "ai-output-included-overlay.png");

    const bodyText = await page.locator("body").innerText();
    for (const forbidden of ["Traceback", "Request body must be valid JSON", "OpenAI chat returned invalid JSON"]) {
      if (bodyText.includes(forbidden)) throw new Error(`Raw internal error leaked to UI: ${forbidden}`);
    }
    for (const spendText of ["AI spend", "Analysis / Re-Analyse"]) {
      if (bodyText.includes(spendText)) throw new Error(`AI spend shown on the Output step: ${spendText}`);
    }
    if (consoleProblems.length) {
      const serverOutput = serverInfo?.output?.join("")?.trim();
      throw new Error(`Console errors detected: ${consoleProblems.join("; ")}${serverOutput ? `\n\nServer output:\n${serverOutput}` : ""}`);
    }

    console.log(JSON.stringify({
      status: "ok",
      url: page.url(),
      screenshots: [basisShot, chatShot, outputShot].filter(Boolean),
      consoleProblems,
    }, null, 2));
  } finally {
    await browser.close();
    await stopServer(serverInfo);
    if (!options.keepServer) await fs.rm(quoteDataRoot, { recursive: true, force: true });
  }
}

main().catch((error) => {
  console.error(error.message || error);
  process.exitCode = 1;
});
