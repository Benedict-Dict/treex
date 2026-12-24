const { test, expect } = require("playwright/test");

const { spawn } = require("node:child_process");
const { viewerRoutes } = require("../viewer.cjs");

let child, install;
test.beforeAll(() => {
  child = spawn(process.env.TREEX_PYTHON, ["-c", `
import sys
from pathlib import Path
from treex.api.routes import TreexAPI
from treex.cli.desktop_backend import serve
db = Path(sys.argv[1])
serve(TreexAPI(db, "/Volumes/Studio"), db.with_suffix(".json"))`, process.env.TREEX_INDEX],
    { stdio: ["pipe", "pipe", "inherit"] });
  install = viewerRoutes(child);
});
test.afterAll(() => child.stdin.end());

const sizes = [[1240, 800], [800, 540], [390, 844]];

for (const [width, height] of sizes) {
  for (const language of ["ru", "en"]) {
    for (const theme of ["light", "dark"]) {
      const profile = `${width}x${height}-${language}-${theme}`;
      test(profile, async ({ page }) => {
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        page.on("response", response => {
          if (!response.ok()) errors.push(`${response.status()} ${response.url()}`);
        });
        await install(page);
        await page.route("**/preferences", route => route.fulfill({ json: { language, tree: { theme } } }));
        await page.setViewportSize({ width, height });

        async function show(view) {
          const button = page.locator(`[data-view="${view}"]`);
          if (!await button.isVisible()) await page.click("#sidebar-toggle");
          await button.click();
        }

        async function capture(screen) {
          await page.mouse.move(0, 0);
          await expect.soft(page).toHaveScreenshot([profile, screen + ".png"]);
        }

        await page.goto("/");
        await expect(page.locator("#overview-folders .folder-row")).toHaveCount(8);
        await expect(page.locator("html")).toHaveAttribute("lang", language);
        await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
        await capture("overview");

        await page.keyboard.press("Control+Comma");
        await expect(page.locator("#preferences")).toBeVisible();
        await capture("settings");
        await page.keyboard.press("Escape");

        await show("tree");
        await expect(page.locator(".node-root")).toBeVisible();
        if (width > 760) await expect(page.locator("#inspector-body .technical")).toBeVisible();
        await capture("tree");

        await page.keyboard.press("Control+f");
        await page.fill("#search-query", "Studio");
        await expect(page.locator("#discovery-results .discovery-item")).toHaveCount(4);
        await capture("search");
        await page.keyboard.press("Escape");

        await show("history");
        await expect(page.locator("#history-rows tr")).toHaveCount(3);
        await capture("history");
        expect(errors).toEqual([]);
      });
    }
  }
}
