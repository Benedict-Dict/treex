// Run separately from the dependency-free unit tests with node --test tests/browser.cjs.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { chromium } = require("playwright");

const { viewerRoutes, url } = require("./viewer.cjs");

async function viewer(t) {
  const dir = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "treex-ui-")));
  const root = path.join(dir, "sample");
  const db = path.join(dir, "index.sqlite");
  const files = [];
  for (let i = 0; i < 9; i++) {
    const folder = path.join(root, "Folder" + i, "Example", "node_modules");
    fs.mkdirSync(folder, { recursive: true });
    const file = path.join(folder, "Notes.txt");
    fs.writeFileSync(file, Buffer.alloc((10 - i) * 65536, 41));
    files.push(file);
  }
  // Pause only the designated full scan until the UI cancels it.
  const script = `import time
from treex.api import scan_jobs
from treex.cli import desktop_backend
from pathlib import Path
build = scan_jobs.build_index
def controlled(options, **kwargs):
    if (options.db.parent / "expand-packages").exists():
        from dataclasses import replace
        options = replace(options, follow_bundles=True)
    if (options.db.parent / "pause").exists():
        for _ in range(500):
            if kwargs["cancelled"]():
                raise InterruptedError()
            time.sleep(.02)
        raise TimeoutError("Cancel command was not received")
    return build(options, **kwargs)
scan_jobs.build_index = controlled
desktop_backend.main()`;
  const child = spawn(process.env.TREEX_PYTHON || "python3",
    ["-c", script, "--root", root, "--data-dir", dir],
    { cwd: path.resolve(__dirname, ".."), stdio: ["pipe", "pipe", "inherit"] });
  let browser;
  const errors = [], writes = [], reads = [];
  t.after(async () => {
    await browser?.close();
    if (child.exitCode === null && child.signalCode === null && child.pid) {
      const stopped = once(child, "exit");
      child.stdin.end();
      await stopped;
    }
    fs.rmSync(dir, { recursive: true, force: true });
    assert.deepEqual(errors, []);
  });
  const install = viewerRoutes(child);
  browser = await chromium.launch({ executablePath: process.env.TREEX_CHROMIUM });
  async function newPage() {
    const page = await browser.newPage({ viewport: { width: 800, height: 540 } });
    await install(page);
    page.setDefaultTimeout(7500);
    page.on("pageerror", error => errors.push(error.message));
    page.on("requestfailed", request => {
      if (request.resourceType() === "script") errors.push(request.url() + " " + request.failure().errorText);
    });
    page.on("response", response => {
      if (response.request().resourceType() === "script" && !response.ok()) errors.push(response.url());
    });
    page.on("request", request => {
      const target = new URL(request.url());
      if (target.origin !== new URL(url).origin) errors.push(target.origin);
      if (request.method() === "POST") writes.push(target.pathname);
      if (request.method() === "GET") reads.push(target.pathname);
    });
    await page.addInitScript(() => Object.defineProperty(navigator, "clipboard",
      { value: { writeText: async text => { window.copied = text; } } }));
    await page.goto(url);
    await page.waitForSelector("#first-scan:enabled");
    return page;
  }
  const page = await newPage();
  const show = view => page.click("[data-view=" + view + "]");
  const scan = async () => {
    await page.click("#first-scan");
    await page.waitForSelector("#overview-copy");
    await page.waitForSelector("#refresh:enabled");
  };
  return { dir, db, files, page, newPage, show, scan, writes, reads };
}

test("Opening the viewer is passive and cancellation preserves the published index", async t => {
  const { dir, db, page, scan, writes } = await viewer(t);
  const pause = path.join(dir, "pause");
  await page.click("#preferences-open");
  await page.keyboard.press("Escape");
  assert.deepEqual(writes, []);
  fs.writeFileSync(pause, "");
  await page.click("#first-scan");
  await page.waitForSelector("#cancel-scan:enabled");
  await page.keyboard.press("Control+.");
  await page.waitForSelector("#scan-status[data-state=cancelled]");
  assert.ok(!fs.existsSync(db));
  fs.unlinkSync(pause);
  await scan();
  const original = fs.readFileSync(db);
  fs.writeFileSync(pause, "");
  await page.click("#refresh");
  await page.click("#cancel-scan:enabled");
  await page.waitForSelector("#scan-status[data-state=cancelled]");
  assert.deepEqual(fs.readFileSync(db), original);
  assert.deepEqual(writes, ["/api/scan", "/api/scan/cancel", "/api/scan", "/api/scan", "/api/scan/cancel"]);
});

async function searchScopedNotes(page) {
  const filtered = page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.pathname === "/api/search" && url.searchParams.has("folder") && url.searchParams.get("q") === "Notes";
  });
  await page.fill("#search-query", "Notes");
  assert.ok((await filtered).ok());
  await page.waitForFunction(() => document.querySelectorAll("#discovery-results .discovery-item").length === 1);
  assert.match(await page.innerText("#discovery-results .discovery-item"), /Notes\.txt/);
}

test("Navigation, pinned search and filtering do not start a measurement", async t => {
  const { page, show, scan, writes } = await viewer(t);
  await scan();
  await show("tree");
  await page.waitForSelector(".node-root .node-size");
  await page.click(".node-more");
  await page.click('.node:has-text("Folder8")');
  await page.waitForSelector('.crumb-current:has-text("Folder8")');
  await page.keyboard.press("Control+f");
  await page.click("#scope-current");
  await searchScopedNotes(page);
  await page.keyboard.press("Escape");
  await page.click("#back");
  await page.waitForSelector('.node:has-text("Folder8")');
  await page.keyboard.press("Control+f");
  assert.match(await page.innerText("#scope-path"), /Folder8/);
  await page.click("#search-reset");
  assert.equal(await page.inputValue("#search-query"), "Notes");
  await page.waitForFunction(() => document.querySelectorAll("#discovery-results .discovery-item").length === 9);
  await page.keyboard.press("Escape");
  await show("generated");
  await page.waitForSelector("#generated-results .result-row");
  assert.deepEqual(writes, ["/api/scan"]);
});

test("Only expanded macOS packages offer scoped search", { skip: process.platform !== "darwin" }, async t => {
  const { dir, page, show, scan, writes } = await viewer(t);
  const contents = path.join(dir, "sample", "Example.app", "Contents");
  fs.mkdirSync(contents, { recursive: true });
  fs.writeFileSync(path.join(contents, "Notes.txt"), Buffer.alloc(1024 * 1024, 42));
  await scan();
  await show("tree");
  await page.click('.node:has-text("Example.app")');
  await page.waitForSelector('.crumb-current:has-text("Example.app")');
  await page.keyboard.press("Control+f");
  await page.waitForSelector("#search-query");
  assert.ok(await page.isHidden("#scope-current"));
  await page.keyboard.press("Escape");
  fs.writeFileSync(path.join(dir, "expand-packages"), "");
  await page.click("#refresh");
  await page.waitForSelector("#refresh:enabled");
  await page.waitForSelector('.node:has-text("Contents")');
  // The next refresh must restore the index options without the fixture override.
  fs.unlinkSync(path.join(dir, "expand-packages"));
  await page.click("#refresh");
  await page.waitForSelector("#refresh:enabled");
  await page.waitForSelector('.node:has-text("Contents")');
  await page.keyboard.press("Control+f");
  await page.click("#scope-current");
  await searchScopedNotes(page);
  assert.match(await page.innerText("#scope-path"), /Example\.app/);
  assert.deepEqual(writes, ["/api/scan", "/api/scan", "/api/scan"]);
});

test("Saved paths, snapshots, comparisons and reports remain usable offline", async t => {
  const { db, files, page, show, scan, reads, writes } = await viewer(t);
  await scan();
  const row = page.locator("#overview-folders .result-row").filter({ hasText: "Folder0" });
  await row.locator(".more-actions").click();
  await row.locator(".review-add").click();
  await page.waitForSelector("#file-action-status");
  await show("review");
  await page.click("#review-recheck:enabled");
  await page.waitForSelector("#review-copy:enabled");
  await page.click("#review-copy");
  await page.waitForFunction(() => window.copied?.includes("Path checked"));
  await show("overview");
  await row.click({ button: "right" });
  await row.getByText("Take snapshot").click();
  await page.click("#snapshot-dialog button[type=submit]");
  await page.waitForSelector("#snapshot-repeat");
  fs.appendFileSync(files[0], Buffer.alloc(65536));
  const measured = fs.readFileSync(files[0]);
  await page.click("#snapshot-repeat");
  await page.click("#snapshot-dialog button[type=submit]");
  await page.waitForSelector("#history-rows tr");
  for (const view of ["files", "folders", "files"]) {
    await page.click("[data-history-view=" + view + "]");
    await page.waitForSelector("#history-rows tr");
  }
  assert.equal(reads.filter(route => route === "/api/snapshots/compare").length, 2);
  assert.match(await page.innerText("#history-rows"), /Notes.txt/);
  fs.renameSync(db, db + ".offline");
  await page.reload();
  await page.waitForSelector("[data-view=history]:enabled");
  await show("history");
  await page.waitForSelector("#history-rows tr");
  assert.ok(await page.isHidden("#snapshot-repeat"));
  await page.click("#history-copy");
  await page.waitForFunction(() => window.copied?.includes("Folder0"));
  await show("review");
  await page.click("#review-results .more-actions");
  await page.getByText("Remove from list").click();
  await page.waitForSelector(".review-item", { state: "detached" });
  assert.deepEqual(fs.readFileSync(files[0]), measured);
  assert.deepEqual(writes, ["/api/scan", "/api/review/add", "/api/review/check",
    "/api/snapshots/create", "/api/snapshots/create", "/api/review/remove"]);
});

test("A delayed search response cannot replace newer results", async t => {
  const { page, scan, writes } = await viewer(t);
  await scan();
  const old = page.waitForRequest(request => request.url().includes("q=Folder0"));
  const release = Promise.withResolvers();
  await page.route("**/api/search?**", async route => {
    if (new URL(route.request().url()).searchParams.get("q") === "Folder0") {
      await release.promise;
    }
    await route.fallback();
  });
  await page.keyboard.press("Control+f");
  await page.fill("#search-query", "Folder0");
  await old;
  const finished = page.waitForEvent("requestfinished", request => request.url().includes("q=Folder0"));
  await page.fill("#search-query", "Folder1");
  await page.waitForSelector('#discovery-results strong:has-text("Folder1")');
  release.resolve();
  await finished;
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  assert.deepEqual(await page.locator("#discovery-results strong").allTextContents(), ["Folder1"]);
  assert.deepEqual(writes, ["/api/scan"]);
});

test("Choosing a list with the keyboard keeps the focus in place", async t => {
  const { page, scan } = await viewer(t);
  await scan();
  await page.keyboard.press("Control+f");
  assert.equal(await page.evaluate(() => document.activeElement.id), "search-query");
  await page.focus("#discovery-modes");
  for (const mode of ["size", "age", "search"]) {
    await page.selectOption("#discovery-modes", mode);
    await page.waitForSelector("#discovery-modes");
    assert.equal(await page.evaluate(() => document.activeElement.id), "discovery-modes");
  }
});

test("Free-space readings, cancellation, settings and the previous comparison", async t => {
  const { page, show, scan, files, writes } = await viewer(t);
  await scan();
  await page.click("#overview-measure");
  await page.waitForSelector("#space-start:enabled");
  assert.deepEqual(writes, ["/api/scan"]);
  await page.click("#space-start");
  await page.click("#space-check:enabled");
  await page.waitForSelector('#space-results th:has-text("Difference")');
  const results = await page.innerText("#space-results");
  await page.click("#space-start");
  await page.waitForSelector("#space-confirm");
  await page.keyboard.press("Escape");
  assert.equal(await page.innerText("#space-results"), results);
  await page.click("#history-copy");
  await page.waitForFunction(() => window.copied?.includes("Difference"));
  assert.doesNotMatch(await page.evaluate(() => window.copied), /Index from/);
  assert.deepEqual(writes, ["/api/scan", "/api/space/start", "/api/space/check"]);
  await page.click("#full-scans");
  fs.appendFileSync(files[0], Buffer.alloc(65536));
  for (let i = 0; i < 2; i++) {
    await page.click("#refresh");
    await page.waitForSelector("#refresh:enabled");
    if (i === 0) await page.waitForSelector("#history-rows tr");
  }
  await page.click("#history-previous");
  await page.click("[data-history-view=files]");
  await page.waitForSelector('#history-rows tr:has-text("Notes.txt")');
  await page.click("#preferences-open");
  assert.match(await page.innerText("#app-version"), /^Treex \d+\.\d+\.\d+$/);
  assert.equal(await page.getAttribute("html", "lang"), "en");
  await page.selectOption("#language", "ru");
  const savedTheme = page.waitForResponse(response => response.request().method() === "PUT" &&
    response.request().postDataJSON().tree?.theme === "dark");
  await page.selectOption("#theme", "dark");
  await savedTheme;
  await page.keyboard.press("Escape");
  await page.reload();
  await page.waitForSelector("#overview-copy");
  assert.equal(await page.getAttribute("html", "lang"), "ru");
  assert.equal(await page.getAttribute("html", "data-theme"), "dark");
  await show("history");
  await page.waitForSelector("#history-previous");
  const { locale } = await import("../web/shared/i18n.js");
  const unchanged = locale("ru").text("historyNoChanges", { dates: "" });
  assert.ok((await page.innerText("#history-status")).includes(unchanged));
  assert.deepEqual(writes.slice(3), ["/api/scan", "/api/scan"]);
});

test("Concurrent windows can reload all modules without starting a scan", async t => {
  const { page, newPage, writes } = await viewer(t);
  const pages = [page, ...await Promise.all([newPage(), newPage()])];
  for (let i = 0; i < 5; i++) {
    await Promise.all(pages.map(async window => {
      await window.reload();
      await window.waitForSelector("#first-scan:enabled");
      assert.equal(await window.innerText("#first-scan"), "Start scan");
    }));
  }
  assert.deepEqual(writes, []);
});

test("portable preferences keep the latest edits across a delayed save and reload", { timeout: 20000 }, async t => {
  const { page } = await viewer(t);
  const first = Promise.withResolvers();
  const started = Promise.withResolvers();
  const saved = Promise.withResolvers();
  const requests = [];
  let stored = { language: "en", tree: { theme: "system" } };
  await page.route("**/preferences", async route => {
    const request = route.request();
    if (request.method() === "GET") return route.fulfill({ json: stored });
    const data = request.postDataJSON();
    requests.push(data);
    if (requests.length === 1) {
      started.resolve();
      await first.promise;
    }
    stored = data;
    await route.fulfill({ json: {} });
    if (data.tree.theme === "light") saved.resolve();
  });
  await page.reload();
  await page.waitForSelector("#first-scan:enabled");
  await page.click("#preferences-open");
  try {
    await page.selectOption("#theme", "dark");
    await started.promise;
    await page.selectOption("#language", "ru");
    await page.selectOption("#theme", "light");
    assert.equal(requests.length, 1);
  } finally {
    first.resolve();
  }
  await saved.promise;
  assert.equal(requests.length, 2);
  await page.reload();
  await page.waitForSelector("#first-scan:enabled");
  assert.equal(await page.getAttribute("html", "lang"), "ru");
  assert.equal(await page.getAttribute("html", "data-theme"), "light");
});

test("Overview compares used and indexed space only when the scan covers a whole disk", async t => {
  const { page, show, scan } = await viewer(t);
  await scan();
  await show("overview");
  const cards = page.locator("#overview-metrics .metric dt");
  assert.deepEqual(await cards.allInnerTexts(), ["Free at measurement", "Indexed size on disk", "Last full scan"]);
  const overview = { directories: [], more_directories: false, partial: true, space_at: 1, coverage: { used: 327 * 1024 ** 3, uncounted: 81 * 1024 ** 3 },
    volumes: [{ path: "/", total: 494e9, free: 167e9 }] };
  await page.route("**/api/overview*", route => route.fulfill({ json: overview }));
  await page.reload();
  await page.waitForFunction(() => document.querySelectorAll("#overview-metrics .metric").length === 5);
  assert.deepEqual(await cards.allInnerTexts(),
    ["Used on disk", "Indexed size on disk", "Not in the index", "Free at measurement", "Last full scan"]);
  assert.match(await page.innerText("#overview-metrics"), /327[\s\S]*81[\s\S]*Possible reasons/);
  await page.click("#overview-copy");
  await page.waitForFunction(() => /Used on disk.*327[\s\S]*Not in the index.*81/.test(window.copied));
});
