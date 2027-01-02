// Decides which writes a live feature run may send. One table (ROUTES) names every write the app's server has; a
// write leaves only if its row allows it in the run's present state, for an item this run made, under the sign-in
// that made it. Everything else is refused, and one refusal stops the run (clean-up still works).
// The guard decides; scripts/lib/live-run-browser.mjs carries, and is the only thing that can send.
import { saysDeleted } from "./live-run-answer.mjs";
import { SEAT_ROLES } from "./live-run-ok.mjs";

export const STATES = Object.freeze(["CLOSED", "RUN", "STOPPED", "CLEAN", "ENDED"]);
const READS = new Set(["GET", "HEAD"]);
const QUOTE_ID = /^quote-[A-Za-z0-9_-]{3,64}$/;
const PROFILE_EXPORT = "swooshz.quote-company-profile.v1";
const ITEM_ID = /^[A-Za-z0-9_-]{1,200}$/;

export class RefusedWrite extends Error {}

const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const sameText = (a, b) => typeof a === "string" && typeof b === "string" && a.trim() !== "" && a.trim().toLowerCase() === b.trim().toLowerCase();

const ANY = STATES.filter((state) => state !== "ENDED");
const RUN = ["RUN"];
const PASS = async () => ({});
// A row: the server's route (":id" is one item), the states it is allowed in, whether the sign-in must have been
// checked first, and its rule. A row with no rule is never allowed; its reason says why.
const row = (method, route, states, check, { signedIn = true } = {}) => ({ method, route, states, check, signedIn });
const never = (method, route, why) => ({ method, route, states: [], check: null, why });

export const ROUTES = Object.freeze([
  row("POST", "/login", ANY, (call) => call.signIn(), { signedIn: false }),
  row("POST", "/logout", STATES, (call) => call.signIn(), { signedIn: false }),
  row("POST", "/api/log", STATES, PASS, { signedIn: false }),
  row("POST", "/api/quote-sessions", RUN, (call) => call.saveQuote()),
  row("POST", "/api/quote-sessions/line-decisions", RUN, (call) => call.changeQuote()),
  row("POST", "/api/quote-sessions/pricing-selections", RUN, (call) => call.changeQuote()),
  row("POST", "/api/jobs", RUN, (call) => call.startJob()),
  row("POST", "/api/line-items/normalize", RUN, (call) => call.savesNothing()),
  row("POST", "/api/line-items/listed-item", RUN, (call) => call.savesNothing()),
  row("POST", "/api/pricing-reference/validate", RUN, (call) => call.savesNothing()),
  row("POST", "/api/settings/pricing-references/import-preview", RUN, (call) => call.readPriceFile()),
  row("POST", "/api/settings/pricing-references", RUN, (call) => call.savePriceList()),
  row("POST", "/api/settings/pricing-references/:id/quote-template", RUN, (call) => call.tagPriceList()),
  row("POST", "/api/settings/quote-templates", RUN, (call) => call.createTemplate()),
  row("POST", "/api/settings/quote-templates/preview", RUN, (call) => call.savesNothing()),
  never("POST", "/api/settings/quote-templates/default", "the workspace default belongs to everyone"),
  row("POST", "/api/settings/quote-templates/:id", RUN, (call) => call.updateTemplate()),
  row("POST", "/api/settings/profiles", RUN, (call) => call.saveProfile()),
  row("DELETE", "/api/quote-sessions/:id", ["RUN", "CLEAN"], (call) => call.remove("quote", /^$/)),
  row("DELETE", "/api/settings/pricing-references/:id", ["RUN", "CLEAN"], (call) => call.remove("price_list", /^\?source=company(&save_revision=[A-Za-z0-9%-]{1,120})?$/)),
  row("DELETE", "/api/settings/quote-templates/:id", ["RUN", "CLEAN"], (call) => call.remove("template", /^\?save_number=\d{1,9}$/)),
  row("DELETE", "/api/settings/profiles/:id", ["RUN", "CLEAN"], (call) => call.remove("profile", /^\?revision=\d{1,9}$/)),
  never("POST", "/api/feedback", "a report goes to support"),
  never("POST", "/api/support/feedback/:id/status", "reports are staff's"),
  never("POST", "/api/draft", "the app does not use it; a job does this"),
  never("POST", "/api/generate", "the app does not use it; a job does this"),
  never("POST", "/api/platform/launch", "platform sign-in is not part of a run"),
  never("POST", "/api/auth/platform/finalize", "platform sign-in is not part of a run"),
].map((entry) => Object.freeze({ ...entry, pattern: new RegExp(`^${entry.route.replace("/:id", "/([A-Za-z0-9_-]+)")}$`) })));

// A request as one row of the table sees it: the id in its path, its body, and the rule that row names.
class Call {
  constructor(guard, window, row, url, id, body) {
    Object.assign(this, { guard, window, seat: window.seat, items: guard.items, row, url, id, body });
  }

  refuse(why) { throw new RefusedWrite(why); }

  json() {
    if (this.url.search) this.refuse("a write with something after the ?");
    let body;
    try {
      body = JSON.parse(new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(this.body ?? new Uint8Array()));
    } catch {
      this.refuse("a body that cannot be read");
    }
    if (!isObject(body)) this.refuse("a body that is not a set of fields");
    return body;
  }

  // Any field, at any depth, that names a quote must name one of the run's own. This only ever refuses.
  // newToo is for the routes that save nothing: Duplicate Quote checks its rows under the copy's new id before it
  // saves the copy, so an id that no quote has, before the run or now, is let through there.
  async namesOnlyOwnQuotes(body, also = null, { newToo = false } = {}) {
    const ids = new Set();
    const look = (value) => {
      if (Array.isArray(value)) value.forEach(look);
      else if (isObject(value)) {
        for (const [key, part] of Object.entries(value)) {
          if (/(session|quote)id$/.test(key.toLowerCase().replace(/[_-]/g, "")) && part !== "" && part !== null && part !== also) ids.add(part);
          look(part);
        }
      }
    };
    look(body);
    for (const id of ids) {
      const isNew = newToo && typeof id === "string" && QUOTE_ID.test(id) && !this.items.existed("quote", id) && !this.items.find("quote", id);
      if (!isNew || (await this.window.reader.item("quote", id))) await this.own("quote", id);
    }
  }

  // The run's item as it stands once an answer still on its way has come back.
  async settled(kind, id) {
    const entry = this.items.find(kind, id);
    if (!entry) return null;
    await this.guard.answers.get(entry.n);
    if (entry.state === "planned" && this.guard.lost.has(entry.n)) {
      const found = await this.window.reader.item(kind, id);
      if (found && !found.viewOnly && (entry.name === null || found.name === entry.name)) this.items.made(entry);
    }
    return entry;
  }

  // An item the run made, under the sign-in that made it.
  async own(kind, id) {
    const entry = typeof id === "string" && ITEM_ID.test(id) ? await this.settled(kind, id) : null;
    if (entry?.state !== "made") this.refuse(`a ${kind.replace("_", " ")} that is not the run's`);
    if (entry.seat !== this.seat.name) this.refuse("an item another sign-in made");
    this.notInDoubt(entry);
    return entry;
  }

  // Once a 200 that is not the app's has answered an item's delete, only clean-up may still send one: its delete.
  notInDoubt(entry) {
    if (this.guard.inDoubt.has(entry.n) && this.guard.state !== "CLEAN") this.refuse("an item whose delete was answered by something other than the app");
  }

  ownName(name) {
    if (typeof name !== "string" || !name.startsWith(this.items.name)) this.refuse("a new item whose name does not say it is this run's test");
    return name;
  }

  sameName(entry, name) {
    if (name !== entry.name) this.refuse("a change of the name clean-up finds the item by");
  }

  async signIn() {
    if (this.url.search) this.refuse("a write with something after the ?");
    return { before: () => { this.window.open = false; } };
  }

  async savesNothing() {
    await this.namesOnlyOwnQuotes(this.json(), null, { newToo: true });
    return {};
  }

  // The quote a body is about, where the server reads it. Any other quote a body names is checked by namesOnlyOwnQuotes.
  quoteId(body) {
    const inner = isObject(body.quote_session) ? body.quote_session.session_id : body.session_id;
    if (typeof inner !== "string" || !QUOTE_ID.test(inner)) this.refuse("no quote named where the server reads it");
    return inner;
  }

  async saveQuote() {
    const body = this.json();
    const id = this.quoteId(body);
    await this.namesOnlyOwnQuotes(body, id);
    let entry = await this.settled("quote", id);
    if (entry?.state === "made") return this.own("quote", id).then(() => ({}));
    if (entry && (entry.state !== "planned" || entry.seat !== this.seat.name)) this.refuse("a quote that is no longer the run's");
    // The server takes an empty version as "create only": it refuses if the quote is already there.
    if (body.expected_draft_version !== "") this.refuse("a quote that is not the run's");
    if (this.items.existed("quote", id)) this.refuse("a quote that was there before the run");
    return {
      before: () => (entry = entry ? this.items.sentAgain(entry) : this.items.plan({ kind: "quote", seat: this.seat.name, id })),
      made: (status, answer) => (status === 200 && answer?.quote_session?.session_id === id ? id : null),
      alreadyThere: (status) => status === 409 || status === 403,
    };
  }

  async changeQuote() {
    const body = this.json();
    const id = this.quoteId(body);
    await this.namesOnlyOwnQuotes(body);
    await this.own("quote", id);
    return {};
  }

  async startJob() {
    const body = this.json();
    if (!isObject(body.payload) || body.job_type !== undefined) this.refuse("a job in a shape the app does not send");
    const { type, payload } = body;
    const paid = type === "draft" || type === "basis_chat";
    if (!paid && type !== "generate" && type !== "generate_pdf") this.refuse("a job of an unknown type");
    const id = this.quoteId(payload);
    await this.namesOnlyOwnQuotes(body);
    await this.own("quote", id);
    if (paid) {
      // Anything but the two spellings of the ordinary mode counts as High Quality.
      const highQuality = ![undefined, "", "standard"].includes(payload.analysis_mode);
      return { job: await this.guard.ai.job({ id: body.job_id, type, quote: id, highQuality, seat: this.seat.name, reader: this.window.reader }) };
    }
    return {};
  }

  async readPriceFile() {
    await this.namesOnlyOwnQuotes(this.json());
    await this.guard.ai.priceFileRead();
    return {};
  }

  async savePriceList() {
    const { id, source, label, update_existing: update, editing_reference_id: editing } = this.json();
    if (typeof id !== "string" || !ITEM_ID.test(id)) this.refuse("a price list with no plain id");
    if (![undefined, "", "company"].includes(source)) this.refuse("a price list that is not the workspace's own kind");
    let entry = null;
    if (update === true) {
      if (editing !== id) this.refuse("two price list ids that disagree");
      this.sameName(await this.own("price_list", id), label);
    } else {
      if (![undefined, false].includes(update) || ![undefined, ""].includes(editing)) this.refuse("a price list save that is neither new nor a change");
      this.ownName(label);
      if (this.items.existed("price_list", id)) this.refuse("a price list that was there before the run");
      entry = await this.settled("price_list", id);
      if (entry && (entry.state !== "planned" || entry.seat !== this.seat.name || entry.name !== label)) this.refuse("a price list that is already there");
    }
    await this.guard.ai.priceListSave();
    if (update === true) return {};
    return {
      before: () => (entry = entry ? this.items.sentAgain(entry) : this.items.plan({ kind: "price_list", seat: this.seat.name, id, name: label })),
      made: (status, answer) => (status === 200 && answer?.status === "saved" && answer.pricing_reference?.id === id ? id : null),
      alreadyThere: (status, answer) => answer?.status === "unchanged" || /already exists/.test(String(answer?.errors ?? "")),
    };
  }

  async tagPriceList() {
    const { source, quote_template_id: template } = this.json();
    if (source !== "company") this.refuse("a price list that is not the workspace's own kind");
    await this.own("price_list", this.id);
    if (!["default", "standard"].includes(template)) await this.own("template", template);
    return {};
  }

  async createTemplate() {
    const name = this.ownName(this.json().definition?.name);
    return {
      before: () => this.items.plan({ kind: "template", seat: this.seat.name, name }),
      made: (status, answer) => (status === 200 && answer?.status === "saved" ? answer.template?.id : null),
    };
  }

  async updateTemplate() {
    const name = this.json().definition?.name;
    this.sameName(await this.own("template", this.id), name);
    return {};
  }

  async saveProfile() {
    const body = this.json();
    // An exported profile carries its fields one level down, and the server reads them there.
    const inner = body.schema === PROFILE_EXPORT ? body.profile : body;
    if (!isObject(inner) || (inner === body && (body.schema !== undefined || body.profile !== undefined))) this.refuse("a profile in a shape the app does not send");
    if (body.operation === "update") {
      if (inner !== body && body.id !== undefined && body.id !== inner.id) this.refuse("two profile ids that disagree");
      this.sameName(await this.own("profile", inner.id), inner.label);
      return {};
    }
    if (body.operation !== "create") this.refuse("a profile's sharing, or an unknown change to one");
    const name = this.ownName(inner.label);
    return {
      before: () => this.items.plan({ kind: "profile", seat: this.seat.name, name }),
      made: (status, answer) => (status === 200 && answer?.status === "saved" ? answer.profile?.id : null),
    };
  }

  // Read again just before a delete leaves: the server must still say it is the item the run made.
  async remove(kind, search) {
    if (!search.test(this.url.search)) this.refuse("a delete in a shape the app does not send");
    if (this.body?.length) this.refuse("a delete with a body");
    const entry = await this.settled(kind, this.id);
    if (!entry || entry.saidNo || !["planned", "made"].includes(entry.state)) this.refuse(`a ${kind.replace("_", " ")} that is not the run's`);
    this.notInDoubt(entry);
    const forStaff = entry.seat !== this.seat.name;
    if (forStaff && !this.guard.mayCleanForStaff(entry, this.window)) this.refuse("an item another sign-in made");
    // A quote's cost can no longer be read once it is gone. One that cannot be read closes the ledger, not the delete.
    if (kind === "quote") await this.guard.ai.settle().catch(() => {});
    const now = await this.window.reader.item(kind, this.id);
    if (now && kind === "quote" && now.viewOnly && !forStaff) this.refuse("a quote the app says is someone else's");
    if (now && kind !== "quote" && now.name !== entry.name) this.refuse("an item whose name has changed since the run made it");
    return { before: () => this.items.deleteSent(entry), removes: entry };
  }
}

export class LiveRunGuard {
  #turn = Promise.resolve();
  #windows = [];

  // seats: { admin: { email }, staff: { email } } as configured; a seat left out is recorded as not available.
  // appHash is null only for clean-up after an earlier run, which must also work once live was rolled back; such a
  // guard can never start a run.
  constructor({ baseUrl, ok, items, ai, seats, appHash }) {
    if (new URL(baseUrl).origin !== baseUrl || new URL(baseUrl).host !== ok.host) throw new RefusedWrite("the address is not the host in the OK");
    Object.assign(this, { baseUrl, ok, items, ai, appHash });
    this.seats = Object.fromEntries(Object.entries(seats).map(([name, { email }]) => [name, { name, email, role: SEAT_ROLES[name] }]));
    this.state = "CLOSED";
    this.sealed = false;
    this.stopReason = null;
    this.refused = [];
    this.sent = {};
    // When each quote save left: the app lets one address make only so many in a minute.
    this.quoteSaves = [];
    this.answers = new Map();
    this.lost = new Set();
    // Items whose delete was answered 200, but not by the app: they stay on the list, for clean-up to look.
    this.inDoubt = new Set();
  }

  // One signed-in browser of one seat. It can write nothing until its sign-in has been checked.
  window(seatName, reader) {
    const seat = this.seats[seatName];
    if (!seat) throw new RefusedWrite(`the ${seatName} sign-in is not set up`);
    const window = { seat, reader, open: false };
    this.#windows.push(window);
    return window;
  }

  close(window) {
    window.open = false;
    this.#windows = this.#windows.filter((other) => other !== window);
  }

  #go(state, from) {
    if (this.sealed || !from.includes(this.state)) throw new RefusedWrite(`the run cannot go from ${this.state} to ${state}`);
    this.state = state;
  }

  // Right person, right role, right app version (the host is checked above), after every sign-in. One that is wrong
  // closes the run for good: nothing more is written, in any state, and clean-up needs a new start.
  async checkSignIn(window) {
    const { who, appHash } = await window.reader.signedIn();
    const wrong = !sameText(who?.email, window.seat.email) ? "another account than the one set up"
      : who.role !== window.seat.role ? "another role than the one in the OK"
        : this.appHash !== null && appHash !== this.appHash ? "another version of the app than the release" : "";
    if (wrong || this.sealed) {
      this.sealed = true;
      this.stop(`the ${window.seat.name} sign-in is ${wrong || "closed"}`);
      throw new RefusedWrite(this.stopReason);
    }
    window.open = true;
  }

  start() {
    const signedIn = (name) => this.#windows.some((window) => window.seat.name === name && window.open);
    if (this.appHash === null) throw new RefusedWrite("a clean-up cannot start a run");
    if (!this.items.before || !Object.keys(this.seats).every(signedIn)) throw new RefusedWrite("the run cannot start before every sign-in and the list of earlier items are checked");
    this.#go("RUN", ["CLOSED"]);
  }

  stop(reason) {
    this.stopReason ??= reason;
    if (["CLOSED", "RUN"].includes(this.state)) this.state = "STOPPED";
  }

  // Clean-up begins once every write that was let out has its answer, or has none coming.
  async startCleanUp() {
    if (["CLOSED", "RUN"].includes(this.state)) this.state = "STOPPED";
    await this.#turn;
    await Promise.all(this.answers.values());
    this.#go("CLEAN", ["STOPPED"]);
  }

  end() { this.state = "ENDED"; }

  // A staff quote is the admin sign-in's to delete only in clean-up, only if this run's own staff sign-in made it,
  // and only when that sign-in cannot: it is not signed in, or the server refused its delete.
  mayCleanForStaff(entry, window) {
    if (this.state !== "CLEAN" || window.seat.name !== "admin" || entry.seat !== "staff" || entry.kind !== "quote" || entry.state !== "made") return false;
    return entry.deleteRefused === true || !this.#windows.some((other) => other.seat.name === "staff" && other.open);
  }

  // Decides one request. Writes are decided one at a time, so two can never both pass on the same reading.
  // Returns a ticket; whoever sends the request tells it the answer, or that there was none.
  admit(window, { method, url, body = null }) {
    const target = new URL(url);
    if (target.origin === this.baseUrl && READS.has(method)) return Promise.resolve(new Ticket(this));
    const turn = this.#turn.then(() => this.#judge(window, method, target, body));
    this.#turn = turn.catch(() => {});
    return turn;
  }

  async #judge(window, method, url, body) {
    const here = url.origin === this.baseUrl;
    const row = here ? ROUTES.find((entry) => entry.method === method && entry.pattern.test(url.pathname)) : null;
    const route = row?.route ?? (here ? "unknown route" : "another site");
    const allowed = () => {
      if (!row) throw new RefusedWrite(here ? "no rule allows this route" : "another site");
      if (!row.check) throw new RefusedWrite(row.why);
      if (!row.states.includes(this.state) || (this.sealed && row.signedIn)) throw new RefusedWrite(`not allowed while the run is ${this.state}`);
      if (row.signedIn && !window.open) throw new RefusedWrite("the sign-in has not been checked");
      if (row.signedIn && this.state === "RUN" && Date.now() > this.ok.ends) throw new RefusedWrite("the OK has expired");
    };
    let plan;
    try {
      allowed();
      plan = await row.check(new Call(this, window, row, url, row.pattern.exec(url.pathname)[1], body));
      // The run may have stopped while that rule was waiting for an answer.
      allowed();
      const listed = plan.before?.();
      this.sent[`${method} ${route}`] = (this.sent[`${method} ${route}`] ?? 0) + 1;
      if (method === "POST" && route === "/api/quote-sessions") this.quoteSaves.push(Date.now());
      return new Ticket(this, { ...plan, entry: plan.made ? listed : null });
    } catch (error) {
      plan?.job?.(0);
      this.refused.push({ sign_in: window.seat.name, method, route, state: this.state, reason: error.message });
      // A read of another site is only kept from leaving. A refused write means the script is wrong.
      if (!READS.has(method)) this.stop(`refused ${method} ${route}: ${error.message}`);
      throw error instanceof RefusedWrite ? error : new RefusedWrite(error.message, { cause: error });
    }
  }
}

// Only these say for certain that the app did not do what it was asked. Any other answer may come from something in
// front of the app, after the app has done it: a 5xx, a 408, a redirect.
export const saidNo = (status) => status >= 400 && status < 500 && status !== 408;

// What becomes of one request the guard let through.
class Ticket {
  #done = () => {};

  // job: told the status of a paid job's answer, or null when none came.
  constructor(guard, { entry = null, made, alreadyThere = () => false, removes = null, job = null } = {}) {
    Object.assign(this, { guard, entry, made, alreadyThere, removes, job });
    this.wantsAnswer = Boolean(entry || removes || job);
    if (entry) guard.answers.set(entry.n, new Promise((resolve) => { this.#done = resolve; }));
  }

  answered(status, answer) {
    const { guard, entry, removes, job } = this;
    try {
      job?.(status);
      if (removes) {
        if (saysDeleted(status, answer)) guard.items.gone(removes);
        // No refusal either: that would let the admin sign-in delete a staff quote.
        else if (status === 200) guard.inDoubt.add(removes.n);
        else guard.items.deleteRefused(removes, status);
      }
      if (entry && entry.state === "planned") {
        const id = this.made(status, answer);
        const there = this.alreadyThere(status, answer);
        if (id) guard.items.made(entry, id);
        else if (!saidNo(status) && !(status === 200 && there)) guard.lost.add(entry.n);
        // A "no" after an answer that was lost says nothing about that first try: clean-up reads the app to find out.
        else if (!guard.lost.has(entry.n)) guard.items[there ? "notOurs" : "saidNo"](entry);
      }
    } catch (error) {
      if (entry?.state === "planned") guard.items.notOurs(entry);
      guard.stop(error.message);
    } finally {
      this.#done();
    }
  }

  // Sent, but no answer came back. The item stays on the list as planned, so clean-up looks for it.
  unanswered() {
    if (this.entry) this.guard.lost.add(this.entry.n);
    this.job?.(null);
    this.#done();
  }
}
