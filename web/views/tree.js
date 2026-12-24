import { treeMenu } from "../ui/controls.js";
import { COMPUTER_ROOT, MIB, unavailable } from "../shared/format.js";
import { CARD_HEIGHT, CARD_WIDTH, layout } from "../tree/model.js";
import { $, element, icon, SVG } from "../ui/dom.js";
import { errorLabel, folder } from "../ui/nodes.js";

export function createTreeRenderer({
  nav, canvas, source, inspector, getMeta, getView, nodeName, fileActions, fileActionStatus,
  showNotice, t, itemLabel, formatCount, formatBytes, formatDetailSize,
}) {
  const nodes = $("nodes");
  const links = $("links");
  const { nodeDetails, fetchChildren } = source;
  const PAGE_SIZE = 12;
  const typeTints = { dir: ["green", "dir"], file: ["blue", "file"], bundle: ["purple", "bundle"],
    symlink: ["amber", "symlink"], other: ["neutral", "other"] };

  // Appending children changes positions, but the previously loaded nodes and
  // their actions are unchanged. Locale, units and color changes rebuild them.
  const branchElements = new WeakMap();
  function renderTree(extend = false, plan = layout(nav.tree, canvas.depth)) {
    const restoredFocus = nodes.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    const edges = document.createDocumentFragment();
    const cards = document.createDocumentFragment();
    let focusCard = null;
    const { bounds } = plan;
    $("preview-hint").hidden = canvas.depth >= nav.tree.filters.depth;
    for (const { group, parent } of plan.positions) {
      const cached = extend && branchElements.get(group);
      const card = cached?.card ?? renderNode(group, parent === null);
      card.style.left = group.x + "px";
      card.style.top = group.y + "px";
      cards.append(card);
      if (restoredFocus === card.dataset.key) focusCard = card;
      const path = parent ? cached?.path ?? document.createElementNS(SVG, "path") : null;
      if (!cached && group.node) branchElements.set(group, { card, path });
      if (!parent) continue;
      const x1 = parent.x + CARD_WIDTH;
      const y1 = parent.y + CARD_HEIGHT / 2;
      const y2 = group.y + CARD_HEIGHT / 2;
      const control = (x1 + group.x) / 2;
      path.setAttribute("d", `M ${x1} ${y1} C ${control} ${y1}, ${control} ${y2}, ${group.x} ${y2}`);
      edges.append(path);
      if (cached) continue;
      const size = group.node?.size_total ?? group.more.remaining.size_total;
      path.setAttribute("stroke-width", Math.min(2.8, 1 + Math.log10(1 + size) * 0.15));
      if (group.node) {
        path.dataset.tint = nodeTint(group.node)[0];
        if (group.node.error) path.dataset.error = "true";
      }
      if (group.more) path.classList.add("aggregate-edge");
    }
    links.setAttribute("width", bounds.width);
    links.setAttribute("height", bounds.height);
    links.replaceChildren(edges);
    nodes.replaceChildren(cards);
    if (focusCard) focusCard.focus({ preventScroll: true });
  }

  function nodeTint(node) {
    const mode = $("color").value;
    if (mode === "size") {
      if (unavailable(node)) return ["neutral", "unknownSize"];
      if (node.size_total >= MIB * 1024) return ["purple", "large"];
      if (node.size_total >= MIB) return ["blue", "medium"];
      return ["green", "small"];
    }
    if (mode === "age") {
      if (node.modified == null) return ["neutral", "unknownAge"];
      const days = (Date.now() / 1000 - node.modified) / 86400;
      if (days >= 365) return ["amber", "old"];
      if (days >= 30) return ["blue", "older"];
      return ["green", "recent"];
    }
    return typeTints[node.type] || typeTints.other;
  }

  function renderNode(group, isRoot) {
    const node = group.node;
    const card = element("button", `node${isRoot ? " node-root" : ""}${group.more ? " node-more" : ""}`);
    card.type = "button";
    const mark = element("span", "node-mark");
    mark.setAttribute("aria-hidden", "true");
    mark.append(icon(node?.type || "more"));
    const copy = element("span", "node-copy");
    card.append(mark, copy);
    if (group.more) {
      const parent = group.more;
      card.dataset.key = "more-" + parent.node.id;
      card.disabled = parent.pending;
      const count = parent.remaining.count;
      const values = { count: formatCount(count), items: itemLabel(count),
        size: parent.remaining.incomplete ? t("unknownSize") : formatBytes(parent.remaining.size_total) };
      copy.append(element("span", "node-name", parent.pending ? t("pending") : t("more", values)),
        element("span", "node-size", values.size));
      card.setAttribute("aria-label", t("moreAccessible", values));
      card.addEventListener("click", () => showMore(parent, card));
      return card;
    }

    card.dataset.key = String(node.id);
    const [tint, category] = nodeTint(node);
    card.dataset.tint = tint;
    const note = node.error ? t(errorLabel(node)) : node.skip_reason ? t(node.skip_reason) : t(category);
    card.title = nodeName(node) + " · " + note;
    card.dataset.selected = String(nav.selection?.id === node.id);
    const size = formatDetailSize(node, "size_total");
    copy.append(element("span", "node-name", nodeName(node)),
      element("span", "node-size", size));
    card.setAttribute("aria-label", `${nodeName(node)} · ${size}${unavailable(node) ? " · " + note : ""}`);
    if (unavailable(node)) {
      if (node.error) card.dataset.error = "true";
      const warning = element("span", "node-mark node-error", "!");
      warning.setAttribute("aria-label", t(node.error ? errorLabel(node) : "skipped"));
      card.append(warning);
    } else if (folder(node) && !isRoot) {
      const arrow = element("span", "node-arrow", "›");
      arrow.setAttribute("aria-hidden", "true");
      card.append(arrow);
    }
    if (node.path !== COMPUTER_ROOT) card.addEventListener("contextmenu", async event => {
      event.preventDefault();
      const generation = nav.generation;
      card.focus({ preventScroll: true });
      try {
        const item = await nodeDetails(node.id);
        if (card === document.activeElement && generation === getMeta().scanned_at && getView() === "tree") {
          treeMenu(fileActions(item), card, event);
        }
      } catch (error) {
        fileActionStatus(error.code || "requestError");
      }
    });
    let hover;
    card.addEventListener("pointerenter", () => {
      hover = setTimeout(() => {
        if (!canvas.dragging && card.isConnected && !$("inspector").hidden && card.matches(":hover")) inspector.preview(node);
      }, 140);
    });
    card.addEventListener("pointerleave", () => {
      clearTimeout(hover);
      if (!canvas.dragging && card !== document.activeElement) inspector.endPreview(node);
    });
    card.addEventListener("focus", () => { if (!canvas.dragging) inspector.preview(node); });
    card.addEventListener("blur", () => inspector.endPreview(node));
    card.addEventListener("click", () => {
      if (folder(node) && !isRoot) {
        nav.goTo(node.id);
      } else {
        nav.selection = node;
        nodes.querySelector('[data-selected="true"]')?.setAttribute("data-selected", "false");
        card.dataset.selected = "true";
        inspector.inspect(node);
      }
    });
    return card;
  }

  async function showMore(group, card) {
    if (group.pending || group.next === null || nav.generation !== getMeta().scanned_at) return;
    const root = nav.tree;
    group.pending = true;
    card.disabled = true;
    card.querySelector(".node-name").textContent = t("pending");
    const anchorY = group.y;
    const firstNew = group.children.length;
    try {
      await fetchChildren(group, PAGE_SIZE, group.next);
      group.pending = false;
      if (root !== nav.tree || nav.generation !== getMeta().scanned_at) return;
      showNotice();
      canvas.extend(group, anchorY);
      const newNode = group.children.slice(firstNew).find(child => child.node.id !== group.reveal?.node.id)?.node;
      if (newNode) nodes.querySelector(`[data-key="${newNode.id}"]`)?.focus({ preventScroll: true });
    } catch (error) {
      group.pending = false;
      if (root === nav.tree) {
        showNotice("branchError", error.code || "requestError");
        renderTree();
      }
    }
  }

  return renderTree;
}
