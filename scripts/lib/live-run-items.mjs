// What one live feature run made, and what was there before it. Every entry is added to a list file and flushed
// before the request it describes leaves, so a run that stops half way can still be cleaned up from the file.
// The file is only ever added to. It holds ids, the run's own made-up names, counts and times; never a name,
// email or any text of an item that was there before.
import fs from "node:fs";
import path from "node:path";

export const LIST_SCHEMA = "sqag-live-run-items/v1";
export const KINDS = Object.freeze(["price_list", "profile", "template", "quote"]);
const SEATS = new Set(["admin", "staff"]);
const CUT_LINE = '{"event":"cut_line"}';
const TAG = /^\d{8}-[0-9a-f]{8}$/;

export class ItemsError extends Error {}

export const runName = (tag) => `TEST - live check ${tag}`;

const must = (ok, message) => { if (!ok) throw new ItemsError(message); };
const isId = (id) => typeof id === "string" && /^[A-Za-z0-9_-]{1,200}$/.test(id);

export class RunItems {
  // A run starts only with a new file: the same one twice is refused ("wx").
  // okRecord and aiCapUsd: which OK it runs under, so that a clean-up finds that OK's AI ledger.
  static create(file, { tag, host, release, okRecord, aiCapUsd }) {
    must(TAG.test(tag), "the run's tag is not a date and 8 hex digits");
    fs.mkdirSync(path.dirname(file), { recursive: true });
    let handle;
    try {
      handle = fs.openSync(file, "wx");
    } catch (error) {
      throw new ItemsError(error?.code === "EEXIST" ? "this run file already exists: a run never resumes, so start a new one or use clean" : "the run file cannot be made");
    }
    const items = new RunItems(handle);
    items.#add({ event: "run", schema: LIST_SCHEMA, tag, host, release, ok_record: okRecord, ai_cap_usd: aiCapUsd });
    return items;
  }

  // Reads an earlier run's file back, to clean up after it.
  static open(file) {
    let text;
    let handle;
    try {
      text = fs.readFileSync(file, "utf8");
      handle = fs.openSync(file, "a");
    } catch {
      throw new ItemsError("the run file cannot be read");
    }
    const items = new RunItems(handle);
    try {
      const lines = text.split("\n");
      // The last line has no line end only when the run stopped while writing it: its request never left. It is
      // marked with the line after it, so later reads skip it too. Any other line that cannot be read is a damaged file.
      const cut = lines.pop();
      lines.forEach((line, at) => { if (lines[at + 1] !== CUT_LINE) items.#apply(JSON.parse(line)); });
      if (cut) fs.writeSync(handle, `\n${CUT_LINE}\n`);
      must(items.header, "it does not say which run it is");
    } catch (error) {
      items.close();
      throw new ItemsError(`the run file is damaged: ${error instanceof ItemsError ? error.message : "a line cannot be read"}`);
    }
    return items;
  }

  #handle;
  #entries = new Map();

  constructor(handle) {
    this.#handle = handle;
    this.header = null;
    this.before = null;
  }

  close() {
    if (this.#handle !== null) fs.closeSync(this.#handle);
    this.#handle = null;
  }

  get tag() { return this.header.tag; }
  get name() { return runName(this.header.tag); }
  get entries() { return [...this.#entries.values()]; }

  // Added and flushed to disk before this returns.
  #add(event) {
    const row = { ...event, at: new Date().toISOString() };
    this.#apply(row);
    fs.writeSync(this.#handle, JSON.stringify(row) + "\n");
    fs.fsyncSync(this.#handle);
  }

  #apply(row) {
    if (row.event === "cut_line") return;
    if (row.event === "run") {
      must(!this.header && row.schema === LIST_SCHEMA && TAG.test(row.tag) && typeof row.host === "string" && /^[0-9a-f]{40}$/.test(row.release)
        && /^[1-9]\d{0,19}$/.test(row.ok_record) && Number.isFinite(row.ai_cap_usd), "its first line is not a run");
      this.header = { tag: row.tag, host: row.host, release: row.release, okRecord: row.ok_record, aiCapUsd: row.ai_cap_usd };
      return;
    }
    must(this.header, "it does not start with the run");
    if (row.event === "before") {
      must(!this.before && KINDS.every((kind) => Array.isArray(row.ids?.[kind]) && row.ids[kind].every(isId)) && typeof row.default_template === "string", "its list of earlier items is wrong");
      this.before = { ids: Object.fromEntries(KINDS.map((kind) => [kind, new Set(row.ids[kind])])), defaultTemplate: row.default_template };
      return;
    }
    if (row.event === "planned") {
      must(this.before && !this.#entries.has(row.n) && KINDS.includes(row.kind) && SEATS.has(row.seat) && (row.id === null || isId(row.id)), "a planned item is wrong");
      this.#entries.set(row.n, { n: row.n, kind: row.kind, seat: row.seat, id: row.id, name: row.name ?? null, state: "planned", saidNo: false, deleteSent: false });
      return;
    }
    const entry = this.#entries.get(row.n);
    must(entry, "a line is about an item that is not on the list");
    if (row.event === "made") {
      must(isId(row.id) && (entry.id === null || entry.id === row.id), "a made item changed its id");
      Object.assign(entry, { id: row.id, state: "made" });
    } else if (row.event === "not_ours") entry.state = "not_ours";
    else if (row.event === "said_no") entry.saidNo = true;
    else if (row.event === "sent_again") entry.saidNo = false;
    else if (row.event === "delete_sent") entry.deleteSent = true;
    else if (row.event === "delete_refused") entry.deleteRefused = true;
    else if (row.event === "gone") entry.state = "gone";
    else if (row.event === "kept") entry.kept = row.reason;
    else must(false, "a line has an unknown event");
  }

  saveBefore(ids, defaultTemplate) {
    this.#add({ event: "before", ids: Object.fromEntries(KINDS.map((kind) => [kind, [...ids[kind]]])), counts: Object.fromEntries(KINDS.map((kind) => [kind, ids[kind].size ?? ids[kind].length])), default_template: defaultTemplate });
  }

  existed(kind, id) {
    return this.before === null || this.before.ids[kind].has(id);
  }

  // id is null for an item the server names (profile, template); its name is then how clean-up can find it.
  plan({ kind, seat, id = null, name = null }) {
    must(id === null || !this.existed(kind, id), "an item that was there before the run cannot be listed as the run's");
    const n = this.#entries.size + 1;
    this.#add({ event: "planned", n, kind, seat, id, name });
    return this.#entries.get(n);
  }

  made(entry, id = entry.id) {
    must(!this.existed(entry.kind, id), "the server answered with an item that was there before the run");
    this.#add({ event: "made", n: entry.n, id });
  }

  // The app answered that it did not make it, so there is nothing to look for, unless it is sent again.
  saidNo(entry) { this.#add({ event: "said_no", n: entry.n }); }

  sentAgain(entry) {
    if (entry.saidNo) this.#add({ event: "sent_again", n: entry.n });
    return entry;
  }

  notOurs(entry) { this.#add({ event: "not_ours", n: entry.n }); }
  deleteSent(entry) { this.#add({ event: "delete_sent", n: entry.n }); }
  deleteRefused(entry, status) { this.#add({ event: "delete_refused", n: entry.n, status }); }
  gone(entry) { this.#add({ event: "gone", n: entry.n }); }
  kept(entry, reason) { this.#add({ event: "kept", n: entry.n, reason }); }

  // The run's own entry for an item, whatever became of it. Nothing that was there before is ever found here.
  find(kind, id) {
    if (!isId(id) || this.existed(kind, id)) return null;
    return this.entries.filter((entry) => entry.kind === kind && entry.id === id).at(-1) ?? null;
  }

  // Everything clean-up still has to settle, the price list first because staff can pick it.
  left() {
    return this.entries.filter((entry) => ["planned", "made"].includes(entry.state)).sort((a, b) => KINDS.indexOf(a.kind) - KINDS.indexOf(b.kind));
  }
}
