import { recentReads } from "../services/reads.js";

const BRANCH_LIMIT = 2;
const PREVIEW_BRANCHES = 2;
export const CARD_WIDTH = 198;
export const CARD_HEIGHT = 49;
const COLUMN_STEP = 253;
const ROW_STEP = 58;

export function branch(node, filters) {
  return { node, filters, children: [], remaining: null, next: null, pending: false, x: 0, y: 0 };
}

export function createTreeSource(api) {
  const details = recentReads(256);
  const pages = recentReads(96);

  async function fetchChildren(group, limit, offset = 0) {
    const { hidden, files, minSize, errors } = group.filters;
    const params = { id: group.node.id, limit, offset, hidden, files, errors, min_size: minSize };
    if (group.reveal) params.reveal = group.reveal.node.id;
    const page = await pages.get(JSON.stringify(params), () => api("children", params));
    group.children.push(...page.items.map((node) => branch(node, group.filters)));
    group.remaining = page.remaining;
    group.next = page.next_offset;
  }

  async function loadBranch(group, current, level = 0) {
    if (!current() || !group.node.has_children || level === group.filters.depth) return;
    const { limit } = group.filters;
    await fetchChildren(group, level === 0 ? limit : Math.min(BRANCH_LIMIT, limit));
    const previews = group.children.filter((child) => child.node.has_children)
      .slice(0, level === 0 ? PREVIEW_BRANCHES : 1);
    await Promise.all(previews.map((child) => loadBranch(child, current, level + 1)));
  }

  return {
    fetchChildren, loadBranch,
    nodeDetails: id => details.get(id, () => api("node", { id })),
    clear() {
      details.clear();
      pages.clear();
    },
  };
}

// Reduce only the preview depth. Loaded pages and the user's depth stay intact.
export function fittedLayout(root, width, height, full = false, selectedId = null) {
  for (let depth = root.filters.depth; depth >= 1; depth--) {
    const plan = layout(root, depth);
    // In a two-column tree the zoom controls fit below the centered root.
    const bottom = depth === 1 && width >= 440 ? 24 : 70;
    const scale = Math.min(1, (width - 28) / plan.bounds.width, (height - bottom) / plan.bounds.height);
    const keepSelection = selectedId != null && plan.positions.some(row =>
      row.depth === depth && row.group.node?.id === selectedId);
    if (full || scale >= .84 || depth === 1 || keepSelection) return { ...plan, depth, scale, bottom };
  }
}

export function layout(root, depthLimit = Infinity) {
  const positions = [];
  let nextRow = 0;
  let depthMax = 0;
  function place(group, depth, parent) {
    depthMax = Math.max(depthMax, depth);
    group.x = depth * COLUMN_STEP;
    positions.push({ group, parent, depth });
    const children = depth < depthLimit ? group.children.slice() : [];
    if (depth < depthLimit && group.reveal && !children.some((child) => child.node.id === group.reveal.node.id)) {
      children.unshift(group.reveal);
    }
    if (depth < depthLimit && group.next != null) children.push({ more: group, children: [] });
    for (const child of children) place(child, depth + 1, group);
    if (children.length) {
      group.y = (children[0].y + children[children.length - 1].y) / 2;
    } else {
      group.y = nextRow++ * ROW_STEP;
    }
  }
  place(root, 0, null);
  const bounds = { width: depthMax * COLUMN_STEP + CARD_WIDTH, height: (nextRow - 1) * ROW_STEP + CARD_HEIGHT };
  return { positions, bounds };
}
