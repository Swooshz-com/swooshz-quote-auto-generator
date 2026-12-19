// Counts a live feature run's paid AI before each call is sent (scripts/lib/ai-budget.mjs holds the cap).
// A quote's analysis and chat are settled at the cost the app then reports for that quote. A price list save and a
// price file read are counted at a fixed amount, because the app does not report what they cost.
import { AI_DRAFT_RESERVE_USD, AI_PRICING_ENRICHMENT_USD, AiCapError, reportedUsd, saveBudget } from "./ai-budget.mjs";

const ENDED = new Set(["completed", "degraded", "needs_review", "blocked", "failed"]);
const JOB_WAIT_MS = 5 * 60 * 1000;

export class RunAi {
  #jobs = new Map();

  constructor({ ok, budget = null, file = null, wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms)) }) {
    this.ok = ok;
    this.budget = ok.paidAi ? budget : null;
    this.file = file;
    this.wait = wait;
  }

  get #mayPay() {
    if (!this.budget) throw new AiCapError("the OK allows no paid AI in this run");
    return this.budget;
  }

  // Whether a step's paid calls still fit, so it can be recorded as not run instead of stopping the run.
  fits(usd) {
    return Boolean(this.budget) && !this.budget.closed && this.budget.spentUsd + usd <= this.budget.capUsd;
  }

  async #flush() {
    if (this.file) await saveBudget(this.file, this.budget);
  }

  async priceListSave() { await this.#fixed("price list save", AI_PRICING_ENRICHMENT_USD); }
  async priceFileRead() { await this.#fixed("price file read", AI_DRAFT_RESERVE_USD); }

  async #fixed(label, usd) {
    const budget = this.#mayPay;
    await this.settle();
    budget.settle(budget.reserve(label, usd), usd, "fixed amount, the app does not report it");
    await this.#flush();
  }

  // One job id is counted once, however often the page sends it again.
  async job({ id, type, quote, highQuality, reader }) {
    const budget = this.#mayPay;
    if (highQuality && !this.ok.highQuality) throw new AiCapError("the OK does not allow High Quality");
    if (typeof id !== "string" || !/^job-[A-Za-z0-9_-]{8,80}$/.test(id)) throw new AiCapError("a paid job has no id to count it by");
    const known = this.#jobs.get(id);
    if (known) {
      if (known.type !== type || known.quote !== quote || known.highQuality !== highQuality) throw new AiCapError("one job id was used for two different jobs");
      return;
    }
    await this.settle();
    const before = reportedUsd((await reader.item("quote", quote))?.aiTotal);
    if (before === null) throw new AiCapError("the quote's AI cost so far is not reported");
    const job = { id, type, quote, highQuality, reader, before, entry: budget.reserve(type, AI_DRAFT_RESERVE_USD), settled: false };
    this.#jobs.set(id, job);
    await this.#flush();
  }

  // Waits for every job sent so far and puts its reported cost in place of its reserve. A cost that is not reported
  // closes the ledger: no more paid AI in this run.
  async settle() {
    for (const job of this.#jobs.values()) {
      if (job.settled) continue;
      job.settled = true;
      const ended = await this.#ended(job);
      const total = ended ? reportedUsd((await job.reader.item("quote", job.quote).catch(() => null))?.aiTotal) : null;
      try {
        this.budget.settle(job.entry, total === null ? null : Math.max(0, total - job.before), "reported by the app");
      } finally {
        await this.#flush();
      }
    }
  }

  async #ended({ id, reader }) {
    for (let waited = 0; waited <= JOB_WAIT_MS; waited += 2000) {
      const status = await reader.jobStatus(id).catch(() => "unreadable");
      // "missing": the server never took the job, so the quote's own total says what it cost (nothing).
      if (status === "missing" || ENDED.has(status)) return true;
      await this.wait(2000);
    }
    return false;
  }
}
