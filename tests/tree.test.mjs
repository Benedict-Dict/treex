import test from "node:test";
import assert from "node:assert/strict";
import { branch, createTreeSource, fittedLayout, layout } from "../web/tree/model.js";
import { recentReads } from "../web/services/reads.js";

const filters = { hidden: 0, files: 1, minSize: 0, errors: 1, limit: 6, depth: 2 };
const root = { id: 1, has_children: true };
const page = items => ({ items, remaining: { count: 0, size_total: 0, incomplete: 0 }, next_offset: null });

test("Recent comparison pages reuse pending reads, evict least recently used and retry failures", async () => {
  const pages = recentReads(2);
  let count = 0;
  const read = key => pages.get(key, async () => ++count);
  const a = read("a");
  assert.equal(read("a"), a);
  await read("b");
  assert.equal(await read("a"), 1);
  await read("c");
  assert.equal(await read("b"), 4);
  await assert.rejects(pages.get("d", async () => { throw new Error("failed"); }), /failed/);
  assert.equal(await read("d"), 5);
  pages.clear();
  assert.equal(await read("d"), 6);
});

test("Preview shares requests, not mutable layout or pagination state", async () => {
  const calls = [];
  const source = createTreeSource(async (endpoint, params) => {
    calls.push([endpoint, params.id, params.limit]);
    return params.id === 1 ? page([2, 3, 4].map(id => ({ id, has_children: true }))) : page([]);
  });
  const a = branch(root, filters);
  const b = branch(root, filters);
  await Promise.all([a, b].map(group => source.loadBranch(group, () => true)));
  assert.deepEqual(calls, [["children", 1, 6], ["children", 2, 2], ["children", 3, 2]]);
  a.children[0].pending = true;
  layout(a);
  assert.equal(b.children[0].pending, false);
  assert.equal(b.children[0].x, 0);
  await source.fetchChildren(branch(root, { ...filters, hidden: 1 }), 6);
  await source.fetchChildren(branch(root, filters), 6, 6);
  assert.equal(calls.length, 5);
  source.clear();
  await source.fetchChildren(branch(root, filters), 6);
  assert.equal(calls.length, 6);
});

test("A pinned search result has its own cached pages, including continuations", async () => {
  const calls = [];
  const source = createTreeSource(async (_, params) => {
    calls.push([params.reveal, params.offset]);
    return page([]);
  });
  const result = branch(root, filters);
  result.reveal = branch({ id: 8 }, filters);
  await source.loadBranch(branch(root, filters), () => true);
  await source.loadBranch(result, () => true);
  await source.fetchChildren(result, 12, 6);
  assert.deepEqual(calls, [[undefined, 0], [8, 0], [8, 6]]);
});

test("Abandoned navigation does not start deeper requests", async () => {
  let current = true;
  let calls = 0;
  const source = createTreeSource(async () => {
    calls++;
    current = false;
    return page([{ id: 2, has_children: true }]);
  });
  await source.loadBranch(branch(root, filters), () => current);
  assert.equal(calls, 1);
});

test("A late failure from a previous index cannot evict current metadata", async () => {
  let fail, calls = 0;
  const source = createTreeSource(async (_, { id }) => {
    if (++calls === 1) return new Promise((_, reject) => { fail = reject; });
    return { id, calls };
  });
  const old = source.nodeDetails(7);
  source.clear();
  const current = source.nodeDetails(7);
  fail(new Error("index_changed"));
  await assert.rejects(old, /index_changed/);
  assert.equal(source.nodeDetails(7), current);
  assert.deepEqual(await current, { id: 7, calls: 2 });
  for (let id = 8; id <= 263; id++) await source.nodeDetails(id);
  assert.notEqual(source.nodeDetails(7), current);
});

test("A failed read can be retried and a revealed result appears only once", async () => {
  let attempts = 0;
  const source = createTreeSource(async (endpoint, params) => {
    assert.equal(params.reveal, 8);
    if (!attempts++) throw new Error("failed");
    return page([{ id: 8 }]);
  });
  const group = branch(root, filters);
  group.reveal = branch({ id: 8 }, filters);
  await assert.rejects(source.fetchChildren(group, 6), /failed/);
  assert.equal(layout(group).positions.length, 2);
  assert.equal(group.children.length, 0);
  await source.fetchChildren(group, 6);
  assert.equal(layout(group).positions.length, 2);
  assert.equal(group.children.length, 1);
});

test("A narrow viewport hides previews without losing loaded pages or the revealed item", () => {
  const tree = branch(root, filters);
  tree.children = Array.from({ length: 6 }, (_, id) => branch({ id: id + 2 }, filters));
  tree.children[0].children.push(branch({ id: 8 }, filters));
  tree.next = 6;
  tree.reveal = branch({ id: 9 }, filters);
  const small = fittedLayout(tree, 473, 401);
  assert.equal(small.depth, 1);
  assert.ok(small.scale >= .75);
  assert.ok(small.positions.some(({ group }) => group.more === tree));
  assert.ok(small.positions.some(({ group }) => group.node?.id === 9));
  assert.ok(!small.positions.some(({ group }) => group.node?.id === 8));
  assert.equal(fittedLayout(tree, 473, 401, true).depth, 2);
  assert.equal(fittedLayout(tree, 473, 401, false, 8).depth, 2);
  assert.equal(fittedLayout(tree, 800, 680).depth, 2);
  assert.equal(tree.children[0].children[0].node.id, 8);
  assert.equal(tree.next, 6);
});
