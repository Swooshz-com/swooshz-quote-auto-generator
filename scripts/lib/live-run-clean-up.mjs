// Takes away what a live feature run made, and nothing else: it goes through the run's own list file, through the same
// guard. It can be run as often as needed; an item that is already gone counts as done.
const RATE_LIMIT_MS = 61000;
// A save whose answer was lost can still reach the database after clean-up first looked for it.
const LATE_SAVE_MS = 15000;
const NOT_THE_APPS = "a 200 that is not the app's answered the delete, and it is still there";

export class CleanUp {
  // windows: { admin, staff }, the signed-in ones only.
  constructor({ guard, items, windows, wait }) {
    Object.assign(this, { guard, items, windows, wait });
    this.removed = [];
    this.left = [];
    this.notSeen = [];
  }

  async run() {
    for (const entry of this.items.left()) await this.#settle(entry);
    if (!this.notSeen.length) return;
    await this.wait(LATE_SAVE_MS);
    for (const entry of this.notSeen.splice(0)) await this.#settle(entry);
  }

  async #settle(entry) {
    const reason = await this.#remove(entry).catch((error) => error.message);
    if (reason) {
      this.items.kept(entry, reason);
      this.left.push({ ...CleanUp.#named(entry), reason });
    } else if (entry.state === "planned") this.notSeen.push(entry);
    else if (!entry.saidNo) this.removed.push({ kind: entry.kind, id: entry.id });
  }

  static #named({ kind, id, name, seat }) { return { kind, id, name, sign_in: seat }; }

  // Returns why the item is still there, or nothing once it is gone, or when it was not found and never seen made.
  async #remove(entry) {
    const own = this.windows[entry.seat];
    // Only an admin can see a staff quote, and only a quote: a staff profile is seen by its maker alone.
    const first = own ?? (entry.kind === "quote" ? this.windows.admin : null);
    if (!first) return `only the ${entry.seat} sign-in can delete it`;
    if (entry.state === "planned") {
      if (entry.saidNo) return this.items.gone(entry);
      const unsure = await this.#confirm(entry, first);
      if (unsure || entry.state !== "made") return unsure;
    }
    const reason = await this.#delete(entry, first);
    return reason && reason !== NOT_THE_APPS && own && entry.deleteRefused && entry.kind === "quote" && entry.seat === "staff" ? this.#delete(entry, this.windows.admin) : reason;
  }

  // Planned: the run stopped, or lost the answer, between listing the item and hearing that it was made. One that is not
  // there stays planned, so every later clean-up looks for it again.
  async #confirm(entry, window) {
    const found = (entry.id ? [await window.reader.item(entry.kind, entry.id)] : await window.reader.named(entry.kind, entry.name)).filter(Boolean);
    if (!found.length) return null;
    if (found.length > 1) return `${found.length} items have its name, so a person must look`;
    if (entry.kind !== "quote" && found[0].name !== entry.name) return "it has another name than the run gave it";
    if (this.items.existed(entry.kind, found[0].id)) return "an item with its name was there before the run";
    return this.items.made(entry, found[0].id);
  }

  async #delete(entry, window) {
    for (let attempt = 1; ; attempt += 1) {
      const now = await window.reader.item(entry.kind, entry.id);
      if (!now) return this.items.gone(entry);
      if (entry.kind !== "quote" && now.name !== entry.name) return "someone gave it another name since";
      const status = await window.send("DELETE", now.remove);
      if (entry.state === "gone") return null;
      // Not the app's own answer: a read says what became of the item. Only the next clean-up sends another delete.
      if (status === 200) return (await window.reader.item(entry.kind, entry.id)) ? NOT_THE_APPS : this.items.gone(entry);
      if (attempt === 2) return `the app answered ${status} to the delete`;
      if (status === 429) await this.wait(RATE_LIMIT_MS);
    }
  }

  // Whether everything of the run's is gone, as far as the app can say. found: what check() found.
  isDone(found) {
    return !this.left.length && !found.not_checked && found.default_template_same && !found.missing_by_this_run.length && !found.still_there.length && !found.not_proved_ours.length;
  }

  // After clean-up: everything that was there before is still there, and nothing of the run's is. An item the app said was
  // already there when the run asked for it is not the run's to delete. If it is new since the run began, it is named.
  async check() {
    const now = await listAll(this.windows);
    const deletes = new Set(this.items.entries.filter((entry) => entry.deleteSent).map((entry) => `${entry.kind} ${entry.id}`));
    const missing = Object.entries(this.items.before?.ids ?? {}).flatMap(([kind, ids]) => [...ids].filter((id) => !now.ids[kind].includes(id)).map((id) => ({ kind, id })));
    const byRun = missing.filter(({ kind, id }) => deletes.has(`${kind} ${id}`));
    const kept = new Set(this.left.map(({ kind, id }) => `${kind} ${id}`));
    const there = (wanted) => this.items.entries.filter((entry) => wanted(entry) && now.ids[entry.kind].includes(entry.id) && !this.items.existed(entry.kind, entry.id));
    return {
      missing_by_this_run: byRun,
      // This run sent no delete for these: a person took them away meanwhile, or only the other sign-in can see them.
      not_seen_any_more: missing.filter((item) => !byRun.includes(item)),
      still_there: there((entry) => entry.state !== "not_ours" && !kept.has(`${entry.kind} ${entry.id}`)).map(CleanUp.#named),
      not_proved_ours: there((entry) => entry.state === "not_ours").map(({ kind, id }) => ({ kind, id })),
      not_seen: this.notSeen.map(CleanUp.#named),
      default_template_same: !this.items.before || now.defaultTemplate === this.items.before.defaultTemplate,
    };
  }
}

// Every item either sign-in can see, ids only.
export async function listAll(windows) {
  const seen = await Promise.all(Object.entries(windows).map(([seat, window]) => window.reader.list({ settings: seat === "admin" })));
  const ids = Object.fromEntries(["price_list", "profile", "template", "quote"].map((kind) => [kind, [...new Set(seen.flatMap((list) => list.ids[kind]))]]));
  return { ids, defaultTemplate: seen.find((list) => list.defaultTemplate)?.defaultTemplate };
}
