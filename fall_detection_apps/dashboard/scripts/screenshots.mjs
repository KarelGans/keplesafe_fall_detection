// Screenshots of every dashboard page, for review (UI brief O5).
//
// Usage:
//   npm run build
//   npm run preview          (in another terminal; serves http://127.0.0.1:4173)
//   npm run screenshots
//
// Uses the Chrome already installed on the computer (playwright-core, no browser download).
// Output: docs/ui-screenshots/<page>-<width>.png

import { mkdir } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

const BASE = process.env.BASE_URL ?? "http://127.0.0.1:4173";
const OUT = process.env.OUT_DIR ?? path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../docs/ui-screenshots");
const CHANNEL = process.env.BROWSER_CHANNEL ?? "chrome";

/** [file name, path, optional link text to click before the shot] */
const PAGES = [
  ["1-monitoring", "/"],
  ["2-elder-restless-nights", "/elders/e-05"],
  ["2-elder-live", "/elders/e-00"],
  ["3-incident-nobody-reached", "/elders/e-12", "View open incident"],
  ["3-incident-emergency", "/elders/e-02", "View open incident"],
  ["4-analytics", "/analytics"],
  ["5-reports", "/reports"],
];

const SIZES = [
  { width: 1920, height: 1080, fullPage: true },
  { width: 1280, height: 720, fullPage: false },
];

async function settle(page) {
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(900);
}

const browser = await chromium.launch({ channel: CHANNEL, headless: true });
try {
  await mkdir(OUT, { recursive: true });
  for (const size of SIZES) {
    const context = await browser.newContext({ viewport: { width: size.width, height: size.height }, deviceScaleFactor: 1 });
    const page = await context.newPage();
    for (const [name, route, click] of PAGES) {
      await page.goto(BASE + route);
      await settle(page);
      if (click) {
        await page.getByRole("link", { name: click }).first().click();
        await settle(page);
      }
      const file = path.join(OUT, `${name}-${size.width}.png`);
      await page.screenshot({ path: file, fullPage: size.fullPage });
      console.log(`saved ${path.relative(process.cwd(), file)}`);
    }
    await context.close();
  }
} finally {
  await browser.close();
}
