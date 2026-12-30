// Plants this tab's browser copy of the quote for the next load. It is written as the page goes away, after the copy the
// page itself keeps when it is left, so a refresh finds exactly this one.
export async function plantBrowserCopy(page, copy) {
  await page.evaluate((text) => window.addEventListener("pagehide",
    () => window.localStorage.setItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY), text)), JSON.stringify(copy));
}

// The copy this tab keeps as its page goes away, read on the next page with copyAsLeft(page).
export async function noteCopyAsLeft(page) {
  await page.evaluate(() => window.addEventListener("pagehide",
    () => window.sessionStorage.setItem("test-copy-as-left", window.localStorage.getItem(tabRecordKey(QUOTE_SESSION_STORAGE_KEY)))));
}
export const copyAsLeft = (page) => page.evaluate(() => window.sessionStorage.getItem("test-copy-as-left"));
