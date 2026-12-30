"""The browser checks' test server (`scripts/lib/synthetic-quote-run.mjs`) never holds a run until the job's time limit.

A server that is not ready in time is stopped and fails the start; one that exits first, or cannot start, fails it at once with
the reason; one a signal killed does not keep close() waiting; one
that stops while the browser waits fails that wait at once; one the run restarts itself is no failure. A run that fails prints why the app refused what it did. The test stops only the programs it still holds. Each case runs the real class against a stand-in server: a
tiny Node.js program that prints the address line the real one prints, or nothing. Loopback only, no app, no paid AI.
"""
import json
import subprocess
import unittest

from tests import test_webapp as fixtures

SCRIPT = r"""
import { SyntheticQuoteRun } from "./scripts/lib/synthetic-quote-run.mjs";
import childProcess from "node:child_process";
import { once } from "node:events";
import { createRequire, syncBuiltinESMExports } from "node:module";
import path from "node:path";

const { chromium } = createRequire(path.resolve("package.json"))("playwright");
// A stand-in server: it prints the address line if told to, then idles.
const server = (ready) => [process.execPath, ["-e", (ready ? "console.log('http://127.0.0.1:9');" : "") + "setInterval(() => {}, 1000);"]];
// The stand-ins the class starts, the newest last. Each is asked after and stopped by its own handle, never by its number:
// a number can belong to another program by then, and number 0 is this script itself.
const standIns = [];
const { spawn } = childProcess;
childProcess.spawn = (command, ...rest) => {
  const child = spawn(command, ...rest);
  if (command === process.execPath) standIns.push(child);
  return child;
};
syncBuiltinESMExports();
const ended = (child) => child.exitCode !== null || child.signalCode !== null;
const stop = (child) => child.kill();
process.on("exit", () => standIns.forEach(stop));
const within = (promise, ms) => Promise.race([promise.then(() => "done", (error) => "failed: " + error.message),
  new Promise((resolve) => setTimeout(() => resolve("still waiting after " + ms + " ms"), ms))]);
// close() reports a failure through process.exitCode; read it, then clear it so only this script's own answer counts.
const reported = () => { const code = process.exitCode; process.exitCode = 0; return code === 1; };
const results = {};

// Not ready in time: the start fails within its limit, and the server is stopped.
{
  const run = new SyntheticQuoteRun("never-ready");
  const started = Date.now();
  const outcome = await within(run.spawnServer(...server(false), 1000), 15000);
  results.neverReady = { outcome: outcome.split(":")[0] + ":" + (outcome.includes("not ready in 1 s") ? " not ready" : " other"),
    seconds: Math.round((Date.now() - started) / 1000), stopped: ended(standIns.at(-1)) };
}

// Exits before it is ready, or cannot start at all: the start fails at once and says how it ended.
for (const [name, command, args] of [["exitedEarly", process.execPath, ["-e", "process.exit(3);"]],
  ["missing", path.resolve("no-such-program"), []]]) {
  const run = new SyntheticQuoteRun(name);
  const started = Date.now();
  const outcome = await within(run.spawnServer(command, args), 15000);
  results[name] = { outcome: outcome.split(":").slice(0, 2).join(":"), fast: Date.now() - started < 10000, close: await within(run.close(), 10000), reported: reported() };
}

// Killed by a signal, in database mode: close() still returns at once, and reports that the server stopped early.
{
  const run = new SyntheticQuoteRun("killed");
  run.storage = "database";
  await run.spawnServer(...server(true));
  run.server.child.kill("SIGKILL");
  await run.server.ended;
  results.killed = { close: await within(run.close(), 10000), reported: reported() };
}

// Stopped while the browser waits on a page: that wait fails at once, and the run cannot pass.
{
  const run = new SyntheticQuoteRun("stopped-mid-run");
  run.browser = await chromium.launch({ headless: true });
  const page = await run.browser.newPage();
  await run.spawnServer(...server(true));
  const waiting = within(page.waitForFunction(() => false, null, { timeout: 60000 }), 15000);
  run.server.child.kill("SIGKILL");
  const wait = await waiting;
  let finished = "passed";
  try { run.finish({}); } catch (error) { finished = "failed: " + error.message; }
  results.stoppedMidRun = { wait: wait.split(":")[0], finish: finished, close: await within(run.close(), 10000), reported: reported() };
}

// Restarted as a run does between steps: the old server's stop is not taken for a failure, and the run goes on.
{
  const run = new SyntheticQuoteRun("restarted");
  run.storage = "file";
  run.browser = await chromium.launch({ headless: true });
  await run.spawnServer(...server(true));
  const first = standIns.at(-1);
  run.startServer = () => run.spawnServer(...server(true));
  const restart = await within(run.restartServer(), 15000);
  await new Promise((resolve) => setTimeout(resolve, 200));
  const connected = run.browser.isConnected();
  let finished = "passed";
  try { run.finish({}); } catch (error) { finished = "failed: " + error.message; }
  results.restarted = { restart, connected, finish: finished, firstStopped: ended(first),
    close: await within(run.close(), 10000), reported: reported(), secondStopped: ended(standIns.at(-1)) };
}

// A server that runs until the end is stopped by close(), and nothing is reported.
{
  const run = new SyntheticQuoteRun("normal");
  run.storage = "file";
  await run.spawnServer(...server(true));
  results.normal = { close: await within(run.close(), 10000), reported: reported(), stopped: ended(standIns.at(-1)) };
}

// A stand-in that ended long ago, whose number another program has by now: stopping it leaves that program alone. The other
// program says every word it is told, so one that answers still runs.
{
  const other = spawn(process.execPath, ["-e", "process.stdin.pipe(process.stdout);"], { windowsHide: true, stdio: ["pipe", "pipe", "ignore"] });
  await once(other, "spawn");
  const gone = standIns.at(-1);
  gone.pid = other.pid;
  const endedBefore = ended(gone);
  stop(gone);
  const said = Promise.race([once(other.stdout, "data").then(() => "still runs"), once(other, "exit").then(() => "was stopped")]);
  other.stdin.on("error", () => {});
  other.stdin.write("there?");
  results.endedLongAgo = { endedBefore, other: await said };
  other.kill();
}

// End even if a server or a wait would keep this process alive.
process.stdout.write(JSON.stringify(results) + "\n", () => process.exit(0));
"""


# A page asks a stand-in app that refuses, and the run fails before the last reason has arrived, with a long error and a long
# server log around it.
REFUSED_SCRIPT = r"""
import { SyntheticQuoteRun } from "./scripts/lib/synthetic-quote-run.mjs";
import { createRequire } from "node:module";
import http from "node:http";
import path from "node:path";

const { chromium } = createRequire(path.resolve("package.json"))("playwright");
const app = http.createServer((request, response) => {
  if (request.url === "/login") {
    response.setHeader("content-type", "text/html");
    return response.end('<form method="post" action="/"><label>Email <input></label><label>Password <input type="password"></label><button>Sign in</button></form>');
  }
  const [status, body] = request.url === "/api/jobs" ? [400, { status: "blocked", errors: ["Analysis evidence storage is unavailable."], reason_code: "made_up_reason", error_code: "MADE_UP", quote: "PLANTED WORDS" }]
    : request.url.startsWith("/api/other") ? [409, { errors: ["x".repeat(5000)] }] : [200, {}];
  response.writeHead(status, { "content-type": "application/json" });
  if (request.headers["x-late"]) { response.flushHeaders(); return setTimeout(() => response.end(JSON.stringify(body)), 400); }
  return response.end(JSON.stringify(body));
}).listen(0, "127.0.0.1");
await new Promise((resolve) => app.once("listening", resolve));
const baseUrl = `http://127.0.0.1:${app.address().port}`;
const browser = await chromium.launch({ headless: true });
const run = new SyntheticQuoteRun("refused");
run.browser = browser;
run.server = { baseUrl, boundary: { newContext: () => browser.newContext() } };
const page = await run.signedInPage();
await page.evaluate(async () => {
  for (let at = 0; at < 9; at += 1) await (await fetch("/api/other-" + at, { method: "POST" })).text();
  await (await fetch("/api/jobs", { method: "POST" })).text();
  await fetch("/api/jobs", { method: "POST", headers: { "x-late": "1" } });
});
if (process.argv[1] === "page closed first") await page.context().close();
run.serverErr = "GET /static/app.js 200\n".repeat(1000);
run.fail(new Error("the run waited too long" + "\n  - waiting for a line".repeat(1000)));
run.server = null;
await run.close();
app.close();
process.exitCode = 0;
"""

SAVES_SCRIPT = r"""
import { QuoteSaveCounter } from "./scripts/lib/synthetic-quote-run.mjs";
const saves = new QuoteSaveCounter();
const send = (times, address, path = "") => { for (let at = 0; at < times; at += 1) saves.count(address, "POST", "http://127.0.0.1/api/quote-sessions" + path); };
send(QuoteSaveCounter.LIMIT, "203.0.113.1");
send(QuoteSaveCounter.LIMIT, "203.0.113.2");
send(1, "203.0.113.1", "/pricing-selections");
const atTheLimit = saves.tooMany();
send(1, "203.0.113.2");
console.log(JSON.stringify({ limit: QuoteSaveCounter.LIMIT, atTheLimit, over: saves.tooMany() }));
"""


class SyntheticQuoteRunServerTest(unittest.TestCase):
    maxDiff = None

    def test_a_run_with_more_saves_from_one_browser_than_the_app_takes_in_a_minute_says_so(self):
        result = subprocess.run([fixtures.require_node(self), '--input-type=module', '-e', SAVES_SCRIPT],
                                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        saves = json.loads(result.stdout)
        routes = {*fixtures.webapp.RATE_LIMITED_PER_PERSON, '/api/quote-sessions/:id'}
        self.assertEqual({fixtures.webapp.POST_RATE_LIMITS[route] for route in routes}, {saves['limit']})
        self.assertEqual(saves['atTheLimit'], '')
        self.assertIn('31 saves from one browser (203.0.113.2 /api/quote-sessions): the app takes 30 a minute.', saves['over'])

    def test_a_failed_run_says_why_the_app_refused_wherever_its_output_is_cut(self):
        refused = ('2x POST /api/jobs 400 {"reason_code":"made_up_reason","error_code":"MADE_UP",'
                   '"errors":["Analysis evidence storage is unavailable."]}')
        for case in ('page open', 'page closed first'):
            with self.subTest(case=case):
                result = subprocess.run([fixtures.require_node(self), '--input-type=module', '-e', REFUSED_SCRIPT, case],
                                        text=True, capture_output=True, cwd=fixtures.ROOT, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr[-3000:])
                for part in (result.stderr[:4000], result.stderr[-2000:]):
                    self.assertIn(refused, part)
                self.assertIn('the run waited too long', result.stderr[:4000])
                self.assertNotIn('PLANTED WORDS', result.stderr)

    def test_a_failed_or_stopped_server_never_holds_the_run(self):
        result = subprocess.run([fixtures.require_node(self), '--input-type=module', '-e', SCRIPT],
                                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=120)
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-3000:])
        results = json.loads(result.stdout.strip().splitlines()[-1])
        results['neverReady']['fast'] = results['neverReady'].pop('seconds') < 10
        self.assertEqual(results, {
            # Not ready in 1 s: the start fails at once and the server is stopped.
            'neverReady': {'outcome': 'failed: not ready', 'fast': True, 'stopped': True},
            # Exited, or never started, before it was ready: the start fails at once with the reason, not as "not ready".
            'exitedEarly': {'outcome': 'failed: server exited 3', 'fast': True, 'close': 'done', 'reported': False},
            'missing': {'outcome': 'failed: server exited not started', 'fast': True, 'close': 'done', 'reported': False},
            # Killed by a signal in database mode: close() returns and reports it.
            'killed': {'close': 'done', 'reported': True},
            # Stopped while the browser waits: the wait fails at once and the run cannot pass.
            'stoppedMidRun': {'wait': 'failed', 'finish': 'failed: the server stopped (SIGKILL) before the run ended',
                              'close': 'done', 'reported': True},
            # Restarted between steps: the old server's stop is no failure, the browser stays open and the run passes.
            'restarted': {'restart': 'done', 'connected': True, 'finish': 'passed', 'firstStopped': True,
                          'close': 'done', 'reported': False, 'secondStopped': True},
            # A server that runs to the end is stopped by close(), with nothing reported.
            'normal': {'close': 'done', 'reported': False, 'stopped': True},
            # One that ended long ago is not stopped again by a number that another program has now.
            'endedLongAgo': {'endedBefore': True, 'other': 'still runs'},
        })

if __name__ == '__main__':
    unittest.main()
