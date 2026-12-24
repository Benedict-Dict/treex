import test from "node:test";
import assert from "node:assert/strict";
import { createScans } from "../web/views/scans.js";

test("polling stops when another job replaces the active scan", async t => {
  const elements = new Map();
  function getElementById(id) {
    if (!elements.has(id)) elements.set(id, { dataset: {}, querySelector: () => ({}), addEventListener() {} });
    return elements.get(id);
  }
  globalThis.document = { getElementById };
  t.after(() => { delete globalThis.document; });
  const results = [];
  const scans = createScans({
    api: async () => ({ job: "B", state: "succeeded", snapshot: true, snapshot_id: 42 }),
    t: key => key, getMeta: () => null, notify() {}, updateLinks() {},
    onIndex: () => results.push("index"), onSnapshot: id => results.push(id),
  });
  await scans.resume({ job: "A", state: "running" });
  assert.deepEqual(results, []);
  assert.equal(getElementById("scan-message").textContent, "scan_changed");
  assert.equal(scans.busy, false);
  assert.equal(getElementById("cancel-scan").hidden, true);
});

test("screen readers hear each stage of a scan once", async t => {
  const elements = new Map();
  const spoken = [];
  function getElementById(id) {
    if (!elements.has(id)) {
      const element = { dataset: {}, querySelector: () => ({}), addEventListener() {} };
      if (id === "scan-announcement") Object.defineProperty(element, "textContent", { set: text => spoken.push(text) });
      elements.set(id, element);
    }
    return elements.get(id);
  }
  globalThis.document = { getElementById };
  t.after(() => { delete globalThis.document; clearTimeout(timer); });
  let timer;
  const wait = globalThis.setTimeout;
  t.mock.method(globalThis, "setTimeout", (run, delay) => delay > 1000 ? undefined : (timer = wait(run, 0)));
  const states = [1, 2, 3].map(visited => ({ job: "A", state: "running", progress: { visited } }));
  states.push({ job: "A", state: "running", publishing: true }, { job: "A", state: "succeeded" });
  const scans = createScans({
    api: async () => states.shift(), t: (key, values) => key + (values?.count ?? ""), formatCount: String,
    getMeta: () => null, notify() {}, updateLinks() {}, onIndex() {}, onSnapshot() {},
  });
  await scans.resume(states.shift());
  assert.deepEqual(spoken, ["refreshingCount1", "publishing", "refreshed"]);
});
