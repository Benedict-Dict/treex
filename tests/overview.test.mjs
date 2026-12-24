import test from "node:test";
import assert from "node:assert/strict";
import { uncountedSpace } from "../web/views/overview.js";
import { locale } from "../web/shared/i18n.js";

for (const language of ["ru", "en"]) {
  const t = locale(language).text;
  const tools = { t, formatBytes: String, formatCount: String };
  const summary = (uncounted, meta, nativeMac = false) => uncountedSpace({ used: 1000, uncounted }, meta, { ...tools, nativeMac });

  test(language + " · space outside the index is shown with its possible reasons", () => {
    const mac = summary(300, { platform: "darwin", access_error_count: 831 }, true);
    assert.equal(mac.value, "300");
    assert.ok(mac.note.includes(t("macAppAccessHint", { count: "831" })));
    assert.ok(mac.note.includes(t("uncountedVolumes")));
    const linux = summary(300, { platform: "linux", access_error_count: 5 });
    assert.ok(linux.note.includes(t("accessHint", { count: "5" })));
    assert.ok(!linux.note.includes("macOS"));
  });

  test(language + " · denials and exclusions are mentioned only when recorded", () => {
    const clean = summary(300, { platform: "win32", access_error_count: 0, exclude: [] });
    assert.equal(clean.value, "300");
    assert.ok(!clean.note.includes(t("accessHint", { count: "0" })));
    assert.ok(!clean.note.includes(t("uncountedExcluded")));
    // The Windows build always skips its own unpacked runtime. Nobody configured that.
    const own = "C:\\Treex\\Treex Data\\.runtime";
    assert.ok(!summary(300, { platform: "win32", exclude: [own] }).note.includes(t("uncountedExcluded")));
    assert.ok(summary(300, { platform: "win32", exclude: [own, "C:\\Temp"] }).note.includes(t("uncountedExcluded")));
    assert.ok(summary(300, { platform: "win32", exclude: ["C:\\Temp"] }).note.includes(t("uncountedExcluded")));
  });

  test(language + " · an index larger than the used space never shows a negative size", () => {
    const over = summary(-100, { platform: "darwin", access_error_count: 3 });
    assert.doesNotMatch(over.value + over.note, /[-−]\s?100/);
    assert.equal(over.note, t("indexedOver", { size: "100" }));
  });
}
