import test from "node:test";
import assert from "node:assert/strict";
import { locale } from "../web/shared/i18n.js";
import { createFormatters, nodeSize, signedValue, COMPUTER_ROOT } from "../web/shared/format.js";
import { branchReport } from "../web/services/reports.js";

for (const language of ["ru", "en"]) {
  const words = locale(language);
  const tools = createFormatters(() => words, () => 1024);
  const { t, formatBytes, formatDate, formatDetailSize } = tools;

  test(language + " · zero, missing, partial and inaccessible sizes have distinct labels", () => {
    assert.equal(formatBytes(null), "—");
    assert.equal(formatDate(null), "—");
    assert.equal(formatDate(Infinity), "—");
    assert.equal(formatDate(0), words.date.format(0));
    for (const [node, expected] of [
      [{ size_total: 0 }, "0 " + words.units[1024][0]],
      [{ size_total: 1024, partial: true }, t("partialSize", { size: "1 " + words.units[1024][1] })],
      [{ size_total: null }, t("unknownSize")],
      [{ size_total: null, partial: true }, t("unknownSize")],
      [{ size_total: 42, error: "access denied" }, t("unknownSize")],
      [{ size_total: 0, skip_reason: "device_boundary" }, t("unknownSize")],
    ]) {
      assert.equal(nodeSize(node, tools), expected);
      assert.equal(formatDetailSize(node, "size_total"), expected);
    }
    const exact = "9007199254740993";
    const label = formatDetailSize({ size_total: Number(exact), size_total_exact: exact }, "size_total", true);
    assert.ok(label.includes(words.count.format(BigInt(exact))));
  });
}

test("A change of units and language updates the same formatter and preserves delta signs", () => {
  let words = locale("ru"), base = 1000;
  const { formatBytes } = createFormatters(() => words, () => base);
  assert.equal(signedValue(1000, formatBytes), "+1 КБ");
  base = 1024;
  words = locale("en");
  assert.equal(signedValue(-1024, formatBytes), "−1 KiB");
  assert.equal(signedValue(0, formatBytes), "0 B");
  assert.equal(signedValue(null, formatBytes), "—");
});

test("Branch summaries respect visible depth, pinned results and Windows volume roots", () => {
  const words = locale("en");
  const tools = createFormatters(() => words, () => 1024);
  const item = (id, name, children = []) => ({ node: { id, name, type: "dir", size_total: 1 }, children });
  const result = item(3, "Notes");
  const drive = item(2, "C:\\", [result]);
  drive.reveal = result;
  const root = item(1, COMPUTER_ROOT, [drive]);
  const shallow = branchReport(root, COMPUTER_ROOT, 1, "win32", tools);
  assert.equal(shallow.more, true);
  assert.equal(shallow.rows.length, 2);
  const full = branchReport(root, COMPUTER_ROOT, 2, "win32", tools);
  assert.equal(full.more, false);
  assert.deepEqual(full.rows.map(row => row[0]), [COMPUTER_ROOT, "C:\\", "C:\\Notes"]);
  drive.children = [];
  drive.next = 2;
  const pinned = branchReport(root, COMPUTER_ROOT, 2, "win32", tools);
  assert.equal(pinned.more, true);
  assert.deepEqual(pinned.rows, full.rows);
});
