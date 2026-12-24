const { defineConfig } = require("playwright/test");

module.exports = defineConfig({
  testMatch: "viewer.spec.cjs",
  outputDir: "../../build/visual-results",
  snapshotPathTemplate: "{testDir}/baseline/{arg}{ext}",
  updateSnapshots: "none",
  reporter: "list",
  workers: 2,
  fullyParallel: true,
  use: {
    baseURL: require("../viewer.cjs").url,
    browserName: "chromium",
    launchOptions: { executablePath: process.env.TREEX_CHROMIUM },
    timezoneId: "UTC",
    locale: "en-US",
    deviceScaleFactor: 1,
    reducedMotion: "reduce",
  },
  expect: {
    // Chromium can round edge colors differently on narrow viewports.
    toHaveScreenshot: { animations: "disabled", caret: "hide", threshold: 0.02, maxDiffPixels: 0 },
  },
});
