import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate as settle } from "node:timers/promises";
import { createPreferences } from "../web/views/preferences.js";

function viewer(t, put, get = () => ({ status: 200, payload: { retained: true } })) {
  const elements = {};
  function control(id) {
    return elements[id] ??= {
      value: "1", valueAsNumber: 1, validity: { valid: true },
      addEventListener(type, handler) { this[type] = handler; },
      querySelectorAll: () => [],
    };
  }
  globalThis.document = { getElementById: control, documentElement: { dataset: {}, lang: "ru" } };
  globalThis.matchMedia = () => ({ addEventListener() {} });
  t.after(() => { delete globalThis.document; delete globalThis.matchMedia; });
  const writes = [];
  const desktop = {
    postMessage(request) {
      if (request.method === "GET") return get();
      writes.push(request);
      return put(request);
    },
  };
  const preferences = createPreferences({ desktop, getDetails: () => true, setLanguage() {}, onUnits() {} });
  function theme(value) {
    control("theme").value = value;
    control("theme").onchange();
  }
  return { preferences, writes, control, theme };
}

test("desktop saves serialize and combine pending language, units and tree changes", async t => {
  const first = Promise.withResolvers();
  const { preferences, writes, control, theme } = viewer(t, () => first.promise);
  await preferences.restore();
  theme("dark");
  control("language").value = "en";
  control("language").change();
  control("size-units").click({ target: { closest: () => ({ dataset: { sizeBase: "1000" } }) } });
  theme("light");
  assert.equal(writes.length, 1);
  assert.equal(writes[0].preferences.tree.theme, "dark");
  assert.equal(writes[0].preferences.language, undefined);
  first.resolve({ status: 200 });
  await settle();
  assert.equal(writes.length, 2);
  const { method, target, preferences: saved } = writes[1];
  assert.equal(method, "PUT");
  assert.equal(target, "/preferences");
  assert.equal(saved.retained, true);
  assert.equal(saved.tree.theme, "light");
  assert.equal(saved.tree.showDetails, true);
  assert.equal(saved.language, "en");
  assert.equal(saved.sizeBase, 1000);
});

test("a failed older write yields to newer preferences", async t => {
  const first = Promise.withResolvers();
  let initial = true;
  const { preferences, writes, theme } = viewer(t, async () => {
    if (!initial) return { status: 200 };
    initial = false;
    return first.promise;
  });
  await preferences.restore();
  theme("dark");
  theme("light");
  first.reject(new Error("offline"));
  await settle();
  assert.deepEqual(writes.map(r => r.preferences.tree.theme), ["dark", "light"]);
});

test("transient failures retry once, permanent failures do not block later saves", async t => {
  const warn = t.mock.method(console, "warn", () => {});
  const replies = [503, 200, 400, 200];
  const { preferences, writes, theme } = viewer(t, async () => ({ status: replies.shift() }));
  await preferences.restore();
  theme("dark");
  await settle();
  assert.equal(writes.length, 2);
  assert.equal(warn.mock.callCount(), 0);
  theme("light");
  await settle();
  assert.equal(warn.mock.callCount(), 1);
  theme("system");
  await settle();
  assert.deepEqual(writes.map(r => r.preferences.tree.theme), ["dark", "dark", "light", "system"]);
});

test("a failed initial read cannot replace stored settings with defaults", async t => {
  let available = false;
  const { preferences, writes, theme } = viewer(t, async () => ({ status: 200 }),
    () => available ? { status: 200, payload: { language: "en", tree: { depth: "5" } } } : { status: 503 });
  await preferences.restore();
  available = true;
  theme("dark");
  await settle();
  assert.equal(writes[0].preferences.language, "en");
  assert.equal(writes[0].preferences.tree.depth, "5");
  theme("light");
  await settle();
  assert.equal(writes[1].preferences.tree.depth, "5");
});

test("persistent transport failures stop after one retry and the next edit can save", async t => {
  const warn = t.mock.method(console, "warn", () => {});
  let attempts = 0;
  const { preferences, writes, theme } = viewer(t, async () => {
    if (++attempts <= 3) throw new Error("offline");
    return { status: 200 };
  });
  await preferences.restore();
  theme("dark");
  await settle();
  assert.equal(writes.length, 2);
  assert.equal(warn.mock.callCount(), 1);
  theme("light");
  await settle();
  assert.deepEqual(writes.map(r => r.preferences.tree.theme), ["dark", "dark", "light", "light"]);
});
