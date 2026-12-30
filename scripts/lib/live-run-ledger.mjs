// The paid AI of one recorded OK: one file for every run and clean-up that uses that OK, so its cap holds for all of
// them together. Each call is booked at its expected worst case before it is sent; the cost the app reports takes that
// amount's place. The file is only ever added to, and read again after each booking, so two runs at once cannot both
// take the last of the cap. It holds labels, ids of the run's own jobs and quotes, US$ amounts and times.
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { AI_CAP_MAX_USD, AiCapError } from "./ai-budget.mjs";

export const LEDGER_SCHEMA = "sqag-live-run-ledger/v1";
const CUT_LINE = '{"event":"cut_line"}';
const round = (value) => Math.round(value * 10000) / 10000;
const isUsd = (value) => Number.isFinite(value) && value >= 0;

export class OkLedger {
  static file(folder, record) { return path.join(folder, `ok-${record}.jsonl`); }

  // For a run: the OK's own file, made by the first run that uses it.
  static open(file, { record, capUsd, tag }) {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    const ledger = new OkLedger(file, tag);
    ledger.#add({ event: "run", schema: LEDGER_SCHEMA, record, cap_usd: capUsd, tag });
    ledger.#read();
    return ledger;
  }

  // For a clean-up, which books nothing: the file as it is.
  static find(file, { tag }) {
    const ledger = new OkLedger(file, tag);
    ledger.#read();
    return ledger;
  }

  #file;

  constructor(file, tag) {
    this.#file = file;
    this.tag = tag;
  }

  #add(event) {
    try {
      const handle = fs.openSync(this.#file, "a+");
      try {
        // A last line with no line end was cut when a run was stopped while writing it: what it booked was never sent.
        const { size } = fs.fstatSync(handle);
        const last = Buffer.alloc(1);
        const cut = size > 0 && fs.readSync(handle, last, 0, 1, size - 1) === 1 && last.toString() !== "\n";
        fs.writeSync(handle, `${cut ? `\n${CUT_LINE}\n` : ""}${JSON.stringify({ ...event, at: new Date().toISOString() })}\n`);
        fs.fsyncSync(handle);
      } finally {
        fs.closeSync(handle);
      }
    } catch {
      throw new AiCapError("the AI ledger of this OK cannot be written");
    }
  }

  // Everything booked under the OK so far, by any run. A file that cannot be understood allows no paid AI.
  #read() {
    const bookings = new Map();
    let ok = null;
    const apply = (row) => {
      if (row.event === "cut_line") return;
      if (row.event === "run") {
        if (row.schema !== LEDGER_SCHEMA || !isUsd(row.cap_usd) || row.cap_usd <= 0 || row.cap_usd > AI_CAP_MAX_USD) throw new Error("run");
        ok ??= row;
        if (row.record !== ok.record || row.cap_usd !== ok.cap_usd) throw new AiCapError("the OK had another AI cap in an earlier run; a new OK is needed");
      } else if (row.event === "booked") {
        if (!ok || bookings.has(row.n) || !isUsd(row.usd)) throw new Error("booked");
        bookings.set(row.n, { ...row, source: "reserved", open: true, reported: true });
      } else {
        const booking = bookings.get(row.n);
        if (!booking) throw new Error("no booking");
        if (row.event === "not_sent") bookings.delete(row.n);
        else if (row.event === "settled" && (row.usd === null || isUsd(row.usd))) {
          // Not reported: it stays counted at what was booked.
          if (booking.open) Object.assign(booking, { usd: row.usd ?? booking.usd, source: row.source, open: false, reported: row.usd !== null });
        } else throw new Error("event");
      }
    };
    try {
      const lines = fs.readFileSync(this.#file, "utf8").split("\n");
      lines.pop();
      lines.forEach((line, at) => { if (lines[at + 1] !== CUT_LINE) apply(JSON.parse(line)); });
      if (!ok) throw new Error("empty");
    } catch (error) {
      throw error instanceof AiCapError ? error : new AiCapError("the AI ledger of this OK cannot be read");
    }
    const entries = [...bookings.values()];
    return { capUsd: ok.cap_usd, entries, spentUsd: round(entries.reduce((total, entry) => total + entry.usd, 0)), closed: entries.some((entry) => !entry.reported) };
  }

  get spentUsd() { return this.#read().spentUsd; }
  get capUsd() { return this.#read().capUsd; }
  get closed() { return this.#read().closed; }

  // Why a call of this size may not be made now, or nothing.
  refusal(usd) {
    const now = this.#read();
    if (now.closed) return "an earlier AI cost under this OK was not reported, so no more paid AI runs";
    return round(now.spentUsd + usd) > now.capUsd ? `US$${now.spentUsd} of this OK's US$${now.capUsd} is used, and US$${usd} more would pass it` : "";
  }

  // Books a call before it is sent, or throws. details: the job, its quote, that quote's cost so far and its sign-in.
  book(label, usd, details = {}) {
    const why = this.refusal(usd);
    if (why) throw new AiCapError(`${label}: ${why}`);
    const n = randomBytes(8).toString("hex");
    this.#add({ event: "booked", n, tag: this.tag, label, usd: round(usd), ...details });
    const now = this.#read();
    if (!now.closed && now.spentUsd <= now.capUsd) return n;
    this.#add({ event: "not_sent", n });
    throw new AiCapError(`${label}: another run booked under this OK at the same moment`);
  }

  // usd null: the app did not report it. That closes the ledger for every run of this OK.
  settle(n, usd, source) {
    this.#add({ event: "settled", n, usd: usd === null ? null : round(usd), source });
    const now = this.#read();
    if (usd === null) throw new AiCapError("the app did not report an AI cost, so nothing can prove that more would stay under the cap");
    if (now.spentUsd > now.capUsd) throw new AiCapError(`AI spend US$${now.spentUsd} is over the US$${now.capUsd} cap`);
  }

  // What this run, or the run being cleaned up after, booked and never settled.
  get open() { return this.#read().entries.filter((entry) => entry.open && entry.tag === this.tag); }

  summary() {
    const now = this.#read();
    const mine = now.entries.filter((entry) => entry.tag === this.tag);
    return { cap_usd: now.capUsd, spent_usd: now.spentUsd, this_run_usd: round(mine.reduce((total, entry) => total + entry.usd, 0)), within_cap: !now.closed && now.spentUsd <= now.capUsd,
      entries: now.entries.map(({ tag, label, usd, source, reported }) => ({ run: tag, label, usd, source, ...(reported ? {} : { reported }) })) };
  }
}
