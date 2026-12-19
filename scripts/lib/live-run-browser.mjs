// The browser of a live feature run. It has no network of its own: every way out of it ends at a proxy address where
// nothing listens, so a request the guard never sees (a page can send one as it closes) goes nowhere. Each request
// that is seen is put to the guard, sent from here, and its answer handed to the page.
import { createHash } from "node:crypto";
import { RefusedWrite } from "./live-run-guard.mjs";

const NOWHERE = ["--proxy-server=http://127.0.0.1:9", "--proxy-bypass-list=<-loopback>"];
const LOOPBACK = new Set(["127.0.0.1", "localhost", "[::1]"]);
const ANSWER_MS = 5 * 60 * 1000;
const MAX_HOPS = 5;
const READS = new Set(["GET", "HEAD"]);

export class CutOffError extends Error {}

const jsonOf = async (response) => response.json().catch(() => null);

// Reads what the guard and clean-up need to know, as the person signed in to one browser.
export class SeatReader {
  constructor(baseUrl, get) {
    Object.assign(this, { baseUrl, get });
  }

  async #json(path, { missing = false } = {}) {
    const response = await this.get(this.baseUrl + path, { maxRedirects: 0, timeout: 60000 });
    if (missing && response.status() === 404) return null;
    const body = response.status() === 200 ? await jsonOf(response) : null;
    if (!body) throw new Error(`the app answered ${response.status()} to a read the run needs`);
    return body;
  }

  async signedIn() {
    const session = await this.#json("/api/session");
    const page = await this.get(this.baseUrl + "/static/app.js", { maxRedirects: 0, timeout: 60000 });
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
    if (kind !== "quote") return (await this.#all(kind)).find((item) => item.id === id) ?? null;
    const quote = (await this.#json(`/api/quote-sessions/${id}`, { missing: true }))?.quote_session;
    return quote ? { id, viewOnly: quote.view_only === true, aiTotal: quote.ai_spend?.total, remove: `/api/quote-sessions/${id}` } : null;
  }

  async named(kind, name) {
    return kind === "quote" ? [] : (await this.#all(kind)).filter((item) => item.name === name);
  }

  // Every item this sign-in can see, ids only. Settings need the admin sign-in.
  async list({ settings }) {
    const quote = (await this.#json("/api/quote-sessions")).quote_sessions.map((item) => item.session_id);
    if (!settings) return { ids: { quote, price_list: [], profile: [], template: [] }, defaultTemplate: null };
    const [lists, profiles, templates] = await Promise.all(["price_list", "profile", "template"].map((kind) => this.#all(kind)));
    const ids = (items) => items.map((item) => item.id);
    return { ids: { quote, price_list: ids(lists), profile: ids(profiles), template: ids(templates) }, defaultTemplate: templates.find((item) => item.isDefault).id };
  }
}

// One signed-in browser: a guarded context, its reader, and the guard's record of it.
class GuardedWindow {
  constructor(guard, seatName, context) {
    this.context = context;
    this.baseUrl = guard.baseUrl;
    this.guard = guard;
    const request = context.request;
    this.raw = Object.fromEntries(["get", "fetch"].map((name) => [name, request[name].bind(request)]));
    this.reader = new SeatReader(guard.baseUrl, this.raw.get);
    this.record = guard.window(seatName, this.reader);
  }

  async prepare() {
    const { context } = this;
    await context.route("**/*", (route) => this.#carry(route));
    await context.routeWebSocket(/.*/, (socket) => socket.close());
    this.#readOnly(context.request);
    // Steps get a page, and from a page its context. Neither offers another way out from here on.
    for (const name of ["route", "unroute", "unrouteAll", "routeFromHAR", "routeWebSocket", "newCDPSession", "browser", "setExtraHTTPHeaders"]) this.#shut(context, name);
    // Playwright tells of a new page, a pop-up too, before it hands it to anyone.
    context.on("page", (page) => { for (const name of ["route", "unroute", "unrouteAll", "routeFromHAR", "routeWebSocket"]) this.#shut(page, name); });
  }

  #shut(target, name) {
    Object.defineProperty(target, name, { value: () => { throw new RefusedWrite(`a step may not use ${name}`); }, configurable: false });
  }

  // Playwright's own request object sends from here, past the page's route, so steps may only read with it.
  #readOnly(request) {
    const read = async (url, options = {}) => {
      const method = String(options?.method ?? "GET").toUpperCase();
      if (typeof url !== "string" || new URL(url, this.baseUrl).origin !== this.baseUrl || !READS.has(method)) {
        this.guard.stop("a step used the request object to write");
        throw new RefusedWrite("the request object may only read this app");
      }
      return this.raw.fetch(new URL(url, this.baseUrl).href, { ...options, method, maxRedirects: 0 });
    };
    const write = (method) => async (url) => read(url, { method });
    const own = { fetch: read, get: read, head: (url, options) => read(url, { ...options, method: "HEAD" }), post: write("POST"), put: write("PUT"), patch: write("PATCH"), delete: write("DELETE") };
    for (const [name, value] of Object.entries(own)) Object.defineProperty(request, name, { value, configurable: false });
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
      ticket = await this.guard.admit(this.record, { method: request.method(), url: request.url(), body: request.postDataBuffer() });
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

  // A redirect is a new request: it is put to the guard again, is only ever a read, and stays on this site.
  async #follow(route, request, response, target) {
    const asRead = READS.has(request.method()) || [301, 302, 303].includes(response.status());
    if (target.origin !== this.baseUrl || !asRead) {
      await this.guard.admit(this.record, { method: asRead ? "GET" : request.method(), url: target.href }).catch(() => {});
      if (!asRead) this.guard.stop("the app redirected a write");
      throw new RefusedWrite("a redirect the run does not follow");
    }
    if (request.resourceType() === "document") {
      const address = JSON.stringify(target.href).replace(/</g, "\\u003c");
      return route.fulfill({ status: 200, contentType: "text/html; charset=utf-8", body: `<!doctype html><script>location.replace(${address})</script>` });
    }
    for (let hop = 1; hop <= MAX_HOPS; hop += 1) {
      await this.guard.admit(this.record, { method: "GET", url: target.href });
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
    const session = await jsonOf(await this.raw.get(this.baseUrl + "/api/session", { maxRedirects: 0 }));
    const ticket = await this.guard.admit(this.record, { method, url });
    try {
      const response = await this.raw.fetch(url, { method, maxRedirects: 0, maxRetries: 0, headers: { [session.csrf_header]: session.csrf_token, Origin: this.baseUrl } });
      ticket.answered(response.status(), await jsonOf(response));
      return response.status();
    } catch (error) {
      ticket.unanswered();
      throw error;
    }
  }

  async close() {
    this.guard.close(this.record);
    await this.context.close().catch(() => {});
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
