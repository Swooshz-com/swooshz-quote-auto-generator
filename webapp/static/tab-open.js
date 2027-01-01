// Shows this browser's other tabs that this one is open (#209). Each page holds a lock of the browser named for its tab, so a
// tab too busy to answer, or asleep, still counts as open, and one that closed or crashed does not. It is a file of its own, the
// first a page loads: a refresh lets go of the lock until the new page asks for it, and app.js can take seconds to arrive. The
// sign-in page loads it too, as a tab waits there with its quote.
class OpenTabLock {
  // The names app.js keeps the tab's id and "last seen" mark under (TAB_ID_SESSION_KEY, TAB_SEEN_STORAGE_KEY).
  static ID_KEY = "swooshz_tab_id_v1";
  static SEEN_KEY = "swooshz_tab_seen_v1";

  constructor(windowRef = window) {
    this.window = windowRef;
    this.tabId = "";
    this.letGo = () => {};
    const leaving = () => this.markSeen();
    windowRef.addEventListener("pagehide", leaving);
    // After app.js's own listener once that is there: what the browser stopped with the page would else fail between the two,
    // before the app knows that the page is going, and an unfinished Confirm or copy would not go on after a refresh.
    windowRef.document.addEventListener("DOMContentLoaded", () => {
      windowRef.removeEventListener("pagehide", leaving);
      windowRef.addEventListener("pagehide", leaving);
    });
    try {
      const id = windowRef.sessionStorage.getItem(OpenTabLock.ID_KEY);
      if (id) this.hold(id);
    } catch { /* Without sessionStorage each page load is a new tab. */ }
  }

  static nameOf(tabId) {
    return `swooshz_tab_open_v1:${tabId}`;
  }

  // This page is that tab from now on, and no longer the one it was: a duplicated tab starts with the id of its source.
  hold(tabId) {
    if (tabId === this.tabId) return;
    this.letGo();
    this.tabId = tabId;
    this.isMine = false;
    const stop = new AbortController();
    const untilLetGo = new Promise((resolve) => { stop.signal.addEventListener("abort", resolve); });
    this.letGo = () => stop.abort();
    try {
      this.window.navigator.locks.request(OpenTabLock.nameOf(tabId), { signal: stop.signal }, () => {
        if (this.tabId === tabId) this.isMine = true;
        return untilLetGo;
      }).catch(() => {});
    } catch { /* A browser without locks: isHeld then says that it cannot tell. */ }
  }

  // Whether this page is a copy of that tab, made by the browser's Duplicate: another page holds the lock that this one still
  // waits for. The page that holds it is no copy, also while its copy waits.
  async isElsewhere(tabId) {
    try {
      const { held, pending } = await this.window.navigator.locks.query();
      const isOfTab = ({ name }) => name === OpenTabLock.nameOf(tabId);
      return tabId === this.tabId && !this.isMine && held.some(isOfTab) && pending.some(isOfTab);
    } catch {
      return false;
    }
  }

  // Whether a page holds that tab's lock or waits for it; null when this browser cannot tell.
  async isHeld(tabId) {
    try {
      const { held, pending } = await this.window.navigator.locks.query();
      return [...held, ...pending].some(({ name }) => name === OpenTabLock.nameOf(tabId));
    } catch {
      return null;
    }
  }

  // Holds a closed tab's lock for this page. Gives the function that lets go of it, or null when another page has it and still
  // does after waitMs.
  claim(tabId, waitMs = 0) {
    const options = waitMs ? { signal: AbortSignal.timeout(waitMs) } : { ifAvailable: true };
    return new Promise((resolve) => {
      this.window.navigator.locks.request(OpenTabLock.nameOf(tabId), options, (lock) => {
        if (lock) return new Promise((letGo) => { resolve(letGo); });
        resolve(null);
        return undefined;
      }).catch(() => resolve(null));
    });
  }

  // The tab was open until now. Signing out removes the mark with the tab's records, and it is not put back.
  markSeen() {
    try {
      const key = `${OpenTabLock.SEEN_KEY}:${this.tabId}`;
      if (this.window.localStorage.getItem(key) !== null) this.window.localStorage.setItem(key, String(Date.now()));
    } catch { /* Best-effort mark. */ }
  }
}

window.openTabLock = new OpenTabLock();
