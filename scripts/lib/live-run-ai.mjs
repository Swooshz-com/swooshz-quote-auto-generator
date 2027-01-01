// Counts a live feature run's paid AI before each call is sent, in the one ledger of its OK (scripts/lib/live-run-ledger.mjs).
// A quote's analysis and chat are settled at the cost the app then reports for that quote. A price list save and a
// price file read are counted at a fixed amount, because the app does not report what they cost.
import { AI_DRAFT_RESERVE_USD, AI_PRICING_ENRICHMENT_USD, AiCapError, reportedUsd } from "./ai-budget.mjs";
import { saidNo } from "./live-run-guard.mjs";

const ENDED = new Set(["completed", "degraded", "needs_review", "blocked", "failed"]);
const JOB_WAIT_MS = 5 * 60 * 1000;

export class RunAi {
  #jobs = new Map();

  // ledger: null when the OK has no paid AI. A clean-up has the ledger but may book nothing; readerOf(seat) is how it
  // reads what the run before it sent. readingMs(): how much longer a job may take because of the run's 3D file.
  constructor({ ok, ledger = null, readerOf = () => null, readingMs = () => 0, wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms)) }) {
    Object.assign(this, { ok, ledger, readerOf, readingMs, wait });
  }

  get #mayPay() {
    if (!this.ok.paidAi || !this.ledger) throw new AiCapError("the OK allows no paid AI in this run");
    return this.ledger;
  }

  // Why a step's paid calls may not be made now, or nothing, so it can be recorded as not run instead of stopping the run.
  async refusal(usd) {
    if (!this.ok.paidAi || !this.ledger) return "the OK allows no paid AI";
    await this.settle().catch(() => {});
    return this.ledger.refusal(usd);
  }

  // What the OK's ledger holds now. One that can no longer be read is told as that, and never holds up a clean-up.
  summary() {
    if (!this.ledger) return { cap_usd: 0, spent_usd: 0 };
    try {
      return this.ledger.summary();
    } catch (error) {
      return { within_cap: false, not_read: error.message };
    }
  }

  async priceListSave() { await this.#fixed("price list save", AI_PRICING_ENRICHMENT_USD); }
  async priceFileRead() { await this.#fixed("price file read", AI_DRAFT_RESERVE_USD); }

  async #fixed(label, usd) {
    const ledger = this.#mayPay;
    await this.settle();
    ledger.settle(ledger.book(label, usd), usd, "fixed amount, the app does not report it");
  }

  // One job id is counted once, however often the page sends it again before it is settled. Returns what to tell what
  // became of the request: the status of its answer, null when none came, or 0 when it never left.
  async job({ id, type, quote, highQuality, seat, reader }) {
    const ledger = this.#mayPay;
    if (highQuality && !this.ok.highQuality) throw new AiCapError("the OK does not allow High Quality");
    if (typeof id !== "string" || !/^job-[A-Za-z0-9_-]{8,80}$/.test(id)) throw new AiCapError("a paid job has no id to count it by");
    const known = this.#jobs.get(id);
    if (known && (known.type !== type || known.quote !== quote || known.highQuality !== highQuality)) throw new AiCapError("one job id was used for two different jobs");
    if (known) return this.#sent(known);
    await this.settle();
    const before = reportedUsd((await reader.item("quote", quote))?.aiTotal);
    if (before === null) throw new AiCapError("the quote's AI cost so far is not reported");
    ledger.book(type, AI_DRAFT_RESERVE_USD, { job: id, quote, before_usd: before, seat });
    const job = { type, quote, highQuality, reader, answers: [], taken: false };
    this.#jobs.set(id, job);
    return this.#sent(job);
  }

  #sent(job) {
    let done;
    job.answers.push(new Promise((resolve) => { done = resolve; }));
    return (status) => {
      if (status !== 0 && (status === null || !saidNo(status))) job.taken = true;
      done();
    };
  }

  // Waits for every job sent so far and puts its reported cost in place of what was booked. A cost that is not reported
  // closes the ledger: no more paid AI under this OK. A job sent again after this is booked again.
  async settle() {
    let failed = null;
    for (const booking of this.ledger?.open ?? []) {
      const job = this.#jobs.get(booking.job) ?? { answers: [], taken: true, reader: this.readerOf(booking.seat) };
      await Promise.all(job.answers);
      const [usd, source] = job.taken ? [await this.#cost(booking, job.reader), "reported by the app"] : [0, "the app refused it"];
      this.#jobs.delete(booking.job);
      try {
        this.ledger.settle(booking.n, usd, source);
      } catch (error) {
        failed ??= error;
      }
    }
    if (failed) throw failed;
  }

  // What a job the app took has cost, or null when the app cannot say.
  async #cost({ job, quote, before_usd: before }, reader) {
    for (let waited = 0; reader && waited <= JOB_WAIT_MS + this.readingMs(); waited += 2000) {
      const status = await reader.jobStatus(job).catch(() => "unreadable");
      // It took the job and no longer knows it (a restart): what the quote says now may leave that job out.
      if (status === "missing") return null;
      if (ENDED.has(status)) {
        const total = reportedUsd((await reader.item("quote", quote).catch(() => null))?.aiTotal);
        return total === null ? null : Math.max(0, total - before);
      }
      await this.wait(2000);
    }
    return null;
  }
}
