import { spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { createServer } from "node:http";
import fsSync from "node:fs";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual } from "node:util";
import { deflateSync } from "node:zlib";
import { chromium } from "playwright";
import { SyntheticBrowserBoundary, freshBrowserRun } from "./synthetic-browser-boundary.mjs";
import { TEST_REFERENCE_FILE_NAME, seedQuoteDraftFromTestFixture } from "./playwright-test-seeded-setup.mjs";
import { verifyOwnerUatChecks } from "./playwright-owner-uat-checks.mjs";
import { plantBrowserCopy } from "./lib/browser-copy.mjs";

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
  g3Pricing: args.includes("--g3-pricing"),
  host: readArg("--host", "127.0.0.1"),
  port: Number(readArg("--port", process.env.PLAYWRIGHT_PORT || "8765")),
};

let baseUrl = `http://${options.host}:${options.port}`;
const outputDir = path.join(root, "_logs", "browser", "playwright-smoke");
const quoteDataRoot = path.join(root, "_tmp", "playwright-quote-data");

function g3SyntheticPngDataUrl() {
  const crc32 = (bytes) => {
    let crc = 0xffffffff;
    for (const byte of bytes) {
      crc ^= byte;
      for (let bit = 0; bit < 8; bit += 1) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
    }
    return (crc ^ 0xffffffff) >>> 0;
  };
  const chunk = (type, data) => {
    const typeBytes = Buffer.from(type, "ascii");
    const contents = Buffer.concat([typeBytes, data]);
    const encoded = Buffer.alloc(12 + data.length);
    encoded.writeUInt32BE(data.length, 0);
    contents.copy(encoded, 4);
    encoded.writeUInt32BE(crc32(contents), 8 + data.length);
    return encoded;
  };
  const header = Buffer.alloc(13);
  header.writeUInt32BE(1, 0);
  header.writeUInt32BE(1, 4);
  header[8] = 8;
  header[9] = 2;
  const png = Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk("IHDR", header),
    chunk("IDAT", deflateSync(Buffer.from([0, 255, 255, 255]))),
    chunk("IEND", Buffer.alloc(0)),
  ]);
  return `data:image/png;base64,${png.toString("base64")}`;
}

const G3_SYNTHETIC_PNG_DATA_URL = g3SyntheticPngDataUrl();
const G3_SYNTHETIC_PNG_SIZE = Buffer.from(G3_SYNTHETIC_PNG_DATA_URL.split(",", 2)[1], "base64").length;

function stableJson(value) {
  if (Array.isArray(value)) return value.map(stableJson);
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.keys(value).sort().map((key) => [key, stableJson(value[key])]));
  }
  return value;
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

async function waitForHealth(timeoutMs = 15000, child = null) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    if (child && (child.exitCode !== null || child.signalCode !== null)) return false;
    if (await healthOk()) return true;
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  return false;
}

function g3MockProviderBootstrap() {
  return String.raw`
from webapp import server

def g3_mock_provider(payload, api_key, auth_session=None, *, draft_configuration):
    if not isinstance(draft_configuration, server.OpenAIDraftConfiguration):
        raise RuntimeError("Synthetic provider requires captured draft configuration.")
    if draft_configuration.analysis_mode != server.draft_analysis_mode(payload):
        raise RuntimeError("Synthetic provider draft mode mismatch.")
    if not (server.valid_openai_model_identifier(draft_configuration.model) and server.valid_openai_reasoning_effort(draft_configuration.reasoning_effort)):
        raise RuntimeError("Synthetic provider draft configuration is malformed.")
    authority = server.exact_pricing_reference_authority(payload, auth_session=auth_session)
    if not authority.get("ok"):
        raise RuntimeError("Synthetic provider requires a resolved pricing reference.")
    lookup = server.pricing_catalog_runtime_lookup_for_payload(
        payload, server.profile_id_from_payload(payload), auth_session=auth_session
    )
    catalog_items = []
    seen = set()
    for item in lookup.values():
        item_id = server.clean_text(item.get("id")) if isinstance(item, dict) else ""
        if item_id and item_id not in seen:
            seen.add(item_id)
            catalog_items.append(item)
    if len(catalog_items) < 4:
        raise RuntimeError("Synthetic provider needs four authoritative catalogue rows.")
    rows = []
    basis_lines = []
    for index in range(8):
        catalog_item = catalog_items[index] if index < 4 else None
        row = {
            "section": catalog_item.get("section") if catalog_item else "Custom",
            "source_basis_line_id": "mock-provider-row-" + str(index + 1),
            "quantity": 2,
            "unit": server.clean_text(catalog_item.get("unit_hint")) if catalog_item else "nos",
            "description": server.clean_text(catalog_item.get("description")) if catalog_item else "Synthetic bespoke unpriced item " + str(index + 1),
            "pricing_keyword": server.clean_text(catalog_item.get("id")) if catalog_item else "synthetic-nonexistent-selector-" + str(index + 1),
            "price_mode": "Priced",
            "status": "matched",
            "unit_price_override": 987654.32,
            "effective_unit_price": 987654.32,
            "catalog_unit_price": 987654.32,
            "pricing_basis_amount": 1975308.64,
            "pricing_reference_source": "company",
            "pricing_reference_id": "forged-reference",
            "pricing_basis_digest": "sha256:" + ("0" * 64),
            "pricing_basis_currency": "USD",
        }
        if index == 0:
            row["pricing_authority"] = {
                "schema": server.PRICING_AUTHORITY_SCHEMA,
                "version": server.PRICING_AUTHORITY_VERSION,
                "variant": "catalog",
                "context": server.pricing_authority_context(row),
                "currency": "USD",
                "price": 987654.32,
                "catalog_source": "company",
                "catalog_digest": "sha256:" + ("0" * 64),
                "catalog_item_id": server.clean_text(catalog_item.get("id")),
            }
        elif index == 1:
            row["pricing_authority"] = server.build_pricing_authority("historical", row)
        elif index == 2:
            row["pricing_authority"] = {"variant": "none"}
        rows.append(row)
        basis_lines.append({
            "id": row["source_basis_line_id"],
            "tag": "Confirm",
            "text": row["description"],
            "quantity": row["quantity"],
            "unit": row["unit"],
            "pricing_keyword": row["pricing_keyword"],
            "confidence_pct": 95,
        })
    parsed = {
        "analysis_findings": [],
        "blocking_clarification_questions": [],
        "quote_basis_sections": [{"id": "synthetic-booth-scope", "title": "Synthetic Booth Scope", "lines": basis_lines}],
        "line_items": rows,
    }
    return server.normalize_ai_draft(parsed, payload, require_confidence=True, auth_session=auth_session)

from tests.g3_gateway_fixture import G3GatewayFixture
server.request_openai_quote_basis = g3_mock_provider
# Only source-backed synthetic pricing metadata is admitted; external access and
# every unexpected gateway operation remain fixture failures.
with G3GatewayFixture():
    raise SystemExit(server.main())
`;
}

function startServer({ mockProvider = false, dataRoot = quoteDataRoot, logRoot } = {}) {
  if (mockProvider && !logRoot) throw new Error("Synthetic G3 server requires an owned log directory.");
  const serverArgs = mockProvider
    ? ["-c", g3MockProviderBootstrap(), "--host", options.host, "--port", String(options.port)]
    : ["webapp/server.py", "--host", options.host, "--port", String(options.port)];
  const runtimeEnv = mockProvider
    ? isolatedLoadedAppEnvironment(dataRoot, {
        OPENROUTER_API_KEY: "synthetic-playwright-provider-key",
        QUOTE_DATA_ROOT: dataRoot,
        SQAG_LOCAL_PRICING_REFERENCES_ROOT: path.join(dataRoot, "pricing-references"),
        QUOTE_LOG_ROOT: logRoot,
      })
    : {
        ...process.env,
        APP_MODE: "local",
        QUOTE_DATA_ROOT: process.env.QUOTE_DATA_ROOT || dataRoot,
        SQAG_LOCAL_PRICING_REFERENCES_ROOT: path.join(dataRoot, "pricing-references"),
      };
  runtimeEnv.SQAG_QUOTE_API_SERVICE_ENABLED = "false";
  runtimeEnv.SQAG_QUOTE_API_STAFF_TRANSPORT_ENABLED = "false";
  const server = spawn(
    pythonCommand(),
    serverArgs,
    {
      cwd: root,
      env: runtimeEnv,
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

async function unusedLoopbackPort() {
  const probe = createServer();
  await new Promise((resolve, reject) => {
    probe.once("error", reject);
    probe.listen(0, options.host, resolve);
  });
  const address = probe.address();
  const port = address && typeof address === "object" ? address.port : 0;
  await new Promise((resolve, reject) => probe.close((error) => error ? reject(error) : resolve()));
  if (!port) throw new Error("Could not reserve an isolated Playwright port.");
  return port;
}

async function stopServer(serverInfo) {
  if (!serverInfo || options.keepServer) return;
  const child = serverInfo.server;
  if (child.exitCode !== null || child.signalCode !== null) return;
  await new Promise((resolve, reject) => {
    child.once("exit", resolve);
    child.once("error", reject);
    if (!child.killed) child.kill();
  });
}

async function screenshot(page, name) {
  if (!options.screenshots) return "";
  await fs.mkdir(outputDir, { recursive: true });
  const filePath = path.join(outputDir, name);
  await page.screenshot({ path: filePath, fullPage: false });
  return filePath;
}

async function expectQuoteSessionDeleteButtonFocused(page) {
  await page.waitForFunction(() => document.activeElement?.id === "confirmQuoteSessionDeleteButton", null, { timeout: 15000 });
}

async function expectTopbarPrimaryAction(page, expectedAction) {
  const dashboardVisible = await page.locator("#backToDashboardButton").isVisible();
  const newQuoteVisible = await page.locator("#newQuoteButton").isVisible();
  const settingsVisible = await page.locator("#settingsButton").isVisible();
  if (!settingsVisible) {
    throw new Error("Settings topbar action should stay visible.");
  }
  if (expectedAction === "dashboard" && (!dashboardVisible || newQuoteVisible)) {
    throw new Error(`Expected Dashboard-only topbar action, found ${JSON.stringify({ dashboardVisible, newQuoteVisible })}.`);
  }
  if (expectedAction === "new-quote" && (!newQuoteVisible || dashboardVisible)) {
    throw new Error(`Expected New Quote-only topbar action, found ${JSON.stringify({ dashboardVisible, newQuoteVisible })}.`);
  }
}

async function dashboardPanelActionMetrics(page, label) {
  await page.locator("#dashboardSelectedSessionPanel").scrollIntoViewIfNeeded();
  const panelBox = await page.locator("#dashboardSelectedSessionPanel").boundingBox();
  const actionBox = await page.locator("#dashboardSelectedSessionPanel .dashboard-selected-actions").boundingBox();
  const firstActionBox = await page.locator("#dashboardSelectedSessionPanel .dashboard-selected-actions button, #dashboardSelectedSessionPanel .dashboard-selected-actions a").first().boundingBox();
  const actionPositions = await page.locator("#dashboardSelectedSessionPanel").evaluate((panel) => {
    const panelRect = panel.getBoundingClientRect();
    const actions = panel.querySelector(".dashboard-selected-actions");
    const actionRect = actions?.getBoundingClientRect();
    const modifyButton = actions?.querySelector('[data-dashboard-panel-action="modify-session"]');
    const deleteButton = actions?.querySelector('[data-dashboard-panel-action="delete-session"], [data-dashboard-panel-action="delete-selected"]');
    const clearButton = actions?.querySelector('[data-dashboard-panel-action="clear-selection"]');
    const modifyRect = modifyButton?.getBoundingClientRect();
    const deleteRect = deleteButton?.getBoundingClientRect();
    const clearRect = clearButton?.getBoundingClientRect();
    return {
      actionX: actionRect ? Math.round(actionRect.x - panelRect.x) : null,
      actionWidth: actionRect ? Math.round(actionRect.width) : null,
      actionTop: actionRect ? Math.round(actionRect.y - panelRect.y) : null,
      modifyTop: modifyRect ? Math.round(modifyRect.y - panelRect.y) : null,
      modifyHeight: modifyRect ? Math.round(modifyRect.height) : null,
      deleteTop: deleteRect ? Math.round(deleteRect.y - panelRect.y) : null,
      deleteHeight: deleteRect ? Math.round(deleteRect.height) : null,
      clearTop: clearRect ? Math.round(clearRect.y - panelRect.y) : null,
      clearHeight: clearRect ? Math.round(clearRect.height) : null,
    };
  });
  if (!panelBox || !actionBox || !firstActionBox) {
    throw new Error(`Dashboard ${label} action footer was not measurable.`);
  }
  if (actionPositions.deleteTop === null || actionPositions.clearTop === null) {
    throw new Error(`Dashboard ${label} shared delete/clear actions were not measurable.`);
  }
  const deleteClearGap = actionPositions.clearTop - actionPositions.deleteTop;
  if (deleteClearGap < 38 || deleteClearGap > 54) {
    throw new Error(`Dashboard ${label} delete/clear spacing is unexpected: ${deleteClearGap}px.`);
  }
  const modifyDeleteGap = actionPositions.modifyTop === null ? null : actionPositions.deleteTop - actionPositions.modifyTop;
  const deleteClearActualGap = actionPositions.deleteHeight === null
    ? null
    : actionPositions.clearTop - (actionPositions.deleteTop + actionPositions.deleteHeight);
  const modifyDeleteActualGap = actionPositions.modifyHeight === null
    ? null
    : actionPositions.deleteTop - (actionPositions.modifyTop + actionPositions.modifyHeight);
  if (modifyDeleteActualGap !== null && deleteClearActualGap !== null && Math.abs(modifyDeleteActualGap - deleteClearActualGap) > 4) {
    throw new Error(`Dashboard ${label} modify/delete gap differs from delete/clear gap: ${modifyDeleteActualGap}px vs ${deleteClearActualGap}px.`);
  }
  const bottomGap = Math.round((panelBox.y + panelBox.height) - (actionBox.y + actionBox.height));
  if (bottomGap < 8 || bottomGap > 36) {
    throw new Error(`Dashboard ${label} action footer is not bottom anchored: ${bottomGap}px gap.`);
  }
  return {
    bottomGap,
    actionViewportTop: Math.round(actionBox.y),
    firstActionTop: Math.round(firstActionBox.y),
    deleteClearGap,
    modifyDeleteGap,
    deleteClearActualGap,
    modifyDeleteActualGap,
    ...actionPositions,
  };
}

async function verifyMobileHeaderOrder(page) {
  await page.setViewportSize({ width: 520, height: 720 });
  const metrics = await page.evaluate(() => {
    const visibleRect = (selector) => {
      const element = document.querySelector(selector);
      if (!element || element.hidden) return null;
      const style = window.getComputedStyle(element);
      if (style.display === "none" || style.visibility === "hidden") return null;
      const rect = element.getBoundingClientRect();
      if (!rect.width || !rect.height) return null;
      return {
        top: Math.round(rect.top),
        bottom: Math.round(rect.bottom),
        left: Math.round(rect.left),
        width: Math.round(rect.width),
        text: element.textContent?.trim() || "",
      };
    };
    return {
      auth: visibleRect("#topbarAuthState"),
      dashboard: visibleRect("#backToDashboardButton"),
      pricing: visibleRect("#settingsButton"),
      privacy: visibleRect(".topbar-privacy-link"),
    };
  });
  if (!metrics.dashboard || !metrics.pricing || !metrics.privacy) {
    throw new Error(`Mobile header actions were not measurable: ${JSON.stringify(metrics)}.`);
  }
  const actionTop = Math.min(metrics.dashboard.top, metrics.pricing.top);
  const actionBottom = Math.max(metrics.dashboard.bottom, metrics.pricing.bottom);
  if (metrics.auth && metrics.auth.bottom > actionTop + 4) {
    throw new Error(`Mobile auth status should appear before dashboard/pricing actions: ${JSON.stringify(metrics)}.`);
  }
  if (actionBottom > metrics.privacy.top + 4) {
    throw new Error(`Mobile Privacy Notice should appear below dashboard/pricing actions: ${JSON.stringify(metrics)}.`);
  }
  if (metrics.dashboard.width < 120 || metrics.pricing.width < 120) {
    throw new Error(`Mobile dashboard/pricing actions should remain prominent: ${JSON.stringify(metrics)}.`);
  }
}

async function verifyMobileBasisLegendAndOutputCards(page) {

    // Reload recovery honours the saved Customer checkpoint. Establish it through
    // the normal save action before injecting the component's Output rows.
    await seedQuoteDraftFromTestFixture(page);
    await page.locator("#sideNextButton", { hasText: "Next: Customer" }).click();
    await page.locator("#customerDetailsPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#sideNextButton", { hasText: "Next: Quote Company" }).click();
    await page.locator("#quoteCompanyPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
    await page.waitForFunction(() => customerStepCheckpointIsCurrent(), null, { timeout: 15000 });

  await page.setViewportSize({ width: 520, height: 720 });
  await page.evaluate(() => {
    selectPricingReferenceOptionValue(firstPricingReferenceOptionValue());
    state.quoteBasis = {};
    state.quoteBasisSections = [{
      id: "graphics",
      title: "Graphics",
      lines: [
        { tag: "Include", text: "Printed wall graphics", confidence: 92, quantity: 12, unit: "sqm" },
        { tag: "Confirm", text: "Confirm counter finish", confidence: 71, quantity: 1, unit: "lot" },
        { tag: "Custom", text: "AI proposed curved counter", confidence: 88, custom_confirmed: true, quantity: 1, unit: "set" },
        { tag: "Exclude", text: "Exclude back-room storage", confidence: 93, quantity: 1, unit: "lot" },
      ],
    }];
    state.aiFailed = false;
    state.draftSource = "edited";
    updateQuoteBasisCard("edited");
    setSidePanel("basis", { force: true });
  });
  await page.locator(".basis-tag-legend").waitFor({ state: "visible", timeout: 15000 });
  const basisLineCounts = await page.locator("#basisReviewSurface .quote-basis-source .pricing-reference-line-count").evaluateAll((items) => (
    items.map((item) => (item.textContent || "").replace(/\s+/g, " ").trim())
  ));
  if (basisLineCounts.length !== 2
    || basisLineCounts[0] !== "4 review lines"
    || basisLineCounts[1] !== "2 output lines") {
    throw new Error(`Quote Basis review/output counts are incorrect: ${JSON.stringify(basisLineCounts)}.`);
  }
  const legendMetrics = await page.locator(".basis-tag-legend").evaluate((legend) => {
    const items = Array.from(legend.querySelectorAll(".basis-tag-legend-item")).map((item) => {
      const rect = item.getBoundingClientRect();
      const text = item.querySelector("span")?.getBoundingClientRect();
      return {
        width: Math.round(rect.width),
        left: Math.round(rect.left),
        textWidth: text ? Math.round(text.width) : 0,
        text: item.textContent?.trim() || "",
      };
    });
    return {
      columns: window.getComputedStyle(legend).gridTemplateColumns,
      width: Math.round(legend.getBoundingClientRect().width),
      items,
    };
  });
  if (!legendMetrics.items.some((item) => item.text.includes("Include"))
    || !legendMetrics.items.some((item) => item.text.includes("AI Proposal"))
    || !legendMetrics.items.some((item) => item.text.includes("92%"))) {
    throw new Error(`Mobile basis legend is missing expected labels: ${JSON.stringify(legendMetrics)}.`);
  }
  if (legendMetrics.items.some((item) => item.width < 260 || item.textWidth < 140)) {
    throw new Error(`Mobile basis legend items are too cramped: ${JSON.stringify(legendMetrics)}.`);
  }

  await page.evaluate(() => {
    state.basisConfirmed = true;
    state.outputRows = [
      normalizeOutputRow({
        section: "Graphics",
        description: "[ sqm of printed wall graphics ]",
        quantity: 12,
        unit: "sqm",
        price_mode: "Priced",
        unit_price_override: 45,
        catalog_unit_price: 45,
        pricing_keyword: "graphics-vinyl-printed-graphics",
        pricing_reference_description: "[ sqm of printed wall graphics ]",
        amount: 540,
      }),
      {
        section: "Custom",
        description: "Curved service counter",
        quantity: 1,
        unit: "set",
        price_mode: "Included",
        unit_price_override: "Included",
        catalog_unit_price: "",
        amount: 0,
      },
    ];
    state.lineItems = outputRowsToLineItems();
    renderPricingMatches(state.outputRows);
    setSidePanel("output", { force: true });
  });
  await page.locator("#pricingMatchesBody tr").first().waitFor({ state: "visible", timeout: 15000 });
  const renderedDescription = (await page.locator('#pricingMatchesBody tr:first-child [data-output-label="Description"]').innerText()).trim();
  if (renderedDescription !== "sqm of printed wall graphics") {
    throw new Error(`Output should show the customer-facing bracket-free description, found ${JSON.stringify(renderedDescription)}.`);
  }
  const manualDescription = "Premium reception counter with lockable storage";
  const descriptionCell = page.locator('#pricingMatchesBody tr:first-child [data-output-edit-field="description"]');
  await descriptionCell.click();
  const descriptionEditor = page.locator('[data-output-editor-field="description"]');
  await descriptionEditor.waitFor({ state: "visible", timeout: 15000 });
  await descriptionEditor.fill(manualDescription);
  await page.locator('#pricingMatchesBody tr:first-child [data-output-edit-field="quantity"]').click();
  await page.waitForFunction((expected) => (
    state.outputRows[0]?.description === expected
    && document.querySelector('#pricingMatchesBody tr:first-child [data-output-label="Description"]')?.textContent?.trim() === expected
  ), manualDescription, { timeout: 15000 });
  await page.evaluate(() => clearQuoteSessionDraftSaveTimer());

  const editEvidence = await page.evaluate((expected) => {
    renderPricingMatches(state.outputRows);
    renderPricingMatches(state.outputRows);
    const snapshot = snapshotOutputRows(state.outputRows);
    const lineItems = outputRowsToLineItems(state.outputRows);
    const payload = buildPayload();
    return {
      stateDescription: state.outputRows[0]?.description || "",
      renderedDescription: document.querySelector('#pricingMatchesBody tr:first-child [data-output-label="Description"]')?.textContent?.trim() || "",
      pricingKeyword: state.outputRows[0]?.pricing_keyword || "",
      catalogUnitPrice: state.outputRows[0]?.catalog_unit_price,
      snapshotDescription: snapshot[0]?.description || "",
      lineItemDescription: lineItems[0]?.description || "",
      lineItemPricingKeyword: lineItems[0]?.pricing_keyword || "",
      payloadDescription: payload.line_items?.[0]?.description || "",
      stable: state.outputRows[0]?.description === expected,
    };
  }, manualDescription);
  if (!editEvidence.stable
    || editEvidence.stateDescription !== manualDescription
    || editEvidence.renderedDescription !== manualDescription
    || editEvidence.snapshotDescription !== manualDescription
    || editEvidence.lineItemDescription !== manualDescription
    || editEvidence.payloadDescription !== manualDescription
    || editEvidence.pricingKeyword !== "graphics-vinyl-printed-graphics"
    || editEvidence.lineItemPricingKeyword !== "graphics-vinyl-printed-graphics"
    || editEvidence.catalogUnitPrice !== 45) {
    throw new Error(`Manual Output description did not survive edit, render, snapshot, or export payload creation: ${JSON.stringify(editEvidence)}.`);
  }


  const quoteRestoreEvidence = await page.evaluate(async (expected) => {
    const snapshot = buildSessionSnapshot();
    if (!snapshot.quoteSessionId || !customerStepCheckpointIsCurrent()) {
      throw new Error("Manual description restore fixture needs its saved Customer checkpoint.");
    }
    const restored = await applyQuoteSessionSnapshot(snapshot, {
      forceQuoteView: true,
      sessionId: snapshot.quoteSessionId,
    });
    return {
      restored,
      description: state.outputRows[0]?.description || "",
      renderedDescription: document.querySelector('#pricingMatchesBody tr:first-child [data-output-label="Description"]')?.textContent?.trim() || "",
      pricingKeyword: state.outputRows[0]?.pricing_keyword || "",
      matchesExpected: state.outputRows[0]?.description === expected,
    };
  }, manualDescription);
  if (!quoteRestoreEvidence.restored
    || !quoteRestoreEvidence.matchesExpected
    || quoteRestoreEvidence.renderedDescription !== manualDescription
    || quoteRestoreEvidence.pricingKeyword !== "graphics-vinyl-printed-graphics") {
    throw new Error(`Quote-session restore changed a manual Output description: ${JSON.stringify(quoteRestoreEvidence)}.`);
  }


  await page.evaluate(() => saveSessionState());
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 15000 });
  await page.locator("#pricingMatchesBody tr").first().waitFor({ state: "visible", timeout: 15000 });
  await page.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
  // The restore above carried no server version, so the reloaded quote cannot save: it says so at once with
  // Save as a new quote and Reopen (#209). Staff close it and keep reviewing the page.
  await page.waitForFunction(() => state.pricingDraftVersion === false
    && document.querySelector("#excelGeneratingModal")?.classList.contains("is-open")
    && /changed in another tab or session/.test(document.querySelector("#excelGeneratingMessage")?.textContent || "")
    && !document.querySelector("#saveAsNewQuoteButton").hidden, null, { timeout: 15000 });
  await page.locator("#excelGeneratingCloseButton").click();
  const browserRestoreEvidence = await page.evaluate((expected) => {
    const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}");
    return {
      stateDescription: state.outputRows[0]?.description || "",
      renderedDescription: document.querySelector('#pricingMatchesBody tr:first-child [data-output-label="Description"]')?.textContent?.trim() || "",
      savedDescription: saved.outputRows?.[0]?.description || "",
      pricingKeyword: state.outputRows[0]?.pricing_keyword || "",
      matchesExpected: state.outputRows[0]?.description === expected,
    };
  }, manualDescription);
  if (!browserRestoreEvidence.matchesExpected
    || browserRestoreEvidence.renderedDescription !== manualDescription
    || browserRestoreEvidence.savedDescription !== manualDescription
    || browserRestoreEvidence.pricingKeyword !== "graphics-vinyl-printed-graphics") {
    throw new Error(`Browser recovery changed a manual Output description: ${JSON.stringify(browserRestoreEvidence)}.`);
  }
  const outputMetrics = await page.locator("#pricingMatchesBody tr").first().evaluate((row) => {
    const cells = Array.from(row.querySelectorAll("td")).map((cell) => ({
      label: cell.getAttribute("data-output-label") || "",
      display: window.getComputedStyle(cell).display,
      before: window.getComputedStyle(cell, "::before").content,
      width: Math.round(cell.getBoundingClientRect().width),
    }));
    const rowRect = row.getBoundingClientRect();
    return {
      rowDisplay: window.getComputedStyle(row).display,
      rowWidth: Math.round(rowRect.width),
      tableHeadDisplay: window.getComputedStyle(document.querySelector(".output-match-table thead")).display,
      cells,
    };
  });
  const { sourceCurrency, quoteCurrency } = await page.evaluate(() => ({
    sourceCurrency: selectedPricingReferenceCurrency(), quoteCurrency: collectQuoteCurrency(),
  }));
  const expectedLabels = ["Section", "Description", "Quantity", "Unit",
    "Reference price " + sourceCurrency, "FX " + quoteCurrency + " per " + sourceCurrency,
    "Quoted unit price " + quoteCurrency, "Amount", "Delete"];
  if (outputMetrics.rowDisplay !== "grid" || outputMetrics.tableHeadDisplay !== "none") {
    throw new Error(`Mobile output rows should render as cards: ${JSON.stringify(outputMetrics)}.`);
  }
  if (outputMetrics.cells.length !== expectedLabels.length || expectedLabels.some((label, index) => {
    const cell = outputMetrics.cells[index];
    return cell.label !== label || cell.before !== JSON.stringify(label) || cell.display !== "grid" || cell.width <= 0;
  })) {
    throw new Error(`Mobile output card labels were missing: ${JSON.stringify(outputMetrics)}.`);
  }
  if (outputMetrics.rowWidth > 500 || outputMetrics.cells.some((cell) => cell.width > 500)) {
    throw new Error(`Mobile output card overflows the viewport: ${JSON.stringify(outputMetrics)}.`);
  }
  await page.locator('#pricingMatchesBody tr:first-child [data-output-edit-field="unit_price_override"]').click();
  await page.locator('[data-output-editor-field="unit_price_override"]').waitFor({ state: "visible", timeout: 15000 });
  await page.locator('[data-output-included-action="true"]').waitFor({ state: "visible", timeout: 15000 });
  await page.keyboard.press("Escape");
  await page.locator('#pricingMatchesBody tr:first-child [data-output-delete-row]').click();
  await page.locator("#outputDeleteModal").waitFor({ state: "visible", timeout: 15000 });
  await page.locator("#cancelOutputDeleteButton").click();
  await page.locator("#outputDeleteModal").waitFor({ state: "hidden", timeout: 15000 });
}

async function prepareRefreshRecoveryQuote(page) {

  await page.evaluate(async () => {
    const reference = state.pricingReferences.find((item) => Array.isArray(item.items) && item.items.length)
      || state.pricingReferences[0];
    if (!reference) throw new Error("Refresh recovery fixture needs a pricing reference.");
    state.pricingReferenceId = reference.id;
    state.pricingReferenceSource = reference.source || "bundled";
    syncSelectedPricingReference();

    [
      [elements.clientName, "Refresh Recovery Client"],
      [elements.clientAttention, "Test Contact"],
      [elements.clientTitle, "Project Manager"],
      [elements.clientAddress, "1 Test Street"],
      [elements.projectTitle, "Refresh Recovery Quote"],
      [elements.showName, "Refresh Recovery Expo"],
      [elements.quoteDate, "2026-07-14"],
      [elements.projectNumber, "RECOVERY-001"],
      [elements.headerDetails, "Refresh Recovery Company"],
      [elements.quoteCompanyName, "Refresh Recovery Company"],
      [elements.acceptanceText, "Accepted for testing"],
      [elements.companySignatory, "Test Signatory"],
      [elements.companyTitle, "Director"],
      [elements.companyDateLabel, "Date"],
      [elements.personLabel, "Name"],
      [elements.stampLabel, "Stamp"],
      [elements.dateLabel, "Date"],
    ].forEach(([input, value]) => setInputValue(input, value));

    state.headerLogo = {
      name: "refresh-recovery-logo.png",
      type: "image/png",
      size: 68,
      data_url: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2nWQAAAAASUVORK5CYII=",
    };
    renderHeaderLogoPreview();
    state.images = [{
      name: "refresh-recovery-render.png",
      type: "image/png",
      size: 68,
      data_url: state.headerLogo.data_url,
    }];
    transitionGenerationContext("", "");
    ensureClientQuoteSessionId();
    state.quoteSessionDraftSaveStarted = true;
    state.activeAppView = "quote";
    state.aiFailed = false;
    state.basisConfirmed = false;
    state.blockingClarificationQuestions = [];
    state.downloadFile = null;
    state.pdfFile = null;
    state.outputRows = [];
    state.originalOutputRows = [];
    state.outputErrors = [];
    const recoveryLineItem = normalizeLineItem({
      section: "Floor Design",
      description: "sqm refresh recovery flooring",
      quantity: 1,
      unit: "sqm",
      price_mode: "Priced",
      unit_price: 50,
      unit_price_override: 50,
      catalog_unit_price: 50,
      amount: 50,
      pricing_keyword: "floor-design-refresh-recovery-flooring",
    });
    state.lineItems = [synchronizeOwnedOutputRowPrice(recoveryLineItem, 50, { force: true })];
    state.quoteBasisSections = [{
      id: "floor-design",
      title: "Floor Design",
      lines: [{
        tag: "Include",
        text: "sqm refresh recovery flooring",
        quantity: 1,
        unit: "sqm",
        include: true,
        pricing_keyword: "floor-design-refresh-recovery-flooring",
      }],
    }];
    state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
    setWorkflowStage("basis_review");
    showQuoteFlow();
    setSidePanel("basis", { force: true });
    syncControlStates();
    await persistSessionFiles(sessionFileRecordsFromDraft());
    const sessionId = await ensureQuoteSession({ synchronizeDraft: true });
    if (!sessionId || !validQuoteDraftVersion(state.pricingDraftVersion)) {
      throw new Error("Refresh recovery fixture could not save its initial draft.");
    }
  });
}

async function waitForRecoveryRequest(started, label) {
  let timer;
  try {
    await Promise.race([
      started,
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error(label + " did not start within 15 seconds.")), 15000);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

async function verifyConfirmBasisSurvivesImmediateRefresh(page) {
  await prepareRefreshRecoveryQuote(page);
  const confirmReadiness = await page.evaluate(() => ({
    busy: appIsBusy(),
    blockReason: basisConfirmBlockReason(),
    missing: missingDetailFields(),
    lineItems: state.lineItems.length,
    workflowStage: state.workflowStage,
    activePanel: state.activeSidePanel,
  }));
  if (confirmReadiness.busy || confirmReadiness.blockReason || confirmReadiness.missing.length || !confirmReadiness.lineItems) {
    throw new Error("Confirm Basis refresh fixture is not ready: " + JSON.stringify(confirmReadiness));
  }
  let normalizeCount = 0;
  let releaseFirstRequest;
  let releaseSecondRequest;
  let firstRequestStartedResolve;
  let secondRequestStartedResolve;
  const firstRequestStarted = new Promise((resolve) => { firstRequestStartedResolve = resolve; });
  const secondRequestStarted = new Promise((resolve) => { secondRequestStartedResolve = resolve; });
  const normalizePattern = "**/api/line-items/normalize";

  await page.route(normalizePattern, async (route) => {
    normalizeCount += 1;
    const requestPayload = route.request().postDataJSON();
    if (normalizeCount === 1) {
      firstRequestStartedResolve();
      await new Promise((resolve) => { releaseFirstRequest = resolve; });

        try { await route.abort("aborted"); } catch { /* disposed interrupted request */ }
        return;

    }
    secondRequestStartedResolve();
    await new Promise((resolve) => { releaseSecondRequest = resolve; });
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        status: "normalized",
        line_items: Array.isArray(requestPayload.line_items) ? requestPayload.line_items : [],
      }),
    });
  });

  try {
    await page.evaluate(() => { confirmBasis(); });
    await waitForRecoveryRequest(firstRequestStarted, "Initial Confirm Basis request");
    await page.locator("#excelGeneratingTitle", { hasText: "Preparing Output" }).waitFor({ state: "visible", timeout: 15000 });
    const savedBeforeRefresh = await page.evaluate(() => JSON.parse(
      window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}"
    ));
    if (savedBeforeRefresh.activeJob?.type !== "confirm_basis") {
      throw new Error("Confirm Basis did not persist its pending recovery operation before the request completed.");
    }


    const reload = page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForTimeout(100);
    if (typeof releaseFirstRequest !== "function") {
      throw new Error("Confirm Basis request was not paused before refresh.");
    }
    releaseFirstRequest();
    await reload;
    await waitForRecoveryRequest(secondRequestStarted, "Resumed Confirm Basis request");
    await page.locator("#excelGeneratingTitle", { hasText: "Preparing Output" }).waitFor({ state: "visible", timeout: 15000 });
    releaseSecondRequest();



    try {
      await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 15000 });
    } catch (error) {
      const diagnostic = await page.evaluate(() => {
        const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}");
        return {
          basisConfirmed: state.basisConfirmed,
          workflowStage: state.workflowStage,
          activePanel: state.activeSidePanel,
          preparingOutput: state.isPreparingOutput,
          lineItems: state.lineItems.length,
          outputRows: state.outputRows.length,
          activeJob: saved.activeJob || null,
          blockedText: document.querySelector("#blockedActionText")?.textContent || "",
        };
      });
      throw new Error((error?.message || "Output did not open.") + " Diagnostic: " + JSON.stringify(diagnostic));
    }
    await page.waitForFunction(() => {
      const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}");
      return state.basisConfirmed === true
        && state.activeSidePanel === "output"
        && !saved.activeJob;
    }, null, { timeout: 15000 });
    if (normalizeCount !== 2) {
      throw new Error("Confirm Basis refresh should resume exactly once; requests observed: " + normalizeCount + ".");
    }
  } finally {
    if (typeof releaseFirstRequest === "function") releaseFirstRequest();
    if (typeof releaseSecondRequest === "function") releaseSecondRequest();
    await page.unroute(normalizePattern);
  }
}

async function verifyGenerationLoadingModalSurvivesRefresh(page) {
  // Let the unchanged local-runner write window drain after the preceding CRUD controls.
  await page.waitForTimeout(60000);
  const cases = [
    { type: "generate", viewPdf: false, title: "Regenerating Excel", readyTitle: "Excel ready", action: "excel", button: "#sideDownloadButton" },
    { type: "generate_pdf", viewPdf: true, title: "Generating PDF", readyTitle: "PDF ready", action: "pdf", button: "#sideViewPdfButton" },
  ];

  for (const testCase of cases) {
    let finishJob = false;
    let postCount = 0;
    let releaseFirstPost;
    let releaseFinalSave;
    let finalSaveStartedResolve;
    const finalSaveStarted = new Promise((resolve) => { finalSaveStartedResolve = resolve; });
    let firstPostStartedResolve;
    let secondPostStartedResolve;
    const firstPostStarted = new Promise((resolve) => { firstPostStartedResolve = resolve; });
    const secondPostStarted = new Promise((resolve) => { secondPostStartedResolve = resolve; });
    const postedJobIds = [];
    const postedDraftVersions = [];
    let generationInputRows = null;
    let savedReceipt;
    const postPattern = "**/api/jobs";
    const getPattern = "**/api/jobs/job-*";
    const savePattern = "**/api/quote-sessions";
    const quoteSessionId = await currentQuoteSessionId(page);

    await page.route(postPattern, async (route) => {
      if (route.request().method() !== "POST") {
        await route.continue();
        return;
      }
      postCount += 1;
      const payload = route.request().postDataJSON();
      postedJobIds.push(payload.job_id || "");
      postedDraftVersions.push(payload.payload?.expected_draft_version);
      if (!Array.isArray(payload.payload?.line_items) || !payload.payload.line_items.length) {
        throw new Error("Synthetic current completion requires captured generation input rows.");
      }
      generationInputRows = structuredClone(payload.payload.line_items);
      if (postCount === 1) {
        const response = await page.request.get(baseUrl + "/api/quote-sessions/" + quoteSessionId);
        savedReceipt = (await response.json()).quote_session;
        firstPostStartedResolve();
        await new Promise((resolve) => { releaseFirstPost = resolve; });
        try {
          await route.abort("aborted");
        } catch {
          // Navigation may already have disposed the interrupted request.
        }
        return;
      }
      secondPostStartedResolve();
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({
          job_id: payload.job_id,
          type: payload.type,
          status: "running",
          created_at: "2026-07-14T00:00:00Z",
        }),
      });
    });

    await page.route(getPattern, async (route) => {
      const jobId = new URL(route.request().url()).pathname.split("/").pop() || "";
      if (!postedJobIds.includes(jobId)) {
        await route.continue();
        return;
      }
      const files = [{
        name: "quotation.xlsx",
        url: "/api/quote-sessions/" + quoteSessionId + "/files/quotation.xlsx",
      }];
      if (testCase.viewPdf) {
        files.push({
          name: "quotation.pdf",
          url: "/api/quote-sessions/" + quoteSessionId + "/files/quotation.pdf",
        });
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(finishJob
          ? {
              job_id: jobId,
              type: testCase.type,
              status: "completed",
              result: {
                status: "completed",
                files,
                pricing_matches: [],
                // Match the current server contract using the actual dispatched
                // rows; this transport adapter never creates pricing grants.
                output_rows: {
                  schema: "swooshz.quote-output-rows.v1",
                  rows: generationInputRows.map((row, index) => ({
                    ...row,
                    diagnostic_row_id: `row-${index}`,
                    source_basis_line_id: String(row.source_basis_line_id || ""),
                  })),
                },
                quote_session: {
                  session_id: quoteSessionId,
                  // This simulated worker leaves the real saved draft unchanged.
                  draft_version: savedReceipt.draft_version,
                  pricing_ledger: savedReceipt.pricing_ledger,
                  ...(testCase.viewPdf ? {
                    exports: {
                      pdf: { view_url: `/api/quote-sessions/${quoteSessionId}/view/pdf` },
                    },
                  } : {}),
                },
              },
            }
          : {
              job_id: jobId,
              type: testCase.type,
              status: "running",
              created_at: "2026-07-14T00:00:00Z",
            }),
      });
    });

    try {
      await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 15000 });
      const pagesBeforeExport = page.context().pages().length;
      await page.locator(testCase.button + ":not([disabled])").click();
      await waitForRecoveryRequest(firstPostStarted, "Initial " + testCase.type + " request");
      if (testCase.viewPdf && page.context().pages().length !== pagesBeforeExport) {
        throw new Error("PDF generation opened a waiting tab before refresh.");
      }
      const savedBeforeRefresh = await page.evaluate(() => JSON.parse(
        window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}"
      ));
      if (savedBeforeRefresh.activeJob?.type !== testCase.type || savedBeforeRefresh.activeJob?.phase !== "starting") {
        throw new Error("Export click did not persist the pending " + testCase.type + " operation before the server response.");
      }
      if (!postedJobIds[0]) {
        throw new Error("Export click did not send a client-generated job id.");
      }
      if (!/^[a-f0-9]{64}$/.test(postedDraftVersions[0])
        || postedDraftVersions[0] !== savedReceipt?.draft_version
        || postedDraftVersions[0] !== savedBeforeRefresh.activeJob?.submittedDraftVersion) {
        throw new Error("Export did not dispatch the actual synchronised draft version.");
      }

      // Both scopes exercise the actual resume path for these refresh assertions.
      const reload = page.reload({ waitUntil: "domcontentloaded" });
      await page.waitForTimeout(100);
      if (typeof releaseFirstPost !== "function") {
        throw new Error("Initial " + testCase.type + " request was not paused before refresh.");
      }
      releaseFirstPost();
      await reload;
      await waitForRecoveryRequest(secondPostStarted, "Resumed " + testCase.type + " request");
      await page.locator("#excelGeneratingModal").waitFor({ state: "visible", timeout: 15000 });
      const restoredTitle = (await page.locator("#excelGeneratingTitle").innerText()).trim();
      if (restoredTitle !== testCase.title) {
        throw new Error("Expected refreshed " + testCase.type + " overlay title " + testCase.title + ", found " + restoredTitle + ".");
      }
      if (postCount !== 2 || postedJobIds[0] !== postedJobIds[1] || postedDraftVersions[0] !== postedDraftVersions[1]) {
        throw new Error("Refresh should retry " + testCase.type + " with its original idempotency key and draft version.");
      }
      const activePanel = (await page.locator(".rail-button.is-active").innerText()).trim();
      if (activePanel !== "Output") {
        throw new Error("Recovered " + testCase.type + " should remain tied to Output, found " + activePanel + ".");
      }
      await page.keyboard.press("Escape");
      await page.locator("#excelGeneratingModal").waitFor({ state: "visible", timeout: 15000 });
      await page.locator("#excelGeneratingModal > .modal-backdrop").click({ position: { x: 5, y: 5 } });
      await page.locator("#excelGeneratingModal").waitFor({ state: "visible", timeout: 15000 });

      let finalSaveSeen = false;
      await page.route(savePattern, async (route) => {
        if (route.request().method() !== "POST" || finalSaveSeen) {
          await route.fallback();
          return;
        }
        finalSaveSeen = true;
        finalSaveStartedResolve();
        await new Promise((resolve) => { releaseFinalSave = resolve; });
        await route.fallback();
      });

      finishJob = true;
      await Promise.race([
        finalSaveStarted,
        page.waitForTimeout(15000).then(() => {
          throw new Error("Recovered " + testCase.type + " did not reach its final quote-session save.");
        }),
      ]);
      // The file is there, so the run is over and staff have it while the last save is still on its way (#429).
      await page.waitForFunction((expectedTitle) => {
        const modal = document.querySelector("#excelGeneratingModal");
        return modal
          && !modal.hidden
          && modal.classList.contains("is-ready")
          && document.querySelector("#excelGeneratingTitle")?.textContent?.trim() === expectedTitle;
      }, testCase.readyTitle, { timeout: 15000 });
      const finalSaveResponse = page.waitForResponse(response => new URL(response.url()).pathname === "/api/quote-sessions" && response.request().method() === "POST", { timeout: 15000 });
      releaseFinalSave();
      const response = await finalSaveResponse;
      if (response.status() !== 200) throw new Error("Actual resumed final save returned HTTP " + response.status());
      await page.waitForFunction(() => {
        const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}");
        return !saved.activeJob;
      }, null, { timeout: 15000 });
      await page.locator("#excelGeneratingModal.is-ready").waitFor({ state: "visible", timeout: 15000 });
      const readyTitle = (await page.locator("#excelGeneratingTitle").innerText()).trim();
      const readyAction = await page.locator("#excelGeneratingActionButton").getAttribute("data-export-action");
      if (testCase.viewPdf && page.context().pages().length !== pagesBeforeExport) {
        throw new Error("Refreshed PDF generation opened a tab before its ready action.");
      }
      if (readyTitle !== testCase.readyTitle || readyAction !== testCase.action) {
        throw new Error("Recovered " + testCase.type + " result was not attached to its restored splash.");
      }
      if (testCase.type === "generate") {
        await page.keyboard.press("Escape");
      } else {
        await page.locator("#excelGeneratingModal > .modal-backdrop").click({ position: { x: 5, y: 5 } });
      }
      await page.locator("#excelGeneratingModal").waitFor({ state: "hidden", timeout: 15000 });
      await page.waitForTimeout(150);
      if (postCount !== 2) throw new Error("The finished " + testCase.type + " was started again: " + postCount + " requests.");
    } finally {
      if (typeof releaseFirstPost === "function") releaseFirstPost();
      if (typeof releaseFinalSave === "function") releaseFinalSave();
      await page.unroute(savePattern);
      await page.unroute(postPattern);
      await page.unroute(getPattern);
    }
  }
}
async function verifyGenerationTerminalRecoveryAfterRefresh(page) {

  const quoteSessionId = await currentQuoteSessionId(page);
  const cases = [
    { id: "job-refresh-excel-completed", type: "generate", viewPdf: false, title: "Regenerating Excel", terminalStatus: "completed" },
    { id: "job-refresh-pdf-completed", type: "generate_pdf", viewPdf: true, title: "Generating PDF", terminalStatus: "completed" },
    { id: "job-refresh-excel-needs-review", type: "generate", viewPdf: false, title: "Regenerating Excel", terminalStatus: "needs_review" },
    { id: "job-refresh-excel-blocked", type: "generate", viewPdf: false, title: "Regenerating Excel", terminalStatus: "blocked" },
    { id: "job-refresh-excel-failed", type: "generate", viewPdf: false, title: "Regenerating Excel", terminalStatus: "failed" },
  ];

  for (const testCase of cases) {
    let finishJob = false;
    let duplicateGenerationStarts = 0;
    const requireNoDuplicateStart = () => {
      if (duplicateGenerationStarts !== 0) {
        throw new Error(`Refresh created ${duplicateGenerationStarts} duplicate ${testCase.type} job(s).`);
      }
    };
    const startRoutePattern = "**/api/jobs";
    await page.route(startRoutePattern, async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      duplicateGenerationStarts += 1;
      await route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ status: "failed" }) });
    });
    const routePattern = `**/api/jobs/${testCase.id}*`;
    await page.route(routePattern, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(finishJob
          ? {
              job_id: testCase.id,
              type: testCase.type,
              status: testCase.terminalStatus,
              result: {
                status: testCase.terminalStatus === "needs_review" ? "needs_confirmation" : testCase.terminalStatus,
                ...(testCase.terminalStatus === "blocked" ? { errors: ["Synthetic blocked state for refresh recovery smoke."] } : {}),
                ...(testCase.terminalStatus === "failed" ? { message: "Synthetic failed state for refresh recovery smoke." } : {}),
                ...(testCase.terminalStatus === "completed" ? {
                  files: [
                    { name: "quotation.xlsx", url: `/api/jobs/${testCase.id}/files/quotation.xlsx` },
                    ...(testCase.viewPdf ? [{ name: "quotation.pdf", url: `/api/jobs/${testCase.id}/files/quotation.pdf` }] : []),
                  ],
                  ...(testCase.viewPdf ? {
                    quote_session: {
                      session_id: quoteSessionId,
                      exports: {
                        pdf: { view_url: `/api/quote-sessions/${quoteSessionId}/view/pdf` },
                      },
                    },
                  } : {}),
                } : {}),
              },
            }
          : {
              job_id: testCase.id,
              type: testCase.type,
              status: "running",
              created_at: "2026-01-01T00:00:00Z",
            }),
      });
    });

    try {
      await page.evaluate((activeJob) => {
        state.activeAppView = "quote";
        state.activeSidePanel = "output";
        state.workflowStage = "generating";
        state.activeJob = {
          ...activeJob,
          browserRecoveryScope: state.browserRecoveryScope,
          startedAt: new Date().toISOString(),
        };
        saveSessionState();
      }, { id: testCase.id, type: testCase.type, viewPdf: testCase.viewPdf, phase: "running" });
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.locator("#excelGeneratingModal").waitFor({ state: "visible", timeout: 15000 });
      const restoredTitle = (await page.locator("#excelGeneratingTitle").innerText()).trim();
      if (restoredTitle !== testCase.title) {
        throw new Error(`Expected refreshed ${testCase.type} overlay title ${testCase.title}, found ${restoredTitle}.`);
      }
      const restoredJobId = await page.evaluate(() => {
        const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}");
        return saved.activeJob?.id || "";
      });
      if (restoredJobId !== testCase.id) {
        throw new Error(`Expected refreshed ${testCase.type} job ${testCase.id}, found ${restoredJobId}.`);
      }
      requireNoDuplicateStart();

      finishJob = true;
      if (testCase.terminalStatus === "completed") {
        await page.locator("#excelGeneratingModal.is-ready").waitFor({ state: "visible", timeout: 15000 });
        await page.locator("#excelGeneratingCloseButton").click();
        await page.locator("#excelGeneratingModal").waitFor({ state: "hidden", timeout: 15000 });
      } else {
        await page.locator("#excelGeneratingModal").waitFor({ state: "hidden", timeout: 15000 });
      }
      await page.waitForFunction(() => {
        const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}");
        return !saved.activeJob;
      }, null, { timeout: 15000 });
      // Counted again now the job is over: its end could start another one.
      await page.waitForTimeout(150);
      requireNoDuplicateStart();
    } finally {
      await page.unroute(routePattern);
      await page.unroute(startRoutePattern);
    }
  }

  const interruptedJob = { id: "job-refresh-interrupted", type: "generate", viewPdf: false, phase: "running" };
  const interruptedStartRoutePattern = "**/api/jobs";
  let interruptedDuplicateStarts = 0;
  await page.addInitScript((jobId) => {
    const nativeFetch = window.fetch.bind(window);
    window.fetch = (input, init) => {
      const url = typeof input === "string" ? input : input?.url || "";
      if (url.includes(`/api/jobs/${jobId}`)) {
        return Promise.reject(new TypeError("Synthetic interrupted job polling"));
      }
      return nativeFetch(input, init);
    };
  }, interruptedJob.id);
  await page.route(interruptedStartRoutePattern, async (route) => {
    if (route.request().method() !== "POST") {
      await route.fallback();
      return;
    }
    interruptedDuplicateStarts += 1;
    await route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ status: "failed" }) });
  });
  try {
    await page.evaluate((activeJob) => {
      state.activeAppView = "quote";
      state.activeSidePanel = "output";
      state.workflowStage = "generating";
      state.activeJob = {
        ...activeJob,
        browserRecoveryScope: state.browserRecoveryScope,
        startedAt: new Date().toISOString(),
      };
      saveSessionState();
    }, interruptedJob);
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.locator("#excelGeneratingModal").waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#excelGeneratingModal").waitFor({ state: "hidden", timeout: 30000 });
    await page.waitForFunction((jobId) => {
      const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}");
      return saved.activeJob?.id === jobId;
    }, interruptedJob.id, { timeout: 15000 });
    // A restart sent a moment after the cut-off is a duplicate too: wait for it before counting.
    await page.waitForTimeout(150);
    if (interruptedDuplicateStarts !== 0) {
      throw new Error(`Interrupted refresh created ${interruptedDuplicateStarts} duplicate generation job(s).`);
    }
  } finally {
    await page.unroute(interruptedStartRoutePattern);
    await page.evaluate(() => {
      hideExcelGeneratingModal();
      clearActiveJob();
    });
  }
}

async function acknowledgeTerminalCustomer(page) {
  await page.locator('button[data-side-panel="customer"]:not([disabled])').click();
  await page.locator("#customerDetailsPanel.is-active").waitFor({state:"visible",timeout:15000});
  if (!(await page.locator("#showName").inputValue()).trim()) await page.locator("#showName").fill("Synthetic Terminal Contract Show");
  await page.locator("#sideNextButton",{hasText:"Next: Quote Company"}).click();
  if (await page.locator("#quoteDependencyConfirmModal").isVisible()) await page.locator("#confirmQuoteDependencyChangeButton").click();
  await page.locator("#quoteCompanyPanel.is-active").waitFor({state:"visible",timeout:15000});
  await page.waitForFunction(()=>customerStepCheckpointIsCurrent(),null,{timeout:15000});
}

async function prepareTerminalQuote(page) {
  await page.locator("#topbarBrandButton").click();
  await page.locator("#quoteDashboardPanel.is-active").waitFor({state:"visible",timeout:15000});
  await page.locator("#dashboardLoadingModal").waitFor({state:"hidden",timeout:15000});
  await page.locator("#newQuoteButton:not([disabled])").click();
  await page.locator("#imageIntake.is-active").waitFor({state:"visible",timeout:15000});
  await seedQuoteDraftFromTestFixture(page, { reference: {
    name: "live-terminal-render.png", type: "image/png", data_url: g3SyntheticPngDataUrl(),
  } });
  await page.locator("#fileList .file-item").waitFor({state:"visible",timeout:15000});
  await page.locator("#sideNextButton",{hasText:"Next: Customer"}).click();
  await page.locator("#customerDetailsPanel.is-active").waitFor({state:"visible",timeout:15000});
  for (const [id,value] of [
    ["clientNameEditor","Refresh Recovery Client"],["clientAttentionEditor","Test Contact"],
    ["clientTitleEditor","Project Manager"],["clientAddressEditor","1 Test Street"],
    ["projectTitleEditor","Refresh Recovery Quote"],["showName","Refresh Recovery Expo"],
    ["quoteDate","2026-07-14"],["projectNumberEditor","RECOVERY-001"],
  ]) await page.locator("#"+id).fill(value);
  await acknowledgeTerminalCustomer(page);
  for (const [id,value] of [
    ["headerDetailsEditor","Refresh Recovery Company"],["quoteCompanyNameEditor","Refresh Recovery Company"],
    ["acceptanceTextEditor","Accepted for testing"],["companySignatoryEditor","Test Signatory"],
    ["companyTitleEditor","Director"],["companyDateLabelEditor","Date"],
    ["personLabelEditor","Name"],["stampLabelEditor","Stamp"],["dateLabelEditor","Date"],
  ]) await page.locator("#"+id).fill(value);
  await page.locator("#headerLogoInput").setInputFiles({
    name:"refresh-recovery-logo.png",mimeType:"image/png",
    buffer:Buffer.from(g3SyntheticPngDataUrl().split(",")[1],"base64"),
  });
  await page.waitForFunction(()=>Boolean(state.headerLogo?.data_url),null,{timeout:15000});
  await acknowledgeTerminalCustomer(page);
  await page.evaluate(() => {
    if (!customerStepCheckpointIsCurrent()) throw new Error("Fresh component lacks actual acknowledged Customer readiness.");
    const item=normalizeLineItem({section:"Custom",description:"Synthetic terminal item",source_basis_line_id:"terminal-row",quantity:1,unit:"nos",price_mode:"Priced",unit_price_override:50});
    state.lineItems=[synchronizeOwnedOutputRowPrice(item,50,{force:true})];
    state.quoteBasisSections=[{id:"terminal",title:"Custom",lines:[{id:"terminal-row",tag:"Custom",text:item.description,quantity:item.quantity,unit:item.unit,include:true,custom_pricing:true,custom_confirmed:true}]}];
    state.quoteBasis=quoteBasisFromSections(state.quoteBasisSections);
    state.basisConfirmed=false;
    state.outputRows=[];state.originalOutputRows=[];state.outputErrors=[];
    captureOriginalAnalysisSnapshot({source:"live-terminal-component-fixture"});
    setWorkflowStage("basis_review");syncControlStates();
  });
  await page.locator('button[data-side-panel="basis"]:not([disabled])').click();
  await page.locator("#quoteBasisPanel.is-active").waitFor({state:"visible",timeout:15000});
}

async function verifyFreshGenerationTerminalStates(page, statuses, expectedInterruptedPollUrls = new Set()) {
  for (const status of statuses) {
    // Every case starts from its own saved quote. No reload occurs after dispatch.
    await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
    await prepareTerminalQuote(page);
    const readiness = await page.evaluate(async () => {
      await confirmBasis();
      return { panel: state.activeSidePanel, missing: missingDetailFields(),
        blockReason: basisConfirmBlockReason(), status: elements.resultStatus.textContent,
        checkpoint: customerStepCheckpointIsCurrent() };
    });
    if (readiness.panel !== "output") throw new Error("Live terminal fixture did not reach Output: " + JSON.stringify(readiness));
    await page.locator("#outputSidePanel.is-active").waitFor({ state: "visible", timeout: 15000 });
    const sessionId = await currentQuoteSessionId(page);
    if (!sessionId) throw new Error("Live terminal check needs an owned saved quote.");
    let finish = false, starts = 0, polls = 0, jobId = "", navigations = 0, generationRows = [];
    const postPattern = "**/api/jobs", getPattern = "**/api/jobs/job-*";
    const navigation = frame => { if (frame === page.mainFrame()) navigations++; };
    await page.route(postPattern, async route => {
      if (route.request().method() !== "POST") return route.fallback();
      const request = route.request().postDataJSON();
      starts++; jobId = request.job_id; generationRows = request.payload.line_items;
      if (request.type !== "generate" || !jobId || request.payload?.quote_session?.session_id !== sessionId) {
        throw new Error("Live terminal request changed type, session or job identity.");
      }
      await route.fulfill({ json: { job_id: jobId, type: "generate", status: "running" }, status: 202 });
    });
    await page.route(getPattern, async route => {
      if (new URL(route.request().url()).pathname.split("/").pop() !== jobId) return route.fallback();
      polls++;
      if (finish && status === "interrupted") {
        expectedInterruptedPollUrls.add(route.request().url());
        return route.abort("failed");
      }
      const result = { status: status === "needs_review" ? "needs_confirmation" : status,
        ...(status === "needs_review" ? { output_rows: { schema: "swooshz.quote-output-rows.v1",
          rows: generationRows.map((row, index) => ({ ...row, diagnostic_row_id: "row-" + index,
            source_basis_line_id: row.source_basis_line_id || "", pricing_authority: { variant: "none" } })) } } : {}),
        ...(status === "blocked" ? { errors: ["Synthetic blocked state"] } : {}),
        ...(status === "failed" ? { message: "Synthetic failed state" } : {}) };
      await route.fulfill({ json: { job_id: jobId, type: "generate", status: finish ? status : "running",
        created_at: new Date().toISOString(), ...(finish ? { result } : {}) } });
    });
    page.on("framenavigated", navigation);
    try {
      await page.locator("#sideDownloadButton:not([disabled])").click();
      await page.locator("#excelGeneratingModal").waitFor({ state: "visible", timeout: 15000 });
      if ((await page.locator("#excelGeneratingTitle").innerText()).trim() !== "Regenerating Excel") {
        throw new Error("Live generation overlay has the wrong title.");
      }
      await page.waitForFunction(() => Boolean(state.activeJob?.id), null, { timeout: 15000 });
      await page.waitForResponse(response => new URL(response.url()).pathname === "/api/jobs/" + jobId, { timeout: 15000 });
      const active = await page.evaluate(() => JSON.parse(localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}").activeJob);
      if (!jobId || starts !== 1 || active?.id !== jobId) throw new Error("Live job was not persisted under its accepted identity.");
      finish = true;
      await page.locator("#excelGeneratingModal").waitFor({ state: "hidden", timeout: 30000 });
      const expectedStatus = { needs_review: "Needs pricing review", blocked: "blocked", failed: "failed", interrupted: "Connection interrupted" }[status];
      await page.waitForFunction(expected => elements.resultStatus.textContent === expected, expectedStatus, { timeout: 15000 });
      const saved = await page.evaluate(() => JSON.parse(localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}").activeJob);
      if (status === "interrupted" ? saved?.id !== jobId : Boolean(saved)) {
        throw new Error("Live terminal recovery identity differs for " + status);
      }
      if (starts !== 1 || polls < 2 || navigations !== 0) throw new Error("Live terminal path reloaded, missed polling or duplicated generation: " + status);
      console.log(JSON.stringify({ status: "live_terminal_pass", terminal: status, sessionId, starts, polls, navigations }));
    } finally {
      page.off("framenavigated", navigation);
      await page.evaluate(() => { hideExcelGeneratingModal(); clearActiveJob(); });
      await page.unroute(postPattern); await page.unroute(getPattern);
    }
  }
}

async function verifyExpiredQuoteJobsDoNotResume(page) {
  const staleStartedAt = new Date(Date.now() - 31 * 60 * 1000).toISOString();
  const freshStartedAt = new Date().toISOString();
  const futureStartedAt = new Date(Date.now() + 2 * 60 * 1000).toISOString();
  const cases = [
    ...["draft", "basis_chat", "generate", "generate_pdf", "confirm_basis"].map((type, index) => ({
      label: `stale starting ${type}`,
      type,
      phase: "starting",
      id: type === "confirm_basis" ? `operation-stale-start-${index}` : `job-stale-start-${type}-${index}`,
      startedAt: staleStartedAt,
    })),
    ...["draft", "generate", "generate_pdf"].map((type, index) => ({
      label: `stale running ${type}`,
      type,
      phase: "running",
      id: `job-stale-running-${type}-${index}`,
      startedAt: staleStartedAt,
    })),
    { label: "future dated draft", type: "draft", phase: "running", id: "job-future-draft-1234", startedAt: futureStartedAt },
    { label: "missing timestamp", type: "draft", phase: "starting", id: "job-missing-time-1234" },
    { label: "empty timestamp", type: "generate", phase: "starting", id: "job-empty-time-123456", startedAt: "" },
    { label: "malformed timestamp", type: "generate_pdf", phase: "running", id: "job-bad-time-12345678", startedAt: "not-a-date" },
    { label: "non-string timestamp", type: "basis_chat", phase: "starting", id: "job-number-time-12345", startedAt: Date.now() },
    // A browser reads 31 February as 3 March, so the page's clock stands just after that: only the date itself can
    // refuse these jobs. The control shows a real date is taken at that clock.
    { label: "impossible timestamp", type: "confirm_basis", phase: "running", id: "operation-impossible-date", startedAt: "2026-02-31T00:00:00Z", clock: "2026-03-03T00:00:10Z" },
    { label: "impossible Re timestamp", type: "basis_chat", phase: "running", id: "job-impossible-date-re", startedAt: "2026-02-31T00:00:00Z", clock: "2026-03-03T00:00:10Z" },
    { label: "real date control", type: "generate", phase: "running", id: "job-real-date-control", startedAt: "2026-03-03T00:00:00Z", clock: "2026-03-03T00:00:10Z", resumes: true },
    { label: "fresh wrong scope", type: "draft", phase: "running", id: "job-wrong-scope-fresh", startedAt: freshStartedAt, wrongScope: true },
    { label: "stale wrong scope", type: "generate", phase: "starting", id: "job-wrong-scope-stale", startedAt: staleStartedAt, wrongScope: true },
    // Controls: the same two kinds of copy with a fresh job must ask for it, so the cases above are refused for their
    // age, timestamp or scope and the watcher sees job polling.
    { label: "fresh Re control", type: "basis_chat", phase: "running", id: "job-fresh-control-re", startedAt: freshStartedAt, resumes: true },
    { label: "fresh generate control", type: "generate", phase: "running", id: "job-fresh-control-generate", startedAt: freshStartedAt, resumes: true },
  ];

  const observedRequests = [];
  const problems = [];
  // Every job request: the start (/api/jobs) and each poll (/api/jobs/<id>).
  const jobsPattern = /\/api\/jobs(?:[/?]|$)/;
  const normalizePattern = "**/api/line-items/normalize";
  await page.route(jobsPattern, async (route) => {
    const request = route.request();
    observedRequests.push(`${request.method()} ${new URL(request.url()).pathname}`);
    if (request.method() === "POST") {
      const payload = request.postDataJSON();
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({
          job_id: payload.job_id || "job-unexpected-recovery",
          type: payload.type || "draft",
          status: "running",
          created_at: new Date().toISOString(),
        }),
      });
      return;
    }
    const jobId = new URL(request.url()).pathname.split("/").pop() || "job-unexpected-recovery";
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ job_id: jobId, status: "failed", result: { status: "failed" } }),
    });
  });
  await page.route(normalizePattern, async (route) => {
    observedRequests.push(`${route.request().method()} /api/line-items/normalize`);
    const payload = route.request().postDataJSON();
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "normalized", line_items: payload.line_items || [] }),
    });
  });

  // What the refreshed page found in this browser, read before the app's own script can change it.
  await page.addInitScript(() => {
    const key = window.sessionStorage.getItem("test-planted-copy-key");
    window.__plantedCopyAtBoot = key ? window.localStorage.getItem(key) : null;
    const clock = window.sessionStorage.getItem("test-page-clock");
    if (!clock) return;
    const PageDate = window.Date;
    const shift = PageDate.parse(clock) - PageDate.now();
    window.Date = class extends PageDate {
      constructor(...parts) { if (parts.length) super(...parts); else super(PageDate.now() + shift); }
      static now() { return PageDate.now() + shift; }
    };
  });

  // A copy with an interrupted job is not taken as saved, so each refresh saves it again. Answered here, as the app takes
  // at most 30 quote saves a minute.
  const savesPattern = "**/api/quote-sessions";
  await page.route(savesPattern, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const { session_id, expected_draft_version } = route.request().postDataJSON();
    return route.fulfill({ json: { status: "saved", quote_session: { session_id, draft_version: expected_draft_version, pricing_ledger: { revision: 0, rows: {} } } } });
  });

  try {
    for (const testCase of cases) {
      const before = await page.evaluate((candidate) => {
        const storageKey = tabRecordKey(QUOTE_SESSION_STORAGE_KEY);
        const saved = JSON.parse(window.localStorage.getItem(storageKey) || "{}");
        const currentScope = state.browserRecoveryScope;
        const quoteState = JSON.stringify({
          quoteBasis: saved.quoteBasis || {},
          quoteBasisSections: saved.quoteBasisSections || [],
          lineItems: saved.lineItems || [],
          outputRows: saved.outputRows || [],
          originalOutputRows: saved.originalOutputRows || [],
          basisConfirmed: Boolean(saved.basisConfirmed),
          downloadFile: saved.downloadFile || null,
          pdfFile: saved.pdfFile || null,
        });
        saved.activeAppView = "quote";
        saved.activeSidePanel = candidate.type === "draft" || candidate.type === "basis_chat" || candidate.type === "confirm_basis" ? "basis" : "output";
        saved.workflowStage = candidate.type === "draft" ? "analyzing" : candidate.type === "confirm_basis" ? "basis_review" : "generating";
        saved.restorableOverlay = candidate.type === "basis_chat" ? "basis_chat" : "";
        saved.activeJob = {
          id: candidate.id,
          type: candidate.type,
          phase: candidate.phase,
          browserRecoveryScope: currentScope,
          ...(candidate.type === "generate_pdf" ? { viewPdf: true } : {}),
        };
        if (candidate.type === "basis_chat") {
          // A whole Re message in progress on the first basis line, as the app saves one: anything less is refused
          // for its shape, whatever its age.
          const section = state.quoteBasisSections.find((entry) => entry.lines.length);
          if (!section) throw new Error("A saved Re message needs a basis line.");
          const line = section.lines[0];
          openBasisChatOverlay("line", { sectionId: section.id, lineIndex: 0, line: basisChatLineContext(line),
            quantity: line.quantity, unit: line.unit, quantityLabel: basisQuantityLabel(line) });
          const origin = basisChatProposalOrigin();
          const lineage = { ...newBasisChatLineage(), requestedJobId: candidate.id, serverJobId: candidate.phase === "running" ? candidate.id : null };
          saved.activeJob = { ...saved.activeJob, _operationVersion: BASIS_CHAT_OPERATION_VERSION, text: "Synthetic basis revision", proposalOrigin: origin, lineage };
          saved.basisChat = { ...basisChatBrowserSnapshot(), proposal: null, completionNotice: null,
            authorityOwner: { status: "running", origin, lineage }, busyOwnerId: lineage.clientOperationId };
          closeBasisChatOverlay(); // its window state is kept outside this copy and would open in the later cases
        }
        if (Object.prototype.hasOwnProperty.call(candidate, "startedAt")) saved.activeJob.startedAt = candidate.startedAt;
        if (candidate.wrongScope) saved.activeJob.browserRecoveryScope = `${currentScope}-other`;
        // Written as the page goes away, after any save the page still makes, so the refresh finds exactly this copy.
        const copy = JSON.stringify(saved);
        window.sessionStorage.setItem("test-planted-copy-key", storageKey);
        window.sessionStorage.setItem("test-page-clock", candidate.clock || "");
        window.addEventListener("pagehide", () => window.localStorage.setItem(storageKey, copy));
        return { quoteState, plantedJob: JSON.parse(copy).activeJob };
      }, testCase);
      const requestCountBefore = observedRequests.length;

      await page.reload({ waitUntil: "domcontentloaded" });
      await page.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
      const jobAtBoot = await page.evaluate(() => JSON.parse(window.__plantedCopyAtBoot || "{}").activeJob);
      if (!isDeepStrictEqual(jobAtBoot, before.plantedJob)) {
        throw new Error(`${testCase.label} was not in the saved copy at the refresh: ${JSON.stringify(jobAtBoot)}.`);
      }
      await page.waitForFunction(() => {
        const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}");
        return !state.activeJob && !saved.activeJob;
      }, null, { timeout: 15000 });
      await page.waitForTimeout(150);

      const after = await page.evaluate(() => {
        const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}");
        return {
          quoteState: JSON.stringify({
            quoteBasis: saved.quoteBasis || {},
            quoteBasisSections: saved.quoteBasisSections || [],
            lineItems: saved.lineItems || [],
            outputRows: saved.outputRows || [],
            originalOutputRows: saved.originalOutputRows || [],
            basisConfirmed: Boolean(saved.basisConfirmed),
            downloadFile: saved.downloadFile || null,
            pdfFile: saved.pdfFile || null,
          }),
          activeJob: saved.activeJob || null,
          busy: Boolean(state.isAnalysisRunning || state.isGenerating || state.isPreparingOutput),
          workflowStage: state.workflowStage,
          exportOverlayHidden: Boolean(document.querySelector("#excelGeneratingModal")?.hidden),
          basisChatOverlayHidden: Boolean(document.querySelector("#basisChatOverlay")?.hidden),
        };
      });

      const caseRequests = observedRequests.slice(requestCountBefore);
      if (testCase.resumes) {
        if (!caseRequests.includes(`GET /api/jobs/${testCase.id}`)) {
          problems.push(`${testCase.label} was not asked for: ${JSON.stringify(caseRequests)}.`);
        }
        continue;
      }
      if (caseRequests.length) {
        problems.push(`${testCase.label} resumed unexpectedly: ${JSON.stringify(caseRequests)}.`);
      }
      if (after.activeJob || after.busy || !after.exportOverlayHidden || !after.basisChatOverlayHidden) {
        problems.push(`${testCase.label} left unsafe recovery state: ${JSON.stringify(after)}.`);
      }
      if (["analyzing", "generating"].includes(after.workflowStage)) {
        problems.push(`${testCase.label} restored an unsafe running stage ${after.workflowStage}.`);
      }
      if (!isDeepStrictEqual(JSON.parse(after.quoteState), JSON.parse(before.quoteState))) {
        problems.push(`${testCase.label} mutated saved quote data during stale cleanup.`);
      }
    }
    if (problems.length) throw new Error(`Expired quote jobs:\n${problems.join("\n")}`);
  } finally {
    await page.unroute(savesPattern);
    await page.unroute(normalizePattern);
    await page.unroute(jobsPattern);
  }
}

async function verifyPricingReferenceSelectionCommitsOnCustomerNext(page) {
  const pendingValue = "local::pending-refresh-reference";

  const applied = await page.evaluate(async () => {
    const current = currentPricingReference();
    if (!current) throw new Error("Pricing-reference regression needs an applied reference.");
    state.quoteBasisSections = [{
      id: "retained-basis",
      title: "Retained basis",
      lines: [{ tag: "Include", text: "Retained basis line", include: true }],
    }];
    state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
    state.lineItems = [normalizeLineItem({
      section: "Retained basis",
      description: "Retained basis line",
      quantity: 1,
      unit: "lot",
      unit_price: 100,
      amount: 100,
    })];
    state.images = await Promise.all(state.images.map((image) => ensureContentFingerprint(image)));
    captureOriginalAnalysisSnapshot({ source: "playwright-pricing-reference-regression" });
    state.outputRows = [normalizeOutputRow({
      section: "Retained basis",
      description: "Retained output row",
      quantity: 1,
      unit: "lot",
      unit_price: 100,
      amount: 100,
    })];
    state.originalOutputRows = snapshotOutputRows(state.outputRows);
    state.basisConfirmed = true;
    setWorkflowStage("completed");
    setSidePanel("customer", { force: true });
    saveSessionState();
    await saveQuoteSessionDraftState({ quoteGenerated: true });
    state.pricingReferences.push({
      ...current,
      id: "pending-refresh-reference",
      label: "Pending Refresh Reference",
      source: "local",
      currency: "USD",
      tax: { label: "VAT", rate: 0.2 },
    });
    renderProfileOptions();
    return {
      value: pricingReferenceSelectValue(currentPricingReference()),
      pricingReferenceId: state.pricingReferenceId,
      currency: selectedPricingReferenceCurrency(),
      tax: selectedPricingReferenceTaxText(),
      basisCount: state.quoteBasisSections.length,
      outputCount: state.outputRows.length,
    };
  });
  if (!applied.basisCount || !applied.outputCount) {
    throw new Error("Pricing-reference regression fixture did not seed retained basis and Output state.");
  }


  await page.locator("#profileSelect").selectOption(pendingValue);
  const pendingState = await page.evaluate(() => ({
    pricingReferenceId: state.pricingReferenceId,
    basisCount: state.quoteBasisSections.length,
    outputCount: state.outputRows.length,
  }));
  if (pendingState.pricingReferenceId !== applied.pricingReferenceId || pendingState.basisCount !== applied.basisCount || pendingState.outputCount !== applied.outputCount) {
    throw new Error("Changing the pricing-reference dropdown applied or cleared quote state before Customer Next.");
  }
  const previewBasis = {
    currency: await page.locator("#customerDetailsPanel [data-reference-basis-currency]").innerText(),
    tax: await page.locator("#customerDetailsPanel [data-reference-basis-tax]").innerText(),
  };
  if (previewBasis.currency !== "USD" || previewBasis.tax !== "VAT 20%") {
    throw new Error("Reference basis cards did not preview the pending pricing reference: " + JSON.stringify(previewBasis));
  }

  await page.locator("#sideBackButton").click();
  await page.locator("#imageIntake.is-active").waitFor({ state: "visible", timeout: 15000 });
  await page.locator('button[data-side-panel="customer"]').click();
  await page.locator("#customerDetailsPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
  const keptAfterLeaving = {
    value: await page.locator("#profileSelect").inputValue(),
    currency: await page.locator("#customerDetailsPanel [data-reference-basis-currency]").innerText(),
    tax: await page.locator("#customerDetailsPanel [data-reference-basis-tax]").innerText(),
  };
  if (keptAfterLeaving.value !== pendingValue || keptAfterLeaving.currency !== "USD" || keptAfterLeaving.tax !== "VAT 20%") {
    throw new Error("Leaving Customer without Next lost the pricing reference staff picked: " + JSON.stringify(keptAfterLeaving));
  }

  await page.reload({ waitUntil: "domcontentloaded" });
  await page.locator("#customerDetailsPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
  const restored = await page.evaluate(() => ({
    pricingReferenceId: state.pricingReferenceId,
    selectedValue: elements.profileSelect.value,
    basisCount: state.quoteBasisSections.length,
    outputCount: state.outputRows.length,
  }));
  if (restored.pricingReferenceId !== applied.pricingReferenceId || restored.selectedValue !== applied.value || restored.basisCount !== applied.basisCount || restored.outputCount !== applied.outputCount) {
    throw new Error("Refresh persisted the pending pricing reference or lost retained quote state: " + JSON.stringify(restored));
  }

  await page.locator("#sideNextButton", { hasText: "Next: Quote Company" }).click();
  await page.locator("#quoteCompanyPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
  if (await page.locator("#quoteDependencyConfirmModal").isVisible()) {
    throw new Error("Unchanged pricing reference opened the destructive dependency warning.");
  }
  await page.locator("#sideNextButton", { hasText: "Next: Quote Basis" }).click();
  await page.locator("#quoteBasisPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
  const retainedAfterNoChange = await page.evaluate(() => ({
    basisCount: state.quoteBasisSections.length,
    outputCount: state.outputRows.length,
    analysisConfirmVisible: !elements.analysisConfirmModal.hidden,
  }));
  if (!retainedAfterNoChange.basisCount || !retainedAfterNoChange.outputCount || retainedAfterNoChange.analysisConfirmVisible) {
    throw new Error("Unchanged inputs did not preserve existing Basis and Output: " + JSON.stringify(retainedAfterNoChange));
  }

  await page.evaluate(() => {
    setSidePanel("customer", { force: true });
    const current = currentPricingReference();
    state.pricingReferences.push({
      ...current,
      id: "pending-refresh-reference",
      label: "Pending Refresh Reference",
      source: "local",
      currency: "USD",
      tax: { label: "VAT", rate: 0.2 },
    });
    renderProfileOptions();
  });
  await page.locator("#profileSelect").selectOption(pendingValue);
  await page.locator("#sideNextButton", { hasText: "Next: Quote Company" }).click();
  await page.locator("#quoteDependencyConfirmModal").waitFor({ state: "visible", timeout: 15000 });
  const warningText = await page.locator("#quoteDependencyConfirmText").innerText();
  if (!warningText.includes("clear the current Quote Basis and Output")) {
    throw new Error("Dependency warning did not explain the destructive scope: " + warningText);
  }
  await page.keyboard.press("Escape");
  await page.locator("#quoteDependencyConfirmModal").waitFor({ state: "hidden", timeout: 15000 });
  const cancelled = await page.evaluate(() => ({
    panel: state.activeSidePanel,
    pricingReferenceId: state.pricingReferenceId,
    basisCount: state.quoteBasisSections.length,
    outputCount: state.outputRows.length,
  }));
  if (cancelled.panel !== "customer" || cancelled.pricingReferenceId !== applied.pricingReferenceId || !cancelled.basisCount || !cancelled.outputCount) {
    throw new Error("Cancelling the dependency warning changed quote state: " + JSON.stringify(cancelled));
  }
  // #443 CU-02: cancelling puts the saved reference back in the select, so pick the new one again.
  const shownAfterCancel = await page.locator("#profileSelect").inputValue();
  if (shownAfterCancel === pendingValue) {
    throw new Error("Cancelling the dependency warning left the new pricing reference selected.");
  }
  await page.locator("#profileSelect").selectOption(pendingValue);

  await page.locator("#sideNextButton", { hasText: "Next: Quote Company" }).click();
  await page.locator("#quoteDependencyConfirmModal").waitFor({ state: "visible", timeout: 15000 });
  await page.locator("#confirmQuoteDependencyChangeButton").click();
  await page.locator("#quoteCompanyPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
  const committed = await page.evaluate(() => ({
    pricingReferenceId: state.pricingReferenceId,
    source: state.pricingReferenceSource,
    basisCount: state.quoteBasisSections.length,
    outputCount: state.outputRows.length,
    analysisConfirmVisible: !elements.analysisConfirmModal.hidden,
    dashboardSession: state.quoteSessions.find((session) => session.session_id === state.quoteSessionId) || null,
  }));
  if (committed.pricingReferenceId !== "pending-refresh-reference" || committed.source !== "local" || committed.basisCount !== 0 || committed.outputCount !== 0) {
    throw new Error("Confirmed pricing-reference change did not invalidate old generated state: " + JSON.stringify(committed));
  }
  if (committed.analysisConfirmVisible) {
    throw new Error("Confirmed pricing-reference invalidation unexpectedly opened Start Analysis.");
  }
  if (committed.dashboardSession?.status?.quote_generated) {
    throw new Error("Dashboard latest state still reported a generated quote after dependency invalidation.");
  }

  let releaseSave;
  let saveStarted = false;
  const savePattern = "**/api/quote-sessions";
  await page.route(savePattern, async (route) => {
    if (route.request().method() !== "POST") {
      await route.fallback();
      return;
    }
    saveStarted = true;
    await new Promise((resolve) => { releaseSave = resolve; });
    await route.fallback();
  });
  try {
    await page.locator("#sideNextButton", { hasText: "Start Analysis" }).click();
    await page.locator("#analysisConfirmModal").waitFor({ state: "visible", timeout: 2000 });
    if (saveStarted) {
      throw new Error("Start Analysis waited for a draft save before opening its confirmation dialog.");
    }
    await page.locator("#analysisConfirmCancelButton").click();
    await page.locator("#analysisConfirmModal").waitFor({ state: "hidden", timeout: 15000 });
  } finally {
    if (typeof releaseSave === "function") releaseSave();
    await page.unroute(savePattern);
  }
}
async function installMockProfiles(page) {
  await page.route("**/api/settings/pricing-references/synthetic-exhibition-fixture-pricing**", async (route) => {
    if (route.request().method() !== "GET") {
      await route.fallback();
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        pricing_reference: {
          id: "synthetic-exhibition-fixture-pricing",
          label: "Synthetic Exhibition Fixture Pricing",
          description: "Test-only pricing reference for the Playwright smoke.",
          source: "local",
          schema_version: 1,
          currency: "SGD",
          tax: { label: "GST", rate: 0.09 },
          item_count: 1,
          items: [{
            id: "synthetic-floor-needle-punch-carpet",
            section: "Floor Design",
            description: "Needle punch carpet in colour",
            unit_hint: "sqm",
            internal_cost: 10,
            markup_multiplier: 1.5,
            remarks: "Synthetic smoke fixture row",
          }],
        },
      }),
    });
  });
  await page.route("**/api/profiles", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        profiles: [{
          id: "synthetic-exhibition-fixture-template",
          label: "Synthetic Exhibition Fixture Template",
          description: "Test-only profile for the Playwright smoke.",
          default_pricing_reference: "synthetic-exhibition-fixture-pricing",
          default_quote_detail_preset: "synthetic-fixture-default",
          quote_detail_presets: [{
            id: "synthetic-fixture-default",
            name: "Synthetic Fallback Quote Company",
            details: {
              company: {
                name: "Synthetic Fallback Quote Company Pte Ltd",
                header_details: "Synthetic Fallback Quote Company Pte Ltd\n1 Synthetic Way\nSingapore 000001",
                logo_data_url: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII=",
              },
              quote_text: {
                payment_terms: ["70% synthetic deposit upon confirmation."],
                cheque_payee: "Synthetic Fallback Quote Company Pte Ltd",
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
          id: "synthetic-exhibition-fixture-pricing",
          label: "Synthetic Exhibition Fixture Pricing",
          source: "local",
          currency: "SGD",
          tax: { label: "GST", rate: 0.09 },
          item_count: 1,
          digest_sha256: "sha256:2685fa5d3f208d9df578a3dbed4fc2d14fb44c0d2f5d87b9e991a1409719a9b7",
          authority_items: [{
            id: "synthetic-floor-needle-punch-carpet",
            section: "Floor Design",
            description: "Needle punch carpet in colour",
            unit_hint: "sqm",
            sale_unit_price: 15,
          }],
        }],
        default_profile_id: "synthetic-exhibition-fixture-template",
        default_pricing_reference_id: "synthetic-exhibition-fixture-pricing",
        company_id: "default",
        workspace: {
          company: { id: "default", slug: "default", display_name: "Quote Generator Workspace" },
          workspace: { id: "default", slug: "default", display_name: "Quote Generator Workspace" },
          runtime_dependencies: {},
        },
      }),
    });
  });
}

async function saveSmokePricingReference(page, internalCost, updateExisting) {
  return page.evaluate(async ({ internalCost, updateExisting }) => postJson("/api/settings/pricing-references", {
    id: "synthetic-exhibition-fixture-pricing",
    label: "Synthetic Exhibition Fixture Pricing",
    source: "local",
    currency: "SGD",
    tax: { label: "GST", rate: 0.09 },
    items: [{
      id: "synthetic-floor-needle-punch-carpet",
      section: "Floor Design",
      description: "Needle punch carpet in colour",
      unit_hint: "sqm",
      internal_cost: internalCost,
      markup_multiplier: 1.5,
      remarks: "Synthetic smoke fixture row",
    }],
    update_existing: updateExisting,
    editing_reference_id: updateExisting ? "synthetic-exhibition-fixture-pricing" : "",
    ...(updateExisting ? { save_revision: (await getJson("/api/settings/pricing-references/synthetic-exhibition-fixture-pricing?source=local")).data.save_revision } : {}),
  }), { internalCost, updateExisting });
}

function g3PricingItems(multiplier = 1) {
  return [
    { id: "synthetic-g3-wall-light", section: "Lighting", description: "nos synthetic wall light", unit_hint: "nos", internal_cost: 20 * multiplier, markup_multiplier: 1.5, match_terms: ["wall light"] },
    { id: "synthetic-g3-ceiling-light", section: "Lighting", description: "nos synthetic ceiling light", unit_hint: "nos", internal_cost: 25 * multiplier, markup_multiplier: 2, match_terms: ["ceiling light"] },
    { id: "synthetic-g3-display-panel", section: "Displays", description: "nos synthetic display panel", unit_hint: "nos", internal_cost: 30 * multiplier, markup_multiplier: 2.5, match_terms: ["display panel"] },
    { id: "synthetic-g3-carpet-floor", section: "Floor Design", description: "sqm synthetic carpet floor", unit_hint: "sqm", internal_cost: 10 * multiplier, markup_multiplier: 1.5, match_terms: ["carpet floor"] },
  ];
}

async function saveG3PricingReference(page, id, label, items) {
  return page.evaluate(async ({ id, label, items }) => postJson("/api/settings/pricing-references", {
    id,
    label,
    description: "Synthetic G3 Playwright reference.",
    source: "local",
    currency: "SGD",
    tax: { label: "GST", rate: 0.09 },
    items,
    update_existing: false,
    editing_reference_id: "",
  }), { id, label, items });
}

async function verifyPricingReferenceImmediateRefresh(page) {
  const id = "synthetic-g3-pricing-refresh-042";
  const label = "Synthetic G3 Pricing Refresh";
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
  await page.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
  const initial = await saveG3PricingReference(page, id, label, g3PricingItems(1));
  if (!initial.ok || initial.data?.status !== "saved") {
    throw new Error(`Could not establish synthetic refresh reference: ${JSON.stringify(initial)}.`);
  }
  const started = await page.evaluate(async ({ id }) => {
    if (!await loadProfiles()) throw new Error("Initial pricing reference list refresh failed.");
    const reference = state.pricingReferences.find((item) => item.id === id && item.source === "local");
    if (!reference) throw new Error("Initial synthetic reference is absent from Settings options.");
    selectPricingReferenceOptionValue(pricingReferenceSelectValue(reference));
    return {
      digest: reference.digest_sha256,
      selected: elements.profileSelect.value,
      navigationCount: performance.getEntriesByType("navigation").length,
    };
  }, { id });

  const updated = await page.evaluate(async ({ id, label, items }) => {
    const columns = ["section", "description", "unit_hint", "internal_cost", "markup_multiplier"];
    const opened = await fetchPricingReferenceDetail(state.pricingReferences.find((item) => item.id === id && item.source === "local"));
    state.pricingReferenceSettingsMode = PRICING_REFERENCE_SETTINGS_MODE_MANAGE;
    showPricingReferenceInEditor(opened.reference, opened.revision);
    state.pendingPricingReference = pricingReferenceValidationResult(items, columns, 0, "Synthetic G3 Pricing Refresh");
    elements.pricingReferenceName.value = label;
    setPricingReferenceTaxControls({ label: "GST", rate: 0.09 });
    setPricingReferenceCurrencyControls("SGD");
    await savePricingReferenceFromModal({ preventDefault() {} });
    const current = state.pricingReferences.find((item) => item.id === id && item.source === "local");
    return {
      digest: current?.digest_sha256 || "",
      selected: elements.profileSelect.value,
      current: currentPricingReference()?.digest_sha256 || "",
      notice: state.pricingReferenceSavedNotice,
      errorCount: state.pendingPricingReference?.errors?.length ?? -1,
      navigationCount: performance.getEntriesByType("navigation").length,
      settingsOptionValues: [...elements.deletePricingReferenceSelect.options].map((option) => option.value),
    };
  }, { id, label, items: g3PricingItems(1.4) });
  if (
    !updated.digest
    || updated.digest === started.digest
    || updated.current !== updated.digest
    || updated.selected !== `local::${id}`
    || updated.navigationCount !== started.navigationCount
    || !updated.settingsOptionValues.includes(`local::${id}`)
  ) {
    throw new Error(`Same-id pricing reference save did not refresh both selectors immediately: ${JSON.stringify({ started, updated })}.`);
  }

  const deleted = await page.evaluate(async ({ id }) => {
    await deleteRepoPricingReference(id, "local");
    return {
      remaining: state.pricingReferences.some((item) => item.id === id && item.source === "local"),
      quoteOptionValues: [...elements.profileSelect.options].map((option) => option.value),
      settingsOptionValues: [...elements.deletePricingReferenceSelect.options].map((option) => option.value),
      review: state.quoteCommercialReview,
      navigationCount: performance.getEntriesByType("navigation").length,
    };
  }, { id });
  if (
    deleted.remaining
    || deleted.quoteOptionValues.includes(`local::${id}`)
    || deleted.settingsOptionValues.includes(`local::${id}`)
    || deleted.navigationCount !== started.navigationCount
  ) {
    throw new Error(`Pricing reference delete left a stale selector option: ${JSON.stringify(deleted)}.`);
  }

  const recreated = await saveG3PricingReference(page, id, label, g3PricingItems(2.1));
  if (!recreated.ok || recreated.data?.status !== "saved") {
    throw new Error(`Could not recreate synthetic same-id pricing reference: ${JSON.stringify(recreated)}.`);
  }
  const refreshed = await page.evaluate(async ({ id }) => {
    if (!await loadProfiles()) throw new Error("Recreated pricing reference list refresh failed.");
    const current = currentPricingReference();
    return {
      digest: current?.digest_sha256 || "",
      selected: elements.profileSelect.value,
      quoteOptionValues: [...elements.profileSelect.options].map((option) => option.value),
      settingsOptionValues: [...elements.deletePricingReferenceSelect.options].map((option) => option.value),
      review: state.quoteCommercialReview,
      navigationCount: performance.getEntriesByType("navigation").length,
    };
  }, { id });
  if (
    !refreshed.digest
    || refreshed.digest === updated.digest
    || !refreshed.quoteOptionValues.includes(`local::${id}`)
    || !refreshed.settingsOptionValues.includes(`local::${id}`)
    || refreshed.navigationCount !== started.navigationCount
  ) {
    throw new Error(`Same-id recreation did not replace the current object without a reload: ${JSON.stringify({ updated, refreshed })}.`);
  }
  return { savedDigest: updated.digest, recreatedDigest: refreshed.digest, deletedReview: deleted.review };
}

async function inspectG3ForensicEvidence(jobId, dataRoot = quoteDataRoot, evidenceDir = outputDir) {
  const code = String.raw`
import json, sys
from webapp import server
with server.forensic_store_for_auth_session(None) as store:
    run = store.run_for_job(sys.argv[1])
    evidence = {}
    for row in store.connection.execute(
        "select evidence_type, evidence_json from sqag_generation_evidence where run_id = ?",
        (run.get("run_id", ""),),
    ):
        evidence[row["evidence_type"]] = json.loads(row["evidence_json"])
    print(json.dumps({"run": run, "evidence": evidence}, sort_keys=True))
`;
  const inspected = spawnSync(pythonCommand(), ["-c", code, jobId], {
    cwd: root,
    encoding: "utf8",
    env: {
      ...process.env,
      APP_MODE: "local",
      QUOTE_DATA_ROOT: dataRoot,
      QUOTE_LOG_ROOT: path.join(evidenceDir, "server"),
      SQAG_LOCAL_PRICING_REFERENCES_ROOT: path.join(dataRoot, "pricing-references"),
    },
    timeout: 10000,
    windowsHide: true,
  });
  if (inspected.status !== 0) throw new Error(`Could not inspect synthetic Analyse evidence: ${inspected.stderr || inspected.stdout}`);
  return JSON.parse(inspected.stdout.trim());
}

async function verifyRun030DraftBoundary(page, dataRoot = quoteDataRoot, evidenceDir = outputDir) {
  const id = "synthetic-g3-pricing-binding-042";
  const label = "Synthetic G3 Pricing Binding";
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
  await page.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
  const saved = await saveG3PricingReference(page, id, label, g3PricingItems(1));
  if (!saved.ok || saved.data?.status !== "saved") {
    throw new Error(`Could not establish synthetic Analyse reference: ${JSON.stringify(saved)}.`);
  }
  await page.evaluate(async ({ id }) => {
    if (!await loadProfiles()) throw new Error("Analyse pricing reference list refresh failed.");
    const reference = state.pricingReferences.find((item) => item.id === id && item.source === "local");
    if (!reference || !selectPricingReferenceOptionValue(pricingReferenceSelectValue(reference))) {
      throw new Error("Synthetic Analyse pricing reference could not be selected.");
    }
  }, { id });

  const newQuoteButton = page.locator("#dashboardEmptyNewQuoteButton:not([disabled])");
  if (await newQuoteButton.isVisible()) await newQuoteButton.click();
  else await page.locator("#newQuoteButton:not([disabled])").click();
  await seedQuoteDraftFromTestFixture(page, {
    reference: {
      name: "synthetic-g3-booth-render.png",
      data_url: G3_SYNTHETIC_PNG_DATA_URL,
    },
  });
  await page.evaluate(async () => {
    setImageUploadStatus("1 synthetic booth render loaded.");
    const reference = state.pricingReferences.find((item) => item.id === "synthetic-g3-pricing-binding-042" && item.source === "local");
    if (!reference || !selectPricingReferenceOptionValue(pricingReferenceSelectValue(reference))) {
      throw new Error("Synthetic Analyse reference was lost before request start.");
    }
  });

  const acceptedJobs = [];
  const submittedMediaMatches = [];
  const onJobResponse = async (response) => {
    if (new URL(response.url()).pathname !== "/api/jobs" || response.request().method() !== "POST") return;
    try {
      const images = response.request().postDataJSON()?.payload?.images;
      submittedMediaMatches.push(Array.isArray(images) && images.length === 1
        && images[0].name === "synthetic-g3-booth-render.png"
        && images[0].type === "image/png" && images[0].size === G3_SYNTHETIC_PNG_SIZE
        // Saved with the quote just before, so it goes by its key and the server takes its own copy (#429).
        && images[0].data_url === "" && Boolean(images[0].session_file_key));
      acceptedJobs.push(await response.json());
    } catch { /* retain no response body */ }
  };
  page.on("response", onJobResponse);
  try {
    await page.locator("#sideNextButton", { hasText: "Next: Customer" }).click();
    await page.locator("#customerDetailsPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#sideNextButton", { hasText: "Next: Quote Company" }).click();
    await page.locator("#quoteCompanyPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
    await page.evaluate(({ dataUrl, size }) => {
      [
        [elements.headerDetails, "Synthetic G3 Quotation Co"],
        [elements.quoteCompanyName, "Synthetic G3 Quotation Co"],
        [elements.companySignatory, "Synthetic Test Signatory"],
        [elements.companyTitle, "Director"],
      ].forEach(([input, value]) => setInputValue(input, value));
      state.headerLogo = {
        name: "synthetic-g3-logo.png",
        type: "image/png",
        size,
        data_url: dataUrl,
      };
      renderHeaderLogoPreview();
      saveSessionState();
      syncControlStates();
    }, { dataUrl: G3_SYNTHETIC_PNG_DATA_URL, size: G3_SYNTHETIC_PNG_SIZE });
    await page.locator("#sideNextButton", { hasText: "Start Analysis" }).click();
    await page.locator("#analysisConfirmModal").waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#analysisConfirmStartButton").click();
    try {
      // The provider's 8 rows plus the 2 standard service rows every new quote offers.
      await page.waitForFunction(() => !state.isAnalysisRunning && state.workflowStage === "basis_review" && state.lineItems.length === 10, null, { timeout: 45000 });
      await page.waitForFunction(() => {
        const sessionId = safeQuoteSessionId(state.quoteSessionId || "");
        if (!sessionId || !quoteSessionDraftStateCanSave()) return false;
        const draftState = currentQuoteSessionDraftState();
        const draftFiles = sessionFileRecordsFromDraft();
        return quoteSessionDraftIsConfirmed(
          sessionId,
          quoteSessionDraftComparisonKey(draftState),
          draftFiles,
        );
      }, null, { timeout: 15000 });
    } catch (error) {
      const diagnostic = await page.evaluate(() => ({
        workflowStage: state.workflowStage,
        isAnalysisRunning: state.isAnalysisRunning,
        quoteSessionId: state.quoteSessionId,
        runContext: currentGenerationContext(),
        activeJob: state.activeJob ? {
          job_id: state.activeJob.job_id,
          status: state.activeJob.status,
          result_status: state.activeJob.result?.status,
          errors: state.activeJob.errors || state.activeJob.result?.errors || [],
        } : null,
        lineItemCount: state.lineItems.length,
        pricingReview: state.quoteCommercialReview,
      }));
      const latestJob = acceptedJobs[0]?.job_id
        ? await page.evaluate((jobId) => getJson(`/api/jobs/${encodeURIComponent(jobId)}`), acceptedJobs[0].job_id)
        : null;
      const jobs = acceptedJobs.map((job) => ({
        job_id: job?.job_id,
        status: job?.status,
        generation_run_id: job?.generation_run_id,
        result_status: job?.result?.status,
        errors: job?.errors || job?.result?.errors || [],
      }));
      throw new Error(`Synthetic Analyse did not reach Basis Review: ${JSON.stringify({ diagnostic, jobs, latestJob })}. ${error.message}`);
    }
  } finally {
    page.off("response", onJobResponse);
  }

  const browserResult = await page.evaluate(() => ({
    quoteSessionId: state.quoteSessionId,
    selected: { id: state.pricingReferenceId, source: state.pricingReferenceSource },
    currentReferenceDigest: currentPricingReference()?.digest_sha256 || "",
    commercialBasis: quoteCommercialSnapshotPricingBasis(),
    runContext: currentGenerationContext(),
    standardRows: state.lineItems.filter((row) => STANDARD_SERVICE_ROWS.some((standard) => standard.id === row.source_basis_line_id))
      .map((row) => [row.source_basis_line_id, row.pricing_authority?.variant, row.pricing_authority?.price]),
    standardRowIds: STANDARD_SERVICE_ROWS.map((standard) => standard.id),
    rows: state.lineItems.filter((row) => !STANDARD_SERVICE_ROWS.some((standard) => standard.id === row.source_basis_line_id)).map((row) => ({
      pricingKeyword: row.pricing_keyword,
      status: row.status,
      price: row.effective_unit_price,
      amount: row.pricing_basis_amount,
      authority: row.pricing_authority,
    })),
  }));
  const accepted = acceptedJobs.find((job) => job?.job_id && job?.generation_run_id);
  if (!accepted) throw new Error(`Analyse did not return durable job/run linkage: ${JSON.stringify(acceptedJobs)}.`);
  if (submittedMediaMatches.length !== 1 || !submittedMediaMatches[0]) {
    throw new Error("Synthetic Analyse did not submit the seeded PNG by its saved key.");
  }
  if (
    browserResult.selected.id !== id
    || browserResult.selected.source !== "local"
    || browserResult.currentReferenceDigest !== browserResult.commercialBasis?.digest
    || browserResult.runContext.run_id !== accepted.generation_run_id
    || browserResult.runContext.session_id !== browserResult.quoteSessionId
    || browserResult.rows.length !== 8
    || JSON.stringify(browserResult.standardRows) !== JSON.stringify(browserResult.standardRowIds.map((rowId) => [rowId, "included", 0]))
  ) {
    throw new Error(`Browser Analyse state is not bound to the selected reference/run: ${JSON.stringify(browserResult)}.`);
  }
  const expected = [30, 50, 75, 15];
  for (let index = 0; index < 4; index += 1) {
    const row = browserResult.rows[index];
    if (
      row.authority?.variant !== "catalog"
      || row.authority?.catalog_source !== "local"
      || row.authority?.catalog_digest !== browserResult.commercialBasis.digest
      || row.authority?.currency !== "SGD"
      || row.authority?.catalog_item_id !== row.pricingKeyword
      || row.price !== expected[index]
      || row.amount !== expected[index] * 2
    ) {
      throw new Error(`Exact provider selector ${index + 1} did not retain server price authority: ${JSON.stringify(row)}.`);
    }
  }
  for (const row of browserResult.rows.slice(4)) {
    const status = String(row.status || "").trim().toLowerCase();
    if (
      ["matched", "priced", "catalog", "resolved"].includes(status)
      || row.price !== undefined
      || row.amount !== undefined
      || row.authority?.variant !== "none"
    ) {
      throw new Error(`Custom provider line was priced or marked resolved: ${JSON.stringify(row)}.`);
    }
  }
  const feedback = await page.evaluate(async ({ runId, sessionId }) => getJson(
    `/api/feedback/context?run_id=${encodeURIComponent(runId)}&session_id=${encodeURIComponent(sessionId)}`,
  ), { runId: accepted.generation_run_id, sessionId: browserResult.quoteSessionId });
  if (
    !feedback.ok
    || feedback.data?.context?.run_id !== accepted.generation_run_id
    || feedback.data?.context?.session_id !== browserResult.quoteSessionId
  ) {
    throw new Error(`Feedback context could not resolve this Analyse run: ${JSON.stringify(feedback)}.`);
  }
  const persisted = await dashboardQuoteSessionDetail(page, browserResult.quoteSessionId);
  const draftState = persisted.quote_session?.draft_state || {};
  const persistedLines = (Array.isArray(draftState.lineItems) ? draftState.lineItems : [])
    .filter((row) => !browserResult.standardRowIds.includes(row.source_basis_line_id));
  const persistedPricing = persistedLines.map((row) => ({
    status: row.status,
    keyword: row.pricing_keyword,
    price: row.effective_unit_price ?? row.unit_price_override ?? row.catalog_unit_price ?? row.price,
    amount: row.pricing_basis_amount ?? row.amount,
    authority: row.pricing_authority ? {
      variant: row.pricing_authority.variant,
      source: row.pricing_authority.catalog_source,
      digest: row.pricing_authority.catalog_digest,
      currency: row.pricing_authority.currency,
      itemId: row.pricing_authority.catalog_item_id,
    } : null,
  }));
  const persistedExactRowsValid = persistedPricing.length === 8 && persistedPricing.slice(0, 4).every((row, index) => (
    row.authority?.variant === "catalog"
    && row.authority.source === "local"
    && row.authority.digest === browserResult.commercialBasis.digest
    && row.authority.currency === "SGD"
    && row.authority.itemId === browserResult.rows[index].pricingKeyword
    && row.price === expected[index]
    && row.amount === expected[index] * 2
  ));
  const persistedCustomRowsUnresolved = persistedPricing.slice(4).length === 4 && persistedPricing.slice(4).every((row) => (
    !["matched", "priced", "catalog", "resolved"].includes(String(row.status || "").trim().toLowerCase())
    && (row.price === undefined || row.price === null || row.price === "")
    && (row.amount === undefined || row.amount === null || row.amount === "")
    && row.authority?.variant === "none"
  ));
  if (
    persisted.status !== "ok"
    || draftState.quoteDetails?.commercial_snapshot?.pricing_basis?.digest !== browserResult.commercialBasis.digest
    || !persistedExactRowsValid
    || !persistedCustomRowsUnresolved
  ) {
    throw new Error(`Persisted draft lost the selected pricing authority: ${JSON.stringify({ persistedStatus: persisted.status, draftDigest: draftState.quoteDetails?.commercial_snapshot?.pricing_basis?.digest, lineCount: persistedLines.length, pricing: persistedPricing })}.`);
  }

  const forensic = await inspectG3ForensicEvidence(accepted.job_id, dataRoot, evidenceDir);
  const request = forensic.evidence?.request_manifest || {};
  const result = forensic.evidence?.result_summary || {};
  const counts = result.pricing_draft_counts || {};
  if (
    forensic.run?.run_id !== accepted.generation_run_id
    || forensic.run?.job_id !== accepted.job_id
    || forensic.run?.quote_session_id !== browserResult.quoteSessionId
    || request.pricing_reference_digest !== browserResult.commercialBasis.digest
    || request.attempt_number !== 1
    || request.catalogue_row_count !== 4
    || counts.raw_provider_row_count !== 8
    || counts.rows_carrying_pricing_keyword !== 8
    || counts.exact_authoritative_selector_match_count !== 4
    || counts.trusted_count_after_canonicalization !== 4
    || counts.post_normalization_authority_variant_counts?.catalog !== 4
    || JSON.stringify(forensic).includes("987654.32")
  ) {
    throw new Error(`Analyse forensic linkage or safe count evidence is incomplete: ${JSON.stringify({ run: forensic.run, request, counts })}.`);
  }
  const ownerUat = await verifyOwnerUatChecks(page, browserResult.quoteSessionId, evidenceDir);
  await page.evaluate(async (sessionId) => deleteQuoteSessionRecord(sessionId), browserResult.quoteSessionId);
  await page.evaluate(() => clearSessionState());
  return { jobId: accepted.job_id, runId: accepted.generation_run_id, rows: browserResult.rows.length, digest: browserResult.commercialBasis.digest, ownerUat };
}

async function verifyServerPricingReferenceReviewDurability(page) {
  let sessionId = "";
  const isolatedContext = await page.context().browser().newContext({ viewport: { width: 1365, height: 768 } });
  const expectedDigest = "sha256:2685fa5d3f208d9df578a3dbed4fc2d14fb44c0d2f5d87b9e991a1409719a9b7";
  try {
    page = await isolatedContext.newPage();
    await installMockProfiles(page);
    // This check creates a real catalogue and changes its digest. Use its
    // persisted catalogue details when the browser validates the selection.
    await page.unroute("**/api/settings/pricing-references/synthetic-exhibition-fixture-pricing**");
    await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
    await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
    await page.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
    const savedA = await saveSmokePricingReference(page, 10, false);
    if (!savedA.ok || savedA.data?.status !== "saved") {
      throw new Error(`Could not establish smoke pricing catalogue A: ${JSON.stringify(savedA)}.`);
    }
    const emptyNewQuoteButton = page.locator("#dashboardEmptyNewQuoteButton:not([disabled])");
    if (await emptyNewQuoteButton.isVisible()) await emptyNewQuoteButton.click();
    else await page.locator("#newQuoteButton:not([disabled])").click();
    await seedQuoteDraftFromTestFixture(page);
    await page.locator("#sideNextButton", { hasText: "Next: Customer" }).click();
    await page.locator("#customerDetailsPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
    await page.waitForFunction(() => Boolean(state.quoteSessionId && state.quoteCommercialSnapshot?.pricing_basis?.digest), null, { timeout: 15000 });

    const established = await page.evaluate(async () => {
      const selected = currentPricingReference();
      const { reference: detail } = await fetchPricingReferenceDetail(selected);
      if (!samePricingReferenceBasis(pricingReferenceAuthorityBasis(selected), pricingReferenceAuthorityBasis(detail))
        || !pricingReferenceCatalogItem(detail, "synthetic-floor-needle-punch-carpet")) {
        throw new Error("Catalogue A fixture lacks the current priced catalogue detail.");
      }
      state.pricingReferences = state.pricingReferences.map((reference) => reference === selected ? detail : reference);
      // The operator's catalogue selection on a stable row; Confirm records it with the server ledger.
      state.quoteBasisSections = normalizeQuoteBasisSections([{
        id: "smoke-floor",
        title: "Floor Design",
        lines: [{
          id: "smoke-floor-carpet",
          tag: "Include",
          text: "Needle punch carpet in colour",
          include: true,
          quantity: 2,
          unit: "sqm",
          pricing_keyword: "synthetic-floor-needle-punch-carpet",
        }],
      }]);
      state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
      state.lineItems = [normalizeLineItem({
        section: "Floor Design",
        quantity: 2,
        unit: "sqm",
        description: "Needle punch carpet in colour",
        pricing_keyword: "synthetic-floor-needle-punch-carpet",
        source_basis_line_id: "smoke-floor-carpet",
      })];
      const baselineId = await ensureQuoteSession({ synchronizeDraft: true });
      if (!baselineId || !validQuoteDraftVersion(state.pricingDraftVersion)) {
        throw new Error("Catalogue A fixture has no acknowledged draft to select from.");
      }
      const normalized = await refreshLineItemsFromServer();
      if (!normalized.ok) throw new Error(`Catalogue A normalization failed: ${JSON.stringify(normalized.data)}.`);
      captureOriginalAnalysisSnapshot({ source: "playwright-server-review-durability" });
      refreshOutputRowsFromLineItems();
      state.originalOutputRows = snapshotOutputRows(state.outputRows);
      state.basisConfirmed = true;
      setWorkflowStage("completed");
      setSidePanel("output", { force: true });
      const saved = await saveQuoteSessionDraftState({ quoteGenerated: true });
      if (!saved?.session_id) throw new Error("Catalogue A quote session was not saved.");
      return {
        sessionId: state.quoteSessionId,
        lifecycle: state.quoteCommercialLifecycle,
        snapshot: state.quoteCommercialSnapshot,
        lineItem: state.lineItems[0],
        output: JSON.stringify(state.outputRows),
      };
    });
    sessionId = established.sessionId;
    if (
      established.lifecycle !== "NEW_UNINITIALISED"
      || established.snapshot?.pricing_basis?.digest !== expectedDigest
      || established.lineItem?.catalog_unit_price !== 15
      || established.lineItem?.pricing_basis_amount !== 30
      || established.lineItem?.approved_quote_amount !== 30
    ) {
      throw new Error(`Catalogue A quote was not established with the expected authority: ${JSON.stringify(established)}.`);
    }

    const savedB = await saveSmokePricingReference(page, 11, true);
    if (!savedB.ok || savedB.data?.status !== "saved") {
      throw new Error(`Could not switch smoke pricing catalogue to B: ${JSON.stringify(savedB)}.`);
    }
    const mismatch = await page.evaluate(async () => postJson(
      "/api/line-items/normalize",
      buildLineItemNormalizePayload(),
    ));
    if (mismatch.ok || mismatch.status !== 400) {
      throw new Error(`Catalogue B should reject the saved A basis: ${JSON.stringify(mismatch)}.`);
    }
    const review = mismatch.data?.quoteCommercialReview;
    if (
      !review
      || review.schema !== "swooshz.quote-commercial-review.v1"
      || review.version !== 1
      || review.status !== "REVIEW_REQUIRED"
      || review.reason_code !== "pricing_reference_digest_mismatch"
      || review.blocked_identity?.id !== "synthetic-exhibition-fixture-pricing"
      || review.blocked_identity?.source !== "local"
    ) {
      throw new Error(`Catalogue B rejection did not return the canonical review: ${JSON.stringify(mismatch)}.`);
    }
    const adopted = await page.evaluate(() => {
      const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}");
      return {
        review: state.quoteCommercialReview,
        persistedReview: saved.quoteCommercialReview,
        snapshot: state.quoteCommercialSnapshot,
        output: JSON.stringify(state.outputRows),
      };
    });
    if (
      JSON.stringify(stableJson(adopted.review)) !== JSON.stringify(stableJson(review))
      || JSON.stringify(stableJson(adopted.persistedReview)) !== JSON.stringify(stableJson(review))
      || adopted.snapshot?.pricing_basis?.digest !== expectedDigest
      || adopted.output !== established.output
    ) {
      throw new Error(`The client did not durably adopt the server review while preserving A: ${JSON.stringify(adopted)}.`);
    }
    const persisted = await dashboardQuoteSessionDetail(page, sessionId);
    const persistedDraft = persisted.quote_session?.draft_state || {};
    // Nothing was changed on the page, so the server keeps the finished quote with its total and only this tab holds the review (#250).
    if (
      persisted.status !== "ok"
      || persistedDraft.quoteCommercialReview
      || !(persisted.quote_session.commercials?.grand_total > 0)
      || persistedDraft.quoteDetails?.commercial_snapshot?.pricing_basis?.digest !== expectedDigest
    ) {
      throw new Error(`The refused request changed the saved quote: ${JSON.stringify(persisted)}.`);
    }

    const restoredA = await saveSmokePricingReference(page, 10, true);
    if (!restoredA.ok || restoredA.data?.status !== "saved") {
      throw new Error(`Could not restore smoke pricing catalogue A: ${JSON.stringify(restoredA)}.`);
    }
    const refreshedCatalogue = await page.evaluate(async () => {
      await loadProfiles();
      return {
        review: state.quoteCommercialReview,
        snapshot: state.quoteCommercialSnapshot,
        selected: currentPricingReference()?.id || "",
      };
    });
    if (
      JSON.stringify(stableJson(refreshedCatalogue.review)) !== JSON.stringify(stableJson(review))
      || refreshedCatalogue.snapshot?.pricing_basis?.digest !== expectedDigest
      || refreshedCatalogue.selected !== "synthetic-exhibition-fixture-pricing"
    ) {
      throw new Error(`Catalogue refresh silently recovered the review: ${JSON.stringify(refreshedCatalogue)}.`);
    }

    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
    await page.waitForFunction(() => state.quoteSessionRestoreBusy === false, null, { timeout: 15000 });

    const reloaded = await page.evaluate(() => ({
      review: state.quoteCommercialReview,
      snapshot: state.quoteCommercialSnapshot,
      output: JSON.stringify(state.outputRows),
    }));
    if (
      JSON.stringify(stableJson(reloaded.review)) !== JSON.stringify(stableJson(review))
      || reloaded.snapshot?.pricing_basis?.digest !== expectedDigest
      || reloaded.output !== established.output
    ) {
      throw new Error(`Reload did not preserve the server-issued review: ${JSON.stringify(reloaded)}.`);
    }
    const blockedAfterRestore = await page.evaluate(async () => postJson(
      "/api/line-items/normalize",
      buildLineItemNormalizePayload(),
    ));
    if (!blockedAfterRestore.data?.quoteCommercialReview || blockedAfterRestore.ok) {
      throw new Error(`Catalogue A should remain review-locked after reload: ${JSON.stringify(blockedAfterRestore)}.`);
    }
    const blockedGeneration = await page.evaluate(async () => postJson("/api/jobs", {
      type: "generate",
      payload: buildPayload(),
    }));
    if (!blockedGeneration.data?.quoteCommercialReview || blockedGeneration.ok) {
      throw new Error(`Generation should remain review-locked after catalogue restoration: ${JSON.stringify(blockedGeneration)}.`);
    }

    await page.locator('button[data-side-panel="customer"]:not([disabled])').click();
    await page.locator("#customerDetailsPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#profileSelect").click();
    const afterPointerOpen = await page.evaluate(() => ({
      review: state.quoteCommercialReview,
      intent: state.pricingReferenceSelectionIntent,
      selectedValue: elements.profileSelect.value,
    }));
    if (
      JSON.stringify(stableJson(afterPointerOpen.review)) !== JSON.stringify(stableJson(review))
      || afterPointerOpen.intent !== null
      || afterPointerOpen.selectedValue !== "" // nothing is chosen until staff choose (#250)
    ) {
      throw new Error(`Opening the one-reference selector changed recovery state: ${JSON.stringify(afterPointerOpen)}.`);
    }
    await page.locator("#profileSelect").press("Escape");
    await page.locator("#profileSelect").focus();
    await page.locator("#profileSelect").press("ArrowDown");
    const afterKeyboardReselection = await page.evaluate(() => ({
      review: state.quoteCommercialReview,
      intent: state.pricingReferenceSelectionIntent,
      selectedValue: elements.profileSelect.value,
    }));
    if (
      JSON.stringify(stableJson(afterKeyboardReselection.review)) !== JSON.stringify(stableJson(review))
      || JSON.stringify(stableJson(afterKeyboardReselection.intent)) !== JSON.stringify(stableJson({
        id: "synthetic-exhibition-fixture-pricing",
        source: "local",
      }))
      || afterKeyboardReselection.selectedValue !== "local::synthetic-exhibition-fixture-pricing"
    ) {
      throw new Error(`Ordinary keyboard reselection did not establish explicit intent: ${JSON.stringify(afterKeyboardReselection)}.`);
    }
    await page.locator("#sideNextButton", { hasText: "Next: Quote Company" }).click();
    await page.locator("#quoteCompanyPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
    const recovered = await page.evaluate(async () => {
      const normalized = await refreshLineItemsFromServer();
      return {
        ok: normalized.ok,
        status: normalized.data?.status,
        review: state.quoteCommercialReview,
        lifecycle: state.quoteCommercialLifecycle,
        snapshot: state.quoteCommercialSnapshot,
      };
    });
    if (
      !recovered.ok
      || recovered.status !== "normalized"
      || recovered.review !== null
      || recovered.lifecycle !== "RECOVERED"
      || recovered.snapshot?.pricing_basis?.digest !== expectedDigest
    ) {
      throw new Error(`Committed Customer reselection did not recover the quote: ${JSON.stringify(recovered)}.`);
    }
  } finally {
    sessionId = sessionId || await page.evaluate(() => state.quoteSessionId).catch(() => "");
    if (sessionId) {
      await page.evaluate(async (id) => deleteQuoteSessionRecord(id), sessionId).catch(() => {});
    }
    await page.evaluate(() => clearSessionState()).catch(() => {});
    await isolatedContext.close().catch(() => {});
  }
}

async function verifyFreshPricingAuthorityInitializesBeforeCustomer(page, screenshotPath = "") {
  let sessionId = "";
  try {
    await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
    await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
    await page.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
    const emptyNewQuoteButton = page.locator("#dashboardEmptyNewQuoteButton:not([disabled])");
    if (await emptyNewQuoteButton.isVisible()) await emptyNewQuoteButton.click();
    else await page.locator("#newQuoteButton:not([disabled])").click();
    await page.locator("#imageIntake.is-active").waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#imageInput").setInputFiles({
      name: "v3-authority-render.png",
      mimeType: "image/png",
      buffer: Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII=", "base64"),
    });
    await page.locator("#fileList .file-item", { hasText: "v3-authority-render.png" }).waitFor({ state: "visible", timeout: 15000 });
    await page.waitForFunction(() => {
      try {
        const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "null");
        return Boolean(saved && saved.activeAppView === "quote" && saved.quoteCommercialLifecycle === "NEW_UNINITIALISED");
      } catch {
        return false;
      }
    }, null, { timeout: 15000 });
    const beforeCustomer = await page.evaluate(() => {
      const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "null");
      return {
        stateSnapshot: state.quoteCommercialSnapshot,
        persistedSnapshot: saved?.quoteDetails?.commercial_snapshot || null,
        lifecycle: state.quoteCommercialLifecycle,
        sessionId: state.quoteSessionId,
      };
    });
    if (beforeCustomer.stateSnapshot || beforeCustomer.persistedSnapshot || beforeCustomer.sessionId) {
      throw new Error(`Fresh authority was serialized before Customer initialization: ${JSON.stringify(beforeCustomer)}.`);
    }

    await page.locator("#sideNextButton", { hasText: "Next: Customer" }).click();
    await page.locator("#customerDetailsPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
    await page.waitForFunction(() => Boolean(
      state.pricingReferenceId
      && state.pricingReferenceSource
      && state.quoteCommercialSnapshot?.pricing_basis?.id
      && state.quoteCommercialSnapshot?.pricing_basis?.digest
    ), null, { timeout: 15000 });
    const afterCustomer = await page.evaluate(() => {
      const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "null");
      return {
        lifecycle: state.quoteCommercialLifecycle,
        review: state.quoteCommercialReview,
        pricingReferenceId: state.pricingReferenceId,
        pricingReferenceSource: state.pricingReferenceSource,
        selectedValue: elements.profileSelect.value,
        selectedLabel: elements.profileSelect.selectedOptions[0]?.textContent || "",
        sourceBadge: elements.pricingReferenceSourceBadge.textContent,
        referenceCurrencies: Array.from(document.querySelectorAll("[data-reference-basis-currency]"), element => element.textContent),
        referenceTaxes: Array.from(document.querySelectorAll("[data-reference-basis-tax]"), element => element.textContent),
        snapshot: state.quoteCommercialSnapshot,
        persistedSnapshot: saved?.quoteDetails?.commercial_snapshot || null,
        sessionId: state.quoteSessionId,
      };
    });
    const expectedValue = "local::synthetic-exhibition-fixture-pricing";
    if (
      afterCustomer.lifecycle !== "NEW_UNINITIALISED"
      || afterCustomer.review
      || afterCustomer.pricingReferenceId !== "synthetic-exhibition-fixture-pricing"
      || afterCustomer.pricingReferenceSource !== "local"
      || afterCustomer.selectedValue !== expectedValue
      || !afterCustomer.selectedLabel.includes("Synthetic Exhibition Fixture Pricing")
      || afterCustomer.sourceBadge !== "Local catalog"
      || !afterCustomer.referenceCurrencies.length
      || afterCustomer.referenceCurrencies.some(value => value !== "SGD")
      || !afterCustomer.referenceTaxes.length
      || afterCustomer.referenceTaxes.some(value => value !== "GST 9%")
      || afterCustomer.snapshot?.pricing_basis?.id !== "synthetic-exhibition-fixture-pricing"
      || afterCustomer.snapshot?.pricing_basis?.source !== "local"
      || afterCustomer.snapshot?.pricing_basis?.currency !== "SGD"
      || afterCustomer.snapshot?.pricing_basis?.digest !== "sha256:2685fa5d3f208d9df578a3dbed4fc2d14fb44c0d2f5d87b9e991a1409719a9b7"
      || afterCustomer.persistedSnapshot?.pricing_basis?.id !== "synthetic-exhibition-fixture-pricing"
      || afterCustomer.persistedSnapshot?.pricing_basis?.digest !== afterCustomer.snapshot?.pricing_basis?.digest
    ) {
      throw new Error(`Fresh authority did not initialize and persist the configured reference at Customer: ${JSON.stringify(afterCustomer)}.`);
    }
    if (screenshotPath) {
      await page.locator("#excelGeneratingModal").waitFor({ state: "hidden", timeout: 15000 });
      await page.screenshot({ path: screenshotPath });
    }
    sessionId = afterCustomer.sessionId;
  } finally {
    await page.evaluate(async () => {
      clearQuoteSessionDraftSaveTimer();
      const pendingSaves = [quoteSessionInitialSavePromise, quoteSessionDraftSavePromise].filter(Boolean);
      await Promise.all(pendingSaves.map((pendingSave) => pendingSave.catch(() => null)));
    }).catch(() => {});
    sessionId = sessionId || await page.evaluate(() => state.quoteSessionId).catch(() => "");
    if (sessionId) {
      await page.evaluate(async (id) => {
        await deleteQuoteSessionRecord(id);
      }, sessionId).catch(() => {});
    }
    await page.evaluate(() => clearSessionState()).catch(() => {});
  }
}

async function verifyRun639PricingAuthorityRestorationAndPresentation(page) {
  const result = await page.evaluate(() => {
    const original = {
      pricingReferences: state.pricingReferences,
      pricingReferenceId: state.pricingReferenceId,
      pricingReferenceSource: state.pricingReferenceSource,
    };
    const reference = {
      id: "synthetic-exhibition-fixture-pricing",
      source: "local",
      currency: "SGD",
      digest_sha256: "sha256:2685fa5d3f208d9df578a3dbed4fc2d14fb44c0d2f5d87b9e991a1409719a9b7",
      items: [{
        id: "synthetic-floors-synthetic-carpet-tile",
        section: "Synthetic Floors",
        description: "sqm synthetic carpet tile",
        unit_hint: "sqm",
        sale_unit_price: 14.4,
      }],
    };
    const item = reference.items[0];
    try {
      state.pricingReferences = [reference];
      state.pricingReferenceId = reference.id;
      state.pricingReferenceSource = reference.source;
      const catalogContext = {
        source_basis_line_id: "",
        section: item.section,
        description: `[ ${item.description} ]`,
        unit: item.unit_hint,
        pricing_keyword: item.id,
      };
      const catalogAuthority = buildPricingAuthority("catalog", catalogContext, {
        reference,
        catalogItem: item,
        price: item.sale_unit_price,
      });
      const rawCatalog = {
        ...catalogContext,
        description: item.description,
        quantity: 2,
        pricing_reference_description: item.description,
        catalog_description: item.description,
        pricing_authority: catalogAuthority,
        unit_price_override: 999,
        effective_unit_price: 999,
        catalog_unit_price: 999,
      };
      const normalizedCatalog = normalizeOutputRow(rawCatalog);
      const restoredCatalog = normalizeRestoredPricingRow({ ...rawCatalog, unit_price_override: 999 }, normalizeOutputRow);
      if (
        normalizedCatalog.pricing_authority?.variant !== "catalog"
        || normalizedCatalog.effective_unit_price !== 14.4
        || normalizedCatalog.amount !== 28.8
        || restoredCatalog.pricing_authority?.variant !== "catalog"
        || restoredCatalog.effective_unit_price !== 14.4
        || restoredCatalog.amount !== 28.8
      ) {
        throw new Error(`Catalog authority did not survive presentation/restoration: ${JSON.stringify({ normalizedCatalog, restoredCatalog })}.`);
      }
      const staleCatalog = normalizeOutputRow({
        ...rawCatalog,
        pricing_authority: { ...catalogAuthority, catalog_item_id: "missing-item" },
      });
      if (staleCatalog.pricing_authority?.variant !== "historical" || effectiveOutputUnitPrice(staleCatalog) !== null) {
        throw new Error(`Stale catalog authority was not fail-closed: ${JSON.stringify(staleCatalog)}.`);
      }

      const manualRow = {
        source_basis_line_id: "",
        section: "Custom",
        description: "Operator-approved custom row",
        quantity: 1,
        unit: "lot",
        pricing_keyword: "",
      };
      const manualAuthority = buildPricingAuthority("manual", manualRow, { reference, price: 77 });
      for (const override of [77, 999, "0x10", [999]]) {
        const restored = normalizeRestoredPricingRow({
          ...manualRow,
          pricing_authority: manualAuthority,
          unit_price_override: override,
          effective_unit_price: override,
          pricing_basis_amount: 999,
        }, normalizeOutputRow);
        if (
          restored.pricing_authority?.variant !== "manual"
          || restored.unit_price_override !== 77
          || restored.effective_unit_price !== 77
          || restored.amount !== 77
        ) {
          throw new Error(`Manual restoration was overridden by numeric residue ${JSON.stringify(override)}: ${JSON.stringify(restored)}.`);
        }
      }
      const explicitEdit = synchronizeOwnedOutputRowPrice(
        { ...manualRow, unit_price_override: "77" },
        "77",
        { force: true },
      );
      if (explicitEdit.pricing_authority?.variant !== "manual" || explicitEdit.unit_price_override !== 77) {
        throw new Error(`Explicit manual price creation did not use the strict authority boundary: ${JSON.stringify(explicitEdit)}.`);
      }
      const rejectedEdit = synchronizeOwnedOutputRowPrice(
        { ...manualRow, unit_price_override: "0x10" },
        "0x10",
        { force: true },
      );
      if (Object.prototype.hasOwnProperty.call(rejectedEdit, "pricing_authority")) {
        throw new Error(`Invalid explicit manual price created authority: ${JSON.stringify(rejectedEdit)}.`);
      }
      const legacy = normalizeRestoredPricingRow({
        ...manualRow,
        unit_price_override: 999,
        effective_unit_price: 999,
        pricing_basis_amount: 999,
      }, normalizeOutputRow);
      if (
        legacy.pricing_authority?.variant !== "historical"
        || effectiveOutputUnitPrice(legacy) !== null
        || legacy.amount !== ""
      ) {
        throw new Error(`Legacy numeric residue was trusted during restoration: ${JSON.stringify(legacy)}.`);
      }
      const includedAuthority = buildPricingAuthority("included", { ...manualRow, price_mode: "Included" }, { reference });
      const included = normalizeRestoredPricingRow({
        ...manualRow,
        price_mode: "Included",
        display_price: "Included",
        pricing_authority: includedAuthority,
        unit_price_override: 999,
        effective_unit_price: 999,
      }, normalizeOutputRow);
      if (
        included.pricing_authority?.variant !== "included"
        || included.amount !== 0
        || included.unit_price_override !== ""
        || Object.prototype.hasOwnProperty.call(included, "effective_unit_price")
      ) {
        throw new Error(`Included restoration was not preserved: ${JSON.stringify(included)}.`);
      }
      if (
        pricingAuthorityVersionIsValid(true)
        || pricingAuthorityNumber("1\u0662") !== null
        || pricingAuthorityNumber("77%") !== null
        || canonicalPricingAuthorityText("a\u001cb") !== "a b"
        || canonicalPricingAuthorityText("a\ufeffb") !== "a b"
        || canonicalPricingAuthorityText("e\u0301  item") !== "\u00e9 item"
      ) {
        throw new Error("Browser authority schema, decimal, or whitespace contract diverged.");
      }
      return { catalogPrice: normalizedCatalog.effective_unit_price, catalogAmount: normalizedCatalog.amount };
    } finally {
      state.pricingReferences = original.pricingReferences;
      state.pricingReferenceId = original.pricingReferenceId;
      state.pricingReferenceSource = original.pricingReferenceSource;
    }
  });
  if (result.catalogPrice !== 14.4 || result.catalogAmount !== 28.8) {
    throw new Error(`Run-639 browser authority smoke returned an unexpected result: ${JSON.stringify(result)}.`);
  }
}

async function verifyRecoveredTemplateOwnerFailsClosed(page) {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
  await page.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
  const result = await page.evaluate(() => {
    const original = {
      profiles: structuredClone(state.profiles),
      companyProfiles: structuredClone(state.companyProfiles),
      profileId: state.profileId,
      defaultProfileId: state.defaultProfileId,
      quoteCommercialLifecycle: state.quoteCommercialLifecycle,
      selectedPresetValue: state.selectedPresetValue,
      presetSelectValue: elements.presetSelect.value,
      lastSelection: window.localStorage.getItem(LAST_SELECTION_STORAGE_KEY),
    };
    const ownerBProfiles = [{
      id: "owner-b",
      label: "Owner B",
      default_quote_detail_preset: "shared",
      quote_detail_presets: [{ id: "shared", name: "Owner B Shared", details: {} }],
    }];
    try {
      state.profiles = ownerBProfiles;
      state.companyProfiles = [];
      state.profileId = "owner-a";
      state.defaultProfileId = "owner-a";
      state.quoteCommercialLifecycle = "RECOVERED";
      state.selectedPresetValue = "profile:owner-a:shared";
      elements.presetSelect.value = "profile:owner-b:shared";
      window.localStorage.setItem(LAST_SELECTION_STORAGE_KEY, JSON.stringify({
        browserRecoveryScope: currentBrowserRecoveryScope(),
        presetValue: "profile:owner-b:shared",
      }));

      renderPresetOptions();
      const afterRender = {
        selected: state.selectedPresetValue,
        domValue: elements.presetSelect.value,
      };
      loadDefaultProfilePreset();
      const afterDefault = {
        selected: state.selectedPresetValue,
        domValue: elements.presetSelect.value,
      };
      loadConfiguredProfilePreset();
      const afterConfigured = {
        selected: state.selectedPresetValue,
        domValue: elements.presetSelect.value,
      };
      let generationPayload = null;
      let generationPayloadError = "";
      try {
        generationPayload = buildPayload({ includeDraftContext: false });
      } catch (error) {
        generationPayloadError = String(error?.message || error);
      }
      const recoveredGenerationProfileId = generationProfileIdForPayload();
      const recoveredSessionProfileId = currentQuoteSessionPayload().quote_company_profile?.id || "";
      const recoveredSnapshot = buildSessionSnapshot();

      window.localStorage.removeItem(LAST_SELECTION_STORAGE_KEY);
      state.quoteCommercialLifecycle = "NEW_UNINITIALISED";
      state.selectedPresetValue = "";
      elements.presetSelect.value = "";
      state.profileId = "owner-b";
      state.defaultProfileId = "owner-b";
      renderPresetOptions();
      loadDefaultProfilePreset({ preferLastSelection: false });
      const normalNewQuote = {
        selected: state.selectedPresetValue,
        domValue: elements.presetSelect.value,
        generationProfileId: generationProfileIdForPayload(),
      };
      return {
        afterRender,
        afterDefault,
        afterConfigured,
        generationProfileId: recoveredGenerationProfileId,
        generationPayloadId: generationPayload?.profile_id || "",
        recoveredSessionProfileId,
        generationPayloadError,
        recoveredSnapshotSelected: recoveredSnapshot.selectedPresetValue,
        normalNewQuote,
      };
    } finally {
      state.profiles = original.profiles;
      state.companyProfiles = original.companyProfiles;
      state.profileId = original.profileId;
      state.defaultProfileId = original.defaultProfileId;
      state.quoteCommercialLifecycle = original.quoteCommercialLifecycle;
      state.selectedPresetValue = original.selectedPresetValue;
      elements.presetSelect.value = original.presetSelectValue;
      if (original.lastSelection === null) window.localStorage.removeItem(LAST_SELECTION_STORAGE_KEY);
      else window.localStorage.setItem(LAST_SELECTION_STORAGE_KEY, original.lastSelection);
    }
  });
  for (const phase of ["afterRender", "afterDefault", "afterConfigured"]) {
    if (result[phase].selected !== "profile:owner-a:shared" || result[phase].domValue !== "") {
      throw new Error(`Recovered template owner changed during ${phase}: ${JSON.stringify(result)}.`);
    }
  }
  if (result.generationProfileId || result.generationPayloadId || result.recoveredSessionProfileId || result.generationPayloadError) {
    throw new Error(`Recovered missing template owner was not fail-closed for generation: ${JSON.stringify(result)}.`);
  }
  if (result.recoveredSnapshotSelected !== "profile:owner-a:shared") {
    throw new Error(`Recovered template owner identity was not preserved in the session snapshot: ${JSON.stringify(result)}.`);
  }
  if (
    result.normalNewQuote.selected !== "profile:owner-b:shared"
    || result.normalNewQuote.domValue !== "profile:owner-b:shared"
    || result.normalNewQuote.generationProfileId !== "profile:owner-b"
  ) {
    throw new Error(`Normal new-quote profile selection did not remain functional: ${JSON.stringify(result)}.`);
  }
}

async function currentQuoteSessionId(page) {
  return page.evaluate(() => {
    try {
      const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}");
      return String(saved.quoteSessionId || "");
    } catch {
      return "";
    }
  });
}

// Another sign-in's copy and files, seeded into this tab's records (#209: each tab keeps its own).
async function seedForeignBrowserRecovery(page) {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
  await page.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
  const seeded = await page.evaluate(async () => {
    clearQuoteSessionDraftSaveTimer();
    state.isBooting = true;
    state.activeAppView = "quote";
    state.quoteSessionId = "quote-workspace-a-private";
    state.quoteSessionDraftSaveStarted = true;
    elements.clientName.value = "Workspace A Private Customer";
    state.images = [{
      name: "workspace-a-private.png",
      type: "image/png",
      size: 1,
      session_file_key: "workspace-a-private-file",
      data_url: "data:image/png;base64,AA==",
    }];
    const snapshot = buildSessionSnapshot();
    snapshot.browserRecoveryScope = "workspace-a-recovery-scope";
    window.localStorage.setItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY), JSON.stringify(snapshot));
    const db = await openSessionFileDb();
    await new Promise((resolve, reject) => {
      const transaction = db.transaction(QUOTE_SESSION_FILE_STORE_NAME, "readwrite");
      transaction.objectStore(QUOTE_SESSION_FILE_STORE_NAME).put({
        name: "workspace-a-private.png",
        type: "image/png",
        size: 1,
        session_file_key: "workspace-a-private-file",
        file_role: "reference",
        data_url: "data:image/png;base64,AA==",
        browserRecoveryScope: "workspace-a-recovery-scope",
        browserRecoveryTabId: browserTabRecovery.id,
        record_key: sessionFileRecordKey("workspace-a-private-file"),
      });
      transaction.oncomplete = () => resolve();
      transaction.onerror = () => reject(transaction.error || new Error("Could not seed foreign session file"));
      transaction.onabort = () => reject(transaction.error || new Error("Foreign session file seeding aborted"));
    });
    return {
      currentScope: state.browserRecoveryScope || "",
      seededScope: snapshot.browserRecoveryScope,
      tabId: browserTabRecovery.id,
    };
  });
  if (!seeded.currentScope || seeded.currentScope === seeded.seededScope) {
    throw new Error(`Browser recovery test requires distinct current and seeded scopes, found ${JSON.stringify(seeded)}.`);
  }
  return seeded;
}

// Another sign-in's copy must neither restore nor stay stored, whether the tab that held it refreshes or a fresh tab
// opens: either boot removes every tab's copies and files.
async function verifyBrowserRecoveryScopeIsolation(page) {
  for (const mode of ["fresh tab", "same tab refresh"]) {
    const seeded = await seedForeignBrowserRecovery(page);
    const recoveryPage = mode === "fresh tab" ? await page.context().newPage() : page;
    const recoveryProblems = [];
    const onConsole = (message) => {
      if (["error", "warning"].includes(message.type())) recoveryProblems.push(`${message.type()}: ${message.text()}`);
    };
    const onPageError = (error) => recoveryProblems.push(`pageerror: ${error.message}`);
    const onResponse = (response) => {
      if (response.status() >= 400) recoveryProblems.push(`${response.status()} ${response.url()}`);
    };
    recoveryPage.on("console", onConsole);
    recoveryPage.on("pageerror", onPageError);
    recoveryPage.on("response", onResponse);
    let result;
    try {
      if (recoveryPage === page) await recoveryPage.reload({ waitUntil: "domcontentloaded" });
      else await recoveryPage.goto(baseUrl, { waitUntil: "domcontentloaded" });
      await recoveryPage.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
      await recoveryPage.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
      result = await recoveryPage.evaluate(async (seededTabId) => {
        const db = await openSessionFileDb();
        const indexedDbCount = await new Promise((resolve, reject) => {
          const transaction = db.transaction(QUOTE_SESSION_FILE_STORE_NAME, "readonly");
          const request = transaction.objectStore(QUOTE_SESSION_FILE_STORE_NAME).count();
          request.onsuccess = () => resolve(request.result);
          request.onerror = () => reject(request.error || new Error("Could not count session files"));
        });
        return {
          currentScope: state.browserRecoveryScope || "",
          clientName: elements.clientName.value,
          quoteSessionId: state.quoteSessionId,
          storedSnapshot: window.localStorage.getItem(`${QUOTE_SESSION_STORAGE_KEY}:${seededTabId}`),
          indexedDbCount,
        };
      }, seeded.tabId);
    } finally {
      recoveryPage.off("console", onConsole);
      recoveryPage.off("pageerror", onPageError);
      recoveryPage.off("response", onResponse);
      if (recoveryPage !== page) await recoveryPage.close();
    }
    if (result.currentScope !== seeded.currentScope) {
      throw new Error(`Recovery ${mode} booted with an unexpected scope: ${JSON.stringify({ seeded, result })}.`);
    }
    if (recoveryProblems.length) {
      throw new Error(`Recovery ${mode} reported failures: ${JSON.stringify(recoveryProblems)}.`);
    }
    if (result.clientName.includes("Workspace A") || result.quoteSessionId === "quote-workspace-a-private") {
      throw new Error(`Mismatched browser recovery state crossed scope on a ${mode}: ${JSON.stringify(result)}.`);
    }
    if (result.storedSnapshot !== null || result.indexedDbCount !== 0) {
      throw new Error(`Mismatched browser recovery state was not purged on a ${mode}: ${JSON.stringify(result)}.`);
    }
  }
}

// The new sign-in is faked in the stale tab only, so that tab has a browser of its own: another open app page here is still
// told the first sign-in, and the two would keep telling each other to leave and reload.
async function verifyStaleTabMutationIsRejected(page) {
  const stalePage = await page.context().browser().newPage();
  const unexpectedProblems = [];
  stalePage.on("console", (message) => {
    const text = message.text();
    const expectedRejection = message.type() === "error"
      && text.includes("Failed to load resource")
      && text.includes("403");
    if (["error", "warning"].includes(message.type()) && !expectedRejection) unexpectedProblems.push(message.type() + ": " + text);
  });
  stalePage.on("pageerror", (error) => unexpectedProblems.push("pageerror: " + error.message));
  stalePage.on("response", (response) => {
    const expectedRejection = response.status() === 403 && response.url().endsWith("/api/quote-sessions");
    if (response.status() >= 400 && !expectedRejection) {
      unexpectedProblems.push(response.status() + " " + response.url());
    }
  });

  try {
    await stalePage.goto(baseUrl, { waitUntil: "domcontentloaded" });
    await stalePage.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
    await stalePage.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
    const initialSession = await stalePage.evaluate(async () => {
      const response = await fetch("/api/session");
      return response.json();
    });
    if (!initialSession.browser_recovery_scope || !initialSession.csrf_token) {
      throw new Error("Stale-tab regression requires a complete initial browser session.");
    }

    const nextScope = initialSession.browser_recovery_scope + "-next-workspace";
    const nextSession = {
      ...initialSession,
      browser_recovery_scope: nextScope,
      csrf_token: "next-workspace-csrf-token-0123456789abcdef",
    };
    const interceptedPosts = [];
    await stalePage.route("**/api/quote-sessions", async (route) => {
      if (route.request().method() !== "POST") {
        await route.fallback();
        return;
      }
      interceptedPosts.push({
        headers: route.request().headers(),
        payload: JSON.parse(route.request().postData() || "{}"),
      });
      await route.fulfill({
        status: 403,
        contentType: "application/json",
        body: JSON.stringify({
          status: "blocked",
          errors: ["Missing or invalid local session token."],
        }),
      });
    });
    await stalePage.route("**/api/session", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(nextSession),
      });
    });

    const staleSessionId = await stalePage.evaluate(() => {
      transitionGenerationContext("", "");
      return ensureClientQuoteSessionId();
    });
    const navigation = stalePage.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 15000 });
    await stalePage.evaluate(() => {
      // The page that opens next clears this copy too, so what the leaving page left is read as it goes.
      window.addEventListener("pagehide", () => {
        window.sessionStorage.setItem("copyAtReload", String(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY))));
      });
      clearQuoteSessionDraftSaveTimer();
      state.activeAppView = "quote";
      state.quoteSessionDraftSaveStarted = true;
      elements.clientName.value = "Workspace A Private Customer";
      saveSessionState();
      void saveQuoteSessionDraftState({ quoteGenerated: false }).catch(() => {});
    });
    await navigation;
    await stalePage.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
    await stalePage.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });

    // The other page announces its sign-in at the moment that would make a stale tab in the same browser leave again.
    await page.waitForFunction(() => {
      if (typeof state === "undefined" || state.isBooting !== false) return false;
      browserTabRecovery.announceSignIn(currentBrowserRecoveryScope());
      return true;
    }, null, { timeout: 15000 });
    const result = await stalePage.evaluate(async () => {
      const db = await openSessionFileDb();
      const indexedDbCount = await new Promise((resolve, reject) => {
        const transaction = db.transaction(QUOTE_SESSION_FILE_STORE_NAME, "readonly");
        const request = transaction.objectStore(QUOTE_SESSION_FILE_STORE_NAME).count();
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error || new Error("Could not count stale-tab session files"));
      });
      return {
        currentScope: state.browserRecoveryScope,
        isTransitioning: state.isRecoveryScopeTransitioning,
        quoteSessionId: state.quoteSessionId,
        storedSnapshot: window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)),
        copyAtReload: window.sessionStorage.getItem("copyAtReload"),
        indexedDbCount,
      };
    });

    if (interceptedPosts.length !== 1) {
      throw new Error("Stale tab must issue exactly one rejected mutation: " + JSON.stringify(interceptedPosts));
    }
    const stalePost = interceptedPosts[0];
    if (stalePost.payload.session_id !== staleSessionId) {
      throw new Error("Stale-tab regression did not exercise the intended private draft: " + JSON.stringify(stalePost.payload));
    }
    const csrfHeader = String(initialSession.csrf_header || "").toLowerCase();
    if (!csrfHeader || stalePost.headers[csrfHeader] !== initialSession.csrf_token) {
      throw new Error("Stale-tab mutation did not carry the original session-bound CSRF token.");
    }
    if (
      result.currentScope !== nextScope
      || result.isTransitioning
      || result.quoteSessionId === staleSessionId
      || result.storedSnapshot !== null
      || result.copyAtReload !== "null"
      || result.indexedDbCount !== 0
    ) {
      throw new Error("Stale-tab scope transition did not purge before reload: " + JSON.stringify(result));
    }
    if (unexpectedProblems.length) {
      throw new Error("Stale-tab regression reported unexpected failures: " + JSON.stringify(unexpectedProblems));
    }
  } finally {
    await stalePage.close();
  }
}

async function verifyDisabledQuoteAdmission(page) {
  // Prevent disabled transport from accepting work or promoting service headers.
  const receipt = await page.evaluate(async () => {
    const session = await fetch("/api/session");
    if (!session.ok) throw new Error("Legacy staff session is unavailable.");
    const results = [];
    for (const [method, url] of [
      ["GET", "/api/v1/jobs/job-test"],
      ["GET", "/api/v1/quote-requests/qr-test/artifacts/xlsx"],
      ["POST", "/api/v1/quote-requests"],
    ]) {
      const response = await fetch(url, { method, ...(method === "POST" ? {
        headers: { "Content-Type": "application/json" }, body: "{}",
      } : {}) });
      results.push(response.status);
    }
    const internal = await fetch("/api/session", {
      headers: { "X-SQAG-Service-Authorization": "synthetic-invalid-test-token" },
    });
    return { results, internal: internal.status };
  });
  if (receipt.results.some((status) => status !== 404) || receipt.internal !== 401) {
    throw new Error("Disabled quote admission boundary changed.");
  }
}

async function dashboardQuoteSessionDetail(page, sessionId) {
  return page.evaluate(async (safeSessionId) => {
    const response = await fetch(`/api/quote-sessions/${encodeURIComponent(safeSessionId)}`);
    const body = await response.json();
    return { ...body, status: response.ok ? "ok" : "error" };
  }, sessionId);
}

async function createDashboardSmokeSession(page, suffix, options = {}) {
  return page.evaluate(async ({ suffix, sessionIdPrefix, customerName, projectName }) => {
    const sessionResponse = await fetch("/api/session");
    if (!sessionResponse.ok) throw new Error(`Session bootstrap failed: ${sessionResponse.status}`);
    const session = await sessionResponse.json();
    if (!await applySessionData(session)) throw new Error("Session bootstrap state could not be applied.");

    clearQuoteSessionDraftSaveTimer();
    transitionGenerationContext("", "");
    state.quoteSessionDraftSaveStarted = false;
    state.quoteSessionRestoredSessionId = "";
    state.quoteSessionRestoredDraftKey = "";
    state.quoteCommercialLifecycle = "NEW_UNINITIALISED";
    state.quoteCommercialSnapshot = null;
    state.quoteCommercialReview = null;
    state.quoteCommercialPreservedQuoteText = {};
    state.quoteCommercialRecoveryError = "";
    state.pricingReferenceSelectionIntent = null;
    state.images = [];
    state.headerLogo = null;
    state.quoteBasis = {};
    state.quoteBasisSections = [];
    state.lineItems = [];
    state.outputRows = [];
    state.originalOutputRows = [];
    state.outputErrors = [];
    state.analysisFindings = [];
    state.blockingClarificationQuestions = [];
    state.originalAnalysisSnapshot = null;
    state.basisConfirmed = false;
    state.aiFailed = false;
    state.draftSource = "";
    state.activeJob = null;
    state.downloadFile = null;
    state.pdfFile = null;
    state.outputRevision = 0;
    state.downloadFileRevision = -1;
    state.pdfFileRevision = -1;
    resetQuoteCommercialTouched();

    const generatorProfileId = "default";
    if (!await loadProfiles()) throw new Error("Synthetic fixture profiles could not be loaded.");
    const profile = state.profiles.find((item) => item.id === "synthetic-exhibition-fixture-template");
    const reference = state.pricingReferences.find((item) => (
      item.id === "synthetic-exhibition-fixture-pricing" && item.source === "local"
    ));
    if (!profile || !reference) throw new Error("Synthetic fixture profile or pricing reference is unavailable.");

    state.profileId = profile.id;
    state.pricingReferenceId = reference.id;
    state.pricingReferenceSource = reference.source;
    renderProfileOptions();
    renderPresetOptions();
    if (!selectPricingReferenceOptionValue(pricingReferenceSelectValue(reference))) {
      throw new Error("Synthetic fixture pricing reference could not be selected.");
    }
    const presetValue = profilePresetOptionValue(profile.id, "synthetic-fixture-default");
    if (!selectPresetValue(presetValue)) throw new Error("Synthetic fixture quote-company preset could not be selected.");
    loadSelectedPreset({ silent: true, allowOwnedInitialization: true });
    state.profileId = generatorProfileId;
    state.selectedPresetValue = profilePresetOptionValue(generatorProfileId, "default");

    const safeSuffix = String(suffix || "session").replace(/[^A-Za-z0-9_-]/g, "-");
    const safePrefix = String(sessionIdPrefix || `quote-playwright-bulk-${safeSuffix}`).replace(/[^A-Za-z0-9_-]/g, "-");
    const customerOverride = customerName === undefined ? "Marina Bay Product Launch" : String(customerName).trim();
    const projectOverride = projectName === undefined ? "Orchard Road Pop-up Booth" : String(projectName).trim();
    const customer = customerOverride || "Untitled customer";
    const project = projectOverride || "Untitled quote";
    state.quoteCommercialLifecycle = "EXISTING";
    resetQuoteCommercialFieldsToSelectedPricingReference({ markOwned: true });
    applyQuoteDetails({
      quote_date: new Date().toISOString().slice(0, 10),
      project_number: `SMOKE-${safeSuffix.toUpperCase()}`,
      client: {
        name: customer,
        attention: "Synthetic Contact",
        title: "Synthetic Manager",
        address: "1 Synthetic Way\nSingapore 000001",
      },
      project: {
        title: project,
        show_name: "Synthetic Exhibition Fixture",
        booth_width: "6",
        booth_depth: "6",
        booth_size: "6m x 6m",
        dimension_source: "analysis",
      },
    }, { partial: true });
    if (state.headerLogo?.data_url) state.headerLogo = await ensureContentFingerprint(state.headerLogo);
    state.images = [await ensureContentFingerprint({
      name: "test-workspace-reference.pdf",
      type: "application/pdf",
      size: 24,
      data_url: "data:application/pdf;base64,JVBERi0xLjQKJVRlc3QK",
    })];
    state.quoteBasisSections = normalizeQuoteBasisSections([{
      id: "smoke-floor",
      title: "Floor Design",
      lines: [{
        tag: "Include",
        text: "Needle punch carpet in colour",
        include: true,
        quantity: 2,
        unit: "sqm",
        pricing_keyword: "synthetic-floor-needle-punch-carpet",
      }],
    }]);
    state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
    const smokeLineItem = normalizeLineItem({
      section: "Floor Design",
      description: "Needle punch carpet in colour",
      quantity: 2,
      unit: "sqm",
      pricing_keyword: "synthetic-floor-needle-punch-carpet",
      price_mode: "Priced",
      unit_price_override: 15,
      catalog_unit_price: 15,
    });
    state.lineItems = [synchronizeOwnedOutputRowPrice(smokeLineItem, 15, { force: true })];
    refreshOutputRowsFromLineItems();
    state.originalOutputRows = snapshotOutputRows(state.outputRows);
    state.basisConfirmed = true;
    state.activeSidePanel = "basis";
    state.workflowStage = "basis_review";
    state.quoteSessionDraftSaveStarted = true;

    const expectedPricing = {
      currency: "SGD",
      source: "local",
      id: "synthetic-exhibition-fixture-pricing",
      digest: "sha256:2685fa5d3f208d9df578a3dbed4fc2d14fb44c0d2f5d87b9e991a1409719a9b7",
    };
    const referenceBasis = pricingReferenceAuthorityBasis(reference);
    if (!referenceBasis || Object.keys(expectedPricing).some((key) => referenceBasis[key] !== expectedPricing[key])) {
      throw new Error("Synthetic fixture pricing authority does not match the required identity.");
    }
    const detailsBeforeInitialization = collectQuoteDetails();
    const initializedSnapshot = quoteCommercialSnapshotForDetails(detailsBeforeInitialization, {
      lifecycle: "EXISTING",
      origin: "explicit_initialization",
      reference,
      replacePricingAuthority: true,
    });
    if (!initializedSnapshot) throw new Error("Synthetic fixture commercial snapshot could not be initialized.");
    state.quoteCommercialSnapshot = initializedSnapshot;
    state.quoteCommercialReview = null;
    const assertFixturePayload = (payload, label, expectedGenerated, isGenerationPayload = false) => {
      const sessionPayload = payload?.quote_session || payload;
      const draftState = sessionPayload?.draft_state;
      const details = draftState?.quoteDetails;
      const snapshot = details?.commercial_snapshot;
      const sessionPricing = sessionPayload?.pricing_reference || {};
      const summary = sessionPayload?.customer_summary || {};
      const normalizedSnapshot = normalizeQuoteCommercialSnapshot(snapshot, "EXISTING", details);
      const customerValues = [summary.customer_name, details?.client?.name];
      const projectValues = [summary.project_name, details?.project?.title];
      if (isGenerationPayload) {
        customerValues.push(payload?.client?.name);
        projectValues.push(payload?.project?.title);
      }
      const pricingBasis = normalizedSnapshot?.pricing_basis || {};
      const topPricing = payload?.pricing_reference || {};
      if (
        sessionPayload?.status?.quote_generated !== expectedGenerated
        || draftState?.quoteCommercialLifecycle !== "EXISTING"
        || draftState?.quoteCommercialReview !== null && draftState?.quoteCommercialReview !== undefined
        || !normalizedSnapshot
        || snapshot.origin !== "explicit_initialization"
        || sessionPricing.id !== expectedPricing.id
        || sessionPricing.source !== expectedPricing.source
        || draftState?.pricingReferenceId !== expectedPricing.id
        || draftState?.pricingReferenceSource !== expectedPricing.source
        || pricingBasis.currency !== expectedPricing.currency
        || pricingBasis.source !== expectedPricing.source
        || pricingBasis.id !== expectedPricing.id
        || pricingBasis.digest !== expectedPricing.digest
        || customerValues.some((value) => value !== customer)
        || projectValues.some((value) => value !== project)
      ) {
        throw new Error(`${label} does not preserve the canonical commercial, pricing, customer, or project contract.`);
      }
      if (isGenerationPayload && (
        payload.pricing_reference_id !== expectedPricing.id
        || payload.pricing_reference_source !== expectedPricing.source
        || topPricing.id !== expectedPricing.id
        || topPricing.source !== expectedPricing.source
        || topPricing.currency !== expectedPricing.currency
        || topPricing.digest_sha256 !== expectedPricing.digest
      )) {
        throw new Error(`${label} does not carry the exact pricing authority identity.`);
      }
    };

    const candidateSessionId = safeQuoteSessionId(`${safePrefix}-${Date.now()}`);
    const sessionId = candidateSessionId || newClientQuoteSessionId();
    // This fixture needs a predictable ID for the Dashboard's ID search.
    // Reserve it as a new quote and let the regular save enforce create-only.
    transitionGenerationContext(sessionId, "");
    state.pricingDraftVersion = "create";
    const draftFiles = sessionFileRecordsFromDraft();
    const initialDraftState = currentQuoteSessionDraftState();
    const initialPayload = currentQuoteSessionPayload({
      sessionId,
      quoteGenerated: false,
      includeDraftState: true,
      includeDraftFiles: true,
      draftState: initialDraftState,
      draftFiles,
    });
    if (initialPayload.status?.quote_generated !== false) {
      throw new Error("Synthetic fixture initial session must begin with quote_generated=false.");
    }
    assertFixturePayload(initialPayload, "Initial synthetic fixture session", false);
    const initialSaved = await saveCurrentQuoteSession({
      sessionId,
      quoteGenerated: false,
      includeDraftState: true,
      includeDraftFiles: true,
      draftState: initialDraftState,
      draftFiles,
    });
    if (
      !initialSaved
      || initialSaved.session_id !== sessionId
      || initialSaved.status?.quote_generated !== false
    ) {
      throw new Error("Synthetic fixture initial non-generated quote session was not persisted.");
    }

    const generationPayload = buildPayload({ viewPdf: false });
    assertFixturePayload(generationPayload, "Canonical synthetic generation payload", false, true);
    const generationJobId = newClientJobId();
    const started = await startJob("generate", generationPayload, { jobId: generationJobId });
    if (!started.ok) throw new Error("Canonical synthetic generation job was rejected before execution.");
    const acceptedJobId = String(started.data?.job_id || generationJobId).trim();
    const polled = await pollJob(acceptedJobId);
    if (
      !polled.ok
      || polled.data?.status !== "completed"
      || polled.data?.result?.status !== "completed"
    ) {
      throw new Error(`Canonical synthetic generation did not reach terminal success: ${polled.data?.status || "unknown"}.`);
    }
    const resultSessionId = safeQuoteSessionId(polled.data.result.quote_session?.session_id || "");
    if (resultSessionId && resultSessionId !== sessionId) {
      throw new Error("Canonical synthetic generation returned a different quote session.");
    }

    const detailResponse = await fetch(`/api/quote-sessions/${encodeURIComponent(sessionId)}`);
    const detailData = await detailResponse.json().catch(() => ({}));
    if (!detailResponse.ok) throw new Error("Generated synthetic quote session could not be re-read.");
    const persisted = detailData.quote_session || {};
    assertFixturePayload({ quote_session: persisted }, "Persisted generated synthetic session", true);
    const xlsx = persisted.exports?.xlsx || {};
    if (
      xlsx.filename !== "quotation.xlsx"
      || xlsx.exists !== true
      || xlsx.missing === true
      || xlsx.stale === true
      || !String(xlsx.url || "").trim()
    ) {
      throw new Error("Persisted generated synthetic session does not expose a current quotation.xlsx artifact.");
    }
    const pdf = persisted.exports?.pdf || {};
    if (pdf.exists === true || pdf.filename === "quotation.pdf") {
      throw new Error("Synthetic dashboard fixture unexpectedly generated a PDF.");
    }
    return sessionId;
  }, {
    suffix,
    sessionIdPrefix: options.sessionIdPrefix || "",
    customerName: Object.prototype.hasOwnProperty.call(options, "customerName") ? options.customerName : undefined,
    projectName: Object.prototype.hasOwnProperty.call(options, "projectName") ? options.projectName : undefined,
  });
}

async function verifyConcurrentInitialDraftSaveUsesSingleSession(page) {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
  await page.waitForFunction(() => {
    const countText = document.querySelector("#dashboardSessionCount")?.textContent || "";
    const emptyState = document.querySelector("#dashboardEmptyState");
    const sessionList = document.querySelector("#dashboardSessionsList");
    return !/Loading quote sessions/i.test(countText)
      && ((emptyState && !emptyState.hidden) || (sessionList && !sessionList.hidden));
  }, null, { timeout: 15000 });
  const emptyNewQuoteButton = page.locator("#dashboardEmptyNewQuoteButton:not([disabled])");
  if (await emptyNewQuoteButton.isVisible()) {
    await emptyNewQuoteButton.click();
  } else {
    await page.locator("#newQuoteButton:not([disabled])").click();
  }
  await seedQuoteDraftFromTestFixture(page);
  const raceResult = await page.evaluate(async () => {
    setSidePanel("customer", { force: true });
    state.quoteSessionId = "";
    state.quoteSessionDraftSaveStarted = true;
    saveSessionState();
    const beforeData = await fetch("/api/quote-sessions").then((response) => response.json());
    const beforeIds = new Set((beforeData.quote_sessions || []).map((session) => session.session_id));
    const responses = await Promise.all([
      saveQuoteSessionDraftState({ quoteGenerated: false }),
      saveQuoteSessionDraftState({ quoteGenerated: false }),
    ]);
    const afterData = await fetch("/api/quote-sessions").then((response) => response.json());
    const afterIds = (afterData.quote_sessions || []).map((session) => session.session_id);
    const createdIds = afterIds.filter((sessionId) => !beforeIds.has(sessionId));
    await Promise.all(createdIds.map((sessionId) => deleteQuoteSessionRecord(sessionId)));
    // As on the Dashboard: a page left with the quote open keeps its copy.
    clearSessionState();
    state.activeAppView = "dashboard";
    return {
      createdIds,
      responseIds: responses.map((session) => session?.session_id || ""),
      stateSessionId: state.quoteSessionId,
    };
  });
  const uniqueCreatedIds = new Set(raceResult.createdIds.filter(Boolean));
  const uniqueResponseIds = new Set(raceResult.responseIds.filter(Boolean));
  if (raceResult.createdIds.length !== 1 || uniqueCreatedIds.size !== 1 || uniqueResponseIds.size !== 1) {
    throw new Error(`Concurrent initial draft saves should create one session, found ${JSON.stringify(raceResult)}.`);
  }
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
  await page.waitForFunction(() => {
    const countText = document.querySelector("#dashboardSessionCount")?.textContent || "";
    const emptyState = document.querySelector("#dashboardEmptyState");
    const sessionList = document.querySelector("#dashboardSessionsList");
    return !/Loading quote sessions/i.test(countText)
      && ((emptyState && !emptyState.hidden) || (sessionList && !sessionList.hidden));
  }, null, { timeout: 15000 });
}

async function verifyInitialDraftSaveReservesSessionIdBeforeNetwork(page) {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
  await page.waitForFunction(() => {
    const countText = document.querySelector("#dashboardSessionCount")?.textContent || "";
    const emptyState = document.querySelector("#dashboardEmptyState");
    const sessionList = document.querySelector("#dashboardSessionsList");
    return !/Loading quote sessions/i.test(countText)
      && ((emptyState && !emptyState.hidden) || (sessionList && !sessionList.hidden));
  }, null, { timeout: 15000 });
  const emptyNewQuoteButton = page.locator("#dashboardEmptyNewQuoteButton:not([disabled])");
  if (await emptyNewQuoteButton.isVisible()) {
    await emptyNewQuoteButton.click();
  } else {
    await page.locator("#newQuoteButton:not([disabled])").click();
  }
  await seedQuoteDraftFromTestFixture(page);
  const savePattern = "**/api/quote-sessions";
  let reservation;
  const interruptFirstSave = async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    reservation = await page.evaluate(() => JSON.parse(localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}"));
    await route.abort();
  };
  await page.route(savePattern, interruptFirstSave);
  try {
    await page.locator("#sideNextButton").click();
    await page.waitForFunction(() => !appIsBusy());
  } finally {
    await page.unroute(savePattern, interruptFirstSave);
  }
  if (!reservation?.quoteSessionId || reservation.pricingDraftVersion !== "create" || reservation.activeSidePanel !== "customer") {
    throw new Error("The interrupted first save did not reserve an identity in browser recovery.");
  }
  const quoteUrl = baseUrl + "/api/quote-sessions/" + reservation.quoteSessionId;
  if ((await page.request.get(quoteUrl)).status() !== 404) throw new Error("Interrupted first save reached the server.");
  delete reservation.pricingDraftVersion;
  await plantBrowserCopy(page, reservation);
  // The page saves that copy by itself as it opens (#209), so the save is waited for from the moment the page is there.
  await page.reload({ waitUntil: "commit" });
  const retriedSave = page.waitForResponse((response) => response.request().method() === "POST"
    && new URL(response.url()).pathname === "/api/quote-sessions", { timeout: 30000 });
  await page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy());
  await page.locator("#sideNextButton").click();
  const retried = await retriedSave;
  const request = retried.request().postDataJSON();
  if (!retried.ok() || request.session_id !== reservation.quoteSessionId || request.expected_draft_version !== "") {
    throw new Error("Legacy recovery did not create the same reserved quote.");
  }
  await page.waitForFunction(() => validQuoteDraftVersion(state.pricingDraftVersion) && state.activeSidePanel === "customer",
    null, { timeout: 15000 });
  const recovered = (await (await page.request.get(quoteUrl)).json()).quote_session;
  if (!recovered.draft_files.some((file) => file.name === TEST_REFERENCE_FILE_NAME)) {
    throw new Error("Legacy first-save recovery lost the draft attachment.");
  }
  await page.evaluate(async (sessionId) => {
    await deleteQuoteSessionRecord(sessionId);
    // As on the Dashboard: a page left with the quote open keeps its copy.
    clearSessionState();
    state.activeAppView = "dashboard";
  }, reservation.quoteSessionId);
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
  await page.waitForFunction(() => {
    const countText = document.querySelector("#dashboardSessionCount")?.textContent || "";
    const emptyState = document.querySelector("#dashboardEmptyState");
    const sessionList = document.querySelector("#dashboardSessionsList");
    return !/Loading quote sessions/i.test(countText)
      && ((emptyState && !emptyState.hidden) || (sessionList && !sessionList.hidden));
  }, null, { timeout: 15000 });
}

async function verifyDashboardNewQuoteDoesNotSaveHiddenDraft(page) {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
  await page.waitForFunction(() => {
    const countText = document.querySelector("#dashboardSessionCount")?.textContent || "";
    const emptyState = document.querySelector("#dashboardEmptyState");
    const sessionList = document.querySelector("#dashboardSessionsList");
    return !/Loading quote sessions/i.test(countText)
      && ((emptyState && !emptyState.hidden) || (sessionList && !sessionList.hidden));
  }, null, { timeout: 15000 });
  const emptyNewQuoteButton = page.locator("#dashboardEmptyNewQuoteButton:not([disabled])");
  if (await emptyNewQuoteButton.isVisible()) {
    await emptyNewQuoteButton.click();
  } else {
    await page.locator("#newQuoteButton:not([disabled])").click();
  }
  await seedQuoteDraftFromTestFixture(page);
  const beforeIds = await page.evaluate(async () => {
    const beforeData = await fetch("/api/quote-sessions").then((response) => response.json());
    const ids = (beforeData.quote_sessions || []).map((session) => session.session_id);
    setSidePanel("customer", { force: true });
    state.quoteSessionId = "";
    state.quoteSessionDraftSaveStarted = true;
    saveSessionState();
    showDashboard({ load: false });
    return ids;
  });
  await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
  await page.locator("#newQuoteButton:not([disabled])").click();
  await seedQuoteDraftFromTestFixture(page);
  await page.locator("#sideNextButton", { hasText: "Next: Customer" }).click();
  await page.waitForFunction(() => {
    try {
      const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}");
      return Boolean(saved.quoteSessionId);
    } catch {
      return false;
    }
  }, null, { timeout: 15000 });
  await page.locator("#backToDashboardButton", { hasText: "Dashboard" }).click();
  await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
  const result = await page.evaluate(async (beforeIds) => {
    const beforeSet = new Set(beforeIds);
    const afterData = await fetch("/api/quote-sessions").then((response) => response.json());
    const afterIds = (afterData.quote_sessions || []).map((session) => session.session_id);
    const createdIds = afterIds.filter((sessionId) => !beforeSet.has(sessionId));
    await Promise.all(createdIds.map((sessionId) => deleteQuoteSessionRecord(sessionId)));
    // As on the Dashboard: a page left with the quote open keeps its copy.
    clearSessionState();
    state.activeAppView = "dashboard";
    return { createdIds, afterIds };
  }, beforeIds);
  if (result.createdIds.length !== 1) {
    throw new Error(`Dashboard New Quote should not save a hidden stale draft, found ${JSON.stringify(result)}.`);
  }
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
  await page.waitForFunction(() => {
    const countText = document.querySelector("#dashboardSessionCount")?.textContent || "";
    const emptyState = document.querySelector("#dashboardEmptyState");
    const sessionList = document.querySelector("#dashboardSessionsList");
    return !/Loading quote sessions/i.test(countText)
      && ((emptyState && !emptyState.hidden) || (sessionList && !sessionList.hidden));
  }, null, { timeout: 15000 });
}

async function verifyDashboardClearsStaleSessionsBeforeRefresh(page) {
  await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
  await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
  await page.waitForFunction(() => {
    const countText = document.querySelector("#dashboardSessionCount")?.textContent || "";
    const emptyState = document.querySelector("#dashboardEmptyState");
    const sessionList = document.querySelector("#dashboardSessionsList");
    return !/Loading quote sessions/i.test(countText)
      && ((emptyState && !emptyState.hidden) || (sessionList && !sessionList.hidden));
  }, null, { timeout: 15000 });
  const staleCount = await page.evaluate(() => {
    const staleSession = (suffix) => ({
      session_id: `quote-stale-${suffix}`,
      created_at: "2026-06-23T00:00:00Z",
      updated_at: "2026-06-23T00:00:00Z",
      customer_summary: { customer_name: "Stale Customer", project_name: `Stale Project ${suffix}` },
      status: { quote_generated: false, xlsx_exported: false, pdf_exported: false },
      exports: {},
      has_draft_state: true,
    });
    state.quoteSessionLoadError = "";
    state.dashboardStatusFilter = "all";
    state.dashboardSearch = "";
    state.dashboardPageIndex = 0;
    if (elements.dashboardStatusFilter) elements.dashboardStatusFilter.value = "all";
    if (elements.dashboardSearchInput) elements.dashboardSearchInput.value = "";
    state.quoteSessions = [staleSession("a"), staleSession("b")];
    state.dashboardActiveSessionId = "quote-stale-a";
    state.dashboardSelectedSessionIds = [];
    renderQuoteDashboard();
    return document.querySelectorAll(".dashboard-session-card").length;
  });
  if (staleCount !== 2) {
    throw new Error(`Expected two injected stale dashboard rows before refresh, found ${staleCount}.`);
  }
  let releaseDashboardFetch;
  const releaseFetch = new Promise((resolve) => {
    releaseDashboardFetch = resolve;
  });
  let resolveStarted;
  const started = new Promise((resolve) => {
    resolveStarted = resolve;
  });
  await page.route("**/api/quote-sessions", async (route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    resolveStarted();
    await releaseFetch;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ quote_sessions: [] }),
    });
  });
  await page.evaluate(() => showDashboard());
  await started;
  await page.waitForTimeout(100);
  const staleCountDuringRefresh = await page.locator(".dashboard-session-card").count();
  releaseDashboardFetch();
  await page.waitForFunction(() => {
    const emptyState = document.querySelector("#dashboardEmptyState");
    return emptyState && !emptyState.hidden;
  }, null, { timeout: 15000 });
  await page.unroute("**/api/quote-sessions");
  if (staleCountDuringRefresh !== 0) {
    throw new Error(`Dashboard should clear stale rows before refreshed sessions load, found ${staleCountDuringRefresh}.`);
  }
}

async function startSyntheticGatewayProvider() {
  const requests = [];
  const replacements = new Map([
    ["make the selected panel blue", "Selected panel painted blue"],
    ["update this panel so it has a satin navy finish", "Selected panel updated so it has a satin navy finish"],
    ["revise the selected line so the panel is coated in cobalt blue", "Revised selected line so the panel is coated in cobalt blue"],
  ]);
  const server = createServer((request, response) => {
    const chunks = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => {
      try {
        const payload = JSON.parse(Buffer.concat(chunks).toString("utf8"));
        const prompt = (payload.input || []).flatMap((message) => message.content || []).map((part) => String(part.text || "")).join("\n");
        const editRequest = [...replacements.keys()].find((candidate) => prompt.includes(candidate));
        if (request.method !== "POST" || request.url !== "/responses" || !editRequest) {
          response.writeHead(400, { "content-type": "application/json" });
          response.end(JSON.stringify({ error: { message: "Unexpected synthetic provider request." } }));
          return;
        }
        requests.push({ editRequest, model: String(payload.model || "") });
        const content = JSON.stringify({
          intent: "proposal",
          answer: null,
          question: null,
          proposal: {
            message: `Synthetic server-backed proposal for: ${editRequest}`,
            replacement_line: { text: replacements.get(editRequest), tag: null, quantity: null, unit: null },
          },
        });
        const body = JSON.stringify({
          id: `synthetic-${requests.length}`,
          model: payload.model, status: "completed",
          output: [{ type: "message", role: "assistant", status: "completed", content: [{ type: "output_text", text: content }] }],
        });
        response.writeHead(200, { "content-type": "application/json", "content-length": Buffer.byteLength(body) });
        response.end(body);
      } catch (error) {
        response.writeHead(500, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: { message: String(error?.message || error) } }));
      }
    });
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("Synthetic gateway fixture did not bind to loopback.");
  return {
    endpoint: `http://127.0.0.1:${address.port}`,
    requests,
    close: () => new Promise((resolve, reject) => server.close((error) => (error ? reject(error) : resolve()))),
  };
}

function isolatedLoadedAppEnvironment(runRoot, overrides = {}) {
  const inheritedNames = process.platform === "win32"
    ? ["PATH", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "PLAYWRIGHT_BROWSERS_PATH"]
    : ["PATH", "PLAYWRIGHT_BROWSERS_PATH"];
  const env = Object.fromEntries(inheritedNames.filter((name) => process.env[name]).map((name) => [name, process.env[name]]));
  return {
    ...env,
    PYTHONUNBUFFERED: "1",
    APP_MODE: "local",
    AUTH_MODE: "local",
    USER_TYPE: "admin",
    SQAG_DISABLE_DOTENV: "true",
    SQAG_STORAGE_MODE: "local",
    SQAG_ARTIFACT_STORAGE_MODE: "local",
    ...Object.fromEntries(["DRAFT", "DRAFT_HIGH_QUALITY", "BASIS_LINE", "PRICING_IMPORT", "PRICING_METADATA"].flatMap((suffix) => [
      [`OPENROUTER_${suffix}_MODEL`, `synthetic/${suffix.toLowerCase()}`],
      [`OPENROUTER_${suffix}_REASONING_EFFORT`, "high"],
      [`OPENROUTER_${suffix}_PROVIDER_ONLY`, '["synthetic-fixture"]'],
      ...(suffix.startsWith("DRAFT") ? [[`OPENROUTER_${suffix}_INPUT_TOKENS`, "1000000"]] : []),
    ])),
    OPENROUTER_API_KEY: "",
    OPENROUTER_REQUIRE_PARAMETERS: "true",
    OPENROUTER_ALLOW_FALLBACKS: "false",
    OPENROUTER_DATA_COLLECTION: "deny",
    OPENROUTER_ZDR: "true",
    OPENROUTER_REQUEST_TIMEOUT_SECONDS: "180",
    QUOTE_DATA_ROOT: path.join(runRoot, "quote-data"),
    QUOTE_OUTPUT_ROOT: path.join(runRoot, "output"),
    QUOTE_TMP_ROOT: path.join(runRoot, "tmp"),
    SQAG_LOCAL_PRICING_REFERENCES_ROOT: path.join(runRoot, "pricing"),
    QUOTE_LOG_ROOT: path.join(runRoot, "server-log"),
    TEMP: path.join(runRoot, "process-temp"),
    TMP: path.join(runRoot, "process-temp"),
    ...overrides,
  };
}

async function startIsolatedLoadedAppServer(runRoot, environmentOverrides = {}) {
  const env = isolatedLoadedAppEnvironment(runRoot, environmentOverrides);
  await Promise.all([
    fs.mkdir(env.TEMP, { recursive: true }),
    fs.mkdir(path.join(runRoot, "browser-log"), { recursive: true }),
  ]);
  const entry = env.SQAG_TEST_GATEWAY_ENDPOINT ? "tests/gateway_browser_harness.py" : "webapp/server.py";
  const child = spawn(pythonCommand(), [entry, "--host", "127.0.0.1", "--port", "0"], {
    cwd: root,
    env,
    stdio: ["ignore", "pipe", "pipe"],
    windowsHide: true,
  });
  const exitPromise = new Promise((resolve) => {
    child.once("exit", (code, signal) => resolve({ code, signal }));
  });
  const output = [];
  let buffered = "";
  let resolveEndpoint;
  const endpointPromise = new Promise((resolve) => { resolveEndpoint = resolve; });
  const collect = (chunk) => {
    const text = String(chunk);
    output.push(text);
    if (output.join("").length > 12000) output.shift();
    buffered += text;
    const match = buffered.match(/(?:^|\r?\n)SQAG_SERVER_ENDPOINT=(http:\/\/127\.0\.0\.1:\d+)/);
    if (match) resolveEndpoint(match[1]);
  };
  child.stdout.on("data", collect);
  child.stderr.on("data", collect);
  const serverInfo = { child, endpoint: "", exitPromise, output, runRoot };
  const startupTimeout = new Promise((_, reject) => {
    const timer = setTimeout(() => reject(new Error("Isolated loaded-app server startup exceeded 15 seconds.")), 15000);
    timer.unref?.();
  });
  const earlyExit = exitPromise.then(({ code, signal }) => {
    throw new Error(`Isolated loaded-app server exited before bind (exitCode=${code}, signalCode=${signal}).`);
  });
  try {
    const endpoint = await Promise.race([endpointPromise, startupTimeout, earlyExit]);
    serverInfo.endpoint = endpoint;
    const health = await fetch(`${endpoint}/api/health`, { signal: AbortSignal.timeout(3000) });
    if (!health.ok) throw new Error(`Isolated loaded-app health check returned ${health.status}.`);
    return serverInfo;
  } catch (error) {
    await stopIsolatedLoadedAppServer(serverInfo).catch(() => {});
    throw error;
  }
}

async function stopIsolatedLoadedAppServer(serverInfo) {
  if (!serverInfo) return { exitCode: null, signalCode: null };
  const deadline = Date.now() + 5000;
  if (serverInfo.child.exitCode === null && serverInfo.child.signalCode === null) serverInfo.child.kill();
  const waitUntil = (limit) => new Promise((resolve) => {
    const timer = setTimeout(() => resolve(null), Math.max(0, limit - Date.now()));
    timer.unref?.();
  });
  let exited = await Promise.race([serverInfo.exitPromise, waitUntil(Math.min(deadline, Date.now() + 4000))]);
  if (!exited) {
    serverInfo.child.kill("SIGKILL");
    exited = await Promise.race([serverInfo.exitPromise, waitUntil(deadline)]);
  }
  const exitCode = serverInfo.child.exitCode ?? exited?.code ?? null;
  const signalCode = serverInfo.child.signalCode ?? exited?.signal ?? null;
  if (exitCode === null && signalCode === null) {
    throw new Error("Isolated loaded-app child did not expose an exitCode or signalCode after bounded cleanup.");
  }
  return { exitCode, signalCode };
}

async function run573LoadedAppOnce(runIndex) {
  const browserLogRoot = path.join(root, "_logs", "browser");
  await fs.mkdir(browserLogRoot, { recursive: true });
  const parent = await fs.mkdtemp(path.join(browserLogRoot, `sqag-loaded-${runIndex}-`));
  let serverInfo = null;
  let providerInfo = null;
  let browser = null;
  try {
    providerInfo = await startSyntheticGatewayProvider();
    serverInfo = await startIsolatedLoadedAppServer(parent, {
      OPENROUTER_API_KEY: "synthetic-loopback-provider-key",
      SQAG_TEST_GATEWAY_ENDPOINT: providerInfo.endpoint,
    });
    baseUrl = serverInfo.endpoint;
    browser = await chromium.launch({ headless: !options.headed });
    const context = await browser.newContext({ viewport: { width: 1365, height: 900 } });
    const page = await context.newPage();
    await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });

    const parityPage = await context.newPage();
    await parityPage.goto(baseUrl, { waitUntil: "domcontentloaded" });
    await parityPage.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
    let basisRestorationParity;
    try {
      basisRestorationParity = await parityPage.evaluate(async (index) => {
      const admittedBasis = {
        graphics: "  leading\r\n\rtrailing\t  ",
        "custom-only": "Custom value\rSecond line\r\n\r\n  tail  ",
      };
      const expectedBasis = {
        graphics: "  leading\n\ntrailing\t  ",
        "custom-only": "Custom value\nSecond line\n\n  tail  ",
      };
      const snapshot = {
        version: QUOTE_SESSION_STATE_VERSION,
        activeAppView: "quote",
        quoteBasis: admittedBasis,
        quoteBasisSections: [],
        workflowStage: "quote_basis",
      };
      for (let cycle = 1; cycle <= 2; cycle += 1) {
        const restored = await applyQuoteSessionSnapshot(snapshot, { forceQuoteView: true });
        if (!restored || JSON.stringify(state.quoteBasis) !== JSON.stringify(expectedBasis) || state.quoteBasisSections.length !== 0) {
          throw new Error(`Basis-only restoration cycle ${cycle} changed canonical authority.`);
        }
      }
      let collisionRejected = false;
      try {
        canonicalQuoteBasisSections([
          { id: " same ", title: "One", lines: [{ text: "First" }] },
          { id: "same", title: "Two", lines: [{ text: "Second" }] },
        ]);
      } catch (error) {
        collisionRejected = /colliding identities/.test(String(error?.message || error));
      }
      if (!collisionRejected) throw new Error("Browser accepted a server-colliding section identity.");
      const whitespaceIdentity = canonicalQuoteBasisSections([
        { id: "\u0085", title: "Whitespace Identity", lines: [{ text: "kept" }] },
      ]);
      if (whitespaceIdentity[0]?.id !== "whitespace-identity") {
        throw new Error("Browser section identity normalization diverges from the server.");
      }
      for (const [characterName, character, expectedCollision] of [
        ["FEFF", "\ufeff", false],
        ["NEL", "\u0085", true],
        ["FILE_SEPARATOR", "\u001c", true],
        ["NBSP", "\u00a0", true],
      ]) {
        for (const field of ["basis_order", "category_order", "item_order"]) {
          const wrapped = `${character}${field}${character}`;
          for (const entries of [
            [[field, "invalid"], [wrapped, "2"]],
            [[wrapped, "2"], [field, "invalid"]],
            [[field, "2"], [wrapped, "invalid"]],
            [[wrapped, "invalid"], [field, "2"]],
          ]) {
            let rejected = false;
            try {
              canonicalizePrimaryOrderFields(Object.fromEntries(entries));
            } catch (error) {
              rejected = /colliding keys/.test(String(error?.message || error));
            }
            if (rejected !== expectedCollision) {
              throw new Error(`Browser/server ${characterName} parity diverged for ${field}.`);
            }
          }
          const standalone = canonicalizePrimaryOrderFields({ [wrapped]: "2" });
          const expectedKey = expectedCollision ? field : wrapped;
          if (standalone[expectedKey] !== (expectedCollision ? 2 : "2")) {
            throw new Error(`Browser/server standalone ${characterName} parity diverged for ${field}.`);
          }
        }
      }
      // Start a normal draft identity before constructing a proposal bound to it.
      ensureClientQuoteSessionId();
      const run586LosslessText = "\r\n  lead\t  middle  \rtrail  \r\n";
      const run586ExpectedText = "\n  lead\t  middle  \ntrail  \n";
      state.quoteBasisSections = canonicalQuoteBasisSections([{
        id: "run586-target",
        title: "Furniture",
        basis_order: "0003",
        lines: [{ id: "run586-target-line", tag: "Include", text: "Bistro chair", quantity: 1, unit: "nos" }],
      }, {
        id: "run586-untouched",
        title: "Untouched",
        section_order: "0002",
        lines: [{ id: "run586-untouched-line", tag: "Exclude", text: run586LosslessText }],
      }]);
      state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
      state.lineItems = [];
      state.basisChat = {
        ...state.basisChat,
        scope: "line",
        sectionId: "run586-target",
        lineIndex: 0,
        line: "Bistro chair",
        quantity: "1",
        unit: "nos",
        proposal: null,
      };
      // Re has no local shortcut (#430 R2): build the quantity proposal a server reply would give.
      const run586Origin = basisChatProposalOrigin();
      const run586Sections = cloneQuoteBasisSections(run586Origin.quoteBasisSections);
      run586Sections[0].lines[0] = { ...run586Sections[0].lines[0], quantity: 2 };
      const run586Proposal = {
        message: "Change the selected line quantity to 2 nos?",
        quoteBasis: quoteBasisFromSections(run586Sections),
        quoteBasisSections: run586Sections,
        lineItems: [],
        _origin: run586Origin,
      };
      if (
        run586Proposal._origin?._originVersion !== BASIS_CHAT_PROPOSAL_ORIGIN_VERSION
        || !Object.isFrozen(run586Proposal._origin)
        || !Object.isFrozen(run586Proposal._origin.quoteBasisSections)
        || !Object.isFrozen(run586Proposal._origin.quoteBasisSections[0].lines[0])
      ) throw new Error("Run-599 proposal origin was not recursively frozen.");
      invalidateBasisChatAuthority();
      const run586Lineage = newBasisChatLineage();
      const run586Token = mintBasisChatRuntimeAuthority("running", run586Proposal._origin, run586Lineage);
      installBasisChatOwner("running", run586Proposal._origin, run586Lineage, run586Token);
      setBasisChatProposal(run586Proposal, run586Lineage, run586Token);
      applyBasisChatProposal();
      const assertRun586CanonicalState = (label, sections, basis) => {
        const target = sections.find((section) => section.id === "run586-target");
        const untouched = sections.find((section) => section.id === "run586-untouched");
        if (
          target?.lines?.[0]?.quantity !== 2
          || target?.basis_order !== 3
          || untouched?.lines?.[0]?.text !== run586ExpectedText
          || untouched?.section_order !== 2
          || JSON.stringify(basis) !== JSON.stringify(quoteBasisFromSections(sections))
        ) {
          throw new Error(`Run-586 ${label} lost canonical basis state.`);
        }
      };
      assertRun586CanonicalState("authoritative mutation", state.quoteBasisSections, state.quoteBasis);
      const run586Snapshot = buildSessionSnapshot();
      assertRun586CanonicalState("session snapshot", run586Snapshot.quoteBasisSections, run586Snapshot.quoteBasis);
      const run586Payload = buildPayload();
      assertRun586CanonicalState("generation payload", run586Payload.quote_basis_sections, run586Payload.quote_basis);
      if (!await applyQuoteSessionSnapshot(run586Snapshot, { forceQuoteView: true })) {
        throw new Error("Run-586 loaded-app snapshot restoration failed.");
      }
      assertRun586CanonicalState("snapshot restoration", state.quoteBasisSections, state.quoteBasis);

      const run589Requests = [
        ["make the selected panel blue", "Selected panel painted blue"],
        ["update this panel so it has a satin navy finish", "Selected panel updated so it has a satin navy finish"],
        ["revise the selected line so the panel is coated in cobalt blue", "Revised selected line so the panel is coated in cobalt blue"],
      ];
      const run589ReferenceId = `run589-server-backed-reference-${index}`;
      const run589ReferenceSave = await postJson("/api/settings/pricing-references", {
        id: run589ReferenceId,
        label: `Run 589 Server-backed Reference ${index}`,
        source: "local",
        currency: "SGD",
        tax: { label: "GST", rate: 0.09 },
        items: [{
          id: "run589-selected-panel",
          section: "Target",
          description: "Existing bound line item",
          unit_hint: "nos",
          internal_cost: 10,
          markup_multiplier: 2,
          match_terms: ["selected panel"],
          object_families: ["panel"],
        }],
        update_existing: false,
      });
      if (!run589ReferenceSave.ok || !["saved", "unchanged"].includes(run589ReferenceSave.data?.status)) {
        throw new Error(`Run-589 pricing reference save failed: ${JSON.stringify(run589ReferenceSave.data)}.`);
      }
      await loadProfiles();
      const run589Reference = state.pricingReferences.find((item) => item.id === run589ReferenceId && item.source === "local");
      if (!run589Reference) throw new Error("Run-589 pricing reference was not available to the loaded app.");
      state.pricingReferenceId = run589Reference.id;
      state.pricingReferenceSource = run589Reference.source;
      renderProfileOptions();
      if (!selectPricingReferenceOptionValue(pricingReferenceSelectValue(run589Reference))) {
        throw new Error("Run-589 pricing reference could not be selected.");
      }
      applyQuoteDetails({
        quote_date: "2026-09-17",
        project_number: `RUN589-${index}`,
        client: { name: "Run 589 Client", attention: "Synthetic Contact", title: "Manager", address: "1 Synthetic Street\nSingapore 000001" },
        project: { title: "Server-backed Basis Proof", show_name: "Run 589 Loaded App", booth_width: "3", booth_depth: "3", booth_size: "3m x 3m", dimension_source: "analysis" },
        company: { name: "Run 589 Quote Company", header_details: "Run 589 Quote Company\n1 Synthetic Street" },
        quote_text: { acceptance_text: "We accept this synthetic quotation.", person_label: "Authorised person", stamp_label: "Company stamp", date_label: "Signed date:" },
        signature: { company_signatory: "Synthetic Signatory", company_title: "Director", company_date_label: "Date:" },
      }, { partial: true });
      state.headerLogo = await ensureContentFingerprint({
        name: "run589-synthetic-logo.png",
        type: "image/png",
        size: 68,
        data_url: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
      });
      const run589Session = await saveCurrentQuoteSession({ includeDraftState: true });
      if (run589Session?.session_id !== state.quoteSessionId) {
        throw new Error("Run-589 could not save the quote used for the provider job.");
      }
      const run589ExpectedUnrelatedText = "\n  lead\t  middle  \ntrail  \n";
      const run589InitialSections = () => canonicalQuoteBasisSections([{
        id: "run589-target",
        title: "Target",
        basis_order: "0003",
        section_order: "0002",
        lines: [{
          id: "run589-target-line",
          tag: "Confirm",
          text: "Selected panel",
          quantity: 1,
          unit: "nos",
          confidence_pct: 81,
          source_line_item_id: "run589-source-target",
          pricing_keyword: "run589-selected-panel",
          category_order: "0004",
          item_order: "0005",
          admitted_metadata: { origin: "synthetic", sequence: [2, 1] },
        }, {
          id: "run589-duplicate-one",
          tag: "Confirm",
          text: "Selected panel",
          admitted_metadata: { duplicate: 1 },
        }],
      }, {
        id: "run589-unrelated",
        title: "Unrelated",
        basis_order: "0007",
        section_order: "0008",
        lines: [{
          id: "run589-unrelated-line",
          tag: "Exclude",
          text: "\r\n  lead\t  middle  \rtrail  \r\n",
          source_line_item_id: "run589-source-unrelated",
          admitted_metadata: { keep: true, nested: ["a", "b"] },
          category_order: "0009",
          item_order: "0010",
        }, {
          id: "run589-duplicate-two",
          tag: "Confirm",
          text: "Selected panel",
        }],
      }]);
      const assertRun589State = (label, sections, basis, expectedTargetText, lineItems = null) => {
        const targetSection = sections.find((section) => section.id === "run589-target");
        const unrelatedSection = sections.find((section) => section.id === "run589-unrelated");
        const target = targetSection?.lines?.[0];
        const duplicateOne = targetSection?.lines?.[1];
        const unrelated = unrelatedSection?.lines?.[0];
        const duplicateTwo = unrelatedSection?.lines?.[1];
        if (
          sections.length !== 2
          || targetSection?.lines?.length !== 2
          || unrelatedSection?.lines?.length !== 2
          || target?.text !== expectedTargetText
          || target?.id !== "run589-target-line"
          || target?.source_line_item_id !== "run589-source-target"
          || target?.pricing_keyword !== "run589-selected-panel"
          || target?.category_order !== 4
          || target?.item_order !== 5
          || JSON.stringify(target?.admitted_metadata) !== JSON.stringify({ origin: "synthetic", sequence: [2, 1] })
          || duplicateOne?.id !== "run589-duplicate-one"
          || duplicateOne?.text !== "Selected panel"
          || unrelated?.text !== run589ExpectedUnrelatedText
          || unrelated?.id !== "run589-unrelated-line"
          || unrelated?.source_line_item_id !== "run589-source-unrelated"
          || unrelated?.category_order !== 9
          || unrelated?.item_order !== 10
          || JSON.stringify(unrelated?.admitted_metadata) !== JSON.stringify({ keep: true, nested: ["a", "b"] })
          || duplicateTwo?.id !== "run589-duplicate-two"
          || targetSection?.basis_order !== 3
          || targetSection?.section_order !== 2
          || unrelatedSection?.basis_order !== 7
          || unrelatedSection?.section_order !== 8
          || JSON.stringify(basis) !== JSON.stringify(quoteBasisFromSections(sections))
        ) {
          throw new Error(`Run-589 ${label} lost canonical selected-line state.`);
        }
        if (lineItems) {
          const existing = lineItems[0];
          if (
            lineItems.length !== 1
            || existing?.description !== "Existing bound line item"
            || existing?.pricing_keyword !== "run589-selected-panel"
            || Number(existing?.category_order) !== 4
            || Number(existing?.item_order) !== 5
          ) {
            throw new Error(`Run-589 ${label} accepted a provider line-item rewrite or lost pricing bindings.`);
          }
        }
      };
      const run589Proofs = [];
      for (const [editRequest, expectedTargetText] of run589Requests) {
        state.images = [{
          name: "run589-synthetic-render.png",
          type: "image/png",
          size: 68,
          data_url: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
        }];
        state.quoteBasisSections = run589InitialSections();
        state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
        state.lineItems = [normalizeLineItem({
          section: "Target",
          description: "Existing bound line item",
          quantity: 1,
          unit: "nos",
          pricing_keyword: "run589-selected-panel",
          category_order: 4,
          item_order: 5,
        })];
        state.basisChat = {
          ...state.basisChat,
          scope: "line",
          sectionId: "run589-target",
          field: "run589-target",
          lineIndex: 0,
          line: "Confirm: Selected panel",
          quantity: 1,
          unit: "nos",
          quantityLabel: "1 nos",
          proposal: null,
        };
        if (typeof parseLiteralReplacementCommand !== "undefined" || typeof buildSelectedLineFragmentReplacementProposal !== "undefined") {
          throw new Error(`Run-589 found a local Re shortcut: ${editRequest}`);
        }
        const proposalOrigin = basisChatProposalOrigin();
        invalidateBasisChatAuthority(basisChatRuntimeToken());
        const lineage = newBasisChatLineage();
        const runtimeToken = mintBasisChatRuntimeAuthority("running", proposalOrigin, lineage);
        installBasisChatOwner("running", proposalOrigin, lineage, runtimeToken);
        state.basisChat.busyOwnerId = lineage.clientOperationId;
        const operation = canonicalBasisChatOperation({
          _operationVersion: BASIS_CHAT_OPERATION_VERSION,
          id: lineage.requestedJobId,
          type: "basis_chat",
          phase: "starting",
          startedAt: new Date().toISOString(),
          browserRecoveryScope: currentBrowserRecoveryScope(),
          text: editRequest,
          proposalOrigin,
          lineage,
        });
        state.activeJob = operation;
        bindBasisChatRuntimeOperation(runtimeToken, operation);
        if (!setBasisChatBusy(true, runtimeToken)) throw new Error("Run-589 could not acquire basis-chat controls.");
        if (!operation) throw new Error("Run-599 could not capture immutable proposal origin.");
        const started = await startJob("basis_chat", basisChatPayload(editRequest), { jobId: lineage.requestedJobId });
        if (!started.ok) throw new Error(`Run-589 server-backed job did not start: ${JSON.stringify(started.data)}.`);
        const runningOperation = bindBasisChatServerOperation(operation, started.data, runtimeToken);
        const polled = await pollJob(runningOperation.lineage.serverJobId);
        if (!polled.ok || polled.data?.status !== "completed") {
          throw new Error(`Run-589 server-backed job did not complete: ${JSON.stringify(polled.data)}.`);
        }
        const rawProposal = polled.data?.result?.proposal;
        if (!rawProposal) throw new Error("Run-589 server-backed job returned no raw proposal.");
        assertRun589State(
          "raw server proposal",
          rawProposal.quote_basis_sections,
          rawProposal.quote_basis,
          expectedTargetText,
          rawProposal.line_items,
        );
        const normalizedProposal = normalizeServerBasisChatProposal(rawProposal, runningOperation, polled.data, runtimeToken);
        let proposalOnlyNormalizationRejected = false;
        try {
          normalizeServerBasisChatProposal(rawProposal);
        } catch (_error) {
          proposalOnlyNormalizationRejected = true;
        }
        if (!proposalOnlyNormalizationRejected) throw new Error("Run-599 proposal-only normalization did not fail closed.");
        let missingOriginRejected = false;
        try {
          canonicalTargetOnlyBasisChatProposal(rawProposal);
        } catch (_error) {
          missingOriginRejected = true;
        }
        if (!missingOriginRejected) throw new Error("Run-599 target-only admission created a missing origin.");
        let conflictingOriginRejected = false;
        try {
          canonicalTargetOnlyBasisChatProposal({
            ...rawProposal,
            _origin: { ...runningOperation.proposalOrigin, outputRevision: runningOperation.proposalOrigin.outputRevision + 1 },
          }, runningOperation.proposalOrigin, runningOperation.lineage, runtimeToken);
        } catch (_error) {
          conflictingOriginRejected = true;
        }
        if (!conflictingOriginRejected) throw new Error("Run-599 accepted a conflicting supplied origin.");
        if (
          normalizedProposal._origin?._originVersion !== BASIS_CHAT_PROPOSAL_ORIGIN_VERSION
          || !Object.isFrozen(normalizedProposal._origin)
          || !Object.isFrozen(normalizedProposal._origin.quoteBasisSections)
        ) throw new Error("Run-599 server proposal origin was not recursively frozen.");
        assertRun589State(
          "normalized server proposal",
          normalizedProposal.quoteBasisSections,
          normalizedProposal.quoteBasis,
          expectedTargetText,
          normalizedProposal.lineItems,
        );
        const origin = normalizedProposal._origin;
        const originalSessionId = state.quoteSessionId;
        const originalRevision = state.outputRevision;
        const originalBasis = state.quoteBasis;
        const originalSections = state.quoteBasisSections;
        const staleCases = [
          ["session", () => { state.quoteSessionId = `${originalSessionId || "quote-run589"}-stale`; }, () => { state.quoteSessionId = originalSessionId; }],
          ["revision", () => { state.outputRevision = originalRevision + 1; }, () => { state.outputRevision = originalRevision; }],
          ["map", () => { state.quoteBasis = { ...originalBasis, "run589-target": "Confirm: stale map" }; }, () => { state.quoteBasis = originalBasis; }],
          ["basis", () => { state.quoteBasisSections = cloneQuoteBasisSections(originalSections); state.quoteBasisSections[1].lines[0].admitted_metadata.keep = false; state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections); }, () => { state.quoteBasisSections = originalSections; state.quoteBasis = originalBasis; }],
          ["target", () => { state.quoteBasisSections = cloneQuoteBasisSections(originalSections); state.quoteBasisSections[0].lines[0].text = "Different selected target"; state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections); }, () => { state.quoteBasisSections = originalSections; state.quoteBasis = originalBasis; }],
        ];
        for (const [label, mutate, restore] of staleCases) {
          mutate();
          if (basisChatOriginIsCurrent(origin)) throw new Error(`Run-593 stale ${label} proposal was accepted.`);
          restore();
        }
        setBasisChatProposal(normalizedProposal, runningOperation.lineage, runtimeToken);
        state.outputRevision = originalRevision + 1;
        applyBasisChatProposal();
        if (JSON.stringify(state.quoteBasisSections) !== JSON.stringify(originalSections)) {
          throw new Error("Run-593 stale proposal mutated authoritative basis state.");
        }
        state.outputRevision = originalRevision;
        const validOrigin = basisChatProposalOrigin();
        invalidateBasisChatAuthority();
        const validLineage = newBasisChatLineage();
        const validToken = mintBasisChatRuntimeAuthority("running", validOrigin, validLineage);
        installBasisChatOwner("running", validOrigin, validLineage, validToken);
        const validProposal = canonicalTargetOnlyBasisChatProposal(rawProposal, validOrigin, validLineage, validToken);
        setBasisChatProposal(validProposal, validLineage, validToken);
        applyBasisChatProposal();
        assertRun589State("authoritative state", state.quoteBasisSections, state.quoteBasis, expectedTargetText, state.lineItems);
        const snapshot = buildSessionSnapshot();
        assertRun589State("session snapshot", snapshot.quoteBasisSections, snapshot.quoteBasis, expectedTargetText, snapshot.lineItems);
        const generationPayload = buildPayload();
        assertRun589State(
          "generation payload",
          generationPayload.quote_basis_sections,
          generationPayload.quote_basis,
          expectedTargetText,
          generationPayload.line_items,
        );
        if (!await applyQuoteSessionSnapshot(snapshot, { forceQuoteView: true })) {
          throw new Error("Run-589 loaded-app snapshot restoration failed.");
        }
        assertRun589State("snapshot restoration", state.quoteBasisSections, state.quoteBasis, expectedTargetText, state.lineItems);
        run589Proofs.push({ editRequest, expectedTargetText });
      }
      return {
        cycles: 2,
        collisionRejected,
        whitespaceIdentity: whitespaceIdentity[0].id,
        run586BasisMutation: { quantity: 2, basisOrder: 3, sectionOrder: 2, text: run586ExpectedText },
        run589ServerBackedProofs: run589Proofs,
      };
      }, runIndex);
    } catch (error) {
      const serverLogRoot = path.join(parent, "server-log");
      const logNames = await fs.readdir(serverLogRoot, { recursive: true }).catch(() => []);
      const logExcerpts = await Promise.all(logNames.filter((name) => name.endsWith(".jsonl")).slice(-5).map(async (name) => {
        const content = await fs.readFile(path.join(serverLogRoot, name), "utf8").catch(() => "");
        return content.trim().split("\n").slice(-10).flatMap((line) => {
          try {
            const { event, details = {} } = JSON.parse(line);
            return JSON.stringify({
              event, status: details.status, reason: details.reason,
              error_reference: details.error_reference, error_type: details.error_type,
              failure_category: details.failure_category, response_contract_reason: details.response_contract_reason,
            });
          } catch {
            return [];
          }
        }).join("\n");
      }));
      throw new Error([
        String(error?.message || error),
        `Synthetic provider calls: ${JSON.stringify(providerInfo.requests)}`,
        ...logExcerpts,
      ].filter(Boolean).join("\n"));
    }
    await parityPage.close();
    if (providerInfo.requests.length !== 3) {
      throw new Error(`Run-589 expected three synthetic provider calls, received ${providerInfo.requests.length}.`);
    }
    basisRestorationParity.run589SyntheticProviderRequests = providerInfo.requests.map(({ editRequest, model }) => ({ editRequest, model }));

    const prepared = await page.evaluate(async (index) => {
      const referenceId = `run573-override-pricing-${index}`;
      const saved = await postJson("/api/settings/pricing-references", {
        id: referenceId,
        label: `Run 573 Override Pricing ${index}`,
        source: "local",
        currency: "SGD",
        tax: { label: "GST", rate: 0.09 },
        items: [{
          id: "catalog-control-row",
          section: "Control",
          description: "Catalog control row",
          unit_hint: "nos",
          internal_cost: 10,
          markup_multiplier: 2,
          match_terms: ["catalog control row"],
          object_families: ["control"],
        }],
        update_existing: false,
      });
      if (!saved.ok || !["saved", "unchanged"].includes(saved.data?.status)) {
        throw new Error(`Exact pricing reference save failed: ${JSON.stringify(saved.data)}.`);
      }
      const detailResponse = await fetch(`/api/settings/pricing-references/${encodeURIComponent(referenceId)}?source=local`);
      const detail = await detailResponse.json();
      if (!detailResponse.ok) throw new Error(`Exact server-side pricing readback failed: ${detailResponse.status}.`);
      const authority = detail.pricing_reference || {};
      if (!authority.digest_sha256 || authority.id !== referenceId || authority.source !== "local") {
        throw new Error(`Exact server-side pricing authority is incomplete: ${JSON.stringify(authority)}.`);
      }

      await loadProfiles();
      const reference = state.pricingReferences.find((item) => item.id === referenceId && item.source === "local");
      if (!reference || reference.digest_sha256 !== authority.digest_sha256) {
        throw new Error("Loaded-app pricing authority differs from the exact server readback.");
      }
      state.pricingReferenceId = reference.id;
      state.pricingReferenceSource = reference.source;
      renderProfileOptions();
      if (!selectPricingReferenceOptionValue(pricingReferenceSelectValue(reference))) {
        throw new Error("Loaded-app pricing reference could not be selected.");
      }
      if (state.profiles.length) {
        state.profileId = state.profiles[0].id;
        renderPresetOptions();
        loadSelectedPreset({ silent: true, allowOwnedInitialization: true });
      }
      applyQuoteDetails({
        quote_date: "2026-09-16",
        project_number: `RUN573-${index}`,
        client: { name: "Run 573 Client", attention: "Test Contact", title: "Manager", address: "1 Test Street\nSingapore 000001" },
        project: { title: "Override-only Quote", show_name: "Loaded App Proof", booth_width: "3", booth_depth: "3", booth_size: "3m x 3m", dimension_source: "analysis" },
        company: { name: "Run 573 Quote Company", header_details: "Run 573 Quote Company\n1 Test Street" },
        quote_text: { acceptance_text: "We accept this quotation." },
        signature: { company_signatory: "Test Signatory", company_title: "Director", company_date_label: "Date:", person_label: "Authorised person", stamp_label: "Company stamp", date_label: "Signed date:" },
      }, { partial: true });
      state.headerLogo = await ensureContentFingerprint({
        name: "run573-logo.png",
        type: "image/png",
        size: 68,
        data_url: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII=",
      });
      state.images = [await ensureContentFingerprint({
        name: "run573-render.png",
        type: "image/png",
        size: 68,
        data_url: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII=",
      })];
      const losslessText = "\r\n  lead\t  middle  \rtrail  \r\n";
      const expectedLosslessText = "\n  lead\t  middle  \ntrail  \n";
      state.quoteBasisSections = canonicalQuoteBasisSections([
        {
          id: "run573-override",
          title: "Custom",
          section_order: "0002",
          basis_order: 4,
          lines: [{ id: "run573-override-line", tag: "Custom", text: "Custom override-only fabrication\nPreserve this second line", include: true, custom_pricing: true, custom_confirmed: true, quantity: 2, unit: "nos" }],
        },
        {
          id: "run580-lossless",
          title: "Lossless",
          section_order: 1,
          basis_order: "0003",
          lines: [{ id: "run580-lossless-line", tag: "Exclude", text: losslessText }],
        },
      ]);
      state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
      const persistenceProjection = quoteBasisPersistenceProjection();
      if (
        persistenceProjection.quote_basis_sections[1]?.lines?.[0]?.text !== expectedLosslessText
        || persistenceProjection.quote_basis_sections[0]?.section_order !== 2
        || persistenceProjection.quote_basis_sections[0]?.basis_order !== 4
        || persistenceProjection.quote_basis_sections[1]?.section_order !== 1
        || persistenceProjection.quote_basis_sections[1]?.basis_order !== 3
        || JSON.stringify(persistenceProjection.quote_basis) !== JSON.stringify(quoteBasisFromSections(persistenceProjection.quote_basis_sections))
      ) {
        throw new Error("Generation basis serialization is not lossless or internally consistent.");
      }
      state.lineItems = [normalizeLineItem({
        section: "Custom",
        description: "Custom override-only fabrication",
        quantity: 2,
        unit: "nos",
        pricing_keyword: "override-only-not-in-catalog",
        source_basis_line_id: "run573-override-line",
        price_mode: "Priced",
        unit_price_override: 37,
      })];
      state.quoteCommercialLifecycle = "NEW_UNINITIALISED";
      state.quoteCommercialSnapshot = null;
      const normalized = await postJson("/api/line-items/normalize", {
        profile_id: generationProfileIdForPayload(),
        quote_exchange_rate: 1,
        pricing_reference_id: reference.id,
        pricing_reference_source: reference.source,
        pricing_reference: { id: reference.id, source: reference.source, currency: authority.currency, digest_sha256: authority.digest_sha256 },
        project: { booth_width: "3", booth_depth: "3", booth_size: "3m x 3m", dimension_source: "analysis" },
        quote_basis: canonicalQuoteBasisForPersistence(),
        quote_basis_sections: cloneQuoteBasisSections(state.quoteBasisSections),
        line_items: state.lineItems.map(normalizeLineItem),
      });
      if (normalized.ok && Array.isArray(normalized.data?.line_items)) {
        state.lineItems = normalized.data.line_items.map(normalizeLineItem);
      }
      if (!normalized.ok || state.lineItems[0]?.approved_quote_amount !== 74) {
        throw new Error(`Override-only normalization failed: ${JSON.stringify(normalized.data)}.`);
      }
      state.quoteCommercialSnapshot = quoteCommercialSnapshotForDetails(collectQuoteDetails(), {
        lifecycle: "NEW_UNINITIALISED",
        origin: "explicit_initialization",
        reference,
        replacePricingAuthority: true,
      });
      captureOriginalAnalysisSnapshot({ quote_basis_sections: state.quoteBasisSections, source: "run573-loaded-app" });
      const capturedSections = cloneQuoteBasisSections(state.quoteBasisSections);
      state.quoteBasisSections[1].lines[0].text = "temporary lossy reset probe";
      state.quoteBasis = quoteBasisFromSections(state.quoteBasisSections);
      resetQuoteBasisToOriginal();
      if (JSON.stringify(state.quoteBasisSections) !== JSON.stringify(capturedSections)) {
        throw new Error("Clone/reset did not preserve canonical basis sections.");
      }
      const resetProjection = quoteBasisPersistenceProjection();
      const resetLossless = resetProjection.quote_basis_sections.find((section) => section.id === "run580-lossless");
      if (
        resetLossless?.lines?.[0]?.text !== expectedLosslessText
        || resetLossless?.section_order !== 1
        || resetLossless?.basis_order !== 3
      ) {
        throw new Error("Reset state-writing projection lost canonical text or ordering fields.");
      }
      refreshOutputRowsFromLineItems();
      state.originalOutputRows = snapshotOutputRows(state.outputRows);
      state.basisConfirmed = true;
      state.quoteSessionDraftSaveStarted = true;
      setWorkflowStage("completed");
      setSidePanel("output", { force: true });
      await handleGenerate();
      if (!state.downloadFile || !downloadFileIsFresh(state.downloadFile)) {
        throw new Error(`Genuine handleGenerate() did not publish a current XLSX: ${JSON.stringify({ status: state.workflowStage, file: state.downloadFile, review: state.quoteCommercialReview, missing: missingDetailFields(), messages: elements.stepMessagePopupMessages?.textContent, result: elements.resultStatus?.textContent, rows: state.outputRows })}.`);
      }
      const sessionId = state.quoteSessionId;
      const sessionResponse = await fetch(`/api/quote-sessions/${encodeURIComponent(sessionId)}`);
      const sessionBody = await sessionResponse.json();
      if (!sessionResponse.ok) throw new Error(`Generated session readback failed: ${sessionResponse.status}.`);
      const persisted = sessionBody.quote_session || {};
      const xlsx = persisted.exports?.xlsx || {};
      const persistedPricing = persisted.draft_state?.quoteDetails?.commercial_snapshot?.pricing_basis || {};
      if (persistedPricing.id !== authority.id || persistedPricing.source !== authority.source || persistedPricing.digest !== authority.digest_sha256) {
        throw new Error("Persisted generated session does not retain the exact server-side pricing authority.");
      }
      const persistedSections = persisted.draft_state?.quoteBasisSections || [];
      const persistedLossless = persistedSections.find((section) => section.id === "run580-lossless");
      if (
        persistedLossless?.lines?.[0]?.text !== expectedLosslessText
        || JSON.stringify(persisted.draft_state?.quoteBasis || {}) !== JSON.stringify(quoteBasisFromSections(persistedSections))
      ) {
        throw new Error("Generated session did not preserve the lossless basis projection.");
      }
      return { sessionId, authorityDigest: authority.digest_sha256, xlsx };
    }, runIndex);

    const verifyProtectedXlsx = async (label) => {
      const download = await page.request.get(new URL(prepared.xlsx.url, baseUrl).href);
      if (download.status() !== 200) throw new Error(`${label} protected XLSX retrieval returned ${download.status()}.`);
      const bytes = await download.body();
      const checksum = createHash("sha256").update(bytes).digest("hex");
      if (bytes.length !== prepared.xlsx.size_bytes || checksum !== prepared.xlsx.sha256) {
        throw new Error(`${label} downloaded XLSX bytes do not match the published size/checksum.`);
      }
      if (bytes.length < 4 || bytes[0] !== 0x50 || bytes[1] !== 0x4b || !bytes.includes(Buffer.from("[Content_Types].xml"))) {
        throw new Error(`${label} artifact is not a genuine XLSX ZIP package.`);
      }
      return { checksum, sizeBytes: bytes.length };
    };
    const initialDownload = await verifyProtectedXlsx("Initial");
    const cycles = [];
    for (let cycle = 1; cycle <= 2; cycle += 1) {
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
      await page.waitForFunction(() => !appIsBusy(), null, { timeout: 15000 });
      const restored = await page.evaluate(async ({ sessionId, expectedSha, expectedSize }) => {
        const didRestore = await modifyDashboardQuote(sessionId);
        if (!didRestore) throw new Error(`Could not restore ${sessionId}.`);
        const restoredProjection = quoteBasisPersistenceProjection();
        const generationProjection = buildPayload();
        const restoredLossless = restoredProjection.quote_basis_sections.find((section) => section.id === "run580-lossless");
        const generatedLossless = generationProjection.quote_basis_sections.find((section) => section.id === "run580-lossless");
        if (
          restoredLossless?.lines?.[0]?.text !== "\n  lead\t  middle  \ntrail  \n"
          || restoredLossless?.section_order !== 1
          || restoredLossless?.basis_order !== 3
          || JSON.stringify(generatedLossless) !== JSON.stringify(restoredLossless)
        ) {
          throw new Error("Reloaded generation input lost canonical basis state.");
        }
        const before = state.downloadFile ? { ...state.downloadFile } : null;
        const saved = await saveCurrentQuoteSession({
          quoteGenerated: true,
          includeDraftState: true,
          includeDraftFiles: false,
          draftState: currentQuoteSessionDraftState(),
        });
        const detail = await loadQuoteSessionDetail(sessionId);
        const xlsx = detail?.exports?.xlsx || {};
        return {
          saved: Boolean(saved),
          fresh: Boolean(state.downloadFile && downloadFileIsFresh(state.downloadFile)),
          beforeSha: before?.sha256 || "",
          sha: xlsx.sha256 || "",
          size: xlsx.size_bytes || 0,
          stale: xlsx.stale,
          url: xlsx.url || "",
          expectedSha,
          expectedSize,
        };
      }, { sessionId: prepared.sessionId, expectedSha: prepared.xlsx.sha256, expectedSize: prepared.xlsx.size_bytes });
      if (!restored.saved || !restored.fresh || restored.stale === true || restored.sha !== prepared.xlsx.sha256 || restored.size !== prepared.xlsx.size_bytes || !restored.url) {
        throw new Error(`Unchanged restoration/save cycle ${cycle} did not preserve current publication: ${JSON.stringify(restored)}.`);
      }
      cycles.push({ cycle, ...await verifyProtectedXlsx(`Cycle ${cycle}`) });
    }
    await context.close();
    return { run: runIndex, sessionId: prepared.sessionId, checksum: initialDownload.checksum, sizeBytes: initialDownload.sizeBytes, pricingDigest: prepared.authorityDigest, basisRestorationParity, cycles };
  } finally {
    if (browser) await browser.close().catch(() => {});
    let exit = { exitCode: null, signalCode: null };
    try {
      exit = await stopIsolatedLoadedAppServer(serverInfo);
    } finally {
      try {
        if (providerInfo) await providerInfo.close();
      } finally {
        await fs.rm(parent, { recursive: true, force: true });
      }
    }
    if (serverInfo && exit.exitCode === null && exit.signalCode === null) {
      throw new Error("Loaded-app child cleanup state was not inspectable.");
    }
  }
}

async function run573LoadedAppTwice() {
  const runs = [];
  for (let index = 1; index <= 2; index += 1) runs.push(await run573LoadedAppOnce(index));
  console.log(JSON.stringify({ status: "ok", mode: "run573-loaded-app-twice", runs }, null, 2));
}

async function runG3PricingScope() {
  const originalPort=options.port,originalBaseUrl=baseUrl;
  try {
    const runRoot = await freshBrowserRun(process.env.SQAG_OWNER_UAT_EVIDENCE_ROOT || path.join(root, "_logs", "browser"), "g3-");
    const temporaryQuoteDataRoot = await fs.mkdtemp(path.join(os.tmpdir(), "sqag-g3-pricing-"));
    await fs.mkdir(path.join(temporaryQuoteDataRoot, "process-temp"), { recursive: true });
    options.port = await unusedLoopbackPort();
    baseUrl = `http://${options.host}:${options.port}`;
    let serverInfo = null;
    let browser = null;
    const browserBoundary = new SyntheticBrowserBoundary(baseUrl);
    try {
      serverInfo = startServer({ mockProvider: true, dataRoot: temporaryQuoteDataRoot, logRoot: path.join(runRoot, "server") });
      if (!(await waitForHealth(15000, serverInfo.server))) {
        const serverOutput = serverInfo.output.join("").trim();
        throw new Error(`Could not start isolated G3 webapp at ${baseUrl}.${serverOutput ? `\n\n${serverOutput}` : ""}`);
      }
      browser = await chromium.launch({ headless: !options.headed });
      const context = await browserBoundary.newContext(browser, { viewport: { width: 1365, height: 768 } });
      const page = await context.newPage();
      const consoleProblems = [];
      const networkProblems = [];
      const expectedInterruptedPollUrls = new Set();
      page.on("console", (message) => {
        // Chromium reports the job polls deliberately aborted by the interrupted case.
        if (args.includes("--terminal-only") && options.terminalStatus === "interrupted"
          && message.type() === "error" && message.text() === "Failed to load resource: net::ERR_FAILED"
          && expectedInterruptedPollUrls.has(message.location().url)) return;
        if (["error", "warning"].includes(message.type())) consoleProblems.push(`${message.type()}: ${message.text()}`);
      });
      page.on("pageerror", (error) => consoleProblems.push(`pageerror: ${error.message}`));
      context.on("response", (response) => {
        if (response.status() >= 400) networkProblems.push(`${response.status()} ${response.url()}`);
      });
      if (args.includes("--terminal-only")) {
        // Use real server reference/profile metadata, isolated from broad-run mocks.
        await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
        await page.waitForFunction(() => state.isBooting === false, null, { timeout: 15000 });
        const saved = await saveG3PricingReference(page, "live-terminal-reference", "Synthetic Terminal Pricing", g3PricingItems());
        if (!saved.ok || saved.data?.status !== "saved") throw new Error("Live terminal reference was not saved.");
        await page.evaluate(async () => { if (!await loadProfiles()) throw new Error("Live terminal metadata was not loaded."); });
        await verifyFreshGenerationTerminalStates(page, [options.terminalStatus], expectedInterruptedPollUrls);
        requireNoQuoteSessionRateLimits(networkProblems);
        if (consoleProblems.length || networkProblems.length) {
          throw new Error(`G3 browser diagnostics were not clean: ${JSON.stringify({ consoleProblems, networkProblems })}`);
        }
        browserBoundary.assertClean();
        console.log(JSON.stringify({ status: "ok", mode: "terminal-only" }));
        return;
      }
      if (args.includes("--pricing-startup")) {
        await installMockProfiles(page);
        await verifyFreshPricingAuthorityInitializesBeforeCustomer(page, path.join(runRoot, "pricing-startup.png"));
        if (consoleProblems.length || networkProblems.length) {
          throw new Error(`Pricing startup diagnostics were not clean: ${JSON.stringify({ consoleProblems, networkProblems })}`);
        }
        browserBoundary.assertClean();
        console.log(JSON.stringify({ status: "ok", mode: "pricing-startup", runRoot }));
        return;
      }
      const refresh = await verifyPricingReferenceImmediateRefresh(page);
      let analysis;
      try {
        analysis = await verifyRun030DraftBoundary(page, temporaryQuoteDataRoot, runRoot);
      } catch (error) {
        const serverOutput = serverInfo.output.join("").slice(-10000);
        throw new Error(`${error.stack || error.message}\nIsolated server output:\n${serverOutput}`);
      }
      if (consoleProblems.length || networkProblems.length) {
        throw new Error(`G3 browser diagnostics were not clean: ${JSON.stringify({ consoleProblems, networkProblems })}`);
      }
      browserBoundary.assertClean();
      console.log(JSON.stringify({ status: "ok", mode: "g3-pricing", runRoot, refresh, analysis }, null, 2));
    } finally {
      if (browser) await browser.close();
      await stopServer(serverInfo);
      await fs.rm(temporaryQuoteDataRoot, { recursive: true, force: true });
      browserBoundary.assertClean();
    }

  } finally {options.port=originalPort;baseUrl=originalBaseUrl;}
}

function requireNoQuoteSessionRateLimits(networkProblems) {
  if (networkProblems.some(problem => /^429 .*\/api\/quote-sessions(?:[/?]|$)/.test(problem))) {
    throw new Error("Quote-session save was rate limited (HTTP 429); smoke cannot qualify persisted state.");
  }
}

// A failed run leaves what CI uploads: the page as it was, the server's output, and the
// quote-session errors (a 429 or a failed save) seen before the error, which the end-of-run
// rate-limit check never reaches. CI runs the broad and the --recovery-only smoke in one job,
// so the run is part of the file names and neither overwrites the other's files.
async function writeFailureDiagnostics({ page, serverInfo, networkProblems, consoleProblems }) {
  const run = args.includes("--recovery-only") ? "recovery" : "broad";
  await fs.mkdir(outputDir, { recursive: true });
  const written = [];
  if (page) {
    const shot = path.join(outputDir, `failure-${run}.png`);
    await page.screenshot({ path: shot, fullPage: false, timeout: 10000 }).then(() => written.push(shot), (error) => {
      console.error(`Could not save the failure screenshot: ${error.message}`);
    });
  }
  if (serverInfo) {
    const log = path.join(outputDir, `server-output-${run}.log`);
    await fs.writeFile(log, serverInfo.output.join(""), "utf8");
    written.push(log);
  }
  const quoteSessionErrors = networkProblems.filter((problem) => /^\d+ .*\/api\/quote-sessions(?:[/?]|$)/.test(problem));
  const rateLimited = quoteSessionErrors.filter((problem) => problem.startsWith("429 "));
  console.error([
    `Quote-session rate limits (HTTP 429) before the error: ${rateLimited.length}`,
    `Quote-session responses of HTTP 400 or more before the error (some steps expect a 409): ${quoteSessionErrors.length}`,
    ...quoteSessionErrors.map((problem) => `  ${problem}`),
    `Console errors and warnings before the error: ${consoleProblems.length}`,
    ...consoleProblems.slice(-20).map((problem) => `  ${problem}`),
    `Failure files: ${written.length ? written.join(", ") : "none"}`,
  ].join("\n"));
}

async function main() {
  if (args.includes("--run573-loaded-app")) {
    await run573LoadedAppTwice();
    return;
  }
  if (args.includes("--terminal-only")) {
    // Each case owns a new server, write budget, browser and quote directory.
    for (const status of ["needs_review", "blocked", "failed", "interrupted"]) {
      options.terminalStatus = status;
      await runG3PricingScope();
    }
    return;
  }
  if (options.g3Pricing || args.includes("--pricing-startup")) { await runG3PricingScope(); return; }
  let serverInfo = null;
  const hasExistingServer = await healthOk();
  if (!hasExistingServer) {
    await fs.rm(quoteDataRoot, { recursive: true, force: true });
    serverInfo = startServer();
    if (!(await waitForHealth())) {
      const serverOutput = serverInfo.output.join("").trim();
      await stopServer(serverInfo);
      throw new Error(`Could not start webapp at ${baseUrl}.${serverOutput ? `\n\n${serverOutput}` : ""}`);
    }
  }

  let browser;
  let page;
  const consoleProblems = [];
  const networkProblems = [];

  try {
    browser = await chromium.launch({ headless: !options.headed });
    const context = await browser.newContext({ viewport: { width: 1365, height: 768 } });
    page = await context.newPage();
    page.on("console", (message) => {
      if (["error", "warning"].includes(message.type())) consoleProblems.push(`${message.type()}: ${message.text()}`);
    });
    page.on("pageerror", (error) => consoleProblems.push(`pageerror: ${error.message}`));
    context.on("response", (response) => {
      if (response.status() >= 400) networkProblems.push(`${response.status()} ${response.url()}`);
    });
    await installMockProfiles(page);
    await verifyRecoveredTemplateOwnerFailsClosed(page);
    await verifyFreshPricingAuthorityInitializesBeforeCustomer(page);
    await verifyRun639PricingAuthorityRestorationAndPresentation(page);
    await verifyServerPricingReferenceReviewDurability(page);
    if (args.includes("--recovery-only")) {
      await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
      await page.getByRole("heading", { name: "Swooshz Quote Generator" }).waitFor();
      await page.locator("#dashboardLoadingModal").waitFor({ state: "hidden", timeout: 15000 });
      await verifyConfirmBasisSurvivesImmediateRefresh(page);
      await verifyGenerationLoadingModalSurvivesRefresh(page);
      await verifyGenerationTerminalRecoveryAfterRefresh(page);
      await verifyExpiredQuoteJobsDoNotResume(page);
      await verifyPricingReferenceSelectionCommitsOnCustomerNext(page);
      requireNoQuoteSessionRateLimits(networkProblems);
      console.log(JSON.stringify({
        status: "ok",
        mode: "recovery-only",
        consoleProblems,
        networkProblems,
      }, null, 2));
      return;
    }
    await verifyBrowserRecoveryScopeIsolation(page);
    await verifyStaleTabMutationIsRejected(page);
    await verifyConcurrentInitialDraftSaveUsesSingleSession(page);
    await verifyInitialDraftSaveReservesSessionIdBeforeNetwork(page);
    await verifyDashboardNewQuoteDoesNotSaveHiddenDraft(page);
    await verifyDashboardClearsStaleSessionsBeforeRefresh(page);
    await verifyDisabledQuoteAdmission(page);
    await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
    await page.getByRole("heading", { name: "Swooshz Quote Generator" }).waitFor();
    await page.locator("#quoteDashboardPanel").waitFor({ state: "visible" });
    await page.getByRole("heading", { name: "Quote List" }).waitFor();
    const statusFilterLabels = await page.locator("#dashboardStatusFilter option").evaluateAll((options) => (
      options.map((option) => option.textContent?.trim())
    ));
    if (JSON.stringify(statusFilterLabels) !== JSON.stringify(["All", "Draft", "Draft Modified", "Generated"])) {
      throw new Error(`Unexpected dashboard status filters: ${JSON.stringify(statusFilterLabels)}`);
    }
    await expectTopbarPrimaryAction(page, "new-quote");
    await page.waitForFunction(() => {
      const countText = document.querySelector("#dashboardSessionCount")?.textContent || "";
      const emptyState = document.querySelector("#dashboardEmptyState");
      const sessionList = document.querySelector("#dashboardSessionsList");
      return !/Loading quote sessions/i.test(countText)
        && ((emptyState && !emptyState.hidden) || (sessionList && !sessionList.hidden));
    }, null, { timeout: 15000 });
    const dashboardShot = await screenshot(page, "dashboard.png");
    const emptyNewQuoteButton = page.locator("#dashboardEmptyNewQuoteButton:not([disabled])");
    if (await emptyNewQuoteButton.isVisible()) {
      await emptyNewQuoteButton.click();
    } else {
      await page.locator("#newQuoteButton:not([disabled])").click();
    }
    await page.locator("#imageIntake").waitFor({ state: "visible" });
    await expectTopbarPrimaryAction(page, "dashboard");
    const homeShot = await screenshot(page, "home.png");

    await page.locator("#topbarBrandButton", { hasText: "Swooshz Quote Generator" }).click();
    await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#dashboardEmptyState").waitFor({ state: "visible", timeout: 15000 });
    const blankDraftRows = await page.locator(".dashboard-session-card").count();
    if (blankDraftRows !== 0) {
      throw new Error(`Blank quote draft should be discarded on dashboard return, found ${blankDraftRows} dashboard rows.`);
    }
    await page.locator("#newQuoteButton:not([disabled])").click();
    await page.locator("#imageIntake").waitFor({ state: "visible" });
    await expectTopbarPrimaryAction(page, "dashboard");

    await seedQuoteDraftFromTestFixture(page);
    const preCustomerQuoteSessionId = await currentQuoteSessionId(page);
    if (preCustomerQuoteSessionId) {
      throw new Error(`Expected dashboard draft saving to wait until Next: Customer, found ${preCustomerQuoteSessionId}.`);
    }
    await page.setViewportSize({ width: 520, height: 720 });
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await page.waitForFunction(() => window.scrollY > 40, null, { timeout: 15000 });
    await page.locator("#sideNextButton", { hasText: "Next: Customer" }).click();
    await page.locator("#customerDetailsPanel").waitFor({ state: "visible", timeout: 15000 });
    await page.waitForTimeout(50);
    const postNextScrollY = await page.evaluate(() => window.scrollY);
    if (postNextScrollY > 2) {
      throw new Error(`Next: Customer should reset the page scroll to the top, found scrollY=${postNextScrollY}.`);
    }
    await page.setViewportSize({ width: 1365, height: 768 });
    if (!(await page.locator("#showName").inputValue()).trim()) {
      await page.locator("#showName").fill("Synthetic Expo");
    }
    await page.waitForFunction(() => {
      try {
        const saved = JSON.parse(window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)) || "{}");
        return Boolean(saved.quoteSessionId);
      } catch {
        return false;
      }
    }, null, { timeout: 15000 });
    await page.locator("#sideNextButton",{hasText:"Next: Quote Company"}).click();
    await page.locator("#quoteCompanyPanel").waitFor({state:"visible"});

    const seededPresetValue = await page.locator("#presetSelect").inputValue();
    if (seededPresetValue !== "profile:synthetic-exhibition-fixture-template:synthetic-fixture-default") {
      throw new Error(`Expected seeded setup to select the synthetic fixture preset, found ${seededPresetValue}.`);
    }

    await page.reload({ waitUntil: "domcontentloaded" });
    await page.getByRole("heading", { name: "Swooshz Quote Generator" }).waitFor();
    await page.locator("#panel-analysis.is-active").waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#quoteCompanyPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
    await expectTopbarPrimaryAction(page, "dashboard");
    const refreshedActiveRailTexts = await page.locator(".rail-button.is-active").evaluateAll((buttons) => (
      buttons.map((button) => button.textContent?.trim() || "")
    ));
    if (refreshedActiveRailTexts.length !== 1 || refreshedActiveRailTexts[0] !== "Quote Company") {
      throw new Error(`Expected refresh to restore the last quote menu, found ${JSON.stringify(refreshedActiveRailTexts)}.`);
    }
    await page.evaluate(() => {
      state.outputRows = [normalizeOutputRow({
        section: "Refresh regression",
        description: "Completed quote row",
        quantity: 1,
        unit: "lot",
        unit_price: 100,
        amount: 100,
      })];
      state.originalOutputRows = state.outputRows.map((row) => ({ ...row }));
      state.basisConfirmed = true;
      setWorkflowStage("completed");
      setSidePanel("customer", { force: true });
      saveSessionState();
    });
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.getByRole("heading", { name: "Swooshz Quote Generator" }).waitFor();
    await page.locator("#customerDetailsPanel.is-active").waitFor({ state: "visible", timeout: 15000 });
    const completedQuoteRefreshPanel = await page.locator(".rail-button.is-active").innerText();
    if (completedQuoteRefreshPanel.trim() !== "Customer") {
      throw new Error(`Completed quote refresh should preserve Customer, found ${completedQuoteRefreshPanel}.`);
    }
    const restoredQuoteSessionId = await currentQuoteSessionId(page);
    if (!restoredQuoteSessionId) {
      throw new Error("Expected refresh recovery to keep the current quote session id.");
    }
    await page.locator("#backToDashboardButton", { hasText: "Dashboard" }).click();
    await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
    await expectTopbarPrimaryAction(page, "new-quote");
    await page.locator("#dashboardLoadingModal").waitFor({ state: "hidden", timeout: 15000 });
    await page.evaluate(() => {
      const storageKey = tabRecordKey(QUOTE_SESSION_STORAGE_KEY);
      const saved = JSON.parse(window.localStorage.getItem(storageKey) || "{}");
      saved.quoteSessionId = "quote-unrelated-regression";
      saved.activeAppView = "dashboard";
      window.localStorage.setItem(storageKey, JSON.stringify(saved));
    });
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.getByRole("heading", { name: "Quote List" }).waitFor();
    await page.locator("#dashboardLoadingModal").waitFor({ state: "hidden", timeout: 15000 });
    const unrelatedLocalQuoteSessionId = await currentQuoteSessionId(page);
    if (unrelatedLocalQuoteSessionId === restoredQuoteSessionId) {
      throw new Error(`Expected Modify quote regression to use a non-current browser draft, found ${unrelatedLocalQuoteSessionId}.`);
    }
    await page.locator(`.dashboard-session-card[data-quote-session-id="${restoredQuoteSessionId}"]`).click();
    await page.locator('[data-dashboard-panel-action="modify-session"]', { hasText: "Modify quote" }).waitFor({ timeout: 15000 });
    const restoredDetailBeforeModify = await dashboardQuoteSessionDetail(page, restoredQuoteSessionId);
    const restoredUpdatedAtBeforeModify = restoredDetailBeforeModify.quote_session?.updated_at || "";
    if (!restoredUpdatedAtBeforeModify) {
      throw new Error("Expected dashboard session detail to expose updated_at before Modify quote.");
    }
    await page.locator('[data-dashboard-panel-action="modify-session"]', { hasText: "Modify quote" }).click();
    await page.locator("#panel-analysis.is-active").waitFor({ state: "visible", timeout: 15000 });
    await expectTopbarPrimaryAction(page, "dashboard");
    const modifiedQuoteSessionId = await currentQuoteSessionId(page);
    if (modifiedQuoteSessionId !== restoredQuoteSessionId) {
      throw new Error(`Expected Modify quote to restore saved dashboard session ${restoredQuoteSessionId}, found ${modifiedQuoteSessionId}.`);
    }
    const restoredActiveRailTexts = await page.locator(".rail-button.is-active").evaluateAll((buttons) => (
      buttons.map((button) => button.textContent?.trim() || "")
    ));
    if (restoredActiveRailTexts.length !== 1 || restoredActiveRailTexts[0] !== "Output") {
      throw new Error(`Expected Modify quote to open the furthest completed panel Output, found ${JSON.stringify(restoredActiveRailTexts)}.`);
    }
    const restoredFiles = await page.locator("#fileList .file-item").evaluateAll((items) => (
      items.map((item) => item.textContent?.trim() || "")
    ));
    if (restoredFiles.length !== 1 || !restoredFiles[0].includes(TEST_REFERENCE_FILE_NAME)) {
      throw new Error(`Expected refresh to preserve the seeded PDF reference, found ${JSON.stringify(restoredFiles)}.`);
    }
    await page.locator("#backToDashboardButton", { hasText: "Dashboard" }).click();
    await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
    await expectTopbarPrimaryAction(page, "new-quote");
    const restoredCardAfterCleanReturn = page.locator(`.dashboard-session-card[data-quote-session-id="${restoredQuoteSessionId}"]`);
    await restoredCardAfterCleanReturn.waitFor({ state: "visible", timeout: 15000 });
    const restoredDetailAfterCleanReturn = await dashboardQuoteSessionDetail(page, restoredQuoteSessionId);
    const restoredUpdatedAtAfterCleanReturn = restoredDetailAfterCleanReturn.quote_session?.updated_at || "";
    if (restoredUpdatedAtAfterCleanReturn !== restoredUpdatedAtBeforeModify) {
      throw new Error(`Modify -> Dashboard without edits should not rewrite or reorder the session: ${restoredUpdatedAtBeforeModify} -> ${restoredUpdatedAtAfterCleanReturn}.`);
    }
    await restoredCardAfterCleanReturn.click();
    await page.locator('[data-dashboard-panel-action="modify-session"]', { hasText: "Modify quote" }).waitFor({ timeout: 15000 });
    await page.locator('[data-dashboard-panel-action="modify-session"]', { hasText: "Modify quote" }).click();
    await page.locator("#panel-analysis.is-active").waitFor({ state: "visible", timeout: 15000 });
    await expectTopbarPrimaryAction(page, "dashboard");
    await page.locator('.rail-button[data-side-panel="quote_company"]:not([disabled])').waitFor({ timeout: 15000 });
    await page.locator('.rail-button[data-side-panel="quote_company"]').click();
    await page.locator("#quoteCompanyPanel").waitFor({ state: "visible", timeout: 15000 });

    const restoredPresetValue = await page.locator("#presetSelect").inputValue();
    if (restoredPresetValue !== "profile:synthetic-exhibition-fixture-template:synthetic-fixture-default") {
      throw new Error(`Expected refresh to preserve company preset, found ${restoredPresetValue}.`);
    }
    const presetSelectBox = await page.locator("#presetSelect").boundingBox();
    if (!presetSelectBox || presetSelectBox.width < 200) {
      throw new Error("Company preset dropdown is unexpectedly narrow.");
    }
    await page.locator('.rail-button[data-side-panel="customer"]:not([disabled])').waitFor({ timeout: 15000 });
    await page.locator('.rail-button[data-side-panel="customer"]').click();
    await page.mouse.move(4, 4);
    await page.locator("#customerDetailsPanel").waitFor({ state: "visible" });
    await page.locator(".workspace-pane-scroll").evaluate((element) => {
      element.scrollTop = 0;
    });
    const pricingSummary = await page.locator("#selectedPricingReferenceSummary").innerText();
    if (!pricingSummary.includes("Managed in Settings")) {
      throw new Error(`Unexpected pricing reference summary: ${pricingSummary}`);
    }
    const quoteCurrencyValue = await page.locator("#quoteCurrency").inputValue();
    const quoteTaxValue = await page.locator("#quoteTaxLabel").inputValue();
    const quoteRateValue = await page.locator("#quoteTaxRate").inputValue();
    const quoteExchangeRateValue = await page.locator("#quoteExchangeRate").inputValue();
    if (!quoteCurrencyValue) {
      throw new Error("Quote currency field did not have a selected value.");
    }
    if (!/GST|VAT/i.test(quoteTaxValue)) {
      throw new Error(`Unexpected quote tax value: ${quoteTaxValue}`);
    }
    if (!quoteRateValue) {
      throw new Error("Quote tax rate field did not have a value.");
    }
    if (quoteExchangeRateValue !== "1") {
      throw new Error(`Expected same-currency exchange rate to default to 1, found ${quoteExchangeRateValue}.`);
    }
    const currencyBox = await page.locator("#quoteCurrency").boundingBox();
    const exchangeRateBox = await page.locator("#quoteExchangeRate").boundingBox();
    const taxBox = await page.locator("#quoteTaxLabel").boundingBox();
    const taxRateBox = await page.locator("#quoteTaxRate").boundingBox();
    if (!currencyBox || !exchangeRateBox || !taxBox || !taxRateBox) {
      throw new Error("Quote commercial fields were not measurable.");
    }
    if (Math.abs(currencyBox.y - exchangeRateBox.y) > 8 || Math.abs(taxBox.y - taxRateBox.y) > 8 || taxBox.y <= currencyBox.y) {
      throw new Error(`Quote commercial fields are not in the expected 2x2 order: ${JSON.stringify({ currencyBox, exchangeRateBox, taxBox, taxRateBox })}`);
    }
    const selectedPricingValue = await page.locator("#profileSelect").inputValue();
    if (!selectedPricingValue) {
      throw new Error("Pricing reference select did not have a selected value.");
    }
    const profileSelectBox = await page.locator("#profileSelect").boundingBox();
    if (!profileSelectBox || profileSelectBox.width < 200) {
      throw new Error("Pricing reference dropdown is unexpectedly narrow.");
    }
    if (presetSelectBox.width > profileSelectBox.width) {
      throw new Error(`Company preset dropdown width ${presetSelectBox.width} should stay no wider than pricing reference dropdown width ${profileSelectBox.width}.`);
    }
    const customerPricingShot = await screenshot(page, "customer-pricing.png");
    await page.locator("#settingsButton").click();
    await page.locator("#pricingReferenceModal").waitFor({ state: "visible" });
    await page.locator("#pricingReferenceModal").getByRole("heading", { name: "Settings", exact: true }).waitFor();
    await page.locator("#pricingReferenceImportTab").click();
    await page.locator("#pricingReferenceImportPanel").waitFor({ state: "visible" });
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.getByRole("heading", { name: "Swooshz Quote Generator" }).waitFor();
    await page.locator("#pricingReferenceModal").waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#pricingReferenceImportPanel").waitFor({ state: "visible" });
    if ((await page.locator("#pricingReferenceImportTab").getAttribute("aria-selected")) !== "true") {
      throw new Error("Pricing Reference refresh should preserve the Import tab instead of returning to Manage.");
    }
    await page.keyboard.press("Escape");
    await page.locator("#pricingReferenceModal").waitFor({ state: "hidden" });
    await page.locator("#quoteDate").waitFor({ state: "visible" });
    const dateBoldButton = page.locator('[data-date-format-command="bold"]');
    await page.locator("#quoteDate").focus();
    await dateBoldButton.waitFor({ state: "visible" });
    await dateBoldButton.click();
    if ((await dateBoldButton.getAttribute("aria-pressed")) !== "true") {
      throw new Error("Quote date bold formatting did not toggle on.");
    }
    await page.mouse.move(4, 4);
    const activeRailTexts = await page.locator(".rail-button.is-active").evaluateAll((buttons) => (
      buttons.map((button) => button.textContent?.trim() || "")
    ));
    if (activeRailTexts.length !== 1 || activeRailTexts[0] !== "Customer") {
      throw new Error(`Expected only Customer rail item to be active, found ${JSON.stringify(activeRailTexts)}.`);
    }
    const customerShot = await screenshot(page, "customer.png");

    const footerBox = await page.locator(".workspace-pane-footer").boundingBox();
    const viewport = page.viewportSize();
    if (!footerBox || !viewport || footerBox.y + footerBox.height > viewport.height + 1) {
      throw new Error("Workspace footer is not inside the current viewport.");
    }

    await page.setViewportSize({ width: 520, height: 720 });
    await page.evaluate(() => window.scrollTo(0, 0));
    const mobileScrollExtent = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
    if (mobileScrollExtent < 80) {
      throw new Error(`Mobile layout did not create enough page scroll distance: ${mobileScrollExtent}.`);
    }
    const scrollPaneBox = await page.locator(".workspace-pane-scroll").boundingBox();
    if (!scrollPaneBox) {
      throw new Error("Workspace scroll pane was not visible in mobile layout.");
    }
    const mobileScrollBefore = await page.evaluate(() => window.scrollY);
    const paneScrollBefore = await page.locator(".workspace-pane-scroll").evaluate((element) => element.scrollTop);
    await page.mouse.move(scrollPaneBox.x + scrollPaneBox.width / 2, scrollPaneBox.y + Math.min(scrollPaneBox.height / 2, 260));
    await page.mouse.wheel(0, 520);
    await page.waitForTimeout(100);
    let mobileScrollAfter = await page.evaluate(() => window.scrollY);
    let paneScrollAfter = await page.locator(".workspace-pane-scroll").evaluate((element) => element.scrollTop);
    if (mobileScrollAfter <= mobileScrollBefore + 10 && paneScrollAfter <= paneScrollBefore + 10) {
      await page.evaluate(() => {
        if (document.activeElement instanceof HTMLElement) {
          document.activeElement.blur();
        }
        document.body.focus();
      });
      await page.keyboard.press("PageDown");
      await page.waitForTimeout(100);
      mobileScrollAfter = await page.evaluate(() => window.scrollY);
      paneScrollAfter = await page.locator(".workspace-pane-scroll").evaluate((element) => element.scrollTop);
    }
    if (mobileScrollAfter <= mobileScrollBefore + 10 && paneScrollAfter <= paneScrollBefore + 10) {
      throw new Error(`Mobile layout did not scroll from wheel or keyboard input: page ${mobileScrollBefore} -> ${mobileScrollAfter}, pane ${paneScrollBefore} -> ${paneScrollAfter}.`);
    }

    const bodyText = await page.locator("body").innerText();
    if (!bodyText.includes("Upload") || !bodyText.includes("Customer") || !bodyText.includes("Quote date")) {
      throw new Error("Rendered page did not include the expected workspace text.");
    }

    await page.setViewportSize({ width: 1365, height: 768 });
    await page.locator("#backToDashboardButton", { hasText: "Dashboard" }).waitFor({ state: "visible", timeout: 15000 });
    const currentDashboardSessionId = await currentQuoteSessionId(page);
    if (!currentDashboardSessionId) {
      throw new Error("Expected the current quote session id before returning to the dashboard.");
    }
    await page.locator("#backToDashboardButton").click();
    await page.locator("#quoteDashboardPanel").waitFor({ state: "visible", timeout: 15000 });
    await expectTopbarPrimaryAction(page, "new-quote");
    await page.locator("#quoteDashboardPanel").evaluate((element) => {
      element.scrollTop = 0;
    });
    const currentDashboardCard = page.locator(`.dashboard-session-card[data-quote-session-id="${currentDashboardSessionId}"]`);
    await currentDashboardCard.waitFor({ state: "visible", timeout: 15000 });
    const savedStepPills = await currentDashboardCard.locator(".dashboard-status-pill.is-progress").allTextContents();
    if (!savedStepPills.some((text) => /Saved at Output/i.test(text))) {
      throw new Error(`Expected dashboard card to show saved step pill for the current draft, found ${JSON.stringify(savedStepPills)}.`);
    }
    const modifiedDateMetrics = await currentDashboardCard.locator(".dashboard-session-meta-zone div").nth(1).locator("dd").evaluate((element) => {
      const range = document.createRange();
      range.selectNodeContents(element);
      const lineRects = Array.from(range.getClientRects()).filter((rect) => rect.width > 1 && rect.height > 1);
      range.detach();
      return {
        text: element.textContent?.trim() || "",
        lines: lineRects.length,
        height: Math.round(element.getBoundingClientRect().height),
        lineHeight: Number.parseFloat(window.getComputedStyle(element).lineHeight) || 0,
      };
    });
    if (modifiedDateMetrics.lines > 1 || modifiedDateMetrics.height > Math.ceil(modifiedDateMetrics.lineHeight * 1.35)) {
      throw new Error(`Dashboard modified timestamp should stay on one line, found ${JSON.stringify(modifiedDateMetrics)}.`);
    }
    const currentDashboardDetail = await dashboardQuoteSessionDetail(page, currentDashboardSessionId);
    const currentDraftState = currentDashboardDetail.quote_session?.draft_state || {};
    if (!Array.isArray(currentDraftState.images) || !currentDraftState.images.some((image) => image.name === TEST_REFERENCE_FILE_NAME)) {
      throw new Error(`Expected dashboard session draft state to include the reference PDF metadata, found ${JSON.stringify(currentDraftState.images || [])}.`);
    }
    if (JSON.stringify(currentDraftState).includes("data:application/pdf")) {
      throw new Error("Dashboard session draft state should not store raw PDF data URLs.");
    }
    let duplicateDetailRequestCount = 0;
    let releaseInitialDuplicateRequest = null;
    let markFirstDuplicateRequestPaused = null;
    const firstDuplicateRequestPaused = new Promise((resolve) => {
      markFirstDuplicateRequestPaused = resolve;
    });
    let recoveryPhaseArmed = false;
    let recoveryDetailRequestCount = 0;
    let releaseRecoveryDuplicateRequest = null;
    let markRecoveryDuplicateRequestPaused = null;
    let recoveryRequestPauseReached = false;
    let recoveryHandshakeFailed = false;
    const recoveryDuplicateRequestPaused = new Promise((resolve) => {
      markRecoveryDuplicateRequestPaused = resolve;
    });
    const awaitFirstDuplicateRequestPaused = () => new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error("First duplicate detail request pause was not reached.")), 15000);
      firstDuplicateRequestPaused.then(() => {
        clearTimeout(timeout);
        resolve();
      }, (error) => {
        clearTimeout(timeout);
        reject(error);
      });
    });
    const awaitRecoveryDuplicateRequestPaused = () => new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        recoveryHandshakeFailed = true;
        recoveryPhaseArmed = false;
        if (typeof releaseRecoveryDuplicateRequest === "function") releaseRecoveryDuplicateRequest();
        reject(new Error("Recovery duplicate detail request pause was not reached."));
      }, 15000);
      recoveryDuplicateRequestPaused.then(() => {
        clearTimeout(timeout);
        resolve();
      }, (error) => {
        clearTimeout(timeout);
        reject(error);
      });
    });
    const duplicateInterruptionDiagnostics = async (firstRequestPauseReached) => {
      const operation = await page.evaluate(() => {
        try {
          return JSON.parse(window.localStorage.getItem(tabRecordKey(DASHBOARD_OPERATION_STORAGE_KEY)) || "null");
        } catch {
          return null;
        }
      }).catch(() => null);
      const appState = await page.evaluate(() => ({
        appBusy: Boolean(state.isAnalysisRunning || state.isGenerating || state.isPreparingOutput || state.quoteSessionRestoreBusy || state.quoteSessionDashboardBusy),
        restoreBusy: Boolean(state.quoteSessionRestoreBusy),
      })).catch(() => ({ appBusy: false, restoreBusy: false }));
      const duplicateOperationContractValid = Boolean(
        operation
        && operation.type === "duplicate"
        && operation.sourceSessionId === currentDashboardSessionId
        && typeof operation.targetSessionId === "string"
        && operation.targetSessionId.length > 0
        && operation.targetSessionId !== currentDashboardSessionId
      );
      return {
        duplicate_detail_request_count: duplicateDetailRequestCount,
        duplicate_operation_present: Boolean(operation),
        duplicate_operation_type_expected: duplicateOperationContractValid,
        dashboard_loading_modal_visible: await page.locator("#dashboardLoadingModal").isVisible().catch(() => false),
        dashboard_loading_title_expected: await page.locator("#dashboardLoadingTitle", { hasText: "Duplicating quote" }).isVisible().catch(() => false),
        app_busy: appState.appBusy,
        restore_busy: appState.restoreBusy,
        first_request_pause_reached: firstRequestPauseReached,
        recovery_detail_request_count: recoveryDetailRequestCount,
        recovery_phase_armed: recoveryPhaseArmed,
        recovery_request_pause_reached: recoveryRequestPauseReached,
        first_request_release_authority_present: typeof releaseInitialDuplicateRequest === "function",
        recovery_request_release_authority_present: typeof releaseRecoveryDuplicateRequest === "function",
        recovery_handshake_failed: recoveryHandshakeFailed,
      };
    };
    const failDuplicateInterruption = async (message, firstRequestPauseReached) => {
      console.error(JSON.stringify(await duplicateInterruptionDiagnostics(firstRequestPauseReached)));
      throw new Error(message);
    };
    const duplicateDetailPattern = `**/api/quote-sessions/${currentDashboardSessionId}`;
    const duplicateDetailRoute = async (route) => {
      if (route.request().method() !== "GET") {
        await route.continue();
        return;
      }
      duplicateDetailRequestCount += 1;
      if (duplicateDetailRequestCount === 1) {
        await new Promise((resolve) => {
          releaseInitialDuplicateRequest = resolve;
          markFirstDuplicateRequestPaused();
        });
        await route.abort("aborted");
        return;
      }
      if (recoveryPhaseArmed && !recoveryHandshakeFailed && recoveryDetailRequestCount === 0) {
        recoveryDetailRequestCount += 1;
        await new Promise((resolve) => {
          releaseRecoveryDuplicateRequest = resolve;
          markRecoveryDuplicateRequestPaused();
        });
        await route.continue();
        return;
      }
      await route.continue();
    };
    await page.route(duplicateDetailPattern, duplicateDetailRoute);
    let duplicatedTargetCard;
    try {
    await currentDashboardCard.click();
    await page.locator('[data-dashboard-panel-action="duplicate-session"]', { hasText: "Duplicate Quote" }).click();
    let firstRequestPauseReached = false;
    try {
      await awaitFirstDuplicateRequestPaused();
      firstRequestPauseReached = true;
    } catch {
      if (typeof releaseInitialDuplicateRequest === "function") releaseInitialDuplicateRequest();
      await failDuplicateInterruption("Duplicate detail request pause handshake was not reached.", false);
    }
    const interruptedDuplicateOperation = await page.evaluate(() => JSON.parse(
      window.localStorage.getItem(tabRecordKey(DASHBOARD_OPERATION_STORAGE_KEY)) || "null"
    ));
    const duplicateOperationIdentityValid = Boolean(
      interruptedDuplicateOperation
      && interruptedDuplicateOperation.type === "duplicate"
      && interruptedDuplicateOperation.sourceSessionId === currentDashboardSessionId
      && typeof interruptedDuplicateOperation.targetSessionId === "string"
      && interruptedDuplicateOperation.targetSessionId.length > 0
      && interruptedDuplicateOperation.targetSessionId !== currentDashboardSessionId
    );
    if (!duplicateOperationIdentityValid) {
      await failDuplicateInterruption("Duplicate interruption persisted-operation contract failed.", firstRequestPauseReached);
    }
    const dashboardLoadingModalVisible = await page.locator("#dashboardLoadingModal").isVisible().catch(() => false);
    const dashboardLoadingTitleExpected = await page.locator("#dashboardLoadingTitle", { hasText: "Duplicating quote" }).isVisible().catch(() => false);
    if (!dashboardLoadingModalVisible || !dashboardLoadingTitleExpected) {
      await failDuplicateInterruption("Duplicate interruption loading contract failed.", firstRequestPauseReached);
    }

    recoveryPhaseArmed = true;
    const duplicateReload = page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForTimeout(100);
    if (typeof releaseInitialDuplicateRequest !== "function") {
      throw new Error("Initial duplicate detail request was not paused before refresh.");
    }
    releaseInitialDuplicateRequest();
    await duplicateReload;
    await page.getByRole("heading", { name: "Swooshz Quote Generator" }).waitFor();
    await awaitRecoveryDuplicateRequestPaused();
    recoveryRequestPauseReached = true;
    const recoveryDuplicateOperation = await page.evaluate(() => JSON.parse(
      window.localStorage.getItem(tabRecordKey(DASHBOARD_OPERATION_STORAGE_KEY)) || "null"
    ));
    const recoveryDuplicateOperationContractValid = Boolean(
      recoveryDuplicateOperation
      && recoveryDuplicateOperation.type === "duplicate"
      && recoveryDuplicateOperation.sourceSessionId === currentDashboardSessionId
      && typeof recoveryDuplicateOperation.targetSessionId === "string"
      && recoveryDuplicateOperation.targetSessionId.length > 0
      && recoveryDuplicateOperation.targetSessionId !== currentDashboardSessionId
      && recoveryDuplicateOperation.targetSessionId === interruptedDuplicateOperation.targetSessionId
    );
    if (!recoveryDuplicateOperationContractValid) {
      throw new Error("Post-reload duplicate operation contract failed.");
    }
    const recoveryLoadingModalVisible = await page.locator("#dashboardLoadingModal").isVisible();
    const recoveryLoadingTitle = page.locator("#dashboardLoadingTitle");
    const recoveryLoadingTitleVisible = await recoveryLoadingTitle.isVisible();
    const recoveryLoadingTitleText = recoveryLoadingTitleVisible ? (await recoveryLoadingTitle.innerText()).trim() : "";
    if (!recoveryLoadingModalVisible || !recoveryLoadingTitleVisible || recoveryLoadingTitleText !== "Duplicating quote") {
      throw new Error("Post-reload duplicate loading contract failed.");
    }
    if (typeof releaseRecoveryDuplicateRequest !== "function") {
      throw new Error("Recovery duplicate detail request was not held.");
    }
    recoveryPhaseArmed = false;
    releaseRecoveryDuplicateRequest();
    releaseRecoveryDuplicateRequest = null;
    // The copy opens by itself, also after the refresh; its card is on the Dashboard.
    await page.waitForFunction((id) => state.activeAppView === "quote" && state.quoteSessionId === id && !appIsBusy(),
      interruptedDuplicateOperation.targetSessionId, { timeout: 15000 });
    await page.locator("#backToDashboardButton").click();
    duplicatedTargetCard = page.locator(`.dashboard-session-card[data-quote-session-id="${interruptedDuplicateOperation.targetSessionId}"]`);
    await duplicatedTargetCard.waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#dashboardLoadingModal").waitFor({ state: "hidden", timeout: 15000 });
    await page.waitForFunction(() => !window.localStorage.getItem(tabRecordKey(DASHBOARD_OPERATION_STORAGE_KEY)));
    if (await duplicatedTargetCard.count() !== 1) {
      throw new Error(`Duplicate refresh should create exactly one target ${interruptedDuplicateOperation.targetSessionId}.`);
    }

    } catch (error) {
      recoveryPhaseArmed = false;
      recoveryHandshakeFailed = true;
      if (typeof releaseInitialDuplicateRequest === "function") releaseInitialDuplicateRequest();
      if (typeof releaseRecoveryDuplicateRequest === "function") releaseRecoveryDuplicateRequest();
      throw error;
    } finally {
      recoveryPhaseArmed = false;
      await page.unroute(duplicateDetailPattern, duplicateDetailRoute);
    }
    await duplicatedTargetCard.click();
    await page.locator('[data-dashboard-panel-action="delete-session"]').click();
    await page.locator("#confirmQuoteSessionDeleteButton").click();
    await duplicatedTargetCard.waitFor({ state: "detached", timeout: 15000 });

    await currentDashboardCard.click();
    await page.keyboard.press("Delete");
    await page.locator("#quoteSessionDeleteModal").waitFor({ state: "visible", timeout: 15000 });
    await expectQuoteSessionDeleteButtonFocused(page);
    const keyboardSingleDeleteTitle = await page.locator("#quoteSessionDeleteTitle").innerText();
    if (keyboardSingleDeleteTitle !== "Delete quote session?") {
      throw new Error(`Unexpected keyboard single delete confirmation title: ${keyboardSingleDeleteTitle}`);
    }
    const keyboardSingleDeleteCopy = await page.locator("#quoteSessionDeleteText").innerText();
    if (keyboardSingleDeleteCopy !== "This removes the local dashboard record and any saved local exports for this quote session. This cannot be undone.") {
      throw new Error(`Unexpected keyboard single delete confirmation copy: ${keyboardSingleDeleteCopy}`);
    }
    await page.locator("#cancelQuoteSessionDeleteButton").click();
    await page.locator("#quoteSessionDeleteModal").waitFor({ state: "hidden", timeout: 15000 });
    await page.locator("#dashboardSelectedSessionPanel").waitFor({ state: "visible", timeout: 15000 });
    const normalModeCheckboxVisible = await currentDashboardCard.locator(".dashboard-session-select-control").isVisible();
    if (normalModeCheckboxVisible) {
      throw new Error("Row checkbox should stay hidden until Select mode is enabled.");
    }
    const singlePanelActionMetrics = await dashboardPanelActionMetrics(page, "single selection");
    const dashboardSingleSelectedShot = await screenshot(page, "dashboard-single-selected.png");
    await createDashboardSmokeSession(page, "reference-c", {
      sessionIdPrefix: "quote-4f-search-row",
      customerName: "Internal Test Exhibition Booth",
      projectName: "Four Foxtrot Smoke Search",
    });
    await page.getByRole("button", { name: "Clear selected session", exact: true }).click();
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.getByRole("heading", { name: "Quote List" }).waitFor();
    await page.locator("#dashboardLoadingModal").waitFor({ state: "hidden", timeout: 15000 });
    await page.locator("#dashboardSearchInput").fill("Four Foxtrot Smoke Search");
    await page.locator(".dashboard-session-card").first().waitFor({ state: "visible", timeout: 15000 });
    const characterSearchRows = await page.locator(".dashboard-session-card").count();
    if (characterSearchRows !== 1) {
      const matchingCards = await page.locator(".dashboard-session-card").evaluateAll((cards) => cards.map((card) => ({
        id: card.getAttribute("data-quote-session-id"),
        text: card.innerText,
      })));
      throw new Error("Expected search for Four Foxtrot Smoke Search to match only the REF QUOTE-4F row, found " + characterSearchRows + ": " + JSON.stringify(matchingCards) + ".");
    }
    const characterSearchText = await page.locator(".dashboard-session-card").first().innerText();
    if (!characterSearchText.includes("REF QUOTE-4F")) {
      throw new Error(`Search for Four Foxtrot Smoke Search did not return the visible quote reference row: ${characterSearchText}`);
    }
    await page.locator("#dashboardSearchInput").fill("");
    await createDashboardSmokeSession(page, "alpha", { sessionIdPrefix: "quote-7a-playwright-alpha" });
    await createDashboardSmokeSession(page, "beta", { sessionIdPrefix: "quote-2c-hidden-3" });
    await createDashboardSmokeSession(page, "gamma", { sessionIdPrefix: "quote-bulk-extra-1" });
    await createDashboardSmokeSession(page, "delta", { sessionIdPrefix: "quote-bulk-extra-2" });
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.getByRole("heading", { name: "Quote List" }).waitFor();
    await page.locator("#dashboardLoadingModal").waitFor({ state: "hidden", timeout: 15000 });
    await page.locator("#dashboardSearchInput").fill("7a");
    await page.locator(".dashboard-session-card").first().waitFor({ state: "visible", timeout: 15000 });
    const referenceSearchTexts = await page.locator(".dashboard-session-card").evaluateAll((cards) => (
      cards.map((card) => card.innerText || "")
    ));
    if (!referenceSearchTexts.some((text) => text.includes("REF QUOTE-7A"))) {
      throw new Error(`Search for 7a did not return the visible quote reference row among ${referenceSearchTexts.length} visible cards.`);
    }
    await page.locator("#dashboardSearchInput").fill("7a");
    await page.locator(".dashboard-session-card").first().waitFor({ state: "visible", timeout: 15000 });
    const digitSearchTexts = await page.locator(".dashboard-session-card").evaluateAll((cards) => (
      cards.map((card) => card.innerText || "")
    ));
    if (!digitSearchTexts.some((text) => text.includes("REF QUOTE-7A"))) {
      throw new Error(`Repeated search for 7a did not return the visible quote reference row among ${digitSearchTexts.length} visible cards.`);
    }
    await page.locator("#dashboardSearchInput").fill("");
    await createDashboardSmokeSession(page, "untitled-visible", {
      sessionIdPrefix: "quote-2c-untitled-visible",
      customerName: "",
      projectName: "",
    });
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.getByRole("heading", { name: "Quote List" }).waitFor();
    await page.locator("#dashboardLoadingModal").waitFor({ state: "hidden", timeout: 15000 });
    await page.locator("#dashboardSearchInput").fill("untitled customer");
    await page.locator(".dashboard-session-card").first().waitFor({ state: "visible", timeout: 15000 });
    const untitledCustomerTexts = await page.locator(".dashboard-session-card").evaluateAll((cards) => (
      cards.map((card) => card.innerText || "")
    ));
    if (!untitledCustomerTexts.some((text) => text.includes("Untitled customer") && text.includes("REF QUOTE-2C"))) {
      throw new Error(`Search for Untitled customer did not return the visible REF QUOTE-2C fallback row: ${JSON.stringify(untitledCustomerTexts)}`);
    }
    await page.locator("#dashboardSearchInput").fill("untitled quote");
    await page.locator(".dashboard-session-card").first().waitFor({ state: "visible", timeout: 15000 });
    const untitledProjectTexts = await page.locator(".dashboard-session-card").evaluateAll((cards) => (
      cards.map((card) => card.innerText || "")
    ));
    if (!untitledProjectTexts.some((text) => text.includes("Untitled quote") && text.includes("REF QUOTE-2C"))) {
      throw new Error(`Search for Untitled quote did not return the visible REF QUOTE-2C fallback row: ${JSON.stringify(untitledProjectTexts)}`);
    }
    await page.locator("#dashboardSearchInput").fill("Marina Bay Product Launch");
    await page.locator(".dashboard-session-card").first().waitFor({ state: "visible", timeout: 15000 });
    const visibleBulkRows = await page.locator(".dashboard-session-card").count();
    if (visibleBulkRows < 2) {
      throw new Error(`Expected at least two bulk smoke rows, found ${visibleBulkRows}.`);
    }
    const filteredFirstCard = page.locator(".dashboard-session-card").first();
    const selectModeButton = page.locator("#dashboardSelectModeButton", { hasText: "Select" });
    const selectModeBox = await selectModeButton.boundingBox();
    if (!selectModeBox || selectModeBox.height > 40 || selectModeBox.width > 100) {
      throw new Error(`Select mode control is too large: ${JSON.stringify(selectModeBox)}.`);
    }
    await selectModeButton.click();
    await page.locator("#dashboardSelectModeButton", { hasText: "Select all visible" }).waitFor({ state: "visible", timeout: 15000 });
    await filteredFirstCard.locator(".dashboard-session-select-control").waitFor({ state: "visible", timeout: 15000 });
    const firstCardTopBeforeBulk = await filteredFirstCard.evaluate((element) => element.getBoundingClientRect().top);
    await filteredFirstCard.click();
    const firstCardTopAfterBulk = await filteredFirstCard.evaluate((element) => element.getBoundingClientRect().top);
    if (Math.abs(firstCardTopAfterBulk - firstCardTopBeforeBulk) > 12) {
      throw new Error(`Bulk panel selection shifted the session list: ${firstCardTopBeforeBulk} -> ${firstCardTopAfterBulk}.`);
    }
    const rowCheckboxBox = await filteredFirstCard.locator("[data-dashboard-select]").boundingBox();
    if (!rowCheckboxBox || rowCheckboxBox.width > 18 || rowCheckboxBox.height > 18) {
      throw new Error(`Row checkbox is too large: ${JSON.stringify(rowCheckboxBox)}.`);
    }
    await page.locator(".dashboard-session-card.is-selected").first().waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#dashboardSelectedSessionPanel", { hasText: "SELECTED SESSION" }).waitFor({ state: "visible", timeout: 15000 });
    const selectAllButton = page.locator("#dashboardSelectModeButton", { hasText: "Select all visible" });
    const selectAllBox = await selectAllButton.boundingBox();
    if (!selectAllBox || selectAllBox.height > 40 || selectAllBox.width > 180) {
      throw new Error(`Select all control is too large: ${JSON.stringify(selectAllBox)}.`);
    }
    await selectAllButton.click();
    await page.locator(".dashboard-bulk-selection-summary", { hasText: `${visibleBulkRows} quote sessions selected` }).waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#dashboardSelectedSessionPanel", { hasText: `${visibleBulkRows} quote sessions selected` }).waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#dashboardSelectedSessionPanel", { hasText: "Bulk selection" }).waitFor({ state: "visible", timeout: 15000 });
    const bulkPanelActionMetrics = await dashboardPanelActionMetrics(page, "bulk selection");
    if (Math.abs(bulkPanelActionMetrics.bottomGap - singlePanelActionMetrics.bottomGap) > 8) {
      throw new Error(`Dashboard action footer bottom moved between single and bulk states: ${singlePanelActionMetrics.bottomGap}px -> ${bulkPanelActionMetrics.bottomGap}px.`);
    }
    if (Math.abs(bulkPanelActionMetrics.actionX - singlePanelActionMetrics.actionX) > 4) {
      throw new Error(`Dashboard action footer x offset moved between single and bulk states: ${singlePanelActionMetrics.actionX}px -> ${bulkPanelActionMetrics.actionX}px.`);
    }
    if (Math.abs(bulkPanelActionMetrics.actionWidth - singlePanelActionMetrics.actionWidth) > 4) {
      throw new Error(`Dashboard action footer width changed between single and bulk states: ${singlePanelActionMetrics.actionWidth}px -> ${bulkPanelActionMetrics.actionWidth}px.`);
    }
    if (Math.abs(bulkPanelActionMetrics.deleteClearGap - singlePanelActionMetrics.deleteClearGap) > 4) {
      throw new Error(`Dashboard delete/clear spacing changed between single and bulk states: ${singlePanelActionMetrics.deleteClearGap}px -> ${bulkPanelActionMetrics.deleteClearGap}px.`);
    }
    await page.setViewportSize({ width: 520, height: 720 });
    const mobileBulkPanelActionMetrics = await dashboardPanelActionMetrics(page, "mobile bulk selection");
    if (mobileBulkPanelActionMetrics.bottomGap < 8 || mobileBulkPanelActionMetrics.bottomGap > 36) {
      throw new Error(`Mobile bulk action footer is not bottom anchored: ${mobileBulkPanelActionMetrics.bottomGap}px gap.`);
    }
    const dashboardSelectedMobileShot = await screenshot(page, "dashboard-selected-mobile.png");
    await page.setViewportSize({ width: 1365, height: 768 });
    await page.locator("#dashboardSelectedSessionPanel", { hasText: "Bulk selection" }).waitFor({ state: "visible", timeout: 15000 });
    const bulkExtraBlocks = await page.locator(".dashboard-bulk-breakdown, .dashboard-bulk-value-card").count();
    if (bulkExtraBlocks !== 0) {
      throw new Error("Bulk panel should not show status breakdown or combined value blocks.");
    }
    const bulkPanelText = await page.locator("#dashboardSelectedSessionPanel").innerText();
    if (bulkPanelText.includes("Status breakdown") || bulkPanelText.includes("Combined Value")) {
      throw new Error("Bulk panel copy still includes removed status or combined value sections.");
    }
    const selectAllChecked = await page.locator("#dashboardSelectModeButton").evaluate((button) => button.classList.contains("is-all-selected"));
    if (!selectAllChecked) {
      throw new Error("Select all control did not enter the checked visual state after selecting all visible rows.");
    }
    await selectAllButton.click();
    const selectedAfterDeselectAll = await page.locator(".dashboard-session-card.is-selected").count();
    if (selectedAfterDeselectAll !== 0) {
      throw new Error(`Select all toggle did not deselect visible rows: ${selectedAfterDeselectAll} remain selected.`);
    }
    await page.locator("#dashboardSelectedSessionPanel").waitFor({ state: "hidden", timeout: 15000 });
    await page.locator("#dashboardSelectModeButton", { hasText: "Select" }).waitFor({ state: "visible", timeout: 15000 });
    const returnedToNoneMode = await page.locator("#dashboardSelectModeButton").evaluate((button) => (
      !button.classList.contains("is-all-selected")
        && !button.classList.contains("is-selecting")
        && button.getAttribute("aria-pressed") === "false"
    ));
    if (!returnedToNoneMode) {
      throw new Error("Select all toggle did not return the control to the original Select mode.");
    }
    const rowCheckboxVisibleAfterDeselectAll = await filteredFirstCard.locator(".dashboard-session-select-control").isVisible();
    if (rowCheckboxVisibleAfterDeselectAll) {
      throw new Error("Row checkboxes stayed visible after Select all visible was toggled off.");
    }
    await page.locator("#dashboardSelectModeButton", { hasText: "Select" }).click();
    await page.locator("#dashboardSelectModeButton", { hasText: "Select all visible" }).waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#dashboardSelectModeButton", { hasText: "Select all visible" }).click();
    await page.locator(".dashboard-bulk-selection-summary", { hasText: `${visibleBulkRows} quote sessions selected` }).waitFor({ state: "visible", timeout: 15000 });
    await page.locator("#quoteDashboardPanel").evaluate((panel) => {
      panel.scrollTop = 0;
    });
    const dashboardSelectedShot = await screenshot(page, "dashboard-selected.png");
    await page.locator("[data-dashboard-select]").first().focus();
    await page.keyboard.press("Delete");
    await page.locator("#quoteSessionDeleteModal").waitFor({ state: "visible", timeout: 15000 });
    await expectQuoteSessionDeleteButtonFocused(page);
    const keyboardDeleteTitle = await page.locator("#quoteSessionDeleteTitle").innerText();
    if (keyboardDeleteTitle !== `Delete ${visibleBulkRows} selected quote sessions?`) {
      throw new Error(`Unexpected keyboard bulk delete confirmation title: ${keyboardDeleteTitle}`);
    }
    await page.locator("#cancelQuoteSessionDeleteButton").click();
    await page.locator("#quoteSessionDeleteModal").waitFor({ state: "hidden", timeout: 15000 });
    await page.locator('[data-dashboard-panel-action="delete-selected"]', { hasText: "Delete selected" }).click();
    await page.locator("#quoteSessionDeleteModal").waitFor({ state: "visible", timeout: 15000 });
    await expectQuoteSessionDeleteButtonFocused(page);
    const dashboardDeleteModalShot = await screenshot(page, "dashboard-delete-modal.png");
    const bulkDeleteTitle = await page.locator("#quoteSessionDeleteTitle").innerText();
    if (bulkDeleteTitle !== `Delete ${visibleBulkRows} selected quote sessions?`) {
      throw new Error(`Unexpected bulk delete confirmation title: ${bulkDeleteTitle}`);
    }
    const bulkDeleteCopy = await page.locator("#quoteSessionDeleteText").innerText();
    if (bulkDeleteCopy !== "This removes the selected local dashboard records and any saved local exports for those quote sessions. This cannot be undone.") {
      throw new Error(`Unexpected bulk delete confirmation copy: ${bulkDeleteCopy}`);
    }
    await page.locator("#cancelQuoteSessionDeleteButton").click();
    await page.locator("#quoteSessionDeleteModal").waitFor({ state: "hidden", timeout: 15000 });
    await page.locator('[data-dashboard-panel-action="delete-selected"]', { hasText: "Delete selected" }).click();
    await page.locator("#quoteSessionDeleteModal").waitFor({ state: "visible", timeout: 15000 });
    await expectQuoteSessionDeleteButtonFocused(page);
    await page.locator("#confirmQuoteSessionDeleteButton").click();
    await page.waitForFunction(() => document.querySelectorAll(".dashboard-session-card").length === 0, null, { timeout: 15000 });
    // Playwright empties a box with the Delete key, and no key reaches the page behind the loading window (#443 row 25).
    await page.locator("#dashboardLoadingModal").waitFor({ state: "hidden", timeout: 15000 });
    await page.locator("#dashboardSearchInput").fill("");
    await currentDashboardCard.waitFor({ state: "visible", timeout: 15000 });
    await currentDashboardCard.click();
    await page.locator('[data-dashboard-panel-action="delete-session"]', { hasText: "Delete session" }).click();
    await page.locator("#quoteSessionDeleteModal").waitFor({ state: "visible", timeout: 15000 });
    await expectQuoteSessionDeleteButtonFocused(page);
    const singleDeleteCopy = await page.locator("#quoteSessionDeleteText").innerText();
    if (singleDeleteCopy !== "This removes the local dashboard record and any saved local exports for this quote session. This cannot be undone.") {
      throw new Error(`Unexpected single delete confirmation copy: ${singleDeleteCopy}`);
    }
    await page.keyboard.press("Enter");
    await currentDashboardCard.waitFor({ state: "detached", timeout: 15000 });
    await page.locator("#newQuoteButton:not([disabled])").click();
    await page.locator("#imageIntake").waitFor({ state: "visible", timeout: 15000 });

    await verifyMobileHeaderOrder(page);
    await verifyMobileBasisLegendAndOutputCards(page);
    await verifyConfirmBasisSurvivesImmediateRefresh(page);
    await verifyGenerationLoadingModalSurvivesRefresh(page);
    await verifyGenerationTerminalRecoveryAfterRefresh(page);


    requireNoQuoteSessionRateLimits(networkProblems);
    console.log(JSON.stringify({
      status: "ok",
      url: page.url(),
      screenshots: [
        dashboardShot,
        homeShot,
        customerPricingShot,
        customerShot,
        dashboardSingleSelectedShot,
        dashboardSelectedShot,
        dashboardSelectedMobileShot,
        dashboardDeleteModalShot,
      ].filter(Boolean),
      consoleProblems,
      networkProblems,
    }, null, 2));
  } catch (error) {
    await writeFailureDiagnostics({ page, serverInfo, networkProblems, consoleProblems }).catch((problem) => {
      console.error(`Could not write the failure diagnostics: ${problem.message}`);
    });
    throw error;
  } finally {
    try {
      await browser?.close();
    } finally {
      await stopServer(serverInfo);
    }
  }
  // Keep real mocked-provider pricing and current XLSX coverage in the default CI path.
  if (!options.screenshots) await runG3PricingScope();

}

main().catch((error) => {
  console.error(error.stack || error.message || error);
  process.exitCode = 1;
});
