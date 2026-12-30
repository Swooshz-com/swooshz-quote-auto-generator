// The repository's drawn booth, shown on a page at its full size, for every check that uploads a booth picture. It is a
// whole made-up booth: plain coloured shapes let the AI answer that there is nothing to quote (#390 row 16).
import fs from "node:fs/promises";
import { fileURLToPath } from "node:url";

const drawing = fileURLToPath(new URL("./live-run-booth.svg", import.meta.url));

// After this, page.screenshot() is the picture.
export async function showDrawnBooth(page) {
  await page.setViewportSize({ width: 1600, height: 1120 });
  await page.setContent(`<body style="margin:0">${await fs.readFile(drawing, "utf8")}</body>`);
}
