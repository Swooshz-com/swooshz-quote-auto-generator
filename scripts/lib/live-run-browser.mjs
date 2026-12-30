// The browser of a live feature run. It has no network of its own: every way out of it ends at a proxy address where
// nothing listens, so a request the guard never sees (a page can send one as it closes) goes nowhere. Each request
// that is seen is put to the guard, sent from here, and its answer handed to the page.
import { createHash } from "node:crypto";
import { RefusedWrite } from "./live-run-guard.mjs";
import { StepView } from "./live-run-view.mjs";

const NOWHERE = ["--proxy-server=http://127.0.0.1:9", "--proxy-bypass-list=<-loopback>"];
const LOOPBACK = new Set(["127.0.0.1", "localhost", "[::1]"]);
const ANSWER_MS = 5 * 60 * 1000;
const MAX_HOPS = 5;
const READS = new Set(["GET", "HEAD"]);

export class CutOffError extends Error {}

const jsonOf = async (response) => response.json().catch(() => null);
// The app's 404 has a text in "error", or the status "not_found". What stands in front of it may answer in JSON of its own.
const saysNotThere = (body) => typeof body?.error === "string" || body?.status === "not_found";

// Reads what the guard and clean-up need to know, as the person signed in to one browser.
export class SeatReader {
  #get;

  constructor(baseUrl, get) {
    this.baseUrl = baseUrl;
    this.#get = get;
  }

  async #json(path, { missing = false } = {}) {
    const response = await this.#get(this.baseUrl + path, { maxRedirects: 0, timeout: 60000 });
    const asked = missing && response.status() === 404;
    const body = response.status() === 200 || asked ? await jsonOf(response) : null;
    // Only the app's own 404 says that something is not there.
    const notThere = asked && saysNotThere(body);
    if (!body || (asked && !notThere)) throw new Error(`the app answered ${response.status()} to a read the run needs`);
    return notThere ? null : body;
  }

  async signedIn() {
    const session = await this.#json("/api/session");
    const page = await this.#get(this.baseUrl + "/static/app.js", { maxRedirects: 0, timeout: 60000 });
    const appHash = page.status() === 200 ? createHash("sha256").update(await page.body()).digest("hex") : null;
    return { who: session.authenticated === true ? session.staff_identity : null, appHash };
  }

  async jobStatus(id) {
    return (await this.#json(`/api/jobs/${id}`, { missing: true }))?.status ?? "missing";
  }

  async #all(kind) {
    if (kind === "price_list") {
      return (await this.#json("/api/settings/pricing-references")).pricing_references
        .filter((item) => item.source === "company").map((item) => ({ id: item.id, name: item.label, remove: `/api/settings/pricing-references/${item.id}?source=company` }));
    }
    if (kind === "profile") {
      return (await this.#json("/api/settings/profiles")).company_profiles
        .map((item) => ({ id: item.id, name: item.label, remove: `/api/settings/profiles/${item.id}?revision=${item.revision}` }));
    }
    const { templates, default_template_id: defaultTemplate } = await this.#json("/api/settings/quote-templates");
    return templates.map((item) => ({ id: item.id, name: item.name, isDefault: item.id === defaultTemplate, remove: `/api/settings/quote-templates/${item.id}?save_number=${item.save_number}` }));
  }

  // One item as the server has it now, or null when it is not there.
  async item(kind, id) {
    if (kind !== "quote") {
      const found = (await this.#all(kind)).find((item) => item.id === id) ?? null;
      return found && kind === "price_list" ? this.#priceListVersion(found) : found;
    }
    const quote = (await this.#json(`/api/quote-sessions/${id}`, { missing: true }))?.quote_session;
    return quote ? { id, viewOnly: quote.view_only === true, aiTotal: quote.ai_spend?.total, remove: `/api/quote-sessions/${id}` } : null;
  }

  // A price list's delete names the version it was read at. A server from before that, as after a rollback, gives none
  // and asks for none.
  async #priceListVersion(item) {
    const detail = await this.#json(item.remove, { missing: true });
    if (!detail) return null;
    return detail.save_revision ? { ...item, remove: `${item.remove}&save_revision=${encodeURIComponent(detail.save_revision)}` } : item;
  }

  async named(kind, name) {
    return kind === "quote" ? [] : (await this.#all(kind)).filter((item) => item.name === name);
  }

  // Every item this sign-in can see, ids only. Price lists and templates need the admin sign-in.
  async list({ settings }) {
    const ids = (items) => items.map((item) => item.id);
    const quote = (await this.#json("/api/quote-sessions")).quote_sessions.map((item) => item.session_id);
    const profile = ids(await this.#all("profile"));
    if (!settings) return { ids: { quote, profile, price_list: [], template: [] }, defaultTemplate: null };
    const templates = await this.#all("template");
    return { ids: { quote, profile, price_list: ids(await this.#all("price_list")), template: ids(templates) }, defaultTemplate: templates.find((item) => item.isDefault).id };
  }
}

// One signed-in browser: a guarded context, its reader, and the guard's record of it. What can send without the guard is
// private to it, and only "steps" is ever handed to a step.
class GuardedWindow {
  #guard;
  #context;
  #get;
  #fetch;

  constructor(guard, seatName, context) {
    this.#guard = guard;
    this.#context = context;
    this.#get = context.request.get.bind(context.request);
    this.#fetch = context.request.fetch.bind(context.request);
    this.baseUrl = guard.baseUrl;
    this.reader = new SeatReader(guard.baseUrl, this.#get);
    this.record = guard.window(seatName, this.reader);
    const view = new StepView(context, (url, options) => this.#read(url, options));
    // seat: a copy, so a step cannot change whose items the guard takes this window's to be.
    this.steps = Object.freeze({ baseUrl: this.baseUrl, seat: Object.freeze({ ...this.record.seat }), context: view.context, close: () => this.close() });
  }

  async prepare() { await this.#context.route("**/*", (route) => this.#carry(route)); }

  // Playwright's own request object sends from here, past the page's route, so steps may only read with it.
  async #read(url, options = {}) {
    const method = String(options?.method ?? "GET").toUpperCase();
    if (typeof url !== "string" || new URL(url, this.baseUrl).origin !== this.baseUrl || !READS.has(method)) {
      this.#guard.stop("a step used the request object to write");
      throw new RefusedWrite("the request object may only read this app");
    }
    const { href } = new URL(url, this.baseUrl);
    return this.#fetch(href, { ...options, url: href, method, maxRedirects: 0 });
  }

  async #carry(route) {
    const request = route.request();
    const url = new URL(request.url());
    // A page's own data, or a part of the browser itself (its PDF viewer): not a request to anywhere, and this
    // browser has no network to send one with.
    if (["data:", "blob:", "about:", "chrome:", "chrome-extension:"].includes(url.protocol)) return route.continue().catch(() => {});
    const gone = () => route.abort("blockedbyclient").catch(() => {});
    let ticket;
    try {
      ticket = await this.#guard.admit(this.record, { method: request.method(), url: request.url(), body: request.postDataBuffer() });
    } catch {
      return gone();
    }
    let response;
    try {
      // Sent once. Nothing here tries again, whatever happens to it or to the page.
      response = await route.fetch({ maxRedirects: 0, maxRetries: 0, timeout: ANSWER_MS });
      if (ticket.wantsAnswer) ticket.answered(response.status(), await jsonOf(response));
    } catch {
      ticket.unanswered();
      return gone();
    }
    const to = response.status() >= 300 && response.status() < 400 ? response.headers().location : null;
    if (!to) return route.fulfill({ response }).catch(() => {});
    return this.#follow(route, request, response, new URL(to, url)).catch(gone);
  }

  // A redirect is a new request: it is only ever a read, and the guard judges it again, which keeps it on this site.
  async #follow(route, request, response, target) {
    const asRead = READS.has(request.method()) || [301, 302, 303].includes(response.status());
    if (!asRead) {
      this.#guard.stop("the app redirected a write");
      throw new RefusedWrite("a redirect the run does not follow");
    }
    if (request.resourceType() === "document") {
      const address = JSON.stringify(target.href).replace(/</g, "\\u003c");
      return route.fulfill({ status: 200, contentType: "text/html; charset=utf-8", body: `<!doctype html><script>location.replace(${address})</script>` });
    }
    for (let hop = 1; hop <= MAX_HOPS; hop += 1) {
      await this.#guard.admit(this.record, { method: "GET", url: target.href });
      const next = await route.fetch({ url: target.href, method: "GET", maxRedirects: 0, maxRetries: 0, timeout: ANSWER_MS });
      const to = next.status() >= 300 && next.status() < 400 ? next.headers().location : null;
      if (!to) return route.fulfill({ response: next });
      target = new URL(to, target);
    }
    throw new RefusedWrite("too many redirects");
  }

  // Clean-up's own writes, with no page: the same guard, the same one send.
  async send(method, path) {
    const url = this.baseUrl + path;
    const session = await jsonOf(await this.#get(this.baseUrl + "/api/session", { maxRedirects: 0 }));
    const ticket = await this.#guard.admit(this.record, { method, url });
    try {
      const response = await this.#fetch(url, { method, maxRedirects: 0, maxRetries: 0, headers: { [session.csrf_header]: session.csrf_token, Origin: this.baseUrl } });
      ticket.answered(response.status(), await jsonOf(response));
      return response.status();
    } catch (error) {
      ticket.unanswered();
      throw error;
    }
  }

  async closePages() {
    for (const page of this.#context.pages()) await page.close().catch(() => {});
  }

  async close() {
    this.#guard.close(this.record);
    await this.#context.close().catch(() => {});
  }
}

export class LiveRunBrowser {
  // The whole Chromium, not Playwright's small headless one, because only that shows a PDF in a tab.
  // args is only for the tests of the start check below.
  static async launch(chromium, guard, { headless = true, args = NOWHERE } = {}) {
    const url = new URL(guard.baseUrl);
    // A certificate made on this machine is accepted for this machine only.
    const ignoreHTTPSErrors = url.protocol === "https:" && LOOPBACK.has(url.hostname);
    const browser = await chromium.launch({ channel: "chromium", headless, args });
    const run = new LiveRunBrowser(browser, guard, { ignoreHTTPSErrors });
    try {
      await run.#proveCutOff();
    } catch (error) {
      await browser.close().catch(() => {});
      throw error;
    }
    return run;
  }

  #browser;

  constructor(browser, guard, options) {
    this.#browser = browser;
    Object.assign(this, { guard, options });
  }

  // Before any sign-in: this very browser, with nothing in its way, must not reach the app.
  async #proveCutOff() {
    const context = await this.#browser.newContext({ ignoreHTTPSErrors: this.options.ignoreHTTPSErrors });
    try {
      const page = await context.newPage();
      const reached = await page.goto(this.guard.baseUrl + "/api/health", { timeout: 20000 }).then(() => true, (error) => !/ERR_PROXY_CONNECTION_FAILED/.test(error.message));
      if (reached) throw new CutOffError("the run's browser can reach the app without the guard, so nothing was started");
    } finally {
      await context.close();
    }
  }

  async open(seatName, options = {}) {
    const context = await this.#browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true, ...options, serviceWorkers: "block", ignoreHTTPSErrors: this.options.ignoreHTTPSErrors });
    const window = new GuardedWindow(this.guard, seatName, context);
    await window.prepare();
    return window;
  }

  async close() {
    await this.#browser.close().catch(() => {});
  }
}
