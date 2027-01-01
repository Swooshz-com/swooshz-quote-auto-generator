// Runs scripts/live-feature-run.mjs against a made-up server on this machine, with a made-up OK comment and the page file
// on disk as the release's. tests/test_live_feature_run.mjs uses it, and starts it as its own process to stop it half way.
// usage: node tests/live_run_driver.mjs <settings.json>
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { chromium } from "playwright";
import { liveFeatureRun } from "../scripts/live-feature-run.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const RELEASE = "a".repeat(40);

// Chromium as one client of its own for the made-up server, which limits each client's requests per minute.
const asClient = (address) => ({
  launch: async (options) => {
    const browser = await chromium.launch(options);
    return { newContext: (more) => browser.newContext({ ...more, extraHTTPHeaders: { "X-Forwarded-For": address } }), close: () => browser.close() };
  },
});

// parts: what a test hands in besides, such as its own wait.
// settings: { command: "run"|"clean", baseUrl, work, env, address, steps?, list?, cap?, designFile?, helperOn?, page? }. Each
// "work" folder is an OK of its own. helperOn: what the release's settings say of the 3D helper. page: the page file served,
// where that is not the one on disk.
export async function drive({ command, baseUrl, work, env, address, steps, list, cap = 1, designFile, helperOn = true, page = path.join(root, "webapp/static/app.js") }, print = console.log, parts = {}) {
  const now = new Date(Math.floor(Date.now() / 1000) * 1000);
  const stamp = (at) => at.toISOString().replace(".000Z", "Z");
  const ok = { schema: "sqag-live-run-ok/v1", record: "12345", release_commit: RELEASE, host: new URL(baseUrl).host, roles: "admin+staff", ai_cap_usd: cap, high_quality: false, expires_at: stamp(new Date(now.getTime() + 3600000)) };
  const file = path.join(work, "ok.json");
  fs.writeFileSync(file, JSON.stringify(ok));
  const line = `LIVE-RUN-OK v1 release=${RELEASE} host=server-ip:${new URL(baseUrl).port} roles=admin+staff ai_cap_usd=${cap} high_quality=no expires=${ok.expires_at}`;
  const argv = command === "clean" ? ["clean", "--run", list] : ["run", "--ok", file, ...(steps ? ["--steps", steps] : []), ...(designFile ? ["--design-file", designFile] : [])];
  return liveFeatureRun([...argv, "--allow-loopback-http"], {
    ...parts, env: { ...env }, chromium: asClient(address), print, logs: path.join(work, "live-run"), ledgers: path.join(work, "ledgers"),
    readComment: async () => ({ id: 12345, author_association: "MEMBER", created_at: stamp(now), body: `Made up.\n\n${line}\n` }),
    releaseFiles: { requireReviewed: async () => "release", appHash: async () => createHash("sha256").update(fs.readFileSync(page)).digest("hex"), helperIsOn: async () => helperOn },
  });
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) process.exitCode = await drive(JSON.parse(fs.readFileSync(process.argv[2], "utf8")));
