// What a step of a live feature run is handed in place of Playwright's own objects. Playwright's objects lead to each
// other, and some of them send from here, past the guard: the request object, a route, another browser context, and
// every inner part (a name that starts with "_"). So a step never holds one. It holds a stand-in that passes calls on,
// and everything that comes back, also what a listener is called with, is a stand-in again.
import { types } from "node:util";
import { RefusedWrite } from "./live-run-guard.mjs";

// Of the browser context, only these. What a later Playwright adds is refused until it is named here.
const CONTEXT = new Set(["addInitScript", "clearCookies", "clearPermissions", "clock", "close", "cookies", "exposeBinding", "exposeFunction", "grantPermissions", "isClosed",
  "newPage", "off", "on", "once", "pages", "request", "setDefaultNavigationTimeout", "setDefaultTimeout", "setGeolocation", "setOffline", "waitForEvent"]);
// Of anything else, everything but these: they hand out a sender, change what the guard carries, or lead to the rest.
const NEVER = new Set(["browser", "constructor", "emit", "listeners", "newCDPSession", "prependListener", "prependOnceListener", "rawListeners", "removeAllListeners",
  "route", "routeFromHAR", "routeWebSocket", "setExtraHTTPHeaders", "unroute", "unrouteAll"]);

const isPlain = (value) => [Object.prototype, null].includes(Object.getPrototypeOf(value));
const isData = (value) => ArrayBuffer.isView(value) || types.isAnyArrayBuffer(value) || types.isDate(value) || types.isRegExp(value) || types.isNativeError(value) || value instanceof URL;

export class StepView {
  #context;
  #request;
  #standIns = new WeakMap();
  #real = new WeakMap();
  #listeners = new WeakMap();

  // read(url, options): sends one read to the app, or refuses.
  constructor(context, read) {
    this.#context = context;
    const ask = (method) => async (url, options) => this.#show(await read(url, method ? { ...options, method } : options));
    this.#request = Object.freeze({ fetch: ask(), get: ask(), head: ask("HEAD"), post: ask("POST"), put: ask("PUT"), patch: ask("PATCH"), delete: ask("DELETE") });
  }

  get context() { return this.#show(this.#context); }

  // Something of Playwright's, on its way to a step.
  #show(value) {
    if (value === this.#context.request) return this.#request;
    if (typeof value === "function") return undefined;
    if (types.isPromise(value)) return value.then((result) => this.#show(result));
    if (value === null || typeof value !== "object" || isData(value)) return value;
    if (Array.isArray(value)) return value.map((item) => this.#show(item));
    if (isPlain(value)) return Object.fromEntries(Object.entries(value).map(([name, item]) => [name, this.#show(item)]));
    if (!this.#standIns.has(value)) {
      // The proxy's own target is empty, so nothing that looks past its handler finds the real object.
      const standIn = new Proxy(Object.freeze(Object.create(null)), { get: (_, name) => this.#read(value, name) });
      this.#standIns.set(value, standIn);
      this.#real.set(standIn, value);
    }
    return this.#standIns.get(value);
  }

  #read(target, name) {
    if (typeof name === "symbol") return undefined;
    // Not there on either kind of object, and asked for by every "await".
    if (name === "then") return undefined;
    if (name.startsWith("_") || NEVER.has(name) || (target === this.#context && !CONTEXT.has(name))) throw new RefusedWrite(`a step may not use ${name}`);
    const value = target[name];
    return typeof value === "function" ? (...args) => this.#show(Reflect.apply(value, target, args.map((item) => this.#take(item)))) : this.#show(value);
  }

  // Something of a step's, on its way to Playwright.
  #take(value) {
    if (typeof value === "function") return this.#listener(value);
    if (value === null || typeof value !== "object") return value;
    if (this.#real.has(value)) return this.#real.get(value);
    if (Array.isArray(value)) return Array.from(value, (item) => this.#take(item));
    return !isData(value) && isPlain(value) ? Object.fromEntries(Object.entries(value).map(([name, item]) => [name, this.#take(item)])) : value;
  }

  // The same one each time, so a listener can be taken off again. A function meant for the page is sent as its text.
  #listener(own) {
    if (!this.#listeners.has(own)) {
      const view = this;
      const listener = function listener(...args) { return Reflect.apply(own, view.#show(this), args.map((item) => view.#show(item))); };
      listener.toString = () => Function.prototype.toString.call(own);
      this.#listeners.set(own, listener);
    }
    return this.#listeners.get(own);
  }
}
