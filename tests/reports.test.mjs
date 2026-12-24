import test from "node:test";
import assert from "node:assert/strict";
import { spaceRows } from "../web/views/review.js";
import { locale } from "../web/shared/i18n.js";
import { createReports, field } from "../web/services/reports.js";
import { linkSummary, nextPage } from "../web/macos/app-links.js";

for (const language of ["ru", "en"]) {
  const t = locale(language).text;
  test(language + " · neutral smart links, including collapsed and unavailable paths", () => {
    const report = {
      name: "PDFExpert", bundle_id: "example.pdf", scanned_at: 10, checked_at: 20,
      system: { macOS: "15.5", cpu: "M2", arch: "arm64", filesystem: "APFS", ram: 123 },
      home: "/Users/example", total: 3, next_offset: null, skipped: ["/Users/example/Private"],
      items: [
        { category: "application", path: "/Applications/PDFExpert.app", reason: "bundle", size_total: 456 },
        { category: "words", path: "/Users/example/Expert", reason: "word", size_total: null },
        { category: "background", path: "/Users/example/job.plist", reason: "service",
          service: { label: "example.job", program: "/Users/example/helper" } },
      ],
    };
    const value = linkSummary(report, { t, formatBytes: String, formatDate: String });
    for (const token of ["APFS", "123", "456", "~/Private", "~/Expert", "~/helper", t("unknownSize"),
      t("linkWords"), t("linkReportAll", { count: 3 }), t("linkReasonBundle")]) assert.ok(value.includes(token), token);
    assert.ok(!value.includes(t("requestError")));
    assert.doesNotMatch(value, /\/Users\/example|sudo|uninstall|delete|удал|промпт|prompt|терминал/i);
  });
  test(language + " · paged links preserve versions, common paths and nested results", async () => {
    const tools = { t, formatBytes: String, formatDate: String };
    const report = { report: "sample", total: 4, next_offset: 1, skipped: [], name: "Fusion",
      home: "/Users/example", bundle_id: "com.autodesk.fusion360", version: "2.0", developer_key: "autodesk",
      system: {}, items: [{ id: 0, category: "application", reason: "bundle", path: "/Apps/Fusion.app", version: "2.0" }] };
    assert.ok(linkSummary(report, tools).includes(t("linkIncomplete")));
    const rows = [
      { id: 1, category: "application", reason: "sameBundle", path: "/Apps/Previous.app", version: "1.5" },
      { id: 2, category: "support", reason: "vendor", path: "/Users/example/Autodesk/Fusion", size_total: 400 },
      { id: 3, parent: 2, scope: "user", reason: "name", path: "/Users/example/Autodesk/Fusion/API/Fusion.h", size_total: 300 },
    ];
    await assert.rejects(nextPage(report, async () => ({ total: 4, items: rows, next_offset: 3 })), { code: "index_changed" });
    assert.equal(report.items.length, 1);
    await nextPage(report, async (route, params) => {
      assert.equal(route, "app-links-page");
      assert.deepEqual(params, { report: "sample", offset: 1, limit: 60 });
      return { total: 4, items: rows, next_offset: null };
    });
    const output = linkSummary(report, tools);
    for (const token of ["2.0", "1.5", "autodesk", "400", "300", t("linkSupport") + " · 2",
                         t("linkVersions"), field("~/Autodesk/Fusion"), "  - " + field("API/Fusion.h")]) {
      assert.ok(output.includes(token), token);
    }
    assert.equal(output.split("/Apps/").length, 2);
    assert.ok(!output.includes(t("linkIncomplete")));
    assert.ok(!output.includes(t("linkUser")));
  });
  test(language + " · package checks separate indexed dates, usage and running instances", () => {
    const tools = { t, formatBytes: String, formatDate: String };
    const pkg = { created: 101, modified: 102, team: "TEAM123", file_count: 77, build: "3.4", links: 1,
      last_used: 103, services: 2, run_at_load: 1, login_items: 0, state: "running",
      instances: [{ launched: 104, executable: "/Users/example/Editor.app/Contents/MacOS/Editor" }] };
    const report = { name: "Editor", scanned_at: 21, checked_at: 105, total: 1, skipped: [], home: "/Users/example", system: {},
      coverage: { root: "/Users/example", errors: 4, links_read: 12, links_unavailable: 2, jobs_read: 5,
        jobs_unavailable: 0, running: { checked: 105, unmatched: 1 } },
      items: [{ id: 0, category: "application", reason: "bundle", path: "/Users/example/Editor.app", package: pkg }] };
    const text = linkSummary(report, tools);
    for (const token of ["101", "102", "103", "104", "105", "77", "3.4", "TEAM123", "~/Editor.app/Contents",
      t("linkRunning"), t("linkCoverage"), t("linkUnmatched", { count: 1 }), t("linkLimits")]) {
      assert.ok(text.includes(token), token);
    }
    assert.doesNotMatch(text, /undefined|\/Users\/example|sudo|delete|удалить|удаление/i);
    assert.ok(!text.includes(t("requestError")));
    report.coverage.running = null;
    Object.assign(pkg, { state: "unknown", instances: [], last_used: null });
    const unknown = linkSummary(report, tools);
    assert.ok(unknown.includes(t("linkRunUnknown")));
    assert.ok(!unknown.includes(t("linkNotFound")));
  });
  test(language + " · indexed tree and extension coverage survive compact and full copy", () => {
    const tools = { t, formatBytes: String, formatDate: String };
    const types = [".mp4", ".mov", ".heic", ".png", ".bin", ".log", ".pdf", "", null];
    const folder = { path: "/Users/example/Editor", reason: "name", size_total: 450, file_count: 12, issues: 1,
      direct: { size_total: 100, file_count: 2 },
      children: [{ name: "cache\n# test", size_total: 350, file_count: 10, children: [], omitted: 8 }],
      extensions: types.map((extension, i) => ({ extension, file_count: 1, size_total: (9 - i) * 10 })) };
    const report = { name: "Editor", scanned_at: 21, checked_at: 105, total: 1, skipped: [], home: "/Users/example",
      system: {}, items: [{ id: 0, category: "application", reason: "bundle", path: "/Users/example/Editor.app" }],
      folders: { items: [folder], minimum: 100, depth: 3, child_limit: 5, omitted: 4 } };
    const compact = linkSummary(report, tools);
    const full = linkSummary(report, tools, true);
    for (const text of [compact, full]) {
      for (const token of [field("~/Editor"), field("cache\n# test/"), t("linkDirect"), t("linkReasonName"),
        t("linkTypes", { count: 9, total: 12 }), t("linkNoSuffix"), t("linkTreeErrors", { count: 1 }),
        t("linkOtherRoots", { count: 4 }), t("linkOtherChildren", { count: 8 }), field(".mp4")]) {
        assert.ok(text.includes(token), token);
      }
      assert.doesNotMatch(text, /undefined|\/Users\/example|\n# test|sudo|delete|удалить/i);
      assert.ok(!text.includes(t("requestError")));
    }
    assert.ok(!compact.includes(".pdf"));
    assert.ok(compact.includes(t("linkOtherTypes") + " — 40 · " + t("fileCount") + " 2"));
    assert.ok(full.includes(field(".pdf")));
    assert.ok(full.includes(t("linkOtherTypes") + " — 10 · " + t("fileCount") + " 1"));
  });
  test(language + " · compact groups preserve totals and full mode includes each individual path", () => {
    const tools = { t, formatBytes: String, formatDate: String };
    const root = "/Users/example/target";
    const report = { name: "Editor", scanned_at: 21, checked_at: 105, total: 14, skipped: ["/Users/example/Private"],
      home: "/Users/example", system: {}, next_offset: 2,
      items: [{ id: 0, category: "application", path: "/Apps/Editor.app", reason: "bundle" },
              { id: 1, category: "caches", path: root + "/org.example.Editor", reason: "bundleId" }],
      groups: [{ path: root, offset: 2, count: 12, reasons: { name: 10, normalized: 2 }, extensions: [[".o", 12]] }] };
    const compact = linkSummary(report, tools);
    assert.ok(!compact.includes(t("linkIncomplete")));
    assert.ok(linkSummary(report, tools, true).includes(t("linkIncomplete")));
    for (const token of ["~/Private", "org.example.Editor", "~/target", ".o × 12", t("linkGrouped"),
        t("linkShortName") + " × 10", t("linkShortNormalized") + " × 2", t("linkCounts", {listed: "2", grouped: "12"})]) {
      assert.ok(compact.includes(token), token);
    }
    for (let i = 0; i < 12; i++) report.items.push({ id: i + 2, path: root + "/Editor-" + i + ".o",
      reason: i < 10 ? "name" : "normalized", size_total: 400, category: "matches", scope: "user" });
    report.next_offset = null;
    const full = linkSummary(report, tools, true);
    assert.equal(linkSummary(report, tools), compact);
    assert.equal((full.match(/Editor-\d+\.o/g) || []).length, 12);
    assert.ok(full.includes(t("linkFullMode")));
    assert.ok(!full.includes(t("linkGrouped")));
    assert.doesNotMatch(compact + full, /undefined|\/Users\/example/);
  });
  test(language + " · partial reports label the loaded portion", async () => {
    let output, status;
    const copy = createReports({ t, copyText: text => output = text, formatDate: String,
      notify: key => status = key, getMeta: () => ({ scanned_at: 1234 }) });
    await copy("generatedTitle", [["folder", "2 MB"]], { more: true });
    assert.ok(output.includes(t("reportMore")));
    assert.ok(output.includes("1234"));
    assert.equal(status, "summaryCopied");
  });
}

test("Markdown fields keep multiline paths and embedded backticks in a single data field", () => {
  const value = field("name\n# title" + String.fromCharCode(96) + "value");
  assert.ok(value.startsWith(String.fromCharCode(96).repeat(2)));
  assert.equal(value.split("\n").length, 1);
});

test("Free-space reports distinguish declines, zero and unavailable or replaced volumes", () => {
  const t = locale("ru").text;
  const format = value => value == null ? "—" : String(value);
  const reading = { device: "a", free: 80, path: "/disk" };
  const measure = { before: { volumes: [reading] } };
  assert.deepEqual(spaceRows(measure, t, format), [["/disk", "80"]]);
  for (const [change, expected] of [[{ free: 60 }, "−20"], [{ free: 80 }, "0"], [{ free: 100 }, "+20"],
    [{ device: "b" }, t("spaceIncomparable")], [{ free: null }, t("spaceIncomparable")],
    [{ path: "/other" }, t("spaceIncomparable")]]) {
    measure.after = { volumes: [{ ...reading, ...change }] };
    assert.equal(spaceRows(measure, t, format)[0][3], expected);
  }
});

for (const language of ["ru", "en"]) {
  test(language + " · copied summaries name the Windows computer instead of its internal path", async () => {
    let copied;
    const copy = createReports({ t: locale(language).text, copyText: text => { copied = text; },
      formatDate: String, getMeta: () => ({ scanned_at: 1 }), notify() {} });
    await copy("overview", [["::computer::", "1 GB"], ["C:\\", "1 GB"]], { notes: ["::computer::"] });
    assert.doesNotMatch(copied, /::/);
    assert.equal(copied.split(field(locale(language).text("computer"))).length, 3);
    assert.ok(copied.includes(field("C:\\")));
  });
}

test("Only a leading home folder is shortened", () => {
  const home = "/Users/example";
  assert.equal(field(home + "/Library", home), field("~/Library"));
  assert.equal(field(home, home), field("~"));
  for (const path of ["/Volumes/Backup/Users/example/Library", "/Users/example2/Library"]) {
    assert.equal(field(path, home), field(path));
  }
});
