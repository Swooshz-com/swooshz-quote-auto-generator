// Pressing Logout in a browser check, and what staff see of it: signed out, or the question about work that would be lost.
import { signIn } from "../internal-password-browser-test.mjs";

const signedOutUrl = (url) => url.pathname === "/signed-out";

export class LogoutPage {
  constructor(page) {
    this.page = page;
    this.posts = 0;
    this.saves = 0;
    this.savingShown = "";
    this.watched = page.exposeFunction("noteSavingShown", (title) => { this.savingShown = title; });
    page.on("request", (request) => {
      if (request.method() !== "POST") return;
      const { pathname } = new URL(request.url());
      if (pathname === "/logout") this.posts += 1;
      if (pathname === "/api/quote-sessions") this.saves += 1;
    });
  }

  // Presses Logout and says where that ends. savingShown is the title of the Saving window, if it was shown.
  async press() {
    const { page } = this;
    await this.watched;
    this.posts = 0;
    this.saves = 0;
    this.savingShown = "";
    await page.evaluate(() => {
      const modal = elements.dashboardLoadingModal;
      new MutationObserver(() => { if (!modal.hidden) window.noteSavingShown(elements.dashboardLoadingTitle.textContent); }).observe(modal, { attributes: true });
    });
    await page.locator("#topbarLogoutLink").click();
    const asked = page.waitForFunction(() => typeof elements !== "undefined" && !elements.resetDraftConfirmModal.hidden && document.activeElement?.id === "cancelResetDraftButton", null, { timeout: 40000 })
      .then(() => "question", () => "");
    const left = page.waitForURL(signedOutUrl, { timeout: 40000 }).then(() => "signed out", () => "");
    const end = await Promise.race([asked, left]) || await left || await asked;
    if (end === "signed out") return { signedOut: true, saves: this.saves, savingShown: this.savingShown };
    if (!end) return { signedOut: false, dialog: await this.dialog() };
    return { ...await page.evaluate(() => ({ eyebrow: document.querySelector("#resetDraftConfirmModal .basis-chat-eyebrow").textContent,
      title: elements.resetDraftConfirmTitle.textContent, loss: document.querySelector("#resetDraftConfirmText strong").textContent,
      reason: elements.resetDraftConfirmDetail.hidden ? "" : elements.resetDraftConfirmDetail.textContent, button: elements.confirmResetDraftButton.textContent,
      dialog: elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingTitle.textContent })),
    signedOut: false, posts: this.posts, saves: this.saves, savingShown: this.savingShown };
  }

  // The question names this loss and this reason, and nothing was signed out or shown over it.
  asks(seen, loss, reason = "") {
    return !seen.signedOut && seen.eyebrow === "Logout" && seen.title === "Log out and lose this work?" && seen.button === "Log out anyway"
      && seen.loss === loss && (reason instanceof RegExp ? reason.test(seen.reason) : !reason || seen.reason === reason) && seen.posts === 0 && !seen.dialog;
  }

  async cancel() {
    await this.page.locator("#cancelResetDraftButton").click({ timeout: 5000 });
  }

  async anyway() {
    await this.page.locator("#confirmResetDraftButton").click({ timeout: 5000 });
    await this.page.waitForURL(signedOutUrl, { timeout: 40000 });
  }

  dialog() {
    return this.page.evaluate(() => (elements.excelGeneratingModal.hidden ? "" : elements.excelGeneratingTitle.textContent));
  }

  // What the page is like after Cancel.
  async stays() {
    return { ...await this.page.evaluate(() => ({ signedIn: state.authenticated && !state.isSigningOut, view: state.activeAppView, busy: appIsBusy(),
      focus: document.activeElement?.id || "" })), dialog: await this.dialog(), posts: this.posts };
  }

  // The names of this app's records still in the browser, once signed out.
  leftBehind() {
    return this.page.evaluate(async () => {
      const files = [];
      for (const { name } of await indexedDB.databases()) {
        await new Promise((resolve) => {
          const request = indexedDB.open(name);
          request.onerror = resolve;
          request.onsuccess = () => {
            const db = request.result;
            const stores = [...db.objectStoreNames];
            if (!stores.length) { db.close(); resolve(); return; }
            const transaction = db.transaction(stores);
            stores.forEach((store) => { const count = transaction.objectStore(store).count(); count.onsuccess = () => { if (count.result) files.push(`${name}/${store}`); }; });
            transaction.oncomplete = () => { db.close(); resolve(); };
          };
        });
      }
      return [...Object.keys(localStorage).filter((key) => key.startsWith("swooshz_") && !key.startsWith("swooshz_whats_new")), ...files];
    });
  }

  async signInAgain(baseUrl) {
    await signIn(this.page, baseUrl);
    await LogoutPage.booted(this.page);
  }

  static booted(page) {
    return page.waitForFunction(() => typeof state !== "undefined" && !state.isBooting && !appIsBusy(), null, { timeout: 60000 });
  }

  // Another window of the same browser, on its Dashboard.
  static async otherWindow(run, page) {
    const other = await page.context().newPage();
    other.on("pageerror", (error) => run.pageErrors.push(error.message));
    await other.goto(run.server.baseUrl);
    await LogoutPage.booted(other);
    return other;
  }
}
